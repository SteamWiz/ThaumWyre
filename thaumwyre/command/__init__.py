from wizlib.command import WizCommand


class ThaumWyreCommand(WizCommand):
    """Base class for ThaumWyre's commands. Commands are added as modules in
    this directory; there are none yet."""

    # No default command yet: WizLib needs the attribute to build its parser.
    default = None
