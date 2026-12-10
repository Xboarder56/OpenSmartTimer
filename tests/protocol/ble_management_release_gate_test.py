"""Regression tests for the exact BLE management release policy (no SDK needed)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('release_gate', ROOT / 'scripts/release/verify_release.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
sources = [gate.BLUETOOTH_SOURCE, gate.BLE_MANAGEMENT_SOURCE,
           gate.BLE_MANAGEMENT_HEADER, gate.WEB_MANAGEMENT_SOURCE, gate.WEB_SOURCE]
gate.verify_ble_management(*sources)

mutations = [
    (1, '!config_.setBluetoothEnabled(false)', 'false'),
    (0, 'disable();  // The setting was saved', 'setRadioEnabled(false, bootId_);  // The setting was saved'),
    (1, 'if (managementDisconnectAtMs_ != 0) return', 'if (false) return'),
    (1, '(managementDisconnectAtMs_ != 0 && !receipt)', 'false'),
    (1, 'status, body, sessionKey)', 'status, body)'),
    (0, 'attrHandle != managementResponseValueHandle_', 'false'),
    (0, '&kManagementRequestUuid.u', '&kUnexpectedWriteUuid.u'),
    (0, 'BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_WRITE_NO_RSP |\n                                        BLE_GATT_CHR_F_WRITE_ENC',
        'BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_WRITE_NO_RSP'),
    (0, 'BLE_GATT_CHR_F_WRITE |\n                                        BLE_GATT_CHR_F_WRITE_ENC',
        'BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_WRITE_NO_RSP | BLE_GATT_CHR_F_WRITE_ENC'),
    (1, '!connectionBonded_ ||', ''),
    (1, 'constantTimeEqual(mac, request.mac, kMacBytes)', 'true'),
    (1, 'request.counter > previousCounter || exactRetry', 'true'),
    (1, 'generation == authorizationGeneration_', 'true'),
    (1, 'request.bootId != bootId_', 'false'),
    (1, 'uint16_t copied = 0;', 'timer_.release(); uint16_t copied = 0;'),
    (2, 'kMaxFrameBytes = 512', 'kMaxFrameBytes = 65536'),
    (2, 'kMacBytes = 16', 'kMacBytes = 4'),
    (3, '!otaPermitted(nowMs)', 'false'),
    (4, 'return otaArmed(nowMs) || (otaWithoutPress() && otaWaiverReachable());', 'return true;'),
    (4, 'return !requestFromAccessPoint() || network_.accessPointStartedSecured();', 'return true;'),
    (4, 'if (!HttpRequestFields::localHost(headerText("Host").c_str())) return false;', ''),
    (4, '  return server_.header(name);', '  return server_.header(name).c_str();'),
    (4, 'return otaUnverifiedAllowed(nowMs) || (otaWithoutPress() && otaWaiverReachable());',
        'return otaPermitted(nowMs);'),
    (4, '    const bool unverifiedAllowed = otaUnverifiedPermitted(nowMs);\n    const bool trustedHost',
        '    const bool unverifiedAllowed = otaPermitted(nowMs);\n    const bool trustedHost'),
    (4, '  if (!otaPermitted(nowMs)) {\n    sendError(403', '  if (false) {\n    sendError(403'),
    (3, 'const bool unverifiedAllowed = otaUnverifiedPermitted(nowMs);',
        'const bool unverifiedAllowed = otaPermitted(nowMs);'),
    (4, '    // The press that approved this setting is used up.\n    otaArmedUntilMs_ = 0;\n', ''),
    (4, '    if (!otaArmed(nowMs)) {\n      sendError(403,\n                "press and release the Reset button within two seconds to arm OTA while open",\n                "ota_not_armed");\n      return;\n    }\n    if (!settings.setUpdatesWithoutPress(true))', '    if (!settings.setUpdatesWithoutPress(true))'),
    (3, '!timer_.isOpen()', 'false'),
    (3, 'otaCompleteImage();', 'Update.end(true);'),
    (4, 'httpOtaRejectedDuringBluetooth_ = bluetoothOtaActive_;',
        'httpOtaRejectedDuringBluetooth_ = false;'),
]
for index, old, new in mutations:
    assert old in sources[index], old
    changed = sources.copy()
    changed[index] = changed[index].replace(old, new)
    try:
        gate.verify_ble_management(*changed)
    except RuntimeError:
        pass
    else:
        raise AssertionError(f'release gate accepted removed safeguard: {old}')
print(f'BLE management release policy passed; {len(mutations)} unsafe source mutations rejected')

# Owner maximum timer length: open timer, physical arm for a raise, the arm
# spent only after a saved raise, one route for HTTP and Bluetooth, no relay
# route, and no setter call anywhere else in src/ or include/.
limit_args = (gate.WEB_SOURCE, gate.RELAY_SOURCE, gate.BLE_MANAGEMENT_SOURCE, gate.FIRMWARE_SOURCES)
gate.verify_timer_limits(*limit_args)
WEB, RELAY, BLE = 0, 1, 2
limit_mutations = [
    (WEB, 'if (raising && !otaArmed(nowMs)) {', 'if (raising && !otaPermitted(nowMs)) {'),
    (WEB, 'if (raising && !otaArmed(nowMs)) {', 'if (false) {'),
    (WEB, 'if (raising && !otaArmed(nowMs)) {', 'if (raising && !otaArmed(nowMs) && false) {'),
    (WEB, 'if (raising && !otaArmed(nowMs)) {', 'if (raising && !(otaArmed(nowMs) || otaWithoutPress())) {'),
    (WEB, '  if (!timer_.isOpen()) {\n    sendError(409, "the maximum timer length',
        '  if (false) {\n    sendError(409, "the maximum timer length'),
    (WEB, '  if (!timer_.isOpen()) {\n    sendError(409, "the maximum timer length',
        '  if (!timer_.isOpen() && false) {\n    sendError(409, "the maximum timer length'),
    (WEB, 'const bool raising = requested > settings.maxDurationMs();', 'const bool raising = false;'),
    (WEB, 'const bool raising = requested > settings.maxDurationMs();',
        'const bool raising = requested < settings.maxDurationMs();'),
    (WEB, 'const bool raising = requested > settings.maxDurationMs();',
        'const bool raising = requested > settings.maxDurationMs() && false;'),
    (WEB, 'const bool raising = requested > settings.maxDurationMs();',
        'const bool raising = requested > timer_.maximumDurationMs();'),
    (WEB, '"reset_press_required");\n    return;\n', '"reset_press_required");\n'),
    (WEB, '              "timer_active");\n    return;\n  }\n  DeviceConfig& settings',
        '              "timer_active");\n  }\n  DeviceConfig& settings'),
    (WEB, '    sendTimerLimitsConflict();\n    return;\n', '    sendTimerLimitsConflict();\n'),
    (WEB, '  if (expectedText.length() != 0 && expected != settings.maxDurationMs()) {',
        '  if (false) {'),
    (WEB, '    // A saved raise spends the Reset press that allowed it.\n    otaArmedUntilMs_ = 0;\n', ''),
    (WEB, '    otaArmedUntilMs_ = 0;\n    otaUnverifiedAllowed_ = false;\n  }\n  if (timer_.maximumDurationMs()',
        '  }\n  if (timer_.maximumDurationMs()'),
    (WEB, '  const bool saved = settings.setMaxDurationMs(requested);',
        '  otaArmedUntilMs_ = 0;\n  const bool saved = settings.setMaxDurationMs(requested);'),
    (WEB, '  const bool raising = requested > settings.maxDurationMs();',
        '  const bool raising = requested > settings.maxDurationMs();\n  settings.setMaxDurationMs(requested);'),
    (WEB, '  timer_.setMaximumDurationMs(settings.maxDurationMs());', '  timer_.setMaximumDurationMs(requested);'),
    (WEB, 'case ManagementRoute::TimerLimitsSet: routeTimerLimitsSet(); break;',
        'case ManagementRoute::TimerLimitsSet: routeSessionControlsSet(); break;'),
    (WEB, 'case Route::TimerLimitsSet: return {"/api/v1/timer/limits", false};',
        'case Route::TimerLimitsSet: return {"/api/v1/timer/controls", false};'),
    (BLE, 'case Opcode::TimerLimitsSet: route = Route::TimerLimitsSet; return true;',
        'case Opcode::TimerLimitsSet: route = Route::SessionControlsSet; return true;'),
    (RELAY, 'out->max_duration_ms = timer_.maximumDurationMs();',
        'out->max_duration_ms = timer_.maximumDurationMs(); timer_.setMaximumDurationMs(1);'),
]
# Setter calls added to a file outside the allowed call sites.
def rejected_files(files):
    try:
        gate.verify_timer_limits(gate.WEB_SOURCE, gate.RELAY_SOURCE, gate.BLE_MANAGEMENT_SOURCE, files)
    except RuntimeError:
        return True
    return False


file_mutations = [
    ('include/relay/TimerAuthorityControl.h', '#pragma once',
     '#pragma once\ninline void lowerLimit(TimerController& t) { t.setMaximumDurationMs(86400000); }'),
    ('src/BluetoothApplication.cpp', 'void BluetoothApplication::loop(uint32_t nowMs, bool mutationsAllowed) {',
     'void BluetoothApplication::loop(uint32_t nowMs, bool mutationsAllowed) {\n  config_.setMaxDurationMs(86400000);'),
    ('src/main.cpp', 'void loop() {', 'void loop() {\n  timerController.setMaximumDurationMs(86400000);'),
    ('src/WebApi.cpp', 'void WebApplication::sendTimerLimits() {',
     'void WebApplication::sendTimerLimits() {\n  timer_.setMaximumDurationMs(86400000);'),
    ('src/main.cpp', 'timerController.setMaximumDurationMs(deviceConfig.maxDurationMs());',
     'timerController.setMaximumDurationMs(86400000);'),
    # A space before the parenthesis, or a member pointer, is still a use.
    ('src/main.cpp', 'void loop() {', 'void loop() {\n  timerController.setMaximumDurationMs (86400000);'),
    ('include/relay/TimerAuthorityControl.h', '#pragma once',
     '#pragma once\nconstexpr auto kRaise = &TimerController::setMaximumDurationMs;'),
    # The record builder is private to DeviceConfig; a second caller there
    # could write a raised record outside setMaxDurationMs.
    ('src/DeviceConfig.cpp', 'void DeviceConfig::stageMaxDurationRecord() {',
     'void DeviceConfig::stageMaxDurationRecord() {\n  createMaxDurationRecord(kMaxDurationCeilingMs);'),
]
# A source of any type that PlatformIO compiles (.ino, .cc, .S) is scanned too.
for path in ('src/limits.ino', 'src/relay/limits.cc'):
    files = dict(gate.FIRMWARE_SOURCES)
    files[path] = 'void raise(TimerController& t) { t.setMaximumDurationMs(86400000); }\n'
    if not rejected_files(files):
        raise AssertionError(f'release gate accepted a maximum-length setter in {path}')


def rejected(args):
    try:
        gate.verify_timer_limits(*args)
    except RuntimeError:
        return True
    return False


for index, old, new in limit_mutations:
    source = limit_args[index]
    assert source.count(old) >= 1, old
    changed = list(limit_args)
    changed[index] = source.replace(old, new, 1)
    if index == WEB:
        # Keep the per-file scan consistent with the edited web source.
        files = dict(gate.FIRMWARE_SOURCES)
        for path, text in files.items():
            if path.startswith('src/Web') and old in text:
                files[path] = text.replace(old, new, 1)
        changed[3] = files
    if not rejected(changed):
        raise AssertionError(f'release gate accepted unsafe maximum-length change: {new!r}')
for path, old, new in file_mutations:
    files = dict(gate.FIRMWARE_SOURCES)
    assert old in files[path], (path, old)
    files[path] = files[path].replace(old, new, 1)
    changed = list(limit_args)
    changed[3] = files
    if path.startswith('src/Web'):
        changed[WEB] = gate.WEB_SOURCE.replace(old, new, 1)
    if not rejected(changed):
        raise AssertionError(f'release gate accepted a maximum-length setter in {path}')
print(f'maximum timer length release policy passed; '
      f'{len(limit_mutations) + len(file_mutations)} unsafe source mutations rejected')

# The common timer authority now owns the boot/session checks. The release
# policy must follow that refactor without merely dropping the old safeguards.
gate.verify_shared_source()
authority_mutations = [
    ('TIMER_AUTHORITY_SOURCE', '!matches(command.boot, bootId_)', 'false'),
    ('TIMER_AUTHORITY_SOURCE', '!matches(command.session, timer_.sessionSequence())', 'false'),
    ('TIMER_AUTHORITY_SOURCE', 'command.session.value == 0', 'true'),
    ('BLE_CONTROL_SOURCE', 'command.boot = TimerPrecondition::of(requestedBootId)',
     'command.boot = TimerPrecondition::absent()'),
    ('BLE_CONTROL_SOURCE', 'command.session = TimerPrecondition::of(requestedSession)',
     'command.session = TimerPrecondition::absent()'),
    ('BLE_CONTROL_SOURCE', 'authority_.execute(command, nowMs)', 'unsafeExecute(command, nowMs)'),
    ('WEB_SOURCE', 'command.boot = commandAuthority_.bootFromText(', 'command.boot = ignoreBoot('),
    ('WEB_SOURCE', 'command.session = commandAuthority_.sessionFromText(', 'command.session = ignoreSession('),
    ('WEB_SOURCE', 'commandAuthority_.execute(command, millis())', 'unsafeExecute(command, millis())'),
    ('WEB_SOURCE', 'operations_.match(', 'ignoreReplay('),
    ('WEB_SOURCE', 'operations_.remember(', 'ignoreRemember('),
    ('TIMER_AUTHORITY_HEADER', 'kCapacity = 8', 'kCapacity = 0'),
]
for name, old, new in authority_mutations:
    original = getattr(gate, name)
    assert old in original, old
    setattr(gate, name, original.replace(old, new))
    try:
        try:
            gate.verify_shared_source()
        except RuntimeError:
            pass
        else:
            raise AssertionError(f'release gate accepted removed authority safeguard: {old}')
    finally:
        setattr(gate, name, original)
print(f'Shared REST/BLE authority release policy passed; {len(authority_mutations)} unsafe mutations rejected')
