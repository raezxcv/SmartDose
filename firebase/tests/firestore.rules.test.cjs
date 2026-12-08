const test = require('node:test');
const assert = require('node:assert/strict');
const { createRequire } = require('node:module');
const path = require('node:path');
const clientRequire = createRequire(path.resolve(__dirname, '../package.json'));
const { initializeApp, deleteApp } = clientRequire('firebase/app');
const { createMockUserToken } = clientRequire('@firebase/util');
const { getFirestore, connectFirestoreEmulator, doc, getDocFromServer, setDoc, updateDoc,
  deleteDoc, getDocs, collection, query, where, serverTimestamp, Timestamp, terminate, setLogLevel,
  deleteField, writeBatch, orderBy } = clientRequire('firebase/firestore');

const emulator = process.env.FIRESTORE_EMULATOR_HOST;
assert.match(emulator || '', /^127\.0\.0\.1:\d+$/, 'Use only the local Firestore emulator.');
const projectId = process.env.GCLOUD_PROJECT;
assert.ok(projectId?.startsWith('demo-'), 'This test suite must never contact production.');
const [host, port] = emulator.split(':');
const base = `http://${emulator}/v1/projects/${projectId}/databases/(default)/documents`;
const deviceId = 'SD-0124';
const apps = [];
setLogLevel('silent');

function firestoreFor(uid) {
  const app = initializeApp({ projectId, apiKey: 'demo-key', appId: 'demo-app' }, uid || 'anonymous-firestore');
  const database = getFirestore(app);
  connectFirestoreEmulator(database, host, Number(port), uid ? { mockUserToken: { sub: uid, user_id: uid } } : undefined);
  apps.push({ app, database });
  return database;
}
const patient = firestoreFor('patient-a');
const caregiver = firestoreFor('caregiver-a');
const device = firestoreFor('device-auth-a');
const admin = firestoreFor('admin-a');
const unrelated = firestoreFor('unrelated-user');
const anonymous = firestoreFor(null);
const newPatient = firestoreFor('new-patient');
const newCaregiver = firestoreFor('new-caregiver');

function value(data) {
  if (data === null) return { nullValue: null };
  if (data instanceof Date) return { timestampValue: data.toISOString() };
  if (Array.isArray(data)) return { arrayValue: { values: data.map(value) } };
  if (typeof data === 'object') return { mapValue: { fields: fields(data) } };
  if (typeof data === 'boolean') return { booleanValue: data };
  if (typeof data === 'number') return { integerValue: String(data) };
  return { stringValue: data };
}
function fields(data) { return Object.fromEntries(Object.entries(data).map(([name, item]) => [name, value(item)])); }
async function adminCommit(documents) {
  const response = await fetch(`${base}:commit`, { method: 'POST', headers: {
    'Content-Type': 'application/json', Authorization: 'Bearer owner'
  }, body: JSON.stringify({ writes: Object.entries(documents).map(([name, data]) => ({ update: {
    name: `projects/${projectId}/databases/(default)/documents/${name}`, fields: fields(data)
  } })) }) });
  assert.equal(response.status, 200, 'Local emulator fixture commit failed');
}
async function denied(operation) { await assert.rejects(operation, /permission.denied|insufficient permissions/i); }
const schedule = () => ({ patientUid: 'patient-a', deviceId, compCode: 'C1', frequency: 'Daily',
  isActive: true, scheduledTime: Timestamp.fromDate(new Date('2026-10-26T00:00:00Z')), medicationName: 'Fixture medication' });

test.beforeEach(async () => {
  const clear = await fetch(`http://${emulator}/emulator/v1/projects/${projectId}/databases/(default)/documents`, { method: 'DELETE' });
  assert.equal(clear.status, 200);
  await adminCommit({
    'hardwareAccess/_admins': { uids: ['admin-a'] },
    [`hardwareAccess/${deviceId}`]: { deviceUid: 'device-auth-a', patientUid: 'patient-a', caregiverUids: ['caregiver-a'], adminUids: ['admin-a'] },
    'patientHardwareAccess/patient-a': { deviceId, deviceUid: 'device-auth-a', caregiverUids: ['caregiver-a'], adminUids: ['admin-a'] },
    [`devices/${deviceId}`]: { deviceId, patientUid: 'patient-a', patientName: 'Fixture patient', status: 'online', isOnline: true },
    'compartments/comp_1': { deviceId, patientUid: 'patient-a', compartmentNumber: 1, medicationName: 'Fixture medication', stockCount: 10 },
    'schedules/schedule-a': { ...schedule(), scheduledTime: new Date('2026-10-26T00:00:00Z') },
    'dispensingLogs/log-a': { deviceId, patientUid: 'patient-a', status: 'taken', timestamp: new Date() },
    'sms_queue/sms-a': { deviceId, patientUid: 'patient-a', to: '+639000000000', status: 'pending' },
    'users/patient-a': { uid: 'patient-a', name: 'Fixture patient', role: 'patient' },
    'users/caregiver-a': { uid: 'caregiver-a', name: 'Fixture caregiver', role: 'caregiver' },
    'users/caregiver-b': { uid: 'caregiver-b', name: 'Second fixture caregiver', role: 'caregiver' },
    'users/unrelated-user': { uid: 'unrelated-user', name: 'Unrelated fixture', role: 'patient' },
    'admins/fake-admin': { role: 'admin', status: 'active' }
  });
});
test.after(async () => { await Promise.all(apps.map(async ({ app, database }) => { await terminate(database); await deleteApp(app); })); });

test('standby requests are scoped to the patient and linked caregiver', async () => {
  const path = ['devices', deviceId];
  await denied(updateDoc(doc(unrelated, ...path), {standbyRequested: true, standbyRequestId: 'unrelated-request'}));
  await denied(updateDoc(doc(device, ...path), {standbyRequested: true, standbyRequestId: 'device-request'}));
  await denied(updateDoc(doc(patient, ...path), {standbyRequested: 'yes', standbyRequestId: 'invalid-request'}));
  await denied(updateDoc(doc(caregiver, ...path), {standbyRequested: true, standbyRequestId: ''}));
  await denied(updateDoc(doc(caregiver, ...path), {standbyRequested: true, standbyRequestId: 'x'.repeat(65)}));
  await denied(updateDoc(doc(caregiver, ...path), {standbyRequested: true, standbyRequestId: 'path/segment'}));
  await denied(updateDoc(doc(patient, ...path), {standbyRequested: true, standbyRequestId: 'bad', standbyEspActive: true}));
  await updateDoc(doc(patient, ...path), {standbyRequested: true, standbyRequestId: 'patient-request'});
  await denied(updateDoc(doc(patient, ...path), {standbyRequested: false}));
  await denied(updateDoc(doc(patient, ...path), {standbyRequested: false, standbyRequestId: 'patient-request'}));
  await updateDoc(doc(caregiver, ...path), {standbyRequested: false, standbyRequestId: 'caregiver-request'});
});

test('only the device may report its standby acknowledgement', async () => {
  const path = ['devices', deviceId];
  await denied(updateDoc(doc(patient, ...path), {standbyEspActive: true, standbyEspRequestId: 'request'}));
  await denied(updateDoc(doc(caregiver, ...path), {standbyEspActive: true, standbyEspRequestId: 'request'}));
  await denied(updateDoc(doc(device, ...path), {standbyEspActive: 'yes', standbyEspRequestId: 'request'}));
  await denied(updateDoc(doc(device, ...path), {standbyEspCapable: true, standbyEspStateKnown: 'yes', standbyEspActive: true, standbyEspRequestId: 'request'}));
  await denied(updateDoc(doc(device, ...path), {standbyEspCapable: true, standbyEspStateKnown: true, standbyEspActive: true, standbyEspRequestId: 'x'.repeat(65)}));
  await updateDoc(doc(device, ...path), {standbyEspCapable: true, standbyEspStateKnown: false, standbyEspActive: false, standbyEspRequestId: '', standbyEspLastSeen: serverTimestamp()});
  await updateDoc(doc(device, ...path), {standbyEspCapable: true, standbyEspStateKnown: true, standbyEspActive: true, standbyEspRequestId: 'request', standbyEspLastSeen: serverTimestamp()});
  await denied(updateDoc(doc(device, ...path), {standbyCameraActive: true, standbyCameraRequestId: 'request'}));
});

test('standby device status includes a fresh server-generated timestamp', async () => {
  const ref = doc(device, 'devices', deviceId);
  const report = {standbyEspCapable: true, standbyEspStateKnown: true,
    standbyEspActive: true, standbyEspRequestId: 'new-request'};
  await denied(updateDoc(ref, report));
  await denied(updateDoc(ref, {...report, standbyEspLastSeen: Timestamp.fromDate(new Date('2020-01-01'))}));
  await updateDoc(ref, {...report, standbyEspLastSeen: serverTimestamp()});
  await denied(updateDoc(doc(patient, 'devices', deviceId), {standbyEspLastSeen: serverTimestamp()}));
});

test('standby requests require a reciprocal patient and device assignment', async () => {
  const path = ['devices', deviceId];
  await adminCommit({'patientHardwareAccess/patient-a': {deviceId: 'SD-OTHER', deviceUid: 'device-auth-a', caregiverUids: ['caregiver-a']}});
  await denied(updateDoc(doc(patient, ...path), {standbyRequested: true, standbyRequestId: 'stale-assignment'}));
  await denied(updateDoc(doc(caregiver, ...path), {standbyRequested: true, standbyRequestId: 'stale-caregiver'}));
  await adminCommit({'patientHardwareAccess/patient-a': {deviceId, deviceUid: 'device-auth-a', caregiverUids: ['caregiver-a']}});
  await adminCommit({[`devices/${deviceId}`]: {deviceId, patientUid: 'different-patient', isOnline: true}});
  await denied(updateDoc(doc(patient, ...path), {standbyRequested: true, standbyRequestId: 'wrong-owner'}));
  await adminCommit({[`devices/${deviceId}`]: {deviceId, patientUid: 'patient-a', isOnline: true}});
  await adminCommit({[`hardwareAccess/${deviceId}`]: {deviceUid: 'device-auth-a', patientUid: 'different-patient', caregiverUids: []}});
  await denied(updateDoc(doc(patient, ...path), {standbyRequested: true, standbyRequestId: 'wrong-hardware-owner'}));
});

test('push tokens are session-private and validate platform/timestamp', async () => {
  const path = 'pushTokens/patient-a/items/install';
  await setDoc(doc(patient, path), {token: 'TEST_TOKEN_123456789012345', platform: 'android', updatedAt: serverTimestamp()});
  await getDocFromServer(doc(patient, path));
  await denied(getDocFromServer(doc(caregiver, path)));
  await denied(getDocFromServer(doc(unrelated, path)));
  await denied(setDoc(doc(patient, path), {token: 'short', platform: 'android', updatedAt: serverTimestamp()}));
  await denied(setDoc(doc(patient, path), {token: 'TEST_TOKEN_123456789012345', platform: 'admin', updatedAt: serverTimestamp()}));
});
test('only patient can confirm a dispensed dose and cannot modify sensor evidence', async () => {
  await adminCommit({'dispensingLogs/release': {deviceId, patientUid: 'patient-a', status: 'dispensed', irVerified: true, quantity: 1}});
  await denied(updateDoc(doc(caregiver, 'dispensingLogs/release'), {status: 'taken', patientConfirmedBy: 'caregiver-a', patientConfirmedAt: serverTimestamp()}));
  await denied(updateDoc(doc(patient, 'dispensingLogs/release'), {status: 'taken', quantity: 2, patientConfirmedBy: 'patient-a', patientConfirmedAt: serverTimestamp()}));
  await updateDoc(doc(patient, 'dispensingLogs/release'), {status: 'taken', patientConfirmedBy: 'patient-a', patientConfirmedAt: serverTimestamp()});
  await denied(updateDoc(doc(patient, 'dispensingLogs/release'), {status: 'dispensed'}));
});
test('LCD challenge is readable only by its hardware identity and hides claim counters', async () => {
  const path = `hardwarePairingChallenges/${deviceId}`;
  await setDoc(doc(device, path), {pinHash: 'a'.repeat(64), salt: '0123456789abcdef', createdAt: serverTimestamp()});
  await getDocFromServer(doc(device, path));
  await denied(getDocFromServer(doc(patient, path)));
  await denied(getDocFromServer(doc(caregiver, path)));
  await denied(updateDoc(doc(device, path), {attempts: 0, claimedBy: 'device-auth-a'}));
  await denied(setDoc(doc(patient, path), {pinHash: 'b'.repeat(64), salt: '0123456789abcdef', createdAt: serverTimestamp()}));
});
test('legacy sensor taken permits patient confirmation without changing the hardware evidence', async () => {
  await adminCommit({'dispensingLogs/legacy': {deviceId, patientUid: 'patient-a', status: 'taken', irVerified: true, sourceEventId: 'SD-0124-event'}});
  await updateDoc(doc(patient, 'dispensingLogs/legacy'), {status: 'taken', patientConfirmedBy: 'patient-a', patientConfirmedAt: serverTimestamp()});
  await denied(updateDoc(doc(caregiver, 'dispensingLogs/legacy'), {patientConfirmedBy: 'caregiver-a', patientConfirmedAt: serverTimestamp()}));
});
test('hardware may report offline readiness but patients cannot forge camera proof', async () => {
  await updateDoc(doc(device, `devices/${deviceId}`), {autoDispensePaused: true, offlineScheduleReady: true,
    offlineScheduleCount: 2, offlineScheduleSyncedUtc: 1800000000, offlineSmsOutcome: 'unknown'});
  await denied(updateDoc(doc(patient, 'dispensingLogs/log-a'), {captureState: 'ready', capturedPhotoPath: 'forged'}));
  await denied(updateDoc(doc(caregiver, `devices/${deviceId}`), {offlineScheduleReady: false}));
});

test('anonymous access is denied for profiles, metadata, hardware, and medication data', async () => {
  for (const name of ['users/patient-a', `devices/${deviceId}`, `hardwareAccess/${deviceId}`, 'compartments/comp_1', 'schedules/schedule-a']) {
    await denied(getDocFromServer(doc(anonymous, name)));
    await denied(setDoc(doc(anonymous, name), { patientUid: 'patient-a' }));
  }
});

test('a newly registered patient can save and read their pairing QR without a device assignment', async () => {
  const uid = 'new-patient';
  const now = new Date('2026-10-25T13:00:00Z');
  const expiresAt = new Date(now.getTime() + 10 * 60 * 1000);
  assert.equal((await getDocFromServer(doc(newPatient, 'patientHardwareAccess', uid))).exists(), false);
  await setDoc(doc(newPatient, 'users', uid), {
    uid, name: 'New patient fixture', email: 'new-patient@example.invalid', role: 'patient',
    createdAt: now.toISOString(), updatedAt: now.toISOString()
  });
  await setDoc(doc(newPatient, 'patients', uid), {
    patientId: uid, name: 'New patient fixture', deviceId: '',
    faceEnrollmentStatus: 'pending', adherencePercent: 0, caregiverIds: [], createdAt: now.toISOString()
  });
  const token = {
    tokenId: 'fresh-patient-token', patientUid: uid, patientName: 'New patient fixture',
    patientEmail: 'new-patient@example.invalid', pairingCode: 'SPD-8F4K-91XQ',
    createdAt: now.toISOString(), expiresAt: Timestamp.fromDate(expiresAt),
    expiresAtIso: expiresAt.toISOString(), isUsed: false
  };
  const reference = doc(newPatient, 'pairing_tokens', token.tokenId);
  await setDoc(reference, token);
  const saved = (await getDocFromServer(reference)).data();
  assert.equal(saved.patientUid, uid);
  assert.equal(saved.pairingCode, token.pairingCode);
  assert.equal(saved.expiresAt.toMillis(), expiresAt.getTime());
  assert.equal(saved.isUsed, false);
  await denied(setDoc(doc(newPatient, 'pairing_tokens', 'forged-other-patient-token'), {
    ...token, tokenId: 'forged-other-patient-token', patientUid: 'patient-a'
  }));
});

test('owner, patient-approved caregiver, and device can read the device', async () => {
  for (const database of [patient, caregiver, device]) assert.equal((await getDocFromServer(doc(database, 'devices', deviceId))).exists(), true);
  await denied(getDocFromServer(doc(unrelated, 'devices', deviceId)));
});

test('bound patient queries work for the owner, approved caregiver, and device', async () => {
  for (const database of [patient, caregiver, device]) {
    const result = await getDocs(query(collection(database, 'schedules'), where('patientUid', '==', 'patient-a')));
    assert.equal(result.size, 1);
  }
  await denied(getDocs(query(collection(unrelated, 'schedules'), where('patientUid', '==', 'patient-a'))));
});

test('actual inventory, active schedule, and pending SMS query shapes are authorized', async () => {
  assert.equal((await getDocs(query(collection(patient, 'compartments'), where('deviceId', '==', deviceId)))).size, 1);
  assert.equal((await getDocs(query(collection(device, 'schedules'), where('patientUid', '==', 'patient-a'), where('isActive', '==', true)))).size, 1);
  assert.equal((await getDocs(query(collection(device, 'sms_queue'), where('patientUid', '==', 'patient-a'), where('status', '==', 'pending')))).size, 1);
});

test('caregiver inventory configuration, refill, and schedule form payloads work for their assigned patient', async () => {
  await adminCommit(Object.fromEntries(Array.from({ length: 10 }, (_, index) => [
    `compartments/${deviceId}_comp_${index + 1}`, {
      deviceId, patientUid: 'patient-a', compartmentNumber: index + 1,
      medicationName: '', dosage: '', stockCount: 0, maxCapacity: 30,
      scheduleTime: '--:--', frequency: 'Daily', isActive: false
    }
  ])));
  // This is the device-based, ordered query used by Pill Inventory, including
  // any retained legacy row; authorization must not depend on a role label.
  const inventory = await getDocs(query(collection(caregiver, 'compartments'),
    where('deviceId', '==', deviceId), orderBy('compartmentNumber')));
  assert.equal(inventory.size, 11);
  assert.equal(inventory.docs.filter(item => item.id.startsWith(`${deviceId}_comp_`)).length, 10);
  const slot = doc(caregiver, 'compartments', `${deviceId}_comp_1`);
  await setDoc(slot, {
    compartmentNumber: 1, medicationName: 'Emulator-only medication',
    dosage: 'Emulator-only prescribed instructions', stockCount: 4,
    maxCapacity: 30, patientUid: 'patient-a', deviceId, updatedAt: serverTimestamp()
  }, { merge: true });
  await setDoc(slot, {
    compartmentNumber: 1, patientUid: 'patient-a', deviceId,
    stockCount: 30, lastRefilledAt: serverTimestamp(), updatedAt: serverTimestamp()
  }, { merge: true });
  const savedSlot = (await getDocFromServer(slot)).data();
  assert.equal(savedSlot.medicationName, 'Emulator-only medication');
  assert.equal(savedSlot.stockCount, 30);
  const reference = doc(caregiver, 'schedules', 'actual-caregiver-form');
  const formPayload = {
    patientUid: 'patient-a', patientId: 'patient-a',
    medicationName: savedSlot.medicationName, dosage: savedSlot.dosage,
    compartment: 'Compartment 1', compCode: 'C1',
    scheduledTime: Timestamp.fromDate(new Date('2026-10-26T00:00:00Z')),
    frequency: 'Daily', status: 'Upcoming', isActive: true,
    updatedAt: serverTimestamp(), createdAt: serverTimestamp()
  };
  // The current mobile form does not include deviceId; the assigned-patient
  // schedule rule deliberately supports that existing payload.
  await setDoc(reference, formPayload);
  await updateDoc(reference, {
    ...formPayload, frequency: 'Weekly',
    scheduledTime: Timestamp.fromDate(new Date('2026-10-27T01:00:00Z'))
  });
  assert.equal((await getDocFromServer(reference)).data().frequency, 'Weekly');
  await deleteDoc(reference);
  await denied(setDoc(doc(unrelated, 'schedules', 'unapproved-caregiver-form'), formPayload));
  await denied(setDoc(doc(unrelated, 'compartments', `${deviceId}_comp_1`), {
    stockCount: 30, patientUid: 'patient-a', deviceId
  }, { merge: true }));
});

test('legacy admin records grant no access, and no app role may enumerate the fleet', async () => {
  await denied(getDocFromServer(doc(admin, 'devices', deviceId)));
  await denied(getDocFromServer(doc(admin, 'schedules', 'schedule-a')));
  await denied(updateDoc(doc(admin, 'compartments', 'comp_1'), { stockCount: 500 }));
  for (const database of [patient, caregiver, admin, unrelated]) {
    await denied(getDocs(collection(database, 'devices')));
  }
});

test('all clients are forbidden from editing trusted hardware metadata, including allowlisted admin', async () => {
  for (const database of [patient, caregiver, device, admin, unrelated]) {
    await denied(setDoc(doc(database, 'hardwareAccess', deviceId), { deviceUid: 'unrelated-user' }));
    await denied(setDoc(doc(database, 'patientHardwareAccess', 'patient-a'), { deviceId: 'SD-OTHER' }));
    await denied(setDoc(doc(database, 'hardwareAccess', '_admins'), { uids: ['unrelated-user'] }));
  }
});

test('device owns heartbeat and stock telemetry; users cannot fake it', async () => {
  await updateDoc(doc(device, 'devices', deviceId), { lastHeartbeat: serverTimestamp(), isOnline: true, firmwareVersion: 'test', inventory_1: 9 });
  for (const database of [patient, caregiver, admin, unrelated]) await denied(updateDoc(doc(database, 'devices', deviceId), { lastHeartbeat: serverTimestamp(), isOnline: true }));
});

test('ownership can only link the pre-approved patient and device cannot rewrite ownership', async () => {
  await updateDoc(doc(patient, 'devices', deviceId), { patientUid: null, patientName: null, unpairedAt: serverTimestamp() });
  await updateDoc(doc(patient, 'devices', deviceId), { patientUid: 'patient-a', patientName: 'Fixture patient', linkedAt: serverTimestamp() });
  await denied(updateDoc(doc(patient, 'devices', deviceId), { patientUid: 'unrelated-user' }));
  await denied(updateDoc(doc(device, 'devices', deviceId), { patientUid: 'unrelated-user' }));
});

test('schedule writes require an approved operator, assignment, and actual Timestamp', async () => {
  await setDoc(doc(patient, 'schedules', 'owner-schedule'), schedule());
  await setDoc(doc(caregiver, 'schedules', 'caregiver-schedule'), schedule());
  await denied(setDoc(doc(unrelated, 'schedules', 'forged-schedule'), schedule()));
  await denied(setDoc(doc(patient, 'schedules', 'wrong-device'), { ...schedule(), deviceId: 'SD-OTHER' }));
  await denied(setDoc(doc(patient, 'schedules', 'wrong-owner'), { ...schedule(), patientUid: 'unrelated-user' }));
  await denied(setDoc(doc(patient, 'schedules', 'string-time'), { ...schedule(), scheduledTime: '08:00 AM' }));
});

test('new unapproved users cannot manufacture medication schedules for themselves', async () => {
  await denied(setDoc(doc(unrelated, 'schedules', 'own-forged-schedule'), { ...schedule(), patientUid: 'unrelated-user' }));
});

test('compartment configuration is restricted; the device may only update stock', async () => {
  await updateDoc(doc(patient, 'compartments', 'comp_1'), { medicationName: 'Changed by owner' });
  await updateDoc(doc(caregiver, 'compartments', 'comp_1'), { stockCount: 8 });
  await updateDoc(doc(device, 'compartments', 'comp_1'), { stockCount: 7 });
  await denied(updateDoc(doc(unrelated, 'compartments', 'comp_1'), { medicationName: 'Forged medication' }));
  await denied(updateDoc(doc(device, 'compartments', 'comp_1'), { medicationName: 'Device cannot change prescription' }));
  await denied(updateDoc(doc(patient, 'compartments', 'comp_1'), { patientUid: 'unrelated-user' }));
});

test('the actual ten-slot unpair reset and same-patient relink succeed without restoring medication', async () => {
  const additionalCompartments = Object.fromEntries(Array.from({ length: 9 }, (_, index) => [
    `compartments/comp_${index + 2}`, { deviceId, patientUid: 'patient-a', patientName: 'Fixture patient',
      compartmentNumber: index + 2, medicationName: 'Old fixture medication', dosage: 'Old dose',
      stockCount: 10, scheduleTime: '08:00 AM', isActive: true }
  ]));
  await adminCommit(additionalCompartments);
  await updateDoc(doc(patient, 'users', 'patient-a'), { deviceId: deleteField() });
  await updateDoc(doc(patient, 'devices', deviceId), { patientUid: null, patientName: null, unpairedAt: serverTimestamp() });
  const resetBatch = writeBatch(patient);
  for (let slot = 1; slot <= 10; slot++) resetBatch.update(doc(patient, 'compartments', `comp_${slot}`), {
    medicationName: '', dosage: '', stockCount: 0, scheduleTime: '--:--', isActive: false,
    patientUid: deleteField(), patientName: deleteField(), updatedAt: serverTimestamp()
  });
  await resetBatch.commit();
  await updateDoc(doc(patient, 'devices', deviceId), { patientUid: 'patient-a', patientName: 'Fixture patient', linkedAt: serverTimestamp() });
  const relinkBatch = writeBatch(patient);
  for (let slot = 1; slot <= 10; slot++) relinkBatch.update(doc(patient, 'compartments', `comp_${slot}`), {
    patientUid: 'patient-a', patientName: 'Fixture patient', deviceId, updatedAt: serverTimestamp()
  });
  await relinkBatch.commit();
  const relinked = (await getDocFromServer(doc(patient, 'compartments', 'comp_1'))).data();
  assert.equal(relinked.patientUid, 'patient-a');
  assert.equal(relinked.medicationName, '');
  assert.equal(relinked.stockCount, 0);
  assert.equal(relinked.isActive, false);
});

test('reset/relink exceptions cannot transfer the compartment or revive stale medication', async () => {
  await denied(updateDoc(doc(unrelated, 'compartments', 'comp_1'), {
    medicationName: '', dosage: '', stockCount: 0, scheduleTime: '--:--', isActive: false, patientUid: deleteField()
  }));
  await updateDoc(doc(patient, 'compartments', 'comp_1'), {
    medicationName: '', dosage: '', stockCount: 0, scheduleTime: '--:--', isActive: false,
    patientUid: deleteField(), patientName: deleteField(), updatedAt: serverTimestamp()
  });
  await denied(updateDoc(doc(patient, 'compartments', 'comp_1'), { patientUid: 'unrelated-user' }));
  await denied(updateDoc(doc(patient, 'compartments', 'comp_1'), { patientUid: 'patient-a', deviceId: 'SD-OTHER' }));
  await denied(updateDoc(doc(patient, 'compartments', 'comp_1'), { patientUid: 'patient-a', medicationName: 'Revived stale medication', stockCount: 10 }));
});

test('approved users can create and configure missing scoped placeholders, then device updates stock', async () => {
  const scopedId = `${deviceId}_comp_1`;
  assert.equal((await getDocFromServer(doc(patient, 'compartments', scopedId))).exists(), false);
  await denied(getDocFromServer(doc(unrelated, 'compartments', scopedId)));
  await denied(getDocFromServer(doc(anonymous, 'compartments', scopedId)));
  await setDoc(doc(patient, 'compartments', scopedId), {
    deviceId, patientUid: 'patient-a', compartmentNumber: 1,
    medicationName: '', dosage: '', stockCount: 0, scheduleTime: '--:--', isActive: false
  });
  await updateDoc(doc(patient, 'compartments', scopedId), {
    medicationName: 'Emulator-only configured medication', dosage: 'Emulator-only dose', stockCount: 5,
    scheduleTime: '08:00 AM', isActive: true
  });
  await updateDoc(doc(device, 'compartments', scopedId), { stockCount: 4 });
  const configured = (await getDocFromServer(doc(patient, 'compartments', scopedId))).data();
  assert.equal(configured.stockCount, 4);
  assert.equal(configured.patientUid, 'patient-a');
  assert.equal((await getDocFromServer(doc(patient, 'compartments', 'comp_1'))).data().stockCount, 10);
});

test('only the assigned device can append dispensing outcomes', async () => {
  const outcome = { patientUid: 'patient-a', deviceId, status: 'taken', timestamp: serverTimestamp() };
  await setDoc(doc(device, 'dispensingLogs', 'device-log'), outcome);
  for (const database of [patient, caregiver, admin, unrelated]) await denied(setDoc(doc(database, 'dispensingLogs', 'fake-log'), outcome));
  await denied(updateDoc(doc(patient, 'dispensingLogs', 'log-a'), { status: 'taken' }));
});

test('emergency and SMS writes are scoped to approved participants; only device updates delivery', async () => {
  const emergency = { patientUid: 'patient-a', deviceId, status: 'requested' };
  const sms = { patientUid: 'patient-a', deviceId, status: 'pending', to: '+639000000000' };
  for (const [index, database] of [patient, caregiver, device].entries()) {
    await setDoc(doc(database, 'emergencyRequests', `request-${index}`), emergency);
    await setDoc(doc(database, 'sms_queue', `new-message-${index}`), sms);
  }
  await denied(setDoc(doc(unrelated, 'emergencyRequests', 'forged-request'), emergency));
  await denied(setDoc(doc(unrelated, 'sms_queue', 'forged-message'), sms));
  await updateDoc(doc(device, 'sms_queue', 'sms-a'), { status: 'sent' });
  await denied(updateDoc(doc(patient, 'sms_queue', 'sms-a'), { status: 'sent' }));
});

test('profile role or forged pairing records cannot grant medication access', async () => {
  await updateDoc(doc(unrelated, 'users', 'unrelated-user'), { role: 'caregiver' });
  await setDoc(doc(unrelated, 'pairings', 'self-asserted-pairing'), { patientUid: 'unrelated-user', caregiverUid: 'patient-a', status: 'active' });
  await denied(setDoc(doc(unrelated, 'schedules', 'escalated-schedule'), schedule()));
  await denied(updateDoc(doc(unrelated, 'devices', deviceId), { patientUid: 'unrelated-user' }));
  await denied(setDoc(doc(unrelated, 'admins', 'unrelated-user'), { role: 'admin', status: 'active' }));
});

test('users can maintain only their own ordinary profile', async () => {
  await updateDoc(doc(patient, 'users', 'patient-a'), { name: 'Updated fixture' });
  await denied(updateDoc(doc(unrelated, 'users', 'patient-a'), { name: 'Impersonated fixture' }));
  await denied(updateDoc(doc(patient, 'users', 'patient-a'), { role: 'admin' }));
});

test('pairing requests require patient approval and do not alter hardware ACL', async () => {
  await setDoc(doc(unrelated, 'pairing_requests', 'pending-request'), { patientUid: 'patient-a', caregiverUid: 'unrelated-user', status: 'pending' });
  await denied(updateDoc(doc(unrelated, 'pairing_requests', 'pending-request'), { status: 'approved' }));
  await updateDoc(doc(patient, 'pairing_requests', 'pending-request'), { status: 'approved' });
  await denied(setDoc(doc(unrelated, 'schedules', 'still-unapproved'), schedule()));
});


test('a patient grants caregiver access directly without an administrator or hardwareAccess mirror', async () => {
  await adminCommit({ 'patientHardwareAccess/patient-a': { deviceId, deviceUid: 'device-auth-a', caregiverUids: [] } });
  await denied(getDocFromServer(doc(caregiver, 'devices', deviceId)));
  await updateDoc(doc(patient, 'patientHardwareAccess', 'patient-a'), { caregiverUids: ['caregiver-a'], updatedAt: serverTimestamp() });
  assert.equal((await getDocFromServer(doc(caregiver, 'devices', deviceId))).exists(), true);
  await setDoc(doc(caregiver, 'schedules', 'new-caregiver-schedule'), schedule());
  await updateDoc(doc(caregiver, 'compartments', 'comp_1'), { medicationName: 'Caregiver configuration', stockCount: 12 });
  await setDoc(doc(caregiver, 'contacts', 'caregiver-contact'), { patientUid: 'patient-a', name: 'Emergency contact' });
});

test('only the patient may add a caregiver, and fixed device assignment cannot be edited', async () => {
  for (const database of [caregiver, device, unrelated, admin, anonymous]) {
    await denied(updateDoc(doc(database, 'patientHardwareAccess', 'patient-a'), { caregiverUids: ['caregiver-b'] }));
  }
  await denied(updateDoc(doc(patient, 'patientHardwareAccess', 'patient-a'), { caregiverUids: ['unrelated-user'] }));
  await denied(updateDoc(doc(patient, 'patientHardwareAccess', 'patient-a'), { caregiverUids: ['caregiver-a', 'caregiver-b'] }));
  await denied(updateDoc(doc(patient, 'patientHardwareAccess', 'patient-a'), { deviceId: 'SD-OTHER', caregiverUids: ['caregiver-a'] }));
  await denied(updateDoc(doc(patient, 'patientHardwareAccess', 'patient-a'), { deviceUid: 'patient-a' }));
});

test('patient revocation immediately removes caregiver medication and device access', async () => {
  await updateDoc(doc(patient, 'patientHardwareAccess', 'patient-a'), { caregiverUids: [] });
  await denied(getDocFromServer(doc(caregiver, 'devices', deviceId)));
  await denied(getDocFromServer(doc(caregiver, 'compartments', 'comp_1')));
  await denied(updateDoc(doc(caregiver, 'compartments', 'comp_1'), { stockCount: 99 }));
  await denied(setDoc(doc(caregiver, 'schedules', 'revoked-schedule'), schedule()));
  await denied(updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: ['caregiver-a'] }));
});

test('a linked caregiver may revoke their own access, but cannot restore it', async () => {
  await updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: [], updatedAt: serverTimestamp() });
  await denied(updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: ['caregiver-a'] }));
  await denied(getDocFromServer(doc(caregiver, 'devices', deviceId)));
});

test('patient-approved pairing can update caregiver convenience fields without changing their profile role', async () => {
  const batch = writeBatch(patient);
  batch.set(doc(patient, 'pairings', 'pair-a'), { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'active' });
  batch.update(doc(patient, 'users', 'caregiver-a'), { linkedPatientUid: 'patient-a', linkedPatientName: 'Fixture patient', pairingId: 'pair-a', updatedAt: serverTimestamp() });
  await batch.commit();
  await denied(updateDoc(doc(patient, 'users', 'caregiver-a'), { role: 'patient' }));
  await denied(updateDoc(doc(unrelated, 'users', 'caregiver-a'), { linkedPatientUid: 'unrelated-user', pairingId: 'pair-a' }));
  await denied(updateDoc(doc(patient, 'users', 'caregiver-b'), { linkedPatientUid: 'patient-a', pairingId: 'pair-a' }));
});

test('either participant may clear only paired convenience fields when unlinking after grant revocation', async () => {
  await adminCommit({
    'pairings/pair-a': { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'active' },
    'users/patient-a': { uid: 'patient-a', role: 'patient', linkedCaregiverUid: 'caregiver-a', linkedCaregiverName: 'Fixture caregiver', pairingId: 'pair-a' },
    'users/caregiver-a': { uid: 'caregiver-a', role: 'caregiver', linkedPatientUid: 'patient-a', linkedPatientName: 'Fixture patient', pairingId: 'pair-a' },
    'patients/patient-a': { caregiverIds: ['caregiver-a'], primaryCaregiverUid: 'caregiver-a' }
  });
  await updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: [] });
  const batch = writeBatch(caregiver);
  batch.update(doc(caregiver, 'patients', 'patient-a'), { caregiverIds: [], primaryCaregiverUid: deleteField(), updatedAt: serverTimestamp() });
  batch.update(doc(caregiver, 'users', 'patient-a'), { linkedCaregiverUid: deleteField(), linkedCaregiverName: deleteField(), pairingId: deleteField(), updatedAt: serverTimestamp() });
  batch.delete(doc(caregiver, 'pairings', 'pair-a'));
  await batch.commit();
  await denied(updateDoc(doc(caregiver, 'users', 'patient-a'), { name: 'Impersonation' }));
});


test('revoked caregiver may retry only revocation while their approved pairing is being removed', async () => {
  await adminCommit({
    'pairings/pair-a': { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'active' },
    'users/caregiver-a': { uid: 'caregiver-a', role: 'caregiver', pairingId: 'pair-a', linkedPatientUid: 'patient-a' }
  });
  await updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: [] });
  assert.deepEqual((await getDocFromServer(doc(caregiver, 'patientHardwareAccess', 'patient-a'))).data().caregiverUids, []);
  await updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: [], updatedAt: serverTimestamp() });
  await denied(getDocFromServer(doc(caregiver, 'devices', deviceId)));
  await denied(updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: ['caregiver-a'] }));
});


test('an approval batch links both profiles and patient metadata using the new pairing', async () => {
  await adminCommit({ 'pairing_requests/request-a': { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'pending' } });
  const batch = writeBatch(patient);
  batch.update(doc(patient, 'pairing_requests', 'request-a'), { status: 'approved', approvedAt: serverTimestamp() });
  batch.set(doc(patient, 'pairings', 'request-a'), { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'active', requestId: 'request-a' });
  batch.update(doc(patient, 'users', 'patient-a'), { linkedCaregiverUid: 'caregiver-a', linkedCaregiverName: 'Fixture caregiver', pairingId: 'request-a', updatedAt: serverTimestamp() });
  batch.update(doc(patient, 'users', 'caregiver-a'), { linkedPatientUid: 'patient-a', linkedPatientName: 'Fixture patient', pairingId: 'request-a', updatedAt: serverTimestamp() });
  batch.set(doc(patient, 'patients', 'patient-a'), { caregiverIds: ['caregiver-a'], primaryCaregiverUid: 'caregiver-a', updatedAt: serverTimestamp() }, { merge: true });
  await batch.commit();
  assert.equal((await getDocFromServer(doc(patient, 'users', 'caregiver-a'))).data().pairingId, 'request-a');
});

test('a patient cannot overwrite a caregiver profile already linked to another patient', async () => {
  await adminCommit({ 'users/caregiver-a': { uid: 'caregiver-a', role: 'caregiver', linkedPatientUid: 'patient-b', pairingId: 'pair-b' } });
  const batch = writeBatch(patient);
  batch.set(doc(patient, 'pairings', 'pair-a'), { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'active' });
  batch.update(doc(patient, 'users', 'caregiver-a'), { linkedPatientUid: 'patient-a', pairingId: 'pair-a' });
  await denied(batch.commit());
});

test('caregiver unlink batches remove their contacts and mark only their requests unlinked', async () => {
  await adminCommit({
    'pairings/pair-a': { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'active' },
    'users/patient-a': { uid: 'patient-a', role: 'patient', linkedCaregiverUid: 'caregiver-a', linkedCaregiverName: 'Fixture caregiver', pairingId: 'pair-a' },
    'users/caregiver-a': { uid: 'caregiver-a', role: 'caregiver', linkedPatientUid: 'patient-a', linkedPatientName: 'Fixture patient', pairingId: 'pair-a' },
    'patients/patient-a': { caregiverIds: ['caregiver-a'], primaryCaregiverUid: 'caregiver-a' },
    'pairing_requests/request-a': { patientUid: 'patient-a', caregiverUid: 'caregiver-a', status: 'approved' },
    'contacts/contact-a': { patientUid: 'patient-a', caregiverUid: 'caregiver-a', phone: '+639000000000' }
  });
  await updateDoc(doc(caregiver, 'patientHardwareAccess', 'patient-a'), { caregiverUids: [] });
  const batch = writeBatch(caregiver);
  batch.update(doc(caregiver, 'users', 'patient-a'), { linkedCaregiverUid: deleteField(), linkedCaregiverName: deleteField(), pairingId: deleteField(), updatedAt: serverTimestamp() });
  batch.update(doc(caregiver, 'users', 'caregiver-a'), { linkedPatientUid: deleteField(), linkedPatientName: deleteField(), pairingId: deleteField(), updatedAt: serverTimestamp() });
  batch.update(doc(caregiver, 'patients', 'patient-a'), { caregiverIds: [], primaryCaregiverUid: deleteField(), updatedAt: serverTimestamp() });
  batch.delete(doc(caregiver, 'contacts', 'contact-a'));
  batch.update(doc(caregiver, 'pairing_requests', 'request-a'), { status: 'unlinked', unlinkedAt: serverTimestamp() });
  batch.delete(doc(caregiver, 'pairings', 'pair-a'));
  await batch.commit();
  assert.equal((await getDocFromServer(doc(patient, 'pairing_requests', 'request-a'))).data().status, 'unlinked');
});

test('new patient registration commits profile and patient record together', async () => {
  const batch = writeBatch(newPatient);
  batch.set(doc(newPatient, 'users', 'new-patient'), {
    uid: 'new-patient', role: 'patient', name: 'New Patient',
    email: 'patient@example.invalid', createdAt: new Date().toISOString()
  }, { merge: true });
  batch.set(doc(newPatient, 'patients', 'new-patient'), {
    patientId: 'new-patient', name: 'New Patient', deviceId: '',
    caregiverIds: [], adherencePercent: 0, faceEnrollmentStatus: 'pending'
  }, { merge: true });
  await batch.commit();
  assert.equal((await getDocFromServer(doc(newPatient, 'users', 'new-patient'))).data().role, 'patient');
  assert.equal((await getDocFromServer(doc(newPatient, 'patients', 'new-patient'))).exists(), true);
});

test('new caregiver registration needs no patient record or administrator role', async () => {
  const batch = writeBatch(newCaregiver);
  batch.set(doc(newCaregiver, 'users', 'new-caregiver'), {
    uid: 'new-caregiver', role: 'caregiver', name: 'New Caregiver',
    email: 'caregiver@example.invalid', createdAt: new Date().toISOString()
  }, { merge: true });
  await batch.commit();
  assert.equal((await getDocFromServer(doc(newCaregiver, 'users', 'new-caregiver'))).data().role, 'caregiver');
  assert.equal((await getDocFromServer(doc(newCaregiver, 'patients', 'new-caregiver'))).exists(), false);
});

test('patient and approved caregiver can load only their patient-scoped emergency contacts', async () => {
  await setDoc(doc(caregiver, 'contacts', 'caregiver-created-contact'), {
    patientUid: 'patient-a', caregiverUid: 'caregiver-a', name: 'Fixture contact',
    phone: '+639000000000', relationship: 'Caregiver'
  });
  for (const actor of [patient, caregiver]) {
    const result = await getDocs(query(collection(actor, 'contacts'), where('patientUid', '==', 'patient-a')));
    assert.equal(result.size, 1);
    await denied(getDocs(collection(actor, 'contacts')));
  }
  await denied(getDocs(query(collection(unrelated, 'contacts'), where('patientUid', '==', 'patient-a'))));
});

test('both roles can read and mark their own notifications but not each other inbox', async () => {
  await adminCommit({
    'notifications/patient-a/items/notice': { title: 'Patient fixture', isRead: false },
    'notifications/caregiver-a/items/notice': { title: 'Caregiver fixture', isRead: false }
  });
  for (const [actor, uid, otherUid] of [[patient, 'patient-a', 'caregiver-a'], [caregiver, 'caregiver-a', 'patient-a']]) {
    const result = await getDocs(collection(actor, 'notifications', uid, 'items'));
    assert.equal(result.size, 1);
    const batch = writeBatch(actor);
    batch.update(doc(actor, 'notifications', uid, 'items', 'notice'), { isRead: true });
    await batch.commit();
    assert.equal((await getDocFromServer(doc(actor, 'notifications', uid, 'items', 'notice'))).data().isRead, true);
    await denied(getDocs(collection(actor, 'notifications', otherUid, 'items')));
  }
});

test('post-ack emergency follow-up works for both roles without requeueing a sent SMS', async () => {
  for (const [actor, suffix] of [[patient, 'patient'], [caregiver, 'caregiver']]) {
    const commandId = `command-${suffix}`;
    const request = doc(actor, 'emergencyRequests', commandId);
    await setDoc(request, {
      commandId, patientUid: 'patient-a', patientId: 'patient-a', deviceId,
      initiatedBy: suffix, status: 'requested', requestedAt: serverTimestamp()
    });
    await updateDoc(request, { status: 'completed', updatedAt: serverTimestamp() });
    const sms = {
      patientUid: 'patient-a', patientName: 'Fixture patient', deviceId,
      to: '+639000000000', contactName: 'Fixture contact',
      message: 'Fixture confirmed emergency', status: 'pending',
      triggeredBy: suffix === 'caregiver' ? 'caregiver_emergency' : 'emergency',
      createdAt: serverTimestamp()
    };
    const smsId = `emergency_${commandId}_contact-a`;
    await setDoc(doc(actor, 'sms_queue', smsId), sms);
    await setDoc(doc(actor, 'notifications', 'patient-a', 'items', `emergency_${commandId}`), {
      title: 'Emergency dose confirmed by dispenser', body: 'Fixture confirmation',
      type: 'emergency', isRead: false, createdAt: serverTimestamp()
    });
    await updateDoc(doc(device, 'sms_queue', smsId), { status: 'sent' });
    await denied(setDoc(doc(actor, 'sms_queue', smsId), sms));
    assert.equal((await getDocFromServer(doc(patient, 'sms_queue', smsId))).data().status, 'sent');
  }
});

test('device SMS REST claim requires the current version and retains unknown outcomes', async () => {
  const headers = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${createMockUserToken({ sub: 'device-auth-a', user_id: 'device-auth-a' }, projectId)}`
  };
  const endpoint = `${base}/sms_queue/sms-a`;
  const readVersion = async () => {
    const response = await fetch(endpoint, { headers });
    assert.equal(response.status, 200);
    return response.json();
  };
  const conditionalWrite = (precondition, data) => fetch(`${base}:commit`, {
    method: 'POST', headers, body: JSON.stringify({ writes: [{
      update: { name: `projects/${projectId}/databases/(default)/documents/sms_queue/sms-a`, fields: fields(data) },
      updateMask: { fieldPaths: Object.keys(data) }, currentDocument: precondition
    }] })
  });
  const stale = await readVersion();
  await updateDoc(doc(device, 'sms_queue', 'sms-a'), { message: 'Changed fixture' });
  const staleClaim = await conditionalWrite({ updateTime: stale.updateTime }, { status: 'processing' });
  assert.equal(staleClaim.ok, false, 'A stale query must not authorize a modem send.');
  assert.equal((await readVersion()).fields.status.stringValue, 'pending');
  const current = await readVersion();
  const claim = await conditionalWrite({ updateTime: current.updateTime }, { status: 'processing' });
  assert.equal(claim.status, 200);
  const claimed = await readVersion();
  assert.equal(claimed.fields.status.stringValue, 'processing');
  const unknown = await conditionalWrite({ exists: true }, { status: 'unknown', modemResetRequired: true });
  assert.equal(unknown.status, 200);
  const unknownVersion = await readVersion();
  assert.equal(unknownVersion.fields.status.stringValue, 'unknown');
  await adminCommit({
    'patientHardwareAccess/patient-a': { deviceId, deviceUid: 'replacement-device', caregiverUids: [] },
    [`hardwareAccess/${deviceId}`]: { deviceUid: 'device-auth-a', patientUid: 'patient-b', caregiverUids: [] },
    'patientHardwareAccess/patient-b': { deviceId, deviceUid: 'device-auth-a', caregiverUids: [] }
  });
  const updateAfterTransfer = await conditionalWrite({ exists: true }, { status: 'sent' });
  assert.equal(updateAfterTransfer.ok, false, 'Reassignment must not finalize a former patient SMS.');
  assert.equal((await getDocFromServer(doc(patient, 'sms_queue', 'sms-a'))).data().status, 'unknown');
});

test('firmware schedule projection returns all supported records without unrelated large fields', async () => {
  await deleteDoc(doc(patient, 'schedules', 'schedule-a'));
  await adminCommit(Object.fromEntries(Array.from({ length: 50 }, (_, index) => [
    `schedules/fixture-${String(index).padStart(2, '0')}`, {
      ...schedule(), dosage: 'Fixture dosage', scheduledTime: new Date('2026-10-26T00:00:00Z'),
      notes: 'Unrelated fixture text. '.repeat(100)
    }
  ])));
  const selected = ['patientUid', 'deviceId', 'compCode', 'compartment', 'medicationName',
    'dosage', 'frequency', 'isActive', 'scheduledTime'];
  const response = await fetch(`${base}:runQuery`, {
    method: 'POST', headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${createMockUserToken({ sub: 'device-auth-a', user_id: 'device-auth-a' }, projectId)}`
    }, body: JSON.stringify({ structuredQuery: {
      from: [{ collectionId: 'schedules' }],
      select: { fields: selected.map(fieldPath => ({ fieldPath })) },
      where: { compositeFilter: { op: 'AND', filters: [
        { fieldFilter: { field: { fieldPath: 'patientUid' }, op: 'EQUAL', value: { stringValue: 'patient-a' } } },
        { fieldFilter: { field: { fieldPath: 'isActive' }, op: 'EQUAL', value: { booleanValue: true } } }
      ] } }, limit: 50
    } })
  });
  assert.equal(response.status, 200);
  const rows = (await response.json()).filter(row => row.document);
  assert.equal(rows.length, 50);
  for (const row of rows) {
    assert.ok(row.document.updateTime, 'Freshness checks need the server updateTime.');
    assert.equal(row.document.fields.patientUid.stringValue, 'patient-a');
    assert.equal(row.document.fields.deviceId.stringValue, deviceId);
    assert.equal(row.document.fields.isActive.booleanValue, true);
    assert.equal(row.document.fields.dosage.stringValue, 'Fixture dosage');
    assert.equal(row.document.fields.notes, undefined);
    assert.ok(Object.keys(row.document.fields).every(field => selected.includes(field)));
  }
});

test('patient and linked caregiver can delete dispensing logs, while outsiders and hardware cannot', async () => {
  await adminCommit({
    'dispensingLogs/del-patient': { deviceId, patientUid: 'patient-a', status: 'missed', timestamp: new Date() },
    'dispensingLogs/del-caregiver': { deviceId, patientUid: 'patient-a', status: 'unknown', timestamp: new Date() },
  });
  for (const database of [unrelated, admin, anonymous, device, caregiver]) {
    await denied(deleteDoc(doc(database, 'dispensingLogs', 'del-patient')));
  }
  await updateDoc(doc(patient, 'patientHardwareAccess', 'patient-a'), {
    caregiverUids: ['caregiver-a'],
    updatedAt: serverTimestamp(),
  });
  await deleteDoc(doc(caregiver, 'dispensingLogs', 'del-caregiver'));
  await deleteDoc(doc(patient, 'dispensingLogs', 'del-patient'));
});
