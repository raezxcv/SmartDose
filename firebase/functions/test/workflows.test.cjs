const test = require('node:test');
const assert = require('node:assert/strict');
const {initializeApp, deleteApp} = require('firebase-admin/app');
const {getFirestore, Timestamp} = require('firebase-admin/firestore');
const {claimDispenser, pairingDigest} = require('../lib/provisioning');
const {notifyDispense} = require('../lib/notifications');
assert.match(process.env.FIRESTORE_EMULATOR_HOST || '', /^127\.0\.0\.1:\d+$/);
const project = 'demo-smartdose-workflows';
const app = initializeApp({projectId: project}, 'workflow-tests');
const db = getFirestore(app);
const deviceId = 'SD-WF001', patientUid = 'wf-patient', caregiverUid = 'wf-caregiver';
const salt = '0123456789abcdef', pin = '012345';
let databaseWrites, databaseFailures, sent;
const rtdb = {ref() {return {async update(data) {
  if (databaseFailures-- > 0) throw new Error('Simulated RTDB failure');
  databaseWrites.push({path: '/', data});
}};}};
const messaging = {async sendEachForMulticast(message) {
  sent.push(message);
  return {successCount: message.tokens.length, failureCount: 0,
    responses: message.tokens.map(() => ({success: true}))};
}};
const input = () => ({deviceId, patientUid, pin});
const event = (status = 'dispensed') => ({deviceId, patientUid, status,
  medicationName: 'Private medication', patientName: 'Private name'});

test.beforeEach(async () => {
  const response = await fetch(`http://${process.env.FIRESTORE_EMULATOR_HOST}/emulator/v1/projects/${project}/databases/(default)/documents`, {method: 'DELETE'});
  assert.equal(response.status, 200);
  databaseWrites = []; databaseFailures = 0; sent = [];
  const entries = {
    [`users/${patientUid}`]: {role: 'patient', name: 'Private name', pairingId: 'wf-pair'},
    [`users/${caregiverUid}`]: {role: 'caregiver', pairingId: 'wf-pair'},
    'users/wf-stranger': {role: 'caregiver'},
    'pairings/wf-pair': {patientUid, caregiverUid, status: 'active'},
    [`devices/${deviceId}`]: {deviceId, patientUid: null},
    [`hardwareAccess/${deviceId}`]: {deviceUid: 'wf-hardware', patientUid: null},
    [`hardwarePairingChallenges/${deviceId}`]: {pinHash: pairingDigest(deviceId, salt, pin), salt, createdAt: Timestamp.now()},
  };
  await Promise.all(Object.entries(entries).map(([path, value]) => db.doc(path).set(value)));
});
test.after(async () => {await db.terminate(); await deleteApp(app);});

test('patient claims with physical code; both databases and ten empty slots agree', async () => {
  assert.deepEqual(await claimDispenser(db, rtdb, patientUid, input()), {deviceId, patientUid});
  assert.equal((await db.doc(`hardwareAccess/${deviceId}`).get()).get('patientUid'), patientUid);
  assert.equal((await db.doc(`users/${patientUid}`).get()).get('deviceId'), deviceId);
  assert.deepEqual((await db.doc(`patientHardwareAccess/${patientUid}`).get()).get('caregiverUids'), [caregiverUid]);
  assert.equal((await db.collection('compartments').get()).size, 10);
  assert.equal(databaseWrites[0].data[`deviceAuthUids/${deviceId}`], 'wf-hardware');
  assert.equal(databaseWrites[0].data[`hardware/${deviceId}/access`].deviceUid, 'wf-hardware');
});
test('approved caregiver can claim for patient; unrelated caregiver cannot', async () => {
  await assert.rejects(claimDispenser(db, rtdb, 'wf-stranger', input()), {code: 'permission-denied'});
  await claimDispenser(db, rtdb, caregiverUid, input());
  assert.equal(databaseWrites[0].data[`hardware/${deviceId}/access`].patientUid, patientUid);
});
test('wrong PIN attempts commit and lock out after five guesses', async () => {
  for (let n = 0; n < 5; n++) await assert.rejects(claimDispenser(db, rtdb, patientUid, {...input(), pin: '999999'}), {code: 'permission-denied'});
  assert.equal((await db.doc(`hardwarePairingChallenges/${deviceId}`).get()).get('attempts'), 5);
  await assert.rejects(claimDispenser(db, rtdb, patientUid, input()), {code: 'resource-exhausted'});
  assert.equal(databaseWrites.length, 0);
});
test('expired code, another owner and foreign inventory cannot be claimed', async () => {
  await db.doc(`hardwarePairingChallenges/${deviceId}`).update({createdAt: Timestamp.fromMillis(Date.now() - 601000)});
  await assert.rejects(claimDispenser(db, rtdb, patientUid, input()), {code: 'deadline-exceeded'});
  await db.doc(`hardwarePairingChallenges/${deviceId}`).update({createdAt: Timestamp.now()});
  await db.doc(`hardwareAccess/${deviceId}`).update({patientUid: 'other'});
  await assert.rejects(claimDispenser(db, rtdb, patientUid, input()), {code: 'already-exists'});
  await db.doc(`hardwareAccess/${deviceId}`).update({patientUid: null});
  await db.doc(`compartments/${deviceId}_comp_1`).set({patientUid: 'other', stockCount: 5});
  await assert.rejects(claimDispenser(db, rtdb, patientUid, input()), {code: 'failed-precondition'});
});
test('same actor retries partial cross-database sync without losing medication', async () => {
  databaseFailures = 1;
  await assert.rejects(claimDispenser(db, rtdb, patientUid, input()), /Simulated RTDB/);
  await db.doc(`compartments/${deviceId}_comp_1`).update({medicationName: 'Preserved', stockCount: 7});
  await claimDispenser(db, rtdb, patientUid, input());
  assert.equal((await db.doc(`compartments/${deviceId}_comp_1`).get()).get('stockCount'), 7);
  assert.equal(databaseWrites.length, 1);
});
test('a rotated challenge does not inherit the previous code consumption', async () => {
  await claimDispenser(db, rtdb, patientUid, input());
  await db.doc(`hardwarePairingChallenges/${deviceId}`).update({pinHash: pairingDigest(deviceId, salt, '123456'), createdAt: Timestamp.now()});
  await claimDispenser(db, rtdb, caregiverUid, {...input(), pin: '123456'});
  assert.equal(databaseWrites.length, 2);
});

async function notificationFixture() {
  await claimDispenser(db, rtdb, patientUid, input());
  for (const uid of [patientUid, caregiverUid]) await db.doc(`pushTokens/${uid}/items/install`).set({
    token: 'TEST_ONLY_' + uid.repeat(4), platform: 'android', updatedAt: Timestamp.now()});
}
test('notification retries/concurrency do not resend or reset read state', async () => {
  await notificationFixture();
  await Promise.all([notifyDispense(db, messaging, 'event-1', event()), notifyDispense(db, messaging, 'event-1', event())]);
  assert.equal(sent.length, 2);
  for (const message of sent) {
    assert.doesNotMatch(JSON.stringify(message.notification), /Private|medication/i);
    assert.ok([patientUid, caregiverUid].includes(message.data.recipientUid));
  }
  const notice = db.doc(`notifications/${patientUid}/items/dispense_event-1`);
  await notice.update({isRead: true});
  await notifyDispense(db, messaging, 'event-1', event());
  assert.equal((await notice.get()).get('isRead'), true);
  assert.equal(sent.length, 2);
});
test('revoked caregiver and disabled push preferences are respected', async () => {
  await notificationFixture();
  await db.doc(`patientHardwareAccess/${patientUid}`).update({caregiverUids: []});
  await db.doc(`users/${patientUid}`).update({'preferences.pushNotifications': false});
  await notifyDispense(db, messaging, 'event-2', event());
  assert.equal(sent.length, 0);
  assert.equal((await db.doc(`notifications/${patientUid}/items/dispense_event-2`).get()).exists, true);
  assert.equal((await db.doc(`notifications/${caregiverUid}/items/dispense_event-2`).get()).exists, false);
});
test('ambiguous FCM submission is recorded unknown and is not blindly replayed', async () => {
  await notificationFixture();
  let calls = 0;
  const uncertain = {async sendEachForMulticast() {calls++; throw new Error('Connection lost after submission');}};
  await notifyDispense(db, uncertain, 'event-3', event());
  await notifyDispense(db, uncertain, 'event-3', event());
  assert.equal(calls, 2);
  assert.equal((await db.doc(`notificationDeliveries/dispense_event-3/recipients/${patientUid}`).get()).get('state'), 'unknown');
});
test('failure SMS queues once per phone; already handled offline SMS is not duplicated', async () => {
  await notificationFixture();
  await db.doc('contacts/one').set({patientUid, caregiverUid, phone: '+639000000000'});
  await db.doc('contacts/two').set({patientUid, caregiverUid, phone: '+639000000000'});
  await db.doc('contacts/patient').set({patientUid, phone: '+639000000001'});
  await db.doc('contacts/revoked').set({patientUid, caregiverUid: 'wf-stranger', phone: '+639000000002'});
  await db.doc('contacts/unsafe').set({patientUid, caregiverUid, phone: 'quote"\rAT'});
  await notifyDispense(db, messaging, 'event-4', event('missed'));
  await notifyDispense(db, messaging, 'event-4', event('missed'));
  const sentPhones = (await db.collection('sms_queue').get()).docs.map(doc => doc.get('to'));
  assert.deepEqual(sentPhones, ['+639000000000']);
  await notifyDispense(db, messaging, 'event-5', {...event('missed'), offlineSmsHandled: true});
  assert.equal((await db.collection('sms_queue').get()).size, 1);
});
test('unassigned event is ignored; emergency is a request rather than a confirmed dose', async () => {
  await notificationFixture();
  assert.equal(await notifyDispense(db, messaging, 'event-6', {...event(), patientUid: 'other'}), 0);
  await notifyDispense(db, messaging, 'sos-1', {...event('requested'), notificationType: 'sos'});
  assert.equal((await db.doc(`notifications/${patientUid}/items/emergency_sos-1`).get()).get('title'), 'Emergency request recorded');
});
test('preparation failure remains safe to retry before any FCM submission', async () => {
  await notificationFixture();
  let fail = true;
  const flaky = {doc(path) {
    if (fail && path === `users/${patientUid}`) {
      fail = false;
      return {async get() {throw new Error('Preparation failed');}};
    }
    return db.doc(path);
  }, collection: db.collection.bind(db), runTransaction: db.runTransaction.bind(db)};
  await assert.rejects(notifyDispense(flaky, messaging, 'event-preparation', event()), /Preparation failed/);
  assert.equal(sent.length, 0);
  await notifyDispense(db, messaging, 'event-preparation', event());
  assert.equal(sent.length, 2);
});
test('duplicate installation tokens produce one FCM message per device', async () => {
  await notificationFixture();
  const registration = (await db.doc(`pushTokens/${patientUid}/items/install`).get()).data();
  await db.doc(`pushTokens/${patientUid}/items/duplicate`).set(registration);
  await notifyDispense(db, messaging, 'event-token-dedup', event());
  assert.equal(sent.find((message) => message.data.recipientUid === patientUid).tokens.length, 1);
});
