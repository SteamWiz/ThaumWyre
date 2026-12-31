from wizlib.app import WizApp

from thaumwyre.command import ThaumWyreCommand


class ThaumWyreApp(WizApp):
    """Runs programs that speak the WizLib app protocol as servers, MCP
    first: mcp serves an app's commands as MCP tools over stdio; describe
    and run check an app by hand. ThaumWyre's options come before the app's
    name; everything after it is passed to the app."""

    base = ThaumWyreCommand
    name = 'thaumwyre'
    handlers = []
