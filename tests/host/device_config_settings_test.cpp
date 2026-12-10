#include "DeviceConfig.h"
#include <EEPROM.h>
#include <cassert>
#include <cstring>
#include <iostream>

static void begin(DeviceConfig& config) {
#ifdef SMART_TIMER_HARDWARE_V2
  assert(config.begin());
#else
  config.begin();
#endif
}

int main() {
  DeviceConfig config;
  begin(config);
  assert(config.setWifi("Original WiFi", "original-password"));
  assert(config.setDeviceName("Original timer"));
  assert(config.setAccessPoint("Original AP", "original-password", false, false));
  const auto durable = fake::eeprom;
  fake::failEepromCommit = true;
  assert(!config.setWifi("Lost WiFi", "lost-password"));
  assert(!config.clearWifi());
  assert(!config.setDeviceName("Lost name"));
  assert(!config.setAccessPoint("Lost AP", "lost-password", false, false, true));
  assert(config.lastSaveFailed());
  assert(!strcmp(config.wifiSsid(), "Original WiFi"));
  assert(!strcmp(config.deviceName(), "Original timer"));
  assert(!strcmp(config.accessPointSsid(), "Original AP"));
  assert(fake::eeprom == durable);
  // A later successful, unrelated write must not flush failed settings.
  fake::failEepromCommit = false;
  assert(config.setDeviceName("Saved name"));
  assert(!config.lastSaveFailed());
  DeviceConfig reboot;
  begin(reboot);
  assert(!strcmp(reboot.deviceName(), "Saved name"));
  assert(!strcmp(reboot.wifiSsid(), "Original WiFi"));
  assert(!strcmp(reboot.accessPointSsid(), "Original AP"));
  assert(reboot.setAccessPoint("Saved AP", "saved-password", false, false, true));
  DeviceConfig standalone;
  begin(standalone);
  assert(!standalone.hasWifi());
  assert(!strcmp(standalone.accessPointSsid(), "Saved AP"));
  assert(standalone.factoryReset());
  DeviceConfig reset;
  begin(reset);
  assert(!reset.hasWifi() && !reset.accessPointSecured());
  assert(!strcmp(reset.deviceName(), "Smart Timer"));
  // Session switches (record at EEPROM offset 304: magic 4, version 2,
  // allowPause 1, allowControlLock 1, checksum 4). Never saved: both allowed.
  // Saved but unreadable: both off and reported, until the owner saves again.
  for (size_t i = 304; i < 304 + 12; ++i) fake::eeprom[i] = 0xFF;
  DeviceConfig neverSaved;
  begin(neverSaved);
  assert(neverSaved.pauseAllowed() && neverSaved.controlLockAllowed());
  assert(!neverSaved.sessionControlsRecovered());
  assert(neverSaved.setSessionControls(true, false));
  DeviceConfig saved;
  begin(saved);
  assert(saved.pauseAllowed() && !saved.controlLockAllowed() && !saved.sessionControlsRecovered());
  fake::eeprom[304 + 6] ^= 0x01;  // flip allowPause; the checksum no longer matches
  DeviceConfig corrupt;
  begin(corrupt);
  assert(!corrupt.pauseAllowed() && !corrupt.controlLockAllowed());
  assert(corrupt.sessionControlsRecovered());
  assert(corrupt.setSessionControls(false, false));  // same values still repair it
  assert(!corrupt.sessionControlsRecovered());
  DeviceConfig repaired;
  begin(repaired);
  assert(!repaired.pauseAllowed() && !repaired.controlLockAllowed());
  assert(!repaired.sessionControlsRecovered());
  assert(repaired.setSessionControls(true, true));

  // Updates without the Reset press (record at offset 448: magic 4, version 2,
  // withoutPress 1, reserved 1, checksum 4). Off unless a valid record says on.
  for (size_t i = 448; i < 448 + 12; ++i) fake::eeprom[i] = 0xFF;
  DeviceConfig policyNever;
  begin(policyNever);
  assert(!policyNever.updatesWithoutPress());
  const auto beforePolicy = fake::eeprom;
  fake::failEepromCommit = true;
  assert(!policyNever.setUpdatesWithoutPress(true));
  assert(!policyNever.updatesWithoutPress());
  fake::failEepromCommit = false;
  assert(fake::eeprom == beforePolicy);
  assert(policyNever.setUpdatesWithoutPress(true) && policyNever.updatesWithoutPress());
  DeviceConfig policyOn;
  begin(policyOn);
  assert(policyOn.updatesWithoutPress());
  assert(policyOn.pauseAllowed() && policyOn.controlLockAllowed());  // neighbours untouched
  // Turning it off takes effect at once even when the save fails.
  fake::failEepromCommit = true;
  assert(!policyOn.setUpdatesWithoutPress(false));
  assert(!policyOn.updatesWithoutPress());
  fake::failEepromCommit = false;
  assert(policyOn.setUpdatesWithoutPress(false));  // the retry must really save
  {
    DeviceConfig policyRetried;
    begin(policyRetried);
    assert(!policyRetried.updatesWithoutPress());
  }
  // A failed "off" must not come back on when another setting is saved.
  assert(policyOn.setUpdatesWithoutPress(true));
  fake::failEepromCommit = true;
  assert(!policyOn.setUpdatesWithoutPress(false));
  fake::failEepromCommit = false;
  assert(policyOn.setSessionControls(false, true));  // a real save of another setting
  DeviceConfig policyAfterOther;
  begin(policyAfterOther);
  assert(!policyAfterOther.updatesWithoutPress());
  assert(policyAfterOther.setSessionControls(true, true));
  // The same after a failed factory reset followed by another save.
  assert(policyAfterOther.setUpdatesWithoutPress(true));
  fake::failEepromCommit = true;
  assert(!policyAfterOther.factoryReset());
  fake::failEepromCommit = false;
  assert(policyAfterOther.setSessionControls(false, true) && policyAfterOther.setSessionControls(true, true));
  DeviceConfig policyAfterReset;
  begin(policyAfterReset);
  assert(!policyAfterReset.updatesWithoutPress());
  DeviceConfig policyOff;
  begin(policyOff);
  assert(!policyOff.updatesWithoutPress());
  assert(policyOff.setUpdatesWithoutPress(true));
  fake::eeprom[448 + 6] = 2;  // out of range
  DeviceConfig policyBad;
  begin(policyBad);
  assert(!policyBad.updatesWithoutPress());
  fake::eeprom[448 + 6] = 1;
  fake::eeprom[448 + 8] ^= 0x01;  // checksum mismatch
  DeviceConfig policyCorrupt;
  begin(policyCorrupt);
  assert(!policyCorrupt.updatesWithoutPress());
  fake::eeprom[448 + 8] ^= 0x01;
  DeviceConfig policyRestored;
  begin(policyRestored);
  assert(policyRestored.updatesWithoutPress());
  // A factory reset clears it, and so does a failed one for this boot.
  fake::failEepromCommit = true;
  assert(!policyRestored.factoryReset());
  assert(!policyRestored.updatesWithoutPress());
  fake::failEepromCommit = false;
  DeviceConfig policyStill;
  begin(policyStill);
#ifdef SMART_TIMER_HARDWARE_V2
  // V2 journals the reset, so the next boot completes it.
  assert(!policyStill.updatesWithoutPress());
  assert(policyStill.setUpdatesWithoutPress(true));
#else
  assert(policyStill.updatesWithoutPress());
#endif
  assert(policyStill.factoryReset());
  assert(!policyStill.updatesWithoutPress());
  DeviceConfig policyReset;
  begin(policyReset);
  assert(!policyReset.updatesWithoutPress());

  // Owner maximum timer length (record at offset 464: magic 4, version 2,
  // reserved 2, max ms 4, checksum 4). 24 h unless a record was saved; one
  // minute, reported, when a saved record no longer reads back.
  constexpr uint32_t kDay = 24UL * 60UL * 60UL * 1000UL;
  constexpr uint32_t kHour = 60UL * 60UL * 1000UL;
  for (size_t i = 464; i < 464 + 16; ++i) fake::eeprom[i] = 0xFF;
  DeviceConfig limitNever;
  begin(limitNever);
  assert(limitNever.maxDurationMs() == kDay);
  // Out of range is refused without touching storage.
  const auto beforeLimit = fake::eeprom;
  assert(!limitNever.setMaxDurationMs(59999) && !limitNever.setMaxDurationMs(kDay + 1));
  assert(!limitNever.setMaxDurationMs(0));
  assert(limitNever.maxDurationMs() == kDay && fake::eeprom == beforeLimit);
  assert(limitNever.setMaxDurationMs(kHour));
  {
    DeviceConfig limitSaved;
    begin(limitSaved);
    assert(limitSaved.maxDurationMs() == kHour);
    assert(limitSaved.updatesWithoutPress() == policyReset.updatesWithoutPress());  // neighbour untouched
    assert(limitSaved.pauseAllowed() && limitSaved.controlLockAllowed());
  }
  assert(limitNever.setMaxDurationMs(60000));  // the one-minute floor
  {
    DeviceConfig limitFloor;
    begin(limitFloor);
    assert(limitFloor.maxDurationMs() == 60000);
  }
  // A failed lower still applies, and is stored by the next save of anything.
  assert(limitNever.setMaxDurationMs(2 * kHour));
  fake::failEepromCommit = true;
  assert(!limitNever.setMaxDurationMs(kHour));
  assert(limitNever.maxDurationMs() == kHour);
  fake::failEepromCommit = false;
  assert(limitNever.setSessionControls(false, true));  // an unrelated real save
  assert(limitNever.setSessionControls(true, true));
  {
    DeviceConfig limitLowered;
    begin(limitLowered);
    assert(limitLowered.maxDurationMs() == kHour);
  }
  // A failed raise is not applied and is not stored by a later save: still
  // the lower value after restart.
  fake::failEepromCommit = true;
  assert(!limitNever.setMaxDurationMs(3 * kHour));
  assert(limitNever.maxDurationMs() == kHour);
  fake::failEepromCommit = false;
  assert(limitNever.setSessionControls(true, false) && limitNever.setSessionControls(true, true));
  {
    DeviceConfig limitAfterRaise;
    begin(limitAfterRaise);
    assert(limitAfterRaise.maxDurationMs() == kHour);
  }
  // A failed lower, then a failed raise: the staged lower value survives.
  assert(limitNever.setMaxDurationMs(4 * kHour));
  fake::failEepromCommit = true;
  assert(!limitNever.setMaxDurationMs(2 * kHour));
  assert(!limitNever.setMaxDurationMs(5 * kHour));
  assert(limitNever.maxDurationMs() == 2 * kHour);
  fake::failEepromCommit = false;
  assert(limitNever.setSessionControls(false, true) && limitNever.setSessionControls(true, true));
  {
    DeviceConfig limitStaged;
    begin(limitStaged);
    assert(limitStaged.maxDurationMs() == 2 * kHour);
  }
  // Saving the same value after a failed save retries the write.
  fake::failEepromCommit = true;
  assert(!limitNever.setMaxDurationMs(kHour));
  fake::failEepromCommit = false;
  assert(limitNever.maxDurationMs() == kHour);
  assert(limitNever.setMaxDurationMs(kHour));  // not a no-op: the save is pending
  {
    DeviceConfig limitRetried;
    begin(limitRetried);
    assert(limitRetried.maxDurationMs() == kHour);
  }
  assert(!limitNever.maxDurationRecovered());
  // A saved record that no longer reads back: the owner chose some limit, so
  // the one-minute floor applies and is reported until a value is saved.
  // Nothing is written at boot.
  fake::eeprom[464 + 8] ^= 0x01;  // value changed, checksum no longer matches
  {
    const auto damaged = fake::eeprom;
    DeviceConfig limitCorrupt;
    begin(limitCorrupt);
    assert(limitCorrupt.maxDurationMs() == 60000 && limitCorrupt.maxDurationRecovered());
    assert(fake::eeprom == damaged);
    // An unrelated save keeps it recovered: the damaged bytes stay as they are.
    assert(limitCorrupt.setSessionControls(false, true) && limitCorrupt.setSessionControls(true, true));
    assert(limitCorrupt.maxDurationRecovered());
    DeviceConfig limitStillCorrupt;
    begin(limitStillCorrupt);
    assert(limitStillCorrupt.maxDurationMs() == 60000 && limitStillCorrupt.maxDurationRecovered());
    // A failed save keeps the flag; saving even the same one minute then
    // writes the record and clears it.
    fake::failEepromCommit = true;
    assert(!limitCorrupt.setMaxDurationMs(60000));
    assert(limitCorrupt.maxDurationRecovered() && limitCorrupt.maxDurationMs() == 60000);
    assert(!limitCorrupt.setMaxDurationMs(kHour));  // a failed raise is not applied
    assert(limitCorrupt.maxDurationRecovered() && limitCorrupt.maxDurationMs() == 60000);
    fake::failEepromCommit = false;
    // A later save of another setting stores what the failed saves staged;
    // the maximum must still read as unread after a restart.
    assert(limitCorrupt.setSessionControls(false, true) && limitCorrupt.setSessionControls(true, true));
    {
      DeviceConfig limitAfterFailedSaves;
      begin(limitAfterFailedSaves);
      assert(limitAfterFailedSaves.maxDurationMs() == 60000 && limitAfterFailedSaves.maxDurationRecovered());
    }
    assert(limitCorrupt.setMaxDurationMs(60000));
    assert(!limitCorrupt.maxDurationRecovered());
    DeviceConfig limitRewritten;
    begin(limitRewritten);
    assert(limitRewritten.maxDurationMs() == 60000 && !limitRewritten.maxDurationRecovered());
    assert(limitRewritten.setMaxDurationMs(kHour));
  }
  fake::eeprom[464 + 6] = 1;  // reserved must be zero (checksum also breaks)
  {
    DeviceConfig limitReserved;
    begin(limitReserved);
    assert(limitReserved.maxDurationMs() == 60000 && limitReserved.maxDurationRecovered());
  }
  fake::eeprom[464 + 6] = 0;
  fake::eeprom[464 + 4] = 2;  // a version this build does not know
  {
    DeviceConfig limitVersion;
    begin(limitVersion);
    assert(limitVersion.maxDurationMs() == 60000 && limitVersion.maxDurationRecovered());
  }
  fake::eeprom[464 + 4] = 1;
  {
    DeviceConfig limitBack;
    begin(limitBack);
    assert(limitBack.maxDurationMs() == kHour && !limitBack.maxDurationRecovered());
    assert(limitBack.setMaxDurationMs(60000));
  }
  {
    // Erased (never saved) still means 24 h and is not reported.
    const auto saved = fake::eeprom;
    for (size_t i = 464; i < 464 + 16; ++i) fake::eeprom[i] = 0x00;
    DeviceConfig limitZeroed;
    begin(limitZeroed);
    assert(limitZeroed.maxDurationMs() == kDay && !limitZeroed.maxDurationRecovered());
    fake::eeprom = saved;
  }
#ifdef SMART_TIMER_HARDWARE_V2
  {
    // V2 storage that cannot open: the shortest maximum, reported.
    fake::failEepromBegin = true;
    DeviceConfig limitNoStorage;
    assert(!limitNoStorage.begin());
    assert(limitNoStorage.maxDurationMs() == 60000 && limitNoStorage.maxDurationRecovered());
    fake::failEepromBegin = false;
  }
#endif
  {
    // The test's CRC-32 matches the firmware's: a re-signed in-range value loads.
    uint8_t* record = &fake::eeprom[464];
    const uint32_t twoMinutes = 120000;
    std::memcpy(record + 8, &twoMinutes, sizeof(twoMinutes));
    uint32_t sum = 0xFFFFFFFFUL;
    for (size_t i = 0; i < 12; ++i) {
      sum ^= record[i];
      for (int bit = 0; bit < 8; ++bit) sum = (sum >> 1) ^ (0xEDB88320UL & -(sum & 1UL));
    }
    sum = ~sum;
    std::memcpy(record + 12, &sum, sizeof(sum));
    DeviceConfig limitResigned;
    begin(limitResigned);
    assert(limitResigned.maxDurationMs() == 120000);
  }
  {
    // A valid checksum over an out-of-range value is still refused.
    uint8_t* record = &fake::eeprom[464];
    const uint32_t tooShort = 59999;
    std::memcpy(record + 8, &tooShort, sizeof(tooShort));
    uint32_t sum = 0xFFFFFFFFUL;  // the firmware's CRC-32 over the first 12 bytes
    for (size_t i = 0; i < 12; ++i) {
      sum ^= record[i];
      for (int bit = 0; bit < 8; ++bit) sum = (sum >> 1) ^ (0xEDB88320UL & -(sum & 1UL));
    }
    sum = ~sum;
    std::memcpy(record + 12, &sum, sizeof(sum));
    DeviceConfig limitShort;
    begin(limitShort);
    assert(limitShort.maxDurationMs() == 60000 && limitShort.maxDurationRecovered());
    assert(limitShort.setMaxDurationMs(kHour) && !limitShort.maxDurationRecovered());
  }
  // A factory reset restores 24 h; a failed one keeps the lower limit for
  // this boot (it is never raised by a reset that did not save).
  DeviceConfig limitReset;
  begin(limitReset);
  assert(limitReset.maxDurationMs() == kHour);
  fake::failEepromCommit = true;
  assert(!limitReset.factoryReset());
  assert(limitReset.maxDurationMs() == kHour);
  fake::failEepromCommit = false;
  {
    DeviceConfig limitAfterFailedReset;
    begin(limitAfterFailedReset);
#ifdef SMART_TIMER_HARDWARE_V2
    // V2 journals the reset, so the next boot completes it: 24 h.
    assert(limitAfterFailedReset.maxDurationMs() == kDay);
    assert(limitAfterFailedReset.setMaxDurationMs(kHour));
#else
    assert(limitAfterFailedReset.maxDurationMs() == kHour);
#endif
  }
  {
    DeviceConfig limitResetting;
    begin(limitResetting);
    assert(limitResetting.maxDurationMs() == kHour);
    assert(limitResetting.factoryReset());
    assert(limitResetting.maxDurationMs() == kDay);
  }
  {
    // A successful factory reset also clears a recovered maximum.
    const auto saved = fake::eeprom;
    fake::eeprom[464 + 8] ^= 0x01;
    DeviceConfig limitRecoveredReset;
    begin(limitRecoveredReset);
    assert(limitRecoveredReset.maxDurationRecovered());
    assert(limitRecoveredReset.factoryReset());
    assert(!limitRecoveredReset.maxDurationRecovered() && limitRecoveredReset.maxDurationMs() == kDay);
    fake::eeprom = saved;
  }
  DeviceConfig limitAfterReset;
  begin(limitAfterReset);
  assert(limitAfterReset.maxDurationMs() == kDay);
  std::cout << "Settings storage failures, buffer rollback and atomic AP transition passed\n";
}
