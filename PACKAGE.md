# ThaumWyre

⚠️ DISCLAIMER: This is a hobby/personal project. Not a commercial product. Not for production use.

## Run WizLib-protocol apps as servers (MCP first)

ThaumWyre runs programs that speak the WizLib app protocol as servers,
starting with a local MCP server over stdio, so that MCP clients can use an
app's commands as tools:

```
pipx install 'thaumwyre[mcp]'
thaumwyre mcp busy --config ~/work/.busy.yml
```

**Early days.** The MCP server is the only server type so far.
`thaumwyre describe` and `thaumwyre run` check an app by hand, without MCP:

```
thaumwyre describe busy --config ~/work/.busy.yml
thaumwyre run --command add --inputs '{"markup": "Phone mom"}' busy --config ~/work/.busy.yml
```

Source and documentation: https://github.com/SteamWiz/ThaumWyre
