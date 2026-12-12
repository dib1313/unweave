"""Saved dereverb pairs stay tied to the original vocal and keep their media paths."""

import json
import os
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

from unweave.audio.reaper import save_reaper_project
from unweave.audio.vocal_results import file_signature, reusable_results, result_files
from unweave.projects import atomic_json, describe_project
from unweave.webui.queue import JobQueueMixin


def write_audio(file, channels=2):
    with wave.open(str(file), 'wb') as stream:
        stream.setparams((channels, 2, 44100, 0, 'NONE', 'not compressed'))
        stream.writeframes(b'\x00' * 128 * channels * 2)


class VocalResultTests(unittest.TestCase):
    def test_publish_second_model_keeps_legacy_and_old_reaper_media(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            stems = project / 'stems'
            stems.mkdir()
            (stems / 'peaks').mkdir()
            source = stems / 'vocals.wav'
            write_audio(source)
            legacy = {'model': 'anvuew', 'device': 'cpu'}
            for name in result_files(legacy):
                write_audio(stems / name)
            settings = stems / 'separation.json'
            atomic_json(settings, {'vocal_dereverb': legacy, 'trim': {'start': 12, 'end': 13}})
            with patch('unweave.audio.reaper.probe_duration', return_value=1):
                old_project = save_reaper_project(project)

            stage = project / '.stage'
            stage.mkdir()
            record = {'model': 'anvuew-room', 'device': 'cuda',
                      'generation': 'b' * 32, 'source': file_signature(source)}
            dry, ambience = result_files(record)
            write_audio(stage / dry, channels=1)
            write_audio(stage / ambience)
            record['files'] = [file_signature(stage / name) for name in (dry, ambience)]
            atomic_json(stage / 'separation.json', {
                'vocal_dereverb': record, 'vocal_dereverb_results': {'anvuew-room': record},
            })
            JobQueueMixin._publish_vocal_result(source, stage, 'anvuew-room')
            info = describe_project(project)
            self.assertCountEqual(info['vocal_results'], ['anvuew', 'anvuew-room'])
            self.assertEqual([track['file'] for track in info['stems']], ['vocals.wav', dry, ambience])
            self.assertTrue(info['stems'][0]['muted'])
            self.assertEqual([track['offset'] for track in info['stems']], [12, 12, 12])
            for name in result_files(legacy):
                self.assertIn(f'FILE "stems/{name}"', old_project.read_text())
                self.assertTrue((stems / name).is_file())
            self.assertTrue((stems / 'peaks').is_dir())

            # An edited output invalidates only its own cached model.
            with (stems / dry).open('ab') as stream:
                stream.write(b'changed')
            self.assertEqual(describe_project(project)['vocal_results'], ['anvuew'])
            self.assertEqual(len(describe_project(project)['stems']), 1)

            # Changing the source invalidates all previous results.
            stamp = source.stat()
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))
            data = json.loads(settings.read_text())
            self.assertEqual(reusable_results(source, data), {})
            self.assertEqual(describe_project(project)['vocal_results'], [])

    def test_legacy_pair_older_than_source_is_not_reused(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'vocals.wav'
            write_audio(source)
            record = {'model': 'sucial', 'device': 'cpu'}
            for name in result_files(record):
                dest = source.parent / name
                write_audio(dest)
                os.utime(dest, (1000, 1000))
            self.assertEqual(reusable_results(source, {'vocal_dereverb': record}), {})

    def test_two_tracks_keep_separate_results_and_inherit_source_offsets(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            stems = project / 'stems'
            stems.mkdir()
            sources = [stems / 'bass.wav', stems / 'lead.wav']
            for source in sources:
                write_audio(source)
            settings = stems / 'separation.json'
            atomic_json(settings, {'trim': {'start': 12, 'end': 20},
                                   'lead_rhythm_split': {'trim': {'start': 14, 'end': 15}}})
            for index, source in enumerate(sources):
                stage = project / f'stage-{index}'
                stage.mkdir()
                model = 'anvuew'
                record = {'model': model, 'device': 'cpu', 'generation': str(index) * 32,
                          'source': file_signature(source)}
                names = result_files(record)
                for name in names:
                    write_audio(stage / name)
                record['files'] = [file_signature(stage / name) for name in names]
                atomic_json(stage / 'separation.json', {'vocal_dereverb_results': {model: record}})
                JobQueueMixin._publish_vocal_result(source, stage, model, track=source.name)
            info = describe_project(project)
            self.assertEqual(set(info['dereverb_tracks']), {'bass.wav', 'lead.wav'})
            self.assertEqual([entry['offset'] for entry in info['stems']], [12, 12, 12, 14, 14, 14])
            self.assertEqual([entry['name'] for entry in info['stems']],
                             ['Bass', 'Bass dry', 'Bass ambience', 'Lead', 'Lead dry', 'Lead ambience'])
            self.assertEqual([entry.get('muted', False) for entry in info['stems']],
                             [True, False, False, True, False, False])
