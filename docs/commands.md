# Commands

ThaumWyre's own options come before the app. Everything after the app's name
is the app's command line, passed through unchanged (like `env` or `sudo`):

```
thaumwyre mcp busy --config ~/work/.busy.yml
thaumwyre describe busy --config ~/work/.busy.yml
thaumwyre run --command add --inputs '{"markup": "Phone mom"}' busy --config ~/work/.busy.yml
```

- The app is found on `PATH`, or given as a path.
- The app is started with the arguments after its name and no command, which
  puts it in protocol mode. Its stderr is passed through to ThaumWyre's.
- An argument after the app's name that looks like a ThaumWyre option
  (`busy --confirm`) is still the app's.
- A `--` right before the app's name is ThaumWyre's and is dropped. A `--`
  after the app's name is the app's.

`describe` and `run` are for checking an app by hand, without MCP.

`thaumwyre` with no command speaks the WizLib app protocol itself, like any WizLib app. Its `describe` marks `mcp` as `interactive`, so protocol clients don't offer it, and a `run` request for `mcp` is refused; `describe` and `run` take the app and its arguments as the `app` input, a list of strings.

## mcp

```
thaumwyre mcp [--tools a,b] [--timeout 120] [--fresh] <app> [args...]
```

Serves the app's commands as the tools of a local MCP server, on stdin and
stdout, until the client closes the connection. Needs the `mcp` extra
(`pipx install 'thaumwyre[mcp]'`).

- `--tools`: offer only these commands as tools (comma-separated). An unknown
  or interactive command is an error at start-up.
- `--timeout`: the most seconds one call may take. Default 120.
- `--fresh`: a new app process for every call.

See [MCP server](mcp.md) for the tools, the results and the client
configurations.

## describe

```
thaumwyre describe <app> [args...]
```

Starts the app and prints its `describe` result as JSON.

## run

```
thaumwyre run --command <command> [--inputs '<json object>'] [--confirm] [--stream FILE] <app> [args...]
```

Starts the app, sends one `run` request and prints the response as JSON:
`{"result": {...}}` for an outcome (`ok` or `needs`), or `{"error": {...}}`
for an error response (with the error's `code`, `message` and `data`).

- `--command`: the app's command to run. Required.
- `--inputs`: the command's inputs, as a JSON object. Default `{}`.
- `--confirm`: sends `confirm: true`. Without it, `confirm` isn't sent.
- `--stream FILE`: reads FILE as UTF-8 text and sends it as the request's
  `stream`. `-` means ThaumWyre's own stdin.

## Exit status

For `mcp`: 0 when the client closes the connection, 1 when the command line
is wrong, the `mcp` extra isn't installed or the app can't be started.

For `describe` and `run`:

- 0 when the app answered, whatever the answer (including error responses,
  which are printed).
- 1 when it didn't: a wrong command line, an app that can't be started or is
  refused (see below), or an app that exited, wrote something that isn't a
  protocol response or didn't answer in time. The error goes to stderr.

## How ThaumWyre runs an app

All three commands use `thaumwyre.process.AppProcess`.

- **Start-up**: start the app and send `describe`. An app that isn't found,
  can't be executed or speaks a protocol version other than 1 is refused at
  once. An app that exits, writes something that isn't a protocol response or
  doesn't answer is tried again; three failed starts in a row end with an
  error. The app's stderr is passed through, so its own messages show.
- **One process, one request at a time**: requests are sent under a lock, so
  concurrent callers wait their turn.
- **Restarts**: if the app exits, crashes, writes something that isn't a
  protocol response or doesn't answer within the timeout (default 120 s), the
  call fails, the process is killed and started again, and `describe` is
  checked again. The outcome of the failed call is unknown.
- **Kills**: SIGTERM, then SIGKILL if the app is still running 5 s later. A
  cancelled call kills the app too, and the next call starts a new one.
- **Fresh mode**: a new process (with its own `describe`) for every call,
  stopped after the call. It's `thaumwyre mcp --fresh`.
