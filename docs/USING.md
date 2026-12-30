# Using your timer: settings in detail

Release notes stay short; the full behavior of a setting lives here. Names in
bold are exactly as the timer page shows them. Read [Safety](../SAFETY.md)
first.

## Maximum timer length

Its own section in **Settings**, from 1 minute up to 24 hours (the default).
Added in 1.1.0.

- It limits the time left on the countdown, like the built-in 24-hour limit.
  The timer refuses to start a longer session, and refuses any **+** that would
  put more than that on the countdown, whether it comes from the timer page,
  the Bluetooth app or a share link.
- It does not limit how long the lock stays closed in total: time added after
  some has run down, and pausing, can still keep it closed for longer.
- You can change it only while the timer is unlocked, and a change never
  affects a session that is already running.
- Lowering it saves straight away. Raising it needs a short Reset press on the
  unlocked timer and a confirmation, and uses up that press, so a firmware
  update afterwards needs another one.
- A factory reset sets it back to 24 hours.
- The Bluetooth app shows the current maximum and can lower it; raising it
  there also needs the Reset press.
- If the timer cannot save a lower maximum, it uses the lower value until it
  restarts and asks you to try again. If it cannot save a higher maximum, the
  old value stays.
- If the saved value is ever damaged, the timer uses 1 minute and says so under
  **Maximum timer length**. Set it again; going above 1 minute needs a Reset
  press, as any raise does.
- Firmware older than 1.1.0 does not know this setting and always allows up to
  24 hours.
- While **Update without pressing Reset** is on, anyone who can install
  firmware could install firmware without this limit. Leave that setting off
  if you rely on the maximum.

## Update without pressing Reset

In **Settings → Firmware**. Added in 1.1.0. Off by default.

- When it is on, you can install updates from the timer page or the Bluetooth
  app without pressing Reset first, and the extra warning for firmware the
  timer does not recognize is skipped.
- Turning it on needs one Reset press and a confirmation. It then stays on
  after restarts until you turn it off or reset the timer to factory settings.
- **Leave it off unless you trust everyone on your network and every paired
  app.** While it is on, anyone who can open the timer page, and any paired
  Bluetooth app, can install any firmware while the timer is unlocked,
  including firmware that would never open the lock.
- It can be turned on or off only from the timer page, not from the Bluetooth
  app.
- An update from the timer's own setup network still needs a Reset press if
  that network has no password, or if you opened the page from the sign-in
  screen your phone shows when it joins. Open the timer page through your home
  Wi-Fi or by its address instead.
- Turn it off before installing a version older than 1.1.0. Older versions do
  not know this setting, so a factory reset done with one installed would leave
  it on once you update again.

## Recent activity

- It notes when **Update without pressing Reset** is turned on or off and when
  the maximum timer length changes.
- On the timer page, entries can show, in quotes, the name an app gave itself
  when it made a change. That name is reported by the app and is not checked by
  the timer. The Bluetooth app and share links do not show these names.
