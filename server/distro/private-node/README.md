# Install your own GuDuu server

> **Preview.** Keep a backup, and do not rely on this for important data yet. Upgrading an
> installed server is not supported.

`setup.py` prepares a server on a Linux or Mac machine and starts it with Docker: sign-in,
chat and Main AI. It never changes your DNS, firewall or router.

The GuDuu apps use the hosted GuDuu service by default. To use your own server, choose
**Connect to your own server** on the sign-in page.

## Before you start

- Docker with the Compose plugin.
- Python 3.12. Ubuntu and Debian also need `sudo apt install python3-venv`. From `server/`,
  install the locked packages:

  ```bash
  python3.12 -m venv .venv
  .venv/bin/python -m pip install --require-hashes -r requirements-ci.lock.txt
  ```

- An email account that can send mail. Sign-in codes are sent by email, and nobody can sign
  in without it. Save its settings in a file that only you can read (`chmod 600`):

  ```json
  {
    "host": "smtp.example.com",
    "port": 465,
    "security": "ssl",
    "username": "you@example.com",
    "password": "your-app-password",
    "sender": "you@example.com",
    "sender_name": "GuDuu"
  }
  ```

  `security` is `ssl` (usually port 465) or `starttls` (usually port 587).
  To change these settings later, edit `secrets/smtp.json` in the installation directory and
  restart the `identity` service.

## With a domain

Recommended for a server on the internet. Point the domain at the server and open ports 80
and 443 first. Then, from `server/`:

```bash
PYTHONPATH=node/identity .venv/bin/python distro/private-node/setup.py \
  --directory /absolute/new/directory --domain chat.example.com \
  --smtp-config /absolute/smtp.json --start
```

- Caddy obtains and renews the certificate.
- Accounts look like `@name:chat.example.com`. The domain **cannot be changed later**.

## With only an IP address

For a server on your local network:

```bash
PYTHONPATH=node/identity .venv/bin/python distro/private-node/setup.py \
  --directory /absolute/new/directory --address 192.168.1.20 \
  --smtp-config /absolute/smtp.json --start
```

- Use the address other devices reach the server at. Only port 443 is needed.
- The installer creates a certificate for this server and prints its fingerprint. The app
  shows a fingerprint when it first connects: continue only if both are the same.
- The certificate lasts 820 days and is not renewed automatically.

## If the installation stops

Run the same command again without `--smtp-config`. It continues with the files it already
created and keeps your data.

## Choose your model

The installer prints a link that works once, for 30 minutes. Open it and enter an
OpenAI-compatible address, model and key, for example OpenAI, or Ollama on the same machine
at `http://host.docker.internal:11434/v1`. Every account on the server uses it.

Notes for a model on your own machine:

- **It needs a GPU or a fast machine.** Main AI sends about 11,000 tokens of instructions
  with each message, and a reply that takes longer than about 100 seconds fails. In our test an
  8-core server without a GPU was too slow even for a 4B model.
- **Give it a context window of at least 16k tokens, preferably 32k.** Ollama's default can
  be smaller; set `OLLAMA_CONTEXT_LENGTH=32768` for the Ollama service.
- On Linux, Ollama listens only on the machine itself by default. Set `OLLAMA_HOST` so the
  containers can reach it, and keep its port (11434) closed to the internet.
- Small models may answer poorly. For a small server without a GPU, use a hosted API.

To change it later, print a new link:

```bash
docker compose -f /absolute/new/directory/compose.json exec -T personal-api \
  python -c 'import app; app.setup_link()'
```

## Back up

Back up the installation directory, including `secrets/`, and the database. Without the keys
in that directory, saved data cannot be read.

## Chat with other servers

Off by default, and only for servers with a domain. Turn it on in the setup page, or run:

```bash
.venv/bin/python distro/private-node/federation.py --directory /absolute/new/directory --mode open
```

Use `--mode allowlist --server partner.example` to allow only servers you name. Only
invite-only external conversations reach other servers. Messages in them are kept on every
server taking part and cannot be withdrawn.

## Not supported yet

- Upgrading an installed server.
- Signing in without email.
- The administration page.
