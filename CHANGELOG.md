# Changelog

User-facing changes to OpenSmartTimer firmware, its browser apps and the relay. Versions follow `firmware_version` in `platformio.ini`. An **Unreleased** label identifies changes that have not been published.

## [1.1.0] - Unreleased

### Timer page

- The timer page now takes less space in the firmware, leaving room for future features.
- New setting under **Firmware**: **Update without pressing Reset**. When it is on, you can install updates from the timer page or the Bluetooth app without pressing Reset first, and the extra warning for firmware the timer does not recognize is skipped. Turning it on needs one Reset press and a confirmation; it then stays on after restarts until you turn it off or reset the timer to factory settings. Leave it off unless you trust everyone on your network and every paired app: while it is on, anyone who can open the timer page, and any paired Bluetooth app, can install any firmware while the timer is unlocked, including firmware that would never open the lock.
- New setting: **Maximum timer length**, from 1 minute up to 24 hours (the default). It limits the time left on the countdown, like the built-in 24-hour limit: the timer refuses to start a session longer than that, and refuses any **+** that would put more than that on the countdown, whether it comes from the timer page, the Bluetooth app or a share link. It does not limit how long the lock stays closed in total: time added later, after some has run down, and pausing can still keep it closed for longer. You can change it only while the timer is unlocked, and a change never affects a session that is already running. Lowering it saves straight away. Raising it needs a short Reset press on the unlocked timer and a confirmation, and uses up that press, so a firmware update afterwards needs another one. A factory reset sets it back to 24 hours. The Bluetooth app shows the current maximum and can lower it; raising it there also needs the Reset press.
- **Recent activity** now notes when **Update without pressing Reset** is turned on or off and when the maximum timer length changes. On the timer page, entries can also show, in quotes, the name an app gave itself when it made a change; that name is reported by the app and is not checked by the timer. The Bluetooth app and share links do not show these names.
- The buttons for each paired app under **Bluetooth** (**Save**, **Replace**, **Remove**) now sit in one even row, and **Pair device** spans the full width below the switch.

### Network (V2 Smart Timer only)

- V2 now uses IPv4 only. This frees memory and firmware space on V2. On almost every home network you will notice no difference: the timer page, the Bluetooth app setup and remote sharing all keep working as before.

### Known limits

- V2 cannot join a network that offers only IPv6, and remote sharing cannot reach a relay server that is reachable only over IPv6. Use a network or relay server address that supports IPv4. V1 was already IPv4-only.
- **Update without pressing Reset** can only be turned on or off from the timer page, not from the Bluetooth app.
- While **Update without pressing Reset** is on, an update from the timer's own setup network still needs a Reset press if that network has no password, or if you opened the page from the sign-in screen your phone shows when it joins. Open the timer page through your home Wi-Fi or by its address, or press Reset as before.
- Turn **Update without pressing Reset** off before installing a version older than 1.1.0. Older versions do not know this setting, so a factory reset done with one installed would leave it on once you update again.
- Firmware older than 1.1.0 does not know **Maximum timer length** and always allows up to 24 hours. While an older version is installed, the limit does not apply.
- While **Update without pressing Reset** is on, anyone who can install firmware on the timer could install firmware without this limit. Leave that setting off if you rely on the maximum timer length.
- If the timer cannot save a lower maximum, it uses the lower value until it restarts and asks you to try again. If it cannot save a higher maximum, the old value stays.
- If the saved maximum timer length is ever damaged, the timer uses 1 minute and the timer page says so under **Maximum timer length**. Set it again; going back above 1 minute needs a short Reset press, as any raise does.
- The known limits listed for 1.0.0 still apply.

## [1.0.0] - Unreleased

The first stable release of OpenSmartTimer, for the MagBound Smart Timer V1 and V2. It includes everything from the 1.0.0 release candidates.

Read the [safety, warranty and liability notice](SAFETY.md) before installing. This firmware controls a physical lock that can restrain a person. It is provided as is, without warranty of any kind; you install and use it at your own risk. Power the timer from a battery only, never from a wall outlet, whenever it controls a lock.

### Timer and lock

- A session now always opens when its time runs out, even if a command arrives at that exact moment. Before, adding time, changing the remaining time, pausing or locking the controls in the fraction of a second between the end of the time and the timer opening could keep the lock closed instead. That command is now refused, the timer opens, and the timer page and apps show it as ended because the time ran out. Opening the timer still works as usual.

### Remote sharing (V2 Smart Timer only, experimental)

- When a share link's time limit runs out, the timer now always opens, even if another link or the owner acts at that moment. Before, a command from a second link, or the owner extending a link, could replace the expired limit and keep the lock closed until the new one.
- **Recent activity** no longer shows the end of a session as caused by a share link or a Bluetooth app that happened to send a command as the time ran out.

### Known limits

- V2: after long use with Bluetooth on, remote sharing can stay offline while the timer itself works normally, with sharing showing **Waiting for free memory before connecting.** Restart the timer to bring sharing back. The lock, its timing and Bluetooth are not affected.
- Hardware checks for this release are the maintainer's own bench report on one unit of each model ([docs/qualification](docs/qualification/README.md)). Some situations were not tried on a real timer for this release: reconnecting after the Wi-Fi network goes away, recovering from an interrupted update, recovering Bluetooth pairing, updating over Bluetooth, and installing the Bluetooth app on a phone.

## [1.0.0-rc.3] - 2026-10-25

### Firmware updates

- V2: when the timer is on Wi-Fi, the Bluetooth app no longer sends an update over Bluetooth. After you approve the update and press Reset, the timer downloads and installs it itself in about a minute instead of several. The update is checked exactly as before, and the timer cannot be started until it has finished. Meanwhile the timer page shows **Firmware update in progress**.
- If the Bluetooth app reconnects while the timer is installing an update this way, it shows the progress again.
- During an online update, every step now appears under **Online update**, and **Install update** for a file stays unavailable until you choose a file. This applies to the timer page and the Bluetooth app.

### Timer and lock

- V2 now opens on time even when its page is slow to answer. Before, a slow or interrupted Wi-Fi connection could delay a timed release by several seconds.
- V1's page answers promptly instead of sometimes pausing for a second or more. Its Wi-Fi now stays fully awake, as on V2. This uses a little more battery; the lock still draws far more during a session.

### Remote sharing (V2 Smart Timer only, experimental)

- While the timer installs an update, sharing shows **Paused for a firmware update** and reconnects afterwards.

### Known limits

- V2: after long use with Bluetooth on, remote sharing can stay offline while the timer itself works normally, with sharing showing **Waiting for free memory before connecting.** Restart the timer to bring sharing back. The lock, its timing and Bluetooth are not affected.
- Hardware checks for this release are partial: the maintainer's own bench report on one unit of each model ([docs/qualification](docs/qualification/README.md)).

## [1.0.0-rc.2] - 2026-10-19

The first public release candidate of OpenSmartTimer: open replacement firmware for the MagBound Smart Timer V1 and V2, with a built-in web page, a Bluetooth app for the V2 and an optional self-hosted relay for sharing.

Read the [safety, warranty and liability notice](SAFETY.md) before installing. This firmware controls a physical lock that can restrain a person. It is experimental and provided as is, without warranty of any kind; you install and use it at your own risk. Power the timer from a battery only, never from a wall outlet, whenever it controls a lock.

### Timer and local interface

- Replacement firmware for the MagBound Smart Timer V1 (ESP8266) and V2 (ESP32-C3), with the timer's web page built in.
- Start, pause, resume and adjust a countdown, choose a random duration, and lock software controls until the timer ends. Two saved settings, **Allow pause** and **Allow locking controls**, switch either control off for every interface. If the saved choice is damaged, both turn off until it is set again; if the settings are lost entirely, both return to allowed, so check them after a reset.
- Timer expiry and the physical emergency input command release without any network.
- Wi-Fi and access-point setup, device naming, history and diagnostics, in English or Simplified Chinese, light or dark.
- A local REST and event-stream API, plus the original app's routes. It answers only requests addressed to the timer's IP address or a local name such as `.local`, which blocks DNS-rebinding attacks from websites; cross-site browser requests are refused where the browser identifies them. This is not authentication: anyone on your network can control the timer.

### Bluetooth (V2 Smart Timer only)

- Control from an installable browser app, after pairing approved with a press on the timer. Off by default.
- Works without Wi-Fi; saved network settings are kept.

### Firmware updates

- Manual **Check for updates** against signed GitHub releases, prereleases included, or install from a file. Every install needs an open timer and a short Reset press.
- Opening the timer page or Bluetooth app checks at most once a day while the timer is unlocked and shows a dismissible notice; it can be switched off. Nothing installs automatically.

### Remote sharing (V2 Smart Timer only, experimental)

- Off by default, with no independent security review. Use it only with a relay and a partner you trust, and never as a way to release.
- Runs through a relay you host yourself; the project provides no hosted relay.
- Owners create, extend and revoke share links. When a link holding a session expires, the timer commands release, even while paused or with controls locked. The emergency input ends every link and turns sharing off.

### Known limits

- Hardware checks for this release are partial: the maintainer's own bench report on one unit of each model ([docs/qualification](docs/qualification/README.md)).
- V1 has no Bluetooth or remote sharing and allows two live-update viewers at a time (V2 three). Web Bluetooth needs a supported browser.
- Remote sharing pauses while a Bluetooth app is connected and resumes a few seconds after it disconnects.
- Under heavy load (several live pages, Bluetooth and sharing at once), a timer can occasionally take a few seconds to answer one request, for example while a lost Wi-Fi packet is resent, and a timed release can be delayed by those seconds. The emergency input does not wait for this: it cuts the lock output through an interrupt on both models. On V2, a press during a Bluetooth flash write takes effect when the write ends.
- Automatic rollback before Wi-Fi connects is unverified.

### License

- Original code is licensed under the AGPL version 3, with a narrow [Espressif linking permission](LICENSE-ESPRESSIF-EXCEPTION). Each release includes its source materials and dependency notices.
