# Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu presentation patch for MAS 97945cd9e7869bc5cdc4322bfc26cef552f11157.

Only display values change. GraphQL identifiers and mutations stay upstream.
"""
import json
import sys
from pathlib import Path
root = Path(sys.argv[1])
import hashlib
# Validate unpatched source content; source archives do not carry private Git metadata.
expected = {'frontend/src/components/UserGreeting/UserGreeting.tsx': '65396733e5952a52e83e61a25e37ecf29c710f8c531668548ce108f451c30123', 'frontend/locales/en.json': '90e2e95a42fa22884d9e1794a3049b7f3993ecf15e6ad796bc31ff627126afb4', 'package.json': '64be3781ec87213e396d20793c4ccb41476c1fc338349c393e7210a851300dd2', 'pnpm-lock.yaml': '884d602213e5bfc3c78a748eed3591ee4ae8d43fd0cfd352c8a6fda72cb4b9a8'}
for name, digest in expected.items():
    if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
        raise ValueError('Expected pristine MAS 97945cd9 source: ' + name)

source = root / 'frontend/src/components/UserGreeting/UserGreeting.tsx'
s = source.read_text()
assert s.count('name={data.matrix.displayName || data.matrix.mxid}') == 2
assert s.count('value={data.matrix.mxid} readOnly') == 1
s = s.replace('import ', '// GuDuu modification: present GuDuu identity without a protocol domain.\nimport ', 1)
# The ID still identifies the avatar internally. Its accessible name is public UI.
s = s.replace('name={data.matrix.displayName || data.matrix.mxid}', 'aria-label={data.matrix.displayName || "GuDuu"} name={data.matrix.displayName || "GuDuu"}')
# Replace only display text and the read-only profile field, never GraphQL IDs.
s = s.replace('              {data.matrix.mxid}\n', '              {data.matrix.mxid.replace(/^@([^:]+):.*$/, "$1")}\n')
s = s.replace('            {data.matrix.mxid}\n', '            {data.matrix.mxid.replace(/^@([^:]+):.*$/, "$1")}\n')
s = s.replace('value={data.matrix.mxid} readOnly', 'value={data.matrix.mxid.replace(/^@([^:]+):.*$/, "$1")} readOnly')
source.write_text(s)
base = json.loads((root / 'frontend/locales/en.json').read_text())
overrides = json.loads((Path(__file__).parent / 'labels.json').read_text())
for lang, rows in overrides.items():
    catalog = json.loads(json.dumps(base))
    for key, value in rows.items():
        parts = key.split('.')
        obj = catalog
        for part in parts[:-1]: obj = obj[part]
        obj[parts[-1]] = value
    (root / f'frontend/locales/{lang}.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2)+'\n')

# Keep upstream behavior assertions; update only reviewed presentation snapshots.
for name in ('index', 'sessions'):
    snapshot = root / f'frontend/tests/routes/account/__snapshots__/{name}.test.tsx.snap'
    value = snapshot.read_text().replace('Your account', 'Your GuDuu account')
    if name in ('index', 'sessions'):
        value = value.replace('aria-label="@alice:example.com"', 'aria-label="Alice"')
        value = value.replace('@alice:example.com', 'alice').replace('Username', 'GuDuu identity')
    snapshot.write_text(value)
