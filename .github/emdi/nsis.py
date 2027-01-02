"""Read the three supported NSIS layouts without running an installer or its plugins."""

from binascii import crc32
from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

from common import need, safe_path


_HOSTS = {'simplpage': 'desktop.exe', 'simpltask': 'Simpltask.exe', 'pidjmail': 'Pidjmail.exe'}
_ELECTRON = r'$PLUGINSDIR\app-64.7z'
_MAX_FILE = 1 << 30
_MAX_TOTAL = 2 << 30
_MAX_LIST = 8 << 20
_MAX_ENTRIES = 10000
_CHUNK = 1 << 20


@contextmanager
def _seven(archive, kind, listing, member=None):
    """Only stdout leaves 7-Zip. No archive-controlled filesystem writes."""
    program_files = os.environ.get('ProgramW6432') or os.environ.get('ProgramFiles')
    need(program_files, 'Windows Program Files is not defined')
    tool = Path(program_files) / '7-Zip' / '7z.exe'
    need(tool.is_absolute() and tool.is_file(), '7-Zip is required in Program Files')
    cmd = [str(tool), 'l' if listing else 'x', '-t' + kind, '-sccUTF-8',
           '-bd', '-bsp0', '-spd', '-y']
    cmd += ['-slt', '-ba'] if listing else ['-so']
    if member and member.startswith('-x!'):
        cmd.append(member)
    cmd += ['--', str(archive)]
    if member and not member.startswith('-x!'):
        cmd.append(member)
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        timer = threading.Timer(180, process.kill)
        timer.daemon = True
        timer.start()
        try:
            yield process.stdout
            need(process.wait() == 0, f'7-Zip could not read {kind} data, or timed out')
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()


def _entries(archive, kind, member=None):
    with _seven(archive, kind, True, member) as stream:
        raw = stream.read(_MAX_LIST + 1)
        need(len(raw) <= _MAX_LIST, '7-Zip file listing too large')
    listing = raw.decode('utf-8-sig').replace('\r\n', '\n').rstrip('\n')
    need(listing and '\r' not in listing and '\0' not in listing, 'Invalid 7-Zip listing')
    records = listing.split('\n\n')
    need(len(records) <= _MAX_ENTRIES, 'Too many files in installer')
    entries = []
    total = 0
    for i, record in enumerate(records):
        fields = {}
        for line in record.split('\n'):
            key, sep, value = line.partition(' = ')
            need(sep and key not in fields and re.fullmatch(r'[A-Za-z0-9 _.-]+', key),
                 'Malformed or ambiguous 7-Zip listing')
            fields[key] = value
        need(record.startswith('Path = ') and 'Size' in fields, 'Incomplete 7-Zip listing')
        need(fields.get('Encrypted', '-') == '-' and fields.get('Anti', '-') == '-' and
             not any(fields.get(k) for k in ('Symbolic Link', 'Hard Link', 'Reparse Point')) and
             fields.get('Alternate Stream', '-') == '-', 'Unsupported file type in installer')
        attrs = fields.get('Attributes', '')
        need(re.fullmatch(r'[ADRHSCI_]*', attrs), 'Unsupported file attributes in installer')
        directory = 'D' in attrs or fields.get('Folder') == '+'
        text = fields['Size']
        if not text:
            # Solid NSIS often omits the size of its final entry, notably the Tauri helper.
            need(kind == 'nsis' and i == len(records)-1 and not directory,
                 'Unknown size before the last NSIS file')
            size = None
        else:
            need(re.fullmatch(r'[0-9]{1,10}', text), 'Invalid installer file size')
            size = int(text)
            need(size <= _MAX_FILE and (not directory or size == 0), 'Invalid installer file size')
            total += size
            need(total <= _MAX_TOTAL, 'Installer payload too large')
        checksum = fields.get('CRC', '')
        if kind == '7z' and size:
            need(re.fullmatch(r'[0-9a-fA-F]{8}', checksum), 'Missing inner 7z file CRC')
        entries.append((fields['Path'].replace('\\', '/'), directory, size, checksum))
    return entries


def _copy(stream, dest, size, checksum, budget):
    limit = min(budget, _MAX_FILE)
    written = crc = 0
    with dest.open('xb') as output:
        while size is None or written < size:
            n = limit + 1 - written if size is None else size - written
            data = stream.read(min(_CHUNK, n))
            if not data:
                break
            written += len(data)
            need(written <= limit, 'Extracted file exceeds the byte limit')
            if checksum:
                crc = crc32(data, crc)
            output.write(data)
    need(written == size if size is not None else written > 0, 'Truncated installer payload')
    need(not checksum or f'{crc:08X}' == checksum.upper(), 'Inner 7z file CRC mismatch')
    return written


def _payload(archive, kind, member, app, stage):
    files = []
    seen = set()
    directories = set()
    names = set()
    for name, directory, size, checksum in _entries(archive, kind, member):
        if app == 'simpltask':
            need(name.startswith('App/'), 'Expected Simpltask App directory')
            name = name[4:]
        need(not name.startswith('$') and name.casefold() != '.emdi-package.json',
             'Unexpected NSIS variable or reserved package file')
        path = safe_path(stage, name)
        key = name.casefold()
        need(key not in seen, 'Duplicate installer path')
        seen.add(key)
        parts = key.split('/')
        directories.update('/'.join(parts[:n]) for n in range(1, len(parts)))
        if directory:
            directories.add(key)
            continue
        names.add(name)
        files.append((path, size, checksum))
    need(not directories.intersection(n.casefold() for n in names),
         'Installer file collides with a directory')
    need({_HOSTS[app], 'EmDi.Update.exe'} <= names, f'Incomplete {app} installation')
    remaining = _MAX_TOTAL
    with _seven(archive, kind, False, member) as stream:
        # The CLI emits one copy per selected member, including NSIS data aliases.
        for path, size, checksum in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            remaining -= _copy(stream, path, size, checksum, remaining)
        need(not stream.read(1), 'Unexpected bytes after installer payload')
    for exe in (_HOSTS[app], 'EmDi.Update.exe'):
        with (stage / exe).open('rb') as binary:
            need(binary.read(2) == b'MZ', f'Invalid {app} executable')


def extract(installer: Path, root: Path, app: str):
    """Extract application files only. The caller verifies the version, identity and helper hash."""
    need(app in _HOSTS, 'Unsupported NSIS application')
    need(root.is_dir() and not root.is_symlink() and not root.is_junction() and
         not any(root.iterdir()), 'NSIS output must be an empty local directory')
    need(installer.is_file() and not installer.is_symlink() and
         0 < installer.stat().st_size <= _MAX_FILE, 'Invalid NSIS installer')
    installer = installer.resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        stage = Path(scratch) / 'files'
        stage.mkdir()
        if app == 'pidjmail':
            # electron-builder stores the Windows x64 application separately from setup tools.
            rows = _entries(installer, 'nsis', _ELECTRON)
            need(len(rows) == 1 and rows[0][0] == _ELECTRON.replace('\\', '/') and
                 not rows[0][1] and rows[0][2], 'Expected one embedded x64 application')
            inner = Path(scratch) / 'app.7z'
            with _seven(installer, 'nsis', False, _ELECTRON) as stream:
                _copy(stream, inner, rows[0][2], rows[0][3], _MAX_FILE)
                need(not stream.read(1), 'Unexpected bytes after the inner archive')
            _payload(inner, '7z', None, app, stage)
        else:
            selector = 'App' if app == 'simpltask' else '-x!$PLUGINSDIR'
            _payload(installer, 'nsis', selector, app, stage)
        for child in list(stage.iterdir()):
            child.rename(root / child.name)
