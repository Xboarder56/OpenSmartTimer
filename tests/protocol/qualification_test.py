#!/usr/bin/env python3
"""Qualification rejection cases; synthetic records, no timers or network."""
import copy
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[2]
VERSION = re.search(r'(?m)^firmware_version\s*=\s*(\S+)$', (ROOT / 'platformio.ini').read_text())[1]
spec = importlib.util.spec_from_file_location('qualification', ROOT / 'scripts/release/verify_qualification.py')
qualification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualification)


def record():
    # The record for the configured version doubles as the fixture's shape.
    value = json.loads((ROOT / 'docs/qualification' / f'{VERSION}.json').read_text())
    for image in value['artifacts']:
        for check in image['checks'].values():
            check['status'] = 'passed'
        image['checks']['mixed_transport_soak']['duration_seconds'] = 7200
    value['checks']['companion_phone_pwa']['status'] = 'passed'
    value['qualification'] = 'hardware-qualified'
    return value


# The owner's split: these may stay pending in a stable release.
OPTIONAL = {('ESP8266', 'network_recovery'), ('ESP8266', 'ota_recovery_vendor_rollback'),
            ('ESP32-C3', 'network_recovery'), ('ESP32-C3', 'ota_recovery_vendor_rollback'),
            ('ESP32-C3', 'bluetooth_approval_recovery'), ('ESP32-C3', 'signed_bluetooth_ota'),
            ('release', 'companion_phone_pwa')}


class QualificationTests(unittest.TestCase):
    def test_complete_record_is_accepted(self):
        self.assertEqual(qualification.validate(record()), [])

    def test_partial_record_allowed_for_draft_but_not_publication(self):
        value = record()
        value['qualification'] = 'partial'
        value['artifacts'][0]['checks']['physical_safety']['status'] = 'pending'
        self.assertTrue(qualification.validate(value, allow_pending=True))
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            qualification.validate(value)

    def test_failed_check_cannot_claim_qualification_even_in_draft_mode(self):
        value = record()
        value['artifacts'][1]['checks']['relay_qualification']['status'] = 'failed'
        with self.assertRaisesRegex(ValueError, 'cannot claim'):
            qualification.validate(value, allow_pending=True)

    def test_release_candidate_needs_physical_safety_and_no_failures(self):
        value = record()
        value['qualification'] = 'partial'
        value['checks']['companion_phone_pwa']['status'] = 'pending'
        value['artifacts'][0]['checks']['rest_sse']['status'] = 'pending'
        self.assertTrue(qualification.validate(value, release_candidate=True))
        unchecked = copy.deepcopy(value)
        unchecked['artifacts'][1]['checks']['physical_safety']['status'] = 'pending'
        with self.assertRaisesRegex(ValueError, 'physical_safety must pass'):
            qualification.validate(unchecked, release_candidate=True)
        failed = copy.deepcopy(value)
        failed['artifacts'][0]['checks']['network_recovery']['status'] = 'failed'
        with self.assertRaisesRegex(ValueError, 'failed checks'):
            qualification.validate(failed, release_candidate=True)

    def with_optional_pending(self):
        value = record()
        for image in value['artifacts']:
            for name in image['checks']:
                if (image['chip_family'], name) in OPTIONAL:
                    image['checks'][name]['status'] = 'pending'
        value['checks']['companion_phone_pwa']['status'] = 'pending'
        return value

    def test_split_names_exactly_the_owner_required_checks(self):
        required = qualification.required_checks(ROOT)
        everything = {('ESP8266', n) for n in qualification.COMMON_CHECKS} | \
            {('ESP32-C3', n) for n in qualification.COMMON_CHECKS | qualification.V2_CHECKS} | \
            {('release', n) for n in qualification.RELEASE_CHECKS}
        self.assertEqual(everything - {(label, n) for label, names in required.items() for n in names}, OPTIONAL)

    def test_stable_and_hardware_qualified_allow_pending_optional_checks(self):
        value = self.with_optional_pending()
        self.assertEqual(value['qualification'], 'hardware-qualified')
        optional = []
        self.assertEqual(qualification.validate(value, optional=optional), [])
        self.assertEqual(sorted(optional), sorted(f'{label}/{name}' for label, name in OPTIONAL))

    def test_stable_needs_every_required_check(self):
        for chip, name in (('ESP8266', 'rest_sse'), ('ESP8266', 'signed_http_ota'), ('ESP32-C3', 'mixed_transport_soak'),
                           ('ESP32-C3', 'physical_safety'), ('ESP32-C3', 'relay_qualification')):
            with self.subTest(check=f'{chip}/{name}'):
                value = self.with_optional_pending()
                image = next(i for i in value['artifacts'] if i['chip_family'] == chip)
                image['checks'][name]['status'] = 'pending'
                with self.assertRaisesRegex(ValueError, 'cannot claim'):
                    qualification.validate(value)
                value['qualification'] = 'partial'
                with self.assertRaisesRegex(ValueError, f'incomplete: {chip}/{name}: pending'):
                    qualification.validate(value)

    def test_failed_optional_check_is_rejected(self):
        for chip, name in sorted(OPTIONAL):
            with self.subTest(check=f'{chip}/{name}'):
                value = self.with_optional_pending()
                checks = value['checks'] if chip == 'release' else next(
                    i for i in value['artifacts'] if i['chip_family'] == chip)['checks']
                checks[name]['status'] = 'failed'
                with self.assertRaisesRegex(ValueError, 'cannot claim'):
                    qualification.validate(value)
                value['qualification'] = 'partial'
                with self.assertRaisesRegex(ValueError, 'incomplete'):
                    qualification.validate(value)
                with self.assertRaisesRegex(ValueError, 'failed checks'):
                    qualification.validate(value, release_candidate=True)

    def test_optional_checks_must_still_be_recorded(self):
        value = self.with_optional_pending()
        del value['artifacts'][1]['checks']['signed_bluetooth_ota']
        with self.assertRaisesRegex(ValueError, 'required checks missing'):
            qualification.validate(value)
        value = self.with_optional_pending()
        value['checks']['companion_phone_pwa']['summary'] = ' '
        with self.assertRaisesRegex(ValueError, 'missing summary'):
            qualification.validate(value)

    def test_split_cannot_make_physical_safety_optional(self):
        with tempfile.TemporaryDirectory() as folder:
            impact = json.loads((ROOT / qualification.IMPACT_MAP).read_text())
            impact['required_for_stable']['ESP8266'].remove('physical_safety')
            path = Path(folder) / qualification.IMPACT_MAP
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(impact))
            with self.assertRaisesRegex(ValueError, 'physical_safety must be required'):
                qualification.validate(record(), repo_root=Path(folder))
            with self.assertRaisesRegex(ValueError, 'Cannot read required checks'):
                qualification.validate(record(), repo_root=Path(folder) / 'missing')

    def test_short_soak_cannot_be_marked_passed(self):
        value = record()
        value['artifacts'][0]['checks']['mixed_transport_soak']['duration_seconds'] = 7199
        with self.assertRaisesRegex(ValueError, 'two hours'):
            qualification.validate(value, allow_pending=True)

    def test_missing_physical_check_is_not_silently_skipped(self):
        value = record()
        del value['artifacts'][0]['checks']['physical_safety']
        with self.assertRaisesRegex(ValueError, 'required checks missing'):
            qualification.validate(value)

    def test_duplicate_target_and_crossed_model_rejected(self):
        value = record()
        value['artifacts'][1] = copy.deepcopy(value['artifacts'][0])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            qualification.validate(value)
        value = record()
        value['artifacts'][0]['hardware_model'] = 'MagBound Smart Timer V2'
        with self.assertRaisesRegex(ValueError, 'Crossed'):
            qualification.validate(value)

    def test_wrong_version_or_unsafe_artifact_name_rejected(self):
        value = record()
        value['artifacts'][0]['file'] = '../image.bin'
        with self.assertRaisesRegex(ValueError, 'artifact name'):
            qualification.validate(value)

    def make_bundle(self, directory):
        value = record()
        for index, image in enumerate(value['artifacts']):
            raw = b'synthetic non-flashable fixture' + bytes([index])
            image.update(size_bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                         crc32=f'{zlib.crc32(raw) & 0xffffffff:08x}')
            (directory / image['file']).write_bytes(raw)
        build = {'firmware_version': value['firmware_version'], 'source': value['source'],
                 'artifacts': [{k: v for k, v in image.items() if k != 'checks'} for image in value['artifacts']]}
        (directory / 'BUILD.json').write_text(json.dumps(build))
        return value, build

    def test_exact_bundle_and_actual_bytes_are_verified(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            value, _ = self.make_bundle(directory)
            self.assertEqual(qualification.validate(value, bundle=directory), [])
            image = directory / value['artifacts'][0]['file']
            raw = bytearray(image.read_bytes())
            raw[0] ^= 1
            image.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
                qualification.validate(value, bundle=directory)

    def test_ci_images_compared_by_bytes_not_source_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            value, build = self.make_bundle(directory)
            build['source'] = {'repository': 'example-owner/OpenSmartTimer', 'revision': 'a' * 40}
            (directory / 'BUILD.json').write_text(json.dumps(build))
            self.assertEqual(qualification.validate(value, bundle=directory, compare_source=False), [])
            image = directory / value['artifacts'][1]['file']
            image.write_bytes(image.read_bytes() + b'!')
            with self.assertRaisesRegex(ValueError, 'size mismatch|SHA-256 mismatch'):
                qualification.validate(value, bundle=directory, compare_source=False)

    def test_new_build_and_source_cannot_reuse_old_qualification(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            value, build = self.make_bundle(directory)
            build['source'] = {'repository': 'example/project', 'revision': 'a' * 40}
            (directory / 'BUILD.json').write_text(json.dumps(build))
            with self.assertRaisesRegex(ValueError, 'source'):
                qualification.validate(value, bundle=directory)
            build['source'] = None
            build['artifacts'][0]['build_id'] = 'b' * 24
            (directory / 'BUILD.json').write_text(json.dumps(build))
            with self.assertRaisesRegex(ValueError, 'build_id'):
                qualification.validate(value, bundle=directory)


EARLIER, LATER = '1.0.0-rc.3', '1.0.0'


def versioned(version, statuses=None):
    """A complete record for `version`; `statuses` maps (chip, check) to a status."""
    value = record()
    old = value['firmware_version']
    value['firmware_version'] = version
    for image in value['artifacts']:
        image['file'] = image['file'].replace(old, version)
        for name, check in image['checks'].items():
            status = (statuses or {}).get((image['chip_family'], name))
            if status:
                check['status'] = status
                if status == 'carried':
                    check['carried_from'] = '1.0.0-rc.2'
    if statuses:
        value['qualification'] = 'partial'
    return value


def carried(version, earlier, names, chips=('ESP8266', 'ESP32-C3'), release=False):
    value = versioned(version)
    for image in value['artifacts']:
        if image['chip_family'] in chips:
            for name in names:
                if name in image['checks']:
                    image['checks'][name] = {'status': 'carried', 'carried_from': earlier,
                                             'summary': f'Carried from {earlier}.'}
    if release:
        value['checks']['companion_phone_pwa'] = {'status': 'carried', 'carried_from': earlier,
                                                 'summary': f'Carried from {earlier}.'}
    return value


CI = '''jobs:
  build:
    steps:
      - name: Set up Python
        uses: {action}@{sha} # v7
      - name: Build
        run: pip install platformio=={pio} && ./scripts/build_firmware.sh all{env}
'''


class CarryForwardTests(unittest.TestCase):
    """Carried checks resolved against a throwaway git history, never this repository's."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.repo = Path(self.folder.name)
        self.env = {**os.environ, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
                    'GIT_AUTHOR_NAME': 'example-owner', 'GIT_AUTHOR_EMAIL': 'owner@example.invalid',
                    'GIT_COMMITTER_NAME': 'example-owner', 'GIT_COMMITTER_EMAIL': 'owner@example.invalid'}
        self.git('init', '-q', '-b', 'main')
        files = {
            'platformio.ini': f'[opensmarttimer]\nfirmware_version = {EARLIER}\n',
            'relay/src/ostrelay/__init__.py': f'__version__ = "{EARLIER}"\n',
            'src/main.cpp': '// main\n',
            'src/WebApi.cpp': '// web\n',
            'src/ReleaseUpdate.cpp': f'// update; must not be normalized: "{EARLIER}"\n',
            'src/relay/RelayClient.cpp': '// relay\n',
            'src/BluetoothApplication.cpp': '// bluetooth\n',
            'docs/README.md': 'docs\n',
            'tests/host/example_test.cpp': '// test\n',
            '.github/workflows/ci.yml': CI.format(sha='a' * 40, action='actions/setup-python', pio='6.1.19', env=''),
            f'docs/qualification/{EARLIER}.json': json.dumps(versioned(EARLIER, {
                ('ESP8266', 'network_recovery'): 'pending',
                ('ESP8266', 'signed_http_ota'): 'failed',
                ('ESP8266', 'ota_recovery_vendor_rollback'): 'carried',
            })),
        }
        for name, text in files.items():
            self.write(name, text)
        for name in ('scripts/release/verify_qualification.py', 'scripts/release/qualification_impact.json'):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.repo / name)
        self.commit('rc.3')
        self.git('tag', f'v{EARLIER}')
        # The release: only the version identity moves.
        self.write('platformio.ini', f'[opensmarttimer]\nfirmware_version = {LATER}\n')
        self.write('relay/src/ostrelay/__init__.py', f'__version__ = "{LATER}"\n')
        self.commit('1.0.0')

    def tearDown(self):
        self.folder.cleanup()

    def git(self, *args):
        return subprocess.run(['git', '-c', 'commit.gpgsign=false', '-c', 'tag.gpgSign=false', *args],
                              cwd=self.repo, env=self.env, check=True, capture_output=True).stdout

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)

    def validate(self, value, **options):
        return qualification.validate(value, repo_root=self.repo, **options)

    ALL = ['rest_sse', 'signed_http_ota', 'mixed_transport_soak', 'network_recovery', 'ota_recovery_vendor_rollback',
           'bluetooth_approval_recovery', 'signed_bluetooth_ota', 'relay_qualification']
    CARRYABLE = ['rest_sse', 'mixed_transport_soak', 'bluetooth_approval_recovery', 'signed_bluetooth_ota',
                 'relay_qualification']

    def test_version_only_bump_carries_and_allows_hardware_qualification(self):
        value = carried(LATER, EARLIER, self.CARRYABLE, release=True)
        value['artifacts'][1]['checks'].update({name: {'status': 'carried', 'carried_from': EARLIER, 'summary': 'Carried.'}
                                                for name in ('signed_http_ota', 'network_recovery', 'ota_recovery_vendor_rollback')})
        for check in value['artifacts'][1]['checks']['mixed_transport_soak'], value['artifacts'][0]['checks']['mixed_transport_soak']:
            self.assertNotIn('duration_seconds', check)
        self.assertEqual(value['qualification'], 'hardware-qualified')
        report = []
        self.assertEqual(self.validate(value, carried=report), [])
        self.assertIn(f'ESP8266/rest_sse from {EARLIER}', report)
        self.assertIn(f'release/companion_phone_pwa from {EARLIER}', report)

    def test_stable_with_carried_required_and_pending_optional_checks(self):
        required = ['rest_sse', 'signed_http_ota', 'mixed_transport_soak']
        value = carried(LATER, EARLIER, required, chips=('ESP32-C3',))
        value['artifacts'][1]['checks']['relay_qualification'] = {
            'status': 'carried', 'carried_from': EARLIER, 'summary': 'Carried.'}
        for chip, name in OPTIONAL:
            checks = value['checks'] if chip == 'release' else next(
                i for i in value['artifacts'] if i['chip_family'] == chip)['checks']
            checks[name]['status'] = 'pending'
        # An optional check may also be carried, under the same rules.
        value['artifacts'][1]['checks']['bluetooth_approval_recovery'] = {
            'status': 'carried', 'carried_from': EARLIER, 'summary': 'Carried.'}
        optional, report = [], []
        self.assertEqual(self.validate(value, optional=optional, carried=report), [])
        self.assertIn('ESP32-C3/signed_bluetooth_ota', optional)
        self.assertNotIn('ESP32-C3/bluetooth_approval_recovery', optional)
        self.assertIn(f'ESP32-C3/bluetooth_approval_recovery from {EARLIER}', report)
        self.write('src/BluetoothApplication.cpp', '// changed\n')
        self.commit('bluetooth change')
        value = carried(LATER, EARLIER, ['bluetooth_approval_recovery'], chips=('ESP32-C3',))
        with self.assertRaisesRegex(ValueError, 'bluetooth_approval_recovery: cannot carry'):
            self.validate(value)

    def test_docs_and_tests_only_change_carries(self):
        self.write('docs/README.md', 'reworded\n')
        self.write('tests/host/example_test.cpp', '// more tests\n')
        self.write('tests/host/new_test.cpp', '// new\n')
        self.commit('docs')
        self.assertEqual(self.validate(carried(LATER, EARLIER, self.CARRYABLE)), [])

    def test_ci_action_sha_bump_carries_but_any_other_ci_change_blocks(self):
        base = dict(sha='a' * 40, action='actions/setup-python', pio='6.1.19', env='')
        self.write('.github/workflows/ci.yml', CI.format(**{**base, 'sha': 'b' * 40}))
        self.commit('bump action pin')
        self.assertEqual(self.validate(carried(LATER, EARLIER, ['rest_sse'])), [])
        for change in ({'pio': '6.2.0'}, {'env': '\n        env:\n          OPENSMARTTIMER_RELAY: disabled'},
                       {'action': 'example-owner/setup-python'}):
            with self.subTest(change=change):
                self.write('.github/workflows/ci.yml', CI.format(**{**base, 'sha': 'b' * 40, **change}))
                self.commit('change ci')
                for check in ('rest_sse', 'relay_qualification'):
                    with self.assertRaisesRegex(ValueError, rf'{check}: cannot carry.*ci\.yml'):
                        self.validate(carried(LATER, EARLIER, [check], chips=('ESP32-C3',)))

    def test_physical_safety_is_never_carried(self):
        value = carried(LATER, EARLIER, ['physical_safety'], chips=('ESP8266',))
        with self.assertRaisesRegex(ValueError, 'physical_safety must pass on the exact images'):
            self.validate(value, allow_pending=True)
        with self.assertRaisesRegex(ValueError, 'physical_safety must pass on the exact images'):
            qualification.validate(value, allow_pending=True, resolve_carries=False)

    def test_only_an_original_pass_can_be_carried(self):
        for name, status in (('network_recovery', 'pending'), ('signed_http_ota', 'failed'),
                             ('ota_recovery_vendor_rollback', 'carried')):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, 'no passed result'):
                self.validate(carried(LATER, EARLIER, [name], chips=('ESP8266',)))

    def test_carry_needs_an_older_tagged_version_with_a_record(self):
        for earlier, message in ((LATER, 'older version'), ('1.0.1', 'older version'), ('not-a-version', 'carried_from'),
                                 ('1.0.0-rc.2', 'git rev-parse .* failed')):
            with self.subTest(earlier=earlier), self.assertRaisesRegex(ValueError, message):
                self.validate(carried(LATER, earlier, ['rest_sse']))
        self.git('tag', 'v1.0.0-rc.1', 'HEAD~1')
        with self.assertRaisesRegex(ValueError, 'No valid qualification record for 1.0.0-rc.1'):
            self.validate(carried(LATER, '1.0.0-rc.1', ['rest_sse']))

    def test_tag_must_be_an_ancestor_of_the_source(self):
        self.git('checkout', '-q', '-b', 'other', f'v{EARLIER}~0')
        self.write('src/main.cpp', '// diverged\n')
        self.commit('diverged')
        self.git('tag', '-f', 'v1.0.0-rc.2')
        self.git('checkout', '-q', 'main')
        with self.assertRaisesRegex(ValueError, 'not an ancestor'):
            self.validate(carried(LATER, '1.0.0-rc.2', ['rest_sse']))

    def test_changed_impact_file_blocks_only_its_checks(self):
        self.write('src/relay/RelayClient.cpp', '// relay fix\n')
        self.commit('relay')
        self.assertEqual(self.validate(carried(LATER, EARLIER, ['rest_sse', 'bluetooth_approval_recovery'])), [])
        with self.assertRaisesRegex(ValueError, r'relay_qualification: cannot carry from 1\.0\.0-rc\.3; changed since v1\.0\.0-rc\.3: src/relay/RelayClient\.cpp'):
            self.validate(carried(LATER, EARLIER, ['relay_qualification'], chips=('ESP32-C3',)))
        with self.assertRaisesRegex(ValueError, 'mixed_transport_soak: cannot carry'):
            self.validate(carried(LATER, EARLIER, ['mixed_transport_soak']))

    def test_changed_global_file_blocks_every_carry(self):
        for name in ('src/main.cpp', 'framework/esp32c3/lock.json', 'scripts/build/embed_web_assets.py',
                     'boards/esp12e.json', 'default.csv', 'lib/Extra/Extra.cpp', 'include/NewHeader.h'):
            self.write(name, '// changed\n')
            self.commit(name)
            for check in self.CARRYABLE:
                with self.subTest(file=name, check=check), self.assertRaisesRegex(ValueError, re.escape(name)):
                    self.validate(carried(LATER, EARLIER, [check], chips=('ESP32-C3',)))

    def map_text(self, change=None):
        impact = json.loads((ROOT / qualification.IMPACT_MAP).read_text())
        if change:
            change(impact)
        return json.dumps(impact, indent=2)

    def tag_release(self, version, map_text):
        """Tag `version` with a passed record and the given map (None: no map)."""
        self.write(f'docs/qualification/{version}.json', json.dumps(versioned(version)))
        path = self.repo / qualification.IMPACT_MAP
        if map_text is None:
            path.unlink()
        else:
            path.write_text(map_text)
        self.commit(version)
        self.git('tag', f'v{version}')
        path.write_text(self.map_text())
        self.commit('current map')

    def test_verifier_and_map_changes_alone_do_not_block(self):
        for name in qualification.VERIFIER_FILES:
            path = self.repo / name
            path.write_bytes(path.read_bytes() + b'\n')
        self.commit('edit the verifier and its map')
        self.assertEqual(self.validate(carried(LATER, EARLIER, self.CARRYABLE)), [])

    def test_loosened_map_still_blocks_through_the_earlier_map(self):
        def loosen(impact):
            impact['checks']['rest_sse'] = ['nothing/*']
            impact['global'] = []
            impact['unmapped_firmware_is_global'] = []
            impact['version_files'] += ['src/WebApi.cpp']
        (self.repo / qualification.IMPACT_MAP).write_text(self.map_text(loosen))
        self.write('src/WebApi.cpp', '// web change\n')
        self.write('src/main.cpp', '// core change\n')
        self.commit('loosen the map and change code')
        # The earlier map's rest_sse paths, globals and normalization rules still apply.
        with self.assertRaisesRegex(ValueError, r'rest_sse: cannot carry from 1\.0\.0-rc\.3; changed since v1\.0\.0-rc\.3: src/WebApi\.cpp, src/main\.cpp$'):
            self.validate(carried(LATER, EARLIER, ['rest_sse']))

    def test_check_required_in_either_map_is_required(self):
        def stricter(impact):
            impact['required_for_stable']['ESP8266'].append('network_recovery')
        self.tag_release('1.0.0-rc.4', self.map_text(stricter))
        value = carried(LATER, '1.0.0-rc.4', ['rest_sse'])
        value['artifacts'][0]['checks']['network_recovery']['status'] = 'pending'
        with self.assertRaisesRegex(ValueError, 'cannot claim'):
            self.validate(value)
        # Without that carry only the current map applies and the check is optional.
        value = versioned(LATER)
        value['artifacts'][0]['checks']['network_recovery']['status'] = 'pending'
        optional = []
        self.assertEqual(self.validate(value, optional=optional), [])
        self.assertEqual(optional, ['ESP8266/network_recovery'])

    def test_earlier_tag_without_a_map_uses_the_current_map(self):
        self.tag_release('1.0.0-rc.4', None)
        self.assertEqual(self.validate(carried(LATER, '1.0.0-rc.4', self.CARRYABLE)), [])
        self.write('src/WebApi.cpp', '// web change\n')
        self.commit('web')
        with self.assertRaisesRegex(ValueError, r'rest_sse: cannot carry from 1\.0\.0-rc\.4.*src/WebApi\.cpp'):
            self.validate(carried(LATER, '1.0.0-rc.4', ['rest_sse']))

    def test_malformed_map_at_either_revision_fails_closed(self):
        for broken in ('{not json', json.dumps({'checks': {}})):
            with self.subTest(map=broken):
                if self.git('tag', '-l', 'v1.0.0-rc.4'):
                    self.git('tag', '-d', 'v1.0.0-rc.4')
                self.tag_release('1.0.0-rc.4', broken)
                with self.assertRaisesRegex(ValueError, r'Invalid scripts/release/qualification_impact\.json at [0-9a-f]{40}'):
                    self.validate(carried(LATER, '1.0.0-rc.4', ['rest_sse']))
                # Broken at the source revision while the working tree is fine.
                path = self.repo / qualification.IMPACT_MAP
                path.write_text(broken)
                self.commit('broken map at the source')
                path.write_text(self.map_text())
                with self.assertRaisesRegex(ValueError, r'Invalid scripts/release/qualification_impact\.json at [0-9a-f]{40}'):
                    self.validate(carried(LATER, EARLIER, ['rest_sse']))
                self.commit('fixed map')
        (self.repo / qualification.IMPACT_MAP).write_text('{not json')
        with self.assertRaisesRegex(ValueError, 'Invalid scripts/release/qualification_impact.json at the working tree'):
            self.validate(versioned(LATER))
        self.git('rm', '-q', '-f', qualification.IMPACT_MAP)
        self.commit('no map at the source')
        self.write(qualification.IMPACT_MAP, self.map_text())
        with self.assertRaisesRegex(ValueError, 'missing at the source revision'):
            self.validate(carried(LATER, EARLIER, ['rest_sse']))

    def test_added_deleted_and_unmapped_files_block(self):
        self.write('src/WebNew.cpp', '// added\n')
        self.commit('add')
        with self.assertRaisesRegex(ValueError, r'rest_sse: cannot carry.*src/WebNew\.cpp'):
            self.validate(carried(LATER, EARLIER, ['rest_sse']))
        self.git('rm', '-q', 'src/WebNew.cpp', 'src/BluetoothApplication.cpp')
        self.commit('delete')
        with self.assertRaisesRegex(ValueError, r'bluetooth_approval_recovery: cannot carry.*src/BluetoothApplication\.cpp'):
            self.validate(carried(LATER, EARLIER, ['bluetooth_approval_recovery'], chips=('ESP32-C3',)))
        self.git('mv', 'src/WebApi.cpp', 'src/Renamed.cpp')
        self.commit('rename to a file no check names')
        for check in ('rest_sse', 'relay_qualification'):
            with self.subTest(check=check), self.assertRaisesRegex(ValueError, r'src/Renamed\.cpp'):
                self.validate(carried(LATER, EARLIER, [check], chips=('ESP32-C3',)))

    def test_version_normalization_is_limited_to_version_files(self):
        self.write('src/ReleaseUpdate.cpp', f'// update; must not be normalized: "{LATER}"\n')
        self.commit('literal version in code')
        with self.assertRaisesRegex(ValueError, r'src/ReleaseUpdate\.cpp'):
            self.validate(carried(LATER, EARLIER, ['signed_http_ota'], chips=('ESP32-C3',)))
        self.write('src/ReleaseUpdate.cpp', f'// update; must not be normalized: "{EARLIER}"\n')
        self.write('platformio.ini', f'[opensmarttimer]\nfirmware_version = {LATER}\nrelay = disabled\n')
        self.commit('real change in a version file')
        with self.assertRaisesRegex(ValueError, 'platformio.ini'):
            self.validate(carried(LATER, EARLIER, ['rest_sse']))

    def test_missing_tag_and_git_failure_fail_closed(self):
        self.git('tag', '-d', f'v{EARLIER}')
        with self.assertRaisesRegex(ValueError, 'git rev-parse .* failed'):
            self.validate(carried(LATER, EARLIER, ['rest_sse']))
        self.git('tag', f'v{EARLIER}', 'HEAD~1')

        def broken(*args):
            raise ValueError('git unavailable')
        with self.assertRaisesRegex(ValueError, 'git unavailable'):
            self.validate(carried(LATER, EARLIER, ['rest_sse']), git=broken)
        with tempfile.TemporaryDirectory() as empty, self.assertRaisesRegex(ValueError, 'git .* failed'):
            (Path(empty) / 'scripts/release').mkdir(parents=True)
            shutil.copyfile(ROOT / qualification.IMPACT_MAP, Path(empty) / qualification.IMPACT_MAP)
            qualification.validate(carried(LATER, EARLIER, ['rest_sse']), repo_root=Path(empty))

    def test_recorded_source_revision_and_checkout_are_both_checked(self):
        value = carried(LATER, EARLIER, ['rest_sse'])
        value['source'] = {'repository': 'example-owner/OpenSmartTimer',
                           'revision': self.git('rev-parse', 'HEAD').decode().strip()}
        self.assertEqual(self.validate(value), [])
        self.write('src/WebApi.cpp', '// change after the recorded revision\n')
        self.commit('after the recorded source')
        with self.assertRaisesRegex(ValueError, 'src/WebApi.cpp'):
            self.validate(value)
        value['source']['revision'] = 'f' * 40
        with self.assertRaisesRegex(ValueError, 'git rev-parse .* failed'):
            self.validate(value)

    def test_prerelease_ordering(self):
        key = qualification.version_key
        self.assertLess(key('1.0.0-rc.9'), key('1.0.0-rc.10'))
        self.assertLess(key('1.0.0-rc.10'), key('1.0.0'))
        self.assertLess(key('1.0.0'), key('1.0.1-rc.1'))


if __name__ == '__main__':
    unittest.main()
