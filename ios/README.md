# OpenSmartTimer for iOS

A native iPhone companion app for the timer. It is not built into the
firmware and is not part of a firmware release. It is at phase 0: the protocol
codecs are done, and the app shows a placeholder screen.

Read [SAFETY.md](../SAFETY.md) first. The app may show a timer as open only
after the timer itself has reported it open.

## Layout

| Path | What it is |
| --- | --- |
| `OSTKit/` | Swift package with no UI. `OSTProtocol` holds the wire formats: Bluetooth control and management, and the local HTTP JSON. The other modules are empty until phase 1 |
| `OSTAppUI/` | Swift package with the design system (`OSTDesign`) and the screens (`OSTAppUI`). Screens can use only `OSTCore` types |
| `OpenSmartTimer/` | App target: `@main`, `Info.plist` |
| `OpenSmartTimer.xcodeproj` | Maintained by hand. Its folders are synchronized groups |
| `Config/Base.xcconfig` | Build settings, with the placeholder bundle id `com.example.opensmarttimer` |
| `Scripts/` | `check.sh` and `check_policy.py` |

The tests read the shared vectors in [`tests/vectors/`](../tests/vectors) in
place, with no copies. `OSTKit/Tests/Fixtures/` holds synthetic frames that
are not protocol truth. The protocol references are
[docs/BLUETOOTH.md](../docs/BLUETOOTH.md),
[docs/BLUETOOTH_MANAGEMENT.md](../docs/BLUETOOTH_MANAGEMENT.md) and
[docs/API.md](../docs/API.md).

## Checks

Run these from the repository root. You need Xcode 26 or later (Swift 6.2 or later)
and Python 3. Nothing here contacts a timer, and none of it needs a phone or
a simulator.

```sh
ios/Scripts/check.sh                 # Policy, T1, T2, T3, T3r in that order
ios/Scripts/check.sh t1              # or: policy, t2, t3, t3r
python3 ios/Scripts/check_policy.py  # import table, Info.plist, project and link rules
```

The five steps:

- **Policy.** It enforces the module import rules, the background, plist and
  logging rules, and the Markdown link rule for `ios/**/*.md`. `@testable`
  is allowed only in a test target, on its own module. `--self-test` proves
  that every rule fires. `--negative-compile` proves that `OSTAppUI` cannot
  build a `TimerSnapshot`, even behind `@testable import OSTCore`.
- **T1.** `swift test --package-path ios/OSTKit`.
- **T2.** `xcodebuild test -scheme OSTAppUI -destination 'platform=macOS'`,
  run inside `OSTAppUI/`.
- **T3.** An unsigned build for a generic iOS device.
- **T3r.** The same build in Release, where the compiler refuses any
  `@testable` import.

To use an Xcode that is not the selected one, prefix the command with
`DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer`. Do not change the
system setting.

CI runs the same script in [`.github/workflows/ios.yml`](../.github/workflows/ios.yml).
That workflow is separate from the firmware CI and from the release.

## Running on a phone

No team or real bundle identifier is committed. Create `ios/Local.xcconfig`,
which git ignores:

```
PRODUCT_BUNDLE_IDENTIFIER = org.yourname.opensmarttimer
DEVELOPMENT_TEAM = ABCDE12345
```

`Base.xcconfig` includes this file when it exists. Without it, the app builds
unsigned and cannot be installed.

The design and the work packages are in a maintainer's design spec,
`tmp/ios-redesign/SPEC.md`, which is not in the repository.
