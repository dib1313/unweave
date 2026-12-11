"""Resolve the saved output pair for a particular version of a vocal stem."""

from pathlib import Path
import re

from ..fsutil import is_link_like
from .vocal_dereverb import MODEL_SPECS, VOCAL_LEAVES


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
    dry, ambience = VOCAL_LEAVES
    return f'{dry}{suffix}.wav', f'{ambience}{suffix}.wav'


def reusable_results(source: Path, settings: dict, directory: Path | None = None) -> dict:
    """Check names and file versions without loading audio during library scans."""
    directory = directory if directory is not None else source.parent
    signature = file_signature(source)
    if not signature:
        return {}
    raw = settings.get('vocal_dereverb_results')
    results = {}
    if isinstance(raw, dict):
        for model, entry in raw.items():
            if (model not in MODEL_SPECS or not isinstance(entry, dict) or model != entry.get('model')
                    or entry.get('source') != signature or entry.get('device') not in ('cpu', 'cuda')):
                continue
            generation = entry.get('generation')
            if generation is not None and (not isinstance(generation, str) or not re.fullmatch(r'[0-9a-f]{32}', generation)):
                continue
            files = [file_signature(directory / name) for name in result_files(entry)]
            if all(stat and stat[1] > 44 for stat in files) and (generation is None or files == entry.get('files')):
                results[model] = entry
    # Pre-cache versions recorded one model and wrote to the two unsuffixed paths.
    active = settings.get('vocal_dereverb')
    if not isinstance(raw, dict) and isinstance(active, dict):
        model = active.get('model')
        device = active.get('device')
        if isinstance(model, str) and model in MODEL_SPECS and device in ('cpu', 'cuda'):
            entry = {'model': model, 'device': device, 'source': signature}
            if all((stat := file_signature(directory / name)) and stat[1] > 44
                   and stat[2] >= signature[2] for name in result_files(entry)):
                results[model] = entry
    return results


def validate_result_audio(source: Path, record: dict) -> None:
    """Validate headers and alignment when the user selects a saved pair."""
    import soundfile as sf

    try:
        original = sf.info(source)
        dry, ambience = (sf.info(source.parent / name) for name in result_files(record))
    except (OSError, RuntimeError) as error:
        raise ValueError('The saved vocal files could not be read. Reprocess this model.') from error
    dry_channels = 1 if MODEL_SPECS[record['model']]['mono'] else original.channels
    if (original.frames <= 0 or any(
            (item.frames, item.samplerate, item.channels) != (original.frames, original.samplerate, channels)
            for item, channels in ((dry, dry_channels), (ambience, original.channels)))):
        raise ValueError('The saved vocal files no longer match this vocal stem. Reprocess this model.')
