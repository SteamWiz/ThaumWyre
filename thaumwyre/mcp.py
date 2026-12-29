"""The MCP server: an app's commands as MCP tools.

Needs the ``mcp`` extra (``pip install 'thaumwyre[mcp]'``). Built on the MCP
SDK's low-level :class:`mcp.server.lowlevel.Server`, because the tools come
from the app's ``describe`` at run time:

    async with AppProcess('busy', ['--config', 'busy.yml']) as process:
        server = AppServer(process, tools=['add', 'view'])
        await server.serve_stdio()

The tools are built once, from the ``describe`` at start-up
(:func:`build_tools`). Each call sends one ``run`` request through the
:class:`thaumwyre.process.AppProcess`, which serializes the calls, and maps
the response to a ``CallToolResult`` (:func:`outcome_result`,
:func:`error_result`). The call handler catches every exception, because an
exception becomes a JSON-RPC error that the model never sees. Cancellation
isn't caught: a call the client cancels gets no response, and the app
process is killed (and started again by the next call).

If the app can't be started again after a restart, that's final
(:class:`thaumwyre.process.AppStartFailed`): it's written to stderr, and
that call and every later one answer with an error saying so. The server
keeps running until the client closes the connection.
"""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from thaumwyre.command import UsageError
from thaumwyre.process import AppProcess, AppStartFailed
from thaumwyre.protocol import (
    AppError, Cancelled, Command, Description, Failed, Incomplete, Issue,
    Needs, Ok, SessionError)


#: The property for the protocol's ``confirm``, and the name used instead
#: when the command has an input called ``confirm``.
CONFIRM = 'confirm'
CONFIRM_CLASH = '_confirm'

NO_OUTPUT = '(no output)'
NEEDS = 'Needs more input before it can run:'
CALL_AGAIN = 'Call again with these filled in.'
MAY_HAVE_CHANGED = 'The command may have made changes.'
UNKNOWN_OUTCOME = 'The app stopped before answering; the result is unknown.'


@dataclass(frozen=True)
class AppTool:
    """A command offered as a tool. ``confirm`` is the name of the tool's
    confirmation property, or ``None`` if the command doesn't confirm."""

    command: Command
    tool: types.Tool
    confirm: str | None


# --- Tools ---


def build_tools(description: Description,
                names: Sequence[str] | None = None) -> dict[str, AppTool]:
    """The tools for the app's commands, by name: every command except the
    interactive ones, limited to ``names`` if given. A name in ``names``
    that isn't a command, or is an interactive one, raises
    :class:`UsageError`."""
    commands = {c.name: c for c in description.commands}
    if names is not None:
        unknown = [n for n in names if n not in commands]
        if unknown:
            raise UsageError(
                f"--tools: no such command: {', '.join(unknown)}")
        interactive = [n for n in names if commands[n].interactive]
        if interactive:
            raise UsageError(
                f"--tools: interactive commands can't be tools: "
                f"{', '.join(interactive)}")
    return {c.name: build_tool(c) for c in description.commands
            if not c.interactive and (names is None or c.name in names)}


def build_tool(command: Command) -> AppTool:
    """The tool for one command. The command's input schema is copied, not
    changed."""
    schema = copy.deepcopy(command.inputs)
    confirm = None
    sentences = [f"Use at most one of: {', '.join(group)}."
                 for group in command.exclusive]
    if command.confirms:
        properties = schema.setdefault('properties', {})
        confirm = CONFIRM_CLASH if CONFIRM in properties else CONFIRM
        properties[confirm] = {
            'type': 'boolean',
            'description': "true to go ahead after the preview"}
        sentences.append(
            f"Without `{confirm}: true` this returns a preview and asks for "
            f"confirmation; call again with `{confirm}: true` to go ahead.")
    text = '\n\n'.join(p for p in [command.description, *sentences] if p)
    tool = types.Tool(name=command.name, description=text,
                      input_schema=schema)
    return AppTool(command, tool, confirm)


# --- Results ---


def text_result(*texts: str, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(text=t) for t in texts],
        is_error=is_error)


def lines(*parts) -> str:
    """The non-empty parts, one per line."""
    return '\n'.join(p for p in parts if p)


def outcome_result(outcome: Ok | Needs,
                   confirm: str = CONFIRM) -> types.CallToolResult:
    """The result for an outcome of ``run``. ``confirm`` is the tool's name
    for the confirmation."""
    if isinstance(outcome, Ok):
        text = lines(*outcome.messages, outcome.result, outcome.status)
        return text_result(text or NO_OUTPUT)
    return issues_result(outcome.messages, NEEDS, outcome.issues, confirm,
                         CALL_AGAIN)


def issues_result(messages: list[str], heading: str, issues: list[Issue],
                  confirm: str, ending: str = '') -> types.CallToolResult:
    """An error result listing the issues, then the issues as JSON."""
    text = lines(*messages, heading,
                 *(issue_line(i, confirm) for i in issues), ending)
    data = json.dumps([i.raw for i in issues], indent=2, ensure_ascii=False)
    return text_result(text, data, is_error=True)


def issue_line(issue: Issue, confirm: str) -> str:
    """One issue as text: ``markup: missing (Item)``, ``state: invalid:
    ...``, or ``confirm: Done 1 item?`` and the preview, indented."""
    if issue.problem == 'missing':
        return f"{issue.input}: missing ({issue.message})"
    if issue.problem == 'invalid':
        return f"{issue.input}: invalid: {issue.message}"
    text = f"{confirm}: {issue.message}"
    if issue.preview:
        preview = '\n'.join('  ' + line
                            for line in issue.preview.splitlines())
        text += '\n' + preview
    return text


def error_result(error: AppError,
                 confirm: str = CONFIRM) -> types.CallToolResult:
    """The result for an error response from the app."""
    if isinstance(error, Incomplete):
        return issues_result(error.messages, error.message, error.issues,
                             confirm)
    if isinstance(error, Failed):
        changed = MAY_HAVE_CHANGED if error.phase == 'execute' else ''
        text = lines(*error.messages, f"{error.type}: {error.message}",
                     changed)
    elif isinstance(error, Cancelled):
        reason = f"Cancelled: {error.message}" if error.message \
            else 'Cancelled'
        text = lines(*error.messages, reason)
    else:
        text = lines(*error.messages, error.message) \
            or f"Error {error.code}"
    return text_result(text, is_error=True)


# --- The server ---


class AppServer:
    """An MCP server for the app in ``process``, which must have been
    started (its ``describe`` is the source of the tools). ``tools`` limits
    the tools to those commands (see :func:`build_tools`)."""

    def __init__(self, process: AppProcess,
                 tools: Sequence[str] | None = None):
        if process.description is None:
            raise ValueError("Start the app first")
        self.process = process
        self.tools = build_tools(process.description, tools)
        app = process.description.app
        self.server = Server(
            app.name, version=app.version, description=app.description,
            on_list_tools=self.list_tools, on_call_tool=self.call_tool)
        #: Why the app can't be started again, once that has happened.
        self.failure: str | None = None

    async def list_tools(self, ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[t.tool for t in self.tools.values()])

    async def call_tool(self, ctx, params) -> types.CallToolResult:
        """Run the command. Catches every exception, but not cancellation."""
        try:
            return await self._call(params.name, params.arguments)
        except AppStartFailed as error:
            if self.failure is None:
                print(f"thaumwyre: {error}", file=sys.stderr, flush=True)
            self.failure = str(error)
            return text_result(f"The app can't be started: {error}",
                               is_error=True)
        except Exception as error:
            return text_result(
                f"ThaumWyre failed: {type(error).__name__}: {error}",
                is_error=True)

    async def _call(self, name, arguments) -> types.CallToolResult:
        tool = self.tools.get(name)
        if tool is None:
            return text_result(f"Unknown tool: {name}", is_error=True)
        inputs = dict(arguments or {})
        confirm = None
        if tool.confirm is not None:
            confirm = inputs.pop(tool.confirm, None)
            if confirm is not None and not isinstance(confirm, bool):
                return text_result(
                    f"{tool.confirm} must be true or false", is_error=True)
        label = tool.confirm or CONFIRM
        try:
            outcome = await self.process.run(tool.command.name, inputs,
                                             confirm)
        except AppError as error:
            return error_result(error, label)
        except SessionError as error:
            return text_result(lines(UNKNOWN_OUTCOME, str(error)),
                               is_error=True)
        return outcome_result(outcome, label)

    async def serve(self, read_stream, write_stream):
        """Serve one MCP connection over the streams, until the client
        closes it."""
        await self.server.run(read_stream, write_stream,
                              self.server.create_initialization_options())

    async def serve_stdio(self):
        """Serve MCP on ThaumWyre's stdin and stdout."""
        async with stdio_server() as (read_stream, write_stream):
            await self.serve(read_stream, write_stream)
