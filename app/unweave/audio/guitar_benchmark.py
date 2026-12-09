"""Run comparison jobs in the Pascal runtime verified by the Windows CUDA probe."""

import os
from pathlib import Path
import subprocess
import sys

from .guitar_split import split_guitar

# These match the Python 3.11 runtime from the GTX 1060 compatibility test.
PASCAL_TORCH = '2.7.1+cu118'
DEPENDENCIES = (
    'numpy==1.26.4', 'soundfile>=0.12,<1', 'librosa==0.11.0',
    'beartype>=0.18,<1', 'einops>=0.8,<1', 'audioread>=3,<4', 'packaging',
    'rotary-embedding-torch>=0.8,<0.9',
)
CHECK_IMPORTS = (
    "import numpy,soundfile,beartype,einops,audioread,packaging,torch,rotary_embedding_torch; "
    "from librosa import filters; filters.mel(sr=44100,n_fft=2048); "
)


def _pascal_runtime():
    appdata = os.environ.get('LOCALAPPDATA')
    if sys.platform == 'win32' and appdata:
        python = Path(appdata) / 'Unweave-CUDA-Test' / 'python.exe'
        if python.is_file():
            return python
    return None


def run_guitar_benchmark(source, output, cache, trim, device):
    python = _pascal_runtime()
    fallback = None
    env = dict(os.environ, PYTHONNOUSERSITE='1', PYTHONIOENCODING='utf-8')
    if python:
        version = subprocess.run(
            [str(python), '-I', '-c', "from importlib.metadata import version; print(version('torch'))"],
            env=env, capture_output=True, text=True, encoding='utf-8',
        )
        if version.returncode or version.stdout.strip() != PASCAL_TORCH:
            python = None
            if device == 'cuda':
                fallback = f'The stage 1 runtime does not contain PyTorch {PASCAL_TORCH}.'
    if python:
        probe = [str(python), '-I', '-c', CHECK_IMPORTS]
        if subprocess.run(probe, env=env, capture_output=True).returncode:
            print('Downloading guitar benchmark dependencies for the CUDA test runtime…',
                  file=sys.stderr, flush=True)
            subprocess.run([str(python), '-I', '-m', 'pip', 'install', '--only-binary=:all:',
                            '--index-url', 'https://pypi.org/simple', f'torch=={PASCAL_TORCH}', *DEPENDENCIES],
                           env=env, check=True, stdout=sys.stderr)
            subprocess.run(probe, env=env, check=True, stdout=sys.stderr)
        # The installed app is a sibling of its own Python, not of the CUDA
        # Python. Load this exact source tree without merging either package dir.
        bootstrap = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('unweave',run_name='__main__')"
        command = [str(python), '-I', '-X', 'faulthandler', '-c', bootstrap,
                   str(Path(__file__).resolve().parents[2]), 'split-guitar',
                   '--file', str(source), '--output', str(output), '--cache', str(cache),
                   '--benchmark-device', device, '--local-runtime']
        if trim:
            command += ['--start', str(trim[0]), '--end', str(trim[1])]
        subprocess.run(command, env=env, check=True, stdout=sys.stderr)
        return [output / name for name in ('lead.flac', 'rhythm.flac')]

    if sys.platform == 'win32' and device == 'cuda' and fallback is None:
        fallback = 'The stage 1 Pascal Python runtime was not found in Unweave-CUDA-Test.'
    return split_guitar(source, output, cache, trim, device=device, benchmark=True,
                        fallback_reason=fallback)
