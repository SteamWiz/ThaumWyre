# MCP server

`thaumwyre mcp` makes any app that speaks the [WizLib app protocol](protocol.md)
(version 1) a local MCP server over stdio. Each of the app's commands becomes
a tool, so that MCP clients such as OpenCode, Claude Code, GitLab Duo and
Devin can use them.

## Install

The MCP server needs the `mcp` extra. ThaumWyre is installed once, in its own
environment, and runs each app from the app's own environment:

```
pipx install 'thaumwyre[mcp]'
```

## Usage

```
thaumwyre mcp [--tools a,b] [--timeout 120] [--fresh] <app> [args...]
```

For example:

```
thaumwyre mcp --tools add,view busy --config ~/work/.busy.yml
```

As with the other commands, ThaumWyre's options come before the app and
everything after the app's name is the app's (see [Commands](commands.md)).

- `--tools a,b`: offer only these commands as tools. A name that isn't one of
  the app's commands, or is an interactive one, is an error at start-up.
- `--timeout SECONDS`: the most seconds one call may take (default 120). The
  app is then killed and started again, and the call returns an error.
- `--fresh`: start a new app process for every call, instead of keeping one
  running. Slower, but nothing carries over between calls.

At start-up ThaumWyre starts the app and checks its `describe`. If the app
can't be started (not found, exits, speaks another protocol version), it
exits with status 1 and the reason on stderr. Otherwise it serves MCP on its
stdin and stdout until the client closes the connection. The app's stderr is
passed through to ThaumWyre's stderr, which MCP clients usually log.

The server answers both MCP protocol eras: the `initialize` handshake, tested
at protocol versions 2025-11-25 and 2024-11-05 (the handshake only), and the
2026-07-28 revision.

## Client configuration

All four clients start the server as a local stdio process. The examples
serve an app called `busy`; add the app's own arguments after its name.

### OpenCode

In `opencode.json`
([docs](https://opencode.ai/docs/mcp-servers/)):

```json
{
  "mcp": {
    "busy": {
      "type": "local",
      "command": ["thaumwyre", "mcp", "busy"]
    }
  }
}
```

### Claude Code

([docs](https://code.claude.com/docs/en/mcp-quickstart))

```
claude mcp add busy -- thaumwyre mcp busy
```

### GitLab Duo Agent Platform

For the IDE extensions and the Duo CLI. MCP must be turned on for the group.
In `.gitlab/duo/mcp.json`
([docs](https://docs.gitlab.com/user/gitlab_duo/model_context_protocol/mcp_clients/)):

```json
{
  "mcpServers": {
    "busy": {
      "type": "stdio",
      "command": "thaumwyre",
      "args": ["mcp", "busy"]
    }
  }
}
```

### Devin

Customize → MCPs → New MCP → STDIO, with the command `thaumwyre` and the
arguments `mcp busy`
([docs](https://docs.devin.ai/work-with-devin/mcp)). The server runs on
Devin's cloud machine, so ThaumWyre and the app must be installed there, and
the app sees Devin's files, not yours (Busy, for example, keeps its data in
`~/.busy`).

### Absolute paths

Clients that start servers with a minimal `PATH` (desktop apps, for example)
may not find `thaumwyre` or the app. Give both as absolute paths (`which
thaumwyre` and `which busy` show them):

```
/home/me/.local/bin/thaumwyre mcp /home/me/.local/bin/busy
```

In OpenCode, for example:

```json
{
  "mcp": {
    "busy": {
      "type": "local",
      "command": ["/home/me/.local/bin/thaumwyre", "mcp",
                  "/home/me/.local/bin/busy"]
    }
  }
}
```

The same goes for the other clients: `claude mcp add busy --
/home/me/.local/bin/thaumwyre mcp /home/me/.local/bin/busy`, or
`"command": "/home/me/.local/bin/thaumwyre"` with
`"args": ["mcp", "/home/me/.local/bin/busy"]` in `.gitlab/duo/mcp.json`.

## Tools

One tool per command in the app's `describe`, built once at start-up:

- Commands marked `interactive` are left out, and so are commands not listed
  in `--tools` when it's given.
- **Name**: the command's name. Clients add the server's name
  (`busy_add` in OpenCode, `mcp__busy__add` in Claude Code).
- **Description**: the command's description, plus a sentence for each group
  of mutually exclusive inputs ("Use at most one of: fixed, format, jinja,
  list.") and, for a command that asks for confirmation, "Without
  `confirm: true` this returns a preview and asks for confirmation; call
  again with `confirm: true` to go ahead."
- **Input schema**: the command's inputs schema, plus a boolean `confirm`
  property for a command that asks for confirmation. If the command already
  has an input called `confirm`, the property is called `_confirm` instead
  (and the sentence uses that name).
- Stream text isn't a tool input yet.

## Calls

A call sends one `run` request to the app: the `confirm` (or `_confirm`)
argument becomes the protocol's `confirm`, and the other arguments are the
inputs. ThaumWyre doesn't check the arguments against the schema; the app
does, and answers `needs` for anything wrong.

Calls to the app are sent one at a time; calls that arrive together wait
their turn. Results are text only (no `structuredContent`).

| The app answers | The tool result |
|---|---|
| `ok` | The messages, the result and the status, one after the other, skipping empty ones; `(no output)` if all are empty. |
| `needs` | An error: "Needs more input before it can run:", one line per issue (`markup: missing (Item)`, `state: invalid: ...`, `confirm: Done 1 item?` with the preview below it), then "Call again with these filled in." A second text block holds the issues as JSON. |
| `incomplete` | An error with the app's message (which names the stable references to resubmit with) and the issues, as for `needs`. |
| `failed` | An error: any messages, then `TypeName: message`. If the command failed while running (`phase: execute`), "The command may have made changes." |
| `cancelled` | An error: "Cancelled", with the reason if there is one. |
| Any other error | An error with the app's message. |
| Nothing (timeout, crash, not a protocol response) | An error: "The app stopped before answering; the result is unknown." The app is killed and started again. |

If the client cancels a call, there's no result (as MCP requires), and the
app is killed; the next call starts it again. Whatever the command had done
stays done.

If the app can't be started again (three failed starts in a row), the reason
is written to stderr, and that call and every later one return an error
saying so. Restart the server once the app is fixed.
