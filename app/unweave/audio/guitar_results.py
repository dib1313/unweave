"""Saved lead/rhythm pairs tied to the intact guitar and selected range."""

import re

from .guitar_split import GUITAR_SPLIT_MODELS
from .vocal_results import file_signature


def guitar_result_files(record):
    generation = record.get("generation")
    suffix = f"--split--{generation}" if generation else ""
    names = [f"{role}{suffix}.flac" for role in ("lead", "rhythm")]
    if record.get("range"):
        names.append(f"guitar-remainder{suffix}.flac")
    return names


def guitar_result(source, staging, record, *, trim=None, generation=None):
    result = {**record, "guitar": "preserved", "source": file_signature(source),
              "generation": generation, "range": list(trim) if trim else None}
    result["files"] = [file_signature(staging / name) for name in guitar_result_files(result)]
    return result


def reusable_guitar_results(source, settings):
    signature = file_signature(source)
    entries = settings.get("guitar_results")
    if not signature or not isinstance(entries, list):
        return []
    valid = []
    for item in entries:
        if not isinstance(item, dict) or item.get("source") != signature or item.get("model") not in GUITAR_SPLIT_MODELS:
            continue
        generation = item.get("generation")
        if generation is not None and (not isinstance(generation, str) or not re.fullmatch("[0-9a-f]{32}", generation)):
            continue
        files = [file_signature(source.parent / name) for name in guitar_result_files(item)]
        if all(file and file[1] > 44 for file in files) and item.get("files") == files:
            valid.append(item)
    return valid


def matching_guitar_result(entries, model, trim):
    wanted = list(trim) if trim else None
    return next((item for item in entries if item["model"] == model and item.get("range") == wanted), None)
