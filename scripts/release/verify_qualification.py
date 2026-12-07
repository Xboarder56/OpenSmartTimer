#!/usr/bin/env python3
"""Validate public qualification records and optionally the exact local bundle.

Records may describe a partial candidate. Drafting accepts honest pending checks;
publication verification requires every required check passed (or carried), no
failed check, and exact artifact hashes. Optional checks may stay pending and
are listed as not checked. This validates recorded evidence, not the truth of a human
hardware attestation.

A check may be "carried" from an earlier tagged version when no file that can
affect it changed since that tag (scripts/release/qualification_impact.json).
Any doubt (missing tag, git error, unknown check, changed file) rejects it.
"""
from __future__ import annotations

import argparse
import configparser
import fnmatch
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import zlib

ROOT = Path(__file__).resolve().parents[2]
TARGETS = {
    'ESP8266': ('MagBound Smart Timer V1', 'MagBoundV1-ESP8266'),
    'ESP32-C3': ('MagBound Smart Timer V2', 'MagBoundV2-ESP32C3'),
}
COMMON_CHECKS = {'rest_sse', 'signed_http_ota', 'mixed_transport_soak',
                 'physical_safety', 'network_recovery', 'ota_recovery_vendor_rollback'}
V2_CHECKS = {'bluetooth_approval_recovery', 'signed_bluetooth_ota', 'relay_qualification'}
RELEASE_CHECKS = {'companion_phone_pwa'}
# The emergency release must be shown on the exact bytes of every release.
NEVER_CARRIED = {'physical_safety'}
IMPACT_MAP = 'scripts/release/qualification_impact.json'
ACTION_PIN = re.compile(rb'(?m)^(\s*(?:-\s+)?uses:\s+[\w.-]+/[\w./-]+)@[0-9a-f]{40}(?:[ \t]+#[^\n]*)?$')
VERSION_PATTERN = r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?'


def require(condition, message):
    if not condition:
        raise ValueError(message)


KNOWN_CHECKS = {'ESP8266': COMMON_CHECKS, 'ESP32-C3': COMMON_CHECKS | V2_CHECKS, 'release': RELEASE_CHECKS}
# The verifier and its map decide carries but are not image inputs. Anyone able
# to edit them could also drop any rule about them, so they block nothing.
VERIFIER_FILES = {'scripts/release/verify_qualification.py', IMPACT_MAP}


def parse_map(data, where, complete=True):
    """Validate an impact map; `complete` requires an entry for every known check."""
    def fail(what):
        return f'Invalid {IMPACT_MAP} at {where}: {what}'

    try:
        impact = json.loads(data)
    except ValueError as error:
        raise ValueError(fail(error)) from error
    require(isinstance(impact, dict), fail('not an object'))

    def strings(value):
        return isinstance(value, list) and all(isinstance(item, str) and item for item in value)

    for key in ('global', 'unmapped_firmware_is_global', 'action_pins', 'version_files'):
        require(strings(impact.get(key)), fail(key))
    every = set().union(*KNOWN_CHECKS.values())
    checks = impact.get('checks')
    require(isinstance(checks, dict) and set(checks) <= every and (not complete or set(checks) == every)
            and all(value is None or strings(value) for value in checks.values()), fail('checks'))
    split = impact.get('required_for_stable')
    require(isinstance(split, dict) and split.keys() == KNOWN_CHECKS.keys(), fail('required_for_stable must name both models and release'))
    for label, names in split.items():
        require(strings(names) and set(names) <= KNOWN_CHECKS[label], fail(f'required_for_stable/{label}'))
    for chip in TARGETS:
        # The emergency release is never optional.
        require('physical_safety' in split[chip], fail(f'required_for_stable/{chip}: physical_safety must be required'))
    impact['required_for_stable'] = {label: set(names) for label, names in split.items()}
    return impact


def merge_maps(maps):
    """Strictest combination: blocking paths and required checks are united,
    exemptions (version files, action pins) are kept only if every map has them."""
    names = set().union(*(impact['checks'] for impact in maps))
    checks = {}
    for name in names:
        entries = [impact['checks'][name] for impact in maps if name in impact['checks']]
        checks[name] = None if any(entry is None for entry in entries) else sorted(set().union(*entries))
    return {
        'global': sorted(set().union(*(impact['global'] for impact in maps))),
        'unmapped_firmware_is_global': sorted(set().union(*(impact['unmapped_firmware_is_global'] for impact in maps))),
        'action_pins': sorted(set.intersection(*(set(impact['action_pins']) for impact in maps))),
        'version_files': sorted(set.intersection(*(set(impact['version_files']) for impact in maps))),
        'checks': checks,
        'required_for_stable': {label: set().union(*(impact['required_for_stable'][label] for impact in maps))
                                for label in KNOWN_CHECKS},
    }


def required_checks(repo_root):
    """The checks a stable release needs, by model or 'release'; the rest are optional."""
    try:
        data = (Path(repo_root) / IMPACT_MAP).read_bytes()
    except OSError as error:
        raise ValueError(f'Cannot read required checks from {IMPACT_MAP}: {error}') from error
    return parse_map(data, 'the working tree')['required_for_stable']


def git_runner(repo_root):
    def run(*args):
        try:
            return subprocess.run(['git', '-C', str(repo_root), *args], check=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
        except (OSError, subprocess.CalledProcessError) as error:
            raise ValueError(f'git {" ".join(args)} failed; cannot verify carried checks') from error
    return run


def version_key(version):
    # Semantic-version precedence: a release sorts after its prereleases and
    # numeric prerelease parts compare as numbers (rc.10 after rc.9).
    core, _, pre = version.partition('-')
    parts = [(0, int(p), '') if p.isdigit() else (1, 0, p) for p in pre.split('.')] if pre else []
    return tuple(int(p) for p in core.split('.')), (0 if pre else 1), parts


def matches(path, patterns):
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


class CarryContext:
    """Resolves carried checks against git history, failing closed."""

    def __init__(self, version, repo_root, git, revision):
        self.version = version
        self.repo_root = repo_root
        self.git = git or git_runner(repo_root)
        # A recorded source revision is checked, and so is the checkout being
        # released, so nothing changed after the recorded revision goes unseen.
        revisions = [self.commit(name) for name in ([revision] if revision else []) + ['HEAD']]
        self.revisions = list(dict.fromkeys(revisions))
        self.maps = []
        for rev in self.revisions:
            impact = self.map_at(rev)
            require(impact is not None, f'{IMPACT_MAP} is missing at the source revision {rev}')
            self.maps.append(impact)
        self.required = merge_maps(self.maps)['required_for_stable']
        self.earlier = {}

    def commit(self, name):
        return self.git('rev-parse', '--verify', '--end-of-options', f'{name}^{{commit}}').decode().strip()

    def map_at(self, rev, complete=True):
        if not self.git('ls-tree', '--name-only', '-z', rev, '--', IMPACT_MAP):
            return None
        return parse_map(self.git('show', f'{rev}:{IMPACT_MAP}'), rev, complete)

    def changed(self, earlier):
        if earlier in self.earlier:
            return self.earlier[earlier]
        tag = self.commit(f'refs/tags/v{earlier}')
        for revision in self.revisions:
            try:
                self.git('merge-base', '--is-ancestor', tag, revision)
            except ValueError as error:
                raise ValueError(f'v{earlier} is not an ancestor of the source revision') from error
        try:
            record = json.loads(self.git('show', f'{tag}:docs/qualification/{earlier}.json'))
        except ValueError as error:
            raise ValueError(f'No valid qualification record for {earlier} at tag v{earlier}: {error}') from error
        require(isinstance(record, dict) and record.get('firmware_version') == earlier,
                f'Qualification record at v{earlier} names a different version')
        validate(record, allow_pending=True, resolve_carries=False, repo_root=self.repo_root)
        # The map at the earlier tag still counts, so loosening the map later
        # can never shrink what blocks a carry. A tag without a map adds nothing.
        earlier_map = self.map_at(tag, complete=False)
        impact = merge_maps(self.maps + ([earlier_map] if earlier_map else []))
        changed = set()
        for revision in self.revisions:
            fields = self.git('diff', '--name-status', '-z', '--no-renames', tag, revision).split(b'\0')
            require(fields[-1] == b'' and len(fields) % 2 == 1, 'Unexpected git diff output')
            for status, raw in zip(fields[0:-1:2], fields[1:-1:2]):
                path = raw.decode('utf-8', 'surrogateescape')
                if status != b'M' or not self.same_content(impact, tag, revision, path, earlier):
                    changed.add(path)
        self.earlier[earlier] = (record, changed, impact)
        return self.earlier[earlier]

    def same_content(self, impact, tag, revision, path, earlier):
        before = self.git('show', f'{tag}:{path}')
        after = self.git('show', f'{revision}:{path}')
        if path in impact['action_pins']:
            # A pinned action's SHA may move; its name and every other line count.
            before, after = (ACTION_PIN.sub(rb'\1@<pinned>', data) for data in (before, after))
        if path in impact['version_files']:
            versions = sorted({earlier, self.version}, key=len, reverse=True)
            pattern = re.compile(b'|'.join(re.escape(v.encode()) for v in versions))
            before, after = pattern.sub(b'<version>', before), pattern.sub(b'<version>', after)
        return before == after

    @staticmethod
    def blocking(impact, name, changed):
        require(name in impact['checks'], f'{name} has no entry in the qualification impact map')
        patterns = impact['checks'][name]
        require(patterns is not None, f'{name} can never be carried')
        specific = [p for check, values in impact['checks'].items()
                    if check != 'mixed_transport_soak' for p in (values or [])]
        hits = []
        for path in sorted(changed - VERIFIER_FILES):
            if matches(path, impact['global']) or matches(path, patterns):
                hits.append(path)
            elif matches(path, impact['unmapped_firmware_is_global']) and not matches(path, specific):
                hits.append(path)  # Firmware the map does not yet describe.
        return hits

    def resolve(self, label, chip, name, check):
        earlier = check.get('carried_from')
        require(isinstance(earlier, str) and re.fullmatch(VERSION_PATTERN, earlier),
                f'{label}/{name}: carried check needs carried_from naming an earlier version')
        require(earlier != self.version and version_key(earlier) < version_key(self.version),
                f'{label}/{name}: carried_from must be an older version')
        record, changed, impact = self.changed(earlier)
        for group, names in impact['required_for_stable'].items():
            self.required[group] |= names  # Required in any map means required.
        if chip is None:
            original = record.get('checks', {}).get(name)
        else:
            images = [image for image in record['artifacts'] if image.get('chip_family') == chip]
            original = images[0]['checks'].get(name) if len(images) == 1 else None
        require(isinstance(original, dict) and original.get('status') == 'passed',
                f'{label}/{name}: {earlier} has no passed result for this check to carry')
        hits = self.blocking(impact, name, changed)
        require(not hits, f'{label}/{name}: cannot carry from {earlier}; changed since v{earlier}: ' + ', '.join(hits))


def validate(record, *, allow_pending=False, bundle=None, release_candidate=False, compare_source=True,
             resolve_carries=True, repo_root=ROOT, git=None, carried=None, optional=None):
    """Return required checks not yet satisfied (and any failed check).

    Optional checks that are still pending go to `optional`, never silently away.
    """
    require(isinstance(record, dict) and record.get('schema') == 1, 'Unsupported qualification schema')
    version = record.get('firmware_version', '')
    require(isinstance(version, str) and re.fullmatch(VERSION_PATTERN, version), 'Invalid firmware version')
    require(record.get('qualification') in {'partial', 'hardware-qualified'}, 'Invalid qualification label')
    require(isinstance(record.get('recorded_utc'), str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', record['recorded_utc']), 'Missing recorded UTC timestamp')
    source = record.get('source')
    require(source is None or (isinstance(source, dict) and re.fullmatch(r'[0-9a-f]{40}', source.get('revision', ''))
                              and re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', source.get('repository', ''))), 'Invalid source provenance')
    artifacts = record.get('artifacts')
    require(isinstance(artifacts, list) and len(artifacts) == 2, 'Exactly one V1 and one V2 record required')
    seen = set()
    unsatisfied = []
    carries = []

    def checks(values, required, label, chip=None):
        require(isinstance(values, dict) and required <= values.keys(), f'{label}: required checks missing')
        for name, check in values.items():
            require(isinstance(check, dict) and check.get('status') in {'passed', 'pending', 'failed', 'carried'}, f'{label}/{name}: invalid status')
            require(isinstance(check.get('summary'), str) and check['summary'].strip(), f'{label}/{name}: missing summary')
            for digest in check.get('evidence_sha256', []):
                require(isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest), f'{label}/{name}: invalid evidence digest')
            if check['status'] == 'carried':
                require(name not in NEVER_CARRIED, f'{label}/{name}: {name} must pass on the exact images of every release')
                carries.append((label, chip, name, check))
            elif check['status'] != 'passed':
                unsatisfied.append((label, name, check['status']))
            elif name == 'mixed_transport_soak':
                duration = check.get('duration_seconds')
                require(isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 7200,
                        f'{label}: a passed release soak needs at least two hours')

    for image in artifacts:
        require(isinstance(image, dict), 'Invalid artifact record')
        chip = image.get('chip_family')
        require(chip in TARGETS and chip not in seen, 'Duplicate or unknown hardware target')
        seen.add(chip)
        model, suffix = TARGETS[chip]
        require(image.get('hardware_model') == model, 'Crossed hardware model/chip')
        require(image.get('file') == f'OpenSmartTimer-{version}-{suffix}.bin', 'Wrong artifact name/version/model')
        require(isinstance(image.get('build_id'), str) and re.fullmatch(r'[0-9a-f]{24}', image['build_id']), 'Invalid build ID')
        require(isinstance(image.get('sha256'), str) and re.fullmatch(r'[0-9a-f]{64}', image['sha256']), 'Invalid SHA-256')
        require(isinstance(image.get('crc32'), str) and re.fullmatch(r'[0-9a-f]{8}', image['crc32']), 'Invalid CRC32')
        require(type(image.get('size_bytes')) is int and image['size_bytes'] > 0, 'Invalid image size')
        checks(image.get('checks'), COMMON_CHECKS | (V2_CHECKS if chip == 'ESP32-C3' else set()), chip, chip)
    checks(record.get('checks'), RELEASE_CHECKS, 'release')
    if carries and resolve_carries:
        source_revision = source['revision'] if source else None
        context = CarryContext(version, repo_root, git, source_revision)
        for label, chip, name, check in carries:
            context.resolve(label, chip, name, check)
            if carried is not None:
                carried.append(f'{label}/{name} from {check["carried_from"]}')
    # Required checks come from the working tree's map and, for a record with
    # carries, from the maps at the source and every earlier tag it names.
    stable = required_checks(repo_root)
    if carries and resolve_carries:
        for group, names in context.required.items():
            stable[group] |= names
    pending = []
    for label, name, status in unsatisfied:
        if status == 'pending' and name not in stable[label]:
            if optional is not None:
                optional.append(f'{label}/{name}')
        else:
            pending.append(f'{label}/{name}: {status}')
    require(record['qualification'] != 'hardware-qualified' or not pending, 'A partial/failed record cannot claim hardware qualification')
    if release_candidate:
        # A prerelease reaches every timer: other checks may be pending, but the
        # physical emergency check must have passed and nothing may have failed.
        failed = [item for item in pending if item.endswith(': failed')]
        require(not failed, 'Release candidate has failed checks: ' + '; '.join(failed))
        for image in artifacts:
            require(image['checks']['physical_safety']['status'] == 'passed',
                    f"{image['chip_family']}: physical_safety must pass before a release candidate")
    elif not allow_pending:
        # Optional checks may stay pending; required ones and any failure may not.
        require(not pending, 'Qualification incomplete: ' + '; '.join(pending))
        require(record['qualification'] == 'hardware-qualified', 'Qualification incomplete: record is labelled partial')
    if bundle is not None:
        build = json.loads((bundle / 'BUILD.json').read_text())
        require(build.get('firmware_version') == version, 'Bundle version does not match qualification')
        if compare_source:
            require(build.get('source') == source, 'Bundle source does not match qualification')
        actual = {entry['chip_family']: entry for entry in build['artifacts']}
        require(set(actual) == set(TARGETS), 'Bundle needs both hardware targets')
        for image in artifacts:
            packaged = actual[image['chip_family']]
            for field in ('file', 'build_id', 'sha256', 'crc32', 'size_bytes', 'hardware_model'):
                require(packaged.get(field) == image[field], f'Bundle {field} differs from qualified bytes')
            raw = (bundle / image['file']).read_bytes()
            require(len(raw) == image['size_bytes'], 'Bundle image size mismatch')
            require(hashlib.sha256(raw).hexdigest() == image['sha256'], 'Bundle image SHA-256 mismatch')
            require(f'{zlib.crc32(raw) & 0xffffffff:08x}' == image['crc32'], 'Bundle image CRC32 mismatch')
    return pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record', type=Path, help='Qualification JSON; defaults to current firmware version')
    images = parser.add_mutually_exclusive_group()
    images.add_argument('--bundle', type=Path, help='Frozen/downloaded BUILD.json and actual image bytes')
    parser.add_argument('--allow-pending', action='store_true', help='Validate an honest partial record for source/draft checks')
    parser.add_argument('--release-candidate', action='store_true',
                        help='Prerelease: pending checks allowed, but physical_safety must pass and nothing may fail')
    images.add_argument('--images', type=Path,
                        help='Compare these images (e.g. a CI draft) byte for byte; their source commit may differ')
    args = parser.parse_args()
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(ROOT / 'platformio.ini')
    version = ini['opensmarttimer']['firmware_version']
    path = args.record or ROOT / 'docs/qualification' / f'{version}.json'
    record = json.loads(path.read_text())
    require(record.get('firmware_version') == version, 'Record does not match configured firmware version')
    carried, optional = [], []
    pending = validate(record, allow_pending=args.allow_pending, bundle=args.bundle or args.images,
                       release_candidate=args.release_candidate, compare_source=args.images is None,
                       carried=carried, optional=optional)
    for item in carried:
        print('CARRIED:', item)
    for item in optional:
        print('NOT CHECKED (optional):', item)
    if pending:
        print('Valid partial qualification record; NOT ready for publication.')
        for item in pending:
            print('PENDING:', item)
    elif record['qualification'] != 'hardware-qualified':
        print('Required checks complete, but the record is labelled partial; NOT ready for a stable release.')
    else:
        checked = args.bundle or args.images
        print('Recorded hardware qualification complete' + (' for required checks' if optional else '') + (
            '; exact images verified.' if checked else '; supply --bundle or --images before publication.'))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (KeyError, OSError, ValueError, TypeError) as error:
        print(f'Qualification verification failed: {error}', file=sys.stderr)
        raise SystemExit(1)
