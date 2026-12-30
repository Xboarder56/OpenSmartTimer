#!/usr/bin/env python3
"""Static safety rules for the iOS app (design spec sections 3 and 6.2).

Modelled on scripts/checks/check_repository.py. Standard library only.

  python3 ios/Scripts/check_policy.py                    check ios/
  python3 ios/Scripts/check_policy.py --self-test        prove every rule fires
  python3 ios/Scripts/check_policy.py --negative-compile prove S1 at compile time

Every check also asks the compiler which modules each Swift file imports
(`swiftc -emit-imported-modules -parse-as-library`, Swift 6, for an iOS
device, through xcrun so DEVELOPER_DIR applies), and fails if that list
differs from the policy parser's, or if swiftc is missing or cannot parse
the file. Conditional imports therefore fail unless iOS takes their branch.

--negative-compile copies OSTAppUI to a temporary directory, builds it once
unchanged, then adds a file that calls the `package` initializer of
`TimerSnapshot` (once in the screens, once in their tests) and requires the
build to fail with the access-level diagnostic. It then adds the same call
behind `@testable import OSTCore` in the screens, and requires this policy to
refuse the file and a Release build to fail; it reports what a Debug build
does. It needs `swift` and builds for the Mac; it contacts nothing.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

IOS = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".build", "DerivedData", "xcuserdata", ".swiftpm", "build"}

# Design spec 6.2. Each module's allowed imports, and frameworks it may
# import in one named file only.
MODULES: dict[str, dict] = {
    "OSTProtocol": {
        "allow": {"Foundation", "CryptoKit"},
        # CryptoKit has no AES-CTR mode; management secrets need it
        # (docs/BLUETOOTH_MANAGEMENT.md). Recorded as a spec discrepancy.
        "confined": {"CommonCrypto": "ManagementCipher.swift"},
    },
    "OSTCore": {"allow": {"OSTProtocol", "Foundation", "Observation"}, "confined": {}},
    "OSTBluetooth": {
        # Foundation is not in the spec's row, but Data and Date live there.
        "allow": {"OSTCore", "OSTProtocol", "Foundation"},
        "confined": {"CoreBluetooth": "CoreBluetoothLink.swift"},
    },
    "OSTNetwork": {"allow": {"OSTCore", "OSTProtocol", "Foundation", "Network"}, "confined": {}},
    "OSTRelay": {"allow": {"OSTCore", "OSTProtocol", "Foundation", "CryptoKit"}, "confined": {}},
    "OSTPersistence": {
        "allow": {"OSTCore", "Foundation"},
        "confined": {"Security": "KeychainStore.swift"},
    },
    "OSTDesign": {"allow": {"SwiftUI"}, "confined": {}},
    "OSTAppUI": {
        "allow": {"OSTDesign", "OSTCore", "SwiftUI"},
        "confined": {
            "AVFoundation": "LinkScanner.swift",
            "CoreImage": "LinkCode.swift",
            "UIKit": "LinkSharing.swift",
            # ActivityKit joins in phase 9, in LiveActivityController.swift.
        },
    },
}
PACKAGE_OF = {
    "OSTProtocol": "OSTKit", "OSTCore": "OSTKit", "OSTBluetooth": "OSTKit", "OSTNetwork": "OSTKit",
    "OSTRelay": "OSTKit", "OSTPersistence": "OSTKit", "OSTDesign": "OSTAppUI", "OSTAppUI": "OSTAppUI",
}
TEST_FRAMEWORKS = {"Testing", "XCTest", "Foundation", "OSTKitFixtures"}
# Test targets: a module's tests may import what the module may, the
# module itself, and the test frameworks. OSTAppUI's tests stay on the
# OSTCore side of the boundary like the screens.
TEST_TARGETS = {
    "OSTProtocolTests": "OSTProtocol", "OSTCoreTests": "OSTCore", "OSTBluetoothTests": "OSTBluetooth",
    "OSTNetworkTests": "OSTNetwork", "OSTRelayTests": "OSTRelay", "OSTPersistenceTests": "OSTPersistence",
    "OSTAppUITests": "OSTAppUI",
}
OSTKIT_MODULES = {m for m, p in PACKAGE_OF.items() if p == "OSTKit"}

# S6: never, anywhere. ActivityKit and WidgetKit are allowed from phase 9 only.
BANNED_EVERYWHERE = {"AppIntents", "BackgroundTasks", "ActivityKit", "WidgetKit"}

# Built by concatenation so this file does not contain the literals it forbids.
CAPABILITY_PREFIX = "ost-cap" + ".v1."
CAPABILITY_ALLOWED = {
    "OSTKit/Sources/OSTProtocol/ShareLink.swift",
    "OSTKit/Tests/OSTProtocolTests/ShareLinkTests.swift",
}
S15_STRINGS = ["relay/" + "enroll", "relay/" + "forget", "ost-relay-" + "setup", "/" + "owner"]
LOGGING = re.compile(r"(?<![\w.])(print|NSLog|dump|debugPrint)\s*\(")
# Section 6.11: concurrency escape hatches.
FORBIDDEN_CONSTRUCTS = [
    (re.compile(r"DispatchQueue\.main\.async"), "DispatchQueue.main.async"),
    (re.compile(r"nonisolated\s*\(\s*unsafe\s*\)"), "nonisolated(unsafe)"),
    (re.compile(r"@preconcurrency\b"), "@preconcurrency"),
    (re.compile(r"@unchecked\s+Sendable"), "@unchecked Sendable"),
    (re.compile(r"@_exported\b"), "@_exported import (it would bypass the import table)"),
]
UNCHECKED_SENDABLE_ALLOWED = "CoreBluetoothLink.swift"
# An import declaration: attributes and access modifiers in any order and on
# any lines before `import`, at the start of a line or after `;`. Run on code
# whose comments are removed and whose string contents are blanked. Every
# `import` token in that code must be the keyword of one of these matches;
# any other is a finding, so a form this parser does not know fails closed.
IMPORT_DECL = re.compile(
    r"(?:^|;)[ \t]*"
    r"(?P<prefix>(?:(?:@[A-Za-z_]\w*(?:\([^()]*\))?|public|internal|package|fileprivate|private|open)\s+)*)"
    r"(?P<keyword>import)\s+(?:(?:typealias|struct|class|enum|protocol|let|var|func)\s+)?"
    r"(?P<module>[A-Za-z_]\w*)(?:\.[A-Za-z_]\w*)*[ \t]*(?=;|\n|$)", re.MULTILINE)
IMPORT_TOKEN = re.compile(r"(?<![\w.])import(?!\w)")
# Attributes an import may carry. `@testable` is checked by S1 below;
# `@preconcurrency` and `@_exported` are refused by FORBIDDEN_CONSTRUCTS.
# Any other (`@_spi`, `@_implementationOnly`, ...) is a finding.
IMPORT_ATTRIBUTES = {"testable", "preconcurrency", "_exported"}


@dataclass
class Import:
    module: str
    attributes: set[str]
    line: int

ALLOWED_PRODUCT_TYPES = {
    "com.apple.product-type.application",
    "com.apple.product-type.bundle.ui-testing",
    "com.apple.product-type.bundle.unit-test",
}
INFO_PLIST = "OpenSmartTimer/Info.plist"
BANNED_PLIST_KEYS = {
    "UIBackgroundModes": "S6: nothing runs in the background",
    "CFBundleURLTypes": "no URL scheme (design spec 11.5)",
    "NSSupportsLiveActivities": "Live Activities arrive in phase 9",
    "NSExceptionDomains": "no App Transport Security exception",
}


@dataclass
class Finding:
    rule: str
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: [{self.rule}] {self.message}"


STRING_START = re.compile(r'(#*)("""|")')
EXTENDED_REGEX_START = re.compile(r"(#+)/")
# Keywords after which `/` starts a regex literal rather than dividing.
REGEX_AFTER_WORDS = {"return", "case", "in", "where", "if", "guard", "while", "throw", "try", "await", "else",
                     "switch", "repeat", "yield"}
REGEX_AFTER_CHARS = set("([{,;:=!&|^~?<>+-*%\n")


class Lexer:
    """A Swift lexer just deep enough to find code: it removes comments and
    keeps or blanks string and regex literals. It follows `\\(...)`
    interpolation to its matching `)` (with strings, comments and regexes
    inside), extended delimiters (`#"..."#`, `#/.../#`), multi-line (triple-quote)
    strings and bare `/.../` regex literals. Anything it cannot close is
    reported, never skipped: a single-line string that reaches a newline,
    and an unterminated comment, string, regex or interpolation."""

    def __init__(self, source: str, blank_strings: bool) -> None:
        self.s = source
        self.n = len(source)
        self.blank = blank_strings
        self.out: list[str] = []
        self.errors: list[str] = []

    def line(self, index: int) -> int:
        return self.s.count("\n", 0, index) + 1

    def error(self, index: int, message: str) -> None:
        self.errors.append(f"line {self.line(index)}: {message}")

    def literal(self, start: int, end: int, emit: bool) -> None:
        if emit:
            text = self.s[start:end]
            self.out.append(re.sub(r"[^\n]", " ", text) if self.blank else text)

    def run(self) -> str:
        self.code(0, nested=False)
        return "".join(self.out)

    def regex_allowed(self, previous: str) -> bool:
        if not previous:
            return True
        if previous[-1] in REGEX_AFTER_CHARS:
            return True
        word = re.search(r"[A-Za-z_]\w*$", previous)
        return bool(word) and word.group(0) in REGEX_AFTER_WORDS

    def code(self, i: int, nested: bool) -> int:
        """Scans code from `i`. Nested (inside `\\(`), stops after the `)`
        that closes the interpolation and emits nothing."""
        s, n = self.s, self.n
        emit = not nested
        depth = 0
        previous = ""  # recent significant code, for the regex decision
        start = i
        while i < n:
            c = s[i]
            if s.startswith("//", i):
                end = s.find("\n", i)
                i = n if end < 0 else end
                continue
            if s.startswith("/*", i):
                i = self.comment(i, emit)
                continue
            match = STRING_START.match(s, i)
            if match:
                end = self.string(i, match.group(1), match.group(2))
                self.literal(i, end, emit)
                previous = "x"
                i = end
                continue
            match = EXTENDED_REGEX_START.match(s, i)
            if match:
                end = self.extended_regex(i, match.group(1))
                self.literal(i, end, emit)
                previous = "x"
                i = end
                continue
            if c == "/" and self.regex_allowed(previous):
                end = self.bare_regex(i)
                if end is not None:
                    self.literal(i, end, emit)
                    previous = "x"
                    i = end
                    continue
            if c == "`":
                close = s.find("`", i + 1)
                newline = s.find("\n", i + 1)
                if close >= 0 and (newline < 0 or close < newline):
                    if emit:
                        self.out.append(s[i:close + 1])
                    previous = "x"
                    i = close + 1
                    continue
            if nested:
                if c == "(":
                    depth += 1
                elif c == ")":
                    if depth == 0:
                        return i + 1
                    depth -= 1
            if emit:
                self.out.append(c)
            if c == "\n":
                previous += "\n"
            elif not c.isspace():
                previous += c
            previous = previous[-32:]
            i += 1
        if nested:
            self.error(start, "unterminated string interpolation")
        return n

    def comment(self, i: int, emit: bool) -> int:
        depth, j = 1, i + 2
        while j < self.n:
            if self.s.startswith("/*", j):
                depth += 1
                j += 2
            elif self.s.startswith("*/", j):
                depth -= 1
                j += 2
                if depth == 0:
                    return j
            else:
                if emit and self.s[j] == "\n":
                    self.out.append("\n")
                j += 1
        self.error(i, "unterminated /* comment")
        return self.n

    def string(self, i: int, hashes: str, quote: str) -> int:
        s, n = self.s, self.n
        multi = quote == '"""'
        closing = quote + hashes
        escape = "\\" + hashes
        j = i + len(hashes) + len(quote)
        while j < n:
            if s.startswith(escape, j):
                k = j + len(escape)
                if k < n and s[k] == "(":
                    j = self.code(k + 1, nested=True)
                    continue
                j = k + 1
                continue
            if s.startswith(closing, j):
                return j + len(closing)
            if not multi and s[j] == "\n":
                self.error(i, "a single-line string reaches the end of the line")
                return j
            j += 1
        self.error(i, "unterminated string literal")
        return n

    def extended_regex(self, i: int, hashes: str) -> int:
        closing = "/" + hashes
        j = i + len(hashes) + 1
        multi = self.s.startswith("\n", j)
        while j < self.n:
            if self.s[j] == "\\":
                j += 2
                continue
            if self.s.startswith(closing, j):
                return j + len(closing)
            if not multi and self.s[j] == "\n":
                break
            j += 1
        self.error(i, "unterminated regex literal")
        return j

    def bare_regex(self, i: int) -> int | None:
        """`/.../` on one line, not starting with a space; None if this `/`
        is an operator."""
        s = self.s
        if i + 1 >= self.n or s[i + 1] in " \t\n/*":
            return None
        j = i + 1
        while j < self.n and s[j] != "\n":
            if s[j] == "\\":
                j += 2
                continue
            if s[j] == "/":
                return None if s[j - 1] in " \t" else j + 1
            j += 1
        return None


def lex(source: str, blank_strings: bool = False) -> tuple[str, list[str]]:
    lexer = Lexer(source, blank_strings)
    return lexer.run(), lexer.errors


def strip_comments(source: str, blank_strings: bool = False) -> str:
    """Removes comments; with `blank_strings`, string and regex literals
    become spaces (newlines kept)."""
    return lex(source, blank_strings)[0]


# ------------------------------------------------- compiler import cross-check

# Run per file, for an iOS device, so `#if canImport(UIKit)` resolves as on a
# phone. A conditional import the parser sees but the compiler does not (or
# the reverse) is a mismatch, and therefore a finding.
COMPILER_TARGET = "arm64-apple-ios26.0"
_swiftc: list[str] | None = None
_compiled: dict[bytes, tuple[list[str] | None, str]] = {}


def swiftc_command() -> list[str] | str:
    """The swiftc command for -emit-imported-modules, or an error message.
    xcrun honours DEVELOPER_DIR."""
    global _swiftc
    if _swiftc is None:
        if shutil.which("xcrun") is None:
            return "xcrun is not available, so the compiler cannot cross-check imports"
        found = subprocess.run(["xcrun", "--sdk", "iphoneos", "--find", "swiftc"], capture_output=True, text=True)
        sdk = subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], capture_output=True, text=True)
        if found.returncode or sdk.returncode:
            return "swiftc or the iOS SDK is missing: " + (found.stderr + sdk.stderr).strip()
        # Swift 6 mode, as every target builds (bare /regex/ literals parse).
        _swiftc = [found.stdout.strip(), "-sdk", sdk.stdout.strip(), "-target", COMPILER_TARGET,
                   "-swift-version", "6", "-emit-imported-modules", "-parse-as-library"]
    return _swiftc


def compiler_imports(paths: list[Path]) -> dict[Path, tuple[list[str] | None, str]]:
    """Each file's imported modules according to swiftc, or (None, error).
    Results are cached by content, and files run in parallel."""
    command = swiftc_command()
    if isinstance(command, str):
        return {path: (None, command) for path in paths}
    contents = {path: path.read_bytes() for path in paths}
    pending = {}
    for path, data in contents.items():
        if data not in _compiled and data not in pending:
            pending[data] = path

    def run(path: Path) -> tuple[list[str] | None, str]:
        try:
            result = subprocess.run(command + [str(path)], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            return None, f"swiftc did not run: {error}"
        if result.returncode != 0:
            message = next((l for l in result.stderr.splitlines() if "error:" in l), result.stderr.strip())
            return None, "swiftc could not parse the file: " + message.split("error:", 1)[-1].strip()
        return [m.split(".")[0] for m in result.stdout.split()], ""

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        for data, outcome in zip(pending, pool.map(run, pending.values())):
            _compiled[data] = outcome
    return {path: _compiled[data] for path, data in contents.items()}


def reconcile(rel: Path, parsed: list[Import], compiled: list[str] | None, error: str,
              findings: list[Finding]) -> None:
    """Fails on any difference between the parser's and the compiler's
    modules, and applies the import tables to modules only the compiler saw."""
    where = rel.as_posix()
    if compiled is None:
        findings.append(Finding("import-parse", where, error))
        return
    ours, theirs = {d.module for d in parsed}, set(compiled)
    if ours != theirs:
        findings.append(Finding("import-parse", where, f"the compiler imports {sorted(theirs)} but the policy "
                                f"parser found {sorted(ours)}"))
        check_imports(rel, [Import(m, set(), 0) for m in sorted(theirs - ours)], findings)


def parse_imports(code: str, where: str, findings: list[Finding]) -> list[Import]:
    """Every import in `code` (comments removed, strings blanked). An `import`
    token that is not the keyword of a declaration this parser understands,
    and an import attribute it does not know, are findings."""
    imports: list[Import] = []
    keywords: set[int] = set()
    for match in IMPORT_DECL.finditer(code):
        keywords.add(match.start("keyword"))
        line = code.count("\n", 0, match.start("keyword")) + 1
        attributes = set(re.findall(r"@([A-Za-z_]\w*)", match.group("prefix")))
        for attribute in sorted(attributes - IMPORT_ATTRIBUTES):
            findings.append(Finding("import-parse", where,
                                    f"line {line}: import attribute @{attribute} is not allowed"))
        imports.append(Import(match.group("module"), attributes, line))
    for token in IMPORT_TOKEN.finditer(code):
        if token.start() not in keywords:
            line = code.count("\n", 0, token.start()) + 1
            findings.append(Finding("import-parse", where,
                                    f"line {line}: cannot classify this use of 'import'; write a plain import"))
    return imports


def walk(root: Path, suffixes: tuple[str, ...]) -> list[Path]:
    """Files under `root`. Build output (SKIP_DIRS) is skipped only directly
    under `root` and under each package root; anywhere else it is walked, and
    check_swift reports a Swift file found inside it."""
    files = []
    skip_in = {root} | {path.parent for path in root.glob("*/Package.swift")}
    for directory, dirs, names in os.walk(root):
        here = Path(directory)
        dirs[:] = sorted(d for d in dirs if not (here in skip_in and d in SKIP_DIRS))
        for name in sorted(names):
            if name.endswith(suffixes):
                files.append(Path(directory) / name)
    return files


def classify(rel: Path) -> tuple[str, str | None]:
    """('module', name), ('tests', target), ('fixtures', None), ('app', None),
    ('script', None) or ('other', None)."""
    parts = rel.parts
    if len(parts) >= 3 and parts[0] in ("OSTKit", "OSTAppUI") and parts[1] == "Sources":
        return "module", parts[2]
    if len(parts) >= 3 and parts[0] in ("OSTKit", "OSTAppUI") and parts[1] == "Tests":
        if parts[2] == "OSTKitFixtures":
            return "fixtures", None
        return "tests", parts[2]
    if parts and parts[0] == "OpenSmartTimer":
        return "app", None
    if parts and parts[0] == "Scripts":
        return "script", None
    return "other", None


def check_imports(rel: Path, declarations: list[Import], findings: list[Finding]) -> None:
    kind, name = classify(rel)
    where = rel.as_posix()
    imports = [d.module for d in declarations]
    # S1: `@testable` exposes a module's internal and package declarations in
    # a Debug build, so a screen could build a TimerSnapshot. Only a test
    # target may use it, and only on the module it tests.
    own = TEST_TARGETS.get(name or "") if kind == "tests" else None
    for declaration in declarations:
        if "testable" in declaration.attributes and declaration.module != own:
            findings.append(Finding("S1", where, f"line {declaration.line}: @testable import {declaration.module}; "
                                    "only a test target may use @testable, on its own module"))
    if kind == "other":
        findings.append(Finding("6.2", where, "Swift file outside a known package target, the app or Scripts/"))
    for module in imports:
        if module in BANNED_EVERYWHERE:
            findings.append(Finding("S6", where, f"imports {module}, which the app may not use (before phase 9)"))
    if kind == "module":
        if name not in MODULES:
            findings.append(Finding("6.2", where, f"module {name} is not in the import table"))
            return
        if PACKAGE_OF[name] != rel.parts[0]:
            findings.append(Finding("6.2", where, f"module {name} belongs in {PACKAGE_OF[name]}"))
        rules = MODULES[name]
        for module in imports:
            if module in BANNED_EVERYWHERE or module in rules["allow"] or module == name:
                continue
            confined = rules["confined"].get(module)
            if confined is None:
                findings.append(Finding("6.2", where, f"{name} may not import {module}"))
            elif rel.name != confined:
                findings.append(Finding("6.2", where, f"{name} may import {module} only in {confined}"))
    elif kind == "tests":
        module = TEST_TARGETS.get(name or "")
        if module is None:
            findings.append(Finding("6.2", where, f"test target {name} is not in the import table"))
            return
        allowed = MODULES[module]["allow"] | {module} | TEST_FRAMEWORKS
        for imported in imports:
            if imported in BANNED_EVERYWHERE or imported in allowed:
                continue
            if module != "OSTAppUI" and imported in OSTKIT_MODULES:
                continue  # OSTKit tests may use any OSTKit module.
            if module == "OSTAppUI" and imported == "OSTDesign":
                continue
            findings.append(Finding("6.2", where, f"{name} may not import {imported}"))
    elif kind == "fixtures":
        for imported in imports:
            if imported != "Foundation":
                findings.append(Finding("6.2", where, f"OSTKitFixtures may import only Foundation, not {imported}"))


def check_swift(root: Path, findings: list[Finding]) -> None:
    secitem_files: list[str] = []
    paths = walk(root, (".swift",))
    sources = [path for path in paths if path.name != "Package.swift" or path.parent.parent != root]
    compiled = compiler_imports(sources)
    for path in paths:
        rel = path.relative_to(root)
        where = rel.as_posix()
        if rel.name == "Package.swift" and len(rel.parts) == 2:
            text = path.read_text(encoding="utf-8")
            if re.search(r"\.package\s*\(\s*(name:\s*\"[^\"]*\"\s*,\s*)?url\s*:", text):
                findings.append(Finding("deps", where, "remote package dependency; the app has none"))
            continue
        hidden = [part for part in rel.parts[:-1] if part in SKIP_DIRS]
        if hidden:
            findings.append(Finding("6.2", where, f"a Swift file inside {hidden[0]}/, which the build compiles "
                                    "but build-output folders should never hold"))
        raw = path.read_text(encoding="utf-8")
        code, errors = lex(raw)
        blanked, _ = lex(raw, blank_strings=True)
        for error in errors:
            findings.append(Finding("import-parse", where, f"{error}; the policy cannot read past it"))
        kind, name = classify(rel)
        parsed = parse_imports(blanked, where, findings)
        check_imports(rel, parsed, findings)
        reconcile(rel, parsed, *compiled[path], findings)

        if "SecItem" in code:
            secitem_files.append(where)
        if CAPABILITY_PREFIX in raw and where not in CAPABILITY_ALLOWED:
            findings.append(Finding("S7", where, "a share-link capability literal outside the link parser"))
        for literal in S15_STRINGS:
            if literal in raw:
                findings.append(Finding("S15", where, f"contains {literal!r}: the app has no relay setup code"))
        if rel.parts[0] == "OSTKit":
            for match in LOGGING.finditer(code):
                findings.append(Finding("S7", where, f"{match.group(1)}( in OSTKit; log typed values only"))
        for pattern, label in FORBIDDEN_CONSTRUCTS:
            if pattern.search(code):
                if label == "@unchecked Sendable" and rel.name == UNCHECKED_SENDABLE_ALLOWED:
                    continue
                findings.append(Finding("6.11", where, f"uses {label}"))

        module = name if kind == "module" else None
        if module == "OSTCore" and re.search(r"\bURLSession\b", code):
            findings.append(Finding("S11", where, "OSTCore may not use URLSession"))
        if module == "OSTNetwork" and re.search(r"Authorization", code):
            findings.append(Finding("S8", where, "OSTNetwork sends no Authorization header"))
        if module == "OSTRelay" and re.search(r"\bURLSession\b", code) and rel.name != "RelayHTTPClient.swift":
            findings.append(Finding("6.2", where, "OSTRelay may use URLSession only in RelayHTTPClient.swift"))
        if module == "OSTRelay" and re.search(r"^\s*import\s+OSTNetwork\b", code, re.MULTILINE):
            findings.append(Finding("6.2", where, "OSTRelay may not import OSTNetwork"))

    if len(secitem_files) > 1:
        findings.append(Finding("S7", ", ".join(secitem_files), "SecItem is called from more than one file"))
    for where in secitem_files:
        if not where.endswith("OSTPersistence/KeychainStore.swift"):
            findings.append(Finding("S7", where, "SecItem outside OSTPersistence/KeychainStore.swift"))


def check_plist(root: Path, findings: list[Finding]) -> None:
    path = root / INFO_PLIST
    if not path.is_file():
        findings.append(Finding("S6", INFO_PLIST, "missing"))
        return
    try:
        plist = plistlib.loads(path.read_bytes())
    except Exception as error:  # noqa: BLE001 - any parse failure is a finding
        findings.append(Finding("S6", INFO_PLIST, f"does not parse: {error}"))
        return

    def keys(value, prefix=""):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key, f"{prefix}{key}"
                yield from keys(child, f"{prefix}{key}.")
        elif isinstance(value, list):
            for child in value:
                yield from keys(child, prefix)

    for key, dotted in keys(plist):
        if key in BANNED_PLIST_KEYS:
            findings.append(Finding("S6", INFO_PLIST, f"{dotted}: {BANNED_PLIST_KEYS[key]}"))
        if key.startswith("NSAllowsArbitraryLoads"):
            findings.append(Finding("S6", INFO_PLIST, f"{dotted}: no arbitrary loads"))
    ats = plist.get("NSAppTransportSecurity", {})
    if ats.get("NSAllowsLocalNetworking") is not True:
        findings.append(Finding("S6", INFO_PLIST, "NSAppTransportSecurity.NSAllowsLocalNetworking must be true"))
    if plist.get("NSBonjourServices") != ["_smarttimer._tcp"]:
        findings.append(Finding("S6", INFO_PLIST, "NSBonjourServices must be exactly [_smarttimer._tcp]"))
    for key in ("NSBluetoothAlwaysUsageDescription", "NSLocalNetworkUsageDescription"):
        if not plist.get(key):
            findings.append(Finding("S6", INFO_PLIST, f"{key} is required"))


def check_project(root: Path, findings: list[Finding]) -> None:
    for path in walk(root, (".pbxproj", ".xcconfig")):
        rel = path.relative_to(root).as_posix()
        if rel == "Local.xcconfig":
            continue  # The owner's ignored file; never committed.
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".xcconfig":
            text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
        for key in list(BANNED_PLIST_KEYS) + ["NSAllowsArbitraryLoads"]:
            if re.search(rf"INFOPLIST_KEY_{key}\b", text):
                findings.append(Finding("S6", rel, f"generates {key}"))
        if re.search(r"CODE_SIGN_ENTITLEMENTS[ \t]*=[ \t]*[^\s;]", text):
            findings.append(Finding("S6", rel, "the app has no entitlements beyond the defaults"))
        if re.search(r"DEVELOPMENT_TEAM[ \t]*=[ \t]*\"?[A-Z0-9]{10}\b", text):
            findings.append(Finding("11.1", rel, "a team identifier is committed; it belongs in Local.xcconfig"))
        if path.suffix == ".pbxproj":
            if "XCRemoteSwiftPackageReference" in text:
                findings.append(Finding("deps", rel, "remote package dependency; the app has none"))
            for product in re.findall(r'productType\s*=\s*"([^"]+)"', text):
                if product not in ALLOWED_PRODUCT_TYPES:
                    findings.append(Finding("S6", rel, f"target type {product}: no extension before phase 9"))
    for path in walk(root, (".entitlements",)):
        findings.append(Finding("S6", path.relative_to(root).as_posix(), "no entitlements file before phase 9"))
    for path in walk(root, ("Package.resolved",)):
        if re.search(r'"(identity|location)"\s*:', path.read_text(encoding="utf-8")):
            findings.append(Finding("deps", path.relative_to(root).as_posix(), "Package.resolved must stay empty"))


MARKDOWN_LINK = re.compile(r'\]\(([^\s)]+)(?:\s+"[^"]*")?\)')


def check_links(root: Path, findings: list[Finding]) -> None:
    """The repository's Markdown link rule (tests/protocol/repository_contract_test.py,
    test_maintained_docs_do_not_link_private_or_archived_material), applied to
    ios/ here so iOS documents do not gate the firmware checks."""
    for path in walk(root, (".md",)):
        rel = path.relative_to(root).as_posix()
        for target in MARKDOWN_LINK.findall(path.read_text(encoding="utf-8")):
            if target.startswith(("http:", "https:", "mailto:", "#")):
                continue
            target = target.split("#", 1)[0].replace("%20", " ")
            if "notes/" in target or "tmp/" in target:
                findings.append(Finding("links", rel, f"links private or scratch material: {target}"))
            elif not (path.parent / target).exists():
                findings.append(Finding("links", rel, f"missing {target}"))


def check(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    check_swift(root, findings)
    check_plist(root, findings)
    check_project(root, findings)
    check_links(root, findings)
    return findings


# ---------------------------------------------------------------- self-test

CLEAN_PLIST = {
    "NSBluetoothAlwaysUsageDescription": "x",
    "NSLocalNetworkUsageDescription": "x",
    "NSBonjourServices": ["_smarttimer._tcp"],
    "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
}

CLEAN_FILES = {
    "OSTKit/Package.swift": 'let p = Package(dependencies: [])\n',
    "OSTAppUI/Package.swift": 'let p = Package(dependencies: [.package(path: "../OSTKit")])\n',
    # Positive controls for the import parser: an access level, a statement
    # after `;`, a split line, an import kind, and `import` inside strings,
    # comments and longer identifiers.
    "OSTKit/Sources/OSTProtocol/A.swift": "internal import Foundation\nimport CryptoKit\n",
    "OSTKit/Sources/OSTProtocol/B.swift":
        'private import Foundation; import struct CryptoKit.SHA256\n'
        'let hint = "import your key; import OSTAppUI"\n'
        'let raw = #"import "SwiftUI""#\n'
        "/* import UIKit */ // import Network\n"
        "func importSettings() {}\nlet importer = 1\n"
        "#if canImport(Foundation)\n#endif\n",
    "OSTKit/Sources/OSTCore/B.swift": "public\nimport\nOSTProtocol\n",
    # Positive controls for the lexer: interpolation with nested strings and
    # parentheses, raw and multi-line strings, regex literals and division.
    "OSTAppUI/Sources/OSTAppUI/Lexer.swift": (
        'import SwiftUI\n'
        'func g(_ s: String) -> String { s }\n'
        'let a = "x \\(g("y")) \\(g("\\"")) \\((1 + 2) * 3) /* not a comment */"\n'
        'let b = #"raw \\(no) "quoted" \\#(g("z"))"#\n'
        'let c = """\n    "quoted" \\(g("""\n    inner\n    """)) // kept\n    """\n'
        'let d = ##"""\n    "#"" \\##(1)\n    """##\n'
        'let r = /a+"b/\n'
        'let m = "q".contains(/"/)\n'
        'let e = #/\\d+ "/ /#\n'
        'let f = #/\n    a"b # comment\n    /#\n'
        'func div(_ x: Int, _ y: Int, _ z: Int) -> Int { x / y / z }\n'
        'let h = 6 / 2 /* c */ / 3\n'
    ),
    "OSTKit/Sources/OSTProtocol/ManagementCipher.swift": "import CommonCrypto\n",
    "OSTKit/Sources/OSTCore/A.swift": "import Foundation\nimport OSTProtocol\nimport Observation\n",
    "OSTKit/Sources/OSTBluetooth/CoreBluetoothLink.swift":
        "import CoreBluetooth\nfinal class L: @unchecked Sendable {}\n",
    "OSTKit/Sources/OSTNetwork/A.swift": "// No Authorization header, by design.\nimport Network\n",
    "OSTKit/Sources/OSTRelay/RelayHTTPClient.swift": "import Foundation\nlet s = URLSession.shared\n",
    "OSTKit/Sources/OSTPersistence/KeychainStore.swift": "import Security\nlet f = SecItemAdd\n",
    "OSTKit/Tests/OSTKitFixtures/V.swift": "import Foundation\n",
    "OSTKit/Tests/OSTProtocolTests/T.swift": "import Testing\nimport OSTKitFixtures\n@testable import OSTProtocol\n",
    "OSTKit/Tests/OSTProtocolTests/ShareLinkTests.swift": f'let t = "{CAPABILITY_PREFIX}abc"\n',
    "OSTAppUI/Sources/OSTDesign/D.swift": "import SwiftUI\n",
    "OSTAppUI/Sources/OSTAppUI/V.swift": 'import OSTCore\nimport OSTDesign\nimport SwiftUI\nlet s = "a // b"\n',
    "OSTAppUI/Sources/OSTAppUI/LinkScanner.swift": "import AVFoundation\n",
    "OSTAppUI/Sources/OSTAppUI/LinkCode.swift": "import CoreImage.CIFilterBuiltins\n",
    "OSTAppUI/Tests/OSTAppUITests/T.swift": "import Testing\nimport OSTDesign\n@testable import OSTAppUI\n",
    "OpenSmartTimer/App.swift": "import OSTAppUI\nimport OSTBluetooth\nimport SwiftUI\n",
    "Config/Base.xcconfig": '//   DEVELOPMENT_TEAM = ABCDE12345 (an example in a comment)\nPRODUCT_BUNDLE_IDENTIFIER = com.example.opensmarttimer\nDEVELOPMENT_TEAM =\n#include? "../Local.xcconfig"\n',
    "OpenSmartTimer.xcodeproj/project.pbxproj":
        'productType = "com.apple.product-type.application";\nisa = XCLocalSwiftPackageReference;\n',
    "README.md": "[config](Config/Base.xcconfig) [app](OpenSmartTimer/App.swift#L1) [web](https://example.com) "
                 "[here](#top) [mail](mailto:a@example.com) [dir](OSTKit/Sources)\n",
}

# (name, file, content or None to delete, expected rule). Appended content
# goes at the end of an existing file, or makes a new one.
# The reviewer's round-2 probe: before the lexer followed interpolation, the
# string ended at the inner quote and `/*` hid the rest of the file.
DESYNC = """\
func g(_ s: String) -> String { s }
let desynced = "\\(g("\\""))/*"
internal import OSTProtocol
internal import AppIntents
nonisolated(unsafe) var hiddenGlobal = 0
final class Hidden: @unchecked Sendable {}
func desyncUse() -> Int { BLEControl.appKeyBytes }
// */
"""

# A fifth element, when present, must appear in the finding's message, so a
# case cannot pass on an unrelated finding of the same rule.
VIOLATIONS: list[tuple[str, ...]] = [
    ("screens import the protocol", "OSTAppUI/Sources/OSTAppUI/V.swift", "import OSTProtocol\n", "6.2"),
    ("screens import a transport", "OSTAppUI/Sources/OSTAppUI/W.swift", "@testable import OSTBluetooth\n", "6.2"),
    ("screens import Foundation networking", "OSTAppUI/Sources/OSTAppUI/W.swift", "import Network\n", "6.2"),
    ("UIKit outside LinkSharing", "OSTAppUI/Sources/OSTAppUI/W.swift", "import UIKit\n", "6.2"),
    ("AVFoundation outside LinkScanner", "OSTAppUI/Sources/OSTAppUI/V.swift", "import AVFoundation\n", "6.2"),
    ("design imports core", "OSTAppUI/Sources/OSTDesign/D.swift", "import OSTCore\n", "6.2"),
    ("protocol imports Security", "OSTKit/Sources/OSTProtocol/A.swift", "import Security\n", "6.2"),
    ("CommonCrypto outside the cipher", "OSTKit/Sources/OSTProtocol/A.swift", "import CommonCrypto\n", "6.2"),
    ("core imports CoreBluetooth", "OSTKit/Sources/OSTCore/A.swift", "import CoreBluetooth\n", "6.2"),
    ("core imports SwiftUI", "OSTKit/Sources/OSTCore/A.swift", "import SwiftUI\n", "6.2"),
    ("core uses URLSession", "OSTKit/Sources/OSTCore/A.swift", "let s = URLSession.shared\n", "S11"),
    ("CoreBluetooth outside the link", "OSTKit/Sources/OSTBluetooth/B.swift", "import CoreBluetooth\n", "6.2"),
    ("network imports Security", "OSTKit/Sources/OSTNetwork/A.swift", "import Security\n", "6.2"),
    ("network imports CryptoKit", "OSTKit/Sources/OSTNetwork/A.swift", "import CryptoKit\n", "6.2"),
    ("network sends Authorization", "OSTKit/Sources/OSTNetwork/A.swift",
     'let h = ["Authorization": "x"]\n', "S8"),
    ("relay imports the network module", "OSTKit/Sources/OSTRelay/R.swift", "import OSTNetwork\n", "6.2"),
    ("relay URLSession elsewhere", "OSTKit/Sources/OSTRelay/R.swift", "let s = URLSession.shared\n", "6.2"),
    ("Security outside the Keychain store", "OSTKit/Sources/OSTPersistence/P.swift", "import Security\n", "6.2"),
    ("SecItem in a second file", "OSTKit/Sources/OSTPersistence/P.swift", "let f = SecItemDelete\n", "S7"),
    ("print in OSTKit", "OSTKit/Sources/OSTCore/A.swift", 'func f() { print("key") }\n', "S7"),
    ("NSLog in OSTKit tests", "OSTKit/Tests/OSTProtocolTests/T.swift", 'func f() { NSLog("x") }\n', "S7"),
    ("debugPrint in OSTKit", "OSTKit/Sources/OSTCore/A.swift", "func f() { debugPrint(1) }\n", "S7"),
    ("capability literal outside the parser", "OSTKit/Sources/OSTCore/A.swift",
     f'let t = "{CAPABILITY_PREFIX}"\n', "S7"),
    ("relay setup string", "OSTAppUI/Sources/OSTAppUI/V.swift", 'let p = "/api/v1/relay/enroll"\n', "S15"),
    ("relay setup page", "OSTKit/Sources/OSTCore/A.swift", 'let p = "ost-relay-setup"\n', "S15"),
    ("relay owner path", "OpenSmartTimer/App.swift", 'let p = "https://relay.example/' + 'owner"\n', "S15"),
    ("AppIntents", "OpenSmartTimer/App.swift", "import AppIntents\n", "S6"),
    ("BackgroundTasks", "OSTKit/Sources/OSTCore/A.swift", "import BackgroundTasks\n", "S6"),
    ("ActivityKit before phase 9", "OSTAppUI/Sources/OSTAppUI/LiveActivityController.swift",
     "import ActivityKit\n", "S6"),
    ("WidgetKit", "OpenSmartTimer/App.swift", "import WidgetKit\n", "S6"),
    ("exported import", "OSTKit/Sources/OSTCore/A.swift", "@_exported import OSTProtocol\n", "6.11"),
    ("preconcurrency import", "OSTKit/Sources/OSTCore/A.swift", "@preconcurrency import Foundation\n", "6.11"),
    ("unchecked Sendable", "OSTKit/Sources/OSTCore/A.swift", "final class C: @unchecked Sendable {}\n", "6.11"),
    ("nonisolated unsafe", "OSTKit/Sources/OSTCore/A.swift", "nonisolated(unsafe) var x = 0\n", "6.11"),
    ("main queue", "OSTAppUI/Sources/OSTAppUI/V.swift", "func f() { DispatchQueue.main.async {} }\n", "6.11"),
    ("unknown module", "OSTKit/Sources/OSTExtra/E.swift", "import Foundation\n", "6.2"),
    ("app UI tests import the protocol", "OSTAppUI/Tests/OSTAppUITests/T.swift", "import OSTProtocol\n", "6.2"),
    ("fixtures import a module", "OSTKit/Tests/OSTKitFixtures/V.swift", "import OSTCore\n", "6.2"),
    ("remote package", "OSTAppUI/Package.swift",
     'let d = [.package(url: "https://example.com/x.git", from: "1.0.0")]\n', "deps"),
    ("remote package in the project", "OpenSmartTimer.xcodeproj/project.pbxproj",
     "isa = XCRemoteSwiftPackageReference;\n", "deps"),
    ("extension target", "OpenSmartTimer.xcodeproj/project.pbxproj",
     'productType = "com.apple.product-type.app-extension";\n', "S6"),
    ("entitlements file", "OpenSmartTimer/OpenSmartTimer.entitlements", "<plist/>\n", "S6"),
    ("entitlements setting", "Config/Base.xcconfig", "CODE_SIGN_ENTITLEMENTS = A.entitlements\n", "S6"),
    ("committed team", "Config/Base.xcconfig", "DEVELOPMENT_TEAM = ABCDE12345\n", "11.1"),
    ("generated background mode", "Config/Base.xcconfig", "INFOPLIST_KEY_UIBackgroundModes = audio\n", "S6"),
    ("pinned Package.resolved", "OSTAppUI/Package.resolved", '{"pins":[{"identity":"x"}]}\n', "deps"),
    # S1: @testable only in a test target, on its own module.
    ("screens use @testable OSTCore", "OSTAppUI/Sources/OSTAppUI/W.swift", "@testable import OSTCore\n", "S1",
     "@testable import OSTCore"),
    ("screens use @testable on a split line", "OSTAppUI/Sources/OSTAppUI/W.swift",
     "@testable\nimport OSTCore\n", "S1", "@testable import OSTCore"),
    ("screens use @testable with an access level", "OSTAppUI/Sources/OSTAppUI/W.swift",
     "@testable internal import OSTCore\n", "S1", "@testable import OSTCore"),
    ("screens use @testable after a statement", "OSTAppUI/Sources/OSTAppUI/V.swift",
     "let x = 1; @testable import OSTCore\n", "S1", "@testable import OSTCore"),
    ("a module uses @testable on itself", "OSTKit/Sources/OSTCore/A.swift", "@testable import OSTCore\n", "S1"),
    ("a module uses @testable on a dependency", "OSTKit/Sources/OSTCore/A.swift",
     "@testable import OSTProtocol\n", "S1"),
    ("the app uses @testable", "OpenSmartTimer/App.swift", "@testable import OSTAppUI\n", "S1"),
    ("app UI tests use @testable OSTCore", "OSTAppUI/Tests/OSTAppUITests/T.swift",
     "@testable import OSTCore\n", "S1", "@testable import OSTCore"),
    ("app UI tests use @testable OSTDesign", "OSTAppUI/Tests/OSTAppUITests/T.swift",
     "@testable import OSTDesign\n", "S1"),
    ("a test target uses @testable on a sibling", "OSTKit/Tests/OSTCoreTests/T.swift",
     "import Testing\n@testable import OSTProtocol\n", "S1"),
    ("fixtures use @testable", "OSTKit/Tests/OSTKitFixtures/V.swift", "@testable import Foundation\n", "S1"),
    # 6.2 through every import form the parser accepts.
    ("internal import in the screens", "OSTAppUI/Sources/OSTAppUI/W.swift", "internal import OSTProtocol\n",
     "6.2", "OSTProtocol"),
    ("public import in the screens", "OSTAppUI/Sources/OSTAppUI/W.swift", "public import OSTProtocol\n",
     "6.2", "OSTProtocol"),
    ("package import in the screens", "OSTAppUI/Sources/OSTAppUI/W.swift", "package import OSTProtocol\n",
     "6.2", "OSTProtocol"),
    ("fileprivate import in the screens", "OSTAppUI/Sources/OSTAppUI/W.swift",
     "fileprivate import OSTProtocol\n", "6.2", "OSTProtocol"),
    ("private import in the screens", "OSTAppUI/Sources/OSTAppUI/W.swift", "private import OSTProtocol\n",
     "6.2", "OSTProtocol"),
    ("access level on its own line", "OSTAppUI/Sources/OSTAppUI/W.swift", "internal\nimport OSTProtocol\n",
     "6.2", "OSTProtocol"),
    ("import after a statement", "OSTAppUI/Sources/OSTAppUI/V.swift", "let y = 2; import OSTProtocol\n",
     "6.2", "OSTProtocol"),
    ("two imports on a line", "OSTAppUI/Sources/OSTAppUI/W.swift", "import SwiftUI; import OSTProtocol\n",
     "6.2", "OSTProtocol"),
    ("import of a declaration", "OSTAppUI/Sources/OSTAppUI/W.swift", "import struct OSTProtocol.BLEResult\n",
     "6.2", "OSTProtocol"),
    ("exported import with an access level", "OSTAppUI/Sources/OSTAppUI/W.swift",
     "@_exported public import OSTProtocol\n", "6.2", "OSTProtocol"),
    ("internal import BackgroundTasks", "OSTKit/Sources/OSTCore/A.swift", "internal import BackgroundTasks\n",
     "S6", "BackgroundTasks"),
    ("private import in a test target", "OSTAppUI/Tests/OSTAppUITests/T.swift", "private import OSTProtocol\n",
     "6.2", "OSTProtocol"),
    # Fail closed.
    ("SPI import", "OSTAppUI/Sources/OSTAppUI/W.swift", "@_spi(Internal) import OSTCore\n", "import-parse",
     "@_spi"),
    ("implementation-only import", "OSTAppUI/Sources/OSTAppUI/W.swift", "@_implementationOnly import OSTCore\n",
     "import-parse", "@_implementationOnly"),
    ("backticked module", "OSTAppUI/Sources/OSTAppUI/W.swift", "import `OSTProtocol`\n", "import-parse"),
    ("import with trailing code", "OSTAppUI/Sources/OSTAppUI/W.swift", "import OSTCore func f() {}\n",
     "import-parse"),
    ("unknown modifier", "OSTAppUI/Sources/OSTAppUI/W.swift", "nonisolated import OSTCore\n", "import-parse"),
    ("Swift file outside a target", "Tools/X.swift", "import Foundation\n", "6.2", "outside"),
    # Build-output folder names inside a target are walked, and reported.
    ("hidden build folder", "OSTAppUI/Sources/OSTAppUI/build/Hidden.swift", "internal import OSTProtocol\n",
     "6.2", "inside build/"),
    ("hidden build folder imports", "OSTAppUI/Sources/OSTAppUI/build/Hidden.swift",
     "internal import OSTProtocol\n", "6.2", "may not import OSTProtocol"),
    ("hidden DerivedData folder", "OSTAppUI/Tests/OSTAppUITests/DerivedData/H.swift",
     "import OSTProtocol\n", "6.2", "inside DerivedData/"),
    ("hidden xcuserdata folder", "OSTKit/Sources/OSTCore/xcuserdata/H.swift", "import SwiftUI\n", "6.2",
     "inside xcuserdata/"),
    # The reviewer's lexer desync probes (round 2).
    ("desync: import after an interpolated quote", "OSTAppUI/Sources/OSTAppUI/D.swift", DESYNC, "6.2",
     "may not import OSTProtocol"),
    ("desync: AppIntents", "OSTAppUI/Sources/OSTAppUI/D.swift", DESYNC, "S6", "AppIntents"),
    ("desync: nonisolated(unsafe)", "OSTAppUI/Sources/OSTAppUI/D.swift", DESYNC, "6.11", "nonisolated"),
    ("desync: unchecked Sendable", "OSTAppUI/Sources/OSTAppUI/D.swift", DESYNC, "6.11", "unchecked"),
    ("desync: regex with a quote", "OSTAppUI/Sources/OSTAppUI/D.swift",
     'let s = ""\nlet t = s.contains(/"/); internal import OSTProtocol\n', "6.2", "OSTProtocol"),
    ("desync: same-line interpolation", "OSTAppUI/Sources/OSTAppUI/D.swift",
     'func g(_ s: String) -> String { s }\nlet u = "\\(g("\\""))"; internal import OSTProtocol\n', "6.2",
     "OSTProtocol"),
    ("single-line string reaches a newline", "OSTAppUI/Sources/OSTAppUI/D.swift", 'let v = "open\nimport SwiftUI\n',
     "import-parse", "end of the line"),
    ("unterminated block comment", "OSTAppUI/Sources/OSTAppUI/D.swift", "/* open\nimport SwiftUI\n",
     "import-parse", "unterminated"),
    ("compiler rejects the file", "OSTAppUI/Sources/OSTAppUI/D.swift", "let = = =\n", "import-parse", "swiftc"),
    ("broken Markdown link", "README.md", "[gone](Config/Missing.xcconfig)\n", "links", "Missing"),
    ("broken link in a nested document", "OSTKit/README.md", "[up](../Nope.md#x)\n", "links", "Nope"),
    ("link to scratch material", "README.md", "[spec](../tmp/ios-redesign/SPEC.md)\n", "links", "tmp/"),
    ("Swift file loose in a package", "OSTKit/Extra.swift", "import Foundation\n", "6.2", "outside"),
]

PLIST_VIOLATIONS: list[tuple[str, dict, str]] = [
    ("background modes", {"UIBackgroundModes": ["bluetooth-central"]}, "S6"),
    ("URL scheme", {"CFBundleURLTypes": [{"CFBundleURLSchemes": ["ost"]}]}, "S6"),
    ("arbitrary loads", {"NSAppTransportSecurity": {"NSAllowsLocalNetworking": True,
                                                    "NSAllowsArbitraryLoads": True}}, "S6"),
    ("arbitrary loads in web content", {"NSAppTransportSecurity": {
        "NSAllowsLocalNetworking": True, "NSAllowsArbitraryLoadsInWebContent": True}}, "S6"),
    ("ATS exception domain", {"NSAppTransportSecurity": {
        "NSAllowsLocalNetworking": True, "NSExceptionDomains": {"relay.example": {}}}}, "S6"),
    ("no local networking", {"NSAppTransportSecurity": {}}, "S6"),
    ("another Bonjour service", {"NSBonjourServices": ["_smarttimer._tcp", "_http._tcp"]}, "S6"),
    ("no Bluetooth usage text", {"NSBluetoothAlwaysUsageDescription": ""}, "S6"),
    ("Live Activities", {"NSSupportsLiveActivities": True}, "S6"),
]


def write_tree(root: Path, plist: dict) -> None:
    for rel, content in CLEAN_FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (root / INFO_PLIST).write_bytes(plistlib.dumps(plist))


def self_test() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ost-policy-") as scratch:
        base = Path(scratch)
        clean = base / "clean"
        write_tree(clean, CLEAN_PLIST)
        baseline = check(clean)
        if baseline:
            failures.append("the clean tree has findings:\n  " + "\n  ".join(map(str, baseline)))
        for index, (name, rel, content, rule, *needle) in enumerate(VIOLATIONS):
            tree = base / f"v{index}"
            write_tree(tree, CLEAN_PLIST)
            path = tree / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(content)
        # One parallel compiler pass over every tree; check() then hits the cache.
        compiler_imports([p for p in base.rglob("*.swift") if p.name != "Package.swift"])
        for index, (name, rel, content, rule, *needle) in enumerate(VIOLATIONS):
            found = check(base / f"v{index}")
            if not any(f.rule == rule and all(n in f.message for n in needle) for f in found):
                failures.append(f"{name}: rule {rule} did not fire" + (f" mentioning {needle[0]!r}" if needle else "")
                                + "".join(f"\n    got {f}" for f in found))
        for index, (name, change, rule) in enumerate(PLIST_VIOLATIONS):
            tree = base / f"p{index}"
            write_tree(tree, {**CLEAN_PLIST, **change})
            if not any(f.rule == rule for f in check(tree)):
                failures.append(f"Info.plist {name}: rule {rule} did not fire")
        # The compiler cross-check: a module the parser missed is a mismatch,
        # and the import tables apply to it.
        found: list[Finding] = []
        reconcile(Path("OSTAppUI/Sources/OSTAppUI/V.swift"), [Import("SwiftUI", set(), 1)],
                  ["SwiftUI", "OSTProtocol"], "", found)
        if not (any(f.rule == "import-parse" and "OSTProtocol" in f.message for f in found)
                and any(f.rule == "6.2" and "OSTProtocol" in f.message for f in found)):
            failures.append("a module only the compiler saw was not reported: " + "; ".join(map(str, found)))
        found = []
        reconcile(Path("OSTAppUI/Sources/OSTAppUI/V.swift"), [], None, "swiftc is missing", found)
        if not any(f.rule == "import-parse" and "missing" in f.message for f in found):
            failures.append("a missing compiler was not reported")
        global _swiftc
        saved, saved_cache = _swiftc, dict(_compiled)
        _swiftc = ["/nonexistent/swiftc"]
        _compiled.clear()
        try:
            outcome = compiler_imports([base / "clean" / "OSTKit/Sources/OSTCore/A.swift"])
        finally:
            _swiftc = saved
            _compiled.clear()
            _compiled.update(saved_cache)
        if any(modules is not None for modules, _ in outcome.values()):
            failures.append("a swiftc that does not run was not reported")

        tree = base / "no-plist"
        write_tree(tree, CLEAN_PLIST)
        (tree / INFO_PLIST).unlink()
        if not check(tree):
            failures.append("a missing Info.plist did not fire")
    total = len(VIOLATIONS) + len(PLIST_VIOLATIONS) + 5
    if failures:
        print("check_policy self-test FAILED:\n  " + "\n  ".join(failures))
        return 1
    print(f"check_policy self-test: {total} cases, every rule fired and the clean tree passed")
    return 0


# ------------------------------------------------------- negative compile (S1)

S1_SOURCE = """\
import OSTCore

// Deliberate S1 violation written by check_policy.py --negative-compile.
// The identity is a parameter, so the only inaccessible call is the
// package initializer of TimerSnapshot itself.
func fabricatedOpen(identity: SessionIdentity) -> TimerSnapshot {
    TimerSnapshot(state: .open, remaining: .zero, sessionDuration: .zero, controlsLocked: false,
                  emergencyActive: false, pauseAllowed: true, controlLockAllowed: true,
                  lastReleaseReason: nil, maximum: .seconds(86_400), identity: identity,
                  receivedAt: ContinuousClock.now)
}
"""
# The same call behind @testable, which a Debug build compiles with
# -enable-testing. The policy refuses the file; a Release build cannot.
S1_TESTABLE_SOURCE = S1_SOURCE.replace("import OSTCore\n", "@testable import OSTCore\n", 1)
S1_TESTABLE_PATH = "OSTAppUI/Sources/OSTAppUI/S1Violation.swift"
# Swift 6.4 with explicit module builds reports the missing testable module as
# "unable to resolve Swift module dependency to a compatible module".
S1_RELEASE_DIAGNOSTIC = re.compile(r"module 'OSTCore' was not compiled for testing"
                                   r"|unable to resolve Swift module dependency to a compatible module: 'OSTCore'"
                                   r"|inaccessible due to 'package' protection level")
S1_DIAGNOSTIC = re.compile(r"'TimerSnapshot'[^\n]*inaccessible due to 'package' protection level"
                           r"|initializer is inaccessible due to 'package' protection level")


def swift_build(package: Path, scratch: Path, tests: bool, release: bool = False) -> subprocess.CompletedProcess:
    command = ["swift", "build", "--package-path", str(package), "--scratch-path", str(scratch)]
    if tests:
        command.append("--build-tests")
    if release:
        command += ["-c", "release"]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def build_output(result: subprocess.CompletedProcess) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", result.stdout + result.stderr)


def first_error(output: str, pattern: re.Pattern | None = None) -> str:
    for line in output.splitlines():
        if "error:" in line and (pattern is None or pattern.search(line)):
            return line.split("error:", 1)[-1].strip()
    return "(no error line)"


def testable_probe(base: Path, package: Path, build: Path) -> list[str]:
    """`@testable import OSTCore` in the screens. Debug compiles it when the
    dependency is built for testing, so this is enforced twice: by the policy
    on every build, and by the compiler in Release. Both must refuse it."""
    failures = []
    release_scratch = base / ".build" / "release"
    control = swift_build(package, release_scratch, tests=False, release=True)
    if control.returncode != 0:
        return ["@testable probe: the unmodified OSTAppUI copy does not build in Release:\n"
                + build_output(control)[-3000:]]
    violation = base / S1_TESTABLE_PATH
    violation.write_text(S1_TESTABLE_SOURCE, encoding="utf-8")
    try:
        findings: list[Finding] = []
        check_swift(base, findings)
        refused = [f for f in findings if f.path == S1_TESTABLE_PATH and f.rule == "S1"]
        if refused:
            print(f"S1 @testable probe, policy: refused: {refused[0]}")
        else:
            failures.append("@testable probe: the policy did not refuse @testable import OSTCore in the screens")

        debug = swift_build(package, build, tests=False)
        output = build_output(debug)
        if debug.returncode == 0:
            print("S1 @testable probe, Debug build: compiled (testing is enabled in Debug); the policy refusal "
                  "above is what stops it")
        else:
            print(f"S1 @testable probe, Debug build: failed: {first_error(output)}")

        release = swift_build(package, release_scratch, tests=False, release=True)
        output = build_output(release)
        if release.returncode == 0:
            failures.append("@testable probe: a Release build compiled @testable import OSTCore")
        elif not S1_RELEASE_DIAGNOSTIC.search(output):
            errors = [line for line in output.splitlines() if "error:" in line]
            failures.append("@testable probe: the Release build failed for another reason:\n    "
                            + "\n    ".join(errors[:20] or [output[-3000:]]))
        else:
            print(f"S1 @testable probe, Release build: refused: {first_error(output, S1_RELEASE_DIAGNOSTIC)}")
    finally:
        violation.unlink()
    return failures


def negative_compile() -> int:
    if shutil.which("swift") is None:
        print("check_policy --negative-compile: swift is not available")
        return 1
    with tempfile.TemporaryDirectory(prefix="ost-s1-") as scratch:
        base = Path(scratch)
        package = base / "OSTAppUI"
        shutil.copytree(IOS / "OSTAppUI", package, ignore=shutil.ignore_patterns(*SKIP_DIRS))
        manifest = package / "Package.swift"
        text = manifest.read_text(encoding="utf-8")
        relative = '.package(path: "../OSTKit")'
        if relative not in text:
            print("check_policy --negative-compile: OSTAppUI/Package.swift no longer depends on ../OSTKit")
            return 1
        manifest.write_text(text.replace(relative, f'.package(path: "{IOS / "OSTKit"}")'), encoding="utf-8")
        build = base / ".build"

        control = swift_build(package, build, tests=True)
        if control.returncode != 0:
            print("check_policy --negative-compile: the unmodified OSTAppUI copy does not build")
            print(control.stdout[-4000:], control.stderr[-4000:])
            return 1

        failures = []
        for target in ("Sources/OSTAppUI", "Tests/OSTAppUITests"):
            violation = package / target / "S1Violation.swift"
            violation.write_text(S1_SOURCE, encoding="utf-8")
            result = swift_build(package, build, tests=True)
            violation.unlink()
            output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout + result.stderr)
            if result.returncode == 0:
                failures.append(f"{target}: calling TimerSnapshot's package initializer compiled")
            elif not S1_DIAGNOSTIC.search(output):
                failures.append(f"{target}: the build failed, but not with the 'package' access diagnostic:\n"
                                + output[-3000:])
            else:
                line = next(l for l in output.splitlines() if S1_DIAGNOSTIC.search(l))
                print(f"S1 {target}: refused as required: {line.split('error:', 1)[-1].strip()}")
        failures += testable_probe(base, package, build)
    if failures:
        print("check_policy --negative-compile FAILED:\n  " + "\n  ".join(failures))
        return 1
    print("check_policy --negative-compile: OSTAppUI builds, and cannot create a TimerSnapshot "
          "(with @testable: refused by the policy and by a Release build)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--self-test", action="store_true", help="prove that every rule fires")
    parser.add_argument("--negative-compile", action="store_true", help="prove S1 with a failing build")
    parser.add_argument("--root", type=Path, default=IOS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.negative_compile:
        return negative_compile()
    findings = check(args.root.resolve())
    if findings:
        print(f"check_policy: {len(findings)} finding(s)")
        for finding in findings:
            print(f"  {finding}")
        return 1
    print(f"check_policy: {args.root.name}/ follows the module, plist and Markdown link rules")
    return 0


if __name__ == "__main__":
    sys.exit(main())
