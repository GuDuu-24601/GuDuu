# Install your own GuDuu server

> **Public beta.** Keep a backup, and do not rely on this for important data yet. Upgrading an
> installed server is not supported.

`setup.py` prepares a server on a Linux or Mac machine, or on Windows inside WSL2, and starts it with Docker: sign-in,
chat and Main AI. It never changes your DNS, firewall or router.

The GuDuu apps use the hosted GuDuu service by default. To use your own server, tap the
server button at the top left of the sign-in screen, choose **Your own server** and enter
its address. After installation the server's administrator sets the model in the App's
**Server settings**; other accounts never choose an API.

## Before you start

A step-by-step guide with screenshots, in English, 繁體中文, 日本語 and 한국어, is in
[docs/selfhost](../../../docs/selfhost/README.md). This page is the reference.

- **A machine.** At least 2 CPU cores, 4 GiB of memory for Docker (8 GiB recommended) and
  15 GiB of free disk. A small cloud server works (tested on 2 cores, 8 GiB, Ubuntu 24.04),
  and so does a home computer (see *On a home computer*). The first install builds the
  services and takes 5 to 15 minutes.
- **Docker with the Compose plugin.** On Linux follow
  [Docker's install guide](https://docs.docker.com/engine/install/) and add your user to the
  `docker` group (`sudo usermod -aG docker $USER`, then sign in again). On a Mac or Windows,
  use Docker Desktop (on Windows, inside WSL2). `docker compose version` must work.
- **Python 3.11 or later and Git.** Ubuntu and Debian also need `sudo apt install python3-venv`.
  Get the source and install the installer's two packages, pinned with hashes:

  ```bash
  git clone https://github.com/GuDuu-24601/GuDuu.git
  cd GuDuu/server
  python3 -m venv ~/guduu-installer
  . ~/guduu-installer/bin/activate
  pip install --require-hashes -r distro/private-node/requirements.lock.txt
  ```

  Run every command below from `server/`, with the environment activated.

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

  `security` is `ssl` (usually port 465) or `starttls` (usually port 587); plain SMTP is
  refused. Many providers want an app password or an SMTP password rather than the account
  password (Gmail allows app passwords only with 2-Step Verification, and some Google
  Workspace accounts do not offer them). To change these settings later, edit
  `secrets/smtp.json` in the installation directory and run
  `docker compose -f /absolute/new/directory/compose.json restart identity`.

## With a domain

Recommended for a server on the internet. Point the domain at the server and open ports 80
and 443 first. Then, from `server/`:

```bash
python3 distro/private-node/setup.py \
  --directory /absolute/new/directory --domain chat.example.com \
  --smtp-config /absolute/smtp.json --start
```

- Caddy obtains and renews the certificate.
- Accounts look like `@name:chat.example.com`. The domain **cannot be changed later**.

## With only an IP address

For a server on your local network:

```bash
python3 distro/private-node/setup.py \
  --directory /absolute/new/directory --address 192.168.1.20 \
  --smtp-config /absolute/smtp.json --start
```

- Use the address other devices reach the server at. Only port 443 is needed.
- The installer creates a certificate for this server and prints its fingerprint. The app
  shows a fingerprint when it first connects: continue only if both are the same.
- The certificate lasts 820 days and is not renewed automatically.

## On a home computer

An install with an IP address works on your home network. To reach the server from outside,
first check how the internet can reach your computer:

```bash
python3 distro/private-node/doctor.py \
  --directory /absolute/new/directory --domain home.example.com --reach
```

It changes nothing. It says which DNS record to add, which port to forward, or that your
provider shares its address, so only IPv6, a private network or a small cloud server can work.

- **Port 443 is blocked:** add `--port 8448` to the install command, and enter the port in the
  app, for example `home.example.com:8448`.
- **Ports 80 and 443 are both blocked:** get the certificate through your DNS provider. Add
  `--dns-provider cloudflare --dns-token-file /absolute/cloudflare.token`. Only Cloudflare is
  supported for now. Use a token that can edit only that zone, in a file only you can read.
- **Nothing outside can get in:** join a private network. Run the
  [coordination server](../mesh-coordinator/README.md) on a machine with a public address,
  then add `--mesh-server` and `--mesh-key-file` to the install command, together with the DNS
  options above. The installer prints the address your domain must point to, and phones and
  computers join with the Tailscale app.

On a Mac, keep the installation inside your home folder. While the computer is off or asleep,
the app cannot reach the server and Main AI does not run.

## GuDuu numbers

People add friends by GuDuu number. The numbers come from GuDuu, so two servers never give out
the same one. A server with a domain asks `https://numbers.guduu.co` for small blocks by itself.
The request carries only the server's name, its key and how many numbers are used, never who
registered. The blocks given out, with the server names, are in a public log.

- In a private network, add the DNS TXT record that the installer prints before you start.
- Until the first block arrives, accounts work but have no number.
- A server with only an IP address makes its own numbers. They work on that server only.

GuDuu remembers which key each server name uses. **Keep the installation directory**: if you
install again into a new directory, the new installation has a new key, and GuDuu gives it no
numbers for the same name (`doctor.py` reports `KEY_CHANGED`). Restore the earlier directory
instead. A lost key cannot be moved to a new installation yet, so the only other way is a new
domain.

### Number adjustment orders

GuDuu cannot change your server's numbers. When it needs to (taking back numbers your server
never gave to anyone, or giving it a kept number such as a gift), it sends a signed order for
your server only. The `numbers` service collects orders but never carries one out;
`doctor.py --runtime` tells you when one waits. You decide (`DIR` is the installation
directory):

```bash
docker compose -f DIR/compose.json exec -T numbers python -m guduu_node_identity.number_inbox list
docker compose -f DIR/compose.json exec -T numbers python -m guduu_node_identity.number_inbox accept ORDER
docker compose -f DIR/compose.json exec -T numbers python -m guduu_node_identity.number_inbox refuse ORDER --reason "Still in use"
```

An order is open for 30 days; a refused or expired one changes nothing.

## If the installation stops

Run the same command again without `--smtp-config`. It continues with the files it already
created and keeps your data.

## Check the server

```bash
python3 distro/private-node/doctor.py --directory /absolute/new/directory --online --runtime
```

It changes nothing and says what to fix for each check that fails.

## Set up the server in the App

At the end the installer prints a setup code, single use and valid for 30 minutes.

1. In the App, choose **Your own server**, enter the address and sign in with your email.
   A newly pointed domain may not be reachable for a minute or two; try again then.
2. The App asks for the setup code. The account that enters it becomes the server's
   administrator, and only it sees **Server settings**.
3. Choose the model: an OpenAI-compatible address, model and key. For example OpenAI;
   another OpenAI-compatible service under **Other**, such as Google Gemini at
   `https://generativelanguage.googleapis.com/v1beta/openai`; or Ollama on the same machine at
   `http://host.docker.internal:11434/v1`. Every account on the server uses it, and the key is
   never shown again after saving.

Without the App, open the setup page link printed next to the code. For a new code (a new
administrator, or a lost account):

```bash
docker compose -f /absolute/new/directory/compose.json exec -T personal-api \
  python -c 'import app; app.setup_code()'
```

Notes for a model on your own machine:

- **It needs a GPU or a fast machine.** Main AI sends about 11,000 tokens of instructions
  with each message, and a reply that takes longer than about 100 seconds fails. In our test an
  8-core server without a GPU was too slow even for a 4B model.
- **Give it a context window of at least 16k tokens, preferably 32k.** Ollama's default can
  be smaller; set `OLLAMA_CONTEXT_LENGTH=32768` for the Ollama service.
- On Linux, Ollama listens only on the machine itself by default. Set `OLLAMA_HOST` so the
  containers can reach it, and keep its port (11434) closed to the internet.
- Small models may answer poorly. For a small server without a GPU, use a hosted API.

To change the model later, open **Server settings** in the App.

## Back up

Back up the installation directory, including `secrets/`, and the database. Without the keys
in that directory, saved data cannot be read.

## Chat with other servers

Off by default, and only for servers with a domain. Turn it on in the App's **Server settings**,
on the setup page, or run:

```bash
python3 distro/private-node/federation.py --directory /absolute/new/directory --mode open
```

Use `--mode allowlist --server partner.example` to allow only servers you name. Only
invite-only external conversations reach other servers. Messages in them are kept on every
server taking part and cannot be withdrawn.

## Not supported yet

- Upgrading an installed server.
- Signing in without email.
- The administration page.
