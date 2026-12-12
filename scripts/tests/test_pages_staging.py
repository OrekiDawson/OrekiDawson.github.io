"""Pre-push Pages asset contract: positive and fail-closed cases."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_pages_staging import validate_site


class PagesStagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for path in (".nojekyll", "src/main.js", "public/icon.png",
                     "modules/helper.js", "public/site.css"):
            f = self.root / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"asset")
        (self.root / "index.html").write_text(
            '<html><link rel="stylesheet" href="./public/site.css?v=1">'
            '<script src="./src/main.js" type="module"></script>'
            '<script src="https://example.org/remote.js"></script>'
            '</html>', encoding="utf-8"
        )
        (self.root / "CNAME").write_text("oreki.net\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_valid_staging_passes(self):
        self.assertEqual(validate_site(self.root), [])

    def test_assets_follow_the_first_document_base(self):
        (self.root / "boot.js").touch()
        (self.root / "index.html").write_text(
            '<base href="/game/"><base href="/">'
            '<script src="boot.js?v=1"></script>'
            '<img src="//oreki.net/public/icon.png" alt="">',
            encoding="utf-8",
        )

        self.assertEqual(validate_site(self.root), ["Missing local HTML asset: boot.js?v=1"])
        (self.root / "game").mkdir()
        (self.root / "game" / "boot.js").touch()
        self.assertEqual(validate_site(self.root), [])

    def test_external_base_cannot_redirect_a_relative_asset(self):
        (self.root / "index.html").write_text(
            '<base href="https://example.org/game/">'
            '<script src="boot.js"></script>'
            '<script src="https://example.org/explicit.js"></script>',
            encoding="utf-8",
        )

        self.assertEqual(validate_site(self.root), ["Local HTML asset resolves outside the site: boot.js"])

    def test_template_base_does_not_hide_the_document_base(self):
        (self.root / "boot.js").touch()
        (self.root / "index.html").write_text(
            '<template><template/><base href="/unused/"></template><base href="/"></template>'
            '<base href="/game/"><script src="boot.js"></script>',
            encoding="utf-8",
        )
        self.assertEqual(validate_site(self.root), ["Missing local HTML asset: boot.js"])
        (self.root / "game").mkdir()
        (self.root / "game" / "boot.js").touch()
        self.assertEqual(validate_site(self.root), [])

    def test_foreign_template_and_base_do_not_hide_the_document_base(self):
        (self.root / "boot.js").touch()
        (self.root / "game").mkdir()
        for foreign in (
            '<svg><g><template/><base href="/unused/"/></g></svg>',
            '<math><template/><base href="/unused/"/></math>',
            '<svg><foreignObject><template/><base href="/unused/"></template></foreignObject></svg>',
        ):
            with self.subTest(foreign=foreign):
                (self.root / "index.html").write_text(
                    foreign + '<base href="/game/"><script src="boot.js"></script>',
                    encoding="utf-8",
                )
                self.assertEqual(validate_site(self.root), ["Missing local HTML asset: boot.js"])
                asset = self.root / "game" / "boot.js"
                asset.touch()
                self.assertEqual(validate_site(self.root), [])
                asset.unlink()

    def test_base_schemes_ignored_by_browsers_keep_the_entry_document_base(self):
        for href in ("data:text/plain,example", "javascript:void(0)"):
            with self.subTest(href=href):
                (self.root / "index.html").write_text(
                    f'<base href="{href}"><base href="/unused/"><script src="boot.js"></script>',
                    encoding="utf-8",
                )
                self.assertEqual(validate_site(self.root), ["Missing local HTML asset: boot.js"])
                asset = self.root / "boot.js"
                asset.touch()
                self.assertEqual(validate_site(self.root), [])
                asset.unlink()

    def test_document_base_after_exiting_foreign_content(self):
        (self.root / "boot.js").touch()
        (self.root / "game").mkdir()
        for prefix in (
            '<svg><g><img src="/public/icon.png">',
            '<svg><g><p>',
            '<svg><font color="black">',
            '<svg><g></br>',
            '<math><span>',
        ):
            with self.subTest(prefix=prefix):
                (self.root / "index.html").write_text(
                    prefix + '<base href="/game/"><script src="boot.js"></script>',
                    encoding="utf-8",
                )
                self.assertEqual(validate_site(self.root), ["Missing local HTML asset: boot.js"])
                asset = self.root / "game" / "boot.js"
                asset.touch()
                self.assertEqual(validate_site(self.root), [])
                asset.unlink()

    def test_rcdata_does_not_change_the_document_base(self):
        (self.root / "boot.js").touch()
        for prefix in (
            '<textarea><svg><g><p><base href="/game/"></textarea>',
            '<title><base href="/game/"><script src="ignored.js"></script></title>',
            '<style/>a::after { content: \'<base href="/game/">\'; }</style>',
            '<svg><foreignObject><textarea/><base href="/game/"></textarea></foreignObject></svg>',
        ):
            with self.subTest(prefix=prefix):
                (self.root / "index.html").write_text(prefix + '<script src="boot.js"></script>',
                                                       encoding="utf-8")
                self.assertEqual(validate_site(self.root), [])

    def test_missing_core_script_fails(self):
        (self.root / "src/main.js").unlink()
        self.assertTrue(validate_site(self.root))

    def test_missing_linked_asset_fails(self):
        (self.root / "public/site.css").unlink()
        self.assertTrue(any("asset" in e for e in validate_site(self.root)))

    def test_wrong_custom_domain_fails(self):
        (self.root / "CNAME").write_text("example.org\n")
        self.assertTrue(any("CNAME" in e for e in validate_site(self.root)))

    def test_path_traversal_rejected(self):
        (self.root / "index.html").write_text('<img src="../../outside.png">')
        self.assertTrue(any("Unsafe" in e for e in validate_site(self.root)))

    def test_empty_nofiles_cannot_pass(self):
        (self.root / ".nojekyll").unlink()
        self.assertTrue(validate_site(self.root))


if __name__ == "__main__":
    unittest.main()
