"""Reconcile trusted public repositories. Never run downloaded release code."""
import os, json, hashlib, pathlib, tempfile, re, urllib.request, urllib.parse, zipfile, datetime, shutil, sys, subprocess, copy
from contextlib import nullcontext

HERE=pathlib.Path(__file__).resolve().parent
SITE=HERE.parents[1]
def read(path):return json.loads(path.read_text('utf-8-sig'))
CAT=read(HERE/'catalog.json')
CONTROL=read(HERE/'controls.json')['releases']
class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,url):
        u=urllib.parse.urlsplit(url)
        if u.scheme!='https' or u.netloc not in ('release-assets.githubusercontent.com','objects.githubusercontent.com'):
            raise ValueError('Untrusted redirect')
        return super().redirect_request(req,fp,code,msg,headers,url)

def need(condition,message):
    if not condition: raise ValueError(message)

def version(v):
    need(isinstance(v,str) and len(v)<=128,'Client version length')
    need(re.fullmatch(r'(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?',v,re.ASCII),v)
    major,_,pre=v.partition('-')
    parts=[]
    if pre:
        for x in pre.split('.'):
            if x.isdigit():need(x=='0' or x[0]!='0','Invalid prerelease')
            parts.append((0,int(x)) if x.isdigit() else (1,x))
    return (*map(int,major.split('.')),not pre,tuple(parts))

def releases(repo):
    for i in range(1,10001):
        url=f'https://api.github.com/repos/AdamAnomatik/{repo}/releases?per_page=100&page={i}'
        with urllib.request.build_opener(SafeRedirect).open(url,timeout=45) as r:page=json.load(r)
        yield from page
        if len(page)<100:return
    raise ValueError('Pagination limit')

def notes(body):
    lines={'ru':[],'en':[]}
    for l in (body or '')[:12000].splitlines():
        l=l.strip(' \t#*•-')
        if not l or 'sha256' in l.lower() or re.fullmatch('[a-fA-F0-9]{64}.*',l):continue
        lang='ru' if re.search('[А-Яа-яЁё]',l) else 'en'
        lines[lang].append(l[:520])
    return lines

def authenticode(stream,pin,local=None):
    # No release file is run. Native trust and publisher checks happen on Windows.
    if pin:need(re.fullmatch('[a-f0-9]{64}',pin),'Invalid publisher fingerprint')
    with tempfile.TemporaryDirectory() as d:
        path=local or pathlib.Path(d)/'candidate.exe'
        if local is None:
            with path.open('wb') as copied:shutil.copyfileobj(stream,copied)
        subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(HERE/'publisher.ps1'),str(path),pin or 'unsigned'],check=True)

def verify(src,item,meta,exe,*,local=None):
    # A local read-only file already has random access. Remote streams always use a private spool.
    if local is not None:
        need(isinstance(local,pathlib.Path) and local.is_file() and not local.is_symlink() and
             os.path.samestat(local.stat(),os.fstat(src.fileno())) and not src.writable() and
             src.seekable() and src.tell()==0,'Invalid local file')
    sha=hashlib.sha256()
    count=0
    with (tempfile.TemporaryFile() if local is None else nullcontext(src)) as f:
        while b:=src.read(1024*1024):
            count+=len(b)
            need(count<=item['fileSize'],'Oversize')
            sha.update(b)
            if local is None:f.write(b)
        need(f.tell()==item['fileSize'] and sha.hexdigest()==item['sha256'],'Hash mismatch')
        f.seek(0)
        editor=item['type']=='editor-zip'
        portable=item['type']=='portable-zip'
        suite=item['type']=='emdi-suite'
        if not editor and not portable and not suite and item['type']!='emdi-zip':
            need(f.read(2)==b'MZ','No MZ');f.seek(60);f.seek(int.from_bytes(f.read(4),'little'))
            need(f.read(4)==b'PE\0\0','No PE')
            f.seek(0)
            if local is None:authenticode(f,item.get('publisher',''))
            else:
                authenticode(f,item.get('publisher',''),local)
                with local.open('rb') as current:
                    need(hashlib.file_digest(current,'sha256').hexdigest()==item['sha256'],'Local file changed')
            return (item['sha256'],None)
        with zipfile.ZipFile(f) as z:
            names=z.namelist()
            need(len(names)<=12000 and len(names)==len(set(n.casefold() for n in names)) and
                 sum(x.file_size for x in z.infolist())<4294967296,'Invalid ZIP')
            for n in names:
                need(not any(p in ('','..','.') or p.endswith((' ','.')) for p in n.split('/')) and not re.search(r'[\\:~]',n),'Invalid path')
                notice=meta['id']=='simplbuild' and n in ('ThirdParty/.NET-LICENSE.txt','ThirdParty/.NET-ThirdPartyNotices.txt')
                if n!='.emdi-package.json' and not suite and not notice:
                    need(not re.search(r'(^|/)(\.|unins|settings\.json|config\.json|history\.json|license\.json|user\.config|(?:data|profiles?|backups?)/)|\.(db|sqlite3?|pfx|pem|key|ini|user)$|~',n,re.I),'Personal file in payload')
            if portable:
                helper='EmDi.Update.exe'
                need(meta['kind']=='portable' and set(names)=={exe,helper},'Incomplete portable ZIP')
            elif editor:
                need(meta['id']=='emdiengine' and all(n.startswith('EmDiTech/') for n in names),'Editor layout')
                exe='EmDiTech/'+exe
                helper='EmDiTech/EmDi.Update.exe'
            else:
                helper='EmDi.Update.exe'
                if meta.get('kind')=='portable':need(len(names)==3,'Portable image')
                need(z.getinfo('.emdi-package.json').file_size<4096 and json.loads(z.read('.emdi-package.json'))==meta,'Identity')
                if suite:
                    import suite_package
                    suite_package.verify_zip(z,meta)
                    exe='EmDiTech/'+exe
                    helper='EmDiTech/EmDi.Update.exe'
                else:
                    need(meta['id']!='emditech','Native suite package required')
            for n in (exe,helper):
                with z.open(n) as stream:need(stream.read(2)==b'MZ',n)
                with z.open(n) as stream:authenticode(stream,item.get('publisher',''))
            with z.open(exe) as stream:
                header=stream.read(65536)
                offset=int.from_bytes(header[60:64],'little')
                arch={'x64':0x8664,'x86':0x014c,'arm64':0xaa64}[meta['architecture']]
                need(header[offset:offset+4]==b'PE\0\0' and int.from_bytes(header[offset+4:offset+6],'little')==arch,'Wrong PE machine')
            with z.open(helper) as stream:
                digest=hashlib.file_digest(stream,'sha256').hexdigest()
                need(digest in read(HERE/'trusted-clients.json'),'Unapproved update client')
            need(z.testzip() is None,'Invalid CRC')
            with z.open(exe) as stream:
                return (hashlib.file_digest(stream,'sha256').hexdigest(),digest)

def download(item,meta,exe):
    with urllib.request.build_opener(SafeRedirect).open(item['downloadUrl'],timeout=120) as src:return verify(src,item,meta,exe)

def prefix(app,c):
    return app+'-v' if c['repo']=='AdamAnomatik.github.io' else 'v'

def extract(app,c,r,check):
    tag=r['tag_name'];start=prefix(app,c)
    need(tag.startswith(start),'Tag belongs to a different product')
    v=tag[len(start):];version(v)
    url='https://github.com/AdamAnomatik/'+c['repo']+'/releases/'
    need(r['html_url']==url+'tag/'+tag and r['published_at'],'Unexpected release')
    ctl=CONTROL.get(app+'/'+v,{})
    status=ctl.get('status','active')
    need(status in ('active','paused','revoked'),'Unknown release state')
    channel='test' if r['prerelease'] or '-' in v else 'stable'
    data=dict(id=app,name=c['name'],version=v,channel=channel,releaseDate=r['published_at'],releaseUrl=r['html_url'],
        status=status,mandatory=bool(ctl.get('mandatory',False)),minimumClient=1,minimumWindowsBuild=c['build'],
        minimumSupportedVersion=ctl.get('minimum',c['minimum']),changelog=notes(r['body']),assets=[])
    need(version(data['minimumSupportedVersion'])<=version(v),'Minimum exceeds release')
    if status!='active':return data
    assets={a['name']:a for a in r['assets']}
    need(len(assets)==len(r['assets']),'Duplicate release asset')
    for spec in c.get('variants',[{}]):
        kind=spec.get('kind',c.get('kind','installed'));arch=spec.get('architecture','x64')
        main=spec.get('file',c['file']).format(v=v)
        pkg=f'{app}-{v}-{kind}-{arch}.emdi.zip'
        main_type=spec.get('type',c['type'])
        if main_type=='portable-exe':
            portable_zip=c['name']+'-'+v+'-win-x64-portable.zip'
            if portable_zip in assets:
                main,main_type=portable_zip,'portable-zip'
        expected=[(main,main_type)]
        if not c.get('notifyOnly') and (c.get('optional') or pkg in assets or version(v)>version(c['minimum'])):
            expected.append((pkg,c.get('package','emdi-zip')))
        primary=None
        for name,typ in expected:
            need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,192}',name) and '..' not in name,'Client asset name')
            need(name in assets,'Missing '+name)
            a=assets[name]
            need(a['state']=='uploaded' and 0<a['size']<2147483648 and
                a['browser_download_url']==url+'download/'+tag+'/'+name and
                re.fullmatch('sha256:[0-9a-f]{64}',a.get('digest') or ''),'Incomplete asset '+name)
            item=dict(fileName=name,type=typ,kind=kind,architecture=arch,fileSize=a['size'],
                sha256=a['digest'][7:],downloadUrl=a['browser_download_url'],publisher=c.get('publisher',''))
            identity=check(item,dict(id=app,version=v,kind=kind,architecture=arch),c['exe'])
            if kind=='portable':
                if typ=='emdi-zip':
                    if primary is not None:
                        need(identity and primary[0]==identity[0] and (primary[1] is None or primary[1]==identity[1]),'Portable binaries differ')
                else:primary=identity
            data['assets'].append(item)
    return data

def reconcile(previous,rows):
    # A pause retains the fingerprint of the original asset list, never a download link.
    def proof(assets):
        return hashlib.sha256(json.dumps(assets,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    for old in previous:
        match=next((x for x in rows if x['version']==old['version']),None)
        if match is None:continue
        need(old['channel']==match['channel'],'Channel changed under an existing tag')
        need(old['status']!='revoked' or match['status']=='revoked','Revocation is final for this tag')
        if match['status']!='active':
            digest=proof(old['assets']) if old['status']=='active' else old.get('assetFingerprint')
            if digest:match['assetFingerprint']=digest
        elif old['status']=='paused':
            need(old.get('assetFingerprint')==proof(match['assets']),'Paused assets changed or missing approval')

def generate(fetch=releases,check=download,previous=None):
    now=datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    out=dict(schemaVersion=1,generatedAt=now.isoformat(),expiresAt=(now+datetime.timedelta(days=10)).isoformat(),applications={})
    catalog={}
    for app,c in CAT.items():
        best={}
        start=prefix(app,c)
        if c['repo'] not in catalog:catalog[c['repo']]=list(fetch(c['repo']))
        for r in catalog[c['repo']]:
            if r['draft'] or not r['published_at'] or not r['tag_name'].startswith(start):continue
            v=r['tag_name'][len(start):]
            if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?',v):continue
            key=version(v)
            if key<version(c['minimum']):continue
            need(c['exe'].endswith('.exe') and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}',c['repo']),'Invalid catalog entry')
            ch='test' if r['prerelease'] or '-' in v else 'stable'
            if ch not in best or key>best[ch][0]:best[ch]=(key,r)
        retired={}
        for old in (previous or {}).get('applications',{}).get(app,[]):
            state=CONTROL.get(app+'/'+old['version'],{}).get('status')
            ch=old['channel']
            if state in ('revoked','paused') and (ch not in best or version(old['version'])>best[ch][0]):
                # The initial digest-only pins omit name, which the client checks even on inactive rows.
                retired[ch]=dict(old,name=c['name'],status=state,assets=[])
        if not best and not retired and c.get('optional') and app not in (previous or {}).get('applications',{}):
            continue
        need(best or retired,'No public release for '+app)
        out['applications'][app]=[retired[ch] if ch in retired else extract(app,c,best[ch][1],check)
            for ch in sorted(set(best)|set(retired))]
        reconcile((previous or {}).get('applications',{}).get(app,[]),out['applications'][app])
    need(all(c.get('optional') or k in out['applications'] for k,c in CAT.items()),'Incomplete catalog')
    return out

def update_site(out,root=SITE):
    home=(root/'index.html').read_text('utf8')
    for app,items in out['applications'].items():
        c=CAT[app]
        if c['repo']=='AdamAnomatik.github.io':continue
        for r in items:
            if r['channel']!='stable' or r['status']!='active':continue
            path=root/app/'index.html'
            if not path.exists():continue
            def change(html):
                base='https://github.com/AdamAnomatik/'+c['repo']+'/releases/'
                match=re.search(re.escape(base)+r'download/v(\d+\.\d+\.\d+)/([^"\s]+)',html)
                if not match or version(match[1])>=version(r['version']):return html
                download=r['assets'][0]
                if download['kind']=='portable' and download['type']!='portable-zip':
                    download=next((a for a in r['assets'] if a['type']=='emdi-zip'),download)
                old_url=match[0]
                # Only change the complete URL. A .sha256 sidecar is a separate asset.
                html=re.sub(re.escape(old_url)+r'(?=")',lambda _:download['downloadUrl'],html)
                html=html.replace(base+'tag/v'+match[1]+'"',r['releaseUrl']+'"')
                checksum=r'<a href="'+re.escape(old_url)+r'\.sha256">SHA-256</a>'
                checksum=r'(?:'+checksum+r'|<span>SHA-256 <code data-emdi-sha style="overflow-wrap:anywhere">[a-f0-9]{64}</code></span>)'
                html=re.sub(checksum,lambda _:'<span>SHA-256 <code data-emdi-sha style="overflow-wrap:anywhere">'+download['sha256']+'</code></span>',html)
                if download['type'] in ('emdi-zip','portable-zip') and download['kind']=='portable':
                    mb=round(download['fileSize']/1048576,1)
                    for language in ('Скачать','Download'):
                        html=html.replace(language+' '+c['exe'],language+' ZIP')
                    html=html.replace('>'+c['exe']+' ↓','>ZIP ↓')
                    html=re.sub(r'>[\d.,]+ МБ · (?:Без установки и цифровой подписи|Распакуйте оба файла в одну папку)<',
                                f'>{mb:g} МБ · Распакуйте оба файла в одну папку<',html)
                    html=re.sub(r'>[\d.,]+ MB · (?:Portable, unsigned executable|Extract both files into one folder)<',
                                f'>{mb:g} MB · Extract both files into one folder<',html)
                    html=html.replace('ZIP · '+match[1]+'<','ZIP · '+r['version']+'<')
                # Keep filenames, image captions, historical notes and older-release URLs intact.
                name='(?:Копия|DesktopCopy)' if app=='desktopcopy' else re.escape(c['name'])
                titles='(?:<title>|<meta [^>]+content=")'+name+' '
                return re.sub(r'(?P<prefix>>v?|"softwareVersion"\s*:\s*"|>Скачать |>Download |>Version |>Версия |· v|>Открыть релиз |>Open release |'+titles+')'+re.escape(match[1])+r'(?![\d.])',lambda m:m['prefix']+r['version'],html)
            html=path.read_text('utf8');new=change(html)
            if html!=new:path.write_text(new,'utf8')
            pattern=r'<article\b[^>]*data-repo="'+re.escape(c['repo'])+r'"[^>]*>.*?</article>'
            def article(m):
                block=change(m[0])
                def badge(v):
                    if version(v[2])>=version(r['version']):return v[0]
                    return v[1]+r['version']
                return re.sub(r'(<span class="catalog-row-ver">v?)(\d+\.\d+\.\d+)(?=</span>)',badge,block)
            home=re.sub(pattern,article,home,flags=re.S)
    if home!=(root/'index.html').read_text('utf8'):(root/'index.html').write_text(home,'utf8')

def same_tag(old,current,approval):
    if old==current:return True
    # A reviewed exception may rotate only an installer under its existing name.
    # New executable update packages must always get a new version.
    if len(old)!=len(current):return False
    for before,after in zip(old,current):
        if before==after:continue
        if {before['type'],after['type']} & {'emdi-zip','editor-zip','emdi-suite'}:return False
        if {**before,'sha256':after['sha256'],'fileSize':after['fileSize']}!=after:return False
        if approval.get(before['sha256'])!=after['sha256']:return False
    return True

def check_changes(old,out):
    if old:
        for app,rows in old['applications'].items():
            for oldrow in rows:
                matching=[r for r in out['applications'].get(app,[]) if r['channel']==oldrow['channel']]
                if not matching or version(matching[0]['version'])<version(oldrow['version']):
                    need(CONTROL.get(app+'/'+oldrow['version'],{}).get('status')=='revoked','Unexpected release disappearance')
                elif matching[0]['version']==oldrow['version'] and oldrow['status']==matching[0]['status']=='active':
                    ctl=CONTROL.get(app+'/'+oldrow['version'],{})
                    need(same_tag(oldrow['assets'],matching[0]['assets'],ctl.get('approvedReplacement',{})),'Asset changed under an existing tag')
def verified_previous(dest):
    sig=dest.with_name(dest.name+'.sig')
    if not dest.exists() and not sig.exists():return None
    need(dest.is_file() and sig.is_file(),'Incomplete signed manifest pair')
    raw=dest.read_bytes()
    need(0<len(raw)<4194304,'Invalid prior manifest length')
    subprocess.run(['node',str(HERE/'sign.cjs'),str(dest),str(HERE/'public.pem'),'verify'],check=True)
    need(dest.read_bytes()==raw,'Manifest changed during verification')
    return json.loads(raw)

def restrict_previous(old,now=None):
    """Issue only stricter controls without waiting for any network request.

    The caller supplies the verified previous feed, never the first-run asset pins.
    Never renew a stale release or turn a pause into an activation on this path.
    """
    now=now or datetime.datetime.now(datetime.timezone.utc)
    issued=datetime.datetime.fromisoformat(old['generatedAt'])
    expires=datetime.datetime.fromisoformat(old['expiresAt'])
    need(issued<=now and issued<expires<=issued+datetime.timedelta(days=15),'Invalid prior manifest times')
    if expires<=now:return None
    out=copy.deepcopy(old)
    changed=False
    for app,rows in out['applications'].items():
        for r in rows:
            status=CONTROL.get(app+'/'+r['version'],{}).get('status')
            if status=='revoked' and r['status'] in ('active','paused') or status=='paused' and r['status']=='active':
                r.update(status=status,assets=[])
                changed=True
        reconcile(old['applications'][app],rows)
    if not changed:return None
    need(issued<now,'Restricted feed must be newer than its predecessor')
    out['generatedAt']=now.isoformat()
    return out

def main():
    dest=SITE/'updates'/'updates.json'
    old=verified_previous(dest)
    # Pin previously observed assets even on the first run, before Pages has a signed feed.
    previous=old if old is not None else read(HERE/'initial-assets.json')
    restricted=restrict_previous(old) if old is not None else None
    out=restricted if restricted is not None else generate(previous=previous)
    check_changes(previous,out)
    if old and out['applications']==old['applications'] and datetime.datetime.fromisoformat(old['expiresAt'])>datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(days=4):
        update_site(out)
        return
    dest.parent.mkdir(exist_ok=True)
    raw=json.dumps(out,ensure_ascii=False,indent=2)+'\n'
    need(len(raw.encode())<4194304 and json.loads(raw)==out,'JSON validation')
    dest.write_bytes(raw.encode())
    # A safety-only refresh must not wait for or alter product pages.
    if restricted is None:update_site(out)
if __name__=='__main__':main()
