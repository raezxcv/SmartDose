// Read-only Pi diagnostic. Never print tokens, IDs, payloads, or ETag values.
const fs = require('fs');
const path = require('path');
const {spawnSync} = require('child_process');
const code = String.raw`
import json, re, sys
from urllib.parse import quote
import requests
from google.auth.transport.requests import Request
from google.oauth2 import service_account
try:
 path='/home/admin/smartpill/camera/service_account_key.json'
 creds=service_account.Credentials.from_service_account_file(path,scopes=['https://www.googleapis.com/auth/firebase.database','https://www.googleapis.com/auth/userinfo.email'])
 creds.refresh(Request())
 s=requests.Session(); s.trust_env=False
 base='https://smart-pill-dispenser-baa02-default-rtdb.firebaseio.com/hardware/SD-0124/commands'
 headers={'Authorization':'Bearer '+creds.token}
 r=s.get(base+'.json',headers=headers,timeout=(5,8),allow_redirects=False)
 print('Commands HTTP:',r.status_code)
 rows=r.json() if r.status_code==200 else {}
 target=[k for k,v in rows.items() if isinstance(v,dict) and v.get('requestedAt')==1795054393374] if isinstance(rows,dict) else []
 print('Matching target count:',len(target))
 if len(target)!=1 or not re.fullmatch(r'emergency_[A-Za-z0-9_-]{1,118}',target[0]): raise ValueError('target')
 reqheaders={**headers,'X-Firebase-ETag':'true'}
 q=s.get(base+'/'+quote(target[0],safe='')+'.json',headers=reqheaders,timeout=(5,8),allow_redirects=False)
 print('Target GET HTTP:',q.status_code)
 etag=q.headers.get('ETag')
 print('ETag present:',bool(etag))
 if etag is not None:
  print('ETag length:',len(etag))
  print('ETag strict quote pattern:',bool(re.fullmatch(r'"[^"\r\n]{1,200}"',etag)))
  print('ETag weak prefix:',etag.startswith('W/'))
  print('ETag token safe characters:',bool(re.fullmatch(r'[A-Za-z0-9_\-"/.]+',etag)))
  print('ETag starts with double quote:',etag.startswith('"'))
  print('ETag ends with double quote:',etag.endswith('"'))
  print('ETag contains equals:', '=' in etag)
  print('ETag contains plus:', '+' in etag)
  print('ETag contains whitespace:',any(c.isspace() for c in etag))
  print('ETag printable ascii only:',all(33<=ord(c)<=126 for c in etag))
  print('ETag unquoted base64 pattern:',bool(re.fullmatch(r'[A-Za-z0-9_+/\-]{1,198}={0,2}',etag)))
 print('Target JSON is object:',isinstance(q.json(),dict) if q.status_code==200 else False)
except Exception as e:
 print('Diagnostic unavailable:',type(e).__name__)
 sys.exit(1)
`;
const args = ['-o','BatchMode=yes','-o','ConnectTimeout=5','-o','StrictHostKeyChecking=yes',
  '-o','UserKnownHostsFile='+path.resolve('.tools/gateway-ssh/known_hosts_tailscale'),
  '-i',path.resolve('.tools/gateway-ssh/id_ed25519'),'admin@100.121.32.63',
  '/home/admin/smartpill/camera/venv/bin/python -'];
const result=spawnSync('C:\\Program Files\\Git\\usr\\bin\\ssh.exe',args,{input:code,encoding:'utf8',timeout:50000,windowsHide:true});
const allowed=/^(?:Commands HTTP: \d{3}|Matching target count: \d+|Target GET HTTP: \d{3}|ETag present: (?:True|False)|ETag length: \d+|ETag strict quote pattern: (?:True|False)|ETag weak prefix: (?:True|False)|ETag token safe characters: (?:True|False)|ETag starts with double quote: (?:True|False)|ETag ends with double quote: (?:True|False)|ETag contains equals: (?:True|False)|ETag contains plus: (?:True|False)|ETag contains whitespace: (?:True|False)|ETag printable ascii only: (?:True|False)|ETag unquoted base64 pattern: (?:True|False)|Target JSON is object: (?:True|False)|Diagnostic unavailable: [A-Za-z]+)$/;
for(const line of (result.stdout||'').split(/\r?\n/)){if(line) console.log(allowed.test(line)?line:'Unexpected output withheld');}
if(result.status!==0||result.error){console.log('Read-only diagnostic did not complete.');process.exitCode=1;}
