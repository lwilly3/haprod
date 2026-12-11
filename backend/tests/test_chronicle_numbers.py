import unittest

from studio.modules.animations import voiceover as short
from studio.modules.chronicles import numbers


class NumberTests(unittest.TestCase):
    def test_numbers_are_spelled_as_the_voice_says_them(self):
        cases = {"559,8": "cinq cent cinquante-neuf virgule huit", "2027": "deux mille vingt-sept", "700": "sept cents",
                 "18 000": "dix-huit mille", "84": "quatre-vingt-quatre", "71": "soixante-et-onze", "201": "deux cent un",
                 "56 %": "cinquante-six pour cent", "0,05": "zéro virgule zéro cinq"}
        for digits, words in cases.items():
            self.assertEqual(numbers.spoken(digits), words, digits)
        self.assertIsNone(numbers.spoken("routes"))

    def test_a_skipped_number_is_caught_once_whisper_digits_are_spelled(self):
        script = "réhabiliter quatre cent vingt virgule quatre kilomètres de routes et de bitumer cinq cent cinquante-neuf virgule huit kilomètres"
        heard = [{"text": " " + t, "start": i * .4, "end": i * .4 + .35}
                 for i, t in enumerate("réhabiliter quatre de routes et de bitumer 559 ,8 kilomètres".split())]
        self.assertEqual(len(short.align(script, numbers.expand(heard))[1]), 1)
        whole = [{"text": " " + t, "start": i * .4, "end": i * .4 + .35}
                 for i, t in enumerate("réhabiliter 420 ,4 kilomètres de routes et de bitumer 559 ,8 kilomètres".split())]
        self.assertEqual(short.align(script, numbers.expand(whole))[1], [])


if __name__ == "__main__":
    unittest.main()
