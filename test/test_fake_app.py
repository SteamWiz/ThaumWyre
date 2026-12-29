"""thaumwyre.protocol over the fake app (test/fake_app.py), run as a
process with pipes. Every response the fake app writes is validated against
the protocol's JSON Schemas, except in the modes that are invalid on
purpose (garbage and wrong ids)."""

import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import TestCase

from thaumwyre.protocol import (
    AppError, AppExited, Cancelled, Client, Description, Failed, Incomplete,
    Interactive, Needs, Ok, ProtocolViolation, UnsupportedVersion)

from test import fake_app
from test.protocol_schema import (
    DESCRIBE_RESULT, OUTCOMES, RESPONSE, validate_request, validate_response)


FAKE_APP = Path(fake_app.__file__)

# Kill the fake app after this many seconds, so that no test can hang.
DEADLINE = 15


class Session:
    """The fake app as a process, with a protocol client. Not ThaumWyre's
    process handling (that's thaumwyre.process): just enough to send a
    request and read its response."""

    def __init__(self, *args, validate=True):
        self.process = subprocess.Popen(
            [sys.executable, str(FAKE_APP), *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding='utf-8')
        self.timer = threading.Timer(DEADLINE, self.process.kill)
        self.timer.start()
        self.client = Client()
        self.validate = validate
        self.stderr = ''

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def send(self, request):
        try:
            self.process.stdin.write(request.line)
            self.process.stdin.flush()
        except BrokenPipeError:
            pass  # The app has gone; reading gives EOF.

    def call(self, request):
        self.send(request)
        line = self.process.stdout.readline()
        if self.validate and line:
            validate_response(json.loads(line), request.method)
        return self.client.receive(line)

    def describe(self):
        return self.call(self.client.describe())

    def run(self, *args, **kwargs):
        return self.call(self.client.run(*args, **kwargs))

    def close(self):
        if self.process.stdout.closed:
            return self.process.returncode
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        self.process.wait(timeout=DEADLINE)
        self.timer.cancel()
        self.process.stdout.close()
        self.stderr = self.process.stderr.read()
        self.process.stderr.close()
        return self.process.returncode


class TestFraming(TestCase):

    def test_one_line_per_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / 'requests.jsonl'
            with Session('--record', str(record)) as app:
                app.describe()
                app.run('echo', {'markup': 'two\nlines', 'tag': 'caf\u00e9'},
                        confirm=True, stream='line 1\nline 2\n')
                app.run('ok')
            lines = record.read_text(encoding='utf-8').splitlines(True)
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertTrue(line.endswith('\n'))
            self.assertEqual(line.count('\n'), 1)
            validate_request(json.loads(line))
        self.assertEqual(
            [json.loads(line)['method'] for line in lines],
            ['describe', 'run', 'run'])

    def test_params_arrive_intact(self):
        inputs = {'markup': 'two\nlines', 'tag': 'caf\u00e9 \u2603',
                  'filter': ['id:A003KP', 3]}
        with Session() as app:
            ok = app.run('echo', inputs, confirm=False, stream='x\ny')
        self.assertEqual(json.loads(ok.result), {
            'command': 'echo', 'inputs': inputs, 'confirm': False,
            'stream': 'x\ny'})

    def test_run_without_inputs_sends_empty_inputs(self):
        with Session() as app:
            ok = app.run('echo')
        self.assertEqual(json.loads(ok.result),
                         {'command': 'echo', 'inputs': {}})

    def test_slow_app_still_answers(self):
        with Session('--slow', '0.3') as app:
            start = time.monotonic()
            description = app.describe()
            self.assertGreaterEqual(time.monotonic() - start, 0.3)
        self.assertEqual(description.protocol, 1)

    def test_garbage_is_a_violation(self):
        with Session('--garbage', validate=False) as app:
            with self.assertRaisesRegex(ProtocolViolation, "isn't JSON"):
                app.describe()


class TestIds(TestCase):

    def test_ids_count_up_and_match(self):
        with Session() as app:
            requests = [app.client.describe()]
            app.call(requests[0])
            for command in ('ok', 'cancel', 'echo'):
                requests.append(app.client.run(command))
                try:
                    app.call(requests[-1])
                except AppError:
                    pass
        self.assertEqual([r.id for r in requests], [1, 2, 3, 4])

    def test_unknown_id_is_a_violation(self):
        with Session('--wrong-id', validate=False) as app:
            with self.assertRaisesRegex(ProtocolViolation, 'unknown id 1001'):
                app.describe()


class TestVersion(TestCase):

    def test_version_1_accepted(self):
        with Session() as app:
            description = app.describe()
        self.assertIsInstance(description, Description)
        self.assertEqual(description.protocol, 1)
        self.assertEqual(description.app.name, 'fake')
        self.assertIn('config', description.options['properties'])
        edit = description.command('edit')
        self.assertTrue(edit.interactive)
        self.assertTrue(description.command('done').confirms)
        self.assertEqual(description.command('add').inputs['required'],
                         ['markup'])

    def test_version_2_rejected(self):
        with Session('--protocol', '2') as app:
            with self.assertRaises(UnsupportedVersion) as caught:
                app.describe()
        self.assertEqual(caught.exception.version, 2)
        self.assertIsInstance(caught.exception, ProtocolViolation)


class TestOutcomes(TestCase):
    """Each row of the table in section 5 of the spec."""

    def test_ok(self):
        with Session() as app:
            ok = app.run('ok')
            empty = app.run('ok-empty')
        self.assertEqual(ok, Ok('Phone mom', 'Added 1 item', ['Saved']))
        self.assertEqual(empty, Ok(None, None, []))

    def test_needs_then_ok(self):
        with Session() as app:
            needs = app.run('add')
            ok = app.run('add', {'markup': 'Phone mom'})
        self.assertIsInstance(needs, Needs)
        missing, invalid = needs.issues
        self.assertEqual((missing.input, missing.problem, missing.message),
                         ('markup', 'missing', 'Item'))
        self.assertEqual(invalid.problem, 'invalid')
        self.assertEqual(invalid.choices, ['done', 'todo'])
        self.assertEqual(invalid.default, 'todo')
        self.assertEqual(ok.status, 'Phone mom')

    def test_needs_confirm_then_ok(self):
        with Session() as app:
            needs = app.run('done', {'filter': ['id:A003KP']})
            ok = app.run('done', {'filter': ['id:A003KP']}, confirm=True)
        [issue] = needs.issues
        self.assertEqual(issue.problem, 'confirm')
        self.assertIsNone(issue.input)
        self.assertEqual(issue.preview, 'Phone mom')
        self.assertEqual(needs.messages, ['Selected 1 item'])
        self.assertEqual(ok.status, 'Review PR')

    def test_incomplete(self):
        with Session() as app:
            with self.assertRaises(Incomplete) as caught:
                app.run('incomplete')
        error = caught.exception
        self.assertEqual(error.code, -32001)
        self.assertIn('id:A003KP', error.message)
        self.assertEqual(error.issues[0].problem, 'confirm')
        self.assertEqual(error.messages, [])

    def test_failed_in_prepare(self):
        with Session() as app:
            with self.assertRaises(Failed) as caught:
                app.run('fail-prepare')
        error = caught.exception
        self.assertEqual((error.code, error.phase, error.type),
                         (-32002, 'prepare', 'FileNotFoundError'))
        self.assertTrue(error.nothing_happened)

    def test_failed_in_execute(self):
        with Session() as app:
            with self.assertRaises(Failed) as caught:
                app.run('fail-execute')
        error = caught.exception
        self.assertEqual(error.phase, 'execute')
        self.assertFalse(error.nothing_happened)
        self.assertEqual(error.messages, ['Writing tasks'])
        self.assertEqual(error.data['type'], 'PermissionError')

    def test_cancelled(self):
        with Session() as app:
            with self.assertRaises(Cancelled) as caught:
                app.run('cancel')
        self.assertEqual(caught.exception.code, -32003)
        self.assertEqual(str(caught.exception), 'No items selected')
        self.assertEqual(caught.exception.messages, [])

    def test_interactive(self):
        with Session() as app:
            with self.assertRaises(Interactive) as caught:
                app.run('edit')
        self.assertEqual(caught.exception.code, -32004)

    def test_invalid_params(self):
        with Session() as app:
            with self.assertRaises(AppError) as caught:
                app.run('frobnicate')
        self.assertIs(type(caught.exception), AppError)
        self.assertEqual(caught.exception.code, -32602)
        self.assertEqual(caught.exception.message,
                         'Unknown command: frobnicate')

    def test_other_jsonrpc_error(self):
        with Session() as app:
            with self.assertRaises(AppError) as caught:
                app.call(app.client.request('list'))
        self.assertIs(type(caught.exception), AppError)
        self.assertEqual(caught.exception.code, -32601)

    def test_session_goes_on_after_errors(self):
        with Session() as app:
            for command in ('incomplete', 'fail-execute', 'cancel', 'edit',
                            'frobnicate'):
                with self.assertRaises(AppError):
                    app.run(command)
            self.assertEqual(app.run('ok').status, 'Added 1 item')
            self.assertEqual(app.close(), 0)

    def test_process_exits(self):
        with Session('--crash-after', '1') as app:
            app.describe()
            with self.assertRaises(AppExited):
                app.run('ok')
        self.assertEqual(app.process.returncode, 3)
        self.assertIn('crashing', app.stderr)

    def test_exit_at_start(self):
        with Session('--exit-at-start') as app:
            with self.assertRaises(AppExited):
                app.describe()
        self.assertEqual(app.process.returncode, 1)
        self.assertIn('exiting at start-up', app.stderr)


class TestScript(TestCase):

    def test_scripted_responses(self):
        script = {'commands': {'view': [
            {'result': {'outcome': 'ok', 'result': 'first', 'status': None,
                        'messages': []}},
            {'error': {'code': -32003, 'message': 'Nothing to view',
                       'data': {'messages': ['Empty queue']}}},
        ]}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'script.json'
            path.write_text(json.dumps(script), encoding='utf-8')
            with Session('--script', str(path)) as app:
                description = app.describe()
                first = app.run('view')
                with self.assertRaises(Cancelled) as caught:
                    app.run('view')
                with self.assertRaises(Cancelled):
                    app.run('view')
        self.assertEqual([c.name for c in description.commands],
                         ['echo', 'view'])
        self.assertEqual(first.result, 'first')
        self.assertEqual(caught.exception.messages, ['Empty queue'])

    def test_fake_app_answers_like_an_app(self):
        """Lines the client never sends, answered as the protocol says."""
        lines = ['\n', '{"jsonrpc":"2.0","method":"describe"}\n',
                 'not json\n', '[{"jsonrpc":"2.0","id":7}]\n',
                 '{"jsonrpc":"1.0","id":8,"method":"describe"}\n',
                 '{"jsonrpc":"2.0","id":9,"method":"describe",'
                 '"params":{"x":1}}\n',
                 '{"jsonrpc":"2.0","id":10,"method":"run","params":[]}\n']
        result = subprocess.run(
            [sys.executable, str(FAKE_APP)], input=''.join(lines),
            capture_output=True, text=True, timeout=DEADLINE)
        responses = [json.loads(r) for r in result.stdout.splitlines()]
        for response in responses:
            RESPONSE.validate(response)
        self.assertEqual(
            [(r['id'], r['error']['code']) for r in responses],
            [(None, -32700), (None, -32600), (8, -32600), (9, -32602),
             (10, -32602)])


class TestDefaultScriptIsValid(TestCase):
    """Every response the fake app can replay by default is valid."""

    def test_describe(self):
        DESCRIBE_RESULT.validate(fake_app.DEFAULT_DESCRIBE)

    def test_responses(self):
        for name, responses in fake_app.DEFAULT_SCRIPT['commands'].items():
            if not isinstance(responses, list):
                responses = [responses]
            for response in responses:
                with self.subTest(command=name):
                    RESPONSE.validate(
                        {'jsonrpc': '2.0', 'id': 1, **response})
                    if 'result' in response:
                        result = response['result']
                        OUTCOMES[result['outcome']].validate(result)
