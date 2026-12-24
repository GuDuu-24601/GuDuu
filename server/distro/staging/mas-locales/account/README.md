# GuDuu account UI overlay

Source: https://github.com/element-hq/matrix-authentication-service
Commit: `97945cd9e7869bc5cdc4322bfc26cef552f11157` (v1.25.1).
Upstream frontend remains AGPL-3.0-only OR LicenseRef-Element-Commercial; retain
its copyright headers and license files. This overlay changes presentation only.

Apply `python3 patch.py /path/to/clean/upstream-checkout`, install using upstream
`pnpm-lock.yaml` and package-manager version (11.3.0) through Corepack.
Use the account build stage in the parent Dockerfile for a reproducible build. Publish the resulting assets and manifest
as a pair; never replace the authentication executable or database.

Coverage in this increment: account overview, edit-profile dialog, common actions,
email entry validation, and navigation labels. Other subpages still inherit
English fallback. Account deletion and device management are not considered
localized or brand-accepted by this patch. Do not describe it as complete coverage.
