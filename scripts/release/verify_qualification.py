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
# Records written before provenance was recorded. Every later record names its source revision.
UNSOURCED_RECORDS = {'1.0.0-rc.3'}
IMPACT_MAP = 'scripts/release/qualification_impact.json'
ACTION_PIN = re.compile(rb'(?m)^(\s*(?:-\s+)?uses:\s+[\w.-]+/[\w./-]+)@[0-9a-f]{40}(?:[ \t]+#[^\n]*)?$')
VERSION_PATTERN = r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?'


def require(condition, message):
    if not condition:
        raise ValueError(message)


KNOWN_CHECKS = {'ESP8266': COMMON_CHECKS, 'ESP32-C3': COMMON_CHECKS | V2_CHECKS, 'release': RELEASE_CHECKS}
ALL_CHECKS = frozenset().union(*KNOWN_CHECKS.values())
# The verifier and its map decide carries but are not image inputs. Anyone able
# to edit them could also drop any rule about them, so they block nothing.
VERIFIER_FILES = {'scripts/release/verify_qualification.py', IMPACT_MAP}
LINK_MODES = {b'120000': 'symlink', b'160000': 'gitlink (submodule)'}


def parse_map(data, where):
    """Validate an impact map, failing closed on anything unexpected."""
    def fail(what):
        return f'Invalid {IMPACT_MAP} at {where}: {what}'

    def strings(value, nonempty=False):
        return (isinstance(value, list) and all(isinstance(item, str) and item for item in value)
                and (value or not nonempty))

    try:
        impact = json.loads(data)
    except ValueError as error:
        raise ValueError(fail(error)) from error
    require(isinstance(impact, dict), fail('not an object'))
    for key in ('global', 'exempt', 'action_pins'):
        require(strings(impact.get(key)), fail(key))
    scoped = impact.get('scoped')
    require(isinstance(scoped, list), fail('scoped'))
    for rule in scoped:
        require(isinstance(rule, dict) and set(rule) <= {'paths', 'except', 'checks'}
                and strings(rule.get('paths'), True) and strings(rule.get('except', []))
                and strings(rule.get('checks'), True) and set(rule['checks']) <= ALL_CHECKS, fail('scoped rule'))
    versions = impact.get('version_files')
    require(isinstance(versions, dict), fail('version_files'))
    for path, spec in versions.items():
        # Literal text around the version on one whole line; never a pattern.
        require(isinstance(spec, dict) and set(spec) == {'prefix', 'suffix', 'count'}
                and isinstance(spec['prefix'], str) and spec['prefix'].strip()
                and isinstance(spec['suffix'], str)
                and not any(char in spec['prefix'] + spec['suffix'] for char in '\r\n')
                and type(spec['count']) is int and spec['count'] > 0, fail(f'version_files/{path}'))
    split = impact.get('required_for_stable')
    require(isinstance(split, dict) and split.keys() == KNOWN_CHECKS.keys(), fail('required_for_stable must name both models and release'))
    for label, names in split.items():
        require(strings(names) and set(names) <= KNOWN_CHECKS[label], fail(f'required_for_stable/{label}'))
    for chip in TARGETS:
        # The emergency release is never optional.
        require('physical_safety' in split[chip], fail(f'required_for_stable/{chip}: physical_safety must be required'))
    impact['required_for_stable'] = {label: set(names) for label, names in split.items()}
    return impact


def blocked_by(impact, path):
    """The checks a change to `path` blocks under one map."""
    if path in VERIFIER_FILES:
        return set()
    if matches(path, impact['global']):
        return set(ALL_CHECKS)
    scoped = [rule for rule in impact['scoped']
              if matches(path, rule['paths']) and not matches(path, rule.get('except', []))]
    if scoped:
        return set().union(*(rule['checks'] for rule in scoped))
    if matches(path, impact['exempt']):
        return set()
    return set(ALL_CHECKS)  # Unknown paths block everything.


def normalizations(maps):
    """Exceptions to 'any difference is a change' that every map grants identically."""
    pins = set.intersection(*(set(impact['action_pins']) for impact in maps))
    first = maps[0]['version_files']
    versions = {path: spec for path, spec in first.items()
                if all(impact['version_files'].get(path) == spec for impact in maps)}
    return pins, versions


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


def record_checks(record):
    """(label, name) -> status for a parsed record of any shape; never raises."""
    found = {}
    if not isinstance(record, dict):
        return found
    groups = [(image.get('chip_family'), image.get('checks')) for image in record.get('artifacts') or []
              if isinstance(image, dict)] + [('release', record.get('checks'))]
    for label, values in groups:
        if isinstance(values, dict):
            for name, check in values.items():
                if isinstance(check, dict):
                    found[(label, name)] = check.get('status')
    return found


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
        self.required = {label: set().union(*(impact['required_for_stable'][label] for impact in self.maps))
                         for label in KNOWN_CHECKS}
        self.warnings = []
        self.earlier = {}
        self.failed = {}

    def commit(self, name):
        return self.git('rev-parse', '--verify', '--end-of-options', f'{name}^{{commit}}').decode().strip()

    def ancestor(self, older, newer, message):
        try:
            self.git('merge-base', '--is-ancestor', older, newer)
        except ValueError as error:
            raise ValueError(message) from error

    def exists(self, rev, path):
        return bool(self.git('ls-tree', '--name-only', '-z', rev, '--', path))

    def map_at(self, rev):
        if not self.exists(rev, IMPACT_MAP):
            return None
        return parse_map(self.git('show', f'{rev}:{IMPACT_MAP}'), rev)

    def changed(self, earlier):
        if earlier in self.earlier:
            return self.earlier[earlier]
        tag = self.commit(f'refs/tags/v{earlier}')
        for revision in self.revisions:
            self.ancestor(tag, revision, f'v{earlier} is not an ancestor of the source revision')
        try:
            record = json.loads(self.git('show', f'{tag}:docs/qualification/{earlier}.json'))
        except ValueError as error:
            raise ValueError(f'No valid qualification record for {earlier} at tag v{earlier}: {error}') from error
        require(isinstance(record, dict) and record.get('firmware_version') == earlier,
                f'Qualification record at v{earlier} names a different version')
        validate(record, allow_pending=True, resolve_carries=False, repo_root=self.repo_root)
        require(record.get('source') is not None or earlier in UNSOURCED_RECORDS,
                f'Missing source provenance in the {earlier} record; cannot carry from it')
        # Measure from the source the earlier images were built from, when recorded.
        if record.get('source'):
            baseline = self.commit(record['source']['revision'])
            self.ancestor(baseline, tag, f'The {earlier} source revision is not an ancestor of v{earlier}')
        else:
            baseline = tag
            self.warnings.append(f'the {earlier} record has no source revision; carries from it are measured '
                                 f'from tag v{earlier}, so that tag must never have moved')
        # Every map counts: the source's, the earlier release's and its source's.
        # A tag without a map adds nothing.
        maps = list(self.maps)
        for rev in dict.fromkeys([tag, baseline]):
            impact = self.map_at(rev)
            if impact is not None:
                maps.append(impact)
        pins, versions = normalizations(maps)
        for rev in [baseline] + self.revisions:
            self.reject_links(rev, maps)
        changed = set()
        for revision in self.revisions:
            fields = self.git('diff', '--name-status', '-z', '--no-renames', '--ignore-submodules=none',
                              baseline, revision).split(b'\0')
            require(fields[-1] == b'' and len(fields) % 2 == 1, 'Unexpected git diff output')
            for status, raw in zip(fields[0:-1:2], fields[1:-1:2]):
                path = raw.decode('utf-8', 'surrogateescape')
                if status != b'M' or not self.same_content(pins, versions, baseline, revision, path, earlier):
                    changed.add(path)
        for group in self.required:
            self.required[group] |= set().union(*(impact['required_for_stable'][group] for impact in maps))
        self.earlier[earlier] = (record, changed, maps, tag)
        return self.earlier[earlier]

    def reject_links(self, rev, maps):
        # Submodule and symlink contents are not in the diff; refuse them outright.
        for entry in self.git('ls-tree', '-r', '-z', '--full-tree', rev).split(b'\0'):
            if not entry:
                continue
            meta, _, raw = entry.partition(b'\t')
            kind = LINK_MODES.get(meta.split(b' ')[0])
            path = raw.decode('utf-8', 'surrogateescape')
            if kind and (path in VERIFIER_FILES or any(blocked_by(impact, path) for impact in maps)):
                raise ValueError(f'{path} is a {kind} at {rev}; carried checks cannot be verified')

    def same_content(self, pins, versions, baseline, revision, path, earlier):
        before = self.git('show', f'{baseline}:{path}')
        after = self.git('show', f'{revision}:{path}')
        if path in pins:
            # A pinned action's SHA may move; its name and every other line count.
            before, after = (ACTION_PIN.sub(rb'\1@<pinned>', data) for data in (before, after))
        spec = versions.get(path)
        if spec is not None:
            # Only the anchored version line may differ, exactly `count` times.
            normalized = []
            for data, version in ((before, earlier), (after, self.version)):
                pattern = re.compile(('^' + re.escape(spec['prefix']) + re.escape(version) + re.escape(spec['suffix'])
                                      + '$').encode(), re.MULTILINE)
                data, found = pattern.subn(b'<version line>', data)
                if found != spec['count']:
                    return False
                normalized.append(data)
            before, after = normalized
        return before == after

    def failed_since(self, earlier, tag):
        """(label, name) pairs marked failed in any record for `earlier` or later written after `tag`.

        Every commit reachable from the source that touched docs/qualification/
        counts, side branches included; history rewritten away cannot be seen.
        """
        if earlier not in self.failed:
            failed = set()
            commits = set()
            for revision in self.revisions:
                commits |= set(self.git('rev-list', '--full-history', f'{tag}..{revision}', '--',
                                        'docs/qualification/').split())
            for commit in sorted(commit.decode() for commit in commits):
                # -m: a merge counts with whatever it differs in from each parent.
                touched = self.git('diff-tree', '-m', '-r', '--root', '--no-commit-id', '--name-only', '-z',
                                   commit, '--', 'docs/qualification/').split(b'\0')
                for raw in dict.fromkeys(touched):
                    path = raw.decode('utf-8', 'surrogateescape')
                    if not path.endswith('.json') or not self.exists(commit, path):
                        continue
                    try:
                        value = json.loads(self.git('show', f'{commit}:{path}'))
                    except ValueError as error:
                        raise ValueError(f'Cannot read {path} at {commit} to check for failed results: {error}') from error
                    version = value.get('firmware_version') if isinstance(value, dict) else None
                    require(isinstance(version, str) and re.fullmatch(VERSION_PATTERN, version)
                            and path == f'docs/qualification/{version}.json',
                            f'{path} at {commit} does not name its version; cannot check for failed results')
                    if version_key(version) >= version_key(earlier):
                        failed |= {check for check, status in record_checks(value).items() if status == 'failed'}
            self.failed[earlier] = failed
        return self.failed[earlier]

    def resolve(self, label, chip, name, check):
        earlier = check.get('carried_from')
        require(isinstance(earlier, str) and re.fullmatch(VERSION_PATTERN, earlier),
                f'{label}/{name}: carried check needs carried_from naming an earlier version')
        require(earlier != self.version and version_key(earlier) < version_key(self.version),
                f'{label}/{name}: carried_from must be an older version')
        record, changed, maps, tag = self.changed(earlier)
        require(record_checks(record).get((label, name)) == 'passed',
                f'{label}/{name}: {earlier} has no passed result for this check to carry')
        require((label, name) not in self.failed_since(earlier, tag),
                f'{label}/{name}: a record for {earlier} or later was committed with this check failed')
        hits = sorted({path for impact in maps for path in changed if name in blocked_by(impact, path)})
        require(not hits, f'{label}/{name}: cannot carry from {earlier}; changed since v{earlier}: ' + ', '.join(hits))


def validate(record, *, allow_pending=False, bundle=None, release_candidate=False, compare_source=True,
             resolve_carries=True, repo_root=ROOT, git=None, carried=None, optional=None, warnings=None):
    """Return required checks not yet satisfied (and any failed check).

    Optional checks that are still pending go to `optional`, never silently away.
    """
    require(isinstance(record, dict) and record.get('schema') == 1, 'Unsupported qualification schema')
    version = record.get('firmware_version', '')
    require(isinstance(version, str) and re.fullmatch(VERSION_PATTERN, version), 'Invalid firmware version')
    require(record.get('qualification') in {'partial', 'hardware-qualified'}, 'Invalid qualification label')
    require(isinstance(record.get('recorded_utc'), str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', record['recorded_utc']), 'Missing recorded UTC timestamp')
    source = record.get('source')
    # A draft written before CI builds the images may lack a source; anything
    # published, and any record carried from, must name it.
    require(source is not None or version in UNSOURCED_RECORDS or (allow_pending and not release_candidate),
            'Missing source provenance')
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
        if warnings is not None:
            warnings.extend(context.warnings)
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
    carried, optional, warnings = [], [], []
    pending = validate(record, allow_pending=args.allow_pending, bundle=args.bundle or args.images,
                       release_candidate=args.release_candidate, compare_source=args.images is None,
                       carried=carried, optional=optional, warnings=warnings)
    for item in warnings:
        print('WARNING:', item)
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
    except (AttributeError, KeyError, OSError, ValueError, TypeError) as error:
        print(f'Qualification verification failed: {error}', file=sys.stderr)
        raise SystemExit(1)
