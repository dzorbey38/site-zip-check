import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile
from site_zip_check import check_archive

class CheckerTests(unittest.TestCase):
    def make_zip(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "site.zip"
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            for name, content in files:
                archive.writestr(name, content)
        return path

    def test_wrapped_folders_relative_and_root_links(self):
        archive = self.make_zip([
            ("site/index.html", '<a href="/menu/?l=tr#tatli">menu</a><img src="/img/me%20nu.webp">'),
            ("site/menu/index.html", '<a href="../index.html">home</a><h2 id="tatli">Tatlı</h2>'),
            ("site/img/me nu.webp", b"image")])
        self.assertEqual(check_archive(archive), (2, []))

    def test_missing_asset_page_anchor_and_case(self):
        archive = self.make_zip([
            ("index.html", '<img src="Logo.webp"><a href="a.html#x">a</a><a href="k.html">none</a>'),
            ("logo.webp", b"image"), ("a.html", '<p id="y">body</p>')])
        _, found = check_archive(archive)
        self.assertEqual({(x.kind, x.reference) for x in found}, {
            ("missing-target", "Logo.webp"), ("missing-anchor", "a.html#x"), ("missing-target", "k.html")})

    def test_schemes_and_legacy_anchors(self):
        archive = self.make_zip([("index.html", '''
            <a href="mailto:user@example.test">mail</a><a href="//example.test/x">remote</a>
            <a name="legacy"></a><a href="#legacy">same</a><a href="#:~:text=Example">text</a>
            <img src="data:image/gif;base64,AA"><a href="https://example.test">remote</a>''')])
        self.assertEqual(check_archive(archive), (1, []))

    def test_srcset_poster_and_reference_leaving_root(self):
        archive = self.make_zip([("index.html", '''
            <img srcset="ok.webp 1x, missing.webp 2x">
            <video poster="cover.webp"></video><a href="../other.html">outside</a>'''), ("ok.webp", b"")])
        self.assertEqual({(x.kind, x.reference) for x in check_archive(archive)[1]}, {
            ("missing-target", "missing.webp"), ("missing-target", "cover.webp"),
            ("invalid-reference", "../other.html")})

    def test_local_and_external_base(self):
        archive = self.make_zip([
            ("index.html", '<base href="/assets/"><img src="logo.webp">'),
            ("assets/logo.webp", b""), ("remote.html", '<base href="https://example.test/"><a href="elsewhere">remote</a>')])
        self.assertEqual(check_archive(archive), (2, []))

    def test_custom_root(self):
        archive = self.make_zip([("docs/page.html", '<img src="/ok.webp">'), ("docs/ok.webp", b"")])
        self.assertEqual(check_archive(archive, "docs"), (1, []))

    def test_nonportable_and_no_html(self):
        invalid = self.make_zip([("../outside.html", "x")])
        with self.assertRaisesRegex(ValueError, "non-portable"):
            check_archive(invalid)
        empty = self.make_zip([("readme.txt", "no HTML")])
        with self.assertRaisesRegex(ValueError, "no HTML"):
            check_archive(empty)

    def test_cli_exit_codes_and_json(self):
        program = Path(__file__).with_name("site_zip_check.py")
        def run(path):
            return subprocess.run([sys.executable, str(program), "--json", str(path)],
                                  capture_output=True, text=True, check=False)
        valid = run(self.make_zip([("index.html", "<h1>Example</h1>")]))
        self.assertEqual(valid.returncode, 0)
        self.assertEqual(json.loads(valid.stdout), {"pages_checked": 1, "findings": []})
        invalid = run(self.make_zip([("index.html", '<img src="/missing.webp">')]))
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(json.loads(invalid.stdout)["findings"][0]["kind"], "missing-target")
        error = run("does-not-exist.zip")
        self.assertEqual(error.returncode, 2)
        self.assertIn("error", json.loads(error.stdout))

if __name__ == "__main__":
    unittest.main()
