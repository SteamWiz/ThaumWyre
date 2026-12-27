# The WizLib app protocol

ThaumWyre talks to apps through the **WizLib app protocol**: JSON-RPC 2.0
messages as JSON Lines over the app's stdin and stdout. An app started with no
command enters protocol mode, describes its commands (`describe`) and runs
them on request (`run`).

The protocol is specified and versioned in WizLib, not here:

- [WizLib app protocol specification](https://github.com/SteamWiz/WizLib/blob/main/docs/design/app-protocol.md)

ThaumWyre's protocol client is its own code, written against that
specification. It states which protocol versions it accepts (1, once the
client exists) and never pins a WizLib version for that.
