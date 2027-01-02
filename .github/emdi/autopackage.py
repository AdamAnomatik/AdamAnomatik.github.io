"""Build the client package from a regular release file. No installer is launched."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import urllib.request
import zipfile

from common import need, safe_path
import generate as g


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def names(app, version):
    cfg = g.CAT[app]
    g.version(version)
    need(g.version(version) >= g.version(cfg['minimum']), 'Below the first supported version')
    kind = cfg.get('kind', 'installed')
    main = cfg['file'].format(v=version)
    if cfg['type'] == 'portable-exe':
        main = f"{cfg['name']}-{version}-win-x64-portable.zip"
    return main, f'{app}-{version}-{kind}-x64.emdi.zip'


def metadata(app, version):
    return dict(id=app, version=version, kind=g.CAT[app].get('kind', 'installed'), architecture='x64')


def unpack_portable(src, root, app):
    prefix = 'EmDiTech/' if app == 'emdiengine' else ''
    with zipfile.ZipFile(src) as z:
        need(2 <= len(z.filelist) <= 12000 and sum(i.file_size for i in z.filelist) < 4294967296,
             'Invalid portable image')
        checked = {}
        for item in z.filelist:
            need(item.filename == item.orig_filename and item.filename.startswith(prefix)
                 and not item.is_dir() and not item.flag_bits & 1 and
                 stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG),
                 'Invalid ZIP entry')
            name = item.filename[len(prefix):]
            target = safe_path(root, name)
            need(name.casefold() not in checked and name.casefold() != '.emdi-package.json',
                 'Duplicate or reserved ZIP entry')
            checked[name.casefold()] = (item, target)
        required = {g.CAT[app]['exe'].casefold(), 'emdi.update.exe'}
        need(required <= checked.keys() and (prefix or required == checked.keys()),
             'Expected the complete portable distribution with EmDi.Update.exe')
        for item, target in checked.values():
            if prefix and target.parent != root:
                continue
            if target.name not in (g.CAT[app]['exe'], 'EmDi.Update.exe'):
                continue
            with z.open(item) as f, target.open('xb') as dest:
                shutil.copyfileobj(f, dest, length=1048576)
            need(target.stat().st_size == item.file_size, 'Truncated ZIP entry')


def unpack(src, root, app, version):
    cfg = g.CAT[app]
    need(not any(root.iterdir()), 'Use a fresh destination')
    if app == 'emditech':
        from suite_extract import extract
    elif cfg['type'] == 'inno':
        from inno import extract
    elif cfg['type'] == 'nsis':
        from nsis import extract
    else:
        need(cfg['type'] in ('portable-exe', 'editor-zip'), 'Unregistered installer type')
        extract = unpack_portable
    extract(src, root, app)
    folder = root / 'EmDiTech' if app == 'emditech' else root
    need(sha(folder / 'EmDi.Update.exe') in g.read(g.HERE / 'trusted-clients.json'),
         'Updater not approved for this channel')
    subprocess.run(['pwsh', '-NoLogo', '-NoProfile', '-NonInteractive', '-File',
                    str(g.HERE / 'app-version.ps1'), str(folder / cfg['exe']), version, app],
                   check=True, timeout=60)


def payload(root):
    paths = []
    total = 0
    for p in root.rglob('*'):
        need(not p.is_symlink() and not p.is_junction(), 'Link in extracted image')
        if p.is_dir():
            continue
        name = p.relative_to(root).as_posix()
        need(safe_path(root, name) == p and p.is_file() and p.stat().st_nlink == 1
             and name.casefold() != '.emdi-package.json', 'Invalid extracted file')
        total += p.stat().st_size
        paths.append(name)
    need(1 < len(paths) < 12000 and total < 4294963200 and
         len(paths) == len({n.casefold() for n in paths}), 'Invalid payload size or name collision')
    return sorted(paths)


def write_image(root, target, meta):
    def entry(name):
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 0
        info.external_attr = 0x20
        return info
    files = payload(root)
    with zipfile.ZipFile(target, 'x', zipfile.ZIP_DEFLATED) as z:
        z.writestr(entry('.emdi-package.json'), json.dumps(meta))
        for name in files:
            with (root/name).open('rb') as src, z.open(entry(name), 'w') as dst:
                shutil.copyfileobj(src, dst, length=1048576)
    return len(files)


def verify_local(path, meta, typ):
    cfg = g.CAT[meta['id']]
    item = dict(type=typ, fileSize=path.stat().st_size, sha256=sha(path), publisher=cfg.get('publisher', ''))
    need(0 < item['fileSize'] < 2147483648, 'Invalid file size')
    with path.open('rb') as f:
        identity = g.verify(f, item, meta, cfg['exe'], local=path)
    return identity, item['sha256']


def build(app, version, src, dest):
    cfg = g.CAT[app]
    meta = metadata(app, version)
    main, update = names(app, version)
    src = src.resolve(strict=True)
    dest = dest.resolve(strict=True)
    need(src.name == main and not (dest / update).exists(), 'Unexpected release filename or duplicate output')
    typ = 'portable-zip' if cfg['type'] == 'portable-exe' else cfg['type']
    before, original = verify_local(src, meta, typ)
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        work = Path(temp)
        root = work/'image'
        root.mkdir()
        unpack(src, root, app, version)
        count = write_image(root, work/update, meta)
        after, digest = verify_local(work/update, meta, cfg.get('package', 'emdi-zip'))
        if meta['kind'] == 'portable':
            need(before == after, 'Portable source and update do not match')
        need(sha(src) == original, 'Source changed during packaging')
        # An interrupted build must leave no partial file at the upload path.
        need(not (dest/update).exists(), 'Existing output')
        os.link(work/update, dest/update)
    print('Verified', app, version, count, 'files', digest, flush=True)
    return dest/update


def fetch(url, size, expected, target):
    need(0 < size < 2147483648, 'Unsupported asset size')
    h = hashlib.sha256()
    with urllib.request.build_opener(g.SafeRedirect).open(url, timeout=150) as f, target.open('xb') as out:
        need(f.status == 200, 'Incomplete download')
        while chunk := f.read(1048576):
            need(out.tell() + len(chunk) <= size, 'Oversized download')
            h.update(chunk)
            out.write(chunk)
        need(out.tell() == size and h.hexdigest() == expected, 'Release download digest mismatch')


class PairCheck:
    """Independent check by the catalog worker. Compare actual file contents, not ZIP metadata."""
    def __init__(self):
        self.images = {}

    def verify(self, item, meta):
        key = tuple(meta[k] for k in ('id', 'version', 'kind', 'architecture'))
        app, version = key[:2]
        with tempfile.TemporaryDirectory() as work:
            path = safe_path(Path(work), item['fileName'])
            fetch(item['downloadUrl'], item['fileSize'], item['sha256'], path)
            identity, digest = verify_local(path, meta, item['type'])
            need(digest == item['sha256'], 'Source changed during validation')
            if item['type'] in ('emdi-zip', 'emdi-suite'):
                need(key in self.images, 'Missing verified primary')
                expected = self.images[key]
                if expected is not None:
                    with zipfile.ZipFile(path) as z:
                        need(set(z.namelist()) == set(expected) | {'.emdi-package.json'},
                             'Distribution and update file lists differ')
                        for name, value in expected.items():
                            with z.open(name) as f:
                                need(hashlib.file_digest(f, 'sha256').hexdigest() == value,
                                     'Distribution and update contents differ')
            elif item['type'] == 'portable-exe':
                # The legacy main lacks a helper, so generate.extract also compares the two EXEs.
                self.images[key] = None
            else:
                image = Path(work)/'image'
                image.mkdir()
                unpack(path, image, app, version)
                self.images[key] = {name: sha(image/name) for name in payload(image)}
            return identity
