// Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
const sass = require('sass');
const fs = require('node:fs');
const path = require('node:path');
const source = path.resolve(__dirname, '../../../../../assets/identity-auth/mas.scss');
const output = process.argv[2];
if (!output) throw new Error('Provide an output CSS path');
fs.writeFileSync(output, sass.compile(source, {style: 'compressed'}).css + '\n');
