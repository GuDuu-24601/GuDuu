# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit additive directory install/backfill using the configured service database identity."""
import json
import os
from pathlib import Path
from sqlalchemy import select
from .serve import engine_from_config
from .people import install, people, introductions


def main():
    engine = engine_from_config(json.loads(Path(os.environ['GUDUU_IDENTITY_CONFIG']).read_text()))
    install(engine)
    # Verify the configured business identity can read and write the installed table.
    with engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(select(people.c.number).limit(1))
        conn.execute(people.update().where(people.c.address == '__permission_probe__').values(revision=1))
        conn.execute(select(introductions.c.revision).limit(1))
        conn.execute(introductions.update().where(introductions.c.address == '__permission_probe__').values(revision=1))
        transaction.rollback()
    engine.dispose()
    print('Directory installed and service access verified')

if __name__ == '__main__':
    main()
