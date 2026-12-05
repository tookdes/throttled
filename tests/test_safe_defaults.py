import configparser
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class SafeDefaultConfigTests(unittest.TestCase):
    def test_shipped_config_is_disabled_and_profiles_are_inert(self):
        config = configparser.ConfigParser()
        config.read(ROOT / "etc" / "throttled.conf")

        self.assertFalse(config.getboolean("GENERAL", "Enabled"))
        for profile in ("AC", "BATTERY", "PERFORMANCE"):
            self.assertIn(profile, config)
            self.assertEqual(set(config[profile]), {"update_rate_s"})

        for section in config.sections():
            self.assertFalse(section.startswith("UNDERVOLT"))
            self.assertFalse(section.startswith("ICCMAX"))


if __name__ == "__main__":
    unittest.main()
