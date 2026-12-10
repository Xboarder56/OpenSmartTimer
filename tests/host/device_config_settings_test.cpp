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
  std::cout << "Settings storage failures, buffer rollback and atomic AP transition passed\n";
}
