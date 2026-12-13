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
    # Only opt in on a disposable runner. Do not select a developer's own simulator.
    device="$(xcrun simctl list devices available -j | python -c '
import json, sys
groups = json.load(sys.stdin)["devices"]
phones = [d for key, devices in groups.items() if ".iOS-" in key
          for d in devices if d["name"].startswith("iPhone") and d["state"] == "Shutdown"]
print(phones[-1]["udid"] if phones else "")
')"
    # Overlap the cold boot with compilation. Still wait for bootstatus before installing the app.
    if [[ -n "$device" ]]; then
        xcrun simctl boot "$device"
        trap 'xcrun simctl shutdown "$device" >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
    fi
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

if xcrun --sdk iphonesimulator --show-sdk-path >/dev/null 2>&1; then
    xcodebuild -project ios/Cockpit.xcodeproj -scheme Cockpit -configuration Debug \
        -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' \
        -derivedDataPath "$tmp/derived" CODE_SIGNING_ALLOWED=NO build
    simulator_app="$tmp/derived/Build/Products/Debug-iphonesimulator/Cockpit.app"
    cmp "$sample" "$simulator_app/Sample.json"
    cmp ios/Cockpit/Resources/June.json "$simulator_app/June.json"
    echo "iOS Simulator build and bundled synthetic sample verified"
    if [[ "${RUN_IPHONE_SIMULATOR:-0}" == 1 ]]; then
        if [[ -n "$device" ]]; then
            xcrun simctl bootstatus "$device"
            xcrun simctl install "$device" "$simulator_app"
            launched="$(xcrun simctl launch "$device" io.clazz.InvestmentCockpit)"
            sleep 5
            kill -0 "${launched##* }"
            xcrun simctl terminate "$device" io.clazz.InvestmentCockpit
            echo "iPhone Simulator launch smoke test passed"
            if [[ "${RUN_READING_FLOW:-0}" == 1 ]]; then
                out="$PWD/ios/build/synthetic-flow"
                mkdir -p "$out"
                xcrun simctl io "$device" recordVideo --codec=h264 --force "$out/review.mp4" &
                recorder=$!
                status=0
                xcodebuild test -project ios/Cockpit.xcodeproj -scheme Cockpit \
                    -destination "platform=iOS Simulator,id=$device" -derivedDataPath "$tmp/derived" \
                    -parallel-testing-enabled NO -resultBundlePath "$tmp/reading.xcresult" \
                    -only-testing:CockpitUITests/ReviewFlow/testReadAndResume || status=$?
                kill -INT "$recorder" 2>/dev/null || true
                wait "$recorder" || true
                xcrun xcresulttool export attachments --path "$tmp/reading.xcresult" --output-path "$out/stills"
                if [[ $status -ne 0 ]]; then exit "$status"; fi
            fi
        else
            echo "No iPhone runtime on this runner"
            if [[ "${RUN_READING_FLOW:-0}" == 1 ]]; then exit 1; fi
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
    cp "$sample" ios/Cockpit/Resources/June.json "$app/Contents/Resources/"
    cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Cockpit</string>
<key>CFBundleIdentifier</key><string>io.clazz.InvestmentCockpit.preview</string>
<key>CFBundleName</key><string>个人财务预览</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string>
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
