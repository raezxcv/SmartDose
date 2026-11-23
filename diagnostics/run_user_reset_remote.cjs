// Sends reviewed reset code to the already authorized Pi over pinned SSH.
// Default is read-only. The only accepted mutation flag is --apply.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const {spawnSync} = require('child_process');

const args = process.argv.slice(2);
if (args.length > 1 || (args.length && args[0] !== '--apply')) {
  console.error('Unsupported arguments.');
  process.exit(1);
}
const audit = JSON.parse(fs.readFileSync('.tools/caregiver-account-audit.json', 'utf8'));
const links = (audit.links || []).filter(x => x.status === 'active' &&
  typeof x.patientName === 'string' && x.patientName.toLowerCase().includes('jerricson') &&
  typeof x.patientUid === 'string' && x.patientUid.length > 0);
if (links.length !== 1) {
  console.error('Previously verified patient link unavailable.');
  process.exit(1);
}
const expectedOwnerHash = crypto.createHash('sha256').update(links[0].patientUid, 'utf8').digest('hex');
const scope = fs.readFileSync('diagnostics/user_reset_scope.py');
const adapter = fs.readFileSync('diagnostics/user_reset_pi.py');
if (!adapter.toString('utf8').includes("EXPECTED_OWNER_SHA256 = '" + expectedOwnerHash + "'")) {
  console.error('Previously verified patient does not match reset scope.');
  process.exit(1);
}
const email = Buffer.from('jomzramos282003@gmail.com').toString('base64');
const src = [
  'import os, sys, types, base64',
  `os.environ['SMARTDOSE_RESET_EXPECTED_OWNER_HASH'] = '${expectedOwnerHash}'`,
  `os.environ['SMARTDOSE_RESET_CAREGIVER_EMAIL'] = base64.b64decode('${email}').decode('utf-8')`,
  `scope = base64.b64decode('${scope.toString('base64')}')`,
  `adapter = base64.b64decode('${adapter.toString('base64')}')`,
  "mod = types.ModuleType('user_reset_scope')",
  "exec(compile(scope, '<scope>', 'exec'), mod.__dict__)",
  "sys.modules['user_reset_scope'] = mod",
  `sys.argv = ['user_reset_pi.py'${args.length ? ", '--apply'" : ''}]`,
  "exec(compile(adapter, '<adapter>', 'exec'), {'__name__': '__main__'})",
].join('\n');

const ssh = 'C:\\Program Files\\Git\\usr\\bin\\ssh.exe';
const sshArgs = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=yes',
  '-o', 'UserKnownHostsFile=' + path.resolve('.tools/gateway-ssh/known_hosts_tailscale'),
  '-i', path.resolve('.tools/gateway-ssh/id_ed25519'), 'admin@100.121.32.63',
  '/home/admin/smartpill/camera/venv/bin/python -'];
// Never kill an in-flight write on a timer: its outcome could be ambiguous.
// A dry-run is read-only and may be bounded locally.
const result = spawnSync(ssh, sshArgs, {input: src, encoding: 'utf8', timeout: args.length ? 0 : 90000, windowsHide: true});
// The reviewed remote code emits only sanitized status; do not echo SSH errors.
if (result.stdout) process.stdout.write(result.stdout);
if (result.error || result.status !== 0) {
  console.error('Remote reset verification did not complete; inspect state before any retry.');
  process.exit(1);
}
