# Private-network coordination server

When the internet cannot reach a home server (no IPv6, shared IPv4 or blocked ports),
the owner's devices and invited friends can join a private WireGuard network instead.
The home-server side is described in `distro/private-node/README.md` ("In a private network").

This directory runs the coordination server, [Headscale](https://github.com/juanfont/headscale)
(BSD-3-Clause), pinned by digest. It:

- introduces devices to each other, and they then usually connect directly (NAT
  traversal);
- relays their traffic itself only when no direct path is found. Its embedded relay
  forwards WireGuard packets, which stay end-to-end encrypted. Tailscale's public relays
  are not used;
- never changes members' DNS, sends no update checks and uploads no logs.

It needs a machine with a public address and TCP 80 and 443 (certificate and
introductions) and UDP 3478 (finding each device's public address) open.

```sh
python3 distro/mesh-coordinator/coordinator.py --directory /absolute/new/directory \
  --domain mesh.example.com --start
```

## Members and devices

- **A home server** joins with a one-time key, valid for one hour. The key is written to
  a new owner-only file and never printed:

  ```sh
  python3 distro/mesh-coordinator/coordinator.py --directory DIR --key-for alice --key-file /absolute/alice.key
  ```

  Give that file to the home server's installer (`--mesh-key-file`).
- **A phone or computer** signs in from the Tailscale app with a custom coordination
  server, `https://mesh.example.com`. The sign-in page shows a registration key. Approve
  it for a member:

  ```sh
  python3 distro/mesh-coordinator/coordinator.py --directory DIR --approve <key> --user alice
  ```
- `--status` shows the number of members and devices and how many are online; it
  never lists names.

Every member's devices can reach each other's devices. The servers still require
sign-in, and federation still follows each server's own allowlist.

## Not covered yet

- GuDuu does not run this service for you: run it on a server of your own.
- Rules that limit which members' devices may reach which (Headscale policies).
- Joining the network from inside the GuDuu App; for now the Tailscale app does that.
