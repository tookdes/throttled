import importlib.util
import io
import errno
import struct
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_throttled():
    spec = importlib.util.spec_from_file_location('throttled_under_test', ROOT / 'throttled.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.args = SimpleNamespace(log=None, debug=False, config='/tmp/throttled.conf', force=True, monitor=None)
    module.log_history.clear()
    module.power['source'] = 'AC'
    module.power['method'] = 'dbus'
    return module


class HWPPerCpuTests(unittest.TestCase):
    def test_set_hwp_changes_only_epp_and_preserves_request_fields(self):
        throttled = load_throttled()
        current = {
            0: 0xAAAABBBB01020304,
            2: 0x1111222233445566,
        }
        original = dict(current)

        def readmsr(msr, *args, cpu=None, **kwargs):
            if msr == 'IA32_PM_ENABLE':
                return 1
            self.assertEqual(msr, 'IA32_HWP_REQUEST')
            return current[cpu]

        def writemsr(msr, value, cpu=None):
            self.assertEqual(msr, 'IA32_HWP_REQUEST')
            current[cpu] = value

        with mock.patch.object(throttled, '_ensure_msr_module', return_value=['/dev/cpu/0/msr', '/dev/cpu/2/msr']):
            with mock.patch.object(throttled, 'readmsr', side_effect=readmsr):
                with mock.patch.object(throttled, 'writemsr', side_effect=writemsr) as write:
                    with mock.patch.object(throttled, 'set_vr_current_config') as vr:
                        with mock.patch.object(throttled, 'set_uncore_ratio_limit') as uncore:
                            throttled.set_hwp(True)

        mask = 0xFF << 24
        for cpu in (0, 2):
            self.assertEqual((current[cpu] >> 24) & 0xFF, throttled.HWP_PERFORMANCE_VALUE)
            self.assertEqual(current[cpu] & ~mask, original[cpu] & ~mask)
        self.assertEqual(write.call_count, 2)
        vr.assert_not_called()
        uncore.assert_not_called()

    def test_set_hwp_none_has_zero_side_effects(self):
        throttled = load_throttled()
        with mock.patch.object(throttled, 'set_sysfs_governor_and_epp') as sysfs:
            with mock.patch.object(throttled, 'readmsr') as read:
                with mock.patch.object(throttled, 'writemsr') as write:
                    throttled.set_hwp(None)
        sysfs.assert_not_called()
        read.assert_not_called()
        write.assert_not_called()

    def test_set_hwp_updates_package_epp_when_package_control_is_active(self):
        throttled = load_throttled()
        state = {
            ('IA32_HWP_REQUEST', 0): 1 << 42,
            ('IA32_HWP_REQUEST', 1): 0,
            ('IA32_HWP_REQUEST_PKG', 0): 0xAABBCCDD11223344,
        }

        def readmsr(msr, *args, cpu=None, **kwargs):
            if msr == 'IA32_PM_ENABLE':
                return 1
            return state[(msr, cpu)]

        def writemsr(msr, value, cpu=None):
            state[(msr, cpu)] = value

        original_pkg = state[('IA32_HWP_REQUEST_PKG', 0)]
        with mock.patch.object(throttled, '_ensure_msr_module', return_value=['/dev/cpu/0/msr', '/dev/cpu/1/msr']):
            with mock.patch.object(throttled, 'readmsr', side_effect=readmsr):
                with mock.patch.object(throttled, 'writemsr', side_effect=writemsr):
                    throttled.set_hwp(False)

        mask = 0xFF << 24
        package = state[('IA32_HWP_REQUEST_PKG', 0)]
        self.assertEqual((package >> 24) & 0xFF, throttled.HWP_DEFAULT_VALUE)
        self.assertEqual(package & ~mask, original_pkg & ~mask)

    def test_vr_and_uncore_helpers_are_cpu0_rmw_only(self):
        throttled = load_throttled()
        state = {
            'MSR_VR_CURRENT_CONFIG': 0x1234567800000088,
            'MSR_UNCORE_RATIO_LIMIT': 0xAABBCCDDEEFF1020,
        }

        def readmsr(msr, *args, cpu=None, **kwargs):
            self.assertEqual(cpu, 0)
            return state[msr]

        def writemsr(msr, value, cpu=None):
            self.assertEqual(cpu, 0)
            state[msr] = value

        vr_before = state['MSR_VR_CURRENT_CONFIG']
        uncore_before = state['MSR_UNCORE_RATIO_LIMIT']
        with mock.patch.object(throttled, 'readmsr', side_effect=readmsr):
            with mock.patch.object(throttled, 'writemsr', side_effect=writemsr):
                self.assertTrue(throttled.set_vr_current_config(50))
                self.assertTrue(throttled.set_uncore_ratio_limit(30, 8))

        self.assertEqual(state['MSR_VR_CURRENT_CONFIG'] & ~0x1FFF, vr_before & ~0x1FFF)
        self.assertEqual(state['MSR_UNCORE_RATIO_LIMIT'] & ~0xFFFF, uncore_before & ~0xFFFF)
        self.assertEqual(state['MSR_UNCORE_RATIO_LIMIT'] & 0xFFFF, 0x081E)


    def test_writemsr_cpu_targets_one_msr_device(self):
        throttled = load_throttled()

        with mock.patch.object(throttled, '_ensure_msr_module', return_value='/dev/cpu/2/msr') as ensure:
            with mock.patch.object(throttled.os, 'open', return_value=11) as open_:
                with mock.patch.object(throttled.os, 'lseek') as lseek:
                    with mock.patch.object(throttled.os, 'write') as write:
                        with mock.patch.object(throttled.os, 'close') as close:
                            throttled.writemsr('IA32_HWP_REQUEST', 0x1234, cpu=2)

        ensure.assert_called_once_with(2)
        open_.assert_called_once_with('/dev/cpu/2/msr', throttled.os.O_WRONLY)
        lseek.assert_called_once_with(11, throttled.MSR_DICT['IA32_HWP_REQUEST'], throttled.os.SEEK_SET)
        write.assert_called_once_with(11, struct.pack('Q', 0x1234))
        close.assert_called_once_with(11)

    def test_writemsr_without_cpu_preserves_broadcast(self):
        throttled = load_throttled()

        with mock.patch.object(
            throttled, '_ensure_msr_module', return_value=['/dev/cpu/0/msr', '/dev/cpu/2/msr']
        ) as ensure:
            with mock.patch.object(throttled.os, 'open', side_effect=[10, 20]) as open_:
                with mock.patch.object(throttled.os, 'lseek'):
                    with mock.patch.object(throttled.os, 'write'):
                        with mock.patch.object(throttled.os, 'close'):
                            throttled.writemsr('IA32_HWP_REQUEST', 0x1234)

        ensure.assert_called_once_with()
        self.assertEqual(
            open_.call_args_list,
            [
                mock.call('/dev/cpu/0/msr', throttled.os.O_WRONLY),
                mock.call('/dev/cpu/2/msr', throttled.os.O_WRONLY),
            ],
        )

    def test_writemsr_rejects_invalid_cpu_arguments(self):
        throttled = load_throttled()
        stderr = io.StringIO()

        with redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as exit_context:
                throttled.writemsr('IA32_HWP_REQUEST', 0, cpu=-1)

        self.assertEqual(exit_context.exception.code, 1)
        self.assertIn('Wrong writemsr cpu param', stderr.getvalue())

    def test_readmsr_fails_safe_when_cpu_disappears(self):
        throttled = load_throttled()
        stderr = io.StringIO()

        with mock.patch.object(throttled, '_ensure_msr_module', return_value='/dev/cpu/2/msr'):
            with mock.patch.object(throttled.os, 'open', side_effect=FileNotFoundError(errno.ENOENT, 'CPU offline')):
                with redirect_stderr(stderr):
                    with self.assertRaises(SystemExit) as exit_context:
                        throttled.readmsr('IA32_HWP_REQUEST', cpu=2)

        self.assertEqual(exit_context.exception.code, 1)
        self.assertIn('CPU 2 went offline while reading MSR IA32_HWP_REQUEST (774); aborting.', stderr.getvalue())

    def test_hwp_capability_probe_is_read_only(self):
        throttled = load_throttled()

        def readmsr(msr, *args, cpu=None, **kwargs):
            if msr == 'IA32_PM_ENABLE':
                return 1
            if msr == 'IA32_HWP_REQUEST':
                return 0x1234
            raise AssertionError(msr)

        with mock.patch.object(throttled, 'get_undervolt', return_value={'CORE': 0}):
            with mock.patch.object(throttled, 'get_icc_max', return_value={'CORE': 0}):
                with mock.patch.object(throttled, 'readmsr', side_effect=readmsr):
                    with mock.patch.object(throttled, 'writemsr') as writemsr:
                        throttled.test_msr_rw_capabilities()

        writemsr.assert_not_called()


if __name__ == '__main__':
    unittest.main()
