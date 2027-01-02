"""Static validation of all three program modules, never execute a release in Actions."""
import hashlib, json, re

parts={'EmDiTech','Memoria','Localserver'}
files={'EmDiTech/'+n for n in ('manifest.json','Технический отдел.exe','Как пользоваться.txt',
       'Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2-LICENSE.txt',
       'WebView2Loader.dll','EmDi.Update.exe')}|{'Localserver/LocalServer.cmd'}
roots={'EmDiTech/'+n for n in ('app','runtime','models','cli','pdf-layout-vendor')}|{'Memoria/engine','Localserver/engine'}
must=files|{'EmDiTech/'+n for n in ('runtime/python.exe','runtime/pythonw.exe','runtime/python312._pth',
       'app/bootstrap.pyc','app/server.pyc','app/suite_admin.pyc','app/suite_install.pyc','cli/bin/codex.exe','models/llama-server.exe')}|{
       'Memoria/engine/memoria.pyc','Memoria/engine/server.pyc','Localserver/engine/localserver.pyc','Localserver/engine/lan_transport.pyc'}
exceptions={'EmDiTech/runtime/Lib/site-packages/docx/templates/default-docx-template/_rels/.rels',
    'EmDiTech/runtime/Lib/site-packages/numpy/_core/lib/npy-pkg-config/mlib.ini',
    'EmDiTech/runtime/Lib/site-packages/numpy/_core/lib/npy-pkg-config/npymath.ini',
    'Memoria/engine/encoder/1_Pooling/config.json','Memoria/engine/encoder/config.json'}
manifest='EmDiTech/suite.json'
def need(ok):
    if not ok: raise ValueError('Invalid suite payload')
def semver(v):
    need(re.fullmatch(r'(?:0|[1-9]\d{0,4})(?:\.(?:0|[1-9]\d{0,4})){2}',v,re.ASCII))
    return tuple(map(int,v.split('.')))
def validate(package,meta,sizes,opener):
    need(meta['id']=='emditech' and meta['kind']=='installed' and meta['architecture']=='x64')
    need(package['schema']==package['protocol']==1 and set(package)=={'schema','protocol','components'})
    modules=package['components']
    need(set(modules)==parts)
    versions={k:semver(v['version']) for k,v in modules.items()}
    need(versions['EmDiTech']==semver(meta['version']))
    seen=set()
    for k,value in modules.items():
        need(set(value)=={'version','requires','files'} and set(value['requires'])==parts-{k})
        for dep,v in value['requires'].items():
            want=semver(v)
            need(versions[dep][0]==want[0] and versions[dep]>=want)
        for n,rec in value['files'].items():
            p=n.split('/')
            need(p[0]==k and n.casefold() not in seen and (n in files or (len(p)>2 and '/'.join(p[:2]) in roots)))
            need(all(a not in ('','.','..') and not a.endswith(('.', ' ')) for a in p) and not re.search(r'[\\:~]',n))
            need(n in exceptions or not re.search(r'(^|/)(\.|unins|settings\.json|config\.json|history\.json|license\.json|user\.config|(?:data|profiles?|backups?)/)|\.(db|sqlite3?|pfx|pem|key|ini|user)$',n,re.I))
            need(p[-1].casefold() not in ('auth.json','credentials.json','session.txt','connection.json')
                 and not n.casefold().endswith(('.token','.gguf','.p12')))
            if '/'.join(p[:2]) in ('EmDiTech/app','Memoria/engine','Localserver/engine'):
                need('__pycache__' not in p and not n.casefold().endswith(('.py','.pyw')))
            need(set(rec)=={'size','sha256'} and type(rec['size']) is int and rec['size']==sizes[n] and (n not in must or sizes[n]>0))
            seen.add(n.casefold())
            with opener(n) as stream: need(hashlib.file_digest(stream,'sha256').hexdigest()==rec['sha256'])
    need(must<=sizes.keys() and len(seen)==len(sizes) and len(seen)<=11998)
    need(sizes['EmDiTech/manifest.json']<16777216)
    with opener('EmDiTech/manifest.json') as stream: native=json.load(stream)
    need(native.get('platform')=='windows-x64' and native.get('schema')==1 and native.get('localServerProtocol')==1)
    for k,field in [('EmDiTech','version'),('Localserver','localServer'),('Memoria','memory')]:
        need(native[field]==modules[k]['version'])
def verify_zip(z,meta):
    need(0<z.getinfo(manifest).file_size<4194304)
    validate(json.loads(z.read(manifest)),meta,{i.filename:i.file_size for i in z.infolist()
        if i.filename not in (manifest,'.emdi-package.json')},z.open)
