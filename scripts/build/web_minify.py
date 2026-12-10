"""Shrink the device page's assets before they are compressed into firmware.

Only the copy embedded in the timer is minified; web/ stays readable and
relay/spa/ keeps its byte-identical copies. The transforms remove whitespace and
comments and never rename anything, so the four scripts keep sharing their
top-level names and every string (including i18n keys) is untouched.

rjsmin and rcssmin 1.3.0 are vendored unmodified under vendor/ (Apache-2.0,
notices in third-party/notices/). They are loaded by path and forced onto their
pure-Python implementation, so an installed copy or C accelerator cannot change
the embedded bytes.
"""

import re
from pathlib import Path
from runpy import run_path

_VENDOR = Path(__file__).resolve().parent / "vendor"
_jsmin = run_path(str(_VENDOR / "rjsmin.py"))["_make_jsmin"](python_only=True)
_cssmin = run_path(str(_VENDOR / "rcssmin.py"))["_make_cssmin"](python_only=True)

# Inputs that change the minified bytes; the build identity hashes them.
SOURCE_FILES = (
    "scripts/build/web_minify.py",
    "scripts/build/vendor/rjsmin.py",
    "scripts/build/vendor/rcssmin.py",
)

# Elements whose text keeps its whitespace. The page has none today; refuse to
# collapse rather than silently change one added later.
_PRESERVING = re.compile(
    rb"<(pre|textarea|style)\b|<script\b(?![^>]*\bsrc=)|<!--|white-space", re.IGNORECASE)
_INDENTED_LINE_BREAK = re.compile(rb"[ \t]*\n\s*")


def _html(data: bytes) -> bytes:
    if _PRESERVING.search(data):
        raise ValueError("index.html has whitespace-sensitive markup; extend web_minify.py first")
    # A whitespace run renders as one space wherever it collapses, so replacing
    # a run that contains a line break with a single line break is invisible.
    # Attribute values keep their spaces: multi-line attribute values are refused.
    if re.search(rb'="[^"]*\n[^"]*"', data):
        raise ValueError("index.html has a multi-line attribute value; extend web_minify.py first")
    return _INDENTED_LINE_BREAK.sub(b"\n", data)


_REGEX_AFTER_WORDS = {
    "return", "typeof", "instanceof", "in", "of", "new", "delete", "void",
    "throw", "case", "do", "else", "yield", "await",
}
_WORD = re.compile(r"[A-Za-z0-9_$\u0080-￿.]+")


def js_literals(text: str) -> list:
    """Raw text of every string, template chunk and regex literal, in order.

    rjsmin keeps literals byte for byte except inside a template nested in
    another template's ${...}. This lexer refuses nested templates and lets the
    build compare literals before and after minifying.
    """
    out = []
    template_depths = []  # one brace depth per template whose ${...} is open
    previous = None  # last significant token, to tell a regex from division
    i, n = 0, len(text)

    def read_template_chunk(start):
        j = start
        while j < n:
            c = text[j]
            if c == "\\":
                j += 2
                continue
            if c == "`":
                out.append(text[start:j])
                return j + 1, False
            if c == "$" and text.startswith("${", j):
                out.append(text[start:j])
                return j + 2, True
            j += 1
        raise ValueError("unterminated template literal")

    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise ValueError("unterminated comment")
            i = end + 2
        elif c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise ValueError("unterminated string literal")
            out.append(text[i:j + 1])
            i, previous = j + 1, "literal"
        elif c == "`":
            if template_depths:
                raise ValueError("nested template literal: move the inner template to a variable")
            i, opened = read_template_chunk(i + 1)
            if opened:
                template_depths.append(0)
                previous = "{"
            else:
                previous = "literal"
        elif c == "/" and (previous is None or previous in _REGEX_AFTER_WORDS or
                           (len(previous) == 1 and previous in "(,=:[!&|?{};+-*%<>~^")):
            j, in_class = i + 1, False
            while j < n and (in_class or text[j] != "/"):
                if text[j] == "\\":
                    j += 1
                elif text[j] == "[":
                    in_class = True
                elif text[j] == "]":
                    in_class = False
                elif text[j] == "\n":
                    raise ValueError("unterminated regular expression")
                j += 1
            j += 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            out.append(text[i:j])
            i, previous = j, "literal"
        elif c == "{":
            if template_depths:
                template_depths[-1] += 1
            i, previous = i + 1, c
        elif c == "}":
            if template_depths and template_depths[-1] == 0:
                template_depths.pop()
                i, opened = read_template_chunk(i + 1)
                if opened:
                    template_depths.append(0)
                    previous = "{"
                else:
                    previous = "literal"
                continue
            if template_depths:
                template_depths[-1] -= 1
            i, previous = i + 1, c
        else:
            word = _WORD.match(text, i)
            if word:
                previous = word.group() if word.group() in _REGEX_AFTER_WORDS else "word"
                i = word.end()
            else:
                previous = "word" if c in ")]" else c
                i += 1
    if template_depths:
        raise ValueError("unterminated template expression")
    return out


def minify(relative_path: str, data: bytes) -> bytes:
    """Return the bytes to embed for one web/ asset."""
    if relative_path.endswith(".js"):
        source = data.decode("utf-8")
        result = _jsmin(source)
        before, after = js_literals(source), js_literals(result)
        if before != after:
            changed = next((a, b) for a, b in zip(before + [None], after + [None]) if a != b)
            raise ValueError(f"minifying {relative_path} changed a literal: {changed!r}")
        return result.encode("utf-8")
    if relative_path.endswith(".css"):
        return _cssmin(data.decode("utf-8")).encode("utf-8")
    if relative_path.endswith(".html"):
        return _html(data)
    raise ValueError(f"no minifier for {relative_path}")
