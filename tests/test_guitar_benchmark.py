"""The device benchmark must preserve stems and identify CPU fallback."""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from unweave.audio.guitar_split import _infer_with_fallback
from unweave.webui.library import Library
from test_trim import project


class GuitarBenchmarkTests(unittest.TestCase):
    def test_cuda_failure_retries_cpu_and_records_reason(self):
        torch = Mock()
        torch.cuda.is_available.return_value = True
        torch.cuda.device_count.return_value = 1
        torch.cuda.get_device_name.return_value = 'NVIDIA GeForce GTX 1060 6GB'
        torch.cuda.max_memory_allocated.return_value = 256 * 2**20
        torch.device.side_effect = lambda kind, *args: kind
        model = Mock()
        with patch('unweave.audio.guitar_split._infer', side_effect=[
            RuntimeError('CUDA out of memory'), ('lead', {'device': 'cpu'}),
        ]) as infer:
            _, report = _infer_with_fallback(torch, model, 'audio', 'cuda')
        self.assertEqual([call.args[-1] for call in infer.call_args_list], ['cuda', 'cpu'])
        self.assertEqual(report['fallback_reason'], 'CUDA out of memory')
        self.assertEqual(report['cuda_attempt_peak_mib'], 256)
        model.cpu.assert_called_once()

    def test_benchmark_publication_keeps_the_guitar(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            lib = Library(base/'projects', base/'ui.json', base/'cache')
            song = project(lib.root, {}, names=('guitar',))
            source = song/'stems'/'guitar.wav'
            report = {'requested': 'cuda', 'device': 'cpu', 'fallback_reason': 'test failure'}
            with patch.object(lib, '_enqueue', side_effect=lambda job: job), patch(
                    'unweave.webui.queue.probe_duration', return_value=10):
                job = lib.start(song.name, 'guitar', guitar_split=True, trim={'start': 2, 'end': 5},
                                guitar_benchmark='cuda')

            def launch(job, command, **kwargs):
                self.assertIn(str(source), command)
                self.assertNotIn('--replace-source', command)
                self.assertIn('--benchmark-device', command)
                stage = Path(command[command.index('--output') + 1])
                stage.mkdir()
                for name in ('lead.flac', 'rhythm.flac'):
                    (stage/name).write_bytes(b'x' * 100)
                (stage/'separation.json').write_text(json.dumps({'guitar_benchmark': report}))
                process = Mock()
                process.stdout = Mock()
                process.stdout.__iter__ = lambda _: iter(())
                process.wait.return_value = 0
                return process

            job.update(status='running', started=time.time())
            with patch.object(lib, '_launch', side_effect=launch):
                lib._separate(job, song, job['_original'], job['_stems'], trim=job['_trim'])
            self.assertEqual(job['status'], 'succeeded', job.get('error'))
            self.assertEqual(job['guitar_report'], report)
            self.assertTrue(source.is_file())
            self.assertFalse((song/'stems'/'lead.flac').exists())
            output = song/f"guitar-test-{job['id']}"
            self.assertEqual(json.loads((output/'report.json').read_text()), report)
            self.assertTrue((output/'lead.flac').is_file())
