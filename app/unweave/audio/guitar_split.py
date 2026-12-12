"""Reference-free lead guitar inference with the tested listra92 checkpoint."""
import contextlib
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
from time import perf_counter
from .model_cache import ARTIFACTS, DRYPAINT_MODEL, cached_download
from .output_files import validate_outputs
from .pipeline import parse_trim
from ..tools import cpu_threads

MODEL_URL = ('https://huggingface.co/noblebarkrr/mvsepless_resources/resolve/main/'
             'mel_band_roformer/mbr_lead_rhythm_guitar_listra92.ckpt')
MODEL_SHA256 = 'b3c47bca33609ca1ba0bb2d2076410bfd1eb941b051b72afc1f3e24d12b17eef'

GUITAR_SPLIT_MODELS = ('listra92', 'drypaint')


def checkpoint(cache):
    destination = cache.expanduser().resolve() / 'lead_rhythm_listra92.ckpt'
    return cached_download(MODEL_URL, destination, MODEL_SHA256)


# Each end of a section is faded over this long so the cut makes no click.
EDGE_FADE_SECONDS = 0.005


def section_gain(frames: int, fade: int, fade_in: bool, fade_out: bool):
    """Gain applied to the section before the split: 1 inside, ramping at a cut end."""
    import numpy as np
    gain = np.ones(frames, dtype='float32')
    length = min(fade, frames)
    if length > 0:
        if fade_in:
            gain[:length] = np.linspace(0, 1, length, dtype='float32')
        if fade_out:
            gain[-length:] = np.linspace(1, 0, length, dtype='float32')
    return gain


def mute_section(guitar, start_frame: int, gain):
    """Leave a hole in the guitar where the split section was taken out, with the
    opposite fade at its ends. Lead and rhythm add up to the section times `gain`, so
    the guitar plus both of them plays back as the original guitar."""
    guitar = guitar.copy()
    guitar[start_frame:start_frame + len(gain)] *= (1 - gain)[:, None]
    return guitar


def infer_chunks(torch, model, mix, device, *, label="Lead/Rhythm Guitar", progress="Guitar split", chunk=132300):
    if device.type == 'cuda':
        torch.cuda.reset_peak_memory_stats(device)
        # Keep the song, blending and accumulators on the host. Only one
        # three-second FP32 chunk and the model live on the device at a time.
        model.to(device)
    # Same batch-one overlap/add procedure as the tested MSST generic demix.
    step, fade = chunk // 2, chunk // 10
    length = len(mix)
    audio = torch.from_numpy(mix.T.copy())
    padded = length > 2 * step
    if padded:
        audio = torch.nn.functional.pad(audio, (step, step), mode='reflect')
    result = torch.zeros_like(audio)
    counter = torch.zeros(audio.shape[-1])
    window = torch.ones(chunk)
    window[:fade] = torch.linspace(0, 1, fade)
    window[-fade:] = torch.linspace(1, 0, fade)
    from .device_pass import log_device
    log_device(label, device)
    device_name = torch.cuda.get_device_name(device) if device.type == 'cuda' else 'CPU'
    if progress == 'Guitar split':
        print(f'Splitting guitar into lead and rhythm · 50% overlap · {device_name}', file=sys.stderr, flush=True)
    else:
        print(f'Separating vocal ambience · 50% overlap · {device_name}', file=sys.stderr, flush=True)
    started = perf_counter()
    with torch.inference_mode():
        for start in range(0, audio.shape[-1], step):
            part = audio[:, start:start + chunk]
            size = part.shape[-1]
            part = torch.nn.functional.pad(part, (0, chunk-size), mode='reflect' if size > chunk//2 else 'constant')
            prediction = model(part[None].to(device))[0, ..., :size].cpu()
            blend = window.clone()
            if start == 0:
                blend[:fade] = 1
            elif start + step >= audio.shape[-1]:
                blend[-fade:] = 1
            result[:, start:start+size] += prediction * blend[:size]
            counter[start:start+size] += blend[:size]
            print(f'{progress} {min(100, round((start+step)/audio.shape[-1]*100))}%', file=sys.stderr, flush=True)
        result /= counter
    if padded:
        result = result[:, step:-step]
    lead = result.numpy().T
    if lead.shape != mix.shape or not torch.isfinite(result).all().item():
        raise RuntimeError(f'{label} produced invalid audio.')
    return lead, {
        'device': device.type, 'device_name': device_name,
        'inference_seconds': round(perf_counter() - started, 3),
        'peak_vram_mib': (round(torch.cuda.max_memory_allocated(device) / 2**20, 1)
                          if device.type == 'cuda' else None),
    }


def _infer(torch, model, mix, device):
    return infer_chunks(torch, model, mix, device)


def _infer_with_fallback(torch, model, mix, requested, fallback_reason=None):
    attempt = {}
    if requested == 'cuda' and fallback_reason is None:
        if torch.cuda.is_available():
            # Prefer the GTX 1060 for this experiment on multi-GPU systems.
            index = next((i for i in range(torch.cuda.device_count())
                          if 'GTX 1060' in torch.cuda.get_device_name(i)), 0)
            device = torch.device('cuda', index)
            cuda_started = perf_counter()
            try:
                lead, report = _infer(torch, model, mix, device)
            except RuntimeError as error:
                # Retry only this inference on a fresh CPU result. The exception
                # scope ends before the retry, releasing tensors in its traceback.
                fallback_reason = str(error) or type(error).__name__
            else:
                return lead, report
            attempt['cuda_attempt_seconds'] = round(perf_counter() - cuda_started, 3)
            with contextlib.suppress(RuntimeError):
                attempt['cuda_attempt_peak_mib'] = round(torch.cuda.max_memory_allocated(device) / 2**20, 1)
            print(f'CUDA failed after {attempt["cuda_attempt_seconds"]:.2f}s: {fallback_reason}',
                  file=sys.stderr, flush=True)
            model.cpu()
            torch.cuda.empty_cache()
        else:
            fallback_reason = 'CUDA is unavailable in this PyTorch runtime.'
    if fallback_reason:
        print(f'Falling back to CPU: {fallback_reason}', file=sys.stderr, flush=True)
    lead, report = _infer(torch, model, mix, torch.device('cpu'))
    if fallback_reason:
        report.update(attempt, fallback_reason=fallback_reason)
    return lead, report


def _infer_drypaint(torch, mix, cache, device):
    from audio_separator.separator.uvr_lib_v5.demucs.htdemucs import HTDemucs

    class ComplementaryLead(HTDemucs):
        def forward(self, audio):
            lead, rhythm = super().forward(audio).unbind(dim=1)
            return (lead + (audio - rhythm)) * 0.5

    url, digest = ARTIFACTS[DRYPAINT_MODEL]
    weights = cached_download(url, cache / DRYPAINT_MODEL, digest)
    config_path = Path(__file__).resolve().parents[1] / 'vendor' / 'demucs' / 'drypaint.json'
    options = json.loads(config_path.read_text(encoding='utf-8'))
    model = ComplementaryLead(**options)
    model.load_state_dict(torch.load(weights, map_location='cpu', weights_only=True), strict=True)
    reference = mix.mean(axis=1)
    mean, scale = float(reference.mean()), max(float(reference.std()), 1e-8)
    # Keep the overlap/add buffers on the host, as in the Listra92 pass.
    dry, _ = infer_chunks(torch, model.eval(), (mix - mean) / scale, device, label='Drypaint HTDemucs')
    return dry * scale + mean * 0.5


def split_guitar(source: Path, output: Path, cache: Path, trim=None,
                 replace_source: bool = False, *, device='cpu', benchmark=False,
                 fallback_reason=None, strict_cuda=False, model_id='listra92') -> list[Path]:
    """Split `source` into lead.flac and rhythm.flac in `output`.

    With `replace_source`, the split also updates the guitar stem it came from, which
    must then sit in `output`: a split of the whole stem removes it, since lead and
    rhythm add back up to it, and a section split mutes that section of it."""
    source = source.expanduser().resolve()
    output = output.expanduser().resolve()
    if not source.is_file():
        raise ValueError('Separate the guitar track first.')
    if replace_source and source.parent != output:
        raise ValueError('Replacing the guitar stem needs it inside the output folder.')
    paths = [output/'lead.flac', output/'rhythm.flac']
    settings_path = output/'separation.json'
    validate_outputs(source, paths + [settings_path])
    settings = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError('Separation settings must contain a JSON object.')
    saved = settings.get('trim')
    base = 0.0
    if isinstance(saved, dict):
        value = saved.get('start', 0)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
            base = float(value)
    try:
        import numpy as np
        import soundfile as sf
        import torch
    except ImportError as error:
        raise RuntimeError('Install guitar splitting support: pip install -e ".[guitars]"') from error
    info = sf.info(source)
    duration = info.frames / info.samplerate
    local_trim = parse_trim(trim, duration, 2.0) if trim is not None else None
    fade_in = local_trim is not None and local_trim[0] > 0.0005
    fade_out = local_trim is not None and local_trim[1] < duration - 0.0005
    # A range that spans the whole stem is the whole stem: nothing is cut off.
    whole = not (fade_in or fade_out)
    start_frame, gain = 0, None
    if local_trim is not None:
        start_frame = round(local_trim[0] * info.samplerate)
        frames = min(info.frames - start_frame, round((local_trim[1] - local_trim[0]) * info.samplerate))
        mix, sr = sf.read(source, dtype='float32', always_2d=True,
                          start=start_frame, frames=max(0, frames))
        gain = section_gain(len(mix), round(EDGE_FADE_SECONDS * info.samplerate), fade_in, fade_out)
        mix *= gain[:, None]
    else:
        mix, sr = sf.read(source, dtype='float32', always_2d=True)
    if sr != 44100 or mix.shape[1] != 2 or len(mix) == 0 or not np.isfinite(mix).all():
        raise ValueError('Guitar splitting requires a nonempty, finite stereo 44.1 kHz guitar stem.')
    if model_id not in GUITAR_SPLIT_MODELS:
        raise ValueError('Choose Listra92 or Drypaint for the guitar split.')
    if benchmark and model_id != 'listra92':
        raise ValueError('The guitar benchmark uses the Listra92 model.')
    torch.set_num_threads(cpu_threads())
    torch.manual_seed(42)
    if model_id == 'drypaint':
        from .device_pass import torch_device
        lead = _infer_drypaint(torch, mix, cache, torch_device(device))
        digest = ARTIFACTS[DRYPAINT_MODEL][1]
    else:
        from ..vendor.roformer.mel_band_roformer import MelBandRoformer
        weights = checkpoint(cache)
        config = json.loads((Path(__file__).resolve().parents[1] / 'vendor/roformer/lead_rhythm.json').read_text(encoding='utf-8'))
        config['multi_stft_resolutions_window_sizes'] = tuple(config['multi_stft_resolutions_window_sizes'])
        with contextlib.redirect_stdout(sys.stderr):
            model = MelBandRoformer(**config)
            model.load_state_dict(torch.load(weights, map_location='cpu', weights_only=True), strict=True)
            model.eval()
        if strict_cuda:
            from .device_pass import torch_device
            lead, report = _infer(torch, model, mix, torch_device(device))
        else:
            lead, report = _infer_with_fallback(torch, model, mix, device, fallback_reason)
        digest = MODEL_SHA256
    output.mkdir(parents=True, exist_ok=True)
    settings['lead_rhythm_split'] = {'model': model_id, 'sha256': digest, 'overlap': 0.5}
    if benchmark:
        settings['guitar_benchmark'] = {
            **report, 'requested': device, 'torch_version': str(torch.__version__),
            'cuda_version': torch.version.cuda, 'threads': torch.get_num_threads(),
            'duration_seconds': round(len(mix) / sr, 3),
            'source_start_seconds': round(start_frame / sr, 3),
            'input_sha256': hashlib.sha256(mix.tobytes()).hexdigest(),
            'model_sha256': MODEL_SHA256,
        }
    if local_trim is not None:
        settings['lead_rhythm_split']['trim'] = {
            'start': round(base + local_trim[0], 3),
            'end': round(base + local_trim[1], 3),
        }
    if replace_source:
        # Tells the project listing whether the guitar stem left behind still belongs
        # on screen (a muted one does) or predates this rule.
        settings['lead_rhythm_split']['guitar'] = 'removed' if whole else 'muted'
    with tempfile.TemporaryDirectory(prefix='.guitar-split-', dir=output) as temporary:
        stage = Path(temporary)
        # 24-bit: FLAC has no float format, and soundfile would default to 16-bit.
        sf.write(stage/paths[0].name, lead, sr, subtype='PCM_24')
        sf.write(stage/paths[1].name, mix-lead, sr, subtype='PCM_24')
        (stage/settings_path.name).write_text(json.dumps(settings, indent=2)+'\n', encoding='utf-8')
        if replace_source and not whole:
            guitar, _ = sf.read(source, dtype='float32', always_2d=True)
            sf.write(stage/source.name, mute_section(guitar, start_frame, gain), sr, subtype=info.subtype)
        validate_outputs(source, paths + [settings_path])
        for path in paths + [settings_path]:
            (stage/path.name).replace(path)
        if replace_source and not whole:
            (stage/source.name).replace(source)
    if replace_source and whole:
        source.unlink()
    return [path.resolve() for path in paths]
