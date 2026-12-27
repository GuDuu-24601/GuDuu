# Run your own GuDuu server

This guide takes you from an empty server to talking with Main AI in the GuDuu App on
your own server. It takes about 30 minutes, including the first build.

[繁體中文](guide.zh-TW.md) · [日本語](guide.ja.md) · [한국어](guide.ko.md) ·
Reference: [server/distro/private-node/README.md](../../server/distro/private-node/README.md)

> GuDuu is a **Public Beta**. Expect changes before 1.0. Installing an update over an
> existing server is not covered yet.

## What you need

| | |
|---|---|
| **A server** | 2 CPU cores, 8 GiB of memory (at least 4 GiB for Docker), 15 GiB of free disk. This guide uses a cloud server with Ubuntu 24.04. A home computer also works; see the reference. |
| **A domain** | A name such as `chat.example.com` whose DNS record you can change. It becomes your server's permanent name. |
| **A mail account** | Its SMTP settings, used to send sign-in codes. Without it nobody can sign in. |
| **A model API** | An address, model name and key of an OpenAI-compatible API (OpenAI, Google Gemini, or Ollama on your own machine). |
| **The GuDuu App** | On a Mac, iPhone or iPad. |

Your server's accounts are separate from GuDuu's own service, and GuDuu credits are not
used: Main AI on your server uses the model API you choose, billed by its provider.

## 1. Point the domain at the server

1. In your DNS provider, add an **A record** for your domain with the server's public IPv4
   address (an **AAAA record** for IPv6).
2. Open **TCP ports 80 and 443** to the internet in the server's firewall. Port 80 is used
   only to obtain the HTTPS certificate.

The domain is also the name in every account, such as `@anna:chat.example.com`, and
**cannot be changed later**.

## 2. Install Docker, Git and Python

Sign in to the server with SSH and run:

```sh
sudo apt update
sudo apt install -y git python3-venv
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
```

Sign out and sign in again so that `docker` works without `sudo`, then check:

```sh
docker compose version
python3 --version
```

You need Docker with the compose plugin and Python 3.11 or later. On other systems, follow
[Docker's install guide](https://docs.docker.com/engine/install/).

## 3. Get GuDuu

```sh
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3 -m venv ~/guduu-installer
. ~/guduu-installer/bin/activate
pip install --require-hashes -r distro/private-node/requirements.lock.txt
```

Run the following steps from the `GuDuu/server` folder with the environment activated
(`. ~/guduu-installer/bin/activate` after signing in again).

## 4. Write the mail settings

Create a file only you can read, for example `~/smtp.json`:

```sh
nano ~/smtp.json
chmod 600 ~/smtp.json
```

```json
{"host": "smtp.example.com", "port": 465, "security": "ssl",
 "username": "noreply@example.com", "password": "your SMTP password",
 "sender": "noreply@example.com", "sender_name": "GuDuu"}
```

- Copy `host` and `port` from your mail provider's SMTP settings. `security` is `ssl`
  (usually port 465) or `starttls` (usually port 587).
- Many providers want an app password or SMTP password here, not the account password.
  Gmail offers app passwords only with 2-Step Verification, and some Google Workspace
  accounts cannot create them; use another provider then.
- `sender` must be an address the account may send from.

## 5. Install and start

Replace the domain with yours:

```sh
python3 distro/private-node/setup.py --directory ~/guduu-node \
  --domain chat.example.com --smtp-config ~/smtp.json --start
```

The first run builds the services and takes 5 to 15 minutes. At the end it prints:

```text
In the GuDuu App sign-in screen tap the server button, choose "Your own server" and enter: chat.example.com

Set up this server in the GuDuu App: sign in, then enter this setup code (single use, valid for 30 minutes):
    K7QDM-9P2FX
The account that enters it becomes this server's administrator.
```

Keep the setup code; you enter it in the App in step 8. The installation folder
(`~/guduu-node`) holds the server's keys: back it up together with the database.

## 6. Check the server

```sh
python3 distro/private-node/doctor.py --directory ~/guduu-node --online --runtime
```

Every check should show `pass`. A check that fails says what to do (`remedy`).

## 7. Sign in from the App

1. Open the GuDuu App. At the top left of the sign-in screen, tap the server button
   (**GuDuu official**).
2. Tap **Your own server**. The **Server address** field appears below it: enter your
   domain and tap **Connect**.

   ![Choose server](images/en/01-choose-server.png)

   If a newly pointed domain cannot be reached, wait a minute and tap **Connect** again.
3. The App shows your server and confirms its certificate. Tap **Use this server**.

   ![Server found](images/en/02-server-found.png)

4. Enter your email under **Email / GuDuu number** and continue. A 6-digit code arrives
   from the mail account you set in step 4 (check spam too). Enter it and tap
   **Verify and continue**. A new account can choose a display name here, or tap **Skip**.
   Then tap **Agree and sign in**.

   ![Sign-in code](images/en/03-email-code.png)

## 8. Become the administrator

Right after the first sign-in the App opens **Server settings** and asks for the
**Setup code** from step 5. On the Mac this is a page of **Settings** in the same window; on
iPhone and iPad it opens over the chat. Enter the code and tap **Confirm**. Your account
becomes the server's administrator; other accounts never see these settings. With **Later**
you can come back to it from **Settings**.

![Setup code](images/en/04-setup-code.png)

If the code expired (30 minutes) or was lost, print a new one on the server:

```sh
docker compose -f ~/guduu-node/compose.json exec -T personal-api python -c 'import app; app.setup_code()'
```

## 9. Choose the model

Under **Model provider** choose one:

- **OpenAI**: enter the **Model** (for example `gpt-4o-mini`) and your **API key**.
- **Other**: any OpenAI-compatible API. Enter its **API address**, **Model** and
  **API key**. For Google Gemini, the address is
  `https://generativelanguage.googleapis.com/v1beta/openai` and a small model is
  `gemini-3.1-flash-lite`.
- **Ollama**: a model on your own machine. It needs a GPU or a fast machine; see the
  reference for the details.

Tap **Save**. The key is stored on your server and is never shown again; leave the field
empty later to keep it.

![Model provider](images/en/05-model-provider.png)

**Chat with other servers** is off by default, so only accounts on your server can chat
with each other. You can change it here later.

## 10. Talk to Main AI

Tap **Finish**. After a short tour, send Main AI a message. The first time, the App
explains how Main AI uses your data: messages go to the model you chose and are handled
under its provider's rules. Tap **Agree and continue**. Main AI then answers with that model.

![Main AI reply](images/en/06-main-ai.png)

## Later

- **Server settings** stays in the App's **Settings** for the administrator. On the Mac, click
  the gear beside your name at the bottom left, then **Server settings**. It shows whether
  everything is working and lets you change the model or chat with other servers.

  ![Server settings](images/en/07-server-settings.png)

- **New members** open the App, choose your server and sign in with their email. Each
  account gets a GuDuu number.
- **Mail settings** live in `~/guduu-node/secrets/smtp.json`. After editing them, run
  `docker compose -f ~/guduu-node/compose.json restart identity`.
- **Backups**: the installation folder (including `secrets/` and the signing keys) and the
  database. Without the signing key other servers no longer recognise yours.
- **Installing again**: reuse the same installation folder. A new folder has a new key, and
  GuDuu gives no numbers to it under the same domain.

## Troubleshooting

| What you see | What to do |
|---|---|
| The App says it couldn't reach the address | Wait a minute after changing DNS and try again. Check ports 80 and 443 and run step 6. |
| No sign-in code arrives | Check spam. Check `smtp.json` (host, port, security, app password) and restart `identity`. |
| "The authentication response could not be verified. Please start again." right after reinstalling the server | Try once more. The App then registers itself with the reinstalled server again. |
| "Secure storage is unavailable" in a build you compiled yourself | Sign the build with your development team; unsigned builds cannot use the keychain. |
| The setup code is refused | It is single use and valid 30 minutes; print a new one (step 8). |
| Step 6 reports `numbers` with `KEY_CHANGED` | The domain was installed before with another key. Use the earlier installation folder, or a new domain. |
| Main AI does not answer | In **Server settings**, check the address, model and key; the provider must accept the key. |
