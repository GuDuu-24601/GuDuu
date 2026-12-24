#!/usr/bin/env python3
# Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
"""Rebuild the source offer using only the files shipped in the source archive."""
import json
from pathlib import Path
import shutil
from prepare import REL, COMMIT, ARCHIVE_SHA256, checked_path, digest, pack, legal_page


def rebuild(root):
    paths = json.loads((root / REL / 'source-files.json').read_text())['files']
    paths += [str(p.relative_to(root)) for p in (root / 'upstream').rglob('*') if p.is_file() or p.is_symlink()]
    files = {}
    for name in sorted(paths):
        checked_path(name)
        source = root / name
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(root.resolve()):
            raise ValueError('Unsafe source path: ' + name)
        files[name] = (source.read_bytes(), bool(source.stat().st_mode & 0o111))
    files['SOURCE-MANIFEST.json'] = (json.dumps({
        'upstream_commit': COMMIT, 'upstream_archive_sha256': ARCHIVE_SHA256,
        'files': {name: digest(data) for name, (data, _) in sorted(files.items())},
    }, sort_keys=True, indent=2).encode() + b'\n', False)
    (root / 'SOURCE-MANIFEST.json').write_bytes(files['SOURCE-MANIFEST.json'][0])
    archive = pack(files)
    sha = digest(archive)
    legal = root / '_legal'
    legal.mkdir(exist_ok=True)
    filename = f'source-{sha}.tar.gz'
    (legal / filename).write_bytes(archive)
    (legal / 'index.html').write_text(legal_page(filename, sha))
    for name in ('AGPL-3.0.txt', 'NOTICES.txt', 'Apache-2.0.txt'):
        shutil.copyfile(root / REL / name, legal / name)
    (legal / 'source.json').write_text(json.dumps({'sha256':sha,'file':filename,'upstream_commit':COMMIT},indent=2)+'\n')
    return sha


if __name__ == '__main__':
    print(rebuild(Path(__file__).resolve().parents[4]))
