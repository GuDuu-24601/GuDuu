# Main AI service

Runs Main AI on your own server with your own model key. It does not use GuDuu's hosted
models or credits. The model provider you choose receives the content of your requests.

## Start it next to the local stack

First [start the local stack](../dev/README.md). Then, from `server/`:

```bash
docker build -f distro/personal-api/Dockerfile -t guduu-personal-api .
cat > personal.local.env <<'ENV'
PERSONAL_NODE_MODE=selfhost
PERSONAL_AI_ORIGIN=https://localhost
PERSONAL_AI_MATRIX=http://synapse:8008
PERSONAL_AI_SERVER=localhost
ENV
docker volume create guduu-personal
docker run --rm --user 0 -v guduu-personal:/data guduu-personal-api sh -c \
  'test -e /data/key || head -c 32 /dev/urandom > /data/key; chown -R 10001:10001 /data; chmod 600 /data/key'
docker run --rm --network guduu-dev_default --env-file personal.local.env \
  -v guduu-personal:/data guduu-personal-api python -c 'import app; app.install()'
docker run -d --name guduu-personal-api --network guduu-dev_default \
  --env-file personal.local.env -v guduu-personal:/data -p 127.0.0.1:8095:8095 guduu-personal-api
```

Check it with `curl -i http://127.0.0.1:8095/personal-ai/api/v1/chat`. It answers `401`
until you send a Matrix access token.

Back up `/data/key` together with the data. It encrypts saved keys and history, and they
cannot be read without it.

## People, invitations and Main AI controls

The apps also use the routes below `/organizations/api/v1` on the identity service: finding
people, joining with an invitation, and Main AI approvals, follow-ups and connectors. They
are set with `personal_workspace` in the identity configuration, and the local stack turns
them on. `personal_origin` must reach this container, and `web_client_url` must be the
same as `PERSONAL_AI_ORIGIN`. The first setup creates 10,000 account numbers, one per
account. They are unique on your server only.

Asking Main AI to reply inside a shared channel does not work on your own server yet.

## Set your model

### In the App

You choose one OpenAI-compatible provider for every account on the server. Print a
single-use setup code, valid for 30 minutes:

```bash
docker exec guduu-personal-api python -c 'import app; app.setup_code()'
```

Sign in to the server in the GuDuu App and enter the code. That account becomes the
server's administrator and sets the model in **Server settings**
(`/personal-ai/api/v1/server-setup`); a new code replaces the administrator. The installer
in `distro/private-node` prints the code for you.

### With the setup page

Without the App, print a single-use link, valid for 30 minutes:

```bash
docker exec guduu-personal-api python -c 'import app; app.setup_link()'
```

The page asks for the API address, model and key. It opens below `PERSONAL_AI_ORIGIN`, so
that address must reach this container over HTTPS. The local stack has no HTTPS proxy: use
the API below there. The model address must use HTTPS too, except on this machine or a
private network, for example Ollama at `http://host.docker.internal:11434/v1`. On Linux, start the container
with `--add-host host.docker.internal:host-gateway` to use that name.

The key is encrypted and never shown again. Changing the provider starts a new
conversation context for each account. Accounts with their own provider keep it.

### With the API

Requests need a Matrix access token as a bearer token and, for changes, the `Origin` you
set above.

1. `GET /personal-ai/api/v1/chat` returns the account `revision` and `custom_providers`.
2. `POST /personal-ai/api/v1/chat` with `action=settings`, that `revision`, `enabled=true`,
   `source=custom`, a listed `provider`, a `model` and your `key`.

A default provider list is built in. To change it, set
`PERSONAL_PROVIDER_CONFIG` to a read-only JSON file such as
`{"openai": "https://api.openai.com/v1"}`. The API never returns a saved key.

The apps do not have a screen for these settings yet.
