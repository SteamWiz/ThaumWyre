import anyio

from thaumwyre.command import AppCommand, UsageError
from thaumwyre.process import DEFAULT_TIMEOUT, AppProcess


class McpCommand(AppCommand):
    """Serve the app's commands as tools of a local MCP server, over stdio,
    until the client closes the connection. Needs the mcp extra."""

    name = 'mcp'

    #: Long-running, and its stdin and stdout belong to MCP: not for a
    #: protocol mode of ThaumWyre's own.
    interactive = True

    @classmethod
    def add_args(cls, parser):
        parser.add_argument(
            '--tools', metavar='COMMAND,...',
            help="offer only these commands as tools (comma-separated)")
        parser.add_argument(
            '--timeout', type=float, default=DEFAULT_TIMEOUT,
            metavar='SECONDS',
            help=f"the most seconds one call may take (default "
                 f"{DEFAULT_TIMEOUT}); then the app is restarted")
        parser.add_argument(
            '--fresh', action='store_true',
            help="start a new app process for every call")
        super().add_args(parser)

    @AppCommand.wrap
    def execute(self):
        app, args = self.split_app()
        tools = self.parse_tools()
        if not self.timeout > 0:
            raise UsageError("--timeout must be more than 0")
        try:
            import thaumwyre.mcp as mcp
        except ImportError as error:
            raise UsageError(
                f"thaumwyre mcp needs the mcp extra "
                f"(pip install 'thaumwyre[mcp]'): {error}")
        anyio.run(self.serve, mcp, app, args, tools)

    def parse_tools(self) -> list[str] | None:
        if self.tools is None:
            return None
        names = [n.strip() for n in self.tools.split(',') if n.strip()]
        if not names:
            raise UsageError("--tools names no commands")
        return names

    async def serve(self, mcp, app, args, tools):
        async with AppProcess(app, args, timeout=self.timeout,
                              fresh=self.fresh) as process:
            server = mcp.AppServer(process, tools)
            await server.serve_stdio()
