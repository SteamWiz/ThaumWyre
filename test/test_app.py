import json
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from wizlib.test_case import WizLibTestCase

from thaumwyre import ThaumWyreApp

from test import fake_app


FAKE = [sys.executable, str(Path(fake_app.__file__))]


class TestApp(WizLibTestCase):

    def test_help(self):
        with self.patchout() as out:
            ThaumWyreApp.start('--help')
        out.seek(0)
        text = out.read()
        self.assertIn('usage: thaumwyre', text)
        self.assertIn('describe', text)

    def test_command_help(self):
        for command, options in [
                ('describe', []),
                ('run', ['--command', '--inputs', '--confirm', '--stream']),
                ('mcp', ['--tools', '--timeout', '--fresh'])]:
            with self.subTest(command=command), self.patchout() as out:
                ThaumWyreApp.start(command, '--help')
                text = out.getvalue()
                self.assertIn(f"usage: thaumwyre {command}", text)
                self.assertIn('[app ...]', text)
                for option in options:
                    self.assertIn(option, text)

    def test_main_module(self):
        with self.patchout() as out, \
                patch('sys.argv', ['thaumwyre', '--help']):
            runpy.run_module('thaumwyre', run_name='__main__')
        out.seek(0)
        self.assertIn('usage: thaumwyre', out.read())

    def test_help_exits_zero(self):
        result = subprocess.run(
            [sys.executable, '-m', 'thaumwyre', '--help'],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('usage: thaumwyre', result.stdout)


class TestProtocolMode(WizLibTestCase):
    """thaumwyre with no command speaks the app protocol, with mcp marked
    interactive so that it isn't offered, and refused by run."""

    def test_describe_marks_mcp_interactive(self):
        response, = self.protocol(
            ThaumWyreApp, {'jsonrpc': '2.0', 'id': 1, 'method': 'describe'})
        commands = {c['name']: c for c in response['result']['commands']}
        self.assertEqual(sorted(commands), ['describe', 'mcp', 'run'])
        offered = sorted(n for n, c in commands.items()
                         if not c['interactive'])
        self.assertEqual(offered, ['describe', 'run'])
        self.assertTrue(ThaumWyreApp.base.family_member(
            'name', 'mcp').interactive)

    def test_run_refuses_mcp(self):
        response, = self.protocol(ThaumWyreApp, {
            'jsonrpc': '2.0', 'id': 1, 'method': 'run',
            'params': {'command': 'mcp', 'inputs': {'app': FAKE}}})
        self.assertEqual(response['error']['code'], -32004)

    def test_run_describe(self):
        for app in (FAKE, ['--', *FAKE]):
            with self.subTest(app=app):
                response, = self.protocol(ThaumWyreApp, {
                    'jsonrpc': '2.0', 'id': 1, 'method': 'run',
                    'params': {'command': 'describe',
                               'inputs': {'app': app}}})
                result = response['result']
                self.assertEqual(result['outcome'], 'ok')
                self.assertEqual(json.loads(result['result']),
                                 fake_app.DEFAULT_DESCRIBE)

    def test_subprocess(self):
        request = json.dumps(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'describe'}) + '\n'
        result = subprocess.run(
            [sys.executable, '-m', 'thaumwyre'], input=request,
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = json.loads(result.stdout)['result']['commands']
        self.assertEqual({c['name']: c['interactive'] for c in commands},
                         {'describe': False, 'mcp': True, 'run': False})
