# Contributing to GuDuu

Thank you for helping. Bug reports, documentation fixes and code are all welcome.

## Before you start

- Search existing issues first. For a larger change, open an issue so we can agree on the
  approach before you write it.
- Report security problems privately. See [SECURITY.md](SECURITY.md).
- Follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Pull requests

1. Fork the repository and create a branch from `main`.
2. Keep the change focused, and add or update tests for behavior you change.
3. Run the checks for the part you changed.
4. Explain what changed, why, and how you tested it.

Server checks, from `server/`:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-ci.lock.txt
.venv/bin/python scripts/test_identity_ci.py --report artifacts/ci/identity.json
.venv/bin/python scripts/test_personal_ci.py --report artifacts/ci/personal/personal.json
```

App checks, from `apple/`, on a Mac with Xcode 16.4 or later:

```bash
bash scripts/test_ci.sh
```

Never include credentials, real conversations, personal data or screenshots of real accounts.
Tests must use made-up data and must not call live accounts or paid models.

## Contributor agreement

We need a signed [Contributor License Agreement](CLA.md) before merging code. You keep
ownership of your work. To sign, email support@guduu.co with the subject "CLA". Do not post
a completed form publicly.

If your employer owns your work, get its permission first. Say where any third-party code
came from and which license it uses.
