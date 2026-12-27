# ThaumWyre

⚠️ DISCLAIMER: This is a hobby/personal project. Not a commercial product. Not for production use.

## Run WizLib-protocol apps as servers

> **Placeholder.** ThaumWyre has no server functionality yet. The current
> release only installs the `thaumwyre` command, which has no commands of its
> own: `thaumwyre --help` is all it does.

ThaumWyre runs programs that speak the [WizLib app protocol](protocol.md) as
servers. Its first server type will be a local MCP server over stdio, so that
an MCP client (OpenCode, Claude Code, GitLab Duo, Devin) can use an app's
commands as tools:

```
thaumwyre mcp busy
```

## Why

- WizLib apps stay small and synchronous. They know nothing about MCP, HTTP,
  async or process management.
- ThaumWyre does those parts once, for every app that speaks the protocol,
  whether or not it's built on WizLib.
- It's installed once, in its own environment
  (`pipx install 'thaumwyre[mcp]'`), and runs apps from their own environments
  as processes. That fits how SteamWiz apps are installed: each in its own
  pipx environment.

## Planned

- `thaumwyre mcp <app>`: a local MCP server over stdio, one tool per command
  the app describes.
- `thaumwyre describe <app>` and `thaumwyre run <app>`: debugging commands
  that talk to the app without MCP.
- Later: HTTP/API servers, desktop UIs, several apps behind one server.

The details are in the [specification](design/spec.md).
