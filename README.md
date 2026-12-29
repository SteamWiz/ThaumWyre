# ThaumWyre

⚠️ DISCLAIMER: This is a hobby/personal project. Not a commercial product. Not for production use.

## Run WizLib-protocol apps as servers (MCP first)

> **Early days.** ThaumWyre has one server type so far, a local MCP server
> over stdio, and two commands for checking an app by hand, without MCP:
>
> ```
> thaumwyre mcp busy --config ~/work/.busy.yml
> thaumwyre describe busy --config ~/work/.busy.yml
> thaumwyre run --command add --inputs '{"markup": "Phone mom"}' busy --config ~/work/.busy.yml
> ```
>
> ThaumWyre's options come before the app's name; everything after it is
> passed to the app unchanged. See [docs/commands.md](docs/commands.md) and,
> for MCP client configurations, [docs/mcp.md](docs/mcp.md).

ThaumWyre runs programs that speak the
[WizLib app protocol](https://github.com/SteamWiz/WizLib/blob/main/docs/design/app-protocol.md)
as servers. The first server type is a local MCP server over stdio
(`thaumwyre mcp busy`), so that MCP clients such as OpenCode or Claude Code can
use an app's commands as tools. Apps stay small and synchronous; ThaumWyre
handles MCP, async and process management once, for every app that speaks the
protocol. It's installed once, in its own environment
(`pipx install 'thaumwyre[mcp]'`), and runs each app from the app's own
environment as a process.

**NOTE** Documentation lives in the `docs/` directory of the repo, in mdBook
format. The design is in [docs/design/spec.md](docs/design/spec.md).

## Development setup

Requires Python 3.11 or higher. Uses [Dyngle](https://pypi.org/project/dyngle/)
for administration (installed separately). The operations come from
`python.dyngle.yml` in [SteamWiz/Conf](https://github.com/SteamWiz/Conf), which
is the `.conf` submodule; `.dyngle.yml` imports it and holds only ThaumWyre's
own settings. After cloning, fetch the submodule before using Dyngle (or clone
with `--recurse-submodules`):

```
git submodule update --init
```

`.dyngle.yml` also imports `~/.dyngle.yml`, and Dyngle fails if that file is
missing or empty. If you don't have one, create it:

```
[ -f ~/.dyngle.yml ] || echo 'dyngle: {}' > ~/.dyngle.yml
```

- `dyngle run init` - Create the virtual environment and install poetry
- `dyngle run dependencies` - Install the required packages using poetry
- `dyngle run test` - Run tests and report coverage (same as CI/CD)
- `dyngle run style` - Run style checks (same as CI/CD)
- `dyngle run build` - Create a test build

GitHub Actions runs the PR checks (`.github/workflows/pr.yml`) and the manual
build/test/release cycle (`.github/workflows/ci.yml`).
