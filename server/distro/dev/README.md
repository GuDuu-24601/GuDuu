# Local development stack

PostgreSQL, Synapse, Matrix Authentication Service (MAS) and GuDuu Identity. All published
ports bind to `127.0.0.1`.

```
client ──► MAS :8080 ──► GuDuu Identity :8090
             ▲
Synapse :8008 ┘
```

Run from `server/`, with Docker Compose and Python 3.12:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock.txt
.venv/bin/python distro/dev/bootstrap.py
docker compose -f distro/dev/docker-compose.yml up -d --build
.venv/bin/python distro/dev/e2e_login.py
```

- `bootstrap.py` creates keys and settings in `distro/dev/.state/`, which Git ignores.
- Sign-in codes are written to `.state/codes.jsonl` instead of being emailed.
- `e2e_login.py` signs in a new test user, creates a room and reads back a message.
- `e2e_two_clients.py` checks messages between two accounts.
- `e2e_workspace.py` checks people search, an invitation and the Main AI controls.

To stop the stack, run `docker compose -f distro/dev/docker-compose.yml down`.
To delete all its data and start again:

```bash
docker compose -f distro/dev/docker-compose.yml down -v
.venv/bin/python distro/dev/bootstrap.py --force
```

This setup is for development only. A public server needs HTTPS, real email delivery and
its own keys.
