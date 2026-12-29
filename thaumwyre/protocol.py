"""Client side of the WizLib app protocol, version 1.

Written against WizLib's protocol specification page (``docs/protocol.md``
in SteamWiz/WizLib), not against WizLib's code: nothing here imports
WizLib.

The module is pure and doesn't do any I/O. A :class:`Client` builds request
lines for the caller to write to the app's stdin and turns the lines the
caller reads from the app's stdout into Python values:

    client = Client()
    request = client.describe()
    app.stdin.write(request.line)
    description = client.receive(app.stdout.readline())
    request = client.run('add', {'markup': 'Phone mom'})
    app.stdin.write(request.line)
    outcome = client.receive(app.stdout.readline())

Results are returned and errors are raised:

- ``describe`` returns a :class:`Description`, after checking that the
  app's protocol version is one of :data:`SUPPORTED_VERSIONS`.
- ``run`` returns :class:`Ok` or :class:`Needs`.
- An error response raises :class:`AppError`, or the subclass for its code
  (:class:`Incomplete`, :class:`Failed`, :class:`Cancelled`,
  :class:`Interactive`). The app is still fine and the session goes on.
- Anything that isn't a valid response to the request in hand raises
  :class:`ProtocolViolation` (or :class:`UnsupportedVersion`), and the end
  of the app's stdout raises :class:`AppExited`. Both are
  :class:`SessionError`: the session can't go on, and the outcome of the
  request is unknown.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


#: The protocol versions this client accepts.
SUPPORTED_VERSIONS = frozenset({1})

JSONRPC = '2.0'

# Standard JSON-RPC error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

# Error codes the protocol adds for run
INCOMPLETE = -32001
FAILED = -32002
CANCELLED = -32003
INTERACTIVE = -32004

PROBLEMS = ('missing', 'invalid', 'confirm')
PHASES = ('prepare', 'execute')


# --- Exceptions ---


class SessionError(Exception):
    """The session with the app can't go on: the outcome of the request in
    hand is unknown, and the app should be restarted."""


class ProtocolViolation(SessionError):
    """The app wrote something that isn't a valid protocol response to the
    request in hand: not JSON, not a JSON-RPC response, an unknown id, or a
    result or error of the wrong shape."""


class UnsupportedVersion(ProtocolViolation):
    """The app speaks a protocol version this client doesn't accept."""

    def __init__(self, version):
        self.version = version
        accepted = ', '.join(str(v) for v in sorted(SUPPORTED_VERSIONS))
        super().__init__(
            f"App speaks protocol version {version!r}; "
            f"this client accepts {accepted}")


class AppExited(SessionError):
    """The app's stdout ended (the app exited or closed it) before the
    response to the request in hand."""


class AppError(Exception):
    """An error response from the app: the JSON-RPC error object's ``code``,
    ``message`` and ``data`` (``None`` when absent).

    Raised as is for the standard JSON-RPC codes (-32700, -32600, -32601,
    -32602) and for codes the protocol doesn't define: a bug in the caller
    or the app, to be reported as is. The protocol's own codes raise the
    subclasses below. The session goes on after an AppError."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    @property
    def messages(self) -> list[str]:
        """Messages the command sent, from ``data``, if any."""
        if isinstance(self.data, dict):
            return list(self.data.get('messages', []))
        return []


class Incomplete(AppError):
    """-32001 ``incomplete``: like :class:`Needs`, but the request selected by
    position. Nothing happened. Resubmit with stable references, which the
    message names, not as is."""

    def __init__(self, code, message, data):
        super().__init__(code, message, data)
        self.issues = _issues(data.get('issues'), 'incomplete data')


class Failed(AppError):
    """-32002 ``failed``: the command failed with an unexpected error.

    ``phase`` is ``prepare`` (nothing happened) or ``execute`` (something may
    have happened: don't retry automatically). ``type`` names the kind of
    failure, for people and logs."""

    def __init__(self, code, message, data):
        super().__init__(code, message, data)
        self.phase = data.get('phase')
        if self.phase not in PHASES:
            raise ProtocolViolation(f"Unknown failed phase: {self.phase!r}")
        self.type = _string(data, 'type', 'failed data')

    @property
    def nothing_happened(self) -> bool:
        """True if the command failed before doing anything."""
        return self.phase == 'prepare'


class Cancelled(AppError):
    """-32003 ``cancelled``: the command cancelled itself. Nothing happened.
    The message says why."""


class Interactive(AppError):
    """-32004 ``interactive``: the command needs a person at a terminal and
    can't run over the protocol. Nothing happened."""


# Error codes with their own class, and whether data is required
ERRORS = {
    INCOMPLETE: (Incomplete, True),
    FAILED: (Failed, True),
    CANCELLED: (Cancelled, False),
    INTERACTIVE: (Interactive, False),
}


# --- Values ---


@dataclass(frozen=True)
class AppInfo:
    """The app's name, version and description, from ``describe``."""

    name: str
    version: str
    description: str


@dataclass(frozen=True)
class Command:
    """One command from ``describe``. ``inputs`` is a JSON Schema (object)
    and ``exclusive`` a list of groups of input names."""

    name: str
    description: str
    inputs: dict
    exclusive: list[list[str]]
    confirms: bool
    interactive: bool


@dataclass(frozen=True)
class Description:
    """The result of ``describe``: the protocol version, the app, a JSON
    Schema for its app-level options, and its commands. ``raw`` is the
    result as received."""

    protocol: int
    app: AppInfo
    options: dict
    commands: list[Command]
    raw: dict = field(repr=False, compare=False)

    def command(self, name: str) -> Command | None:
        """The command called ``name``, or ``None``."""
        return next((c for c in self.commands if c.name == name), None)


@dataclass(frozen=True)
class Issue:
    """One thing a command needs before it can run. ``input`` is ``None``
    for a confirmation. ``choices``, ``default`` and ``preview`` are
    ``None`` when absent (``raw`` tells an absent ``default`` from a null
    one)."""

    input: str | None
    problem: str
    message: str
    choices: list | None
    default: Any
    preview: str | None
    raw: dict = field(repr=False, compare=False)


@dataclass(frozen=True)
class Ok:
    """The ``ok`` outcome of ``run``: the command ran."""

    result: str | None
    status: str | None
    messages: list[str]


@dataclass(frozen=True)
class Needs:
    """The ``needs`` outcome of ``run``: the command didn't run and nothing
    happened. Resubmit with more inputs or ``confirm``."""

    issues: list[Issue]
    messages: list[str]


@dataclass(frozen=True)
class Request:
    """A request as sent. ``line`` is the JSON Lines framing: one line of
    JSON, ending with a line feed."""

    id: int
    method: str
    params: dict | None

    @property
    def message(self) -> dict:
        message = {'jsonrpc': JSONRPC, 'id': self.id, 'method': self.method}
        if self.params is not None:
            message['params'] = self.params
        return message

    @property
    def line(self) -> str:
        # ASCII-only JSON never contains a raw line break.
        return json.dumps(self.message, separators=(',', ':')) + '\n'


# --- The client ---


class Client:
    """Builds requests, assigns their ids, and matches each response to the
    request in hand.

    The protocol is sequential: one request at a time. Build a request, write
    its line, and pass the line read back to :meth:`receive` before building
    the next one. Ids count up from 1 for the life of the client. After a
    :class:`SessionError`, start a new app process and call :meth:`abandon`
    (or use a new client) before sending again."""

    def __init__(self):
        self._next_id = 1
        self.pending: Request | None = None

    def request(self, method: str, params: dict | None = None) -> Request:
        """A request for any method, with the next id. :meth:`describe` and
        :meth:`run` are the protocol's methods."""
        if self.pending is not None:
            raise RuntimeError(
                f"Request {self.pending.id} is still waiting for a response")
        request = Request(self._next_id, method, params)
        self._next_id += 1
        self.pending = request
        return request

    def describe(self) -> Request:
        """A ``describe`` request."""
        return self.request('describe')

    def run(self, command: str, inputs: dict | None = None,
            confirm: bool | None = None,
            stream: str | None = None) -> Request:
        """A ``run`` request. ``confirm`` and ``stream`` are only sent when
        given."""
        if not isinstance(command, str):
            raise TypeError("command must be a string")
        if inputs is None:
            inputs = {}
        if not isinstance(inputs, dict):
            raise TypeError("inputs must be a dict")
        params = {'command': command, 'inputs': inputs}
        if confirm is not None:
            params['confirm'] = bool(confirm)
        if stream is not None:
            params['stream'] = stream
        return self.request('run', params)

    def abandon(self):
        """Forget the request in hand, whose response will never come (the
        app was killed or exited)."""
        self.pending = None

    def receive(self, line: str | bytes):
        """Parse the line read from the app as the response to the request
        in hand. Returns a :class:`Description` (``describe``), :class:`Ok`
        or :class:`Needs` (``run``), or the raw result for other methods;
        raises :class:`AppError` for an error response, and
        :class:`SessionError` if the session can't go on. An empty line is
        the end of the app's stdout."""
        if self.pending is None:
            raise ProtocolViolation("Response with no request in hand")
        request, self.pending = self.pending, None
        return parse_response(line, request.id, request.method)


# --- Parsing ---


def parse_response(line: str | bytes, expected_id: int, method: str):
    """Parse one line from the app's stdout as the response to the request
    with ``expected_id`` and ``method``. See :meth:`Client.receive`.

    An error response with a null id is accepted as the answer to the
    request in hand (the app couldn't read the request's id), because
    responses come in order. Any other id that isn't ``expected_id`` is a
    protocol violation."""
    if isinstance(line, bytes):
        try:
            line = line.decode('utf-8')
        except UnicodeDecodeError as error:
            raise ProtocolViolation(f"Response isn't UTF-8: {error}")
    if line == '':
        raise AppExited("The app's stdout ended before a response")
    try:
        response = json.loads(line)
    except ValueError:
        raise ProtocolViolation(f"Response isn't JSON: {line[:200]!r}")
    if not isinstance(response, dict):
        raise ProtocolViolation("Response isn't a JSON object")
    if response.get('jsonrpc') != JSONRPC:
        raise ProtocolViolation("Response isn't JSON-RPC 2.0")
    if 'id' not in response:
        raise ProtocolViolation("Response has no id")
    has_result, has_error = 'result' in response, 'error' in response
    if has_result == has_error:
        raise ProtocolViolation(
            "Response must have either a result or an error")
    response_id = response['id']
    unread = has_error and response_id is None
    if not unread and not _same_id(response_id, expected_id):
        raise ProtocolViolation(
            f"Response has unknown id {response_id!r} "
            f"(expected {expected_id!r})")
    if has_error:
        raise parse_error(response['error'])
    result = response['result']
    if method == 'describe':
        return parse_description(result)
    if method == 'run':
        return parse_outcome(result)
    return result


def _same_id(actual, expected) -> bool:
    # bool is an int in Python, but true isn't the id 1.
    return (type(actual) is type(expected) and actual == expected)


def parse_error(error) -> AppError:
    """The :class:`AppError` for a JSON-RPC error object (to be raised)."""
    if not isinstance(error, dict):
        raise ProtocolViolation("Error isn't an object")
    code = error.get('code')
    if type(code) is not int:
        raise ProtocolViolation(f"Error code isn't an integer: {code!r}")
    message = _string(error, 'message', 'error')
    data = error.get('data')
    cls, data_required = ERRORS.get(code, (AppError, False))
    if cls is not AppError:
        if data is None and not data_required:
            data = {}
        if not isinstance(data, dict):
            raise ProtocolViolation(f"Error {code} needs data as an object")
        _messages(data, f"error {code} data", required=False)
    return cls(code, message, data)


def parse_description(result) -> Description:
    """A :class:`Description` from the result of ``describe``. The protocol
    version is checked first, before anything else is relied on."""
    if not isinstance(result, dict):
        raise ProtocolViolation("describe result isn't an object")
    version = result.get('protocol')
    if type(version) is not int:
        raise ProtocolViolation(
            f"describe has no integer protocol version: {version!r}")
    if version not in SUPPORTED_VERSIONS:
        raise UnsupportedVersion(version)
    app = result.get('app')
    if not isinstance(app, dict):
        raise ProtocolViolation("describe app isn't an object")
    info = AppInfo(*(_string(app, k, 'app')
                     for k in ('name', 'version', 'description')))
    options = _schema(result.get('options'), 'options')
    commands = result.get('commands')
    if not isinstance(commands, list):
        raise ProtocolViolation("describe commands isn't a list")
    return Description(version, info, options,
                       [_command(c) for c in commands], result)


def _command(command) -> Command:
    if not isinstance(command, dict):
        raise ProtocolViolation("Command isn't an object")
    name = _string(command, 'name', 'command')
    where = f"command {name!r}"
    exclusive = command.get('exclusive')
    if not (isinstance(exclusive, list) and all(
            isinstance(g, list) and all(isinstance(n, str) for n in g)
            for g in exclusive)):
        raise ProtocolViolation(f"{where}: exclusive isn't a list of lists")
    return Command(
        name=name,
        description=_string(command, 'description', where),
        inputs=_schema(command.get('inputs'), f"{where} inputs"),
        exclusive=exclusive,
        confirms=_bool(command, 'confirms', where),
        interactive=_bool(command, 'interactive', where))


def parse_outcome(result) -> Ok | Needs:
    """:class:`Ok` or :class:`Needs` from the result of ``run``."""
    if not isinstance(result, dict):
        raise ProtocolViolation("run result isn't an object")
    outcome = result.get('outcome')
    if outcome == 'ok':
        return Ok(result=_optional_string(result, 'result', 'ok'),
                  status=_optional_string(result, 'status', 'ok'),
                  messages=_messages(result, 'ok'))
    if outcome == 'needs':
        return Needs(issues=_issues(result.get('issues'), 'needs'),
                     messages=_messages(result, 'needs'))
    raise ProtocolViolation(f"Unknown run outcome: {outcome!r}")


def parse_issue(issue) -> Issue:
    """An :class:`Issue` from its JSON object."""
    if not isinstance(issue, dict):
        raise ProtocolViolation("Issue isn't an object")
    problem = issue.get('problem')
    if problem not in PROBLEMS:
        raise ProtocolViolation(f"Unknown issue problem: {problem!r}")
    if 'input' not in issue:
        raise ProtocolViolation("Issue has no input")
    name = issue['input']
    if problem == 'confirm':
        if name is not None:
            raise ProtocolViolation("A confirm issue's input must be null")
    elif not isinstance(name, str):
        raise ProtocolViolation(f"A {problem} issue needs an input name")
    choices = issue.get('choices')
    if choices is not None and not isinstance(choices, list):
        raise ProtocolViolation("Issue choices isn't a list")
    return Issue(input=name, problem=problem,
                 message=_string(issue, 'message', 'issue'),
                 choices=choices, default=issue.get('default'),
                 preview=_optional_string(issue, 'preview', 'issue',
                                          required=False),
                 raw=issue)


def _issues(issues, where) -> list[Issue]:
    if not isinstance(issues, list) or not issues:
        raise ProtocolViolation(f"{where}: issues isn't a non-empty list")
    return [parse_issue(i) for i in issues]


def _string(obj: dict, key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str):
        raise ProtocolViolation(f"{where}: {key} isn't a string")
    return value


def _optional_string(obj: dict, key: str, where: str,
                     required: bool = True) -> str | None:
    if required and key not in obj:
        raise ProtocolViolation(f"{where}: {key} is missing")
    value = obj.get(key)
    if value is not None and not isinstance(value, str):
        raise ProtocolViolation(f"{where}: {key} isn't a string or null")
    return value


def _bool(obj: dict, key: str, where: str) -> bool:
    value = obj.get(key)
    if not isinstance(value, bool):
        raise ProtocolViolation(f"{where}: {key} isn't a boolean")
    return value


def _schema(value, where: str) -> dict:
    if not (isinstance(value, dict) and value.get('type') == 'object'):
        raise ProtocolViolation(f"{where} isn't an object schema")
    return value


def _messages(obj: dict, where: str, required: bool = True) -> list[str]:
    if not required and 'messages' not in obj:
        return []
    value = obj.get('messages')
    if not (isinstance(value, list)
            and all(isinstance(m, str) for m in value)):
        raise ProtocolViolation(f"{where}: messages isn't a list of strings")
    return value
