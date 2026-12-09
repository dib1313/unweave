"""REAPER export uses canonical stem filenames, lengths and timeline offsets."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unweave.audio.reaper import save_reaper_project


class ReaperProjectTests(unittest.TestCase):
    def test_tracks_use_source_lengths_and_project_offsets_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stems = base/'stems'
            stems.mkdir()
            for name in ('bass.wav', 'lead.flac'):
                (stems/name).write_bytes(b'audio')
            (base/'original.wav').write_bytes(b'original')
            (stems/'separation.json').write_text(json.dumps({
                'trim': {'start': 75, 'end': 85},
                'lead_rhythm_split': {'trim': {'start': 80, 'end': 83}},
            }))
            with patch('unweave.audio.reaper.probe_duration', side_effect=[10, 3, 10, 3]):
                first = save_reaper_project(base)
                edited = first.read_text()
                self.assertEqual(edited.count('<TRACK'), 2)
                self.assertRegex(edited, r'NAME "Bass"\s+<ITEM\s+POSITION 75\.0+\s+LENGTH 10\.0+')
                self.assertRegex(edited, r'NAME "Lead"\s+<ITEM\s+POSITION 80\.0+\s+LENGTH 3\.0+')
                self.assertIn('FILE "stems/bass.wav"', edited)
                self.assertIn('FILE "stems/lead.flac"', edited)
                self.assertNotIn('original.wav', edited)
                first.write_text('Edits made in REAPER')
                second = save_reaper_project(base)
            self.assertNotEqual(first, second)
            self.assertEqual(first.read_text(), 'Edits made in REAPER')

    def test_whole_guitar_split_uses_base_trim(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stems = base/'stems'
            stems.mkdir()
            (stems/'lead.flac').write_bytes(b'audio')
            (stems/'separation.json').write_text(json.dumps({
                'trim': {'start': 90, 'end': 94},
                'lead_rhythm_split': {'model': 'listra92'},
            }))
            with patch('unweave.audio.reaper.probe_duration', return_value=4):
                self.assertIn('POSITION 90.000000000', save_reaper_project(base).read_text())
