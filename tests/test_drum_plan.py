"""Advanced DrumSep plans: validation, orchestration, outputs, and progress."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

from unweave.audio import pipeline
from unweave.audio.drum_split import DRUM_STEMS
from unweave.webui.library import Library
from unweave.webui.progress import track_progress
from unweave.cli import parser


class DrumPlanTests(unittest.TestCase):
    def test_pieces_require_explicit_split_and_force_drum_input(self):
        with self.assertRaisesRegex(ValueError, 'split-drums'):
            pipeline.model_request(['kick'], [], False)
        self.assertEqual(pipeline.model_request(['kick'], ['snare'], False, True), ['drums'])
        self.assertEqual(pipeline.model_request(['lead', 'kick'], [], True, True), ['drums', 'guitar'])

    def test_default_cli_plan_replaces_drums_with_pieces(self):
        model, own, group = pipeline.resolve_plan(None, None, None, False, True)
        self.assertNotIn('drums', own)
        self.assertTrue(set(DRUM_STEMS) <= set(own))
        self.assertEqual(pipeline.resolve_plan(None, ('drums',), (), False, True)[1], DRUM_STEMS)
        with self.assertRaises(ValueError):
            pipeline.resolve_plan(None, ('kick',), ('drums',), False, True)
        args = parser().parse_args(['separate','--file','song.wav','--stems','kick','--group','snare','--split-drums'])
        self.assertTrue(args.split_drums)

    def test_queue_cli_carries_both_split_flags(self):
        lib = object.__new__(Library)
        lib.cache = Path('/cache')
        command = lib._separation_command({'kind':'separate','split_drums':True},Path('/song'), 'original.wav',Path('/stage'),['lead','kick'],['snare'],True,None)
        self.assertIn('--split-drums',command)
        self.assertIn('--split-guitar',command)

    def test_progress_moves_through_three_passes_without_finishing_early(self):
        job = {'split_drums':True,'split_leaves':True,'pass_count':3,'pass_index':1,
               'progress':0,'phase':'prepare','started':0}
        previous=0
        for marker in ['Separating with Demucs','Splitting guitar', 'Separating with DrumSep']:
            track_progress(job,marker)
            for pct in [50,100]:
                line = f'Guitar split {pct}%' if marker == 'Splitting guitar' else f'{pct}%|#####| 1/2 [00:01<00:01, 1.0it/s]'
                track_progress(job,line)
                self.assertGreaterEqual(job['progress'],previous)
                previous=job['progress']
            if marker != 'Separating with DrumSep': self.assertLess(job['progress'],95)
        self.assertEqual(job['pass_index'],3)
        self.assertEqual(job['phase'],'drums')
        self.assertEqual(job['progress'],95)

    def test_pipeline_keeps_selected_pieces_and_groups_only_requested_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'original.wav';out=root/'out'
            sf.write(source,np.zeros((44100,2),dtype='float32'),44100)
            def demucs(model,normalized,stage,cache):
                result={}
                for name in pipeline.MODEL_STEMS[pipeline.DEFAULT_MODEL]:
                    p=stage/f'{name}.flac';sf.write(p,np.ones((44100,2),dtype='float32')*.01,44100);result[name]=p
                return result
            def guitar(by_stem,stage,cache):
                result={}
                for name in ['lead','rhythm']:
                    p=stage/f'{name}.flac';sf.write(p,np.zeros((44100,2)),44100);result[name]=p
                (stage/'separation.json').write_text(json.dumps({'lead_rhythm_split':{'model':'stub'}}))
                return result
            def drums(source,stage,cache):
                self.assertEqual(source.name,'drums.flac')
                settings=json.loads((stage/'separation.json').read_text())
                result=[]
                for i,name in enumerate(DRUM_STEMS):
                    p=stage/f'{name}.flac';sf.write(p,np.ones((44100,2))*(i+1)*.01,44100);result.append(p)
                settings['drum_split']={'model':'stub'}
                (stage/'separation.json').write_text(json.dumps(settings))
                return result
            with mock.patch.dict('sys.modules',{'torch':mock.Mock()}), mock.patch.object(pipeline,'require_runtime'), mock.patch.object(pipeline,'_run_demucs',side_effect=demucs), mock.patch.object(pipeline,'_run_guitar_split',side_effect=guitar), mock.patch('unweave.audio.drum_split.split_drums',side_effect=drums):
                result=pipeline.separate(str(source),out,cache=root/'cache',stems=['kick','lead'],group=['snare'],split_guitar=True,split_drums=True)
            self.assertEqual({p.name for p in result},{'kick.flac','lead.flac','other.flac'})
            self.assertFalse((out/'drums.flac').exists())
            self.assertFalse((out/'snare.flac').exists())
            settings=json.loads((out/'separation.json').read_text())
            self.assertIn('lead_rhythm_split',settings)
            self.assertIn('drum_split',settings)
            audio,_=sf.read(out/'other.flac')
            np.testing.assert_allclose(audio,.02,atol=5e-5)
