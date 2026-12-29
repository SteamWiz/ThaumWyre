"""Unit tests of thaumwyre.protocol, without a process."""

import ast
import json
import sys
from pathlib import Path
from unittest import TestCase

from thaumwyre import protocol
from thaumwyre.protocol import (
    AppError, AppExited, Cancelled, Client, Failed, Incomplete, Interactive,
    Needs, Ok, ProtocolViolation, SessionError, UnsupportedVersion,
    parse_response)

from test import fake_app
from test.protocol_schema import validate_request


def line(**message):
    return json.dumps({'jsonrpc': '2.0', **message}) + '\n'


def describe_result(**changes):
    return {**fake_app.DEFAULT_DESCRIBE, **changes}


def command(**changes):
    return {**fake_app.DEFAULT_DESCRIBE['commands'][1], **changes}


OK = {'outcome': 'ok', 'result': 'r', 'status': 's', 'messages': []}
ISSUE = {'input': 'markup', 'problem': 'missing', 'message': 'Item'}
NEEDS = {'outcome': 'needs', 'issues': [ISSUE], 'messages': []}


class TestModule(TestCase):

    def test_no_wizlib(self):
        """The protocol client and the fake app import nothing but the
        standard library."""
        for module in (protocol, fake_app):
            with self.subTest(module=module.__name__):
                tree = ast.parse(Path(module.__file__).read_text())
                modules = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        modules.update(
                            a.name.split('.')[0] for a in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        modules.add(node.module.split('.')[0])
                self.assertEqual(modules - sys.stdlib_module_names, set())
                self.assertNotIn('wizlib', modules)

    def test_supported_versions(self):
        self.assertEqual(protocol.SUPPORTED_VERSIONS, {1})


class TestRequests(TestCase):

    def test_describe(self):
        request = Client().describe()
        self.assertEqual(request.line,
                         '{"jsonrpc":"2.0","id":1,"method":"describe"}\n')
        validate_request(request.message)

    def test_run(self):
        request = Client().run('add', {'markup': 'a\nb \u2603'},
                               confirm=1, stream='s')
        self.assertEqual(request.line.count('\n'), 1)
        self.assertTrue(request.line.endswith('\n'))
        self.assertTrue(request.line.isascii())
        message = json.loads(request.line)
        validate_request(message)
        self.assertEqual(message['params'], {
            'command': 'add', 'inputs': {'markup': 'a\nb \u2603'},
            'confirm': True, 'stream': 's'})

    def test_run_defaults(self):
        request = Client().run('view')
        self.assertEqual(request.params, {'command': 'view', 'inputs': {}})

    def test_run_checks_types(self):
        with self.assertRaises(TypeError):
            Client().run(3)
        with self.assertRaises(TypeError):
            Client().run('add', ['markup'])

    def test_ids_count_up(self):
        client = Client()
        ids = []
        for _ in range(3):
            ids.append(client.describe().id)
            client.abandon()
        self.assertEqual(ids, [1, 2, 3])

    def test_one_request_at_a_time(self):
        client = Client()
        client.describe()
        with self.assertRaisesRegex(RuntimeError, 'Request 1'):
            client.run('add')

    def test_receive_matches_the_request_in_hand(self):
        client = Client()
        client.describe()
        client.receive(line(id=1, result=fake_app.DEFAULT_DESCRIBE))
        client.run('ok')
        self.assertEqual(client.receive(line(id=2, result=OK)).status, 's')
        self.assertIsNone(client.pending)

    def test_receive_with_nothing_in_hand(self):
        with self.assertRaisesRegex(ProtocolViolation, 'no request'):
            Client().receive(line(id=1, result=OK))

    def test_receive_clears_the_request_on_violation(self):
        client = Client()
        client.run('ok')
        with self.assertRaises(ProtocolViolation):
            client.receive('garbage\n')
        self.assertIsNone(client.pending)

    def test_other_method_returns_raw_result(self):
        client = Client()
        client.request('ping', {})
        self.assertEqual(client.receive(line(id=1, result={'a': 1})),
                         {'a': 1})


class TestEnvelope(TestCase):

    def assertViolation(self, text, pattern=''):
        with self.assertRaisesRegex(ProtocolViolation, pattern):
            parse_response(text, 1, 'run')

    def test_eof(self):
        with self.assertRaises(AppExited) as caught:
            parse_response('', 1, 'run')
        self.assertIsInstance(caught.exception, SessionError)
        self.assertNotIsInstance(caught.exception, ProtocolViolation)

    def test_bytes(self):
        self.assertIsInstance(
            parse_response(line(id=1, result=OK).encode(), 1, 'run'), Ok)

    def test_not_utf8(self):
        self.assertViolation(b'\xff\n', 'UTF-8')

    def test_not_json(self):
        self.assertViolation('Traceback (most recent call last):\n', 'JSON')

    def test_blank_line(self):
        self.assertViolation('\n', 'JSON')

    def test_array(self):
        self.assertViolation(json.dumps([{'jsonrpc': '2.0', 'id': 1}]),
                             'object')

    def test_not_jsonrpc(self):
        self.assertViolation(json.dumps({'id': 1, 'result': OK}), '2.0')

    def test_no_id(self):
        self.assertViolation(line(result=OK), 'no id')

    def test_result_and_error(self):
        self.assertViolation(
            line(id=1, result=OK, error={'code': -32603, 'message': 'x'}),
            'either')

    def test_neither_result_nor_error(self):
        self.assertViolation(line(id=1), 'either')

    def test_unknown_id(self):
        self.assertViolation(line(id=2, result=OK), 'unknown id 2')

    def test_id_of_another_type(self):
        for other in ('1', True, 1.0, None):
            with self.subTest(id=other):
                self.assertViolation(line(id=other, result=OK), 'unknown id')

    def test_unknown_id_on_error(self):
        self.assertViolation(
            line(id=5, error={'code': -32003, 'message': 'x'}), 'unknown id')

    def test_null_id_error_answers_request_in_hand(self):
        with self.assertRaises(AppError) as caught:
            parse_response(
                line(id=None, error={'code': -32700, 'message': 'Parse'}),
                1, 'run')
        self.assertEqual(caught.exception.code, -32700)


class TestDescription(TestCase):

    def parse(self, result):
        return parse_response(line(id=1, result=result), 1, 'describe')

    def assertViolation(self, result, pattern=''):
        with self.assertRaisesRegex(ProtocolViolation, pattern):
            self.parse(result)

    def test_parse(self):
        description = self.parse(fake_app.DEFAULT_DESCRIBE)
        self.assertEqual(description.app.version, '1.0.0')
        self.assertEqual(len(description.commands), 10)
        self.assertIsNone(description.command('nope'))
        self.assertEqual(description.raw, fake_app.DEFAULT_DESCRIBE)

    def test_unknown_fields_ignored(self):
        result = describe_result(extra=1, commands=[command(extra=2)])
        self.assertEqual(len(self.parse(result).commands), 1)

    def test_version_checked_first(self):
        with self.assertRaises(UnsupportedVersion) as caught:
            self.parse({'protocol': 2})
        self.assertIn('accepts 1', str(caught.exception))

    def test_other_versions(self):
        for version in (0, 2, 99):
            with self.subTest(version=version):
                with self.assertRaises(UnsupportedVersion):
                    self.parse(describe_result(protocol=version))

    def test_version_not_integer(self):
        for version in ('1', 1.0, True, None):
            with self.subTest(version=version):
                with self.assertRaises(ProtocolViolation) as caught:
                    self.parse(describe_result(protocol=version))
                self.assertNotIsInstance(caught.exception,
                                         UnsupportedVersion)

    def test_not_object(self):
        self.assertViolation([1], 'describe result')

    def test_bad_app(self):
        self.assertViolation(describe_result(app='fake'), 'app')
        self.assertViolation(
            describe_result(app={'name': 'f', 'version': '1'}),
            'description')

    def test_bad_options(self):
        self.assertViolation(describe_result(options={}), 'options')

    def test_bad_commands(self):
        self.assertViolation(describe_result(commands={}), 'commands')
        self.assertViolation(describe_result(commands=['add']), 'Command')
        self.assertViolation(
            describe_result(commands=[command(name=None)]), 'name')

    def test_bad_command_fields(self):
        for field, value in (('description', None), ('inputs', []),
                             ('exclusive', None), ('exclusive', [['a', 1]]),
                             ('exclusive', ['a']), ('confirms', 'no'),
                             ('interactive', None)):
            with self.subTest(field=field, value=value):
                self.assertViolation(
                    describe_result(commands=[command(**{field: value})]),
                    field)


class TestOutcomes(TestCase):

    def parse(self, result):
        return parse_response(line(id=1, result=result), 1, 'run')

    def assertViolation(self, result, pattern=''):
        with self.assertRaisesRegex(ProtocolViolation, pattern):
            self.parse(result)

    def test_ok(self):
        self.assertEqual(self.parse({**OK, 'extra': 1}),
                         Ok('r', 's', []))

    def test_needs(self):
        needs = self.parse(NEEDS)
        self.assertIsInstance(needs, Needs)
        self.assertEqual(needs.issues[0].input, 'markup')
        self.assertIsNone(needs.issues[0].choices)
        self.assertIsNone(needs.issues[0].preview)
        self.assertEqual(needs.issues[0].raw, ISSUE)

    def test_not_object(self):
        self.assertViolation('ok', 'run result')

    def test_unknown_outcome(self):
        self.assertViolation({**OK, 'outcome': 'maybe'}, 'outcome')
        self.assertViolation({}, 'outcome')

    def test_bad_ok(self):
        self.assertViolation({**OK, 'result': 3}, 'result')
        self.assertViolation(
            {k: v for k, v in OK.items() if k != 'status'}, 'status')
        self.assertViolation({**OK, 'messages': None}, 'messages')
        self.assertViolation({**OK, 'messages': [1]}, 'messages')

    def test_bad_needs(self):
        self.assertViolation({**NEEDS, 'issues': []}, 'issues')
        self.assertViolation({**NEEDS, 'issues': None}, 'issues')
        self.assertViolation({**NEEDS, 'issues': ['markup']}, 'Issue')

    def test_bad_issues(self):
        no_input = {k: v for k, v in ISSUE.items() if k != 'input'}
        for issue, pattern in (
                ({**ISSUE, 'problem': 'wrong'}, 'problem'),
                (no_input, 'no input'),
                ({**ISSUE, 'input': None}, 'input name'),
                ({**ISSUE, 'problem': 'confirm'}, 'null'),
                ({**ISSUE, 'choices': 'a'}, 'choices'),
                ({**ISSUE, 'preview': 1}, 'preview'),
                ({**ISSUE, 'message': None}, 'message')):
            with self.subTest(issue=issue):
                self.assertViolation({**NEEDS, 'issues': [issue]}, pattern)


class TestErrors(TestCase):

    def parse(self, error):
        with self.assertRaises(AppError) as caught:
            parse_response(line(id=1, error=error), 1, 'run')
        return caught.exception

    def assertViolation(self, error, pattern=''):
        with self.assertRaisesRegex(ProtocolViolation, pattern):
            parse_response(line(id=1, error=error), 1, 'run')

    def test_classes(self):
        for code, cls in ((-32003, Cancelled), (-32004, Interactive),
                          (-32602, AppError), (-32601, AppError),
                          (-32600, AppError), (-32700, AppError),
                          (-32603, AppError), (-1, AppError)):
            with self.subTest(code=code):
                error = self.parse({'code': code, 'message': 'm'})
                self.assertIs(type(error), cls)
                self.assertEqual((error.code, error.message, str(error)),
                                 (code, 'm', 'm'))
                self.assertEqual(error.messages, [])

    def test_other_code_keeps_data(self):
        error = self.parse({'code': -32000, 'message': 'm', 'data': [1]})
        self.assertEqual(error.data, [1])
        self.assertEqual(error.messages, [])

    def test_messages(self):
        error = self.parse({'code': -32003, 'message': 'm',
                            'data': {'messages': ['a', 'b'], 'x': 1}})
        self.assertEqual(error.messages, ['a', 'b'])

    def test_incomplete(self):
        error = self.parse({'code': -32001, 'message': 'Use IDs',
                            'data': {'issues': [ISSUE]}})
        self.assertIsInstance(error, Incomplete)
        self.assertEqual(error.issues[0].message, 'Item')

    def test_failed(self):
        error = self.parse({'code': -32002, 'message': 'm', 'data': {
            'phase': 'prepare', 'type': 'OSError', 'messages': []}})
        self.assertIsInstance(error, Failed)
        self.assertTrue(error.nothing_happened)

    def test_bad_error(self):
        self.assertViolation('boom', 'object')
        self.assertViolation({'code': '-32002', 'message': 'm'}, 'integer')
        self.assertViolation({'code': True, 'message': 'm'}, 'integer')
        self.assertViolation({'code': -32003}, 'message')

    def test_data_required(self):
        for code in (-32001, -32002):
            with self.subTest(code=code):
                self.assertViolation({'code': code, 'message': 'm'}, 'data')

    def test_data_not_object(self):
        self.assertViolation({'code': -32003, 'message': 'm', 'data': [1]},
                             'data')

    def test_bad_messages(self):
        self.assertViolation({'code': -32004, 'message': 'm',
                              'data': {'messages': 'x'}}, 'messages')

    def test_bad_incomplete(self):
        self.assertViolation({'code': -32001, 'message': 'm',
                              'data': {'issues': []}}, 'issues')

    def test_bad_failed(self):
        self.assertViolation({'code': -32002, 'message': 'm', 'data': {
            'phase': 'later', 'type': 'E', 'messages': []}}, 'phase')
        self.assertViolation({'code': -32002, 'message': 'm', 'data': {
            'phase': 'execute', 'messages': []}}, 'type')
