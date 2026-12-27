from wizlib.app import WizApp

from thaumwyre.command import ThaumWyreCommand


DESCRIPTION = (
    "Runs programs that speak the WizLib app protocol as servers, "
    "MCP first. This release is a placeholder: there are no commands yet.")


class ThaumWyreApp(WizApp):

    base = ThaumWyreCommand
    name = 'thaumwyre'
    handlers = []

    @classmethod
    def initialize(cls):
        super().initialize()
        cls.parser.description = DESCRIPTION
