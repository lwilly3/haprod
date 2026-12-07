"""Ce que la purge compte dans un short sans tournage : la vidéo d'avant l'habillage, la sortie d'un short déposé."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.core import jobs
from studio.modules.projects import cleanup, service, voiceover_export


class ShortCleanupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target, name, value in [(service, "PROJECTS_DIR", Path(tmp.name) / "projects"),
                                    (jobs, "DB_PATH", Path(tmp.name) / "studio.db"), (jobs, "DATA_DIR", Path(tmp.name))]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        jobs.init()
        self.pid = service.create("idea", "Essai", {"idea": "une idée", "dir": "", "dur": "", "notes": ""})["id"]
        self.short = service.project_dir(self.pid) / "voiceover" / "short"
        self.export = service.project_dir(self.pid) / "voiceover" / "export"
        (self.short / "renders").mkdir(parents=True)
        self.export.mkdir()
        (self.short / "video.mp4").write_bytes(b"v" * 1000)

    def names(self):
        return {key: sorted(p.name for p in paths) for key, paths in cleanup.unused(self.pid).items() if paths}

    def render(self):
        (self.short / "renders" / "short.mp4").write_bytes(b"s" * 500)
        return (self.short / "renders" / "short.mp4").stat().st_mtime_ns

    def prepare(self, mark):
        for name in ("short-9x16.mp4", "short-4x5.mp4", "short-1x1.mp4", "textes.txt"):
            (self.export / name).write_bytes(b"e" * 300)
        (self.export / "export.json").write_text(json.dumps({
            "at": 1, "short": mark, "texts": {}, "files": ["short-9x16.mp4", "short-4x5.mp4", "short-1x1.mp4", "textes.txt"]}))

    def test_video_waits_for_the_render(self):
        self.assertEqual(self.names(), {})
        self.render()
        self.assertEqual(self.names(), {"short_video": ["video.mp4"]})

    def test_export_is_kept_until_deposited(self):
        mark = self.render()
        self.prepare(mark)
        self.assertEqual(self.names(), {"short_video": ["video.mp4"]})
        (self.export / "deposit.json").write_text(json.dumps({"short_id": 7, "at": 2, "short": mark}))
        self.assertEqual(self.names()["short_export"], ["short-1x1.mp4", "short-4x5.mp4", "short-9x16.mp4"])

    def test_purge_keeps_the_short_and_the_texts(self):
        mark = self.render()
        self.prepare(mark)
        (self.export / "deposit.json").write_text(json.dumps({"short_id": 7, "at": 2, "short": mark}))
        self.assertEqual(cleanup.purge(self.pid), 1000 + 3 * 300)
        self.assertTrue((self.short / "renders" / "short.mp4").is_file())
        self.assertEqual(sorted(p.name for p in self.export.iterdir()), ["deposit.json", "export.json", "textes.txt"])
        # la sortie purgée se montre à refaire : un nouveau dépôt la redemande
        self.assertTrue(voiceover_export.view(self.pid)["done"]["stale"])
        self.assertEqual(cleanup.summary(self.pid)["total"], 0)
        self.assertEqual(cleanup.overview()["unused"], 0)


if __name__ == "__main__":
    unittest.main()
