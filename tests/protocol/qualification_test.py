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
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[2]
VERSION = re.search(r'(?m)^firmware_version\s*=\s*(\S+)$', (ROOT / 'platformio.ini').read_text())[1]
spec = importlib.util.spec_from_file_location('qualification', ROOT / 'scripts/release/verify_qualification.py')
qualification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualification)


LIVE_RECORD = ROOT / 'docs/qualification' / f'{VERSION}.json'
EXAMPLE_SOURCE = {'repository': 'example-owner/OpenSmartTimer', 'revision': 'a' * 40}


def record():
    """A complete synthetic record for the configured version.

    Only the shape comes from the live record (models, image names and check
    names); statuses, summaries, image identity and source are fixed here, so
    the tests do not depend on what the bench recorded.
    """
    live = json.loads(LIVE_RECORD.read_text())

    def passed(names):
        return {name: {'status': 'passed', 'summary': 'Example result.'} for name in names}

    artifacts = []
    for index, image in enumerate(live['artifacts']):
        checks = passed(image['checks'])
        checks['mixed_transport_soak']['duration_seconds'] = 7200
        artifacts.append({'hardware_model': image['hardware_model'], 'chip_family': image['chip_family'],
                          'file': image['file'], 'build_id': f'{index:024x}', 'size_bytes': 1,
                          'crc32': f'{index:08x}', 'sha256': f'{index:064x}', 'checks': checks})
    return {'schema': 1, 'firmware_version': VERSION, 'recorded_utc': '2026-01-01T00:00:00Z',
            'qualification': 'hardware-qualified', 'source': dict(EXAMPLE_SOURCE),
            'artifacts': artifacts, 'checks': passed(live['checks'])}


# The owner's split: these may stay pending in a stable release.
OPTIONAL = {('ESP8266', 'network_recovery'), ('ESP8266', 'ota_recovery_vendor_rollback'),
            ('ESP32-C3', 'network_recovery'), ('ESP32-C3', 'ota_recovery_vendor_rollback'),
            ('ESP32-C3', 'bluetooth_approval_recovery'), ('ESP32-C3', 'signed_bluetooth_ota'),
            ('release', 'companion_phone_pwa')}


class QualificationTests(unittest.TestCase):
    def test_live_record_is_valid(self):
        # The committed record itself: strict once it claims hardware qualification.
        # Carries are resolved by the release gate, which has the full history.
        live = json.loads(LIVE_RECORD.read_text())
        if live['qualification'] == 'partial':
            qualification.validate(live, allow_pending=True, resolve_carries=False)
        else:
            self.assertEqual(qualification.validate(live, resolve_carries=False), [])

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

    def test_map_refuses_invalid_version_specs(self):
        impact = json.loads((ROOT / qualification.IMPACT_MAP).read_text())
        good = {'prefix': 'firmware_version = ', 'suffix': '', 'count': 1}
        self.assertEqual(qualification.parse_map(json.dumps(impact), 'test')['version_files']['platformio.ini'], good)
        for spec in ({'pattern': '^firmware_version = {version}$', 'count': 1},
                     {'prefix': 'firmware_version = ', 'count': 1},
                     {**good, 'prefix': ''}, {**good, 'prefix': '  '}, {**good, 'prefix': 'a\nb'},
                     {**good, 'suffix': '\r'}, {**good, 'suffix': None},
                     {**good, 'count': 0}, {**good, 'count': '1'}, {**good, 'count': True},
                     {**good, 'extra': 1}, 'firmware_version = '):
            with self.subTest(spec=spec), self.assertRaisesRegex(ValueError, 'version_files/platformio.ini'):
                impact['version_files']['platformio.ini'] = spec
                qualification.parse_map(json.dumps(impact), 'test')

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
            build['source'] = value['source']
            build['artifacts'][0]['build_id'] = 'b' * 24
            (directory / 'BUILD.json').write_text(json.dumps(build))
            with self.assertRaisesRegex(ValueError, 'build_id'):
                qualification.validate(value, bundle=directory)


EARLIER, LATER = '1.0.0-rc.3', '1.0.0'


def versioned(version, statuses=None):
    """A complete record for `version`; `statuses` maps (chip, check) to a status."""
    value = record()
    value['source'] = None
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


CI = """jobs:
  build:
    steps:
      - name: Set up Python
        uses: {action}@{sha} # v7
      - name: Build
        run: pip install platformio=={pio} && ./scripts/build_firmware.sh all{env}
"""

PAGES = """jobs:
  deploy:
    steps:
      - uses: actions/setup-python@{sha} # v7
      - run: ./scripts/release/{run}.sh
"""

# Version identity files exactly as the repository writes them.
VERSION_FILES = {
    'platformio.ini': '[opensmarttimer]\nfirmware_version = {v}\n[env:v1]\nlib_deps = example/Lib@{dep}\n',
    'relay/pyproject.toml': '[project]\nversion = "{v}"\ndependencies = ["authlib=={dep}"]\n',
    'relay/src/ostrelay/__init__.py': '__version__ = "{v}"\n',
    'relay/docker-compose.yml': 'services:\n  relay:\n    image: ostrelay:{v}\n',
}
V2 = ('ESP32-C3',)
# Every check that can carry in the fixture (V2 has every kind; physical_safety never carries).
V2_CARRYABLE = ['rest_sse', 'signed_http_ota', 'mixed_transport_soak', 'network_recovery',
                'ota_recovery_vendor_rollback', 'bluetooth_approval_recovery', 'signed_bluetooth_ota',
                'relay_qualification']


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
            'src/main.cpp': '// main\n',
            'src/WebApi.cpp': '// web\n',
            'src/BluetoothApplication.cpp': '// bluetooth\n',
            'src/relay/RelayClient.cpp': '// relay\n',
            'include/Hardware.h': '// pins\n',
            'web/app.js': 'console.log("page");\n',
            'bluetooth-app/app.js': 'console.log("app");\n',
            'pages/index.html': '<!doctype html>\n',
            'relay/src/ostrelay/server.py': '# relay server\n',
            'relay/tests/test_server.py': '# relay test\n',
            'scripts/release/update_feed.py': '# feed\n',
            '.github/workflows/pages.yml': PAGES.format(sha='a' * 40, run='stage'),
            '.github/workflows/release.yml': PAGES.format(sha='a' * 40, run='sign'),
            '.github/workflows/other.yml': f'steps:\n  - uses: actions/cache@{"c" * 40} # v6\n',
            'docs/README.md': 'docs\n',
            'tests/host/example_test.cpp': '// test\n',
            'tools/preview.py': '# preview\n',
            '.github/workflows/ci.yml': CI.format(sha='a' * 40, action='actions/setup-python', pio='6.1.19', env=''),
            f'docs/qualification/{EARLIER}.json': json.dumps(versioned(EARLIER, {
                ('ESP8266', 'network_recovery'): 'pending',
                ('ESP8266', 'signed_http_ota'): 'failed',
                ('ESP8266', 'ota_recovery_vendor_rollback'): 'carried',
            })),
        }
        for name, text in files.items():
            self.write(name, text)
        self.write_versions(EARLIER)
        for name in qualification.VERIFIER_FILES:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.repo / name)
        self.commit('rc.3')
        self.git('tag', f'v{EARLIER}')
        # The release: only the version identity moves.
        self.write_versions(LATER)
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

    def write_versions(self, version, dep='1.0.0'):
        for name, text in VERSION_FILES.items():
            self.write(name, text.format(v=version, dep=dep))

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-q', '--allow-empty', '-m', message)

    def head(self):
        return self.git('rev-parse', 'HEAD').decode().strip()

    def validate(self, value, **options):
        # Every record after 1.0.0-rc.3 names its source; default to the checkout.
        if value.get('source') is None and value['firmware_version'] not in qualification.UNSOURCED_RECORDS:
            value['source'] = {'repository': 'example-owner/OpenSmartTimer', 'revision': self.head()}
        return qualification.validate(value, repo_root=self.repo, **options)

    def assert_blocks(self, path, checks, version=LATER, earlier=EARLIER):
        for check in checks:
            with self.subTest(path=path, check=check), \
                    self.assertRaisesRegex(ValueError, rf'{check}: cannot carry from .*{re.escape(path)}'):
                self.validate(carried(version, earlier, [check], chips=V2, release=check == 'companion_phone_pwa'))

    def assert_carries(self, checks, version=LATER, earlier=EARLIER):
        for check in checks:
            with self.subTest(check=check):
                self.assertEqual(self.validate(carried(version, earlier, [check], chips=V2,
                                                       release=check == 'companion_phone_pwa')), [])

    def map_text(self, change=None):
        impact = json.loads((ROOT / qualification.IMPACT_MAP).read_text())
        if change:
            change(impact)
        return json.dumps(impact, indent=2)

    def edit_map(self, change):
        (self.repo / qualification.IMPACT_MAP).write_text(self.map_text(change))

    def tag_release(self, version, map_text, source=None):
        """Tag `version` with a passed record and the given map (None: no map).

        Without an explicit source, the images are built from the commit just
        before the record, which already has the given map.
        """
        path = self.repo / qualification.IMPACT_MAP
        if map_text is None:
            path.unlink()
        else:
            path.write_text(map_text)
        if source is None:
            self.commit(f'{version} source')
            source = {'repository': 'example-owner/OpenSmartTimer', 'revision': self.head()}
        value = versioned(version)
        value['source'] = source
        self.write(f'docs/qualification/{version}.json', json.dumps(value))
        self.commit(version)
        self.git('tag', f'v{version}')
        path.write_text(self.map_text())
        self.commit('current map')

    # Accepted carries

    def test_version_only_bump_carries_and_allows_hardware_qualification(self):
        value = carried(LATER, EARLIER, ['rest_sse', 'mixed_transport_soak'], chips=('ESP8266',), release=True)
        value['artifacts'][1]['checks'].update({name: {'status': 'carried', 'carried_from': EARLIER, 'summary': 'Carried.'}
                                                for name in V2_CARRYABLE})
        for image in value['artifacts']:
            self.assertNotIn('duration_seconds', image['checks']['mixed_transport_soak'])
        self.assertEqual(value['qualification'], 'hardware-qualified')
        report, warnings = [], []
        self.assertEqual(self.validate(value, carried=report, warnings=warnings), [])
        self.assertIn(f'ESP8266/rest_sse from {EARLIER}', report)
        self.assertIn(f'release/companion_phone_pwa from {EARLIER}', report)
        self.assertEqual(len(warnings), 1)
        self.assertIn(f'the {EARLIER} record has no source revision', warnings[0])

    def test_exempt_changes_carry(self):
        for name in ('docs/README.md', 'tests/host/example_test.cpp', 'tests/host/new_test.cpp', 'tools/preview.py',
                     'relay/tests/test_server.py', 'CONTRIBUTING.md', 'framework/esp32c3/dependencies.lock',
                     'scripts/release/verify_qualification.py',
                     'scripts/release/qualification_impact.json'):
            path = self.repo / name
            self.write(name, (path.read_text() if path.exists() else '') + '\n')
        self.commit('non-inputs')
        self.assert_carries(V2_CARRYABLE + ['companion_phone_pwa'])

    def test_ios_app_changes_carry(self):
        # The native iOS app is built and released apart from the firmware.
        for name in ('ios/OpenSmartTimer/App.swift', 'ios/OpenSmartTimer.xcodeproj/project.pbxproj',
                     'ios/OpenSmartTimerTests/FrameTests.swift', '.github/workflows/ios.yml'):
            self.write(name, '// changed\n')
        self.commit('ios app')
        self.assert_carries(V2_CARRYABLE + ['companion_phone_pwa'])
        for name in ('ios/OpenSmartTimer/App.swift', '.github/workflows/ios.yml'):
            self.assertEqual(qualification.blocked_by(json.loads((ROOT / qualification.IMPACT_MAP).read_text()),
                                                      name), set())

    def test_stable_with_carried_required_and_pending_optional_checks(self):
        value = carried(LATER, EARLIER, ['rest_sse', 'signed_http_ota', 'mixed_transport_soak', 'relay_qualification',
                                         'bluetooth_approval_recovery'], chips=V2)
        value['artifacts'][0]['checks']['network_recovery']['status'] = 'pending'
        for name in ('network_recovery', 'ota_recovery_vendor_rollback', 'signed_bluetooth_ota'):
            value['artifacts'][1]['checks'][name]['status'] = 'pending'
        value['checks']['companion_phone_pwa']['status'] = 'pending'
        optional, report = [], []
        self.assertEqual(self.validate(value, optional=optional, carried=report), [])
        self.assertIn('ESP32-C3/signed_bluetooth_ota', optional)
        self.assertNotIn('ESP32-C3/bluetooth_approval_recovery', optional)
        self.assertIn(f'ESP32-C3/bluetooth_approval_recovery from {EARLIER}', report)

    # Firmware is all or nothing (H1, H2)

    def test_any_firmware_change_blocks_every_check(self):
        for name in ('src/main.cpp', 'src/WebApi.cpp', 'src/BluetoothApplication.cpp', 'src/relay/RelayClient.cpp',
                     'include/Hardware.h', 'web/app.js', 'framework/esp32c3/lock.json', 'scripts/build/embed.py',
                     'scripts/framework/install.py', 'boards/esp12e.json', 'default.csv', 'lib/Extra/Extra.cpp'):
            with self.subTest(file=name):
                self.write(name, '// changed\n')
                self.commit(name)
                self.assert_blocks(name, V2_CARRYABLE + ['companion_phone_pwa'])
                self.git('reset', '-q', '--hard', 'HEAD~1')

    def test_web_and_bluetooth_change_blocks_relay(self):
        # Review repro D: a page and a Bluetooth change reach the relay check too.
        self.write('web/app.js', 'console.log("changed");\n')
        self.write('src/BluetoothApplication.cpp', '// changed\n')
        self.commit('web and bluetooth')
        self.assert_blocks('src/BluetoothApplication.cpp', ['relay_qualification', 'rest_sse'])

    def test_new_firmware_files_block_whatever_the_map_says(self):
        # Review repros A2-A4: a new file, a prefix-named new file and a map that
        # names or broadens around them still block through the earlier map.
        cases = [
            ('src/Scheduler.cpp', lambda impact: impact['exempt'].append('src/Scheduler.cpp')),
            ('include/Scheduler.h', lambda impact: impact['scoped'].append(
                {'paths': ['src/*', 'include/*'], 'checks': ['companion_phone_pwa']})),
            ('src/WebRelayOwner.cpp', None),
        ]
        for name, change in cases:
            with self.subTest(file=name):
                self.write(name, '// new\n')
                if change:
                    self.edit_map(lambda impact: (impact['global'].remove('src/*'), impact['global'].remove('include/*'),
                                                  change(impact)))
                self.commit(name)
                self.assert_blocks(name, ['rest_sse', 'relay_qualification', 'mixed_transport_soak'])
                self.git('reset', '-q', '--hard', 'HEAD~1')

    def test_unknown_paths_block_everything(self):
        # Review repro H3: an unforeseen path is not silently exempt.
        for name in ('.gitattributes', '.gitmodules', 'Makefile', 'requirements-build.txt', 'framework/other/x'):
            with self.subTest(file=name):
                self.write(name, '* text eol=crlf\n')
                self.commit(name)
                self.assert_blocks(name, V2_CARRYABLE + ['companion_phone_pwa'])
                self.git('reset', '-q', '--hard', 'HEAD~1')

    # Scoped rules

    def test_scoped_paths_block_only_their_checks(self):
        ota = ['signed_http_ota', 'ota_recovery_vendor_rollback', 'signed_bluetooth_ota']
        cases = {
            'relay/src/ostrelay/server.py': ['relay_qualification', 'mixed_transport_soak'],
            '.dockerignore': ['relay_qualification', 'mixed_transport_soak'],
            'relay/README.md': ['relay_qualification', 'mixed_transport_soak'],
            'bluetooth-app/app.js': ['bluetooth_approval_recovery', 'signed_bluetooth_ota', 'companion_phone_pwa',
                                     'mixed_transport_soak'],
            'pages/index.html': ['companion_phone_pwa'] + ota,
            '.github/workflows/pages.yml': ['companion_phone_pwa'] + ota,
            'scripts/release/update_feed.py': ota,
            '.github/workflows/release.yml': ota,
            'requirements-dev.txt': ota + ['companion_phone_pwa'],
        }
        everything = V2_CARRYABLE + ['companion_phone_pwa']
        for name, blocked in cases.items():
            with self.subTest(file=name):
                self.write(name, '# changed\n')
                self.commit(name)
                self.assert_blocks(name, blocked)
                self.assert_carries([check for check in everything if check not in blocked])
                self.git('reset', '-q', '--hard', 'HEAD~1')

    def test_ci_action_sha_bump_carries_but_any_other_ci_change_blocks(self):
        base = dict(sha='a' * 40, action='actions/setup-python', pio='6.1.19', env='')
        self.write('.github/workflows/ci.yml', CI.format(**{**base, 'sha': 'b' * 40}))
        self.commit('bump action pin')
        self.assert_carries(V2_CARRYABLE)
        for change in ({'pio': '6.2.0'}, {'env': '\n        env:\n          OPENSMARTTIMER_RELAY: disabled'},
                       {'action': 'example-owner/setup-python'}, {'sha': 'b' * 40 + ' --ignore-version-check'}):
            with self.subTest(change=change):
                self.write('.github/workflows/ci.yml', CI.format(**{**base, 'sha': 'b' * 40, **change}))
                self.commit('change ci')
                self.assert_blocks('.github/workflows/ci.yml', ['rest_sse', 'relay_qualification'])
                self.git('reset', '-q', '--hard', 'HEAD~1')

    def test_pages_and_release_workflow_sha_bumps_carry_but_other_edits_block(self):
        ota = ['signed_http_ota', 'ota_recovery_vendor_rollback', 'signed_bluetooth_ota']
        for name, run, blocked in (('.github/workflows/pages.yml', 'stage', ota + ['companion_phone_pwa']),
                                   ('.github/workflows/release.yml', 'sign', ota)):
            with self.subTest(file=name):
                self.write(name, PAGES.format(sha='b' * 40, run=run))
                self.commit('bump action pin')
                self.assert_carries(blocked)
                self.write(name, PAGES.format(sha='b' * 40, run=run + '-changed'))
                self.commit('change the workflow')
                self.assert_blocks(name, blocked)
                self.assert_carries(['rest_sse', 'relay_qualification'])
                self.git('reset', '-q', '--hard', 'HEAD~2')

    # Version normalization (M1, M2)

    def test_version_line_is_the_only_normalized_difference(self):
        # Review repro M1: 1.0.0 -> 1.0.1 with dependency pins that also read 1.0.0 -> 1.0.1.
        self.tag_release(LATER, self.map_text())
        self.write_versions('1.0.1', dep='1.0.0')
        self.commit('1.0.1, pins unchanged')
        self.assert_carries(['rest_sse', 'relay_qualification'], version='1.0.1', earlier=LATER)
        self.write_versions('1.0.1', dep='1.0.1')
        self.commit('1.0.1 with dependency pins bumped')
        for name, checks in (('platformio.ini', ['rest_sse', 'relay_qualification']),
                             ('relay/pyproject.toml', ['relay_qualification'])):
            for check in checks:
                with self.subTest(file=name, check=check), \
                        self.assertRaisesRegex(ValueError, rf'{check}: cannot carry.*{re.escape(name)}'):
                    self.validate(carried('1.0.1', LATER, [check], chips=V2))

    def test_version_line_must_appear_exactly_as_expected(self):
        self.write('relay/src/ostrelay/__init__.py', f'__version__ = "{LATER}"\n__version__ = "{LATER}"\n')
        self.commit('duplicated version line')
        self.assert_blocks('relay/src/ostrelay/__init__.py', ['relay_qualification'])

    def test_repeated_version_line_fails_the_count_on_both_sides(self):
        # The line appears twice before and after: the normalized bytes match,
        # so only the count can refuse it.
        self.write('relay/src/ostrelay/__init__.py', f'__version__ = "{EARLIER}"\n' * 2)
        self.commit('duplicated at the earlier release')
        self.git('tag', '-f', f'v{EARLIER}')
        self.write('relay/src/ostrelay/__init__.py', f'__version__ = "{LATER}"\n' * 2)
        self.commit('duplicated at the source')
        self.assert_blocks('relay/src/ostrelay/__init__.py', ['relay_qualification'])

    def test_version_line_must_be_a_whole_line(self):
        # The same text before the version on both sides is still not the line the map names.
        self.write('relay/src/ostrelay/__init__.py', f'    __version__ = "{EARLIER}"\n')
        self.commit('indented at the earlier release')
        self.git('tag', '-f', f'v{EARLIER}')
        self.write('relay/src/ostrelay/__init__.py', f'    __version__ = "{LATER}"\n')
        self.commit('indented at the source')
        self.assert_blocks('relay/src/ostrelay/__init__.py', ['relay_qualification'])

    def test_version_text_in_the_map_is_literal(self):
        # Review V1: a regular expression in the map is matched as text, not as a pattern.
        self.write_versions('1.0.1')
        self.tag_release('1.0.1', None)
        def loose(impact):
            impact['version_files']['platformio.ini'] = {'prefix': '(?s:.*)firmware_version = ', 'suffix': '(?s:.*)',
                                                         'count': 1}
        self.edit_map(loose)
        self.write_versions('1.0.2', dep='1.0.1')
        self.commit('1.0.2 with a dependency change, map loosened')
        self.assert_blocks('platformio.ini', ['rest_sse'], version='1.0.2', earlier='1.0.1')

    def test_source_map_cannot_add_its_own_normalizations(self):
        # Review M2: exemptions apply only where every map grants them.
        def versions(impact):
            impact['version_files']['src/main.cpp'] = {'prefix': '// version ', 'suffix': '', 'count': 1}
        self.write('src/main.cpp', f'// version {EARLIER}\n')
        self.commit('versioned source')
        self.git('tag', '-f', f'v{EARLIER}')
        self.write('src/main.cpp', f'// version {LATER}\n')
        self.edit_map(versions)
        self.commit('version-only change, map widened')
        self.assert_blocks('src/main.cpp', ['rest_sse'])
        self.git('reset', '-q', '--hard', 'HEAD~1')
        self.write('.github/workflows/other.yml', f'steps:\n  - uses: actions/cache@{"d" * 40} # v6\n')
        self.edit_map(lambda impact: impact['action_pins'].append('.github/workflows/other.yml'))
        self.commit('action-pin change, map widened')
        self.assert_blocks('.github/workflows/other.yml', ['rest_sse'])

    # Links (M3)

    def test_gitlinks_and_symlinks_reject_carries(self):
        self.git('update-index', '--add', '--cacheinfo', f'160000,{self.head()},vendor/lib')
        self.git('commit', '-q', '-m', 'gitlink')
        with self.assertRaisesRegex(ValueError, 'vendor/lib is a gitlink'):
            self.validate(carried(LATER, EARLIER, ['rest_sse'], chips=V2))
        self.git('reset', '-q', '--hard', 'HEAD~1')
        os.symlink('main.cpp', self.repo / 'src/alias.cpp')
        self.commit('symlink')
        with self.assertRaisesRegex(ValueError, 'src/alias.cpp is a symlink'):
            self.validate(carried(LATER, EARLIER, ['rest_sse'], chips=V2))
        self.git('reset', '-q', '--hard', 'HEAD~1')
        os.symlink('README.md', self.repo / 'docs/alias.md')
        self.commit('symlink in documentation')
        self.assert_carries(['rest_sse'])

    # Provenance (P1, P2)

    def test_earlier_source_revision_is_the_baseline(self):
        source = self.head()
        self.write('src/main.cpp', '// changed after the 1.0.1 images were built\n')
        self.commit('late change before the tag')
        self.tag_release('1.0.1', self.map_text(),
                         {'repository': 'example-owner/OpenSmartTimer', 'revision': source})
        self.write_versions('1.0.2')
        self.commit('1.0.2')
        warnings = []
        with self.assertRaisesRegex(ValueError, r'rest_sse: cannot carry from 1\.0\.1.*src/main\.cpp'):
            self.validate(carried('1.0.2', '1.0.1', ['rest_sse'], chips=V2), warnings=warnings)

    def test_earlier_source_revision_must_lead_to_the_tag(self):
        self.git('checkout', '-q', '-b', 'side', f'v{EARLIER}')
        self.write('docs/README.md', 'side\n')
        self.commit('side')
        side = self.head()
        self.git('checkout', '-q', 'main')
        self.tag_release('1.0.1', self.map_text(), {'repository': 'example-owner/OpenSmartTimer', 'revision': side})
        with self.assertRaisesRegex(ValueError, 'source revision is not an ancestor of v1.0.1'):
            self.validate(carried('1.0.2', '1.0.1', ['rest_sse'], chips=V2))

    def test_a_committed_failed_result_cannot_later_be_carried(self):
        failed = versioned(LATER, {('ESP32-C3', 'rest_sse'): 'failed'})
        self.write(f'docs/qualification/{LATER}.json', json.dumps(failed))
        self.commit('record a failure')
        self.write(f'docs/qualification/{LATER}.json', json.dumps(carried(LATER, EARLIER, ['rest_sse'], chips=V2)))
        self.commit('replace it with a carry')
        with self.assertRaisesRegex(ValueError, 'ESP32-C3/rest_sse: a record for 1.0.0-rc.3 or later was committed with this check failed'):
            self.validate(carried(LATER, EARLIER, ['rest_sse'], chips=V2))
        self.assert_carries(['relay_qualification'])
        self.write(f'docs/qualification/{LATER}.json', '{broken')
        self.commit('unreadable record')
        with self.assertRaisesRegex(ValueError, 'Cannot read docs/qualification/1.0.0.json'):
            self.validate(carried(LATER, EARLIER, ['relay_qualification'], chips=V2))

    def test_failed_results_are_searched_from_each_earlier_tag(self):
        failed = versioned(LATER, {('ESP32-C3', 'relay_qualification'): 'failed'})
        self.write(f'docs/qualification/{LATER}.json', json.dumps(failed))
        self.commit('record a failure')
        self.write_versions('1.0.0-rc.4')
        self.tag_release('1.0.0-rc.4', self.map_text())
        self.write_versions(LATER)
        self.commit('1.0.0 again')
        # The failure lies between rc.3 and rc.4: a carry from rc.4 alone does
        # not see it, but one from rc.3 must, even if rc.4 is resolved first.
        self.assert_carries(['relay_qualification'], earlier='1.0.0-rc.4')
        value = carried(LATER, '1.0.0-rc.4', ['rest_sse'], chips=V2)
        value['artifacts'][1]['checks']['relay_qualification'] = {
            'status': 'carried', 'carried_from': EARLIER, 'summary': 'Carried.'}
        with self.assertRaisesRegex(ValueError, 'relay_qualification: a record for 1.0.0-rc.3 or later was committed with this check failed'):
            self.validate(value)

    def assert_failure_blocks(self, check='relay_qualification'):
        with self.assertRaisesRegex(ValueError, f'{check}: a record for {re.escape(EARLIER)} or later was committed'):
            self.validate(carried(LATER, EARLIER, [check], chips=V2))
        self.assert_carries(['rest_sse'])

    def test_earlier_record_amended_to_failed_after_its_tag_blocks(self):
        # Review F5: rc.3's own record later marks the check failed.
        self.write(f'docs/qualification/{EARLIER}.json',
                   json.dumps(versioned(EARLIER, {('ESP32-C3', 'relay_qualification'): 'failed'})))
        self.commit('rc.3: relay found failing')
        self.assert_failure_blocks()

    def test_failure_in_an_untagged_intermediate_record_blocks(self):
        # Review F6: an untagged rc.4 bench run failed the check.
        self.write('docs/qualification/1.0.0-rc.4.json',
                   json.dumps(versioned('1.0.0-rc.4', {('ESP32-C3', 'relay_qualification'): 'failed'})))
        self.commit('rc.4 bench: relay failed')
        self.assert_failure_blocks()
        # Records older than the one carried from do not count.
        self.git('reset', '-q', '--hard', 'HEAD~1')
        self.write('docs/qualification/1.0.0-rc.2.json',
                   json.dumps(versioned('1.0.0-rc.2', {('ESP32-C3', 'relay_qualification'): 'failed'})))
        self.commit('rc.2 record')
        self.assert_carries(['relay_qualification'])

    def test_failure_on_a_side_branch_reverted_before_merge_blocks(self):
        # Review F7: the merged tree never shows the failure; only the side branch does.
        self.write(f'docs/qualification/{LATER}.json', json.dumps(versioned(LATER)))
        self.commit('1.0.0 record')
        self.git('checkout', '-q', '-b', 'bench')
        self.write(f'docs/qualification/{LATER}.json',
                   json.dumps(versioned(LATER, {('ESP32-C3', 'relay_qualification'): 'failed'})))
        self.commit('failed')
        self.write(f'docs/qualification/{LATER}.json', json.dumps(versioned(LATER)))
        self.commit('back')
        self.git('checkout', '-q', 'main')
        self.write('docs/README.md', 'other\n')
        self.commit('other')
        self.git('merge', '-q', '--no-ff', '-m', 'merge', 'bench')
        self.assert_failure_blocks()

    def test_failure_introduced_by_a_merge_blocks(self):
        # Neither parent has the failure; only the merge commit's own content does.
        self.write(f'docs/qualification/{LATER}.json', json.dumps(versioned(LATER)))
        self.commit('1.0.0 record')
        self.git('checkout', '-q', '-b', 'bench')
        self.write('docs/README.md', 'bench\n')
        self.commit('bench notes')
        self.git('checkout', '-q', 'main')
        self.write('tools/preview.py', '# other\n')
        self.commit('other')
        self.git('merge', '-q', '--no-ff', '--no-commit', 'bench')
        self.write(f'docs/qualification/{LATER}.json',
                   json.dumps(versioned(LATER, {('ESP32-C3', 'relay_qualification'): 'failed'})))
        self.commit('merge')
        self.assert_failure_blocks()

    def test_record_without_source_is_refused_after_rc3(self):
        value = versioned(LATER)
        with self.assertRaisesRegex(ValueError, 'Missing source provenance'):
            qualification.validate(value, repo_root=self.repo)
        # A pending draft may lack a source until CI builds its images, but not once published.
        draft = versioned(LATER, {('ESP8266', 'rest_sse'): 'pending'})
        self.assertEqual(qualification.validate(draft, allow_pending=True, repo_root=self.repo), ['ESP8266/rest_sse: pending'])
        for options in ({}, {'release_candidate': True}, {'allow_pending': True, 'release_candidate': True}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'Missing source provenance'):
                qualification.validate(draft, repo_root=self.repo, **options)
        # A record without a source cannot be carried from, even as a draft at its tag.
        self.write('docs/qualification/1.0.1.json', json.dumps(versioned('1.0.1')))
        self.commit('1.0.1 without a source')
        self.git('tag', 'v1.0.1')
        with self.assertRaisesRegex(ValueError, 'Missing source provenance in the 1.0.1 record'):
            self.validate(carried('1.0.2', '1.0.1', ['rest_sse'], chips=V2))
        self.assertEqual(qualification.validate(versioned(EARLIER), repo_root=self.repo), [])

    def test_recorded_source_revision_and_checkout_are_both_checked(self):
        value = carried(LATER, EARLIER, ['relay_qualification'], chips=V2)
        value['source'] = {'repository': 'example-owner/OpenSmartTimer', 'revision': self.head()}
        self.assertEqual(self.validate(value), [])
        self.write('relay/src/ostrelay/server.py', '# change after the recorded revision\n')
        self.commit('after the recorded source')
        with self.assertRaisesRegex(ValueError, 'relay/src/ostrelay/server.py'):
            self.validate(value)
        value['source']['revision'] = 'f' * 40
        with self.assertRaisesRegex(ValueError, 'git rev-parse .* failed'):
            self.validate(value)

    # Which results can carry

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
        self.git('checkout', '-q', '-b', 'other', f'v{EARLIER}')
        self.write('docs/README.md', 'diverged\n')
        self.commit('diverged')
        self.git('tag', 'v1.0.0-rc.2')
        self.git('checkout', '-q', 'main')
        with self.assertRaisesRegex(ValueError, 'not an ancestor'):
            self.validate(carried(LATER, '1.0.0-rc.2', ['rest_sse']))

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
            value = carried(LATER, EARLIER, ['rest_sse'])
            value['source'] = {'repository': 'example-owner/OpenSmartTimer', 'revision': self.head()}
            qualification.validate(value, repo_root=Path(empty))

    # The map across releases

    def test_loosened_map_still_blocks_through_the_earlier_map(self):
        def loosen(impact):
            impact['global'] = []
            impact['scoped'] = []
            impact['exempt'] = ['*']
        self.edit_map(loosen)
        self.write('src/WebApi.cpp', '// web change\n')
        self.write('relay/src/ostrelay/server.py', '# relay change\n')
        self.commit('loosen the map and change code')
        self.assert_blocks('src/WebApi.cpp', ['rest_sse', 'relay_qualification'])

    def test_stricter_source_map_also_blocks(self):
        self.edit_map(lambda impact: impact['global'].insert(0, 'docs/build-input.txt'))
        self.write('docs/build-input.txt', 'now read by the build\n')
        self.commit('a documentation path becomes an input')
        self.assert_blocks('docs/build-input.txt', ['rest_sse', 'relay_qualification'])

    def test_check_required_in_either_map_is_required(self):
        def stricter(impact):
            impact['required_for_stable']['ESP8266'].append('network_recovery')
        self.tag_release('1.0.0-rc.4', self.map_text(stricter))
        value = carried(LATER, '1.0.0-rc.4', ['relay_qualification'], chips=V2)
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
        self.assert_carries(V2_CARRYABLE, earlier='1.0.0-rc.4')
        self.write('src/WebApi.cpp', '// web change\n')
        self.commit('web')
        self.assert_blocks('src/WebApi.cpp', ['rest_sse'], earlier='1.0.0-rc.4')

    def test_malformed_map_at_either_revision_fails_closed(self):
        invalid = r'Invalid scripts/release/qualification_impact\.json at [0-9a-f]{40}'
        for broken in ('{not json', json.dumps({'checks': {}}),
                       self.map_text(lambda impact: impact['scoped'].append({'paths': ['x/*'], 'checks': ['unknown']}))):
            with self.subTest(map=broken[:20]):
                if self.git('tag', '-l', 'v1.0.0-rc.4'):
                    self.git('tag', '-d', 'v1.0.0-rc.4')
                self.tag_release('1.0.0-rc.4', broken)
                with self.assertRaisesRegex(ValueError, invalid):
                    self.validate(carried(LATER, '1.0.0-rc.4', ['rest_sse']))
                # Broken at the source revision while the working tree is fine.
                path = self.repo / qualification.IMPACT_MAP
                path.write_text(broken)
                self.commit('broken map at the source')
                path.write_text(self.map_text())
                with self.assertRaisesRegex(ValueError, invalid):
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

    def test_prerelease_ordering(self):
        key = qualification.version_key
        self.assertLess(key('1.0.0-rc.9'), key('1.0.0-rc.10'))
        self.assertLess(key('1.0.0-rc.10'), key('1.0.0'))
        self.assertLess(key('1.0.0'), key('1.0.1-rc.1'))


class CommandLineTests(unittest.TestCase):
    def test_non_object_record_reports_a_verification_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'record.json'
            path.write_text('[]')
            result = subprocess.run([sys.executable, str(ROOT / 'scripts/release/verify_qualification.py'),
                                     '--record', str(path), '--allow-pending'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Qualification verification failed', result.stderr)
        self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__':
    unittest.main()
