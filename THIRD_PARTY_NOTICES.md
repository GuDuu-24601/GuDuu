# Third-party notices

GuDuu's own code is AGPL-3.0-only. This repository also contains the material below, which
keeps its own license. Packages and container images downloaded during a build are not
listed here; their licenses come with them.

| Material in `server/` | Location | License |
| --- | --- | --- |
| OpenMausBot skills | `editions/global/personal/vendor/openmausbot/` | Apache-2.0; `LICENSE` and `NOTICE` in that folder |
| Mattermost styles | `node/identity/guduu_node_identity/static/` | Apache-2.0; `MATTERMOST-LICENSE.txt` |
| QR Code Generator for JavaScript, © 2009 Kazuhiko Arase | `node/identity/guduu_node_identity/static/qrcode.js` | MIT; `QRCODE-LICENSE.txt` |
| Noto Sans SC, © 2014–2021 Adobe | `editions/global/personal/pdf_assets/` | SIL OFL 1.1; `OFL.txt` |
| Open Sans 1.10, © 2010–2011 Google | `node/identity/guduu_node_identity/static/fonts/` | Apache-2.0; `LICENSES/Apache-2.0.txt` |
| Metropolis, © 2016 Chris Simpson | `node/identity/guduu_node_identity/static/fonts/` | Unlicense (public domain); the original repository was deleted, [archived copy](https://github.com/dw5/Metropolis) |

The server installer downloads the source of
[Matrix Authentication Service](https://github.com/element-hq/matrix-authentication-service)
(AGPL-3.0) and builds the sign-in service from it, with GuDuu's changes in
`distro/staging/mas-locales/`. The notices are in `compliance/NOTICES.txt` in that folder, and
every installed server offers the matching source for download.

| Material in `apple/` | Location | License |
| --- | --- | --- |
| Petal menu geometry and motion from Filee, © 2026 Myeonggu Kim (KnifeLemon) and Filee contributors | `GuDuu/Features/Home/PetalMenuViews.swift` | MIT; `GuDuu/Resources/Filee-LICENSE.txt` |
| Notices for the Swift packages the app downloads | `GuDuu/Resources/ThirdPartyNotices.txt` | Listed for each package |

An earlier private version of Main AI ran on
[nanoMuse](https://github.com/nano-muse/nanoMuse) (GPL-3.0-or-later). That runtime has been
replaced and is not part of this repository.

Product names and logos belong to their owners.
