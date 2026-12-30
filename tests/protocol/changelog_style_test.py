"""Release notes stay short enough to read in the timer's update dialog.

Applies to every CHANGELOG.md version after 1.1.0; earlier sections are
published history and are left as written. The rules are in AGENTS.md
("How release notes read").
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
FIRST_CHECKED_AFTER = (1, 1, 0)
SECTIONS = ('New', 'Improved', 'Fixed', 'Known limits')
MAX_BULLET = 200        # shown characters, link targets not counted
MAX_SENTENCES = 2
MAX_TOTAL = 2000        # shown characters for the whole version
MAX_CHANGES = 10        # bullets outside Known limits


def shown(text):
    """The text an owner reads: link labels without their targets, no markup."""
    text = re.sub(r'\[([^\]\n]+)\]\([^)\s]+\)', r'\1', text)
    return re.sub(r'[*`]', '', text)


ABBREVIATIONS = re.compile(r'\b(?:e\.g|i\.e|etc|vs)\.', re.IGNORECASE)


def sentences(text):
    return len(re.findall(r'[.!?](?=\s|$)', ABBREVIATIONS.sub('', shown(text)).strip()))


def problems(notes):
    found, order, changes, total = [], [], 0, 0
    section = None
    for number, line in enumerate(notes.splitlines(), 1):
        line = line.rstrip()
        if not line:
            continue
        heading = re.fullmatch(r'### (.+)', line)
        if heading:
            section = heading[1]
            if section not in SECTIONS:
                found.append(f'line {number}: section must be one of {", ".join(SECTIONS)}, not "{section}"')
            else:
                if order and SECTIONS.index(section) <= SECTIONS.index(order[-1]):
                    found.append(f'line {number}: "{section}" is repeated or out of order ({" → ".join(SECTIONS)})')
                order.append(section)
            continue
        if line.startswith('#'):
            found.append(f'line {number}: only "### " section headings are allowed')
            continue
        if not line.startswith('- '):
            found.append(f'line {number}: write each change as one "- " bullet on one line, '
                         'with no paragraphs, wrapped lines or nested bullets')
            continue
        if section is None:
            found.append(f'line {number}: a bullet needs a section heading above it')
        text = line[2:]
        length = len(shown(text))
        total += length
        if section in SECTIONS[:3]:
            changes += 1
        if length > MAX_BULLET:
            found.append(f'line {number}: {length} characters; keep a bullet under {MAX_BULLET} '
                         'and link the guide for details')
        if sentences(text) > MAX_SENTENCES:
            found.append(f'line {number}: {sentences(text)} sentences; use at most {MAX_SENTENCES}')
    if changes > MAX_CHANGES:
        found.append(f'{changes} changes; list the {MAX_CHANGES} owners will notice most')
    if total > MAX_TOTAL:
        found.append(f'{total} characters in all; keep a version under {MAX_TOTAL}')
    if not changes and not order:
        found.append('no release notes')
    return found


def checked_sections(changelog):
    headings = list(re.finditer(r'(?m)^## \[([^\]\n]+)\][^\n]*$', changelog))
    for index, heading in enumerate(headings):
        match = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?', heading[1])
        if not match or tuple(map(int, match.groups())) <= FIRST_CHECKED_AFTER:
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(changelog)
        yield heading[1], changelog[heading.end():end].strip()


class ChangelogStyleTest(unittest.TestCase):
    def test_new_versions_read_as_short_bullets(self):
        changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        for version, notes in checked_sections(changelog):
            with self.subTest(version=version):
                self.assertEqual(problems(notes), [], f'CHANGELOG.md [{version}]; see AGENTS.md')

    def test_a_short_entry_passes(self):
        good = ('### New\n\n'
                '- **Maximum timer length**: set the longest countdown, from 1 minute to 24 hours. '
                'Raising it needs a Reset press.\n\n'
                '### Fixed\n\n- V2: opens on time even when its page is slow to answer.\n\n'
                '### Known limits\n\n- V2 cannot join a network that offers only IPv6. '
                'Use one with IPv4 ([network guide](docs/INSTALLATION.md#network)).\n')
        self.assertEqual(problems(good), [])
        self.assertEqual(problems('### New \n\n- Works on any network, e.g. your home Wi-Fi. '
                                  'Raising it needs a Reset press.\n'), [])

    def test_novel_length_entries_fail(self):
        long_bullet = '- ' + 'word ' * 60 + '\n'
        wrapped = '- A change\n  that wraps.\n'
        prose = 'This release brings many things.\n'
        chatty = '- One. Two. Three.\n'
        for body, expected in ((long_bullet, 'characters; keep a bullet'),
                               (wrapped, 'one "- " bullet'), (prose, 'one "- " bullet'),
                               (chatty, '3 sentences')):
            with self.subTest(expected=expected):
                self.assertTrue(any(expected in p for p in problems('### New\n\n' + body)),
                                problems('### New\n\n' + body))

    def test_sections_are_fixed_and_ordered(self):
        self.assertTrue(problems('### Timer page\n\n- A change.\n'))
        self.assertTrue(problems('### Timer page\n\n- A.\n\n### Network\n\n- B.\n'))
        self.assertTrue(problems('### Fixed\n\n- A.\n\n### New\n\n- B.\n'))
        many = '### New\n\n' + ''.join(f'- Change {n}.\n' for n in range(MAX_CHANGES + 1))
        self.assertTrue(any('changes;' in p for p in problems(many)))

    def test_published_versions_are_not_checked(self):
        sample = ('## [1.2.0] - Unreleased\n\n### New\n\n- A.\n\n'
                  '## [1.1.0] - 2026-12-11\n\n### Timer page\n\n- Long history.\n')
        self.assertEqual([v for v, _ in checked_sections(sample)], ['1.2.0'])


if __name__ == '__main__':
    unittest.main()
