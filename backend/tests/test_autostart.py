import unittest
from pathlib import Path
from unittest.mock import patch

from studio.core import autostart


class AutostartTests(unittest.TestCase):
    def test_a_task_is_on_unless_it_is_missing_or_disabled(self):
        self.assertFalse(autostart.is_enabled(None))
        self.assertTrue(autostart.is_enabled("<Task><Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers></Task>"))
        self.assertFalse(autostart.is_enabled("<Task><Settings><Enabled>false</Enabled></Settings></Task>"))

    def test_the_task_starts_the_studio_at_boot_for_the_account_that_turned_it_on(self):
        script = "\n".join(autostart.register_lines(Path("C:/l'atelier/.venv/Scripts/pythonw.exe"), "PC\\asus gaming", "S-1-5-21-1"))
        self.assertIn("-Execute 'C:/l''atelier/.venv/Scripts/pythonw.exe' -Argument '-m studio service'", script.replace("\\", "/"))
        self.assertIn("New-ScheduledTaskTrigger -AtStartup", script)
        self.assertIn("-UserId 'PC\\asus gaming' -LogonType S4U -RunLevel Limited", script)
        self.assertIn("(A;;FA;;;S-1-5-21-1)", script)

    def test_other_systems_have_no_startup_task(self):
        with patch.object(autostart.os, "name", "posix"):
            self.assertEqual(autostart.state(), {"available": False, "enabled": False})
            self.assertFalse(autostart.run())
            self.assertTrue(autostart.interactive())
            with self.assertRaises(autostart.Failed):
                autostart.enable()
            autostart.disable()


if __name__ == "__main__":
    unittest.main()
