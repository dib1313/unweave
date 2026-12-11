import io
from contextlib import redirect_stderr
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unweave.audio.device_pass import device_modes, run_pass
from unweave.cli import parser


class DevicePassTests(unittest.TestCase):
    def test_default_and_explicit_cli_policies(self):
        defaults = device_modes()
        self.assertEqual(defaults, {'separation': 'auto', 'guitar': 'auto', 'drums': 'auto', 'dereverb': 'auto'})
        args = parser().parse_args(['separate', '--file', 'song.wav', '--guitar-device', 'cuda'])
        self.assertEqual((args.separation_device, args.guitar_device, args.drums_device),
                         ('auto', 'cuda', 'auto'))
        with self.assertRaises(ValueError):
            device_modes({'guitar': 'vulkan'})

    def test_fallback_is_per_pass_and_strict_mode_does_not_retry(self):
        with tempfile.TemporaryDirectory() as temporary, redirect_stderr(io.StringIO()) as log:
            out = Path(temporary)
            args = ('drums', out/'drums.flac', out, out/'cache')
            with patch('unweave.audio.device_pass._cuda_pass', side_effect=RuntimeError('CUDA out of memory')) as gpu, \
                    patch('unweave.audio.device_pass._local', return_value={'kick': out/'kick.flac'}) as cpu:
                self.assertIn('kick', run_pass(*args))
                self.assertEqual(cpu.call_args.args[4], 'cpu')
                self.assertIn('DrumSep: retrying this pass on CPU', log.getvalue())
                cpu.reset_mock()
                with self.assertRaisesRegex(RuntimeError, 'out of memory'):
                    run_pass(*args, 'cuda')
                cpu.assert_not_called()
                gpu.reset_mock()
                run_pass(*args, 'cpu')
                gpu.assert_not_called()
