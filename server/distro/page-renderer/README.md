# Read-only cloud browser (page renderer)

Opens one public page in a fresh Chromium, lets its scripts run and returns the final
HTML. Main AI uses it when an ordinary page read finds no usable text. It is the first
part of the cloud browser: in this mode there is no sign-in, clicking, typing, upload, download or
saved session, and nothing in it belongs to a user.

Not deployed. The node offers the tool only when the operator sets both
`PERSONAL_PAGE_RENDERER_SOCKET` and the release option `cloud-browser`.

## Path of one page

1. The owner approves a separate `render_public_page` card for the exact address on the
   paired device. It says that scripts run and that the page may contact other sites.
2. The node sends only that address to `serve.py` over a local UNIX socket.
3. `serve.py` runs one container and deletes it afterwards. It uses gVisor, a read-only
   image, no capabilities, no mounts and 1 CPU / 1 GB, and stops after 40 seconds.
4. The container's network has no route except `proxy.py`, which resolves names itself and
   connects only to public addresses on port 443.
5. `render.py` lets only GET requests for the page, scripts, styles and page data through.
   Form posts, beacons, frames, popups, WebSockets, images, media and moves to another
   host are stopped.
6. The node reads the HTML with the same text reader and limits as an ordinary page.

## Operable browser

With the release option `cloud-browser-actions` the same service also runs temporary
browsers that Main AI can operate on one public site: look, click, type, choose, scroll.
There is still no sign-in, upload, download, popup, frame or saved profile.

- The owner first approves an `open_browser_session` card for the site.
- Until something is typed, only GET requests pass, and page moves stay on that host.
- From the first typed or chosen value the page is offline. Page requests are stopped and
  `session.py` closes its gate to the proxy, so a preconnect cannot carry text in a host name.
- Submitting presses the control once and holds the one request it causes. The owner gets a
  `send_browser_request` card with a picture of the page, the address and all contents.
  Approval releases that same request. It is never built again or pressed again.
- A request to another host, an upload or an unreadable body is not sent. An approved
  request is not forwarded by a redirect to another host.
- Password, code, card and identity fields, sign-in, order and payment controls answer
  `owner_must_do`. The name checks cover English and Chinese only, so the card stays the
  real control.
- If the service fails while sending, the result is `sent_unknown` and nothing is retried.

`serve.py` starts one container per session and passes each step with `docker exec`. A
session ends after 11 idle minutes or 20 minutes in total. `sessions` in the configuration
limits how many run at once (default 2, each 1 CPU / 1 GB).

### Live picture and the owner's own turn

With the release option `cloud-browser-live` the owner watches the page in the conversation
and can do one step themselves, such as a sign-in, code or captcha.

- `session.py` keeps the newest JPEG picture and serves it from a second socket, so it also
  moves while a step runs. The App asks again and again with `view`; nothing is stored.
- `cloud_browser_ask_owner` pauses the reply with an `owner_browser_step` card. Only while
  that card waits may the owner tap, type, scroll or go back. The assistant has no control then.
- The page is online during that turn, including other public sites and frames, because
  sign-in pages need them. Popups, downloads and uploads stay off.
- What the owner enters passes through the node and is never saved, logged or shown to a
  model. Values in password, code, card and identity fields are removed from the page state.
- Approving the card gives the page back, possibly signed in. Then controls that could change
  the account, including plain links, need `cloud_browser_submit`, and its card says
  `possibly_by_the_owner`. These name checks cover English and Chinese only.
- The sign-in is deleted with the container. It is not kept for the next reply.

## Execution host and link

The browser should not run on the API host. `link/` keeps the node's local socket and passes
each frame over SSH:

1. Execution host: install as below, with a user `guduu-link` for the key, its user ID as
   `caller_uid`, and the socket unit's `SocketUser` set to it. Install `link/relay.py` and
   `wire.py` in `/usr/local/lib/guduu-page-renderer-relay`. Its `authorized_keys` line is
   `from="API_PRIVATE_IP",restrict,command="/usr/bin/python3 -B /usr/local/lib/guduu-page-renderer-relay/relay.py" ssh-ed25519 ...`.
   `from=` keeps the key usable from the API host alone, also where a project firewall rule
   still opens port 22 to everyone.
2. API host: install `link/link.py` and `wire.py` in `/usr/local/lib/guduu-page-renderer`,
   the socket unit unchanged, and `link/guduu-page-renderer@.service.in` as its service.
   Write `/etc/guduu-page-renderer-link.json` with `target` (`guduu-link@PRIVATE_IP`),
   `known_hosts` (the pinned host key) and `caller_uid` (65532), and put the private key in
   `/etc/guduu-page-renderer-link/key` (root only; systemd passes it as a credential).
   systemd 255 refuses `SocketUser=65532` when no account has that ID (`status=217/USER`), so
   create one without login first: group and user `guduu-node`, ID 65532, shell `nologin`.
   Pin the host key by comparing `ssh-keyscan` with the fingerprint read on the execution host.
3. Open SSH only from the API host's private address.

A failed link gives no answer. The node then reports an unknown result and repeats nothing.

## Installing (operator)

- Use a host with Docker and gVisor (`runsc`), not the host that runs the API (see above).
- Build with a current Playwright image, pinned by digest, and the same
  `PLAYWRIGHT_VERSION`. Rebuild for every browser security release.
- Create an `--internal` Docker network for renders. Run `proxy.py` from the same image
  (`--entrypoint python3 ... /app/proxy.py /config.json`) attached to this network and to
  one with Internet access. Give both networks fixed bridge names
  (`-o com.docker.network.bridge.name=...`) and drop host `INPUT` from those bridges
  (`iptables` and `ip6tables`, kept by a oneshot unit after Docker). An `--internal` network
  still reaches the host on its gateway address, including the host's SSH.
- Under gVisor, Docker's built-in resolver (127.0.0.11) does not answer, so the proxy cannot
  resolve names and every page fails. Mount a resolver file into the proxy container
  (`-v .../resolv.conf:/etc/resolv.conf:ro` with public resolvers). Render containers keep
  `--dns 127.0.0.1`: they resolve nothing themselves.
- The proxy configuration needs `bind` (its address on the internal network) and a
  non-empty `deny` list with the public networks of all GuDuu hosts.
- `/etc/guduu-page-renderer.json`: `image` (a `sha256:` ID), `runtime` (`runsc`),
  `network`, `proxy` (`http://IP:8767`) and `caller_uid` (65532).
- Install `serve.py` and `wire.py` in `/usr/local/lib/guduu-page-renderer` and both unit
  templates without the `.in` suffix. Mount the socket into the API container.

Eight connections can be open at the same time; `sessions` limits the browsers. Each page uses at most 40 MB per
connection and no model call.

## Tests

`python3 -m unittest test_page_renderer test_browser_session test_link` checks the contract. With
`RENDER_TEST_CHANNEL=chrome` (or `RENDER_TEST_BUNDLED=1`) and Playwright installed, it also
drives a real browser through the proxy against a local HTTPS site.

Before release, also check in the built image on the target host: gVisor start, internal
network isolation, refusal of host and metadata addresses, time and memory limits, and
container removal.

### Test host check, 2026-12-15

Source `ad8d300`, Playwright 1.66.0, gVisor `release-20261207.4`, Debian 13 execution host
(2 vCPU / 8 GB) and an Ubuntu API host in the same private network. Not a release.

- Render of a public page: about 5 s on the host, 6 s over the link.
- Operable session: open 6 to 10 s, each later step under 1 s on the host. A live picture
  takes 0.3 s on the host and 1.0 s over the link, because every frame opens a new SSH
  connection: about one picture a second in the App.
- From the render network every direct route failed: public addresses, metadata, the private
  network, both bridge gateways (after the host rule above; before it the gateway's SSH answered).
- The proxy refused metadata, private, loopback, GuDuu public addresses and port 80.
- Typing then submitting held one POST with all fields; approval sent it once; a second
  approval answered `not_sent`.
- A third session answered `busy` (limit 2). A 2 GB allocation in a session was OOM-killed.
  Sessions carry a 22-minute end. No container remained after `close`.
- Over the link a caller with another user ID was refused, and the key opened no shell.
- Some sites refuse data-centre addresses (DuckDuckGo answered 403); such pages read as
  `page_unavailable`.
