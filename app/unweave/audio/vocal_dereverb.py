"""Local reverberation separation using the shared vocal model catalog."""

import contextlib
import json
import logging
from pathlib import Path
import sys
import subprocess
import tempfile
from urllib.parse import unquote
from uuid import uuid4

from .device_pass import log_device, torch_device
from .model_cache import DEREVERB_MDX, cached_download, create_separator
from .output_files import validate_outputs

_CATALOG_PATH = Path(__file__).resolve().parents[1] / 'vendor' / 'roformer' / 'dereverb_models.json'
MODEL_SPECS = json.loads(_CATALOG_PATH.read_text(encoding='utf-8'))
MODELS = {key: spec['label'] for key, spec in MODEL_SPECS.items()}
VOCAL_LEAVES = ('vocals-dry', 'vocals-ambience')


def vocal_model(value):
    if not isinstance(value, str) or value not in MODELS:
        raise ValueError('Choose an available vocal dereverb model.')
    return value


def _dry_prediction(torch, mix, cache, output, model, device):
    if model == 'mdx23c':
        separator = create_separator(
            output_dir=str(output), model_file_dir=str(cache), device=device,
            log_level=logging.WARNING, mdxc_params={'batch_size': 1, 'overlap': 4},
        )
        separator.load_model(DEREVERB_MDX)
        engine = separator.model_instance
        log_device(MODELS[model], engine.torch_device)
        print("Separating vocal ambience", file=sys.stderr, flush=True)
        with torch.inference_mode():
            stems = engine.demix(mix.T.copy())
        # Project the two model estimates onto the original mixture so the
        # exported pair recombines even when the independent predictions differ.
        return (stems['dry'].T + (mix - stems['other'].T)) * 0.5

    from .guitar_split import infer_chunks

    spec = MODEL_SPECS[model]
    if spec['architecture'] == 'bs':
        from audio_separator.separator.uvr_lib_v5.roformer.bs_roformer import BSRoformer as Network
    else:
        from ..vendor.roformer.mel_band_roformer import MelBandRoformer as Network

    url = spec['url']
    weights = cached_download(url, cache / unquote(url.rsplit('/', 1)[1]), spec['sha256'])
    config = spec['options']
    if isinstance(config, str):
        config = MODEL_SPECS[config]['options']
    options = {key: tuple(value) if isinstance(value, list) else value for key, value in config.items()}
    network = Network(**options)
    state = torch.load(weights, map_location='cpu', weights_only=True)
    if 'state_dict' in state:
        state = state['state_dict']
    network.load_state_dict(state, strict=True)
    del state
    if spec['mono']:
        # The Room checkpoint is natively mono. The Mel-Band Mono checkpoint
        # uses a two-channel network, so give it the same downmix on both inputs.
        model_input = mix.mean(axis=1, keepdims=True, dtype=mix.dtype)
        if options['stereo']:
            model_input = model_input.repeat(2, axis=1)
    else:
        model_input = mix
    hop = options['stft_hop_length']
    chunk = (132300 // (2 * hop)) * (2 * hop)
    dry, _ = infer_chunks(torch, network.eval(), model_input, torch_device(device),
                            label=MODELS[model], progress='Vocal dereverb', chunk=chunk)
    return dry.mean(axis=1, keepdims=True, dtype=dry.dtype) if spec['mono'] else dry


def _read_audio(source, output):
    import soundfile as sf

    try:
        return sf.read(source, dtype='float32', always_2d=True)
    except (RuntimeError, OSError):
        from ..tools import ensure_ffmpeg_on_path, MISSING_FFMPEG
        if not ensure_ffmpeg_on_path():
            raise RuntimeError(MISSING_FFMPEG) from None
        with tempfile.TemporaryDirectory(prefix='.ambience-input-', dir=output) as temporary:
            decoded = Path(temporary) / 'input.wav'
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(source),
                            '-map', '0:a:0', '-c:a', 'pcm_f32le', str(decoded)], check=True)
            return sf.read(decoded, dtype='float32', always_2d=True)


def _resample(audio, incoming, outgoing):
    from math import gcd
    from scipy.signal import resample_poly

    divisor = gcd(incoming, outgoing)
    return resample_poly(audio, outgoing // divisor, incoming // divisor, axis=0)


def split_vocals(source, output, cache, model, *, device='cpu'):
    import numpy as np
    import soundfile as sf
    import torch
    from ..tools import cpu_threads

    vocal_model(model)
    cache.mkdir(parents=True, exist_ok=True)
    generation = uuid4().hex
    paths = [output / f'{stem}--{model}--{generation}.wav' for stem in VOCAL_LEAVES]
    settings_path = output / 'separation.json'
    validate_outputs(source, [*paths, settings_path])
    settings = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError('Separation settings must contain a JSON object.')
    from .vocal_results import file_signature, reusable_results
    source_signature = file_signature(source)
    results = reusable_results(source, settings, output)
    mix, sr = _read_audio(source, output)
    if mix.shape[1] not in (1, 2) or not len(mix) or not np.isfinite(mix).all():
        raise ValueError('Ambience separation requires nonempty, finite mono or stereo audio.')
    model_mix = _resample(mix, sr, 44100) if sr != 44100 else mix
    if mix.shape[1] == 1:
        model_mix = model_mix.repeat(2, axis=1)
    torch.set_num_threads(cpu_threads())
    with contextlib.redirect_stdout(sys.stderr):
        dry = _dry_prediction(torch, model_mix, cache, output, model, device)
    channels = 1 if MODEL_SPECS[model]['mono'] else 2
    if dry.shape != (len(model_mix), channels) or not np.isfinite(dry).all():
        raise RuntimeError('Ambience separation produced invalid audio.')
    if mix.shape[1] == 1:
        dry = dry.mean(axis=1, keepdims=True, dtype=dry.dtype)
    if sr != 44100:
        dry = _resample(dry, 44100, sr)[:len(mix)]
    if source_signature != file_signature(source):
        raise ValueError('The vocal stem changed while processing. Run vocal dereverb again.')
    result = {'model': model, 'device': device, 'generation': generation, 'source': source_signature,
              'audio': [len(mix), sr, mix.shape[1]]}
    settings['vocal_dereverb'] = result
    settings['vocal_dereverb_results'] = {**results, model: result}
    with tempfile.TemporaryDirectory(prefix='.vocal-dereverb-', dir=output) as temporary:
        stage = Path(temporary)
        # Float WAV preserves peaks and complementary gain without clipping.
        for path, signal in zip(paths, (dry, mix - dry)):
            sf.write(stage / path.name, signal, sr, subtype='FLOAT')
        result['files'] = [file_signature(stage / path.name) for path in paths]
        (stage / settings_path.name).write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
        validate_outputs(source, [*paths, settings_path])
        for path in [*paths, settings_path]:
            (stage / path.name).replace(path)
    return paths
