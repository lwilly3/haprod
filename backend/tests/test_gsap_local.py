"""GSAP lu sur le disque pendant un rendu : la copie gardée, les pages réécrites puis remises, le repli sur Internet."""
import hashlib
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.modules.animations import gsap

FAKE = b"/* gsap de test */"
PAGE = '<!doctype html><html><head>\n<script src="%s"></script>\n</head><body></body></html>\n'


class GsapLocalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "rendu"
        (self.directory / "slides").mkdir(parents=True)
        self.index = self.directory / "index.html"
        self.slide = self.directory / "slides" / "s1.html"
        for page in (self.index, self.slide):
            page.write_text(PAGE % gsap.URL, encoding="utf-8")
        self.downloads = 0
        for name, value in (("CACHE", self.root / "cache" / "gsap.min.js"),
                            ("SHA256", hashlib.sha256(FAKE).hexdigest()), ("_download", self.download),
                            ("_log", lambda message: None)):
            patcher = patch.object(gsap, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.network = FAKE

    def download(self):
        self.downloads += 1
        if isinstance(self.network, Exception):
            raise self.network
        return self.network

    def test_the_file_is_downloaded_once_then_read_from_the_disk(self):
        self.assertEqual(gsap.local_copy(), gsap.CACHE)
        self.assertEqual(gsap.CACHE.read_bytes(), FAKE)
        self.network = OSError("réseau coupé")
        self.assertEqual(gsap.local_copy(), gsap.CACHE)
        self.assertEqual(self.downloads, 1)

    def test_a_file_with_another_fingerprint_is_never_kept(self):
        self.network = b"autre chose"
        self.assertIsNone(gsap.local_copy())
        self.assertFalse(gsap.CACHE.exists())

    def test_a_damaged_copy_is_downloaded_again(self):
        gsap.CACHE.parent.mkdir(parents=True)
        gsap.CACHE.write_bytes(FAKE[:5])
        self.assertEqual(gsap.local_copy(), gsap.CACHE)
        self.assertEqual(gsap.CACHE.read_bytes(), FAKE)

    def test_pages_load_the_local_file_during_the_render_only(self):
        with gsap.local(self.directory) as used:
            self.assertTrue(used)
            self.assertEqual((self.directory / gsap.LOCAL_NAME).read_bytes(), FAKE)
            self.assertEqual(self.index.read_text(encoding="utf-8"), PAGE % "gsap.min.js")
            self.assertEqual(self.slide.read_text(encoding="utf-8"), PAGE % "../gsap.min.js")
        for page in (self.index, self.slide):
            self.assertEqual(page.read_text(encoding="utf-8"), PAGE % gsap.URL)

    def test_pages_are_put_back_when_the_render_fails(self):
        with self.assertRaises(RuntimeError):
            with gsap.local(self.directory):
                raise RuntimeError("le rendu a échoué")
        self.assertEqual(self.slide.read_text(encoding="utf-8"), PAGE % gsap.URL)

    def test_without_network_nor_copy_the_pages_keep_the_internet_address(self):
        self.network = OSError("réseau coupé")
        with gsap.local(self.directory) as used:
            self.assertFalse(used)
            self.assertEqual(self.index.read_text(encoding="utf-8"), PAGE % gsap.URL)
            self.assertFalse((self.directory / gsap.LOCAL_NAME).exists())

    def test_a_local_path_left_by_an_interrupted_render_follows_the_page(self):
        # la page vient de la racine d'un autre dossier, où « gsap.min.js » était juste
        self.slide.write_text(PAGE % "gsap.min.js", encoding="utf-8")
        with gsap.local(self.directory):
            self.assertEqual(self.slide.read_text(encoding="utf-8"), PAGE % "../gsap.min.js")

    def test_a_page_rewritten_during_the_render_is_not_overwritten(self):
        with gsap.local(self.directory):
            self.slide.write_text("nouvelle version", encoding="utf-8")
        self.assertEqual(self.slide.read_text(encoding="utf-8"), "nouvelle version")

    def test_other_scripts_and_single_quotes(self):
        other = '<script src="https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.min.js"></script>'
        self.index.write_text(f"{other}\n<script src='{gsap.URL}'></script>", encoding="utf-8")
        with gsap.local(self.directory):
            self.assertEqual(self.index.read_text(encoding="utf-8"), f"{other}\n<script src='gsap.min.js'></script>")


class GsapAddressTests(unittest.TestCase):
    def test_every_composition_of_the_studio_cites_the_version_kept_on_disk(self):
        """Une composition qui citerait une autre version ne serait pas reconnue : elle resterait sur Internet."""
        cited = set()
        for path in (Path(gsap.__file__).parents[2]).rglob("*"):
            # gsap.py écrit l'adresse avec {VERSION} : c'est lui la référence, pas une composition
            if path.suffix in (".py", ".html") and path.is_file() and path != Path(gsap.__file__):
                cited.update(re.findall(r"https://cdn\.jsdelivr\.net/npm/gsap@[^\s\"')]+", path.read_text(encoding="utf-8")))
        self.assertEqual(cited, {gsap.URL})


if __name__ == "__main__":
    unittest.main()
