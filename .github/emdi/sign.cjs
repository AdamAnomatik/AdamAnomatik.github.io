// Pass a PKCS#8 private PEM only to this step. Do not write it to the workspace.
const fs=require('node:fs'), crypto=require('node:crypto'), path=require('node:path');
const [file,pub,operation]=process.argv.slice(2);
const bytes=fs.readFileSync(file), publicKey=crypto.createPublicKey(fs.readFileSync(pub));
const manifest=JSON.parse(bytes);
if(publicKey.asymmetricKeyType!=='rsa'||publicKey.asymmetricKeyDetails.modulusLength<3072 ||
   manifest.schemaVersion!==1 || !Object.keys(manifest.applications).length)throw Error('Schema/key');
const sig=operation==='verify'?fs.readFileSync(file+'.sig'):crypto.sign('RSA-SHA256',bytes,process.env.EMDI_SIGNING_KEY);
if(!crypto.verify('RSA-SHA256',bytes,publicKey,sig))throw Error('Signature verification failed');
if(operation!=='verify')fs.writeFileSync(file+'.sig',sig);
