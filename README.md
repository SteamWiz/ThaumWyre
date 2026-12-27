# ThaumWyre

⚠️ DISCLAIMER: This is a hobby/personal project. Not a commercial product. Not for production use.

## Run WizLib-protocol apps as servers (MCP first)

> **Placeholder.** ThaumWyre has no server functionality yet. The current
> package only installs the `thaumwyre` command, with no commands of its own;
> `thaumwyre --help` is all it does.

ThaumWyre will run programs that speak the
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
for administration (installed separately). The operations in `.dyngle.yml` are
a copy of `python.dyngle.yml` from [SteamWiz/Conf](https://github.com/SteamWiz/Conf),
not a `.conf` submodule: this repository uses SHA-256 object IDs and Conf uses
SHA-1, so git can't add it as a submodule. The comment at the top of
`.dyngle.yml` names the Conf commit it was copied from; refresh the copy by
hand when Conf changes.

- `dyngle run init` - Create the virtual environment and install poetry
- `dyngle run dependencies` - Install the required packages using poetry
- `dyngle run test` - Run tests and report coverage (same as CI/CD)
- `dyngle run style` - Run style checks (same as CI/CD)
- `dyngle run build` - Create a test build

GitHub Actions runs the PR checks (`.github/workflows/pr.yml`) and the manual
build/test/release cycle (`.github/workflows/ci.yml`).
