import unittest

from smartrename import launcher
from tests.helpers import TempEnv


class Launcher(TempEnv):
    def test_install_and_remove(self):
        self.assertFalse(launcher.installed())
        entry = launcher.install()
        self.assertTrue(launcher.installed() and launcher.icon_file().exists())
        text = entry.read_text()
        self.assertIn("smartrename.gui", text)
        self.assertIn(str(launcher.icon_file()), text)
        launcher.remove()
        self.assertFalse(launcher.installed() or launcher.icon_file().exists())

    def test_installing_twice_is_fine(self):
        launcher.install()
        launcher.install()
        self.assertTrue(launcher.installed())


if __name__ == "__main__":
    unittest.main()
