from wizlib.app import WizApp

from thaumwyre.command import ThaumWyreCommand


DESCRIPTION = (
    "Runs programs that speak the WizLib app protocol as servers, "
    "MCP first: mcp serves an app's commands as MCP tools over stdio; "
    "describe and run check an app by hand. "
    "ThaumWyre's options come before the app's name; everything after it "
    "is passed to the app.")


class ThaumWyreApp(WizApp):

    base = ThaumWyreCommand
    name = 'thaumwyre'
    handlers = []

    @classmethod
    def initialize(cls):
        super().initialize()
        cls.parser.description = DESCRIPTION
