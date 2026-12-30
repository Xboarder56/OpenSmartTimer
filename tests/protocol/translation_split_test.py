"""The translation table is split by who shows the text.

web/i18n.js is embedded in the firmware, so it holds only what the timer page
can show. Strings only the Bluetooth app and the partner page show live in
bluetooth-app/client-strings.js (copied byte for byte to relay/spa/), which
those clients load before the shared translator. This checks that every
literal each client passes to t() or writes in its HTML still has an entry
it can reach, and that the two tables never define the same key.
"""
from html.parser import HTMLParser
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
LITERAL = re.compile(r"""(['"])((?:\\.|(?!\1).)*)\1""")
ENTRY = re.compile(r"""^\s*(['"])((?:\\.|(?!\1).)*)\1\s*:""", re.M)


def table(path, start):
    text = path.read_text(encoding="utf-8")
    body = text[text.index(start):text.index("\n});" if path.name == "client-strings.js" else "\n  });")]
    keys = [m.group(2).replace("\\" + m.group(1), m.group(1)) for m in ENTRY.finditer(body)]
    assert len(keys) == len(set(keys)), f"{path.name} defines a key more than once"
    return set(keys)


def script_keys(source):
    """String literals inside t(...) calls, including both arms of a ternary."""
    keys = set()
    for call in re.finditer(r"(?<![\w.$])t\(", source):
        depth, index = 1, call.end()
        while depth and index < len(source):
            match = LITERAL.match(source, index) if source[index] in "'\"" else None
            if match:
                keys.add(match.group(2).replace("\\" + match.group(1), match.group(1)))
                index = match.end()
                continue
            depth += (source[index] == "(") - (source[index] == ")")
            index += 1
    return {k for k in keys if re.search(r"[A-Za-z]{2}", k) and not re.fullmatch(r"[a-z_0-9-]+", k)}


class Text(HTMLParser):
    """Text nodes and aria-label/placeholder values the translator binds."""
    SKIP = {"code", "script", "style", "output", "svg", "title", "pre"}
    VOID = {"meta", "link", "input", "img", "br", "hr", "source"}

    def __init__(self):
        super().__init__()
        self.stack, self.found = [], set()

    def quiet(self):
        return any(skip or literal for _, skip, literal in self.stack)

    def handle_starttag(self, tag, attrs):
        literal = any(name == "data-i18n-literal" for name, _ in attrs)
        if not literal and not self.quiet():
            self.found.update(value for name, value in attrs if name in ("aria-label", "placeholder") and value)
        if tag not in self.VOID:
            self.stack.append((tag, tag in self.SKIP, literal))

    def handle_endtag(self, tag):
        while self.stack and self.stack.pop()[0] != tag:
            pass

    def handle_data(self, data):
        text = " ".join(data.split())
        if text and not self.quiet() and re.search(r"[A-Za-z]{2}", text):
            self.found.add(text)


def html_keys(path):
    parser = Text()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser.found


timer = table(ROOT / "web/i18n.js", "simplifiedChinese = Object.freeze({")
clients = table(ROOT / "bluetooth-app/client-strings.js", "window.SmartTimerPageStrings = Object.freeze({")

assert (ROOT / "relay/spa/client-strings.js").read_bytes() == (ROOT / "bluetooth-app/client-strings.js").read_bytes()
assert not timer & clients, f"keys in both tables: {sorted(timer & clients)[:10]}"
assert len(timer) > 700 and len(clients) > 300

# Text that is not translated today: the language switch names itself, example
# host names, a locale option, and a few English-only labels. New text must
# not join this list; translate it instead.
UNTRANSLATED = {
    "EN", "Switch to Simplified Chinese", "2-digit", "control.example.com", "relay.example.com",
    "ost-relay-setup:…", "Available Wi-Fi networks", "View only", "Wi-Fi", "4M/default A/B OTA",
    "32 hexadecimal characters", "8–63 characters", "Choose a network", "Device {id}",
    "Leave blank to keep the current password", "No approved devices.", "No networks found",
    "Open Bluetooth settings", "Open app settings", "Refreshing timer status…", "STATUS UNAVAILABLE",
    "Smart Timer Bluetooth home", "The timer keeps running on its own.", "Web Bluetooth unavailable",
    "Current timer status is unconfirmed. Use the physical emergency release if needed.",
    "The Bluetooth link is connected, but current timer status is unconfirmed. Controls return after a fresh status update.",
}

# The firmware never loads client-strings.js: the timer page resolves in its own table.
pages = {
    "timer page": (["web/app.js", "web/updates.js", "web/appearance.js"], "web/index.html", timer),
    "Bluetooth app": (["bluetooth-app/app.js", "web/updates.js", "web/appearance.js"], "bluetooth-app/index.html", timer | clients),
    "partner page": (["relay/spa/app.js", "web/appearance.js"], "relay/spa/index.html", timer | clients),
}
for name, (scripts, page, known) in pages.items():
    keys = html_keys(ROOT / page)
    for script in scripts:
        keys |= script_keys((ROOT / script).read_text(encoding="utf-8"))
    assert len(keys) > 60, name
    missing = sorted(keys - known - UNTRANSLATED)
    assert not missing, f"{name} shows text with no Chinese entry it loads: {missing}"

for page, script in (("bluetooth-app/index.html", 'src="client-strings.js"'),
                     ("relay/spa/index.html", 'src="/s/assets/client-strings.js"')):
    html = (ROOT / page).read_text(encoding="utf-8")
    assert 0 <= html.index(script) < html.index("i18n.js\""), page


# A key only the Bluetooth app or the partner page uses belongs in client-strings.js,
# not in the firmware's table. "Used" means any string literal or page text, since the
# timer page also translates firmware messages and codes it receives as values.
def literals(paths):
    found = set()
    for path in paths:
        text = path.read_text(encoding="utf-8", errors="replace")
        found |= {m.group(2).replace("\\" + m.group(1), m.group(1)) for m in LITERAL.finditer(text)}
        if path.suffix == ".html":
            found |= html_keys(path)
    return found


timer_sources = [ROOT / "web/app.js", ROOT / "web/updates.js", ROOT / "web/appearance.js", ROOT / "web/index.html"]
timer_sources += [p for d in ("src", "include") for p in sorted((ROOT / d).rglob("*")) if p.suffix in (".cpp", ".h")]
other_sources = [ROOT / p for p in ("bluetooth-app/app.js", "bluetooth-app/index.html", "relay/spa/app.js", "relay/spa/index.html")]
only_other = sorted((timer & literals(other_sources)) - literals(timer_sources))
assert not only_other, f"web/i18n.js holds keys only other clients use; move them to client-strings.js: {only_other}"
