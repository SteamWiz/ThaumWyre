import json

from wizlib.command import WizCommand
from wizlib.inputs import Input


class UsageError(Exception):
    """The command line is wrong."""


class ThaumWyreCommand(WizCommand):
    """Base class for ThaumWyre's commands. Commands are added as modules in
    this directory."""


class AppCommand(ThaumWyreCommand):
    """A command that runs an app. ThaumWyre's options come before the app's
    name, and everything after it is the app's command line, passed through
    unchanged (like ``env`` or ``sudo``)."""

    app_argv: list[str] = Input(
        rest=True, name='app',
        help="the app (on PATH, or a path) and its arguments, which are "
             "passed to it unchanged")

    def prepare(self):
        super().prepare()
        self.app_name, self.app_args = self.split_app()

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
