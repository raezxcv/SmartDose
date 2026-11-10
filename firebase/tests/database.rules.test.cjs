const test = require('node:test');
const assert = require('node:assert/strict');
const { createRequire } = require('node:module');
const path = require('node:path');
const clientRequire = createRequire(path.resolve(__dirname, '../package.json'));
const { initializeApp, deleteApp } = clientRequire('firebase/app');
const { getDatabase, connectDatabaseEmulator, ref, get, set, update, remove, serverTimestamp, goOffline } = clientRequire('firebase/database');

const emulator = process.env.FIREBASE_DATABASE_EMULATOR_HOST;
assert.match(emulator || '', /^127\.0\.0\.1:\d+$/, 'Run only through the local Firebase Database emulator.');
const projectId = process.env.GCLOUD_PROJECT;
assert.ok(projectId?.startsWith('demo-'), 'Use a demo project; this suite must never contact production.');
const namespace = `${projectId}-default-rtdb`;
const [host, port] = emulator.split(':');
const deviceId = 'SD-0124';
const apps = [];
const devicePath = `hardware/${deviceId}`;

function databaseFor(uid) {
  const app = initializeApp({ projectId, databaseURL: `https://${namespace}.firebaseio.com` }, uid || 'anonymous');
  const database = getDatabase(app);
  connectDatabaseEmulator(database, host, Number(port), uid ? { mockUserToken: { sub: uid, user_id: uid } } : undefined);
  apps.push({ app, database });
  return database;
}

const owner = databaseFor('patient-a');
const caregiver = databaseFor('caregiver-a');
const admin = databaseFor('admin-a');
const device = databaseFor('device-auth-a');
const unrelated = databaseFor('unrelated-user');
const anonymous = databaseFor(null);

async function seed(value) {
  const response = await fetch(`http://${emulator}/.json?ns=${namespace}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer owner' }, body: JSON.stringify(value)
  });
  assert.equal(response.status, 200, 'Local emulator admin seed failed');
}

function command(id = 'command-a', overrides = {}) {
  return { id, patientUid: 'patient-a', type: 'servo', angle: 90,
    status: 'pending', requestedAt: serverTimestamp(), ...overrides };
}

function commandRef(database, id = 'command-a') { return ref(database, `${devicePath}/commands/${id}`); }
async function denied(operation) { await assert.rejects(operation, /permission.denied/i); }

test.beforeEach(async () => {
  await seed({ deviceAuthUids: { [deviceId]: 'device-auth-a' }, hardwareAdmins: { 'admin-a': true },
    hardware: { [deviceId]: { access: { patientUid: 'patient-a', caregiverUids: { 'caregiver-a': true }, updatedAt: Date.now() } } } });
});

test.after(async () => {
  await Promise.all(apps.map(async ({ app, database }) => { goOffline(database); await deleteApp(app); }));
});

test('anonymous and unrelated users cannot read or create actuator commands', async () => {
  for (const database of [anonymous, unrelated]) {
    await denied(get(ref(database, `${devicePath}/commands`)));
    await denied(set(commandRef(database), command()));
  }
});

test('owner and patient-approved caregiver can create pending commands', async () => {
  for (const [index, database] of [owner, caregiver].entries()) {
    const id = `authorized-${index}`;
    await set(commandRef(database, id), command(id));
    assert.equal((await get(commandRef(database, id))).val().status, 'pending');
  }
});

test('only the patient and linked caregiver can request schedule resumption', async () => {
  for (const [i, database] of [owner, caregiver].entries()) {
    const id = `resume-${i}`;
    await set(commandRef(database, id), command(id, { type: 'resume_schedules', angle: null }));
    assert.equal((await get(commandRef(database, id))).val().status, 'pending');
  }
  for (const database of [unrelated, anonymous, device, admin]) {
    await denied(set(commandRef(database, 'resume-denied'), command('resume-denied',
      { type: 'resume_schedules', angle: null })));
  }
  await denied(set(commandRef(caregiver, 'resume-wrong-owner'), command('resume-wrong-owner',
    { type: 'resume_schedules', angle: null, patientUid: 'patient-b' })));
  await denied(set(commandRef(caregiver, 'resume-slot'), command('resume-slot',
    { type: 'resume_schedules', angle: null, slot: 1, quantity: 1 })));
});

test('only the registered device can claim and acknowledge a resume request once', async () => {
  const id = 'resume-once';
  await set(commandRef(caregiver, id), command(id, { type: 'resume_schedules', angle: null }));
  for (const database of [owner, caregiver, unrelated]) {
    await denied(update(commandRef(database, id), { status: 'processing', receivedAt: serverTimestamp() }));
  }
  await update(commandRef(device, id), { status: 'processing', receivedAt: serverTimestamp() });
  await update(commandRef(device, id), { status: 'completed', completedAt: serverTimestamp() });
  await denied(update(commandRef(device, id), { status: 'processing', completedAt: null }));
  await denied(update(commandRef(device, id), { status: 'failed', error: 'late result' }));
});

test('selected emergency uses the existing dispense command schema', async () => {
  await set(commandRef(caregiver, 'emergency_slot'), command('emergency_slot',
    {type: 'dispense', angle: null, slot: 7, quantity: 1}));
  const saved = (await get(commandRef(caregiver, 'emergency_slot'))).val();
  assert.equal(saved.slot, 7);
  for (const [id, slot, quantity] of [['bad-slot', 11, 1], ['bad-quantity', 7, 2]]) {
    await denied(set(commandRef(caregiver, id), command(id,
      {type: 'dispense', angle: null, slot, quantity: id === 'bad-quantity' ? 6 : quantity})));
  }
});

test('the patient in a new command must match the device ACL', async () => {
  await denied(set(commandRef(owner), command('command-a', { patientUid: 'patient-b' })));
});

test('clients cannot create processing/completed commands or forge hardware timestamps', async () => {
  await denied(set(commandRef(owner), command('command-a', { status: 'completed', receivedAt: serverTimestamp(), completedAt: serverTimestamp() })));
  await denied(set(commandRef(owner), command('command-a', { receivedAt: serverTimestamp() })));
});

test('IDs, timestamp freshness, supported types, parameters, and unknown fields are validated', async () => {
  for (const overrides of [
    { id: 'different-id' }, { requestedAt: Date.now() - 121_000 }, { requestedAt: Date.now() + 60_000 },
    { type: 'arbitrary' }, { angle: 181 }, { angle: 1.5 }, { angle: null }, { angle: 90, slot: 1 },
    { type: 'dispense', angle: null, slot: 1, quantity: 6 },
    { type: 'dispense', angle: null, slot: 0, quantity: 1 }, { unsupportedField: true }
  ]) await denied(set(commandRef(owner), command('command-a', overrides)));
});

test('device authentication cannot originate pending actuator commands', async () => {
  await denied(set(commandRef(device), command()));
});

test('only the registered device can claim a command and complete it', async () => {
  await set(commandRef(owner), command());
  for (const database of [owner, caregiver, admin, unrelated]) {
    await denied(update(commandRef(database), { status: 'processing', receivedAt: serverTimestamp() }));
  }
  await update(commandRef(device), { status: 'processing', receivedAt: serverTimestamp() });
  await update(commandRef(device), { status: 'completed', completedAt: serverTimestamp() });
  assert.equal((await get(commandRef(owner))).val().status, 'completed');
});

test('device claims cannot alter the original patient, type, angle, quantity, or ID', async () => {
  await set(commandRef(owner), command());
  for (const change of [{ patientUid: 'patient-b' }, { type: 'restart' }, { angle: 0 }, { id: 'other' }, { quantity: 1 }]) {
    await denied(update(commandRef(device), { status: 'processing', receivedAt: serverTimestamp(), ...change }));
  }
});

test('terminal statuses require processing and cannot be replayed or overwritten', async () => {
  await set(commandRef(owner), command());
  await denied(update(commandRef(device), { status: 'completed', completedAt: serverTimestamp() }));
  await update(commandRef(device), { status: 'processing', receivedAt: serverTimestamp() });
  await update(commandRef(device), { status: 'failed', error: 'No drop detected', completedAt: serverTimestamp() });
  await denied(update(commandRef(device), { status: 'processing' }));
  await denied(update(commandRef(device), { status: 'completed', completedAt: serverTimestamp() }));
});

test('an expired pending command can be claimed and rejected without replaying it', async () => {
  const body = { deviceAuthUids: { [deviceId]: 'device-auth-a' },
    hardware: { [deviceId]: { access: { patientUid: 'patient-a' },
      commands: { old: command('old', { requestedAt: Date.now() - 125_000 }) } } } };
  await seed(body);
  await update(commandRef(device, 'old'), { status: 'processing', receivedAt: serverTimestamp() });
  await update(commandRef(device, 'old'), { status: 'rejected', error: 'Expired', completedAt: serverTimestamp() });
});

test('client users cannot delete commands, including an allowlisted admin user', async () => {
  await set(commandRef(owner), command());
  for (const database of [owner, caregiver, admin, device]) await denied(remove(commandRef(database)));
});

test('static hardware access cannot be changed by any client, including device and allowlisted admin', async () => {
  for (const database of [owner, caregiver, admin, device, unrelated, anonymous]) {
    await denied(set(ref(database, `${devicePath}/access`), { patientUid: 'patient-b' }));
  }
  assert.equal((await get(ref(device, `${devicePath}/access`))).val().patientUid, 'patient-a');
});

test('privileged identity maps are unreadable and unwritable to every client identity', async () => {
  for (const database of [owner, caregiver, admin, device, anonymous]) {
    await denied(get(ref(database, 'deviceAuthUids')));
    await denied(set(ref(database, 'deviceAuthUids/SD-OTHER'), 'unrelated-user'));
    await denied(get(ref(database, 'hardwareAdmins')));
    await denied(set(ref(database, 'hardwareAdmins/unrelated-user'), true));
  }
});

test('only the registered device can read or write schedule dispatch flags', async () => {
  await set(ref(device, `${devicePath}/dispatched/2026-10-25/schedule-a`), true);
  assert.equal((await get(ref(device, `${devicePath}/dispatched/2026-10-25/schedule-a`))).val(), true);
  for (const database of [owner, caregiver, admin, unrelated, anonymous]) {
    await denied(get(ref(database, `${devicePath}/dispatched`)));
    await denied(set(ref(database, `${devicePath}/dispatched/forged`), true));
  }
});

test('unrecognized hardware paths and root enumeration stay denied', async () => {
  for (const database of [owner, caregiver, admin, device, anonymous]) {
    await denied(get(ref(database, '/')));
    await denied(set(ref(database, `${devicePath}/legacy_servo`), 90));
  }
});


test('a patient may grant caregiver command access without an administrator', async () => {
  await remove(ref(owner, `${devicePath}/access/caregiverUids`));
  await denied(set(commandRef(caregiver), command()));
  await set(ref(owner, `${devicePath}/access/caregiverUids`), { 'caregiver-a': true });
  await set(commandRef(caregiver), command());
  assert.equal((await get(commandRef(owner))).val().status, 'pending');
});

test('caregiver, stranger, device, and legacy admin cannot self-grant or replace patient assignment', async () => {
  for (const database of [caregiver, unrelated, device, admin, anonymous]) {
    await denied(set(ref(database, `${devicePath}/access/caregiverUids/another-caregiver`), true));
    await denied(set(ref(database, `${devicePath}/access/patientUid`), 'unrelated-user'));
  }
  await denied(set(commandRef(admin), command()));
  await denied(get(ref(admin, `${devicePath}/commands`)));
});

test('patient revocation blocks former caregiver commands immediately', async () => {
  await remove(ref(owner, `${devicePath}/access/caregiverUids/caregiver-a`));
  await denied(set(commandRef(caregiver), command()));
  await denied(get(ref(caregiver, `${devicePath}/commands`)));
  await denied(set(ref(caregiver, `${devicePath}/access/caregiverUids/caregiver-a`), true));
});

test('caregiver may remove only their own grant when unlinking', async () => {
  await denied(remove(ref(caregiver, `${devicePath}/access/caregiverUids`)));
  await remove(ref(caregiver, `${devicePath}/access/caregiverUids/caregiver-a`));
  await remove(ref(caregiver, `${devicePath}/access/caregiverUids/caregiver-a`));
  await denied(set(commandRef(caregiver), command()));
  await denied(set(ref(caregiver, `${devicePath}/access/caregiverUids/caregiver-a`), true));
});
