#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Run sign-in, installer, contract and package tests in isolated processes without internet access."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from test_personal_ci import ROOT, run_module

LOOPBACK = {"test_federation.py", "test_workspace.py"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    report = args.report.resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    paths = sorted(p for folder in ("node/identity/tests", "node/org/tests", "contracts/tests", "packages/editions/tests",
                                    "packages/identity/tests", "packages/weekly-usage/tests", "editions/global/tests",
                                    "distro/private-node", "distro/staging/mas-locales/compliance")
                   for p in (ROOT / folder).glob("test_*.py"))
    # The installer has its own report folder, because some of its file names repeat.
    folder = lambda p: report.parent / "installer" if ROOT / "distro" in p.parents else report.parent
    (report.parent / "installer").mkdir(exist_ok=True)
    assert len({(folder(p), p.stem) for p in paths}) == len(paths), "Ambiguous report filename"
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(lambda p: run_module(p, folder(p), allow_loopback=p.name in LOOPBACK), paths))
    passed = bool(rows) and all(row["status"] == "passed" for row in rows)
    report.write_text(json.dumps({"status": "passed" if passed else "failed", "modules": rows}, indent=2) + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
