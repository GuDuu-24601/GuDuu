#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p artifacts/ci
# Create a new simulator so tests never touch an existing user's app state.
runtime=$(xcrun simctl list runtimes -j | python3 -c 'import json,sys; rows=[r for r in json.load(sys.stdin)["runtimes"] if r.get("isAvailable") and r["identifier"].startswith("com.apple.CoreSimulator.SimRuntime.iOS-")]; assert rows,"No available iOS runtime"; print(max(rows,key=lambda r:tuple(map(int,r["version"].split("."))))["identifier"])')
device_type=$(xcrun simctl list runtimes -j | python3 -c 'import json,sys; runtime=sys.argv[1]; r=next(r for r in json.load(sys.stdin)["runtimes"] if r["identifier"]==runtime); print(next(d["identifier"] for d in r["supportedDeviceTypes"] if d.get("productFamily")=="iPhone"))' "$runtime")
device=$(xcrun simctl create "GuDuu CI ${GITHUB_RUN_ID:-local}-$$" "$device_type" "$runtime")
cleanup() {
  xcrun simctl shutdown "$device" >/dev/null 2>&1 || true
  xcrun simctl delete "$device" >/dev/null 2>&1 || true
}
trap cleanup EXIT
xcodebuild test -project GuDuu.xcodeproj -scheme GuDuu \
  -destination "platform=iOS Simulator,id=$device" \
  -derivedDataPath artifacts/ci/DerivedData.noindex \
  -resultBundlePath "artifacts/ci/tests-${GITHUB_RUN_ID:-local}-$$.xcresult" \
  -disableAutomaticPackageResolution -onlyUsePackageVersionsFromResolvedFile \
  CODE_SIGNING_ALLOWED=YES CODE_SIGN_IDENTITY=- DEVELOPMENT_TEAM= "$@" | tee artifacts/ci/xcodebuild.log
