<div align="center">

# GuDuu: Your Personal AI, on a Server You Control

**[🌐 Website](https://www.guduu.co) · [📖 Install guide](docs/selfhost/guide.en.md) · [Quick start](#quick-start) · [What is coming](#what-is-coming) · [Roadmap](#roadmap) · [Contact](CONTACT.md)**

English · [繁體中文](README.zh-TW.md) · [日本語](README.ja.md) · [한국어](README.ko.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png">
  <img alt="GuDuu, personal AI on your own server" src="docs/assets/banner-light.png" width="760">
</picture>

![status: public beta](https://img.shields.io/badge/status-public%20beta-7EDC9A?labelColor=2B2F36)
[![TestFlight: 1.96.67 (147)](https://img.shields.io/badge/TestFlight-1.96.67%20%28147%29-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](https://testflight.apple.com/join/1FxhUgFM)
[![macOS: open source](https://img.shields.io/badge/macOS-open%20source-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#roadmap)
[![iOS: open source](https://img.shields.io/badge/iOS-open%20source-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#roadmap)
[![Windows: January 2027](https://img.shields.io/badge/Windows-January%202027-C9CED6?labelColor=2B2F36&logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0iI2ZmZiI%2BPHBhdGggZD0iTTIgMmg5LjV2OS41SDJ6TTEyLjUwMCAySDIydjkuNTAwaC05LjUwMHpNMiAxMi41MDBoOS41MDBWMjJIMnpNMTIuNTAwIDEyLjUwMEgyMlYyMmgtOS41MDB6Ii8%2BPC9zdmc%2B&logoColor=white)](#roadmap)
[![Android: January 2027](https://img.shields.io/badge/Android-January%202027-C9CED6?labelColor=2B2F36&logo=android&logoColor=white)](#roadmap)

[![license: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-8EC5FF?labelColor=2B2F36&logo=gnu&logoColor=white)](LICENSE)
![built with: Python, Swift](https://img.shields.io/badge/built%20with-Python%20%C2%B7%20Swift-8EC5FF?labelColor=2B2F36&logo=python&logoColor=white)
[![chat: Matrix](https://img.shields.io/badge/chat-Matrix-8EC5FF?labelColor=2B2F36&logo=matrix&logoColor=white)](https://matrix.org)

<a href="https://wa.me/16463257453"><img src="docs/assets/social/whatsapp.en.svg" alt="Social media: WhatsApp"></a><a href="https://x.com/GuDuuOS"><img src="docs/assets/social/x-guduuos.svg" alt="X: @GuDuuOS"></a><a href="https://x.com/AnzzoGD"><img src="docs/assets/social/x-anzzogd.svg" alt="X: @AnzzoGD"></a>

<table>
<tr><td><a href="#what-it-does"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/main-ai.en.dark.svg"><img alt="Main AI: Turns goals into steps (Available)" src="docs/assets/features/main-ai.en.light.svg"></picture></a></td><td><a href="#what-it-does"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/memory.en.dark.svg"><img alt="Memory: Edit or delete anytime (Available)" src="docs/assets/features/memory.en.light.svg"></picture></a></td></tr>
<tr><td><a href="#what-it-does"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/own-server.en.dark.svg"><img alt="Your server: App on your own server (Available)" src="docs/assets/features/own-server.en.light.svg"></picture></a></td><td><a href="#what-is-coming"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/sovereign-ai.en.dark.svg"><img alt="Sovereign AI: Private on your computer (Coming soon)" src="docs/assets/features/sovereign-ai.en.light.svg"></picture></a></td></tr>
</table>

</div>

GuDuu is a personal AI that keeps track of what you are trying to get done. It talks with
you, turns goals into steps, and follows up until the outcome is met. It remembers what
matters, and you can edit or delete that at any time. Chat runs on the open [Matrix](https://matrix.org) protocol, so people
and AI share the same conversations.

This repository is the open-source **personal edition**. It includes the server you
can run yourself and the Mac, iPhone and iPad apps. We plan to open the Windows and Android
apps in mid-January 2027.

> **Public beta.** You can try GuDuu on your own server: follow the
> [step-by-step guide](docs/selfhost/guide.en.md). Setup needs some command-line experience,
> and features can still change, so keep a backup. See
> [what works today](#what-works-today).

## Try the app

The app is not on the App Store yet. You can test it on an iPhone or iPad with iOS 17 or later.

**[Join the test on TestFlight](https://testflight.apple.com/join/1FxhUgFM)** · Current test version: **1.96.67 (147)**

1. Install Apple's free TestFlight app from the App Store, then open the link above.
2. In TestFlight, check that GuDuu shows version **1.96.67 (147)** before you install it. Do not choose
   an older version under **Previous Builds**.
3. If you already have an older version, tap **Update** in TestFlight.

Places are limited, and each version expires after 90 days. This is the official GuDuu app. It uses
the hosted service unless you choose your own server on the sign-in page, and it includes some
parts that are not in this repository. On a Mac, [build the app from source](apple/README.md).

## What it does

- **Main AI.** One assistant with access to your goals, files and history, and it asks
  before it acts on your behalf.
- **Goals.** Break a goal into steps, check them off against real results, and review
  unfinished goals on a schedule.
- **Memory you control.** See, confirm, edit and forget what the AI knows.
- **Messaging.** Private chats and channels with people and AI, on Matrix.
- **Files and research.** Generate documents and research public web pages with citations.
- **Connected apps.** Code for Google Workspace, Notion, Slack, GitHub, Dropbox and MCP
  servers. Browser sign-in to Google, Notion, Slack, Dropbox, X and
  OAuth-based MCP servers does not work on self-hosted servers yet.

<p align="center">
  <img alt="Main AI turns a running goal into a step-by-step plan" src="docs/assets/app-goal-plan.png" width="270">
  &nbsp;&nbsp;
  <img alt="Main AI drafts an email and waits for confirmation before sending" src="docs/assets/app-email-draft.png" width="270">
</p>

*The iPhone app in beta, with made-up conversations.*

## What is coming

### Sovereign AI: private by design

Our main direction. Sovereign AI is planned to keep your private life on hardware you own:

- **A model on your own computer.** Everyday requests run locally, starting with the Mac.
- **Your memory stays home.** Personal memory and knowledge are stored with you, encrypted.
- **Private details are hidden first.** When a task needs a larger cloud model, names,
  numbers and other sensitive details are replaced before anything leaves your computer.
- **You decide what is shared.** See exactly what would be sent, to whom and why, then
  approve or refuse.

The first version is planned for January 2027. It is in development and is not part of this
release.

### Open-source apps

- **Mac, iPhone and iPad:** open source, in [`apple/`](apple/README.md).
- **Windows and Android:** planned for mid-January 2027.

### Also planned

- Sign in to Google, Notion, Slack and other services from a self-hosted server
- One-command installation for Mac and Linux, in January 2027

These are plans, and dates may change. See the [roadmap](#roadmap) for the order.

## What works today

| Part | Status |
| --- | --- |
| Sign-in and Matrix messaging on a local server | Available, for development |
| Personal AI API in self-host mode with your own model key | Available; the administrator sets it in the app's Server settings, or on the setup page |
| Mac, iPhone and iPad app, built from source | Source available |
| Connecting the app to your own server | Available; choose it on the sign-in page |
| [Installer for your own server](server/distro/private-node/README.md) | Public beta; needs Docker, Python 3.11 or later and an email account for sign-in codes |
| One-command installer | Not yet; planned for January 2027 |

## Quick start

You need Docker with Compose, Python 3.12 and Git. Everything binds to `127.0.0.1`.

```bash
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock.txt
.venv/bin/python distro/dev/bootstrap.py
docker compose -f distro/dev/docker-compose.yml up -d --build
.venv/bin/python distro/dev/e2e_login.py
```

The last command signs in a test user, creates a room and sends a message, so you can see
that the stack works. This starts sign-in and messaging. To add the AI service, follow the
[personal API guide](server/distro/personal-api/README.md).

Stop the stack with `docker compose -f distro/dev/docker-compose.yml down`.
Do not expose this development setup to the internet: it writes sign-in codes to a local file.

## Repository layout

| Path | Contents |
| --- | --- |
| `server/` | Identity, messaging, Main AI, memory, goals, files and connectors |
| `apple/` | The Mac, iPhone and iPad app. See its [build guide](apple/README.md) |

## Roadmap

1. Server source and local development setup (this release)
2. Mac, iPhone and iPad app source (this release)
3. Windows and Android source (planned for mid-January 2027)
4. Sovereign AI: a private AI that runs on your own computer (first version planned for January 2027)
5. One-command installer for Mac and Linux (planned for January 2027)

## Open source and the hosted service

The personal edition is free software. You can use, modify, host and sell it under the
terms of the AGPL. The hosted GuDuu service, which includes model usage, is a separate
paid subscription. This source does not include service credentials or model credits.

## Enterprise

This repository is the personal edition. If your company or organization needs an enterprise
edition, [talk to us](CONTACT.md).

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and our [Code of Conduct](CODE_OF_CONDUCT.md).
Report security problems privately, as described in [SECURITY.md](SECURITY.md).

## License

Copyright © 2026 GUDUUOS INC. GuDuu's own code is licensed under
[AGPL-3.0-only](LICENSE). Third-party components keep their own licenses; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
The license does not cover the GuDuu name and logo; see [TRADEMARKS.md](TRADEMARKS.md).
