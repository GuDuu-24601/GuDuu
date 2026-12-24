# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Pinned original OpenMausBot packages, with GuDuu-specific capability status.

Installation is not a tool grant. Preserve upstream files and metadata verbatim;
never execute HTML, shell commands or original triggerTerms during discovery.
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / 'vendor' / 'openmausbot'
COMMIT = 'f55d45c6e0764ec78e5ba8b0427150656dc94c92'
REPOSITORY = 'milind-soni/OpenMausBot'
SPECS = {
    'create-verification-skill': ('驗證技能生成', ['技能建立與撤銷工具', '應用操作與實際驗證環境']),
    'data-dashboards': ('資料儀表板', ['HTML 預覽工具', '資料查詢與匯出工具']),
    'phone-harness': ('Android 手機操作', ['已授權的 Android 手機與 phone 工具連接']),
    'social-posts': ('社交貼文預覽', ['HTML 預覽工具']),
}
IDS = frozenset('openmausbot-' + name for name in SPECS)


def provenance():
    value = json.loads((ROOT / 'provenance.json').read_text())
    if value['commit'] != COMMIT or value['repository'] != REPOSITORY:
        raise ValueError('OPENMAUSBOT_SOURCE_CHANGED')
    return value


def read_verified(path, source):
    # Paths come only from the committed package manifest or fixed names below.
    if path not in source['files'] or any(part in ('', '.', '..') for part in path.split('/')):
        raise ValueError('OPENMAUSBOT_FILE_NOT_AVAILABLE')
    raw = (ROOT / path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != source['files'][path]:
        raise ValueError('OPENMAUSBOT_PACKAGE_CHANGED')
    return raw.decode('utf-8')


def _catalog(account):
    source = provenance()
    # Include license and notices in the package; retain notices in original HTML.
    read_verified('LICENSE', source)
    read_verified('NOTICE', source)
    result = []
    for name, (label, missing) in SPECS.items():
        prefix = 'skills/' + name + '/'
        manifest = json.loads(read_verified(prefix + 'manifest.json', source))
        if manifest['id'] != name:
            raise ValueError('OPENMAUSBOT_MANIFEST_CHANGED')
        content = read_verified(prefix + 'SKILL.md', source)
        package_files = []
        for path in source['files']:
            if path.startswith(prefix):
                read_verified(path, source)
                package_files.append({'path': path, 'sha256': source['files'][path]})
        identity = 'openmausbot-' + name
        result.append(dict(
            id=identity, name='OpenMausBot · ' + label,
            description=manifest['description'], content=content,
            # Unavailable execution environments must not interrupt ordinary chat
            # through automatic selection. An explicit toggle never clears missing.
            enabled=account.get('skill_enabled', {}).get(identity, False),
            source='builtin', missing=list(missing), version=1,
            provenance=dict(provider='github', repository=REPOSITORY, commit=COMMIT,
                            path=prefix + 'SKILL.md', license='Apache-2.0'),
            package_version=manifest['version'], package_files=package_files,
            installed=True, execution_available=False,
            connection_status='installed_needs_connection',
        ))
    return result


def catalog(account):
    try:
        return _catalog(account)
    except (OSError, ValueError, KeyError, TypeError):
        # A broken optional package must not break the personal AI snapshot/login.
        # Do not fall back to unverified text or claim an incomplete install works.
        return [dict(id='openmausbot-' + name, name='OpenMausBot · ' + label,
                     description='原始技能套件需要修復，尚不可使用。', content='',
                     enabled=False, source='builtin', missing=['技能套件完整性核對未完成'],
                     version=1, installed=False, execution_available=False,
                     connection_status='package_unavailable')
                for name, (label, _) in SPECS.items()]
