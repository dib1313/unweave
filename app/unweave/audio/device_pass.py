"""Select and isolate the device for each model pass."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

MODES = ('auto', 'cpu', 'cuda')
PASSES = ('separation', 'guitar', 'drums', 'dereverb')
PASCAL_TORCH = '2.7.1+cu118'
PASCAL_VISION = '0.22.1+cu118'


def device_modes(value=None):
    if value is None:
        return dict.fromkeys(PASSES, 'auto')
    if not isinstance(value, dict) or any(key not in PASSES or mode not in MODES
                                          for key, mode in value.items()):
        raise ValueError('Choose Auto, CPU or NVIDIA GPU for each model.')
    return {key: value.get(key, 'auto') for key in PASSES}


def torch_device(kind):
    import torch

    if kind == 'cpu':
        return torch.device('cpu')
    if not torch.version.cuda or not torch.cuda.is_available():
        raise RuntimeError('CUDA is unavailable in this PyTorch runtime.')
    index = next((i for i in range(torch.cuda.device_count())
                  if 'GTX 1060' in torch.cuda.get_device_name(i)), 0)
    torch.cuda.set_device(index)
    return torch.device('cuda', index)


def log_device(label, device):
    name = 'CPU'
    if device.type == 'cuda':
        import torch
        name = f'NVIDIA GPU (CUDA) — {torch.cuda.get_device_name(device)}'
    print(f'Device | {label}: {name}', file=sys.stderr, flush=True)


def _windows_python(kind, env, model=None):
    appdata = os.environ.get('LOCALAPPDATA')
    if not appdata:
        return sys.executable
    python = Path(appdata) / 'Unweave-CUDA-Test' / 'python.exe'
    if not python.is_file():
        return sys.executable
    probe = "from importlib.metadata import version; assert version('torch') == " + repr(PASCAL_TORCH)
    if subprocess.run([str(python), '-I', '-c', probe], env=env).returncode:
        raise RuntimeError(f'The Pascal runtime needs PyTorch {PASCAL_TORCH}.')
    cuda_check = 'import torch; assert torch.cuda.is_available(), "NVIDIA CUDA is unavailable"'
    if subprocess.run([str(python), '-I', '-c', cuda_check], env=env).returncode:
        raise RuntimeError('NVIDIA CUDA is unavailable in the Pascal runtime.')
    if kind == 'dereverb':
        from .vocal_dereverb import MODEL_SPECS
        architecture = MODEL_SPECS[model]['architecture']
    else:
        architecture = None
    if (kind == 'guitar' and model != 'drypaint') or architecture == 'mel':
        imports = 'import soundfile,numpy,beartype,einops,rotary_embedding_torch; from librosa import filters; filters.mel(sr=44100,n_fft=2048)'
        packages = ['numpy>=1.26', 'soundfile>=0.12', 'librosa==0.11.0', 'beartype>=0.18.5,<0.19',
                    'einops>=0.8', 'rotary-embedding-torch>=0.6.1,<0.7', 'audioread>=3']
    else:
        imports = "from importlib.metadata import version; assert version('audio-separator') == '0.48.0'; import audioread,onnx2torch; from audio_separator.separator import Separator"
        packages = ['audio-separator==0.48.0', 'onnxruntime>=1.17,<2',
                    f'torchvision=={PASCAL_VISION}', 'audioread>=3']
    check = [str(python), '-I', '-c', imports]
    if subprocess.run(check, env=env, capture_output=True).returncode:
        print('Downloading CUDA model dependencies…', file=sys.stderr, flush=True)
        subprocess.run([str(python), '-I', '-m', 'pip', 'install', '--only-binary=:all:',
                        '--index-url', 'https://pypi.org/simple',
                        '--extra-index-url', 'https://download.pytorch.org/whl/cu118',
                        f'torch=={PASCAL_TORCH}', *packages], env=env, check=True, stdout=sys.stderr)
        subprocess.run(check, env=env, check=True, stdout=sys.stderr)
    return str(python)


def _local(kind, source, output, cache, device, model=None, trim=None, replace_source=False):
    if kind == 'separation':
        from .pipeline import _run_demucs
        return _run_demucs(model, source, output, cache, device=device)
    if kind == 'guitar':
        from .guitar_split import split_guitar
        paths = split_guitar(source, output, cache, trim, replace_source, device=device,
                             strict_cuda=True, model_id=model or 'listra92')
    elif kind == 'dereverb':
        from .vocal_dereverb import split_vocals
        paths = split_vocals(source, output, cache, model, device=device)
        return {path.stem.split('--', 1)[0]: path for path in paths}
    else:
        from .drum_split import split_drums
        paths = split_drums(source, output, cache, device=device)
    return {path.stem: path for path in paths}


def _cuda_pass(kind, source, output, cache, model, trim, replace_source):
    env = dict(os.environ, PYTHONNOUSERSITE='1', PYTHONIOENCODING='utf-8')
    python = _windows_python(kind, env, model) if sys.platform == 'win32' else sys.executable
    bootstrap = ("import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
                 "runpy.run_module('unweave.audio.device_pass',run_name='__main__')")
    with tempfile.TemporaryDirectory(prefix='.cuda-pass-', dir=output) as temporary:
        stage = Path(temporary)
        input_file = source
        if replace_source:
            input_file = stage / source.name
            shutil.copyfile(source, input_file)
        settings = output / 'separation.json'
        if settings.is_file() and kind != 'separation':
            if settings.is_symlink():
                raise ValueError('Separation settings must be a regular file.')
            shutil.copyfile(settings, stage / settings.name)
        command = [python, '-I', '-X', 'faulthandler', '-c', bootstrap,
                   str(Path(__file__).resolve().parents[2]), kind,
                   str(input_file), str(stage), str(cache)]
        if model:
            command.extend(['--model', model])
        if trim:
            command.extend(['--trim', str(trim[0]), str(trim[1])])
        if replace_source:
            command.append('--replace-source')
        last_error = None
        names = None
        # Keep descendants in the queue worker's process group so Cancel stops them.
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env=env, text=True, encoding='utf-8', errors='replace') as worker:
            for line in worker.stdout:
                if line.startswith('Model pass result: '):
                    names = json.loads(line.removeprefix('Model pass result: '))
                else:
                    if line.startswith('Model pass failed: '):
                        last_error = line.strip().removeprefix('Model pass failed: ')
                    print(line, file=sys.stderr, end='', flush=True)
            code = worker.wait()
        if code or not names:
            raise RuntimeError(last_error or f'CUDA worker exited with code {code}.')
        paths = {Path(name).stem: stage / Path(name).name for name in names}
        if any(not p.is_file() or p.stat().st_size <= 44 for p in paths.values()):
            raise RuntimeError('CUDA worker did not produce the expected audio files.')
        # Commit only a successful worker. Publish errors must not trigger a rerun.
        from .output_files import validate_outputs
        destinations = [output / path.name for path in paths.values()]
        if (stage / settings.name).is_file():
            destinations.append(settings)
        validate_outputs(source, destinations)
        if kind == 'dereverb':
            paths = {key.split('--', 1)[0]: path for key, path in paths.items()}
            from .pipeline import _read_settings
            from .vocal_results import file_signature, reusable_results
            stage_settings = stage / settings.name
            data = _read_settings(stage_settings)
            if data['vocal_dereverb']['source'] != file_signature(source):
                raise ValueError('The vocal stem changed while processing. Run vocal dereverb again.')
            previous = reusable_results(source, _read_settings(settings), output)
            data['vocal_dereverb_results'] = {**previous, **data['vocal_dereverb_results']}
            stage_settings.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        for path in paths.values():
            path.replace(output / path.name)
        if (stage / settings.name).is_file():
            (stage / settings.name).replace(settings)
        if replace_source:
            if input_file.is_file():
                input_file.replace(source)
            else:
                source.unlink()
        return {key: output / path.name for key, path in paths.items()}


def run_pass(kind, source, output, cache, mode='auto', *, model=None, trim=None,
             replace_source=False):
    if mode not in MODES:
        raise ValueError('Unknown device mode.')
    source, output, cache = (Path(p).expanduser().resolve() for p in (source, output, cache))
    if replace_source and (kind != 'guitar' or source.parent != output):
        raise ValueError('Replacing the guitar stem needs it inside the output folder.')
    if kind == 'drums':
        from .pipeline import DRUM_LEAF_STEMS
        if any((output / f'{name}{ext}').exists()
               for name in DRUM_LEAF_STEMS for ext in ('.flac', '.wav')):
            raise ValueError('This project already contains drum pieces.')
    output.mkdir(parents=True, exist_ok=True)
    label = model or {'guitar': 'Lead/Rhythm Guitar', 'drums': 'DrumSep'}[kind]
    if mode != 'cpu':
        print(f'Device | {label}: trying NVIDIA GPU (CUDA)', file=sys.stderr, flush=True)
        try:
            return _cuda_pass(kind, source, output, cache, model, trim, replace_source)
        except (RuntimeError, subprocess.CalledProcessError) as error:
            print(f'Device | {label}: GPU failed — {error}', file=sys.stderr, flush=True)
            if mode == 'cuda':
                raise
            print(f'Device | {label}: retrying this pass on CPU', file=sys.stderr, flush=True)
    return _local(kind, source, output, cache, 'cpu', model, trim, replace_source)


def _main():
    parser = argparse.ArgumentParser()
    parser.add_argument('kind', choices=PASSES)
    for field in ('source', 'output', 'cache'):
        parser.add_argument(field, type=Path)
    parser.add_argument('--model')
    parser.add_argument('--trim', type=float, nargs=2)
    parser.add_argument('--replace-source', action='store_true')
    args = parser.parse_args()
    from ..tools import cpu_threads
    try:
        import torch
        torch.set_num_threads(cpu_threads())
        torch_device('cuda')
        paths = _local(args.kind, args.source, args.output, args.cache, 'cuda',
                       args.model, args.trim, args.replace_source)
    except Exception as error:
        print(f'Model pass failed: {type(error).__name__}: {error}', file=sys.stderr, flush=True)
        return 1
    print('Model pass result: ' + json.dumps([p.name for p in paths.values()]), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(_main())
