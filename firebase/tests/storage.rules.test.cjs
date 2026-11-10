const test = require('node:test');
const assert = require('node:assert/strict');
const {createRequire} = require('node:module');
const path = require('node:path');
const adminRequire = createRequire(path.resolve(__dirname, '../functions/package.json'));
const {initializeApp: adminApp, deleteApp: deleteAdmin} = adminRequire('firebase-admin/app');
const {getFirestore: adminFirestore} = adminRequire('firebase-admin/firestore');
const {getStorage: adminStorage} = adminRequire('firebase-admin/storage');
const {initializeApp, deleteApp} = require('firebase/app');
const {getStorage, connectStorageEmulator, ref, getBytes, uploadBytes} = require('firebase/storage');
assert.match(process.env.FIREBASE_STORAGE_EMULATOR_HOST || '', /^127\.0\.0\.1:\d+$/);
const project = process.env.GCLOUD_PROJECT;
assert.ok(project?.startsWith('demo-'));
const bucketName = `${project}.appspot.com`;
const admin = adminApp({projectId: project, storageBucket: bucketName}, 'storage-admin');
const db = adminFirestore(admin);
const bucket = adminStorage(admin).bucket();
const clients = [];
function storageFor(uid) {
  const app = initializeApp({projectId: project, apiKey: 'demo-key', storageBucket: bucketName}, `storage-${uid || 'anonymous'}`);
  clients.push(app);
  const storage = getStorage(app);
  const [host, port] = process.env.FIREBASE_STORAGE_EMULATOR_HOST.split(':');
  connectStorageEmulator(storage, host, Number(port), uid ? {mockUserToken: {sub: uid, user_id: uid}} : undefined);
  return storage;
}
const patient = storageFor('storage-patient'), caregiver = storageFor('storage-caregiver');
const other = storageFor('storage-other'), anonymous = storageFor(null);
const photo = 'dispense_captures/storage-patient/SD-0124/event.jpg';
const image = new Uint8Array([255, 216, 255, 217]);
test.before(async () => {
  await db.doc('patientHardwareAccess/storage-patient').set({deviceId: 'SD-0124', caregiverUids: ['storage-caregiver']});
  await bucket.file(photo).save(Buffer.from(image), {resumable: false, contentType: 'image/jpeg'});
});
test.after(async () => {
  await bucket.file(photo).delete({ignoreNotFound: true});
  await db.doc('patientHardwareAccess/storage-patient').delete();
  await Promise.all(clients.map(deleteApp));
  await db.terminate(); await deleteAdmin(admin);
});
test('patient and approved caregiver read private capture; other users cannot', async () => {
  assert.deepEqual(await getBytes(ref(patient, photo)), image.buffer);
  assert.deepEqual(await getBytes(ref(caregiver, photo)), image.buffer);
  await assert.rejects(getBytes(ref(other, photo)), /unauthorized/i);
  await assert.rejects(getBytes(ref(anonymous, photo)), /unauthorized/i);
});
test('revoking caregiver blocks the next private Storage read', async () => {
  await db.doc('patientHardwareAccess/storage-patient').update({caregiverUids: []});
  await assert.rejects(getBytes(ref(caregiver, photo)), /unauthorized/i);
});
test('patient/caregiver cannot forge a camera photo; avatars remain owner writable', async () => {
  await assert.rejects(uploadBytes(ref(patient, photo), image, {contentType: 'image/jpeg'}), /unauthorized/i);
  await assert.rejects(uploadBytes(ref(caregiver, photo), image, {contentType: 'image/jpeg'}), /unauthorized/i);
  const ownAvatar = ref(patient, 'avatars/storage-patient.jpg');
  await uploadBytes(ownAvatar, image, {contentType: 'image/jpeg'});
  await assert.rejects(uploadBytes(ref(other, ownAvatar.fullPath), image, {contentType: 'image/jpeg'}), /unauthorized/i);
  await bucket.file(ownAvatar.fullPath).delete();
});
