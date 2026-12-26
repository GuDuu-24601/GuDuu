# GuDuu server

The server of the GuDuu personal edition.

| Path | Contents |
| --- | --- |
| `editions/global/personal/` | Main AI: chat, goals, memory, files, research and connectors |
| `node/identity/` | Accounts, sign-in and passkeys, as an OpenID provider for Matrix |
| `node/org/` | People, invitations and Main AI approvals, follow-ups and connectors |
| `packages/`, `contracts/` | Shared code and published data formats |
| `distro/private-node/` | Installer for your own server |
| `distro/dev/` | Local development stack |
| `distro/personal-api/` | Main AI container image |
| `distro/page-renderer/` | Optional isolated browser for reading web pages |

- [Install your own server, step by step](../docs/selfhost/README.md) (English, 繁體中文, 日本語, 한국어)
- [Installer reference](distro/private-node/README.md)
- [Run the local stack](distro/dev/README.md)
- [Add Main AI with your own model key](distro/personal-api/README.md)

## Tests

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-ci.lock.txt
.venv/bin/python scripts/test_identity_ci.py --report artifacts/ci/identity.json
.venv/bin/python scripts/test_personal_ci.py --report artifacts/ci/personal/personal.json
```

The tests use made-up data and have no internet access. They never call a paid model.
