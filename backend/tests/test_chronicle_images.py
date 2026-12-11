import unittest
from unittest.mock import patch

from studio.modules.chronicles import images


class RightsTests(unittest.TestCase):
    def test_only_free_licences_confirmed_by_commons_are_kept(self):
        url = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Yaounde.jpg"
        for licence, kept in (("CC BY-SA 4.0", True), ("CC BY 2.0", True), ("Public domain", True), ("CC0", True),
                              ("CC BY-NC 4.0", False), ("All rights reserved", False), ("", False)):
            with patch.object(images.found_on_web, "commons_rights", return_value={"author": "X", "license": licence}):
                self.assertEqual(images._rights({"url": url}) is not None, kept, licence)

    def test_a_picture_from_another_site_is_refused(self):
        # commons_rights ne répond que pour Commons : un journal, une agence, un autre site sont écartés
        self.assertIsNone(images._rights({"url": "https://www.journal.cm/photo.jpg"}))

    def test_only_topics_without_our_own_picture_are_searched(self):
        self.assertTrue(images.wanted({"image": None}))
        self.assertFalse(images.wanted({"image": {"url": "https://radioaudace.com/a.jpg", "own": True}}))


if __name__ == "__main__":
    unittest.main()
