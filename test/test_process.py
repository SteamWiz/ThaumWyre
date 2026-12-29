"""thaumwyre.process over the fake app (test/fake_app.py)."""

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import anyio

from thaumwyre import process
from thaumwyre.process import AppProcess, AppStartFailed, AppTimeout
from thaumwyre.protocol import (
    AppExited, Cancelled, Description, Ok, ProtocolViolation, SessionError)

from test import fake_app


FAKE_APP = str(Path(fake_app.__file__))


class ProcessTestCase(TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.record = self.dir / 'requests.jsonl'
        self.stderr = open(self.dir / 'stderr.txt', 'w+', encoding='utf-8')

    def tearDown(self):
        self.stderr.close()
        self.tmp.cleanup()

    def fake(self, *args, **kwargs):
        """An AppProcess for the fake app, recording its requests and
        writing its stderr to a file."""
        kwargs.setdefault('stderr', self.stderr)
        kwargs.setdefault('timeout', 10)
        return AppProcess(sys.executable,
                          [FAKE_APP, '--record', str(self.record), *args],
                          **kwargs)

    def methods(self):
        """The methods of the requests the fake app received."""
        if not self.record.exists():
            return []
        lines = self.record.read_text(encoding='utf-8').splitlines()
        return [json.loads(line)['method'] for line in lines]

    def app_stderr(self):
        self.stderr.flush()
        self.stderr.seek(0)
        return self.stderr.read()

    def run_async(self, function, *args):
        """Run an async function with a deadline, so no test can hang."""
        async def main():
            with anyio.fail_after(30):
                return await function(*args)
        return anyio.run(main)


class TestStart(ProcessTestCase):

    def test_start_describe_run_close(self):
        async def main():
            async with self.fake() as app:
                pid = app.pid
                ok = await app.run('ok')
                self.assertEqual(app.pid, pid)
                echo = await app.run('echo', {'a': 1}, True, 'text\n')
            self.assertIsNone(app.pid)
            return app, ok, echo
        app, ok, echo = self.run_async(main)
        self.assertIsInstance(app.description, Description)
        self.assertEqual(app.description.app.name, 'fake')
        self.assertEqual(ok, Ok('Phone mom', 'Added 1 item', ['Saved']))
        self.assertEqual(json.loads(echo.result), {
            'command': 'echo', 'inputs': {'a': 1}, 'confirm': True,
            'stream': 'text\n'})
        self.assertEqual(app.starts, 1)
        self.assertEqual(self.methods(), ['describe', 'run', 'run'])

    def test_start_twice_is_one_process(self):
        async def main():
            async with self.fake() as app:
                pid = app.pid
                description = await app.start()
                self.assertEqual(app.pid, pid)
                return app, description
        app, description = self.run_async(main)
        self.assertIs(description, app.description)
        self.assertEqual(app.starts, 1)

    def test_run_starts_the_app(self):
        async def main():
            app = self.fake()
            try:
                return app, await app.run('ok')
            finally:
                await app.aclose()
        app, ok = self.run_async(main)
        self.assertEqual(ok.status, 'Added 1 item')
        self.assertEqual(app.description.protocol, 1)
        self.assertEqual(self.methods(), ['describe', 'run'])

    def test_app_errors_keep_the_process(self):
        async def main():
            async with self.fake() as app:
                pid = app.pid
                with self.assertRaises(Cancelled):
                    await app.run('cancel')
                self.assertEqual(app.pid, pid)
                return await app.run('ok')
        self.assertEqual(self.run_async(main).status, 'Added 1 item')

    def test_calls_wait_their_turn(self):
        async def main():
            async with self.fake('--slow', '0.2') as app:
                results = []

                async def call(n):
                    ok = await app.run('echo', {'n': n})
                    results.append(json.loads(ok.result)['inputs']['n'])
                start = time.monotonic()
                async with anyio.create_task_group() as group:
                    for n in range(3):
                        group.start_soon(call, n)
                return results, time.monotonic() - start
        results, elapsed = self.run_async(main)
        self.assertEqual(sorted(results), [0, 1, 2])
        self.assertGreaterEqual(elapsed, 0.6)

    def test_app_on_path(self):
        directory = str(Path(sys.executable).parent)
        name = Path(sys.executable).name
        with patch.dict(os.environ, {'PATH': directory}):
            app = AppProcess(name, [FAKE_APP], stderr=self.stderr)

            async def main():
                async with app:
                    return await app.run('ok')
            self.assertEqual(self.run_async(main).status, 'Added 1 item')


class TestRefusal(ProcessTestCase):

    def test_version_refused_with_the_apps_stderr(self):
        app = self.fake('--protocol', '2', '--stderr', 'fake: I speak 2')

        async def main():
            with self.assertRaises(AppStartFailed) as caught:
                await app.start()
            with self.assertRaises(AppStartFailed) as again:
                await app.run('ok')
            return caught.exception, again.exception
        error, again = self.run_async(main)
        self.assertIn('protocol version 2', str(error))
        self.assertEqual(str(again), str(error))
        self.assertEqual(app.starts, 1)
        self.assertIsNone(app.pid)
        self.assertIn('fake: I speak 2', self.app_stderr())

    def test_three_failed_starts(self):
        app = self.fake('--exit-at-start')

        async def main():
            with self.assertRaises(AppStartFailed) as caught:
                await app.start()
            with self.assertRaises(AppStartFailed):
                await app.run('ok')
            return caught.exception
        error = self.run_async(main)
        self.assertIn('failed to start 3 times in a row', str(error))
        self.assertIn("stdout ended", str(error))
        self.assertEqual(app.starts, 3)
        self.assertEqual(
            self.app_stderr().count('fake: exiting at start-up'), 3)

    def test_garbage_at_start(self):
        app = self.fake('--garbage')

        async def main():
            with self.assertRaises(AppStartFailed) as caught:
                await app.start()
            return caught.exception
        self.assertIn("isn't JSON", str(self.run_async(main)))
        self.assertEqual(app.starts, 3)

    def test_no_answer_at_start(self):
        app = self.fake('--slow', '30', timeout=0.3)

        async def main():
            with self.assertRaises(AppStartFailed) as caught:
                await app.start()
            return caught.exception
        start = time.monotonic()
        error = self.run_async(main)
        self.assertLess(time.monotonic() - start, 10)
        self.assertIn("didn't answer within 0.3 s", str(error))
        self.assertEqual(app.starts, 3)

    def check_line_too_long(self, *args):
        app = self.fake(*args)

        async def main():
            with self.assertRaises(AppStartFailed) as caught:
                await app.start()
            return caught.exception
        with patch.object(process, 'MAX_LINE', 100):
            error = self.run_async(main)
        self.assertIn('longer than 100 bytes', str(error))

    def test_line_too_long(self):
        """The describe line arrives in one read."""
        self.check_line_too_long()

    def test_line_too_long_in_pieces(self):
        """The line is longer than one read from the pipe."""
        script = self.dir / 'script.json'
        describe = dict(fake_app.DEFAULT_DESCRIBE, app={
            'name': 'fake', 'version': '1.0.0', 'description': 'x' * 300000})
        script.write_text(json.dumps({'describe': describe}),
                          encoding='utf-8')
        self.check_line_too_long('--script', str(script))

    def test_app_not_found(self):
        app = AppProcess('thaumwyre-no-such-app')

        async def main():
            with self.assertRaises(AppStartFailed) as caught:
                await app.start()
            return caught.exception
        self.assertIn('not found', str(self.run_async(main)))
        self.assertEqual(app.starts, 0)

    def test_app_not_executable(self):
        path = self.dir / 'not-a-program'
        path.write_bytes(b'\x00\x01\x02 not a program\n')
        path.chmod(0o755)
        app = AppProcess(str(path))

        async def main():
            with self.assertRaises(AppStartFailed) as caught:
                await app.start()
            return caught.exception
        self.assertIn("Can't start", str(self.run_async(main)))
        self.assertEqual(app.starts, 1)


class TestRestart(ProcessTestCase):

    def check_restart(self, error_class, *args, **kwargs):
        """Run 'ok' on a misbehaving app: the call raises, the app is
        restarted and describe is sent again."""
        async def main():
            async with self.fake(*args, **kwargs) as app:
                pid = app.pid
                with self.assertRaises(error_class) as caught:
                    await app.run('ok')
                self.assertIsNotNone(app.pid)
                self.assertNotEqual(app.pid, pid)
                return app, caught.exception
        app, error = self.run_async(main)
        self.assertIsInstance(error, SessionError)
        self.assertEqual(app.starts, 2)
        self.assertEqual(self.methods(), ['describe', 'run', 'describe'])
        return error

    def test_restart_after_crash(self):
        self.check_restart(AppExited, '--crash-after', '1')
        self.assertIn('fake: crashing as told', self.app_stderr())

    def test_restart_after_garbage(self):
        error = self.check_restart(
            ProtocolViolation, '--garbage', '--misbehave-after', '1')
        self.assertIn("isn't JSON", str(error))

    def test_restart_after_wrong_id(self):
        error = self.check_restart(
            ProtocolViolation, '--wrong-id', '--misbehave-after', '1')
        self.assertIn('unknown id', str(error))

    def test_works_after_restart(self):
        async def main():
            async with self.fake('--crash-after', '2') as app:
                await app.run('ok')
                with self.assertRaises(AppExited):
                    await app.run('ok')
                return await app.run('ok')
        self.assertEqual(self.run_async(main).status, 'Added 1 item')
        self.assertEqual(self.methods(), [
            'describe', 'run', 'run', 'describe', 'run'])

    def test_timeout_kills_and_restarts(self):
        async def main():
            async with self.fake('--slow', '30', '--misbehave-after', '1',
                                 timeout=0.5) as app:
                pid = app.pid
                start = time.monotonic()
                with self.assertRaises(AppTimeout) as caught:
                    await app.run('ok')
                elapsed = time.monotonic() - start
                self.assertNotEqual(app.pid, pid)
                return app, caught.exception, elapsed
        app, error, elapsed = self.run_async(main)
        self.assertLess(elapsed, 5)
        self.assertEqual(error.seconds, 0.5)
        self.assertIn("didn't answer within 0.5 s", str(error))
        self.assertEqual(app.starts, 2)
        self.assertEqual(self.methods(), ['describe', 'run', 'describe'])

    def test_sigkill_when_sigterm_is_ignored(self):
        async def main():
            async with self.fake('--slow', '30', '--misbehave-after', '1',
                                 '--ignore-term', timeout=0.5,
                                 kill_after=0.5) as app:
                start = time.monotonic()
                with self.assertRaises(AppTimeout):
                    await app.run('ok')
                return app, time.monotonic() - start
        app, elapsed = self.run_async(main)
        # The timeout, then the grace period before SIGKILL
        self.assertGreaterEqual(elapsed, 1.0)
        self.assertLess(elapsed, 10)
        self.assertEqual(app.starts, 2)

    def test_cancelled_call_kills_and_restarts_later(self):
        async def main():
            async with self.fake('--slow', '0.5', '--misbehave-after', '1',
                                 kill_after=0.5) as app:
                with anyio.move_on_after(0.1):
                    await app.run('ok')
                self.assertIsNone(app.pid)
                ok = await app.run('ok')
                return app, ok
        app, ok = self.run_async(main)
        self.assertEqual(ok.status, 'Added 1 item')
        self.assertEqual(app.starts, 2)
        self.assertEqual(self.methods(),
                         ['describe', 'run', 'describe', 'run'])

    def test_cancelled_start(self):
        async def main():
            app = self.fake('--slow', '30')
            with anyio.move_on_after(0.2):
                await app.start()
            return app
        app = self.run_async(main)
        self.assertIsNone(app.pid)
        self.assertIsNone(app.description)
        self.assertEqual(app.starts, 1)

    def test_restart_fails(self):
        async def main():
            async with self.fake('--crash-after', '1') as app:
                # From now on, the app can't start.
                app.args.append('--exit-at-start')
                with self.assertRaises(AppStartFailed) as caught:
                    await app.run('ok')
                self.assertIsInstance(caught.exception.__context__,
                                      AppExited)
                return app
        app = self.run_async(main)
        self.assertEqual(app.starts, 4)


class TestFresh(ProcessTestCase):

    def test_process_per_call(self):
        async def main():
            async with self.fake(fresh=True) as app:
                self.assertIsNone(app.pid)
                first = await app.run('echo', {'n': 1})
                self.assertIsNone(app.pid)
                with self.assertRaises(Cancelled):
                    await app.run('cancel')
                self.assertIsNone(app.pid)
                second = await app.run('ok')
                return app, first, second
        app, first, second = self.run_async(main)
        self.assertEqual(json.loads(first.result)['inputs'], {'n': 1})
        self.assertEqual(second.status, 'Added 1 item')
        self.assertEqual(app.starts, 4)
        self.assertEqual(self.methods(), ['describe'] + [
            'describe', 'run'] * 3)

    def test_state_doesnt_carry_over(self):
        """The fake app replays 'add' as needs, then ok. In fresh mode,
        every call gets the first response."""
        async def main():
            async with self.fake(fresh=True) as app:
                return [await app.run('add') for _ in range(2)]
        outcomes = self.run_async(main)
        self.assertEqual([type(o).__name__ for o in outcomes],
                         ['Needs', 'Needs'])

    def test_crash_isnt_restarted(self):
        async def main():
            async with self.fake('--crash-after', '1', fresh=True) as app:
                with self.assertRaises(AppExited):
                    await app.run('ok')
                self.assertIsNone(app.pid)
                return app
        app = self.run_async(main)
        self.assertEqual(app.starts, 2)

    def test_timeout(self):
        async def main():
            async with self.fake('--slow', '30', '--misbehave-after', '1',
                                 fresh=True, timeout=0.5) as app:
                with self.assertRaises(AppTimeout):
                    await app.run('ok')
                self.assertIsNone(app.pid)
                return app
        self.assertEqual(self.run_async(main).starts, 2)


class TestSession(ProcessTestCase):

    def test_send_to_an_exited_app(self):
        """Writing to an app that has gone reads as the end of its
        stdout."""
        async def main():
            proc = await anyio.open_process(
                [sys.executable, '-c', 'pass'], stderr=self.stderr)
            await proc.wait()
            await proc.stdin.aclose()
            session = process._Session(proc, 1)
            try:
                with self.assertRaises(AppExited):
                    await session.call(session.client.describe())
            finally:
                await session.stop(graceful=False)
        self.run_async(main)
