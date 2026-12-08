const test = require('node:test');
const assert = require('node:assert/strict');
const {initializeApp, deleteApp} = require('firebase-admin/app');
const {getFirestore, Timestamp} = require('firebase-admin/firestore');
const {claimDispenser, pairingDigest} = require('../lib/provisioning');
const {notifyDispense, notifyStockChange, processDoseReminders, processMedicationSchedules, syncDoseReminderOnUpdate} = require('../lib/notifications');
const {startNotificationWorker} = require('../lib/worker');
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
  const slots = await db.collection('compartments').get();
  assert.equal(slots.size, 10);
  assert.equal(slots.docs[0].get('maxCapacity'), 20);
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
test('3-minute reminder push notifications repeat until dose is confirmed taken', async () => {
  await notificationFixture();
  const t0 = 1_750_000_000_000;
  await db.doc('dispensingLogs/dose-1').set({...event('dispensed'), timestamp: Timestamp.fromMillis(t0)});
  await notifyDispense(db, messaging, 'dose-1', {...event('dispensed'), timestamp: Timestamp.fromMillis(t0)}, t0);
  assert.equal(sent.length, 2);
  assert.equal((await db.doc('doseReminders/dose-1').get()).get('active'), true);

  assert.equal(await processDoseReminders(db, messaging, t0 + 2 * 60 * 1000), 0);
  assert.equal(await processDoseReminders(db, messaging, t0 + 3 * 60 * 1000), 2);
  assert.equal(sent.length, 4);
  for (const msg of sent.slice(2)) {
    assert.equal(msg.data.type, 'reminder');
    assert.equal(msg.android.notification.channelId, 'smartdose_alerts');
    assert.doesNotMatch(JSON.stringify(msg.notification), /Private|medication/i);
  }
  assert.equal((await db.doc(`notifications/${patientUid}/items/reminder_dose-1`).get()).exists, true);
  assert.equal(await processDoseReminders(db, messaging, t0 + 3 * 60 * 1000), 0);
  assert.equal(await processDoseReminders(db, messaging, t0 + 6 * 60 * 1000), 2);
  assert.equal(sent.length, 6);
  const inboxReminders = (await db.collection(`notifications/${patientUid}/items`).where('type', '==', 'reminder').get()).docs;
  assert.equal(inboxReminders.length, 1);
  assert.equal(inboxReminders[0].get('reminderNumber'), 2);

  await db.doc('dispensingLogs/dose-1').update({status: 'taken'});
  await syncDoseReminderOnUpdate(db, 'dose-1', {status: 'taken'});
  assert.equal((await db.doc('doseReminders/dose-1').get()).get('active'), false);
  assert.equal((await db.doc(`notifications/${patientUid}/items/dispense_dose-1`).get()).get('isRead'), true);
  assert.equal((await db.doc(`notifications/${patientUid}/items/reminder_dose-1`).get()).exists, false);
  assert.equal(await processDoseReminders(db, messaging, t0 + 9 * 60 * 1000), 0);
});
test('taken confirmation sends push + caregiver SMS and never duplicates on retry', async () => {
  await notificationFixture();
  await db.doc('contacts/cg').set({patientUid, caregiverUid, phone: '+639000000000'});
  const t0 = 1_750_000_000_000;
  const dispensed = {...event('dispensed'), compCode: 'C2', slot: 2, timestamp: Timestamp.fromMillis(t0)};
  await db.doc('dispensingLogs/dose-taken-1').set(dispensed);
  await notifyDispense(db, messaging, 'dose-taken-1', dispensed, t0);
  sent = [];

  const taken = {...dispensed, status: 'taken', patientConfirmedBy: patientUid};
  await db.doc('dispensingLogs/dose-taken-1').update({status: 'taken', patientConfirmedBy: patientUid});
  await syncDoseReminderOnUpdate(db, 'dose-taken-1', taken, messaging, dispensed);
  await syncDoseReminderOnUpdate(db, 'dose-taken-1', taken, messaging, dispensed);

  assert.equal(sent.length, 2);
  assert.equal(sent[0].notification.title, 'Dose taken (C2)');
  assert.equal(sent[0].data.type, 'taken');
  assert.doesNotMatch(JSON.stringify(sent[0].notification), /Private|medication/i);
  assert.equal((await db.doc(`notifications/${caregiverUid}/items/taken_dose-taken-1`).get()).get('title'), 'Medication taken');
  const sms = (await db.collection('sms_queue').get()).docs;
  assert.equal(sms.length, 1);
  assert.match(sms[0].get('message'), /Patient confirmed taking the medication from C2/);
});
test('taken confirmation uses caregiver profile phone when contacts is missing or stale', async () => {
  await notificationFixture();
  await db.doc(`users/${caregiverUid}`).update({phone: '+63 917-555-0101'});
  await db.doc('contacts/cg').set({patientUid, caregiverUid, phone: '09170000000'});
  const t0 = 1_750_000_000_000;
  const dispensed = {...event('dispensed'), compCode: 'C1', slot: 1, timestamp: Timestamp.fromMillis(t0)};
  await db.doc('dispensingLogs/dose-taken-profile').set(dispensed);
  await notifyDispense(db, messaging, 'dose-taken-profile', dispensed, t0);

  const taken = {...dispensed, status: 'taken', patientConfirmedBy: patientUid};
  await db.doc('dispensingLogs/dose-taken-profile').update({status: 'taken', patientConfirmedBy: patientUid});
  await syncDoseReminderOnUpdate(db, 'dose-taken-profile', taken, messaging, dispensed);

  const sms = (await db.collection('sms_queue').get()).docs;
  assert.equal(sms.length, 1);
  assert.equal(sms[0].get('to'), '+639175550101');
  assert.equal(sms[0].get('triggeredBy'), 'dose_taken');
});
test('unconfirmed dispensed dose escalates to missed push + SMS at 30 minutes', async () => {
  await notificationFixture();
  await db.doc('contacts/cg').set({patientUid, caregiverUid, phone: '+639000000000'});
  const t0 = 1_750_000_000_000;
  const dispensed = {...event('dispensed'), compCode: 'C3', slot: 3, timestamp: Timestamp.fromMillis(t0)};
  await db.doc('dispensingLogs/dose-miss-1').set(dispensed);
  await notifyDispense(db, messaging, 'dose-miss-1', dispensed, t0);
  sent = [];

  for (let min = 3; min <= 27; min += 3) {
    await processDoseReminders(db, messaging, t0 + min * 60 * 1000);
  }
  assert.equal(sent.length, 18);
  assert.equal((await db.collection('sms_queue').get()).size, 0);

  await processDoseReminders(db, messaging, t0 + 30 * 60 * 1000);
  assert.equal(sent.length, 20);
  assert.equal(sent[18].notification.title, 'Missed dose (C3)');
  assert.equal(sent[18].data.type, 'missed');
  assert.equal((await db.doc('doseReminders/dose-miss-1').get()).get('active'), false);
  assert.equal((await db.doc('doseReminders/dose-miss-1').get()).get('missedNotified'), true);
  assert.equal((await db.doc(`notifications/${patientUid}/items/dispense_dose-miss-1`).get()).get('isRead'), true);
  assert.equal((await db.doc(`notifications/${patientUid}/items/reminder_dose-miss-1`).get()).exists, false);
  assert.equal((await db.doc('dispensingLogs/dose-miss-1').get()).get('status'), 'missed');
  assert.match((await db.doc('dispensingLogs/dose-miss-1').get()).get('reason'), /30 minutes/);
  const sms = (await db.collection('sms_queue').get()).docs;
  assert.equal(sms.length, 1);
  assert.match(sms[0].get('message'), /NOT confirmed taken within 30 minutes/);
  assert.equal(await processDoseReminders(db, messaging, t0 + 33 * 60 * 1000), 0);
});
test('scheduled dose fires notification + SMS at 8:00 AM and missed alert at 8:30 AM when unlogged', async () => {
  await notificationFixture();
  await db.doc('contacts/cg').set({patientUid, caregiverUid, phone: '+639000000000'});
  // 2026-11-30 08:00:00 UTC+8 == 2026-11-30 00:00:00 UTC
  const due8amMs = Date.UTC(2026, 10, 30, 0, 0, 0);
  await db.doc('schedules/sched-8am').set({
    patientUid, deviceId, compCode: 'C4', medicationName: 'Private Med', dosage: '1 tablet',
    frequency: 'Daily', isActive: true, scheduledTime: Timestamp.fromMillis(due8amMs),
  });
  await db.doc('schedules/sched-logged').set({
    patientUid, deviceId, compCode: 'C5', medicationName: 'Logged Med', dosage: '1 tablet',
    frequency: 'Daily', isActive: true, scheduledTime: Timestamp.fromMillis(due8amMs),
  });
  await db.doc('dispensingLogs/already-dispensed').set({
    ...event('dispensed'), scheduleId: 'sched-logged', medicationName: 'Logged Med',
    timestamp: Timestamp.fromMillis(due8amMs + 10_000),
  });

  await processMedicationSchedules(db, messaging, due8amMs + 30_000);
  await processMedicationSchedules(db, messaging, due8amMs + 90_000);
  assert.equal(sent.length, 4);
  assert.equal(sent[0].notification.title, 'Scheduled dose (C4)');
  assert.match(sent[0].notification.body, /8:00 AM/);
  assert.equal((await db.collection('sms_queue').get()).size, 2);

  await processMedicationSchedules(db, messaging, due8amMs + 31 * 60_000);
  await processMedicationSchedules(db, messaging, due8amMs + 35 * 60_000);
  // Only sched-8am (unlogged) triggers missed; sched-logged has a dispensingLog.
  assert.equal(sent.length, 6);
  assert.equal(sent[4].notification.title, 'Missed dose (C4)');
  assert.equal(sent[4].data.type, 'missed');
  assert.equal((await db.collection('sms_queue').get()).size, 3);
  const missedSms = (await db.collection('sms_queue').get()).docs.map((d) => d.get('message')).find((m) => /MISSED/.test(m));
  assert.match(missedSms, /8:00 AM.*C4.*MISSED/);
});
test('low-stock alerts (SMS + push) fire at 15, 10, and 5 remaining and reset on refill', async () => {
  await notificationFixture();
  await db.doc('contacts/cg').set({patientUid, caregiverUid, phone: '+639000000000'});
  const compId = `${deviceId}_comp_1`;
  const base = {deviceId, patientUid, compartmentNumber: 1, medicationName: 'Private Med', maxCapacity: 20};

  await notifyStockChange(db, messaging, compId, {...base, stockCount: 16}, {...base, stockCount: 15});
  await notifyStockChange(db, messaging, compId, {...base, stockCount: 16}, {...base, stockCount: 15});
  assert.equal(sent.length, 2);
  assert.equal(sent[0].notification.title, 'Low stock alert (C1)');
  assert.match(sent[0].notification.body, /Compartment C1 has 15 pills remaining/);
  assert.doesNotMatch(JSON.stringify(sent[0].notification), /Private/i);
  assert.equal(sent[0].data.compartmentNumber, '1');
  assert.equal(sent[0].data.stockCount, '15');
  assert.equal((await db.collection('sms_queue').get()).size, 1);
  assert.match((await db.collection('sms_queue').get()).docs[0].get('message'), /15 pills remaining/);

  await notifyStockChange(db, messaging, compId, {...base, stockCount: 15}, {...base, stockCount: 14});
  assert.equal(sent.length, 2);

  await notifyStockChange(db, messaging, compId, {...base, stockCount: 11}, {...base, stockCount: 10});
  await notifyStockChange(db, messaging, compId, {...base, stockCount: 6}, {...base, stockCount: 5});
  assert.equal(sent.length, 6);
  assert.equal((await db.collection('sms_queue').get()).size, 3);

  await notifyStockChange(db, messaging, compId, {...base, stockCount: 5}, {...base, stockCount: 20});
  assert.equal(sent.length, 6);
  await notifyStockChange(db, messaging, compId, {...base, stockCount: 16}, {...base, stockCount: 15});
  assert.equal(sent.length, 8);
  assert.equal((await db.collection('sms_queue').get()).size, 4);
});
test('unconfirmed and dispense_blocked outcomes trigger SMS and push alerts', async () => {
  await notificationFixture();
  await db.doc('contacts/cg').set({patientUid, caregiverUid, phone: '+639000000000'});
  await notifyDispense(db, messaging, 'ev-unconfirmed', event('unconfirmed'));
  await notifyDispense(db, messaging, 'ev-blocked', event('dispense_blocked'));
  assert.equal(sent.length, 4);
  assert.equal((await db.collection('sms_queue').get()).size, 2);
});
test('standalone notification worker handles health check, dispense, stock drop, emergency, and confirmation', async () => {
  await notificationFixture();
  await db.doc('contacts/cg').set({patientUid, caregiverUid, phone: '+639000000000'});
  await db.doc(`compartments/${deviceId}_comp_1`).update({medicationName: 'Private Med', stockCount: 16, maxCapacity: 20});

  const worker = await startNotificationWorker({
    db,
    messaging,
    port: 0,
    reminderPollMs: 60000,
    verifyIdToken: async (token) => {
      if (token === 'patient-token') return {uid: patientUid};
      if (token === 'caregiver-token') return {uid: caregiverUid};
      throw new Error('Invalid token');
    },
  });
  try {
    const health = await fetch(`http://127.0.0.1:${worker.port}/health`);
    assert.equal(health.status, 200);
    assert.equal((await health.json()).ok, true);

    await new Promise((r) => setTimeout(r, 150));

    await db.doc('dispensingLogs/worker-dose-1').set({...event('dispensed'), createdAt: Timestamp.now(), timestamp: Timestamp.now()});
    await db.doc(`compartments/${deviceId}_comp_1`).update({stockCount: 15});
    await db.doc('emergencyRequests/worker-sos-1').set({...event('requested'), requestedAt: Timestamp.now()});

    const deadline = Date.now() + 5000;
    while (Date.now() < deadline && (sent.length < 6 || (await db.collection('sms_queue').get()).size < 1)) {
      await new Promise((r) => setTimeout(r, 50));
    }
    assert.equal(sent.length, 6);
    assert.equal((await db.collection('sms_queue').get()).size, 1);
    assert.equal((await db.doc('doseReminders/worker-dose-1').get()).get('active'), true);

    await db.doc('dispensingLogs/worker-dose-1').update({
      status: 'taken',
      patientConfirmedBy: patientUid,
      patientConfirmedAt: Timestamp.now(),
    });
    const stopDeadline = Date.now() + 5000;
    while (Date.now() < stopDeadline &&
        ((await db.doc('doseReminders/worker-dose-1').get()).get('active') !== false ||
         sent.length < 8 || (await db.collection('sms_queue').get()).size < 2)) {
      await new Promise((r) => setTimeout(r, 50));
    }
    assert.equal((await db.doc('doseReminders/worker-dose-1').get()).get('active'), false);
    assert.equal(sent.length, 8);
    assert.equal((await db.collection('sms_queue').get()).size, 2);

    // Authenticated POST /confirm-taken endpoint rejects caregiver and confirms for patient.
    await db.doc('dispensingLogs/worker-dose-2').set({...event('dispensed'), createdAt: Timestamp.now(), timestamp: Timestamp.now()});
    await new Promise((r) => setTimeout(r, 150));
    const denied = await fetch(`http://127.0.0.1:${worker.port}/confirm-taken`, {
      method: 'POST',
      headers: {'Authorization': 'Bearer caregiver-token', 'Content-Type': 'application/json'},
      body: JSON.stringify({logId: 'worker-dose-2'}),
    });
    assert.equal(denied.status, 403);

    const okRes = await fetch(`http://127.0.0.1:${worker.port}/confirm-taken`, {
      method: 'POST',
      headers: {'Authorization': 'Bearer patient-token', 'Content-Type': 'application/json'},
      body: JSON.stringify({logId: 'worker-dose-2'}),
    });
    assert.equal(okRes.status, 200);
    assert.equal((await db.doc('dispensingLogs/worker-dose-2').get()).get('status'), 'taken');
    assert.equal((await db.doc('dispensingLogs/worker-dose-2').get()).get('patientConfirmedBy'), patientUid);
    assert.equal((await db.doc('doseReminders/worker-dose-2').get()).get('active'), false);
  } finally {
    await worker.close();
  }
});
