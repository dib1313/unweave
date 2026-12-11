"""Local reverberation separation for an already extracted vocal stem."""

import contextlib
import json
import logging
from pathlib import Path
import sys
import tempfile

from .device_pass import log_device, torch_device
from .model_cache import DEREVERB_MDX, cached_download, create_separator
from .output_files import validate_outputs

MODELS = {
    'anvuew': 'Anvuew Less Aggressive',
    'sucial': 'Sucial Dereverb-Echo Fused',
    'mdx23c': 'MDX23C Dereverb',
}
VOCAL_LEAVES = ('vocals-dry', 'vocals-ambience')
ROFORMERS = {
    'anvuew': (
        'https://huggingface.co/anvuew/dereverb_mel_band_roformer/resolve/cef05ad2b5b3145ea5c149d3ad5d1f8439b34d06/dereverb_mel_band_roformer_less_aggressive_anvuew_sdr_18.8050.ckpt',
        '0db8f1b41c00cead1112e967262a12802fd32e76c0c3a8eb207e772bae25d07b'),
    'sucial': (
        'https://huggingface.co/Sucial/Dereverb-Echo_Mel_Band_Roformer/resolve/9c83bf27196213e6107cf0de5ff2d06d56a46876/dereverb_echo_mbr_fused_0.5_v2_0.25_big_0.25_super.ckpt',
        '1596b1063238f487d54a0510a8c92cb28c000c803a271dd618ac49efc99ef3f7'),
}


def vocal_model(value):
    if not isinstance(value, str) or value not in MODELS:
        raise ValueError('Choose Anvuew, Sucial or MDX23C for vocal dereverb.')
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

    from .guitar_split import infer_roformer
    from ..vendor.roformer.mel_band_roformer import MelBandRoformer

    url, digest = ROFORMERS[model]
    weights = cached_download(url, cache / url.rsplit('/', 1)[1], digest)
    config = Path(__file__).resolve().parents[1] / 'vendor' / 'roformer' / f'dereverb_{model}.json'
    options = json.loads(config.read_text(encoding='utf-8'))
    options['multi_stft_resolutions_window_sizes'] = tuple(options['multi_stft_resolutions_window_sizes'])
    network = MelBandRoformer(**options)
    network.load_state_dict(torch.load(weights, map_location='cpu', weights_only=True), strict=True)
    dry, _ = infer_roformer(torch, network.eval(), mix, torch_device(device),
                            label=MODELS[model], progress='Vocal dereverb')
    return dry


def split_vocals(source, output, cache, model, *, device='cpu'):
    import numpy as np
    import soundfile as sf
    import torch
    from ..tools import cpu_threads

    vocal_model(model)
    cache.mkdir(parents=True, exist_ok=True)
    paths = [output / f'{stem}.wav' for stem in VOCAL_LEAVES]
    settings_path = output / 'separation.json'
    validate_outputs(source, [*paths, settings_path])
    settings = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError('Separation settings must contain a JSON object.')
    mix, sr = sf.read(source, dtype='float32', always_2d=True)
    if sr != 44100 or mix.shape[1] != 2 or not len(mix) or not np.isfinite(mix).all():
        raise ValueError('Vocal dereverb requires a nonempty, finite stereo 44.1 kHz vocal stem.')
    torch.set_num_threads(cpu_threads())
    with contextlib.redirect_stdout(sys.stderr):
        dry = _dry_prediction(torch, mix, cache, output, model, device)
    if dry.shape != mix.shape or not np.isfinite(dry).all():
        raise RuntimeError('Vocal dereverb produced invalid audio.')
    settings['vocal_dereverb'] = {'model': model, 'device': device}
    with tempfile.TemporaryDirectory(prefix='.vocal-dereverb-', dir=output) as temporary:
        stage = Path(temporary)
        # Float WAV preserves peaks and complementary gain without clipping.
        for path, signal in zip(paths, (dry, mix - dry)):
            sf.write(stage / path.name, signal, sr, subtype='FLOAT')
        (stage / settings_path.name).write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
        validate_outputs(source, [*paths, settings_path])
        for path in [*paths, settings_path]:
            (stage / path.name).replace(path)
    return paths
