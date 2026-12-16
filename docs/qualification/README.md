# Hardware qualification records

The JSON records in this directory describe reported checks for exact firmware images. Each record identifies the version, source, hardware target, embedded build ID, image size, CRC32 and SHA-256. It contains no firmware binaries, device credentials, network identities, live share links or raw captures.

A record is the maintainer's own report of bench checks on one unit of each model, with no person or load attached. It is not a certification, an independent test, or evidence that any other unit, lock or installation will release, and it is not proof that CI observed physical hardware. Pending and failed checks remain explicit. Firmware images and accompanying manifests are distributed as release assets rather than committed into this directory.

## Which images to qualify

Qualify the images CI built from the release source: push it, download the `opensmarttimer-application-images` artifact from that CI run, install those exact files and record their hashes. A local V1 build matches the CI image; a local V2 build matches only on Linux x86-64 (see [Reproducibility](../BUILDING.md#reproducibility)), so compare SHA-256 values before relying on a local build. Records are not build inputs, so committing one does not change the images.

## Validate a record

To validate a partial record's structure without claiming completed qualification:

```sh
python3 scripts/release/verify_qualification.py --allow-pending
```

To require completed qualification and match a downloaded bundle:

```sh
python3 scripts/release/verify_qualification.py \
  --record /path/to/qualification.json \
  --bundle /path/to/firmware-bundle
```

Strict validation rejects a pending required check, any failed check, insufficient soak duration and mismatched source or artifact metadata. `scripts/check_release.sh` applies it to stable versions; a prerelease (a version with a `-` part, such as `1.0.0-rc.2`) may be published with pending checks, but its record must still name the exact images, its physical emergency check (`physical_safety`) must have passed on both models, no check may be marked failed, and its changelog must say the checks are partial. The release workflow enforces this when the tag is pushed, and its draft job refuses CI images that differ in any byte from the recorded ones (`--images`). An earlier passed record cannot qualify a changed image, except for individual checks carried forward as described below. Every record must name its `source` revision; only 1.0.0-rc.3, written before provenance was recorded, may have `source: null`, and such a record does not establish release source provenance.

## Required and optional checks

Every record lists every check, each with a status and a summary. A stable release, and any record labelled `hardware-qualified`, needs the **required** checks `passed` or validly `carried`:

- both models: `rest_sse`, `signed_http_ota`, `mixed_transport_soak` and `physical_safety`;
- V2 only: `relay_qualification`.

The **optional** checks (`network_recovery` and `ota_recovery_vendor_rollback` on both models, `bluetooth_approval_recovery` and `signed_bluetooth_ota` on V2, and the release-level `companion_phone_pwa`) may stay `pending`, or be `passed` or carried under the same rules. None of them may be `failed`: a failed check, optional or not, blocks a stable release, a release candidate and the `hardware-qualified` label. The verifier prints each optional check that is still pending (`NOT CHECKED (optional): ESP32-C3/signed_bluetooth_ota`) so the reviewer sees what was not bench-checked. A stable release with optional checks pending should name them under **Known limits** in its `CHANGELOG.md` section, in terms an owner understands.

The split lives in `required_for_stable` in [`scripts/release/qualification_impact.json`](../../scripts/release/qualification_impact.json). For a record with carried checks, a check is required if the map at the source or at any earlier release it carries from requires it. `physical_safety` cannot be made optional.

## Carrying a check forward

A new version's record names its own images, but a check whose inputs did not change since an earlier release may point at that release's result instead of being repeated on the bench:

```json
"relay_qualification": {
  "status": "carried",
  "carried_from": "1.0.0-rc.3",
  "summary": "Carried from 1.0.0-rc.3; nothing that affects it changed."
}
```

**Firmware is all or nothing.** Any change to `src/`, `include/`, `web/`, `platformio.ini`, the build scripts, `framework/esp32c3/lock.json`, board, partition or linker files, or `.github/workflows/ci.yml` blocks every carry. Firmware shares one loop, one heap and one timer authority, so no file list can promise that a change reaches only one check. Carrying is for releases whose firmware source is unchanged apart from the version line.

**Everything else is classified by the map**, in this order: a `global` path blocks every check; a `scoped` rule blocks only the checks it lists (the relay server and its image inputs block `relay_qualification` and the soak; `bluetooth-app/` blocks the Bluetooth checks, the phone app and the soak; `pages/`, `pages.yml`, the release scripts and `release.yml`, which signs the images and the update descriptors, block the update checks); an `exempt` path (documentation, tests, tools, images, examples, `*.md`, `framework/esp32c3/` other than `lock.json`, and the native iOS app under `ios/` with its `.github/workflows/ios.yml`) blocks nothing; and **any other path blocks every check**, so an unforeseen file such as `.gitattributes` never slips through. Added, deleted and renamed files count as changed. Two differences are ignored: the version line in each version file (for example `firmware_version = 1.0.0` in `platformio.ini`), given in the map as literal text before and after the version, which must fill a whole line and appear exactly as often as the map says on both sides, and a pinned action's commit SHA in `ci.yml`, `pages.yml` and `release.yml`.

`framework/esp32c3/` is safe to exempt because it never reaches an image directly: any change there invalidates CI's framework cache, and the rebuilt archive must match the `archive_sha256` pinned in `lock.json`, which is global, so a framework that would change the firmware cannot build without also changing `lock.json`.

The iOS app is exempt because it is not built into either image or into the Bluetooth app and update feed that `pages.yml` deploys; it talks to a timer over `ost-ble/1`, the local HTTP API and `ost-relay/1`, and the timer and relay-server sides of all three live outside `ios/` (firmware is global, the relay server is scoped). An iOS change therefore never blocks a carry, and iOS app releases are not firmware releases. Because a path is exempt only if every map says so, a release whose earlier tag predates this entry still blocks on `ios/` changes made since that tag.

**The map cannot be loosened after the fact.** A carry is checked against the map at the source and the map at the earlier release (and at its recorded source revision) separately, and any map that blocks it blocks it; a path is exempt, and a difference ignored, only if every map says so. A tag without a map uses the source's map. Changes to `verify_qualification.py` and the map do not themselves block a carry: neither is an image input, and whoever can edit the verifier could remove any rule about it, so treating them as inputs adds no protection; review their diffs instead.

The verifier also rejects a carried check unless all of these hold:

- `physical_safety` is never carried. The emergency release is checked on the exact images of every release, on both models.
- `carried_from` is an older version whose tag `v<version>` is an ancestor of the source (`source.revision`, and the checkout being released), and the record at that tag has the same check for the same model as `passed`. Pointing at a check that was itself carried is refused.
- Changes are measured from the earlier record's `source.revision`, which must be an ancestor of its tag. Only 1.0.0-rc.3 has `source: null`; carries from it are measured from its tag, and the verifier prints a `WARNING` saying so.
- No record for the earlier version or any later one, in any commit after the earlier tag that the source can reach (side branches included), has marked the check `failed`. A failure erased from history by a squash merge, an amended commit or a force push cannot be seen, so record failures in their own commits and do not rewrite them away.
- Neither revision contains a symlink or a submodule outside the exempt paths, since their contents would not appear in the comparison.
- Any git error, missing tag or unreadable record or map rejects the carry. The release workflow fetches full history; a local check needs the release tags fetched.

A carried check counts as satisfied for a `hardware-qualified` record; a carried soak keeps the duration recorded at its origin. The verifier prints each one (`CARRIED: ESP32-C3/relay_qualification from 1.0.0-rc.3`). Because carries are measured from release tags, protect `v*` tags from being updated or deleted with a repository ruleset.

See [Testing and verification](../VALIDATION.md) for the distinction between source checks, image validation and physical-device checks, and [Building](../BUILDING.md#release-artifacts) for distributed artifact formats.
