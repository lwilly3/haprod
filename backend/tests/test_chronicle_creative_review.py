import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from studio.core.tasks import Cancelled
from studio.modules.chronicles import creative_review


def _answer(files):
    return {"type": "result", "structured_output": {
        "observations": [{"file": file, "detail": "Un titre blanc sur fond bleu."} for file in files],
        "summary": "L’ouverture annonce le sujet et les deux images fixes reprennent le titre.",
        "notes": ["Agrandir le sous-titre en 9:16."],
    }}


class CreativeReviewTests(unittest.TestCase):
    def test_reviews_actual_exports_and_includes_optional_focal_frame(self):
        files = {"video_16x9": "landscape.mp4", "video_9x16": "portrait.mp4",
                 "thumbnail_16x9": "thumb.jpg", "cover_9x16": "cover.jpg"}
        captures = []

        def capture(source, dest, seconds, deadline):
            captures.append((source.name, seconds))
            Image.new("RGB", (24, 16)).save(dest)

        def agent_stream(prompt, cwd, system, session, model, check, **options):
            images = options["image_paths"]
            self.assertEqual(len(images), 5)
            self.assertIn("the focal scene", prompt)
            self.assertTrue(all(image.is_file() for image in images))
            check()
            yield {"type": "system", "session_id": "codex:review"}
            yield _answer([image.name for image in images])

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            for name in ("thumb.jpg", "cover.jpg"):
                Image.new("RGB", (20, 30)).save(out / name)
            with (
                patch.object(creative_review, "_frame", side_effect=capture),
                patch.object(creative_review.agent, "stream", side_effect=agent_stream),
            ):
                review = creative_review.run(out, files, "Un titre", {"motif": "comparison"}, lambda: None,
                                             opening_seconds=1.6, focus_seconds=26.0)
            self.assertTrue((out / "thumb.jpg").is_file() and (out / "cover.jpg").is_file())
        self.assertEqual(captures, [("landscape.mp4", 1.6), ("portrait.mp4", 1.6), ("portrait.mp4", 26.0)])
        self.assertEqual(review["status"], "reviewed")
        self.assertEqual(review["notes"], ["Agrandir le sous-titre en 9:16."])

    def test_claude_review_requires_a_successful_image_read(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            file = "ouverture-16x9.jpg"
            samples = {file: "opening"}
            request = {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Read", "id": "read1", "input": {"file_path": str(folder / file)}},
            ]}}
            for failed in (False, True):
                with self.subTest(failed=failed):
                    tool_result = {"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": "read1", "is_error": failed},
                    ]}}
                    with patch.object(creative_review.agent, "stream", return_value=iter([request, tool_result, _answer([file])])):
                        review = creative_review._ask(folder, samples, {}, lambda: None)
                    self.assertEqual(review["status"], "unavailable" if failed else "reviewed")

    def test_workflow_reports_unavailable_when_capture_fails(self):
        with (
            patch.object(creative_review, "_frame", side_effect=OSError("no frame")),
            patch.object(creative_review.agent, "stream") as stream,
        ):
            review = creative_review.run(Path("/unused"), {"video_16x9": "missing.mp4"}, "Un titre", {}, lambda: None)
        self.assertEqual(review["status"], "unavailable")
        stream.assert_not_called()

    def test_cancellation_during_capture_still_propagates(self):
        check = Mock(side_effect=[None, Cancelled()])
        with self.assertRaises(Cancelled):
            creative_review.run(Path("/unused"), {}, "Un titre", {}, check)


if __name__ == "__main__":
    unittest.main()
