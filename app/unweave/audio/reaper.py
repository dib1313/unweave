"""Create a REAPER project referencing the song's existing stems."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

from ..fsutil import is_link_like
from ..projects import describe_project
from ..tools import ensure_ffmpeg_on_path
from .pipeline import probe_duration


def _rpp_string(text: str) -> str:
    # RPP tokens can be double quoted, single quoted or backtick quoted.
    text = text.replace('\r', ' ').replace('\n', ' ').replace('\x00', ' ')
    for delimiter in ('"', "'", '`'):
        if delimiter not in text:
            return f'{delimiter}{text}{delimiter}'
    raise ValueError('A track name contains all three REAPER string delimiters. Rename it before exporting.')


def save_reaper_project(project: Path) -> Path:
    stems_dir = project / 'stems'
    if is_link_like(stems_dir) or not stems_dir.is_dir():
        raise ValueError('Separate this song before opening it in REAPER.')
    stems = describe_project(project)['stems']
    if not stems:
        raise ValueError('Separate this song before opening it in REAPER.')
    ensure_ffmpeg_on_path()

    lines = ['<REAPER_PROJECT 0.1 "7.0" 0']
    for stem in stems:
        source = stems_dir / stem['file']
        if is_link_like(source) or not source.is_file():
            raise ValueError(f"Stem file is missing or is a link: {source.name}")
        if '\r' in source.name or '\n' in source.name:
            raise ValueError('A stem filename contains a line break. Rename it before exporting.')
        relative = _rpp_string(source.relative_to(project).as_posix())
        name = _rpp_string(stem['name'])
        length = probe_duration(source)
        offset = stem['offset']
        source_type = 'FLAC' if source.suffix.lower() == '.flac' else 'WAVE'
        lines.extend([
            '  <TRACK', f'    NAME {name}',
            *(['    MUTESOLO 1 0 0'] if stem.get('muted') else []), '    <ITEM',
            f'      POSITION {offset:.9f}', f'      LENGTH {length:.9f}',
            '      LOOP 0', '      SOFFS 0', '      PLAYRATE 1 1 0 -1 0 0.0025',
            f'      NAME {name}', f'      <SOURCE {source_type}', f'        FILE {relative}',
            '      >', '    >', '  >',
        ])
    content = '\n'.join([*lines, '>', ''])
    # Each export is a fresh session. Reopening from Unweave cannot overwrite
    # edits the user may already have saved in REAPER.
    for index in range(1, 10001):
        file = project / ('Unweave.rpp' if index == 1 else f'Unweave ({index}).rpp')
        try:
            handle = file.open('x', encoding='utf-8', newline='\n')
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(content)
        except OSError:
            file.unlink(missing_ok=True)
            raise
        return file
    raise ValueError('Too many REAPER project files in this song folder.')


def open_in_reaper(file: Path) -> bool:
    """Request opening the saved project. Always leave it on disk."""
    try:
        if sys.platform == 'win32':
            for env_key in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
                directory = os.environ.get(env_key)
                if not directory:
                    continue
                for name in ('REAPER (x64)', 'REAPER'):
                    executable = Path(directory) / name / 'reaper.exe'
                    if executable.is_file():
                        subprocess.Popen([str(executable), str(file)])
                        return True
            os.startfile(str(file))
            return True
        if sys.platform == 'darwin':
            return subprocess.run(['open', '-a', 'REAPER', str(file)], timeout=5,
                                  capture_output=True).returncode == 0
        executable = shutil.which('reaper')
        if executable:
            subprocess.Popen([executable, str(file)])
            return True
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False
