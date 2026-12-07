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

Strict validation rejects a pending required check, any failed check, insufficient soak duration and mismatched source or artifact metadata. `scripts/check_release.sh` applies it to stable versions; a prerelease (a version with a `-` part, such as `1.0.0-rc.2`) may be published with pending checks, but its record must still name the exact images, its physical emergency check (`physical_safety`) must have passed on both models, no check may be marked failed, and its changelog must say the checks are partial. The release workflow enforces this when the tag is pushed, and its draft job refuses CI images that differ in any byte from the recorded ones (`--images`). An earlier passed record cannot qualify a changed image, except for individual checks carried forward as described below. Bundles with `source: null` do not establish release source provenance.

## Required and optional checks

Every record lists every check, each with a status and a summary. A stable release, and any record labelled `hardware-qualified`, needs the **required** checks `passed` or validly `carried`:

- both models: `rest_sse`, `signed_http_ota`, `mixed_transport_soak` and `physical_safety`;
- V2 only: `relay_qualification`.

The **optional** checks (`network_recovery` and `ota_recovery_vendor_rollback` on both models, `bluetooth_approval_recovery` and `signed_bluetooth_ota` on V2, and the release-level `companion_phone_pwa`) may stay `pending`, or be `passed` or carried under the same rules. None of them may be `failed`: a failed check, optional or not, blocks a stable release, a release candidate and the `hardware-qualified` label. The verifier prints each optional check that is still pending (`NOT CHECKED (optional): ESP32-C3/signed_bluetooth_ota`) so the reviewer sees what was not bench-checked. A stable release with optional checks pending should name them under **Known limits** in its `CHANGELOG.md` section, in terms an owner understands.

The split lives in `required_for_stable` in [`scripts/release/qualification_impact.json`](../../scripts/release/qualification_impact.json), next to the impact map. For a record with carried checks, a check is required if the map at the source or at any earlier tag it carries from requires it, so the split cannot be loosened for results already recorded. `physical_safety` cannot be made optional.

## Carrying a check forward

A new version's record names its own images, but a check whose inputs did not change since an earlier release may point at that release's result instead of being repeated on the bench:

```json
"rest_sse": {
  "status": "carried",
  "carried_from": "1.0.0-rc.3",
  "summary": "Carried from 1.0.0-rc.3; nothing that affects it changed."
}
```

The verifier accepts a carried check only if all of these hold, and rejects it otherwise:

- `physical_safety` is never carried. The emergency release is checked on the exact images of every release, on both models.
- `carried_from` is an older version, its tag `v<version>` exists and is an ancestor of the source being verified (`source.revision`, or `HEAD`), and the record committed at that tag has the same check for the same model with status `passed`. Pointing at a check that was itself carried is refused; name the version where it actually ran.
- No file that can affect the check changed between that tag and the source. [`scripts/release/qualification_impact.json`](../../scripts/release/qualification_impact.json) lists, per check, the paths that can; a change to a path under `global` blocks every carry. A changed firmware file under `src/`, `include/`, `web/` or `bluetooth-app/` that no specific check names is treated as global, so a new file blocks carries until the map describes it.
- The map that decides is the union of the map at the source and the map at the earlier tag (or only the source's, if that tag has none): blocking paths and required checks are combined, and the version-file and action-pin exceptions apply only where both maps grant them. Loosening the map later therefore never shrinks what blocks a carry from an earlier release. A map that does not parse at either revision rejects the carry.
- Changes to `verify_qualification.py` and the map itself do not block a carry. Neither is an image input, and whoever can edit the verifier could remove any rule about it, so treating them as inputs would add no protection; review their diffs instead.
- Added, deleted and renamed files count as changed, and so does any other difference, with two exceptions: in the version files listed in the map (such as `platformio.ini`) a difference consisting only of the two version strings is ignored, and in `.github/workflows/ci.yml`, which builds the images, a pinned action may move to a new commit SHA. `framework/esp32c3/lock.json` stands for the whole V2 framework, because CI refuses a framework archive that differs from its locked hash.
- The changes are taken up to the recorded `source.revision` and up to the checkout being released, so nothing changed after the recorded revision goes unseen.
- Any git error, missing tag or unreadable record rejects the carry. The release workflow fetches full history for this; a local check needs the release tags fetched.

A carried check counts as satisfied for a `hardware-qualified` record; a carried soak keeps the duration recorded at its origin. The verifier prints each one (`CARRIED: ESP8266/rest_sse from 1.0.0-rc.3`) so the reviewer of the draft sees which results were not repeated. When unsure whether a path can affect a check, add it to the map.

See [Testing and verification](../VALIDATION.md) for the distinction between source checks, image validation and physical-device checks, and [Building](../BUILDING.md#release-artifacts) for distributed artifact formats.
