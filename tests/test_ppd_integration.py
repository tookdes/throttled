import unittest
from configparser import ConfigParser
from types import SimpleNamespace

import throttled


class PowerProfilesDaemonIntegrationTests(unittest.TestCase):
    def setUp(self):
        throttled.args = SimpleNamespace(log=None, debug=False, config='/tmp/throttled.conf', monitor=None)
        throttled.log_history.clear()
        self.config = ConfigParser()
        self.config.read_dict({
            'GENERAL': {'Enabled': 'True'},
            'AC': {'PL1_Tdp_W': '44', 'PL2_Tdp_W': '44', 'Update_Rate_s': '5'},
            'BATTERY': {'PL1_Tdp_W': '29', 'PL2_Tdp_W': '44', 'Update_Rate_s': '30'},
            'PERFORMANCE': {'PL1_Tdp_W': '51', 'PL2_Tdp_W': '51', 'Update_Rate_s': '2'},
            'PERFORMANCE.BATTERY': {'PL1_Tdp_W': '44', 'PL2_Tdp_W': '44', 'Update_Rate_s': '5'},
        })

    def test_ppd_to_config_section(self):
        self.assertEqual(throttled.ppd_to_config_section('performance'), 'PERFORMANCE')
        self.assertEqual(throttled.ppd_to_config_section('balanced'), 'BALANCED')
        self.assertEqual(throttled.ppd_to_config_section('power-saver'), 'POWER_SAVER')
        self.assertIsNone(throttled.ppd_to_config_section(None))

    def test_resolve_effective_profile_precedence(self):
        # 1. Composite section match: PERFORMANCE.BATTERY
        eff = throttled.resolve_effective_profile(self.config, source='BATTERY', ppd_profile='performance')
        self.assertEqual(eff, 'PERFORMANCE.BATTERY')

        # 2. General PPD profile section match: PERFORMANCE (since PERFORMANCE.AC is not defined)
        eff = throttled.resolve_effective_profile(self.config, source='AC', ppd_profile='performance')
        self.assertEqual(eff, 'PERFORMANCE')

        # 3. PPD profile not explicitly defined (balanced) -> falls back to AC or BATTERY
        eff = throttled.resolve_effective_profile(self.config, source='AC', ppd_profile='balanced')
        self.assertEqual(eff, 'AC')
        eff = throttled.resolve_effective_profile(self.config, source='BATTERY', ppd_profile='balanced')
        self.assertEqual(eff, 'BATTERY')

    def test_profiled_control_precedence_is_composite_then_ppd_then_source_then_global(self):
        config = ConfigParser()
        config.read_dict({
            'GENERAL': {'Enabled': 'True'},
            'AC': {'Update_Rate_s': '5'},
            'BATTERY': {'Update_Rate_s': '30'},
            'UNDERVOLT': {'CORE': '-20'},
            'UNDERVOLT.BATTERY': {'CORE': '-40'},
            'UNDERVOLT.PERFORMANCE': {'CORE': '-60'},
            'UNDERVOLT.PERFORMANCE.BATTERY': {'CORE': '-80'},
        })

        self.assertEqual(
            throttled._get_profiled_float(
                config,
                'UNDERVOLT',
                'CORE',
                profile='PERFORMANCE.BATTERY',
                source='BATTERY',
            ),
            -80,
        )
        config.remove_section('UNDERVOLT.PERFORMANCE.BATTERY')
        self.assertEqual(
            throttled._get_profiled_float(
                config,
                'UNDERVOLT',
                'CORE',
                profile='PERFORMANCE.BATTERY',
                source='BATTERY',
            ),
            -60,
        )
        config.remove_section('UNDERVOLT.PERFORMANCE')
        self.assertEqual(
            throttled._get_profiled_float(
                config,
                'UNDERVOLT',
                'CORE',
                profile='PERFORMANCE.BATTERY',
                source='BATTERY',
            ),
            -40,
        )

    def test_ppd_callback_wakes_power_thread_immediately(self):
        throttled.profile_wake_event.clear()
        throttled.power['ppd_profile'] = None

        throttled.handle_ppd_properties_changed(
            throttled.PPD_INTERFACE,
            {'ActiveProfile': 'performance'},
            [],
        )

        self.assertEqual(throttled.power['ppd_profile'], 'performance')
        self.assertTrue(throttled.profile_wake_event.is_set())

    def test_configured_profiles_includes_custom_ppd_sections(self):
        profiles = throttled.get_configured_power_profiles(self.config)
        self.assertIn('AC', profiles)
        self.assertIn('BATTERY', profiles)
        self.assertIn('PERFORMANCE', profiles)
        self.assertIn('PERFORMANCE.BATTERY', profiles)


if __name__ == '__main__':
    unittest.main()
