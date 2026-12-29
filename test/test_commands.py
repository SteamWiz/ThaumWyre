"""The describe and run commands over the fake app (test/fake_app.py): as a
subprocess (python -m thaumwyre), and in-process for coverage."""

import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from wizlib.test_case import WizLibTestCase

from thaumwyre import ThaumWyreApp

from test import fake_app


FAKE = [sys.executable, str(Path(fake_app.__file__))]

# Kill thaumwyre after this many seconds, so that no test can hang.
DEADLINE = 30


def thaumwyre(*args, input=None):
    """Run thaumwyre as a subprocess."""
    return subprocess.run(
        [sys.executable, '-m', 'thaumwyre', *args], input=input,
        capture_output=True, text=True, encoding='utf-8', timeout=DEADLINE)


class CommandTestCase(WizLibTestCase):

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()
        super().tearDown()

    def ok(self, *args, input=None):
        """thaumwyre's output as JSON, checking that it succeeded."""
        result = thaumwyre(*args, input=input)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def echo(self, *args, input=None):
        """The params the fake app's echo command received."""
        response = self.ok('run', '--command', 'echo', *args, input=input)
        return json.loads(response['result']['result'])

    def start(self, *args, stdin=None):
        """Run thaumwyre in-process: (exit status, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        status = 0
        with patch('sys.stdout', out), patch('sys.stderr', err), \
                patch('sys.stdin', stdin or io.StringIO()):
            try:
                ThaumWyreApp.start(*args)
            except SystemExit as exit:
                status = exit.code
        return status, out.getvalue(), err.getvalue()


class TestDescribe(CommandTestCase):

    def test_describe(self):
        description = self.ok('describe', *FAKE)
        self.assertEqual(description, fake_app.DEFAULT_DESCRIBE)

    def test_describe_in_process(self):
        status, out, err = self.start('describe', *FAKE)
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(out), fake_app.DEFAULT_DESCRIBE)

    def test_app_arguments(self):
        argv = self.dir / 'argv.json'
        description = self.ok('describe', *FAKE, '--protocol', '1',
                              '--argv', str(argv))
        self.assertEqual(description['protocol'], 1)
        self.assertEqual(json.loads(argv.read_text()),
                         ['--protocol', '1', '--argv', str(argv)])

    def test_version_refused_with_the_apps_stderr(self):
        result = thaumwyre('describe', *FAKE, '--protocol', '2',
                           '--stderr', 'fake: I speak protocol 2')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertIn('fake: I speak protocol 2', result.stderr)
        self.assertIn('AppStartFailed', result.stderr)
        self.assertIn('protocol version 2', result.stderr)

    def test_three_failed_starts(self):
        result = thaumwyre('describe', *FAKE, '--exit-at-start')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.count('fake: exiting at start-up as told'), 3)
        self.assertIn('failed to start 3 times in a row', result.stderr)

    def test_no_app(self):
        for args in ([], ['--']):
            with self.subTest(args=args):
                status, out, err = self.start('describe', *args)
                self.assertEqual(status, 1)
                self.assertIn('Name the app to run', err)


class TestRun(CommandTestCase):

    def test_ok(self):
        response = self.ok('run', '--command', 'ok', *FAKE)
        self.assertEqual(response, {'result': {
            'outcome': 'ok', 'result': 'Phone mom',
            'status': 'Added 1 item', 'messages': ['Saved']}})

    def test_needs(self):
        response = self.ok('run', '--command', 'done', *FAKE)
        self.assertEqual(response, {'result': {
            'outcome': 'needs', 'issues': [fake_app.CONFIRM_ISSUE],
            'messages': ['Selected 1 item']}})

    def test_error_response(self):
        response = self.ok('run', '--command', 'fail-execute', *FAKE)
        error = fake_app.DEFAULT_SCRIPT['commands']['fail-execute']['error']
        self.assertEqual(response, {'error': error})

    def test_error_without_data(self):
        response = self.ok('run', '--command', 'frobnicate', *FAKE)
        self.assertEqual(response, {'error': {
            'code': -32602, 'message': 'Unknown command: frobnicate'}})

    def test_default_inputs(self):
        self.assertEqual(self.echo(*FAKE), {'command': 'echo', 'inputs': {}})

    def test_inputs_and_confirm(self):
        inputs = {'markup': 'Phone mom', 'filter': ['id:A003KP']}
        self.assertEqual(
            self.echo('--inputs', json.dumps(inputs), '--confirm', *FAKE),
            {'command': 'echo', 'inputs': inputs, 'confirm': True})

    def test_stream_file(self):
        path = self.dir / 'stream.txt'
        path.write_text('caf\u00e9\nline 2\n', encoding='utf-8')
        params = self.echo('--stream', str(path), *FAKE)
        self.assertEqual(params['stream'], 'caf\u00e9\nline 2\n')

    def test_stream_stdin(self):
        params = self.echo('--stream', '-', *FAKE, input='from\nstdin\n')
        self.assertEqual(params['stream'], 'from\nstdin\n')

    def test_session_error(self):
        result = thaumwyre('run', '--command', 'ok', *FAKE,
                           '--crash-after', '1')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertIn('AppExited', result.stderr)
        self.assertIn('fake: crashing as told', result.stderr)


class TestRunInProcess(CommandTestCase):
    """The same, in-process, so that coverage sees it."""

    def run_json(self, *args, stdin=None):
        status, out, err = self.start('run', *args, stdin=stdin)
        self.assertEqual(status, 0, err)
        return json.loads(out)

    def test_ok_and_needs(self):
        ok = self.run_json('--command', 'ok', *FAKE)
        self.assertEqual(ok['result']['status'], 'Added 1 item')
        needs = self.run_json('--command', 'add', *FAKE)
        self.assertEqual(needs['result']['outcome'], 'needs')
        self.assertEqual(len(needs['result']['issues']), 2)

    def test_error_response(self):
        response = self.run_json('--command', 'cancel', *FAKE)
        self.assertEqual(response['error']['code'], -32003)

    def test_echo(self):
        path = self.dir / 'stream.txt'
        path.write_text('from a file', encoding='utf-8')
        response = self.run_json('--command', 'echo', '--inputs', '{"a": 1}',
                                 '--confirm', '--stream', str(path), *FAKE)
        self.assertEqual(json.loads(response['result']['result']), {
            'command': 'echo', 'inputs': {'a': 1}, 'confirm': True,
            'stream': 'from a file'})

    def test_stream_stdin(self):
        stdin = io.TextIOWrapper(io.BytesIO('caf\u00e9\n'.encode('utf-8')))
        response = self.run_json('--command', 'echo', '--stream', '-', *FAKE,
                                 stdin=stdin)
        self.assertEqual(json.loads(response['result']['result'])['stream'],
                         'caf\u00e9\n')

    def test_usage_errors(self):
        for args, message in [
                ([*FAKE], '--command is required'),
                (['--command', 'ok'], 'Name the app to run'),
                (['--command', 'ok', '--inputs', '[1]', *FAKE],
                 '--inputs must be a JSON object'),
                (['--command', 'ok', '--inputs', '{', *FAKE],
                 "--inputs isn't JSON")]:
            with self.subTest(args=args):
                status, out, err = self.start('run', *args)
                self.assertEqual(status, 1)
                self.assertIn('UsageError', err)
                self.assertIn(message, err)
                self.assertEqual(out, '')


class TestPassThrough(CommandTestCase):
    """Everything after the app's name goes to the app unchanged, even
    arguments that look like ThaumWyre's options."""

    def test_run_options_after_the_app(self):
        argv = self.dir / 'argv.json'
        app_args = ['--argv', str(argv), '--', '--confirm', '--command',
                    'x', '--inputs', '{"a": 1}', '--stream', '-', '--help',
                    '-h', '--', 'describe']
        params = self.echo(*FAKE, *app_args)
        self.assertEqual(params, {'command': 'echo', 'inputs': {}})
        self.assertEqual(json.loads(argv.read_text()), app_args)

    def test_describe_options_after_the_app(self):
        argv = self.dir / 'argv.json'
        app_args = ['--argv', str(argv), '--', '--help', 'run', '--confirm']
        self.ok('describe', *FAKE, *app_args)
        self.assertEqual(json.loads(argv.read_text()), app_args)

    def test_double_dash_before_the_app(self):
        argv = self.dir / 'argv.json'
        app_args = ['--argv', str(argv), '--', '--', '--confirm']
        params = self.echo('--', *FAKE, *app_args)
        self.assertEqual(params, {'command': 'echo', 'inputs': {}})
        self.assertEqual(json.loads(argv.read_text()), app_args)
