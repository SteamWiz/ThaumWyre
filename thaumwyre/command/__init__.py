import json
from argparse import REMAINDER

from wizlib.command import WizCommand


class UsageError(Exception):
    """The command line is wrong."""


class ThaumWyreCommand(WizCommand):
    """Base class for ThaumWyre's commands. Commands are added as modules in
    this directory."""

    # No default command: WizLib needs the attribute to build its parser.
    default = None


class AppCommand(ThaumWyreCommand):
    """A command that runs an app. ThaumWyre's options come before the app's
    name, and everything after it is the app's command line, passed through
    unchanged (like ``env`` or ``sudo``)."""

    @classmethod
    def add_args(cls, parser):
        parser.add_argument(
            'app_argv', nargs=REMAINDER, metavar='APP [ARGS...]',
            help="the app (on PATH, or a path) and its arguments, which are "
                 "passed to it unchanged")

    def split_app(self) -> tuple[str, list[str]]:
        """The app and its arguments. A ``--`` right before the app's name
        is ThaumWyre's, and dropped; anything after the name is the app's."""
        argv = list(self.app_argv)
        if argv[:1] == ['--']:
            argv = argv[1:]
        if not argv:
            raise UsageError("Name the app to run")
        return argv[0], argv[1:]


def to_json(value) -> str:
    """Output as JSON, ending with a line feed."""
    return json.dumps(value, indent=2, ensure_ascii=False) + '\n'
