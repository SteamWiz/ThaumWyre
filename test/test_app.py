import runpy
import subprocess
import sys
from unittest.mock import patch

from wizlib.test_case import WizLibTestCase

from thaumwyre import ThaumWyreApp


class TestApp(WizLibTestCase):

    def test_help(self):
        with self.patchout() as out:
            ThaumWyreApp.start('--help')
        out.seek(0)
        text = out.read()
        self.assertIn('usage: thaumwyre', text)
        self.assertIn('placeholder', text)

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
