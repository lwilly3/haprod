import unittest
from unittest.mock import patch

from studio.modules.projects import voiceover_editorial as editorial
from studio.modules.series import service as series


class ShortEndingTests(unittest.TestCase):
    def test_the_charter_keeps_a_known_ending_and_defaults_to_auto(self):
        self.assertEqual(series.clean_charter({})["ending"], "auto")
        self.assertEqual(series.clean_charter({"ending": "none"})["ending"], "none")
        self.assertEqual(series.clean_charter({"ending": "toujours"})["ending"], "auto")
        self.assertEqual(series.clean_charter({})["voice_profile"], "auto")
        self.assertEqual(series.clean_charter({"voice_profile": "short"})["voice_profile"], "short")
        self.assertEqual(series.clean_charter({"voice_profile": "rapide"})["voice_profile"], "auto")

    def test_the_series_setting_wins_over_the_episode_copy(self):
        project = {"series": {"id": "abcdef0123", "charter": {"ending": "question"}}}
        with patch.object(series, "get", return_value={"charter": {"ending": "none"}}):
            self.assertEqual(editorial.ending(project), "none")
        with patch.object(series, "get", side_effect=KeyError("abcdef0123")):
            self.assertEqual(editorial.ending(project), "question")
        self.assertEqual(editorial.ending({}), "auto")

    def test_writing_and_editing_get_the_setting_and_its_guard(self):
        with patch.object(series, "get", return_value={"charter": {"ending": "none"}}):
            text = editorial.ending_prompt({"series": {"id": "abcdef0123"}})
        self.assertIn("Never end with a question", text)
        self.assertIn("before any outline hint", text)


if __name__ == "__main__":
    unittest.main()
