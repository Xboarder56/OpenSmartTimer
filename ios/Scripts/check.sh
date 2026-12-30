#!/bin/sh
# The iOS counterpart of ./scripts/check.sh (design spec 10.1): Policy, T1,
# T2, T3 and T3r, in that order. It builds and tests on this Mac only; it
# contacts no timer and needs no phone, simulator or signing identity.
#
#   ios/Scripts/check.sh            all five
#   ios/Scripts/check.sh policy     one of: policy, t1, t2, t3, t3r
#
# Policy also checks the links in ios/**/*.md, so iOS documents do not gate
# the firmware's repository contract test.
#
# Uses the selected Xcode. To pick another without changing the system
# setting: DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer ios/Scripts/check.sh
set -eu

IOS=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SCRATCH="$IOS/.build/check"
STEP=${1:-all}

say() { printf '\n== %s\n' "$1"; }

policy() {
	say "Policy: import table, plist, project and Markdown link rules"
	python3 -B "$IOS/Scripts/check_policy.py"
	python3 -B "$IOS/Scripts/check_policy.py" --self-test
	python3 -B "$IOS/Scripts/check_policy.py" --negative-compile
}

t1() {
	say "T1: swift test --package-path ios/OSTKit (warnings are errors)"
	swift test --package-path "$IOS/OSTKit" -Xswiftc -warnings-as-errors
}

t2() {
	say "T2: xcodebuild test -scheme OSTAppUI -destination 'platform=macOS'"
	# Warnings are errors here, in OSTAppUI and in OSTKit as its dependency;
	# xcodebuild below cannot apply that to a package (see Package.swift).
	swift build --package-path "$IOS/OSTAppUI" --build-tests -Xswiftc -warnings-as-errors
	# xcodebuild reads a package from the working directory.
	(cd "$IOS/OSTAppUI" && xcodebuild test -scheme OSTAppUI -destination 'platform=macOS' \
		-derivedDataPath "$SCRATCH/t2" -quiet)
}

t3() {
	say "T3: unsigned generic iOS build"
	if [ -f "$IOS/Local.xcconfig" ]; then
		echo "note: ios/Local.xcconfig exists; T3 in CI builds without it"
	fi
	xcodebuild build -project "$IOS/OpenSmartTimer.xcodeproj" -scheme OpenSmartTimer \
		-destination 'generic/platform=iOS' -derivedDataPath "$SCRATCH/t3" \
		CODE_SIGNING_ALLOWED=NO -quiet
}

t3r() {
	say "T3r: unsigned generic iOS Release build"
	# Release builds without testability, so the compiler refuses any
	# @testable import that would reach TimerSnapshot's package initializer
	# (S1); the policy step refuses it in Debug.
	xcodebuild build -project "$IOS/OpenSmartTimer.xcodeproj" -scheme OpenSmartTimer -configuration Release \
		-destination 'generic/platform=iOS' -derivedDataPath "$SCRATCH/t3r" \
		CODE_SIGNING_ALLOWED=NO ENABLE_TESTABILITY=NO -quiet
}

case "$STEP" in
	all) policy; t1; t2; t3; t3r ;;
	policy) policy ;;
	t1) t1 ;;
	t2) t2 ;;
	t3) t3 ;;
	t3r) t3r ;;
	*) echo "usage: $0 [all|policy|t1|t2|t3|t3r]" >&2; exit 2 ;;
esac
say "ios/Scripts/check.sh $STEP: passed"
