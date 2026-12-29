# Commands

ThaumWyre's own options come before the app. Everything after the app's name
is the app's command line, passed through unchanged (like `env` or `sudo`):

```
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

- 0 when the app answered, whatever the answer (including error responses,
  which are printed).
- 1 when it didn't: a wrong command line, an app that can't be started or is
  refused (see below), or an app that exited, wrote something that isn't a
  protocol response or didn't answer in time. The error goes to stderr.

## How ThaumWyre runs an app

The commands use `thaumwyre.process.AppProcess`, which the MCP server will use
too.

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
  stopped after the call. It's for `thaumwyre mcp --fresh`.
