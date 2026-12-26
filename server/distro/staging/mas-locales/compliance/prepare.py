#!/usr/bin/env python3
# Copyright (c) 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Build an allowlisted MAS context and its deterministic corresponding-source offer."""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile
import time
import urllib.request

COMMIT = '97945cd9e7869bc5cdc4322bfc26cef552f11157'
ARCHIVE_SHA256 = 'f485293c8085bcd87db7904528fce470e791555328ca65e46c359374828bc3d2'
URL = f'https://codeload.github.com/element-hq/matrix-authentication-service/tar.gz/{COMMIT}'
REL = Path('distro/staging/mas-locales/compliance')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked_path(value):
    path = PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts or str(path) != value:
        raise ValueError(f'Invalid archive path: {value}')
    return path


def upstream_files(archive):
    data = archive.read_bytes()
    if digest(data) != ARCHIVE_SHA256:
        raise ValueError('Upstream archive checksum mismatch')
    result = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        for entry in tar:
            path = checked_path(entry.name)
            if path.parts[0] != f'matrix-authentication-service-{COMMIT}':
                raise ValueError('Unexpected upstream archive root')
            if entry.isdir():
                continue
            if not entry.isfile():
                raise ValueError('Links and special files are not allowed')
            relative = str(PurePosixPath(*path.parts[1:]))
            result['upstream/' + relative] = (tar.extractfile(entry).read(), entry.mode & 0o111 != 0)
    return result


def collect(root, archive):
    files = upstream_files(archive)
    paths = json.loads((root / REL / 'source-files.json').read_text())['files']
    for relative in paths:
        checked_path(relative)
        source = root / relative
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(root.resolve()):
            raise ValueError(f'Unsafe or missing source input: {relative}')
        files[relative] = (source.read_bytes(), bool(source.stat().st_mode & 0o111))
    files['SOURCE-MANIFEST.json'] = (json.dumps({
        'upstream_commit': COMMIT,
        'upstream_archive_sha256': ARCHIVE_SHA256,
        'files': {name: digest(content) for name, (content, _) in sorted(files.items())},
    }, sort_keys=True, indent=2).encode() + b'\n', False)
    return files


def pack(files):
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode='wb', filename='', mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode='w') as tar:
            for name, (data, executable) in sorted(files.items()):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o755 if executable else 0o644
                info.mtime = 0
                tar.addfile(info, io.BytesIO(data))
    return output.getvalue()


def legal_page(filename, sha):
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>GuDuu — Licenses and source</title>
<style>code {{overflow-wrap:anywhere}}</style>
<body><main><h1>Licenses and corresponding source / 授權與對應原始碼</h1>
<p>This authentication service contains Matrix Authentication Service (MAS) 1.25.1,
modified by GUDUUOS INC. on 2026-10-06 for GuDuu presentation, localization and source access.</p>
<p>Copyright © 2025–2026 Element Creations Ltd.; © 2024–2025 New Vector Ltd.;
© 2021–2024 The Matrix.org Foundation C.I.C. Individual source-file notices also apply.</p>
<p>GuDuu modifications: Copyright © 2026 GUDUUOS INC.</p>
<p>The covered software is licensed under the GNU Affero General Public License, version 3 only.
You may use, modify and redistribute it under that license. It comes WITHOUT ANY WARRANTY,
including implied warranties of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.</p>
<p><a href="AGPL-3.0.txt?v={sha}">Read the full AGPL-3.0 license</a> ·
<a href="NOTICES.txt?v={sha}">Third-party and asset notices</a> ·
<a href="dependency-notices.txt?v={sha}">Frontend dependency notices</a></p>
<p><a href="{filename}" download>Download corresponding source / 下載對應原始碼 / 対応するソースをダウンロード / 해당 소스 다운로드</a></p>
<p>Download is free and requires no account. The archive includes the matching upstream source,
GuDuu modifications, dependency locks, build and installation instructions. See
<code>distro/staging/mas-locales/compliance/BUILD.txt</code> inside it.</p>
<p>此認證服務以 AGPL-3.0 提供，無擔保。你可以依該授權使用、修改及再散布；上方可免費下載對應原始碼。</p>
<p>この認証サービスは AGPL-3.0 に基づき提供され、無保証です。ライセンスに従って利用・変更・再配布できます。</p>
<p>이 인증 서비스는 AGPL-3.0에 따라 제공되며 보증이 없습니다. 해당 라이선스에 따라 사용·수정·재배포할 수 있습니다.</p>
<p>Source archive SHA-256: <code>{sha}</code></p></main></body></html>'''


def retained_offers(directory):
    """Read only immutable source archives, never config or unrelated legal files."""
    if directory is None:
        return {}
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('Unsafe or missing archive directory')
    offers = {}
    for path in sorted(directory.glob('source-*.tar.gz')):
        match = re.fullmatch(r'source-([0-9a-f]{64})\.tar\.gz', path.name)
        if not match or path.is_symlink() or not path.is_file():
            raise ValueError('Unsafe retained source archive: ' + path.name)
        data = path.read_bytes()
        if digest(data) != match[1]:
            raise ValueError('Retained source checksum mismatch: ' + path.name)
        offers[path.name] = data
    return offers


def write_immutable(directory, filename, data):
    """An interrupted write must never leave a truncated public archive."""
    target = directory / filename
    with tempfile.NamedTemporaryFile(dir=directory, prefix='.source-', delete=False) as temp:
        temporary = Path(temp.name)
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
    try:
        temporary.chmod(0o644)
        try:
            os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or target.read_bytes() != data:
                raise ValueError('Conflicting immutable source archive: ' + filename)
    finally:
        temporary.unlink()


def prepare(root, archive, output, retain=None, archive_store=None):
    if output.exists():
        raise ValueError('Output already exists; use a new directory to preserve prior offers')
    historical = retained_offers(retain)
    if archive_store is not None:
        if archive_store.is_symlink():
            raise ValueError('Unsafe archive store')
        archive_store.mkdir(parents=True, exist_ok=True)
        historical.update(retained_offers(archive_store))
    files = collect(root, archive)
    data = pack(files)
    sha = digest(data)
    output.mkdir(parents=True)
    for name, (content, executable) in files.items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        destination.chmod(0o755 if executable else 0o644)
    legal = output / '_legal'
    legal.mkdir()
    filename = f'source-{sha}.tar.gz'
    historical[filename] = data
    for name, content in historical.items():
        write_immutable(legal, name, content)
        if archive_store is not None:
            write_immutable(archive_store, name, content)
    (legal / 'index.html').write_text(legal_page(filename, sha))
    for name in ('AGPL-3.0.txt', 'NOTICES.txt', 'Apache-2.0.txt'):
        shutil.copyfile(root / REL / name, legal / name)
    (legal / 'source.json').write_text(json.dumps({'sha256': sha, 'file': filename, 'upstream_commit': COMMIT}, indent=2)+'\n')
    return sha


def download(url):
    """Download over a kept-alive connection, through the system's proxy if there is one.
    urllib always sends `Connection: close`, which on some networks ends the transfer
    early. The caller checks the digest. The installer has no httpx, so urllib is used there."""
    try:
        import httpx  # Installed with requirements-ci.lock.txt.
    except ImportError:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.read()
    for attempt in range(3):
        try:
            return httpx.get(url, timeout=60).raise_for_status().content
        except httpx.HTTPError:
            if attempt == 2:
                raise
            time.sleep(3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument('--upstream-archive', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--retain-offers', type=Path, help='Legal directory copied from the previously published image')
    parser.add_argument('--archive-store', type=Path, help='Persistent public-source-only archive outside release cleanup')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='guduu-mas-upstream-') as temp:
        archive = args.upstream_archive
        if archive is None:
            archive = Path(temp) / 'upstream.tar.gz'
            archive.write_bytes(download(URL))
        print(prepare(args.root, archive, args.output, args.retain_offers, args.archive_store))


if __name__ == '__main__':
    main()
