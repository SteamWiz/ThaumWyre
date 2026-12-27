# ThaumWyre: specification (first pass)

Draft, 2026-12-24. First-pass specification; it becomes the basis for the first stories once reviewed.

ThaumWyre runs programs that speak the **WizLib app protocol** as servers. Its first server type is a local MCP server. The protocol is specified in WizLib's design note, `docs/design/app-protocol.md` (SteamWiz/WizLib PR #20, for epic WizLib#16), and will be published as a page in WizLib's docs. This spec relies on it and doesn't repeat it. That note isn't merged yet; if the protocol changes before it merges, this spec will be updated to match.

## 1. Purpose

- WizLib apps stay small and synchronous. They know nothing about MCP, HTTP, async or process management.
- ThaumWyre does those parts once, for every app that speaks the protocol, whether or not it's built on WizLib.
- It's installed once, in its own environment (`pipx install 'thaumwyre[mcp]'`), and runs apps from their own environments as processes. That fits how SteamWiz apps are installed: each in its own pipx environment.

## 2. Scope

**First release:**

- A local MCP server over stdio: `thaumwyre mcp busy`.
- Any app that speaks protocol version 1.
- Busy as the first app checked end to end, once Busy is on WizLib 5.0.
- Two debugging commands: `thaumwyre describe` and `thaumwyre run`.

**Later** (section 9): HTTP/API servers, desktop UIs, MCP elicitation for `needs` answers, refreshing the tool list, several apps behind one server.

**Not in scope:**

- Remote MCP transports (streamable HTTP) in the first release.
- Configured subcommands as tools (`dyngle run`): Dyngle's input path is designed separately.
- Any change to the protocol itself. Protocol changes are made in WizLib and versioned there.

## 3. Using it

### Command line

ThaumWyre's own options come before the app. Everything after the app's name is the app's command line, passed through unchanged (like `env` or `sudo`):

```
thaumwyre mcp [--tools add,view] [--timeout 120] [--fresh] busy --config ~/work/.busy.yml
```

- `busy` is found on `PATH`, or given as an absolute path.
- The app is started with the arguments after its name and no command, which puts it in protocol mode.
- `--tools` limits the tools to the listed commands. An unknown name is an error at start-up, and so is the name of an `interactive` command, since those are never offered as tools (section 6).
- `--timeout` is the most seconds one call may take (default 120). The app process is then killed and restarted, and the call returns an error.
- `--fresh` starts a new app process for every call, instead of keeping one (section 4).

For debugging, without MCP:

```
thaumwyre describe busy --config ~/work/.busy.yml
thaumwyre run --command add [--inputs '{"markup": "Phone mom"}'] [--confirm] [--stream FILE] busy --config ~/work/.busy.yml
```

`describe` prints the app's `describe` result. `run` sends one `run` request and prints the response as JSON.

The same rule holds for all three commands: everything before the app's name is ThaumWyre's, and everything after it is the app's. For `run`, that means the command and its inputs are ThaumWyre options (`--command`, required; `--inputs`, a JSON object, default `{}`), not positional arguments, so the first positional argument is always the app. An app argument that happens to look like a ThaumWyre option (`busy --confirm`) is still passed to the app, because it comes after the app's name.

### MCP client configuration

All four clients below can launch a local stdio server. The server answers both MCP protocol eras: the `initialize` handshake (checked at 2025-11-25) and the 2026-07-28 revision (section 6). Earlier handshake-era versions aren't checked yet; the stdio smoke tests in section 8 find out, and the docs only claim the versions those tests cover.

| Client | How it's configured | Source |
|---|---|---|
| OpenCode | `opencode.json`: `"mcp": {"busy": {"type": "local", "command": ["thaumwyre", "mcp", "busy"]}}` | https://opencode.ai/docs/mcp-servers/ |
| Claude Code | `claude mcp add busy -- thaumwyre mcp busy` | https://code.claude.com/docs/en/mcp-quickstart |
| GitLab Duo Agent Platform (IDE extensions, Duo CLI; MCP must be turned on for the group) | `.gitlab/duo/mcp.json`: `{"mcpServers": {"busy": {"type": "stdio", "command": "thaumwyre", "args": ["mcp", "busy"]}}}` | https://docs.gitlab.com/user/gitlab_duo/model_context_protocol/mcp_clients/ |
| Devin | Customize → MCPs → New MCP → STDIO. The server runs on Devin's cloud machine, so it sees Devin's files, not the user's (Busy keeps its data in `~/.busy`). | https://docs.devin.ai/work-with-devin/mcp |

Clients that start servers with a minimal `PATH` (desktop apps) may need absolute paths for both `thaumwyre` and the app. The docs should show that form.

## 4. Architecture

```
MCP client ⇄ (stdio, MCP) ⇄ thaumwyre ⇄ (pipes, WizLib app protocol) ⇄ busy
```

Modules:

- `thaumwyre.protocol`: the protocol client. It frames requests as JSON Lines, assigns ids, matches responses, checks the protocol version, and turns responses into Python types (`Description`, `Ok`, `Needs`, `AppError` with its code and `data`).
- `thaumwyre.process`: `AppProcess`, which starts the app with stdin and stdout as pipes and stderr passed through to ThaumWyre's stderr. It sends one request at a time and restarts the app when it exits, crashes, times out or a call is cancelled. It's built on `anyio.open_process`.
- `thaumwyre.mcp`: the MCP server (section 6).
- `thaumwyre.cli`: the command line (section 3).

### Process model

- **Default: one long-lived app process per server.** Requests are sent one at a time under a lock. Start-up is paid once; that matters because importing WizLib alone takes about 0.3 s, and some apps take over a second to start. Requests stay atomic, because the app builds a new app instance for each one.
- **`--fresh`: one process per call.** It's slower, but nothing can carry over between calls, not even module-level caches.
- **Restarts**: if the app exits or writes something that isn't a protocol response, the current call fails with an error, the process is restarted, and `describe` is checked again. Three failed starts in a row end the server with a message on stderr.
- **Cancellation and timeouts**: the app is synchronous and can't be interrupted mid-request, so ThaumWyre kills the process (SIGTERM, then SIGKILL after 5 s) and starts a new one. Whatever the command had done stays done. Under the protocol's two-phase rule, a command killed in `prepare()` has done nothing.

### Start-up

1. Start the app with its arguments.
2. Send `describe`. Refuse to serve if the protocol version isn't one ThaumWyre supports (1 for now), or if the app exits first. In both cases print the app's stderr.
3. Build the tool list (section 6).
4. Start serving MCP on stdio.

ThaumWyre's own stdin and stdout belong to the MCP connection. The app's stdin and stdout are separate pipes, so nothing the app does can reach the MCP stream.

## 5. Protocol client rules

- Every request has an id. Responses are matched by id, and a response with an unknown id is a protocol violation (restart).
- `describe` is read once at start-up and again after each restart. If the commands change after a restart, the MCP tool list is updated and, later, clients are notified (section 9).
- Errors are kept apart by code, so that each server type can present them properly:

| From the app | Meaning for servers |
|---|---|
| `ok` | Show the result. |
| `needs` | The caller can resubmit with more inputs or `confirm`. Nothing has happened. |
| `-32001 incomplete` | Like `needs`, but the request selected by position. Resubmit with stable references, which the message names. |
| `-32002 failed`, `phase: prepare` | Nothing happened. |
| `-32002 failed`, `phase: execute` | Something may have happened. Don't retry automatically. |
| `-32003 cancelled` | Nothing happened. |
| `-32004 interactive` | Not available. ThaumWyre doesn't offer these commands, so this means `describe` and `run` disagree. |
| `-32602` and other JSON-RPC errors | A bug in the caller or the app. Report it as is. |
| The process exits or times out | The outcome is unknown. Report it and restart. |

## 6. The MCP server

### SDK

`mcp>=2.4,<3`, as the `mcp` extra. Use the low-level `Server` (`on_list_tools=`, `on_call_tool=`), not `MCPServer`, because the tool schemas come from `describe` at run time rather than from Python signatures. The SDK documents the low-level server for exactly that case (https://py.sdk.modelcontextprotocol.io/advanced/low-level-server/).

Facts from the WizLib spike's prototype (mcp 2.4.0, Python 3.13, in a sandbox), which the implementation relies on:

- One stdio server answers both protocol eras: a client in `mode="legacy"` connected at `2025-11-25`, and in the default `mode="auto"` at `2026-07-28` (*What's new in v2*, https://py.sdk.modelcontextprotocol.io/whats-new/).
- Handlers are constructor arguments of the shape `async (ctx, params) -> result`.
- An exception raised from a low-level handler becomes a JSON-RPC internal error that the model never sees. Handlers must catch everything and return `CallToolResult(is_error=True, ...)`.
- The low-level server doesn't validate arguments against the schema. ThaumWyre doesn't either: it passes the arguments to the app, which checks them against its declarations and answers `needs` for anything wrong. That keeps one source of truth.
- `stdio_server()` points fd 0 at the null device and fd 1 at stderr while serving, so a stray print in ThaumWyre can't corrupt the stream.
- A stdio session with the prototype took about 2.5 s from start to first result, including Python start-up.

The 2.4 floor comes from 2.4.0 dropping Python 3.10 and fixing stdio framing (https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.4.0). Any 2.x would do for what's used, so `>=2.3` is the fallback if 2.4 regresses.

### Tools

One tool per command in `describe`, except:

- commands with `interactive: true`
- commands not listed in `--tools`, when it's given

For each tool:

- **Name**: the command name. MCP hosts already prefix tools with the server name (`busy_add` in OpenCode, `mcp__busy__add` in Claude Code).
- **Description**: the command's description, plus:
  - for each `exclusive` group: "Use at most one of: fixed, format, jinja, list."
  - if `confirms`: "Without `<confirm>: true` this returns a preview and asks for confirmation; call again with `<confirm>: true` to go ahead."
- **Input schema**: the command's `inputs` schema, plus a boolean confirmation property if the command confirms. It's called `confirm`, unless the command already has an input called `confirm`, in which case it's `_confirm`. Below, `<confirm>` stands for whichever name the tool uses, and the description sentence uses that name too.
- Stream text (`stream`) isn't offered as a tool input in the first release; it's designed later with Dyngle's input path.

### Calls

1. Split the `<confirm>` property (`confirm` or `_confirm`) off the arguments and send `run` with `command`, the remaining arguments as `inputs`, and its value as the protocol's `confirm`. When the property is `_confirm`, the app's own `confirm` input stays in `inputs`.
2. Map the response:

| Response | `CallToolResult` |
|---|---|
| `ok` | Text content: the messages (joined), the result, then the status, skipping empty ones. `(no output)` if all are empty. |
| `needs` | `is_error=True`. Text: "Needs more input before it can run:", then one line per issue (`markup: missing (Item)`, `state: invalid: 'later' is not one of ...`, `confirm: Done 1 item?` with the preview), then "Call again with these filled in." A second text block holds the issues as JSON. |
| `incomplete` | `is_error=True`, with the app's message (which names the stable IDs) and the issues, as for `needs`. |
| `failed` | `is_error=True`, `TypeName: message` after any messages. For `phase: execute`, add "The command may have made changes." |
| `cancelled` | `is_error=True`, "Cancelled", with the message if any. |
| Other JSON-RPC error | `is_error=True` with the error message. |
| Timeout or crash | `is_error=True`: "The app stopped before answering; the result is unknown." |
| The client cancels the call | No response at all, as the MCP spec requires. The app process is still killed and restarted (section 4). |

- **Concurrency**: calls to one app are serialized. MCP clients may send several at once, and they wait their turn.
- **No `structured_content`** in the first release. Results are text, as the protocol's results are. Typed results come when the protocol has them.

## 7. Packaging and repo

- **Package**: `thaumwyre`, Python `^3.11` (the same floor as WizLib and `mcp` 2.x), MIT.
- **Dependencies**: `anyio` in the core; `mcp>=2.4,<3` in the `mcp` extra. Later server types get their own extras (`http`).
- **The command line is a WizLib app** (commands `mcp`, `describe`, `run`), so it follows SteamWiz conventions. ThaumWyre doesn't depend on WizLib for the protocol; its client is its own code against the protocol spec. The `mcp` command is long-running and marked `interactive`, so ThaumWyre's own protocol mode doesn't offer it.
- **Protocol pinning**: ThaumWyre states which protocol versions it accepts (1). It never pins a WizLib version for that.
- **Repo**: `SteamWiz/ThaumWyre`, set up like the other SteamWiz apps: Poetry, semantic-release, Dyngle operations copied from SteamWiz/Conf (not a `.conf` submodule: this repository is SHA-256 and Conf is SHA-1, so git can't add it), the shared CI workflows, and docs in the same book format as WizLib.

## 8. Testing

- **A fake app**: a small Python script in the test tree that speaks protocol 1 and replays scripted responses. It can also be told to be slow, crash, exit at start-up, write garbage to stdout, or report another protocol version. It tests `thaumwyre.protocol` and `thaumwyre.process` without WizLib: framing, ids, version checks, restarts, timeouts, kills.
- **The MCP server in-process**, with `mcp.Client(server, raise_exceptions=True)` over the fake app: tool list (interactive commands excluded, `--tools`, `exclusive` and `confirms` sentences, the `confirm` property), and each mapping in section 6 (https://py.sdk.modelcontextprotocol.io/get-started/testing/). Test only through the SDK's public `Client`. Dyngle's MCP tests used handler internals that 2.x removed, and all seven had to be rewritten.
- **Stdio smoke tests**, one per MCP protocol version the docs claim: start `thaumwyre mcp <fake app>` as a subprocess with `mcp.StdioServerParameters`, keep stdin open, list tools and make one call. At least 2025-11-25 (`mode="legacy"`) and 2026-07-28 (the default `mode="auto"`). One more test sends a raw `initialize` at 2024-11-05 and records the version the server answers with; older versions are claimed in the docs only if that passes.
- **Against a real WizLib app**: once WizLib 5.0 exists, the same smoke test with WizLib's `test/dummy`, installed from WizLib's repo as a test dependency.
- **By hand**: OpenCode with `thaumwyre mcp busy`; it connects, lists tools, and `add`, `view` and `done` (by ID, with confirmation) work.

## 9. Later

- **MCP elicitation**: for clients that support it, a `needs` answer becomes a form shown to the user (the 2026-07-28 revision also allows multi-round-trip requests). The call then resubmits with the answers. The position rule still applies: `incomplete` is never turned into a question.
- **Tool list changes**: re-run `describe` before `tools/list`, or on a timer, and send `notifications/tools/list_changed` when it differs. This is needed for apps whose commands come from config (Dyngle).
- **Several apps in one server**: `thaumwyre mcp busy filez4eva`, with tool names prefixed by app.
- **HTTP/API server**: `thaumwyre http busy --port 8400`. `describe` becomes an OpenAPI document and each command a `POST /busy/<command>`. `needs` returns 422 with the issues, `incomplete` 409, `failed` 500 with the phase, `ok` 200. Local only, unless authentication is designed.
- **Desktop UI**: a form per command generated from `describe`; `needs` shows the form again with the issues or a confirmation dialog with the preview.
- **A process pool** for servers that need parallel calls to one app.

## 10. Proposed stories

1. **Repo setup**: `SteamWiz/ThaumWyre` with packaging, CI, docs skeleton and a WizLib-based CLI with no commands yet.
2. **Protocol client and process handling**: `thaumwyre.protocol`, `thaumwyre.process`, the fake app, `thaumwyre describe` and `thaumwyre run`, and the tests in section 8 for these parts.
3. **MCP server**: `thaumwyre mcp` with `--tools`, `--timeout` and `--fresh`, the tool and call mappings, in-process and stdio tests, and a docs page with the client configurations.
4. **Busy over MCP**: once Busy is on WizLib 5.0, the `test/dummy` smoke test and the manual check in OpenCode. Fix anything found in ThaumWyre or report it against the protocol.
5. **Later**, each its own story: elicitation, tool list changes, several apps per server, HTTP.

Stories 1 to 3 can start before WizLib 5.0 ships, using the fake app; story 4 can't.

## 11. Proposed decisions

Proposed with this draft, to be confirmed in review of this spec. None is final until then. Before work on SteamWiz/ThaumWyre#2 starts, this section is updated to mark each decision as confirmed or changed, with who decided it and a link to where it was recorded:

1. **ThaumWyre's command line is a WizLib app.** Its protocol client is its own code, written against the protocol spec.
2. **One long-lived app process per server by default**, with `--fresh` for a process per call.
3. **Stream text isn't a tool input** in the first release. It's designed later, with Dyngle's input path.
4. **The default per-call timeout is 120 s**, changed with `--timeout`.
5. **A `needs` answer is an MCP error result** (`is_error=True`), so models treat it as "call again".
6. **Naming**: repo `SteamWiz/ThaumWyre`, package and command `thaumwyre`.

Decisions in the WizLib note that shape this spec: JSON-RPC 2.0 envelope; text-only results in protocol 1; interactive commands refused over the protocol; the protocol spec is a page in WizLib's docs, which ThaumWyre links to; Busy selects items by ID with `id:`.
