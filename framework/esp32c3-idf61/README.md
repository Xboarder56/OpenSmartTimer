# Parked: V2 on Arduino-ESP32 4.0.0 / ESP-IDF 6.1.1

Nothing builds from this folder. It keeps the inputs and findings from an
attempt to move the V2 framework from Arduino-ESP32 3.3.0 / IDF 5.5 to
Arduino-ESP32 4.0.0 / IDF 6.1.1 (pioarduino platform `61.04.00`), so the work
can resume without being repeated. The release framework is still
[`../esp32c3/`](../esp32c3/README.md).

## Why it is parked

On the stock partition table (`default.csv`, two 1.25 MiB app slots) the
6.1.1 image does not fit. Measured V2 images, IPv6 off in all three, as
PlatformIO's program size (the release gate measures the `.bin`, about
400 B larger):

| Framework | Image | Against the 1,280,000-byte release limit |
| --- | --- | --- |
| 5.5.0+opensmarttimer.9 | 1,234,320 B | 45,680 B under |
| 6.1.1, first build | 1,361,970 B | 81,970 B over |
| 6.1.1 with the defconfig here | 1,334,776 B | 54,776 B over (24,056 B past the slot) |

The remaining ~98 KB over 5.5, by archive:

- crypto +49 KB: mbedTLS 4 / TF-PSA-Crypto. The PSA core is about 17 KB and
  its driver dispatch links every enabled algorithm and driver;
- Wi-Fi and Bluetooth binary blobs (`net80211`, `pp`, `phy`, `btdm_app`) +25 KB;
- `wpa_supplicant` +14.5 KB, mostly WPA3 handling;
- NimBLE host +6.7 KB; everything else +2.8 KB.

None of that can be removed through configuration. A few KB more could
come from patching out PSA key storage (`esp_psa_its`, enabled whenever NVS
exists) and the HMAC-peripheral opaque driver (enabled by
`SOC_HMAC_SUPPORTED`). WPA3 removal is a product decision.

The way through is a larger app slot. The firmware does not use the
`spiffs` (1.375 MiB) or `coredump` (64 KiB) partitions, so two ~1.94 MiB
app slots fit in 4 MB. OTA cannot rewrite the partition table, so this
means a USB flash for existing timers and a way for the update feed to
tell the two layouts apart.

## Inputs

| File | Against | What it changes |
| --- | --- | --- |
| `lock.json` | | Pins lib-builder `ff697f8`, Arduino `bc8ab15` (4.0.0), IDF `051e4c4` (v6.1.1). Hashes are `PENDING`; no clean package has been recorded |
| `run-builder.sh` | | Uses `-D none`: the 6.1 builder appends its debug profile **after** ours, and `default` raises the log level to ERROR and links every `ESP_LOGE` string |
| `builder.patch` | lib-builder | Profile hook as for 5.5; drops `esp_matter`; no Matter harvest on C3; `tools/copy-libs.sh` handles IDF 6's `--specs=<build>/specs/nano.specs` by shipping the file in `ld/` (the stock script only rewrites single-dash `-specs=`) |
| `arduino-component.patch` | Arduino 4.0.0 | `mdns ==1.15.1`; adds the `esp32-hal-log.h` include the BLE remote stubs need when GATT client is off |
| `defconfig.opensmarttimer` | | The .9 profile plus the 6.1 changes below |
| `idf-psa-no-ffdh.patch` | esp-idf | `#undef`s the PSA finite-field DH wants when `CONFIG_MBEDTLS_DHM_C` is off. Not yet applied by `run-builder.sh` |

### 6.1 changes in the defconfig

Build fixes:

- `CONFIG_FMB_MDNS_INTEGRATION_ENABLE=n`: Arduino 4 links esp-modbus, whose
  mDNS helper does not compile without IPv6.
- `CONFIG_ESP_MODEM_USE_PPP_MODE=n`: esp_modem otherwise selects lwIP PPP.
- No gdbstub keys: IDF 6.1.1 fails to compile `gdbstub.c` with
  `ESP_GDBSTUB_SUPPORT_TASKS=n`, and the stub only links if the panic handler
  selects it.

Defaults that changed from 5.5 and cost flash (27,194 B together, with
the FFDH patch):

- Bluetooth pairing crypto defaults to TinyCrypt, a second ECC/AES/CMAC
  implementation. It takes **both** `CONFIG_BT_SMP_CRYPTO_STACK_MBEDTLS=y`
  and `CONFIG_BT_NIMBLE_CRYPTO_STACK_MBEDTLS=y`; the first alone leaves
  NimBLE on TinyCrypt (~7 KB).
- `CONFIG_MDNS_ENABLE_BROWSE=n` (~6.8 KB).
- NimBLE L2CAP CoC 0→1, DTM, sign counter, CPFD/CAFD, MTU reconfig, util
  API, extra advertising fields (~5 KB). `BT_NIMBLE_HS_PVCY` stays on: the
  Arduino BLE library calls the privacy API.
- RSA DS driver (~2 KB): `esp_secure_cert_mgr` selects it, so
  `CONFIG_ESP_SECURE_CERT_DS_PERIPHERAL=n` is needed as well.
- GCMP ciphers, TCP SACK out.

Renamed keys silently dropped from the 5.5 profile (FTM, RRM/WNM, core dump,
compile-time date) default to off in 6.1; recheck after any IDF bump.

## Not done

- Application crypto port to PSA. The size check compiled the current
  mbedTLS 2/3 calls with `-D MBEDTLS_DECLARE_PRIVATE_IDENTIFIERS` and
  `mbedtls/private/` includes, with ECDH replaced by `mbedtls_ecp_mul`. A
  real port touches `src/relay/EspCrypto.cpp`, `src/relay/RelaySecure.cpp`,
  `src/ReleaseUpdate.cpp`, `src/BluetoothApplication.cpp`,
  `src/BluetoothManagement.cpp` and `src/relay/EspTls.cpp`, needs
  `psa_crypto_init()` after NVS starts, and needs an independent security
  review. Host tests use OpenSSL and do not cover it.
- WebServer SSE: Arduino 4 prefers `server.enableSSE()`; the old form is
  deprecated but works.
- Repository wiring: `platformio.ini` platform, `verify_framework_esp32c3.py`
  (mdns 1.8.2→1.15.1 and expected keys), `verify_release.py` and
  `package_source_materials.py` (framework name strings), CI cache paths,
  `THIRD_PARTY_NOTICES.md`, `docs/ARCHITECTURE.md`, `docs/BUILDING.md`.
- A clean build with `builder.patch` as it stands, recorded hashes and a
  `dependencies.lock`.
- Runtime heap with Bluetooth and the relay both active, on a bench timer.
