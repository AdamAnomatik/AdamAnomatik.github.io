from pathlib import Path
import tempfile, shutil, json, zipfile, io, unittest, hashlib
import copy, datetime, subprocess
from unittest.mock import patch
import generate as g

class PublishTests(unittest.TestCase):
    def setUp(self):
        self.control=g.CONTROL
        g.CONTROL={}
        self.original=g.CAT
        self.config=g.CAT['simplnote']
        g.CAT={'simplnote':self.config}
    def tearDown(self):
        g.CAT=self.original
        g.CONTROL=self.control
    def central(self):
        g.CAT={k:v for k,v in self.original.items() if v.get('optional')}
        self.assertEqual(set(g.CAT),{'simplbuild','simpldisk','simplpage','emditech','emdiengine'})
        url='https://github.com/AdamAnomatik/AdamAnomatik.github.io/releases/'
        rows=[]
        for app,c in g.CAT.items():
            v=c['minimum']
            tag=app+'-v'+v
            names=[c['file'].format(v=v)]
            if not c.get('notifyOnly'):names.append(f"{app}-{v}-{c.get('kind','installed')}-x64.emdi.zip")
            assets=[dict(name=n,state='uploaded',size=1000,digest='sha256:'+'1'*64,
                browser_download_url=url+'download/'+tag+'/'+n) for n in names]
            rows.append(dict(tag_name=tag,draft=False,prerelease=False,published_at='2026-01-01T00:00:00Z',
                html_url=url+'tag/'+tag,assets=assets,body='fixture'))
        return rows
    def test_optional_empty(self):
        self.central()
        self.assertEqual(g.generate(lambda _:[self.row()])['applications'],{})
    def test_central(self):
        rows=self.central()
        requests=[]
        def fetch(repo):
            requests.append(repo)
            return rows
        out=g.generate(fetch,lambda *a:None)
        self.assertEqual(requests,['AdamAnomatik.github.io'])
        self.assertEqual(set(out['applications']),set(g.CAT))
        for app,(r,) in out['applications'].items():
            self.assertTrue(r['releaseUrl'].endswith('/'+app+'-v'+r['version']))
            self.assertEqual(len(r['assets']),1 if g.CAT[app].get('notifyOnly') else 2)
        self.assertEqual(out['applications']['emdiengine'][0]['channel'],'test')
        with self.assertRaisesRegex(ValueError,'No public release'):g.generate(lambda _:[],lambda *a:None,out)
    def test_central_cross_tag(self):
        rows=self.central()
        rows[0]['assets'][0]['browser_download_url']=rows[1]['assets'][0]['browser_download_url']
        with self.assertRaisesRegex(ValueError,'Incomplete asset'):g.generate(lambda _:rows,lambda *a:None)
    def test_central_incomplete(self):
        rows=self.central()
        rows[0]['assets'].pop()
        with self.assertRaisesRegex(ValueError,'Missing'):g.generate(lambda _:rows,lambda *a:None)
    def test_portable_identity(self):
        rows=self.central()
        def verify(a,m,e):
            return ('1'*64 if a['type']=='emdi-zip' else '2'*64,'0'*64)
        with self.assertRaisesRegex(ValueError,'Portable binaries differ'):g.generate(lambda _:rows,verify)
        with self.assertRaisesRegex(ValueError,'Portable binaries differ'):
            g.generate(lambda _:rows,lambda a,m,e:('1'*64,'2'*64 if a['type']=='editor-zip' else '3'*64))
    def test_resume(self):
        release=self.row()
        build=lambda prev:g.generate(lambda _:[release],lambda *a:None,prev)
        active=build(None)
        g.CONTROL['simplnote/1.2.0']={'status':'paused'}
        paused=build(build(active))
        self.assertEqual(paused['applications']['simplnote'][0]['assets'],[])
        g.CONTROL.clear()
        self.assertEqual(build(paused)['applications'],active['applications'])
        release['assets'][0]['digest']='sha256:'+'5'*64
        with self.assertRaisesRegex(ValueError,'Paused assets'):build(paused)
    def test_final_revocation(self):
        g.CONTROL['simplnote/1.2.0']={'status':'revoked'}
        revoked=g.generate(lambda _:[self.row()],lambda *a:None)
        g.CONTROL.clear()
        with self.assertRaisesRegex(ValueError,'Revocation'):g.generate(lambda _:[self.row()],lambda *a:None,revoked)
    def test_duplicate_asset(self):
        r=self.row()
        r['assets']*=2
        with self.assertRaisesRegex(ValueError,'Duplicate'):self.one([r])
    def test_bad_minimum(self):
        g.CONTROL['simplnote/1.2.0']={'minimum':'1.2.1'}
        with self.assertRaisesRegex(ValueError,'Minimum'):self.one([self.row()])
    def row(self,v='1.2.0',draft=False,pre=False):
        url='https://github.com/AdamAnomatik/SimplNote-Releases/releases/'
        name=self.config['file'].format(v=v)
        item=dict(name=name,state='uploaded',size=1000,digest='sha256:'+'1'*64,
            browser_download_url=url+'download/v'+v+'/'+name)
        return dict(tag_name='v'+v,draft=draft,prerelease=pre,published_at='2026-01-01T00:00:00Z',
            html_url=url+'tag/v'+v,assets=[item],body='## Русский\n## English')
    def one(self,rows):
        return g.generate(lambda _:rows,lambda *a:None)['applications']['simplnote']
    def test_draft(self):
        self.assertEqual(self.one([self.row(),self.row('9.9.9',True)])[0]['version'],'1.2.0')
    def test_portable_site(self):
        g.CAT={'desktopcopy':dict(name='DesktopCopy',repo='DesktopCopy-Releases',exe='DesktopCopy.exe')}
        base='https://github.com/AdamAnomatik/DesktopCopy-Releases/releases/'
        old=base+'download/v1.1.0/DesktopCopy.exe'
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'desktopcopy').mkdir()
            page=root/'desktopcopy'/'index.html'
            page.write_text('<title>Копия 1.1.0</title><a href="'+old+'">Скачать DesktopCopy.exe</a>'
                '<a href="'+old+'.sha256">SHA-256</a><p>78 МБ · Без установки и цифровой подписи</p>','utf8')
            (root/'index.html').write_text('<article data-repo="DesktopCopy-Releases"><span class="catalog-row-ver">v1.1.0</span></article>','utf8')
            for index in (2,3):
                v='1.'+str(index)+'.0'
                sha=str(index)*64
                asset=dict(type='emdi-zip',downloadUrl=base+'download/v'+v+'/desktopcopy-'+v+'-portable-x64.emdi.zip',
                    kind='portable',fileSize=1048576*index,sha256=sha)
                row=dict(status='active',channel='stable',version=v,releaseUrl=base+'tag/v'+v,assets=[asset])
                out=dict(applications=dict(desktopcopy=[row]))
                g.update_site(out,root)
                text=page.read_text('utf8')
                self.assertIn(asset['downloadUrl']+'"',text)
                self.assertIn('Копия '+v,text)
                self.assertIn('Скачать ZIP',text)
                self.assertIn(sha,text)
                self.assertIn(str(index)+' МБ',text)
                self.assertNotIn('.zip.sha256',text)
                g.update_site(out,root)
                self.assertEqual(page.read_text('utf8'),text)
    def test_incomplete(self):
        with self.assertRaises(ValueError):self.one([self.row('1.2.1')])
    def test_wrong_hash(self):
        r=self.row();r['assets'][0]['digest']=None
        with self.assertRaises(ValueError):self.one([r])
    def test_wrong_url(self):
        r=self.row();r['assets'][0]['browser_download_url']='https://example.org'
        with self.assertRaises(ValueError):self.one([r])
    def test_revoke_pause(self):
        for state in ['revoked','paused']:
            g.CONTROL['simplnote/1.2.0']={'status':state}
            r=self.one([self.row()])[0]
            self.assertEqual((r['status'],r['assets']),(state,[]))
    def test_prerelease(self):
        r=self.row('1.2.1-rc.2',pre=True)
        a=r['assets'][0].copy()
        a['name']='simplnote-1.2.1-rc.2-installed-x64.emdi.zip'
        a['browser_download_url']=a['browser_download_url'].rsplit('/',1)[0]+'/'+a['name']
        r['assets'].append(a)
        self.assertEqual([x['channel'] for x in self.one([r,self.row()])],['stable','test'])
    def test_removed_release(self):
        before=g.generate(lambda _:[self.row()],lambda *a:None)
        with self.assertRaises(ValueError):g.generate(lambda _:[],lambda *a:None,before)
        g.CONTROL['simplnote/1.2.0']={'status':'revoked'}
        after=g.generate(lambda _:[],lambda *a:None,before)
        row=after['applications']['simplnote'][0]
        self.assertEqual((row['status'],row['assets']),('revoked',[]))
    def test_removed_first_run_pin_has_client_name(self):
        manifest=g.read(g.HERE/'initial-assets.json')
        initial={'applications':{'simplnote':manifest['applications']['simplnote']}}
        g.CONTROL['simplnote/1.2.0']={'status':'revoked'}
        out=g.generate(lambda _:[],lambda *a:None,initial)
        g.check_changes(initial,out)
        row=out['applications']['simplnote'][0]
        self.assertEqual((row['name'],row['status'],row['assets']),('SimplNote','revoked',[]))
    def test_priority_pause_preserves_deadline_and_blocks_swapped_assets(self):
        release=self.row()
        original=g.generate(lambda _:[release],lambda *a:None)
        before=copy.deepcopy(original)
        g.CONTROL['simplnote/1.2.0']={'status':'paused'}
        now=datetime.datetime.fromisoformat(original['generatedAt'])+datetime.timedelta(hours=3)
        restricted=g.restrict_previous(original,now)
        self.assertEqual(original,before)
        self.assertEqual(restricted['expiresAt'],before['expiresAt'])
        self.assertEqual(restricted['generatedAt'],now.isoformat())
        self.assertEqual(restricted['applications']['simplnote'][0]['assets'],[])
        self.assertIsNone(g.restrict_previous(restricted,now))
        g.CONTROL.clear()
        self.assertIsNone(g.restrict_previous(restricted,now))
        self.assertEqual(g.generate(lambda _:[release],lambda *a:None,restricted)['applications'],before['applications'])
        release['assets'][0]['digest']='sha256:'+'5'*64
        with self.assertRaisesRegex(ValueError,'Paused assets'):g.generate(lambda _:[release],lambda *a:None,restricted)
    def test_emergency_revocation_avoids_network(self):
        original=g.generate(lambda _:[self.row()],lambda *a:None)
        original['generatedAt']=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(hours=1)).isoformat()
        g.CONTROL['simplnote/1.2.0']={'status':'revoked'}
        with tempfile.TemporaryDirectory() as d,patch.object(g,'SITE',Path(d)),patch.object(g,'verified_previous',return_value=original),patch.object(g,'generate',side_effect=AssertionError('Network reached')):
            g.main()
            revoked=g.read(Path(d)/'updates/updates.json')
        row=revoked['applications']['simplnote'][0]
        self.assertEqual((row['status'],row['assets']),('revoked',[]))
        self.assertEqual(revoked['expiresAt'],original['expiresAt'])
        g.CONTROL.clear()
        self.assertIsNone(g.restrict_previous(revoked))
        with self.assertRaisesRegex(ValueError,'Revocation'):g.generate(lambda _:[self.row()],lambda *a:None,revoked)
    def test_priority_expired_and_future(self):
        old=g.generate(lambda _:[self.row()],lambda *a:None)
        g.CONTROL['simplnote/1.2.0']={'status':'paused'}
        self.assertIsNone(g.restrict_previous(old,datetime.datetime.fromisoformat(old['expiresAt'])))
        early=datetime.datetime.fromisoformat(old['generatedAt'])-datetime.timedelta(seconds=1)
        with self.assertRaisesRegex(ValueError,'prior manifest times'):g.restrict_previous(old,early)
    def test_priority_preserves_stable_and_permanent_revocation(self):
        stable=g.generate(lambda _:[self.row()],lambda *a:None)
        original=copy.deepcopy(stable)
        r=dict(stable['applications']['simplnote'][0],version='1.2.1-rc.2',channel='test',status='paused',assets=[],assetFingerprint='a'*64)
        original['applications']['simplnote'].append(r)
        g.CONTROL['simplnote/1.2.1-rc.2']={'status':'revoked'}
        now=datetime.datetime.fromisoformat(original['generatedAt'])+datetime.timedelta(hours=1)
        out=g.restrict_previous(original,now)
        rows=out['applications']['simplnote']
        self.assertEqual(rows[0],stable['applications']['simplnote'][0])
        self.assertEqual(rows[1],dict(r,status='revoked'))
        g.CONTROL['simplnote/1.2.1-rc.2']={'status':'paused'}
        self.assertIsNone(g.restrict_previous(out,now))
    def test_real_signature_offline_revocation(self):
        # Disposable key kept in the signer process. Never use a CI secret here.
        with tempfile.TemporaryDirectory() as d:
            site=Path(d)
            private=site/'.github/emdi'
            private.mkdir(parents=True)
            shutil.copyfile(g.HERE/'sign.cjs',private/'sign.cjs')
            p=site/'updates/updates.json'
            p.parent.mkdir()
            utc=datetime.datetime.now(datetime.timezone.utc)
            until=(utc+datetime.timedelta(hours=4)).isoformat()
            data=dict(schemaVersion=1,generatedAt=(utc-datetime.timedelta(minutes=5)).isoformat(),
                      expiresAt=until,applications={'simplnote':[dict(id='simplnote',version='1.2.0',
                      name='SimplNote',channel='stable',status='active',assets=[{'sha256':'a'*64}])]})
            p.write_text(json.dumps(data),'utf8')
            js="""
                const crypto=require('node:crypto'),fs=require('node:fs'),cp=require('node:child_process');
                const {publicKey,privateKey}=crypto.generateKeyPairSync('rsa',{modulusLength:3072});
                const [file,pub,sign]=process.argv.slice(1);
                fs.writeFileSync(pub,publicKey.export({type:'spki',format:'pem'}));
                const env={...process.env,EMDI_SIGNING_KEY:privateKey.export({type:'pkcs8',format:'pem'})};
                cp.execFileSync(process.execPath,[sign,file,pub],{env,stdio:'ignore'});
            """
            sign=['node','-e',js,str(p),str(private/'public.pem'),str(private/'sign.cjs')]
            subprocess.run(sign,check=True)
            g.CONTROL={'simplnote/1.2.0':{'status':'revoked'}}
            with patch.object(g,'HERE',private), patch.object(g,'SITE',site), \
                 patch.object(g,'generate',side_effect=AssertionError('Network reconciliation called')), \
                 patch.object(g,'update_site',side_effect=AssertionError('Changed product pages')):
                g.main()
                out=json.loads(p.read_bytes())
                row=out['applications']['simplnote'][0]
                self.assertEqual((row['status'],row['assets'],out['expiresAt']),('revoked',[],until))
                self.assertRegex(row['assetFingerprint'],'^[0-9a-f]{64}$')
                self.assertGreater(out['generatedAt'],data['generatedAt'])
                # The earlier signature must not authenticate the emergency replacement.
                proc=subprocess.run(['node',str(private/'sign.cjs'),str(p),str(private/'public.pem'),'verify'],
                                    capture_output=True)
                self.assertNotEqual(proc.returncode,0)

    def test_prior_signed_pair_required(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'updates.json'
            s=p.with_name('updates.json.sig')
            self.assertIsNone(g.verified_previous(p))
            s.write_bytes(b'fixture')
            with self.assertRaisesRegex(ValueError,'Incomplete signed'):g.verified_previous(p)
            p.write_bytes(b'{}')
            with patch.object(g.subprocess,'run',side_effect=subprocess.CalledProcessError(1,'node')):
                with self.assertRaises(subprocess.CalledProcessError):g.verified_previous(p)
            with patch.object(g.subprocess,'run',side_effect=lambda *a,**kw:p.write_bytes(b'{"changed":true}')):
                with self.assertRaisesRegex(ValueError,'changed during verification'):g.verified_previous(p)
            s.unlink()
            with self.assertRaisesRegex(ValueError,'Incomplete signed'):g.verified_previous(p)
    def test_client_limits(self):
        g.version('1.2.3-'+'x'*122)
        with self.assertRaisesRegex(ValueError,'Client version length'):g.version('1.2.3-'+'x'*123)
        g.CAT['simplnote']=dict(self.config,file='a'*190+'.exe')
        with self.assertRaisesRegex(ValueError,'Client asset name'):self.one([self.row()])
    def test_identical(self):
        self.assertEqual(self.one([self.row(),self.row()]),self.one([self.row()]))
    def test_redirect(self):
        with self.assertRaises(ValueError):g.SafeRedirect().redirect_request(None,None,302,None,None,'http://github.com')
    def test_bad_pe(self):
        with self.assertRaises(ValueError):g.verify(io.BytesIO(b'evil'),dict(fileSize=4,sha256=hashlib.sha256(b'evil').hexdigest(),type='inno'),{},'')
    def test_zip_traversal(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:z.writestr('../evil','hello')
        data=b.getvalue()
        with self.assertRaisesRegex(ValueError,'Invalid path'):
            g.verify(io.BytesIO(data),dict(fileSize=len(data),sha256=hashlib.sha256(data).hexdigest(),type='emdi-zip'),{},'')
    def test_semver(self):
        self.assertTrue(g.version('1.5.9')<g.version('1.5.10-rc.2')<g.version('1.5.10-rc.10')<g.version('1.5.10'))
    def test_asset_rotation(self):
        before={'type':'inno','sha256':'a'*64,'fileSize':100}
        after={**before,'sha256':'b'*64,'fileSize':123}
        approval={before['sha256']:after['sha256']}
        self.assertFalse(g.same_tag([before],[after],{}))
        self.assertTrue(g.same_tag([before],[after],approval))
        self.assertFalse(g.same_tag([before],[dict(after,type='emdi-zip')],approval))
    def test_site(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'simplnote').mkdir()
            row=self.row()
            link=row['assets'][0]['browser_download_url'].replace('1.2.0','1.1.0')
            before='<article data-repo="SimplNote-Releases"><a href="'+link+'">v1.1.0</a></article>'
            for p in (root/'index.html',root/'simplnote/index.html'):p.write_text(before,'utf8')
            g.update_site(dict(applications=dict(simplnote=self.one([row]))),root)
            self.assertEqual((root/'index.html').read_text('utf8'),before.replace('1.1.0','1.2.0'))
class SuiteTests(unittest.TestCase):
    def setUp(self):
        import suite_package as s
        self.s=s
        self.meta=dict(id='emditech',kind='installed',version='1.5.5',architecture='x64')
        self.files={n:b'x' for n in s.must}
        self.files['EmDiTech/manifest.json']=json.dumps(dict(platform='windows-x64',schema=1,
            localServerProtocol=1,version='1.5.5',memory='3.3.0',localServer='1.0.0')).encode()
        vs=dict(EmDiTech='1.5.5',Memoria='3.3.0',Localserver='1.0.0')
        self.parts={n:dict(version=v,requires={k:w for k,w in vs.items() if k!=n},files={}) for n,v in vs.items()}
        for n,b in self.files.items(): self.add(n,b)
    def add(self,n,b):
        self.files[n]=b
        self.parts[n.split('/')[0]]['files'][n]=dict(size=len(b),sha256=hashlib.sha256(b).hexdigest())
    def validate(self):
        self.s.validate(dict(schema=1,protocol=1,components=self.parts),self.meta,
            {n:len(v) for n,v in self.files.items()},lambda n:io.BytesIO(self.files[n]))
    def test_complete(self): self.validate()
    def test_wrong_version(self):
        self.meta['version']='1.5.6'
        with self.assertRaises(ValueError): self.validate()
    def test_wrong_dependencies(self):
        self.parts['Memoria']['requires']['Localserver']='2.0.0'
        with self.assertRaises(ValueError): self.validate()
    def test_corrupt(self):
        self.files['EmDiTech/EmDi.Update.exe']=b'y'
        with self.assertRaises(ValueError): self.validate()
    def test_without_launcher(self):
        n='EmDiTech/EmDi.Update.exe'
        del self.files[n],self.parts['EmDiTech']['files'][n]
        with self.assertRaises(ValueError): self.validate()
    def test_user_paths(self):
        for n in ('EmDiTech/data/foo','Memoria/memorydb/foo','Localserver/engine/auth.json','EmDiTech/app/../settings','EmDiTech/models/a.gguf','EmDiTech/runtime/a.sqlite'):
            self.add(n,b'private')
            with self.assertRaises(ValueError):self.validate()
            del self.files[n],self.parts[n.split('/')[0]]['files'][n]
    def test_extra_file(self):
        self.files['EmDiTech/runtime/untracked.dll']=b'x'
        with self.assertRaises(ValueError):self.validate()
    def test_native_mismatch(self):
        self.add('EmDiTech/manifest.json',self.files['EmDiTech/manifest.json'].replace(b'1.0.0',b'1.0.1'))
        with self.assertRaises(ValueError):self.validate()
if __name__=='__main__':unittest.main()
