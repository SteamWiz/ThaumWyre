# Vendored protocol schemas

`protocol/v1/` holds the JSON Schemas (draft 2020-12) of the WizLib app
protocol, version 1, copied verbatim from WizLib's protocol specification
page, `docs/protocol/v1/` at commit
[65faaf47df10e8c4d9774e0073133e27381a986e](https://github.com/SteamWiz/WizLib/tree/65faaf47df10e8c4d9774e0073133e27381a986e/docs/protocol/v1)
(SteamWiz/WizLib PR #29).

They are vendored rather than fetched at test time so that the tests run
offline. Only the tests use them (`test/protocol_schema.py` registers them by
their `$id`, `https://wizlib.steamwiz.io/protocol/v1/*.json`); ThaumWyre's
protocol client doesn't.

Don't edit them here. To update, copy the files again from a newer WizLib
commit and change the commit above. Each file's git blob ID (SHA-1) at that
commit, for checking a copy:

| File | Blob |
|---|---|
| describe-result.json | 5f90710c7576d171e297189135a08e32c6ad2c8f |
| error-cancelled.json | 0e97833bee6122df1f37a095e83c8e4c740b2977 |
| error-failed.json | 52de3d007a44baed86cb4601641dee3b2647cfb5 |
| error-incomplete.json | 70f3cd8fb39f09ab5cc84bdd824ce1b4ef19a001 |
| error-interactive.json | fc3d136b09fb88925bc45af7963f5c24568bd34a |
| error.json | 1014438fb83076085880cd6a74a2b9e0135efcfe |
| issue.json | d94afcb9a9bcdfd3d5ae354faee7f20b6b271b6f |
| messages.json | 764a92e3ac3eb143844d9c873c73b4cb3215c1eb |
| outcome-needs.json | 6c0c0ef033aade3e4fd1f8f0b55ed0fc44862fe8 |
| outcome-ok.json | ba41dea810e4b89e6130c362bef0435924f6d199 |
| request.json | 0926b6869c13131e6b04e8ee14b873d9447ad757 |
| response.json | 2b3ccf3ef7c3c6c86a3aad8b37ad5880c070213c |
| run-params.json | 86e2621fc5d183fdf5952f928459e51c7041bedb |

This repository uses SHA-256 object IDs, so `git hash-object` here gives
different IDs. To check a file:
`python3 -c "import hashlib,sys; b=open(sys.argv[1],'rb').read(); print(hashlib.sha1(b'blob %d\0' % len(b) + b).hexdigest())" FILE`.
