"""The MCP server (thaumwyre.mcp) over the fake app (test/fake_app.py),
through the MCP SDK's public Client: in-process, and over stdio with
``thaumwyre mcp`` as a subprocess."""

import io
import json
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import anyio
from mcp import Client, StdioServerParameters
from mcp.shared.memory import create_client_server_memory_streams

from thaumwyre import ThaumWyreApp
from thaumwyre import mcp as thaumwyre_mcp
from thaumwyre.command import UsageError
from thaumwyre.mcp import (
    CALL_AGAIN, NEEDS, NO_OUTPUT, UNKNOWN_OUTCOME, AppServer, build_tools,
    error_result)
from thaumwyre.process import AppProcess, AppStartFailed
from thaumwyre.protocol import AppError, Cancelled, parse_description

from test import fake_app


FAKE_APP = str(Path(fake_app.__file__))
ROOT = Path(__file__).parent.parent

# No test may take longer than this many seconds.
DEADLINE = 60


def command(name, description='', inputs=None, exclusive=(),
            confirms=False, interactive=False):
    return {'name': name, 'description': description,
            'inputs': inputs or {'type': 'object', 'properties': {}},
            'exclusive': [list(g) for g in exclusive],
            'confirms': confirms, 'interactive': interactive}


def ok(text):
    return {'result': {'outcome': 'ok', 'result': text, 'status': None,
                       'messages': []}}


PICK_INPUTS = {
    'type': 'object',
    'properties': {name: {'type': 'string'}
                   for name in ('fixed', 'format', 'jinja', 'list', 'one',
                                'two')},
}

TOGGLE_INPUTS = {
    'type': 'object',
    'properties': {'confirm': {'type': 'string',
                               'description': "The app's own input"}},
}

# Commands for the tool list and the mappings DEFAULT_SCRIPT doesn't have.
SCRIPT = {
    'describe': dict(fake_app.DEFAULT_DESCRIBE, commands=[
        command('pick', 'Pick a format.', PICK_INPUTS,
                exclusive=[['fixed', 'format', 'jinja', 'list'],
                           ['one', 'two']]),
        command('toggle', 'Toggle it.', TOGGLE_INPUTS, confirms=True),
        command('bare', '', {'type': 'object'}, confirms=True),
        command('bad-params', 'Answer -32602'),
        command('not-really', 'Answer -32004'),
        command('cancel-quietly', 'Cancel with no message'),
        command('edit', 'Edit in an editor', interactive=True),
    ]),
    'commands': {
        'pick': ok('picked'),
        'toggle': ok('toggled'),
        'bare': ok('bare'),
        'bad-params': {'error': {'code': -32602,
                                 'message': 'Unknown input: x'}},
        'not-really': {'error': {
            'code': -32004, 'message': 'not-really needs a person',
            'data': {'messages': ['Opening an editor']}}},
        'cancel-quietly': {'error': {
            'code': -32003, 'message': '',
            'data': {'messages': ['Looked around']}}},
        'edit': ok('edited'),
    },
}

# Starts the fake app the first time, and fails every later time.
ONCE = """\
import os, sys
marker = sys.argv[1]
if os.path.exists(marker):
    sys.exit('once: not again')
open(marker, 'w').close()
sys.argv = [sys.argv[2], *sys.argv[3:]]
exec(open(sys.argv[0]).read())
"""


class McpTestCase(TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.record = self.dir / 'requests.jsonl'
        self.stderr = open(self.dir / 'stderr.txt', 'w+', encoding='utf-8')

    def tearDown(self):
        self.stderr.close()
        self.tmp.cleanup()

    def script(self, script=SCRIPT):
        path = self.dir / 'script.json'
        path.write_text(json.dumps(script), encoding='utf-8')
        return ['--script', str(path)]

    def fake(self, *args, **kwargs):
        """An AppProcess for the fake app, recording its requests."""
        kwargs.setdefault('stderr', self.stderr)
        kwargs.setdefault('timeout', 10)
        return AppProcess(sys.executable,
                          [FAKE_APP, '--record', str(self.record), *args],
                          **kwargs)

    def requests(self, method='run'):
        """The params of the requests with the method the fake app got."""
        if not self.record.exists():
            return []
        lines = self.record.read_text(encoding='utf-8').splitlines()
        requests = [json.loads(line) for line in lines]
        return [r.get('params') for r in requests if r['method'] == method]

    def run_async(self, function, *args):
        """Run an async function with a deadline, so no test can hang."""
        async def main():
            with anyio.fail_after(DEADLINE):
                return await function(*args)
        return anyio.run(main)

    def connect(self, check, *args, tools=None, mode='auto', **kwargs):
        """Start the fake app with ``args``, serve it, and call
        ``check(client, process)`` with an in-process Client."""
        async def main():
            async with self.fake(*args, **kwargs) as process:
                server = AppServer(process, tools)
                async with Client(server.server, raise_exceptions=True,
                                  mode=mode) as client:
                    return await check(client, process)
        return self.run_async(main)

    def call(self, name, arguments=None, *args, **kwargs):
        """One call to a tool."""
        async def check(client, process):
            return await client.call_tool(name, arguments)
        return self.connect(check, *args, **kwargs)

    def tools(self, *args, **kwargs):
        """The tools listed, by name."""
        async def check(client, process):
            return (await client.list_tools()).tools
        return {t.name: t for t in self.connect(check, *args, **kwargs)}

    def assertText(self, result, *texts, is_error):
        self.assertEqual([c.text for c in result.content], list(texts))
        self.assertEqual(result.is_error, is_error)


class TestTools(McpTestCase):

    def test_default_tools(self):
        tools = self.tools()
        self.assertEqual(list(tools), [
            'echo', 'ok', 'ok-empty', 'add', 'done', 'incomplete',
            'fail-prepare', 'fail-execute', 'cancel'])
        add = tools['add']
        self.assertEqual(add.description, 'Add an item')
        self.assertEqual(add.input_schema, fake_app.MARKUP_INPUTS)

    def test_tools_option(self):
        tools = self.tools(tools=['done', 'ok'])
        self.assertEqual(list(tools), ['ok', 'done'])

    def test_exclusive_sentences(self):
        pick = self.tools(*self.script())['pick']
        self.assertEqual(pick.description, (
            'Pick a format.\n\n'
            'Use at most one of: fixed, format, jinja, list.\n\n'
            'Use at most one of: one, two.'))
        self.assertEqual(pick.input_schema, PICK_INPUTS)

    def test_confirm_property(self):
        done = self.tools()['done']
        self.assertEqual(done.description, (
            'Mark items done\n\n'
            'Without `confirm: true` this returns a preview and asks for '
            'confirmation; call again with `confirm: true` to go ahead.'))
        self.assertEqual(done.input_schema['properties']['confirm']['type'],
                         'boolean')
        self.assertNotIn('required', done.input_schema)

    def test_confirm_clash(self):
        tools = self.tools(*self.script())
        toggle = tools['toggle']
        self.assertIn('`_confirm: true`', toggle.description)
        self.assertNotIn('`confirm: true`', toggle.description)
        properties = toggle.input_schema['properties']
        self.assertEqual(properties['confirm'],
                         TOGGLE_INPUTS['properties']['confirm'])
        self.assertEqual(properties['_confirm']['type'], 'boolean')
        # A command with no description and no properties
        bare = tools['bare']
        self.assertTrue(bare.description.startswith('Without `confirm'))
        self.assertEqual(list(bare.input_schema['properties']), ['confirm'])

    def test_schema_not_changed(self):
        description = parse_description(SCRIPT['describe'])
        build_tools(description)
        self.assertEqual(description.command('toggle').inputs, TOGGLE_INPUTS)
        self.assertEqual(description.command('bare').inputs,
                         {'type': 'object'})

    def test_tools_unknown(self):
        description = parse_description(fake_app.DEFAULT_DESCRIBE)
        with self.assertRaisesRegex(UsageError, 'no such command: nope, x'):
            build_tools(description, ['ok', 'nope', 'x'])

    def test_tools_interactive(self):
        description = parse_description(fake_app.DEFAULT_DESCRIBE)
        with self.assertRaisesRegex(UsageError, 'interactive.*: edit'):
            build_tools(description, ['ok', 'edit'])

    def test_server_needs_started_app(self):
        with self.assertRaisesRegex(ValueError, 'Start the app'):
            AppServer(self.fake())

    def test_legacy_mode(self):
        tools = self.tools(mode='legacy')
        self.assertIn('done', tools)


class TestCalls(McpTestCase):

    def test_ok(self):
        result = self.call('ok')
        self.assertText(result, 'Saved\nPhone mom\nAdded 1 item',
                        is_error=False)
        self.assertIsNone(result.structured_content)

    def test_ok_empty(self):
        self.assertText(self.call('ok-empty'), NO_OUTPUT, is_error=False)

    def test_arguments_are_inputs(self):
        result = self.call('echo', {'a': 1, 'b': [2]})
        self.assertEqual(json.loads(result.content[0].text),
                         {'command': 'echo', 'inputs': {'a': 1, 'b': [2]}})

    def test_no_arguments(self):
        self.call('ok', None)
        self.assertEqual(self.requests(), [{'command': 'ok', 'inputs': {}}])

    def test_needs(self):
        result = self.call('add', {'state': 'later'})
        issues = fake_app.DEFAULT_SCRIPT['commands']['add'][0]['result']
        self.assertText(result, '\n'.join([
            NEEDS,
            'markup: missing (Item)',
            "state: invalid: 'later' is not one of done, todo",
            CALL_AGAIN]),
            json.dumps(issues['issues'], indent=2), is_error=True)

    def test_needs_confirm_then_confirm(self):
        async def check(client, process):
            first = await client.call_tool('done', {})
            second = await client.call_tool('done', {'confirm': True})
            return first, second
        first, second = self.connect(check)
        self.assertText(first, '\n'.join([
            'Selected 1 item', NEEDS, 'confirm: Done 1 item?',
            '  Phone mom', CALL_AGAIN]),
            json.dumps([fake_app.CONFIRM_ISSUE], indent=2), is_error=True)
        self.assertText(second, 'Review PR', is_error=False)
        self.assertEqual(self.requests(), [
            {'command': 'done', 'inputs': {}},
            {'command': 'done', 'inputs': {}, 'confirm': True}])

    def test_confirm_false(self):
        self.call('done', {'confirm': False})
        self.assertEqual(self.requests(), [
            {'command': 'done', 'inputs': {}, 'confirm': False}])

    def test_confirm_not_boolean(self):
        result = self.call('done', {'confirm': 'yes'})
        self.assertText(result, 'confirm must be true or false',
                        is_error=True)
        self.assertEqual(self.requests(), [])

    def test_confirm_clash(self):
        self.call('toggle', {'confirm': 'mine', '_confirm': True},
                  *self.script())
        self.assertEqual(self.requests(), [
            {'command': 'toggle', 'inputs': {'confirm': 'mine'},
             'confirm': True}])

    def test_no_confirm_property_for_other_commands(self):
        self.call('ok', {'confirm': True})
        self.assertEqual(self.requests(), [
            {'command': 'ok', 'inputs': {'confirm': True}}])

    def test_incomplete(self):
        result = self.call('incomplete')
        self.assertText(result, '\n'.join([
            'Selected by position; resubmit with filter ["id:A003KP"] to '
            'confirm',
            'confirm: Done 1 item?', '  Phone mom']),
            json.dumps([fake_app.CONFIRM_ISSUE], indent=2), is_error=True)

    def test_failed_prepare(self):
        self.assertText(self.call('fail-prepare'),
                        "FileNotFoundError: Can't read config",
                        is_error=True)

    def test_failed_execute(self):
        self.assertText(self.call('fail-execute'), '\n'.join([
            'Writing tasks',
            "PermissionError: Permission denied: "
            "'/home/sam/.busy/tasks.psv'",
            'The command may have made changes.']), is_error=True)

    def test_cancelled(self):
        self.assertText(self.call('cancel'),
                        'Cancelled: No items selected', is_error=True)

    def test_cancelled_without_message(self):
        self.assertText(self.call('cancel-quietly', {}, *self.script()),
                        'Looked around\nCancelled', is_error=True)

    def test_other_error(self):
        self.assertText(self.call('bad-params', {'x': 1}, *self.script()),
                        'Unknown input: x', is_error=True)

    def test_interactive_error(self):
        self.assertText(self.call('not-really', {}, *self.script()),
                        'Opening an editor\nnot-really needs a person',
                        is_error=True)

    def test_error_without_message(self):
        result = error_result(AppError(-32099, ''))
        self.assertText(result, 'Error -32099', is_error=True)
        result = error_result(Cancelled(-32003, '', {}))
        self.assertText(result, 'Cancelled', is_error=True)

    def test_unknown_tool(self):
        self.assertText(self.call('edit'), 'Unknown tool: edit',
                        is_error=True)
        self.assertText(self.call('ok', tools=['done']),
                        'Unknown tool: ok', is_error=True)
        self.assertEqual(self.requests(), [])

    def test_crash(self):
        async def check(client, process):
            crashed = await client.call_tool('ok')
            return crashed, process.starts, process.pid
        crashed, starts, pid = self.connect(check, '--crash-after', '1')
        self.assertText(crashed, UNKNOWN_OUTCOME + '\n'
                        "The app's stdout ended before a response",
                        is_error=True)
        self.assertEqual(starts, 2)  # Restarted
        self.assertIsNotNone(pid)

    def test_timeout(self):
        async def check(client, process):
            timed_out = await client.call_tool('ok')
            return timed_out, process.starts
        result, starts = self.connect(
            check, '--slow', '5', '--misbehave-after', '1', timeout=0.5)
        self.assertText(result, UNKNOWN_OUTCOME + '\n'
                        "The app didn't answer within 0.5 s", is_error=True)
        self.assertEqual(starts, 2)

    def test_client_cancels(self):
        async def check(client, process):
            pid = process.pid
            with anyio.move_on_after(0.5) as scope:
                await client.call_tool('ok')
            self.assertTrue(scope.cancelled_caught)
            await anyio.sleep(0.5)
            self.assertIsNone(process.pid)  # Killed
            # The next call starts a new process (slow too, but in time).
            after = await client.call_tool('ok-empty')
            self.assertNotEqual(process.pid, pid)
            return after
        after = self.connect(check, '--slow', '2', '--misbehave-after', '1')
        self.assertText(after, NO_OUTPUT, is_error=False)

    def test_calls_are_serialized(self):
        async def check(client, process):
            results = []

            async def one(name):
                results.append(await client.call_tool(name))
            async with anyio.create_task_group() as tasks:
                for name in ('ok', 'ok-empty', 'ok'):
                    tasks.start_soon(one, name)
            return results
        results = self.connect(check, '--slow', '0.2')
        self.assertEqual(len(results), 3)
        self.assertFalse(any(r.is_error for r in results))
        self.assertEqual(len(self.requests()), 3)

    def test_unexpected_exception(self):
        async def check(client, process):
            with patch.object(process, 'run',
                              side_effect=RuntimeError('oops')):
                return await client.call_tool('ok')
        self.assertText(self.connect(check),
                        'ThaumWyre failed: RuntimeError: oops',
                        is_error=True)

    def test_app_cant_start_again(self):
        once = self.dir / 'once.py'
        once.write_text(ONCE, encoding='utf-8')
        marker = self.dir / 'started'

        async def main():
            process = AppProcess(
                sys.executable, [str(once), str(marker), FAKE_APP,
                                 '--crash-after', '1'],
                stderr=self.stderr, timeout=10)
            async with process:
                server = AppServer(process)
                async with Client(server.server,
                                  raise_exceptions=True) as client:
                    return (await client.call_tool('ok'), server.failure)
        with patch('sys.stderr', io.StringIO()):
            result, failure = self.run_async(main)
        self.assertTrue(result.is_error)
        self.assertIn("The app can't be started: ", result.content[0].text)
        self.assertIn('failed to start 3 times', failure)


class TestCommandInProcess(McpTestCase):
    """thaumwyre mcp in-process, for coverage, with ThaumWyre's stdio
    replaced by in-memory streams that an MCP Client drives."""

    def start(self, check, *args):
        """Run thaumwyre in-process with a Client calling ``check(client)``
        over its "stdio": (exit status, stderr, check's result)."""
        results = []

        @asynccontextmanager
        async def stdio_server():
            async with create_client_server_memory_streams() as streams:
                client_streams, server_streams = streams

                @asynccontextmanager
                async def transport():
                    yield client_streams

                async def drive():
                    async with Client(transport()) as client:
                        results.append(await check(client))
                    await client_streams[1].aclose()
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(drive)
                    yield server_streams

        err = io.StringIO()
        status = 0
        with patch.object(thaumwyre_mcp, 'stdio_server', stdio_server), \
                patch('sys.stderr', err):
            try:
                ThaumWyreApp.start('mcp', *args)
            except SystemExit as exit:
                status = exit.code
        return status, err.getvalue(), results[0] if results else None

    def test_serve(self):
        async def check(client):
            tools = (await client.list_tools()).tools
            result = await client.call_tool('ok')
            return [t.name for t in tools], result
        status, err, (tools, result) = self.start(
            check, '--tools', 'ok, done,', '--fresh', '--timeout', '5',
            sys.executable, FAKE_APP, '--record', str(self.record))
        self.assertEqual(status, 0, err)
        self.assertEqual(tools, ['ok', 'done'])
        self.assertFalse(result.is_error)
        self.assertEqual(len(self.requests('describe')), 2)

    def test_app_cant_start_again(self):
        once = self.dir / 'once.py'
        once.write_text(ONCE, encoding='utf-8')

        async def check(client):
            return [await client.call_tool('ok') for _ in range(2)]
        status, err, results = self.start(
            check, sys.executable, str(once), str(self.dir / 'm'),
            FAKE_APP, '--crash-after', '1')
        self.assertEqual(status, 0, err)
        self.assertEqual(err.count('thaumwyre: '), 1)
        self.assertIn('failed to start 3 times', err)
        for result in results:
            self.assertTrue(result.is_error)
            self.assertIn("The app can't be started: ",
                          result.content[0].text)

    def test_unknown_tool_name(self):
        status, err, _ = self.start(None, '--tools', 'nope',
                                    sys.executable, FAKE_APP)
        self.assertEqual(status, 1)
        self.assertIn('no such command: nope', err)

    def test_app_not_found(self):
        status, err, _ = self.start(None, 'no-such-app-here')
        self.assertEqual(status, 1)
        self.assertIn('App not found', err)

    def test_command_line_errors(self):
        for args, message in [
                (['--tools', ' ,', 'app'], 'names no commands'),
                (['--timeout', '0', 'app'], 'more than 0'),
                ([], 'Name the app')]:
            status, err, _ = self.start(None, *args)
            self.assertEqual(status, 1, args)
            self.assertIn(message, err)

    def test_thaumwyre_itself_without_mcp(self):
        """ThaumWyre's own protocol mode marks mcp interactive, so serving
        ThaumWyre offers describe and run only, and --tools mcp is an
        error."""
        thaumwyre = [sys.executable, '-m', 'thaumwyre']

        async def check(client):
            return sorted(t.name for t in (await client.list_tools()).tools)
        status, err, tools = self.start(check, *thaumwyre)
        self.assertEqual(status, 0, err)
        self.assertEqual(tools, ['describe', 'run'])
        status, err, _ = self.start(None, '--tools', 'mcp', *thaumwyre)
        self.assertEqual(status, 1)
        self.assertIn("interactive commands can't be tools: mcp", err)

    def test_without_the_extra(self):
        with patch.dict(sys.modules, {'thaumwyre.mcp': None}):
            status, err, _ = self.start(None, 'app')
        self.assertEqual(status, 1)
        self.assertIn("pip install 'thaumwyre[mcp]'", err)


class TestStdio(McpTestCase):
    """thaumwyre mcp as a subprocess, over stdio."""

    def server(self, *args, app_args=()):
        return StdioServerParameters(
            command=sys.executable,
            args=['-m', 'thaumwyre', 'mcp', *args, sys.executable,
                  FAKE_APP, '--record', str(self.record), *app_args],
            cwd=str(ROOT))

    def session(self, check, *args, mode='auto', app_args=()):
        async def main():
            async with Client(self.server(*args, app_args=app_args),
                              mode=mode) as client:
                return await check(client)
        return self.run_async(main)

    def smoke(self, mode):
        async def check(client):
            tools = (await client.list_tools()).tools
            result = await client.call_tool('add', {'markup': 'Phone mom'})
            return client.protocol_version, [t.name for t in tools], result
        return self.session(check, mode=mode)

    def test_legacy(self):
        version, tools, result = self.smoke('legacy')
        self.assertEqual(version, '2025-11-25')
        self.assertIn('add', tools)
        self.assertNotIn('edit', tools)
        self.assertTrue(result.is_error)
        self.assertTrue(result.content[0].text.startswith(NEEDS))

    def test_current(self):
        version, tools, result = self.smoke('auto')
        self.assertEqual(version, '2026-07-28')
        self.assertIn('add', tools)
        self.assertTrue(result.is_error)
        self.assertEqual(self.requests(), [
            {'command': 'add', 'inputs': {'markup': 'Phone mom'}}])

    def test_initialize_2024_11_05(self):
        process = subprocess.Popen(
            [sys.executable, '-m', 'thaumwyre', 'mcp', sys.executable,
             FAKE_APP], cwd=ROOT, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            process.stdin.write(json.dumps({
                'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                'params': {'protocolVersion': '2024-11-05',
                           'capabilities': {},
                           'clientInfo': {'name': 'test',
                                          'version': '1'}}}) + '\n')
            process.stdin.flush()
            response = json.loads(process.stdout.readline())
        finally:
            process.stdin.close()
            process.wait(DEADLINE)
            process.stdout.close()
        self.assertEqual(response['result']['protocolVersion'],
                         '2024-11-05')
        self.assertEqual(response['result']['serverInfo']['name'], 'fake')
        self.assertEqual(process.returncode, 0)

    def test_timeout(self):
        async def check(client):
            first = await client.call_tool('ok')
            started = time.monotonic()
            second = await client.call_tool('ok')
            seconds = time.monotonic() - started
            third = await client.call_tool('ok-empty')
            return first, second, seconds, third
        # The fake app answers describe and one call, then is slow.
        first, second, seconds, third = self.session(
            check, '--timeout', '1',
            app_args=['--slow', '20', '--misbehave-after', '2'])
        self.assertFalse(first.is_error)
        self.assertTrue(second.is_error)
        self.assertTrue(second.content[0].text.startswith(UNKNOWN_OUTCOME))
        self.assertLess(seconds, 10)
        self.assertText(third, NO_OUTPUT, is_error=False)

    def test_fresh(self):
        async def check(client):
            for _ in range(2):
                await client.call_tool('ok')
        self.session(check, '--fresh')
        self.assertEqual(len(self.requests('describe')), 3)

    def test_not_fresh(self):
        async def check(client):
            for _ in range(2):
                await client.call_tool('ok')
        self.session(check)
        self.assertEqual(len(self.requests('describe')), 1)
