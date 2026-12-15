import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from studio.core import power


class Machine(power.Machine):
    def __init__(self):
        self.held, self.armed = [], []

    def hold(self, on):
        self.held.append(on)

    def arm(self, at):
        self.armed.append(at)
        return None if at is None else True


def at(hour, minute=0):
    return datetime(2026, 12, 14, hour, minute).timestamp()


class PowerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target, value in ((("FILE",), Path(tmp.name) / "power.json"), (("WINDOWS",), True), (("MAC",), False)):
            patcher = patch.object(power, *target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(power.jobs, "get_meta", lambda key, default=None: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(power.contacted)
        power.contacted()

    def test_nothing_is_touched_until_a_mode_is_chosen(self):
        self.assertEqual(power.settings(), {"mode": "off", "every": 15, "from": "", "to": ""})
        self.assertFalse(power.hold("off", True, True))

    def test_settings_are_kept_and_bounded(self):
        saved = power.save({"mode": "wake", "every": 1, "from": "7:30", "to": "22:00"})
        self.assertEqual((saved["mode"], saved["every"], saved["from"], saved["to"]), ("wake", 5, "07:30", "22:00"))
        self.assertEqual(power.save({"every": 9999})["every"], 240)
        with self.assertRaises(ValueError):
            power.save({"mode": "sometimes"})
        with self.assertRaises(ValueError):
            power.save({"from": "25:00"})
        # une plage n'existe qu'avec ses deux heures
        self.assertEqual(power.save({"to": ""})["from"], "")

    def test_a_system_only_offers_what_it_can_do(self):
        with patch.object(power, "WINDOWS", False), patch.object(power, "MAC", True):
            self.assertEqual(power.modes(), ["off", "awake"])
            with self.assertRaises(ValueError):
                power.save({"mode": "wake"})
        with patch.object(power, "WINDOWS", False):
            self.assertEqual(power.modes(), ["off"])

    def test_the_next_wake_stays_inside_the_hours_chosen(self):
        self.assertEqual(power.next_wake(at(3), 15), at(3, 15))
        self.assertEqual(power.next_wake(at(10), 15, "07:00", "22:00"), at(10, 15))
        self.assertEqual(power.next_wake(at(3), 15, "07:00", "22:00"), at(7))
        # après la fermeture : à l'ouverture du lendemain
        self.assertEqual(power.next_wake(at(22, 30), 15, "07:00", "22:00"), at(7) + 86400)
        # une plage qui passe minuit
        self.assertEqual(power.next_wake(at(1), 15, "18:00", "02:00"), at(1, 15))
        self.assertEqual(power.next_wake(at(5), 15, "18:00", "02:00"), at(18))

    def test_awake_holds_the_computer_whatever_happens(self):
        machine = Machine()
        keeper = power.Keeper(machine, 1000.0)
        state = keeper.step(1005.0, {"mode": "awake", "every": 15, "from": "", "to": ""}, False)
        self.assertTrue(state["held"])
        self.assertEqual((machine.held, machine.armed), ([True], []))

    def test_wake_lets_the_computer_sleep_and_holds_it_from_a_wake_to_the_contact(self):
        conf = {"mode": "wake", "every": 15, "from": "", "to": ""}
        machine = Machine()
        keeper = power.Keeper(machine, 1000.0)
        state = keeper.step(1005.0, conf, False)
        self.assertEqual((state["held"], state["next"], machine.armed), (False, 1905.0, [1905.0]))
        # le tour suivant arrive bien plus tard : l'ordinateur dormait, le minuteur l'a réveillé
        state = keeper.step(1907.0, conf, False)
        self.assertTrue(state["held"])
        self.assertTrue(power.woken(1907.0))
        self.assertEqual((state["woke"], state["next"]), (1907.0, 2807.0))
        # le serveur joint, rien de confié : il se rendort
        power.contacted()
        self.assertFalse(keeper.step(1912.0, conf, False)["held"])
        # une commande prise : éveillé tant qu'elle se fabrique
        self.assertTrue(keeper.step(1917.0, conf, True)["held"])
        self.assertFalse(keeper.step(1922.0, conf, False)["held"])

    def test_a_wake_without_contact_gives_up_after_a_while(self):
        conf = {"mode": "wake", "every": 15, "from": "", "to": ""}
        keeper = power.Keeper(Machine(), 1000.0)
        held = [keeper.step(2000.0 + seconds, conf, False)["held"] for seconds in range(0, int(power.WINDOW) + 15, 5)]
        self.assertTrue(all(held[:-3]))
        self.assertEqual(held[-2:], [False, False])

    def test_leaving_the_wake_mode_cancels_the_timer(self):
        machine = Machine()
        keeper = power.Keeper(machine, 1000.0)
        keeper.step(1005.0, {"mode": "wake", "every": 15, "from": "", "to": ""}, False)
        state = keeper.step(1010.0, {"mode": "off", "every": 15, "from": "", "to": ""}, False)
        self.assertEqual((state["held"], state["next"], machine.armed[-1]), (False, None, None))


if __name__ == "__main__":
    unittest.main()
