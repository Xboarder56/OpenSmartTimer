"""The firmware's embedded page is minified without changing what it says."""
from pathlib import Path
import hashlib
import inspect
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
MINIFY = runpy.run_path(str(ROOT / "scripts/build/web_minify.py"))
ASSETS = ("index.html", "styles.css", "i18n.js", "appearance.js", "updates.js", "app.js")


def minify(name, text):
    return MINIFY["minify"](name, text.encode("utf-8")).decode("utf-8")


class WebMinifyTests(unittest.TestCase):
    def test_every_asset_minifies_smaller_with_identical_literals(self):
        for name in ASSETS:
            source = (ROOT / "web" / name).read_bytes()
            result = MINIFY["minify"]("web/" + name, source)
            self.assertLess(len(result), len(source), name)
            if name.endswith(".js"):
                literals = MINIFY["js_literals"]
                self.assertEqual(literals(source.decode()), literals(result.decode()), name)

    def test_vendored_minifiers_are_the_recorded_upstream_files(self):
        # rjsmin and rcssmin 1.3.0 from github.com/ndparker, unmodified.
        expected = {
            "rjsmin.py": "fac51dffdb149d4097f30a1c756bd2e31902af77d80d15f1f77d874be93462fa",
            "rcssmin.py": "ed7ded47b3e6b1729c31d8a8ea1997f963caab614adcc2d12e2cad5165eeb936",
        }
        for name, digest in expected.items():
            data = (ROOT / "scripts/build/vendor" / name).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, name)

    def test_output_is_deterministic_and_pure_python(self):
        # A C accelerator installed in the build's Python must not be used.
        for function in (MINIFY["_jsmin"], MINIFY["_cssmin"]):
            self.assertFalse(inspect.isbuiltin(function), function)
            self.assertTrue(inspect.isfunction(function), function)
        again = runpy.run_path(str(ROOT / "scripts/build/web_minify.py"))
        for name in ASSETS:
            source = (ROOT / "web" / name).read_bytes()
            self.assertEqual(MINIFY["minify"]("web/" + name, source),
                             again["minify"]("web/" + name, source), name)

    def test_template_text_keeps_its_spaces(self):
        self.assertEqual(minify("a.js", "const s = `${ a }d  ${ b }h `;\n"),
                         "const s=`${ a }d  ${ b }h `;")

    def test_nested_template_is_refused(self):
        with self.assertRaisesRegex(ValueError, "nested template"):
            minify("a.js", "const s = `${x ? `${x}d ` : ''}`;")

    def test_regular_expressions_and_division_are_told_apart(self):
        literals = MINIFY["js_literals"]
        self.assertEqual(literals("a = b / c / d; e = /x y/g.test(f);"), ["/x y/g"])
        self.assertEqual(literals("return /[/]'/.test(s) ? 'a' : \"b\";"), ["/[/]'/", "'a'", '"b"'])

    def test_html_whitespace_sensitive_markup_is_refused(self):
        for markup in ("<pre>\n  x\n</pre>", "<textarea>\n x</textarea>", "<script>\n x()</script>",
                       "<style>\n a{}</style>", "<!--\n c -->", '<p style="white-space: pre">\n x</p>',
                       '<p title="a\n  b">x</p>'):
            with self.assertRaises(ValueError, msg=markup):
                minify("index.html", markup)
        self.assertEqual(minify("index.html", '<script src="/a.js" defer></script>\n    <p>\n  x\n</p>\n'),
                         '<script src="/a.js" defer></script>\n<p>\nx\n</p>\n')

    def test_embedded_header_matches_minified_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            class Environment(dict):
                def subst(self, value):
                    return {"$PROJECT_DIR": str(ROOT), "$BUILD_DIR": directory}[value]
                def Append(self, **_kwargs):
                    pass
                def Depends(self, _target, sources):
                    self.sources = sources
            env = Environment()
            runpy.run_path(str(ROOT / "scripts/build/embed_web_assets.py"),
                           init_globals={"env": env, "Import": lambda _name: None})
            header = (Path(directory) / "generated_web_assets.h").read_text()
        self.assertIn("web_web_app_js[] PROGMEM", header)
        for path in MINIFY["SOURCE_FILES"]:
            self.assertIn(str(ROOT / path), env.sources)


if __name__ == "__main__":
    unittest.main()
