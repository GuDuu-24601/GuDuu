# Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
"""Add visible legal/source entry points to both MAS page shells at image build time."""
from pathlib import Path
import sys
import json
import re


def install(root, source_sha):
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha):
        raise ValueError("Invalid source digest")
    link = f'<a class="guduu-source-link" href="/assets/guduu/legal/index.html?v={source_sha}">{{{{ _("guduu.licenses_source") }}}}</a>'
    if any('guduu-source-link' in (root / name).read_text() for name in ('base.html', 'app.html')):
        raise ValueError('Source notice already installed')
    base = root / 'base.html'
    text = base.read_text()
    marker = '<span>© GUDUUOS INC.</span>'
    if text.count(marker) != 1:
        raise ValueError('Expected one branded login footer')
    base.write_text(text.replace(marker, marker + link))
    app = root / 'app.html'
    text = app.read_text()
    if text.count('<body>') != 1 or text.count('</head>') != 1:
        raise ValueError('Unexpected account page shell')
    # The account application controls #root; keep the source entry outside it.
    text = text.replace('<body>', '<body><nav class="guduu-source-offer" aria-label="Licenses and source">' + link + '</nav>')
    text = text.replace('</head>', f'<link rel="stylesheet" href="/assets/guduu/legal/source-offer.css?v={source_sha}"></head>')
    app.write_text(text)


if __name__ == '__main__':
    install(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())['sha256'])
