# The WizLib app protocol

ThaumWyre talks to apps through the **WizLib app protocol**: JSON-RPC 2.0
messages as JSON Lines over the app's stdin and stdout. An app started with no
command enters protocol mode, describes its commands (`describe`) and runs
them on request (`run`).

The protocol is specified and versioned in WizLib, not here:

- [WizLib app protocol specification](https://github.com/SteamWiz/WizLib/blob/main/docs/protocol.md)
- [Design note](https://github.com/SteamWiz/WizLib/blob/main/docs/design/app-protocol.md)

ThaumWyre's protocol client is its own code, written against that
specification. It never pins a WizLib version for the protocol.

## Versions

ThaumWyre accepts **protocol version 1**. It sends `describe` first and
refuses an app that reports any other version.

## The client

The client is `thaumwyre.protocol`. It doesn't start processes or do any I/O
itself: it builds request lines and turns the lines read back into Python
values.

- **Framing**: each request is one line of JSON (ASCII only, so line breaks
  inside strings are always escaped), ending with a line feed.
- **Ids**: the client numbers requests from 1 and sends one at a time. A
  response must carry the id of the request in hand. Any other id is a
  protocol violation, except a `null` id on an error, which the app sends when
  it couldn't read the request's id.
- **Responses** become Python values. Results are returned and errors are
  raised:

| From the app | Python |
|---|---|
| `describe` result | `Description` (`protocol`, `app`, `options`, `commands`) |
| `ok` | `Ok` (`result`, `status`, `messages`) |
| `needs` | `Needs` (`issues`, `messages`) |
| `-32001 incomplete` | raises `Incomplete` (`issues`) |
| `-32002 failed` | raises `Failed` (`phase`, `type`, `nothing_happened`) |
| `-32003 cancelled` | raises `Cancelled` |
| `-32004 interactive` | raises `Interactive` |
| `-32602` and other JSON-RPC errors | raises `AppError` (`code`, `message`, `data`) |
| A protocol version other than 1 | raises `UnsupportedVersion` |
| Anything that isn't a valid response | raises `ProtocolViolation` |
| End of the app's stdout | raises `AppExited` |

`Incomplete`, `Failed`, `Cancelled` and `Interactive` are `AppError`s: the
app is fine and the session goes on. `UnsupportedVersion` is a
`ProtocolViolation`, and `ProtocolViolation` and `AppExited` are
`SessionError`s: the outcome is unknown and the app must be restarted.

## Tests

The tests run the client against a fake app, `test/fake_app.py`, which speaks
protocol 1, replays scripted responses, and can be told to misbehave. The
responses it sends are checked against the protocol's JSON Schemas, vendored
from WizLib under `test/schemas/protocol/v1/`.
