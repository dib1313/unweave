"""Resolve the saved output pair for a particular version of a vocal stem."""

from pathlib import Path
import re

from ..fsutil import is_link_like
from .vocal_dereverb import MODEL_SPECS, VOCAL_LEAVES

ORIGINAL_TRACK = "__original__"


def file_signature(file: Path):
    try:
        if not is_link_like(file) and file.is_file():
            stat = file.stat()
            return [file.name, stat.st_size, stat.st_mtime_ns]
    except OSError:
        pass
    return None


def result_files(record: dict) -> tuple[str, str]:
    generation = record.get('generation')
    suffix = f"--{record['model']}--{generation}" if generation else ''
    dry, ambience = ("ambience-dry", "ambience-wet") if record.get("track") else VOCAL_LEAVES
    return f'{dry}{suffix}.wav', f'{ambience}{suffix}.wav'


def reusable_results(source: Path, settings: dict, directory: Path | None = None, *, track=None) -> dict:
    """Check names and file versions without loading audio during library scans."""
    directory = directory if directory is not None else source.parent
    signature = file_signature(source)
    if not signature:
        return {}
    if track is None:
        raw = settings.get('vocal_dereverb_results')
    else:
        entries = settings.get('track_dereverb')
        state = entries.get(track) if isinstance(entries, dict) else None
        raw = state.get('results') if isinstance(state, dict) else None
    results = {}
    if isinstance(raw, dict):
        for model, entry in raw.items():
            if (model not in MODEL_SPECS or not isinstance(entry, dict) or model != entry.get('model')
                    or entry.get('track') != track or entry.get('source') != signature or entry.get('device') not in ('cpu', 'cuda')):
                continue
            generation = entry.get('generation')
            if generation is not None and (not isinstance(generation, str) or not re.fullmatch(r'[0-9a-f]{32}', generation)):
                continue
            files = [file_signature(directory / name) for name in result_files(entry)]
            if all(stat and stat[1] > 44 for stat in files) and (generation is None or files == entry.get('files')):
                results[model] = entry
    # Pre-cache versions recorded one model and wrote to the two unsuffixed paths.
    active = settings.get('vocal_dereverb')
    if track is None and not isinstance(raw, dict) and isinstance(active, dict):
        model = active.get('model')
        device = active.get('device')
        if isinstance(model, str) and model in MODEL_SPECS and device in ('cpu', 'cuda'):
            entry = {'model': model, 'device': device, 'source': signature}
            if all((stat := file_signature(directory / name)) and stat[1] > 44
                   and stat[2] >= signature[2] for name in result_files(entry)):
                results[model] = entry
    return results


def validate_result_audio(source: Path, record: dict, directory: Path | None = None) -> None:
    """Validate headers and alignment when the user selects a saved pair."""
    import soundfile as sf

    directory = directory if directory is not None else source.parent
    try:
        dry, ambience = (sf.info(directory / name) for name in result_files(record))
        if record.get('audio'):
            frames, rate, channels = record['audio']
        else:
            original = sf.info(source)
            frames, rate, channels = original.frames, original.samplerate, original.channels
    except (OSError, RuntimeError, ValueError, TypeError) as error:
        raise ValueError('The saved tracks could not be read. Reprocess this model.') from error
    dry_channels = 1 if MODEL_SPECS[record['model']]['mono'] else channels
    if (frames <= 0 or any(
            (item.frames, item.samplerate, item.channels) != (frames, rate, expected_channels)
            for item, expected_channels in ((dry, dry_channels), (ambience, channels)))):
        raise ValueError('The saved files no longer match this track. Reprocess this model.')
