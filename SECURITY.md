# Security policy

## Report a vulnerability

Please do not open a public issue. Use **Security → Report a vulnerability** in this
repository, or email support@guduu.co with the subject "Security report".

Include the affected version or commit, the steps to reproduce, and what an attacker could
do. Leave out other people's data and any real credentials.

We will confirm that we received the report, keep you informed while we investigate, and
credit you when a fix is published unless you ask us not to.

## Supported versions

GuDuu is a developer preview. Security fixes go to the latest version on `main`.

## Testing safely

Test only on your own server and accounts. Do not access other people's data, disrupt the
hosted GuDuu service, or use social engineering.

The setup in `server/distro/dev` is for local development only. Its reduced protections,
such as writing sign-in codes to a file, are intended and are not vulnerabilities.
