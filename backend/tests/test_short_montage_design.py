import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.core.jobs import Job
from studio.modules.animations import captions, service, short_design
from studio.modules.shorts import service as selection_service


class ShortMontageDesignTests(unittest.TestCase):
    def make_job(self, folder: Path, fmt: str = "short") -> Job:
        return Job(id="clip", module=service.MODULE, kind=service.KIND, status="done",
                   payload={"name": "Un portrait", "project_dir": str(folder), "short": {"id": "short"},
                            "video": "video.mp4", "duration": 10},
                   state={"settings": {"format": fmt}, "messages": [{"role": "user", "text": "Fais une carte."}]})

    def test_switch_updates_preview_and_agent_then_restores_exact_stylesheet(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            job = self.make_job(folder)
            stylesheet = folder / "style.css"
            classic = b":root {--accent: #8b2f97;}\r\n"
            stylesheet.write_bytes(classic)
            service.save_plan(folder, [service.clean_slide({"id": "s1"})])
            slide = service.slide_file(folder, "s1")
            slide.parent.mkdir()
            slide.write_text("<p>Le même texte.</p>", encoding="utf-8")
            before = service.slides_with_files(job)

            self.assertEqual(service.design(job), short_design.CLASSIC)
            with patch.object(service.jobs, "list_jobs", return_value=[]):
                service.set_design(job, short_design.EDITORIAL)
                self.assertEqual(service.design(job), short_design.EDITORIAL)
                self.assertIn(short_design.PAPER, stylesheet.read_text(encoding="utf-8"))
                self.assertNotEqual(service.slides_with_files(job)[0]["url"], before[0]["url"])
                self.assertIn("page de magazine", service.turn_prompt(job, first=False))
                service.set_design(job, short_design.CLASSIC)

            self.assertEqual(service.design(job), short_design.CLASSIC)
            self.assertEqual(service.slides_with_files(job), before)
            self.assertEqual(stylesheet.read_bytes(), classic)
            self.assertEqual(slide.read_text(encoding="utf-8"), "<p>Le même texte.</p>")

            updated = b":root {--accent: #187f27;}\n"
            stylesheet.write_bytes(updated)
            with patch.object(service.jobs, "list_jobs", return_value=[]):
                service.set_design(job, short_design.EDITORIAL)
                service.set_design(job, short_design.CLASSIC)
            self.assertEqual(stylesheet.read_bytes(), updated)

    def test_cannot_switch_during_render_and_old_palette_export_is_hidden(self):
        with tempfile.TemporaryDirectory() as temporary:
            job = self.make_job(Path(temporary))
            render = Job(id="mp4", module=service.MODULE, kind=service.RENDER_KIND,
                         payload={"project": job.id}, status="rendering")
            with patch.object(service.jobs, "list_jobs", return_value=[render]):
                with self.assertRaisesRegex(ValueError, "fin du rendu"):
                    service.set_design(job, short_design.EDITORIAL)
                render.status = "done"
                self.assertIs(service.last_render(job), render)
                service.set_design(job, short_design.EDITORIAL)
                self.assertIsNone(service.last_render(job))
                with patch.object(service.jobs, "create") as create:
                    service.enqueue_render(job)
                self.assertEqual(create.call_args.args[2]["design"], short_design.EDITORIAL)

    def test_caption_preview_switch_keeps_caption_edits_and_timing(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            job = self.make_job(folder)
            captions.create(folder, [{"text": "Bonjour", "start": 0.25, "end": 0.75}])
            source = folder / captions.JSON_FILE
            kept = source.read_bytes()
            classic = service.captions_info(job)
            classic_html = (folder / captions.HTML_FILE).read_text(encoding="utf-8")
            with patch.object(service.jobs, "list_jobs", return_value=[]):
                service.set_design(job, short_design.EDITORIAL)
                editorial = service.captions_info(job)
            self.assertEqual(editorial["position"], classic["position"])
            self.assertNotEqual(editorial["url"], classic["url"])
            self.assertNotEqual((folder / captions.HTML_FILE).read_text(encoding="utf-8"), classic_html)
            self.assertEqual(source.read_bytes(), kept)

    def test_landscape_projects_do_not_offer_palettes(self):
        with tempfile.TemporaryDirectory() as temporary:
            job = self.make_job(Path(temporary), "youtube")
            self.assertIsNone(service.design(job))
            with self.assertRaisesRegex(ValueError, "shorts verticaux"):
                service.set_design(job, short_design.EDITORIAL)

    def test_initial_palette_is_installed_before_the_first_agent_turn(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "cut.mp4"
            source.write_bytes(b"clip")
            selection = Job(id="selection", module=selection_service.MODULE, kind=selection_service.KIND,
                            state={"shorts": [{"id": "s1", "title": "Portrait", "hook": "Une rencontre"}]})
            render = Job(id="render", module=selection_service.MODULE, kind=selection_service.RENDER_KIND,
                         payload={"clips": [[0, 10]], "format": "vertical"})

            def create(module, kind, payload, state, job_id):
                job = Job(id=job_id, module=module, kind=kind, payload=payload, state=state)
                self.assertEqual(service.design(job), short_design.EDITORIAL)
                self.assertIn("page de magazine", service.turn_prompt(job, first=True))
                return job

            with (patch.object(service, "PROJECTS_DIR", folder),
                  patch.object(service.jobs, "get", return_value=selection),
                  patch.object(service.jobs, "create", side_effect=create),
                  patch.object(service, "short_projects", return_value={}),
                  patch.object(selection_service, "short_render", return_value=render),
                  patch.object(selection_service, "render_file", return_value=source),
                  patch.object(selection_service, "retimed", return_value=([], []))):
                service.create_from_short(selection.id, "s1", None, short_design.EDITORIAL)
