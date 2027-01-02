"""Shared guards for release input. Paths in archives use POSIX separators."""
from pathlib import Path
import re


def need(condition, message):
    if not condition:
        raise ValueError(message)


def safe_path(root: Path, name: str) -> Path:
    need(isinstance(name, str) and 0 < len(name) <= 1024 and
         not re.search(r'[\\:<>"|?*~\x00-\x1f\x7f]', name), 'Invalid archive filename')
    parts = name.split('/')
    need(len(parts) <= 64, 'Too many subdirectories')
    target = root
    for part in parts:
        need(part and len(part) <= 255 and not part.endswith(('.', ' ')) and
             not re.fullmatch(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]',
                              part.split('.', 1)[0].rstrip(' '), re.I), 'Invalid Windows path')
        target = target / part
        need(not target.is_symlink() and not getattr(target, 'is_junction', lambda: False)(),
             'Link in output path')
    return target
