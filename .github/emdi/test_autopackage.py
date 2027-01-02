"""Offline release and failure-path tests. No network, credentials or application required."""
import copy
import hashlib
import os
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import autopackage as ap
import channel
from common import safe_path
import generate as g
import release_job as job


def release(app, v='99.2.1', with_package=False):
    cfg = g.CAT[app]
    tag = g.prefix(app, cfg) + v
    home = 'https://github.com/AdamAnomatik/' + cfg['repo'] + '/releases/'
    names = ap.names(app, v)
    return dict(id=14, tag_name=tag, html_url=home+'tag/'+tag, draft=False, immutable=False,
                published_at='2027-01-03T02:03:04Z', prerelease='-' in v, body='New release', assets=[
                    dict(id=1+i, state='uploaded', name=n, digest='sha256:'+'1'*64, size=47,
                         browser_download_url=home+'download/'+tag+'/'+n)
                    for i, n in enumerate(names[:2 if with_package else 1])])


class Automatic(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.root = Path(self.home.name)
        self.row = release('simplpdf')
        self.repo = g.CAT['simplpdf']['repo']
        self.task = job.inspect_release(self.repo, self.row)

    def test_all_one_file_releases(self):
        for app, cfg in g.CAT.items():
            repo = cfg['repo']
            self.assertEqual(job.repository('AdamAnomatik/'+repo),repo)
            row = release(app)
            task = job.inspect_release(repo, row)
            self.assertEqual((task['app'],task['asset'],task['source']), (app,1,row['assets'][0]['name']))
            with patch.object(channel, 'public', return_value=[row]):
                self.assertEqual(job.plan(repo, 'release', release_id=14), [task])
                self.assertEqual(job.plan(repo, 'release', release_id=1), [])
                self.assertEqual(job.plan(repo, 'schedule'), [task])
                self.assertEqual(job.plan(repo, 'workflow_dispatch', task['tag']), [task])
                self.assertEqual(job.plan(repo, 'workflow_dispatch'), [])
            for values in (dict(draft=True), dict(published_at=None),
                           dict(published_at='2026-03-23T12:15:00Z')):
                self.assertIsNone(job.inspect_release(repo, dict(row, **values)))
            self.assertIsNone(job.inspect_release(repo, release(app, with_package=True)))
            self.assertEqual(list(channel.ready_releases(repo, None, lambda _: [row])), [])
            both = release(app, with_package=True)
            self.assertEqual(list(channel.ready_releases(repo, None, lambda _: [both])), [both])
            signed = g.extract(app, cfg, both, lambda *args: ('a','b'))
            self.assertEqual(signed['assets'][1]['fileName'], task['package'])
            self.assertEqual(signed['channel'],'stable')
            if cfg['type']=='portable-exe':
                self.assertEqual(signed['assets'][0]['type'],'portable-zip')
            beta = release(app, '99.2.1-rc.2', True)
            self.assertEqual(g.extract(app,cfg,beta,lambda *args:('a','b'))['channel'],'test')

    def test_first_publications_and_preserved_legacy(self):
        for app, cfg in g.CAT.items():
            row = release(app, cfg['minimum'])
            task = job.inspect_release(cfg['repo'], row)
            self.assertEqual(task is None, app in job.BASELINE)
            if task is None:
                self.assertEqual(list(channel.ready_releases(cfg['repo'], None, lambda _: [row])), [row])

    def test_no_hidden_disappearance(self):
        signed = g.extract('simplpdf',g.CAT['simplpdf'],release('simplpdf',with_package=True),lambda *a: None)
        old={'applications':{'simplpdf':[signed]}}
        self.assertEqual(list(channel.ready_releases(self.repo,old,lambda _:[self.row])), [self.row])
        with self.assertRaisesRegex(ValueError,'Missing'):
            g.extract('simplpdf',g.CAT['simplpdf'],self.row,lambda *args:None)

    def test_no_foreign_source(self):
        with self.assertRaises(ValueError):
            job.repository('other/SimplPDF-Releases')
        for change in (dict(browser_download_url='https://invalid.invalid/installer.exe'),
                       dict(size=2147483648), dict(digest='sha1:a'), dict(id=-1)):
            with self.assertRaises(ValueError):
                job.inspect_release(self.repo,dict(self.row,assets=[dict(self.row['assets'][0],**change)]))
        with self.assertRaises(ValueError):
            job.inspect_release(self.repo,dict(self.row, immutable=True))
        self.assertIsNone(job.inspect_release(self.repo,dict(self.row,tag_name='v1.0.0/../../v2')))
        with patch.dict(g.CONTROL, {'simplpdf/99.2.1':{'status':'revoked'}}):
            self.assertIsNone(job.inspect_release(self.repo,self.row))

    def test_attachment_verified_and_idempotent(self):
        file=self.root/self.task['package']
        file.write_bytes(b'local unit fixture')
        result=copy.deepcopy(self.row)
        def upload(repo,task,path):
            self.assertEqual(path,file)
            result['assets'].append(dict(name=path.name,size=path.stat().st_size,
                                          digest='sha256:'+ap.sha(path),state='uploaded'))
            raise TimeoutError('Receipt missed')
        with patch.object(job,'latest',return_value=result), patch.object(job,'add_asset',side_effect=upload) as publish:
            job.attach(self.repo,self.task,self.root,lambda _:None)
            job.attach(self.repo,self.task,self.root,lambda _:None)
            result['assets'][1]['digest']='sha256:'+'0'*64
            with self.assertRaisesRegex(ValueError, 'Conflicting'):
                job.attach(self.repo,self.task,self.root,lambda _:None)
            publish.assert_called_once()

    def test_changed_source_and_race(self):
        (self.root/self.task['package']).write_bytes(b'local unit fixture')
        self.row['assets'][0]['id'] += 1
        with patch.object(job,'latest',return_value=self.row), patch.object(job,'add_asset') as publish:
            with self.assertRaisesRegex(ValueError,'changed'):
                job.attach(self.repo,self.task,self.root)
            with self.assertRaisesRegex(ValueError,'changed'):
                job.build(self.repo,self.task,self.root/'unused')
            publish.assert_not_called()

    def test_exact_endpoint(self):
        p=self.root/self.task['package']
        p.write_bytes(b'ab')
        with patch.dict(os.environ, {'EMDI_API_TOKEN':'only-a-mock'}), patch.object(job.http.client,'HTTPSConnection') as conn:
            conn.return_value.getresponse.return_value.status=201
            job.add_asset(self.repo,self.task,p)
            self.assertEqual(conn.call_args.args[0],'uploads.github.com')
            self.assertEqual(conn.return_value.request.call_args.args,('POST',
                '/repos/AdamAnomatik/SimplPDF-Releases/releases/14/assets?name=simplpdf-99.2.1-installed-x64.emdi.zip'))

    def test_source_and_package_inventory_must_match(self):
        meta=ap.metadata('simplpdf','99.2.1')
        pair=ap.PairCheck()
        incoming=self.root/'input.zip'
        with zipfile.ZipFile(incoming,'w') as z:
            z.writestr('.emdi-package.json',json.dumps(meta))
            z.writestr('inventory.bin',b'wrong')
        pair.images[('simplpdf','99.2.1','installed','x64')]={'inventory.bin':hashlib.sha256(b'right').hexdigest()}
        item=dict(type='emdi-zip',fileSize=1,sha256='x',downloadUrl='mock',fileName='file.zip')
        with patch.object(ap,'fetch',side_effect=lambda *a:a[-1].write_bytes(incoming.read_bytes())), \
             patch.object(ap,'verify_local',return_value=(None,'x')):
            with self.assertRaisesRegex(ValueError,'contents differ'):
                pair.verify(item,meta)

    def test_unsafe_names(self):
        for name in ('../etc','d:evil','a\\b','//abc','con.txt','aux','..','x./a','prn .exe',
                     'a:stream','NUL','x\x00','n|m','a/b.','a//b','file~/dir'):
            with self.assertRaises(ValueError):
                safe_path(self.root,name)

    def test_portable_bad_zip_entries(self):
        for bad in ('../outside','emdi.update.exe','extra.txt','.emdi-package.json'):
            p = self.root/'image.zip'
            with zipfile.ZipFile(p, 'w') as z:
                z.writestr('Wave.exe', b'MZ')
                z.writestr('EmDi.Update.exe', b'MZ')
                z.writestr(bad, b'x')
            with self.assertRaises(ValueError):
                ap.unpack_portable(p,self.root,'wave')
            self.assertEqual([p],list(self.root.iterdir()))

    def test_pack_is_reproducible(self):
        root=self.root/'image'
        root.mkdir()
        (root/'Wave.exe').write_bytes(b'MZ')
        (root/'EmDi.Update.exe').write_bytes(b'MZ')
        for name in ('first','second'):
            ap.write_image(root,self.root/name,ap.metadata('wave','4.1.1'))
        self.assertEqual(ap.sha(self.root/'first'), ap.sha(self.root/'second'))


if __name__ == '__main__':
    unittest.main()
