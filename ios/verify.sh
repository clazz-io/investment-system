#!/bin/bash
# Validate one fresh synthetic export across the Python and Swift boundary.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
plutil -lint ios/Cockpit.xcodeproj/project.pbxproj
device=""
if [[ "${RUN_IPHONE_SIMULATOR:-0}" == 1 ]] && xcrun --sdk iphonesimulator --show-sdk-path >/dev/null 2>&1; then
    # Create a disposable test device. Never install or launch on a user's existing phone.
    device="$(xcrun simctl list devices available -j | python -c '
import json, subprocess, sys
groups = json.load(sys.stdin)["devices"]
phones = [(key, phone["deviceTypeIdentifier"]) for key, devices in groups.items()
          if ".iOS-" in key for phone in devices if phone["name"].startswith("iPhone")]
if not phones:
    sys.exit("No iPhone runtime on this runner")
runtime, model = next((phone for phone in phones if phone[1].endswith(("-17", "-16", "-15"))), phones[0])
print(subprocess.check_output(["xcrun", "simctl", "create", "WealthOS CI", model, runtime], text=True).strip())
')"
    trap 'xcrun simctl shutdown "$device" 2>/dev/null || true; xcrun simctl delete "$device"; rm -rf "$tmp"' EXIT
    # Overlap a cold boot with compilation and wait before installing.
    xcrun simctl boot "$device"
fi
if ! xcrun --sdk iphonesimulator --show-sdk-path >/dev/null 2>&1; then
    swiftc -frontend -parse -target arm64-apple-ios17.0-simulator ios/Cockpit/*.swift ios/Tests/ReviewFlow.swift
fi
sdk="$(xcrun --sdk macosx --show-sdk-path)"
# Some Command Line Tools installations omit the SwiftUI macro plugin for the newest SDK.
if [[ "$(xcode-select -p)" == */CommandLineTools && -d "$(dirname "$sdk")/MacOSX26.5.sdk" ]]; then
    sdk="$(dirname "$sdk")/MacOSX26.5.sdk"
fi
compile=(swiftc -sdk "${MACOS_SDK:-$sdk}" -target "$(uname -m)-apple-macos14.0" -swift-version 5)
"${compile[@]}" -D COCKPIT_TESTS ios/Cockpit/*.swift ios/Tests/Smoke.swift -o "$tmp/reader"
# The real-service writer requires an explicitly provisioned empty synthetic space.
"${compile[@]}" -D COCKPIT_TESTS -typecheck ios/Cockpit/*.swift ios/Tests/LiveCommands.swift
python scripts/cockpit_demo.py --out "$tmp/demo" > "$tmp/synthetic.json"
exporter=(ledger research mobile-export --db "$tmp/demo/account.sqlite3" --research-db "$tmp/demo/research.sqlite3")
"${exporter[@]}" --account fixture --output "$tmp/default.mobile.json"
"${exporter[@]}" --account fixture --include-balances --output "$tmp/balances.mobile.json"
"${exporter[@]}" --account empty --output "$tmp/unknown.mobile.json"
before="$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["before"])' "$tmp/demo/summary.json")"
"${exporter[@]}" --account fixture --as-of "$before" --output "$tmp/earlier.mobile.json"
sid="$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["security"])' "$tmp/demo/summary.json")"
"${exporter[@]}" --account empty --track-security "$sid" --output "$tmp/watch.mobile.json"
"${exporter[@]}" --account fixture --schema-version 1 --output "$tmp/legacy.mobile.json"
sample=ios/Cockpit/Resources/Sample.json
"$tmp/reader" "$sample" "$tmp/default.mobile.json" "$tmp/balances.mobile.json" \
    "$tmp/unknown.mobile.json" "$tmp/earlier.mobile.json" "$tmp/watch.mobile.json" "$tmp/legacy.mobile.json"
python ios/Tests/sync_fixture.py host "$tmp/reader"

if xcrun --sdk iphonesimulator --show-sdk-path >/dev/null 2>&1; then
    common=(-project ios/Cockpit.xcodeproj -scheme Cockpit -configuration Debug -derivedDataPath "$tmp/derived")
    if [[ "${RUN_IPHONE_SIMULATOR:-0}" == 1 ]]; then
        common+=(-destination "platform=iOS Simulator,id=$device" -parallel-testing-enabled NO)
        xcodebuild "${common[@]}" build-for-testing
    else
        xcodebuild "${common[@]}" -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' \
            CODE_SIGNING_ALLOWED=NO build
    fi
    simulator_app="$tmp/derived/Build/Products/Debug-iphonesimulator/Cockpit.app"
    cmp "$sample" "$simulator_app/Sample.json"
    cmp ios/Cockpit/Resources/Journey.json "$simulator_app/Journey.json"
    cmp ios/Cockpit/Resources/Ledger.json "$simulator_app/Ledger.json"
    cmp ios/Cockpit/Resources/June.json "$simulator_app/June.json"
    echo "iOS Simulator build and bundled synthetic sample verified"
    if [[ "${RUN_IPHONE_SIMULATOR:-0}" == 1 ]]; then
        xcrun simctl bootstatus "$device"
        xcrun simctl install "$device" "$simulator_app"
        launched="$(xcrun simctl launch "$device" io.clazz.InvestmentCockpit)"
        sleep 5
        kill -0 "${launched##* }"
        xcrun simctl terminate "$device" io.clazz.InvestmentCockpit
        echo "iPhone Simulator launch smoke test passed"
        if [[ "${RUN_READING_FLOW:-0}" == 1 ]]; then
            out="${COCKPIT_TEST_OUTPUT:-$PWD/ios/build/synthetic-flow}"
            mkdir -p "$out"
            xcrun simctl io "$device" recordVideo --codec=h264 --force "$out/review.mp4" &
            recorder=$!
            status=0
            python ios/Tests/sync_fixture.py simulator "$device" \
                xcodebuild "${common[@]}" test-without-building -resultBundlePath "$tmp/reading.xcresult" \
                -only-testing:CockpitUITests/LinkFlow -only-testing:CockpitUITests/ReviewFlow || status=$?
            kill -INT "$recorder" 2>/dev/null || true
            wait "$recorder" || true
            xcrun xcresulttool export attachments --path "$tmp/reading.xcresult" --output-path "$out/stills"
            if [[ $status -ne 0 ]]; then exit "$status"; fi
        fi
    fi
elif [[ "${REQUIRE_IOS_BUILD:-0}" == 1 ]]; then
    echo "iOS Simulator SDK required. Select full Xcode." >&2
    exit 1
else
    echo "Skipped iOS build: iOS Simulator SDK unavailable. Only host tests and iOS parsing ran."
fi

if [[ "${1:-}" == --preview ]]; then
    app="$tmp/Cockpit.app"
    mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" ios/build
    "${compile[@]}" -parse-as-library ios/Cockpit/*.swift -o "$app/Contents/MacOS/Cockpit"
    cp "$sample" ios/Cockpit/Resources/{June,Ledger,Journey}.json "$app/Contents/Resources/"
    cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Cockpit</string>
<key>CFBundleIdentifier</key><string>io.clazz.InvestmentCockpit.preview</string>
<key>CFBundleName</key><string>WealthOS 预览</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>5</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>CFBundleDevelopmentRegion</key><string>zh-Hans</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSPrincipalClass</key><string>NSApplication</string>
</dict></plist>
PLIST
    codesign --force --sign - "$app"
    ditto "$app" ios/build/Cockpit.app
    codesign --verify --strict ios/build/Cockpit.app
    echo "Local macOS preview ready: ios/build/Cockpit.app"
fi
