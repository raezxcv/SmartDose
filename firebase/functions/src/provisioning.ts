import {createHash, timingSafeEqual} from "node:crypto";
import {FieldValue, Firestore, Timestamp} from "firebase-admin/firestore";
import {Database} from "firebase-admin/database";
import {HttpsError} from "firebase-functions/v2/https";

export function pairingDigest(device: string, salt: string, pin: string): string {
  return createHash("sha256").update(`${device}:${salt}:${pin}`).digest("hex");
}

export async function claimDispenser(db: Firestore, rtdb: Pick<Database, "ref">,
  actorUid: string, input: Record<string, unknown>): Promise<{deviceId: string; patientUid: string}> {
  const deviceId = input.deviceId, patientUid = input.patientUid, pin = input.pin;
  if (typeof deviceId !== "string" || !/^SD-[A-Z0-9]{3,8}$/.test(deviceId) ||
      typeof patientUid !== "string" || !patientUid || patientUid.includes("/") ||
      typeof pin !== "string" || !/^\d{6}$/.test(pin)) {
    throw new HttpsError("invalid-argument", "Enter the dispenser serial and its six-digit LCD code.");
  }
  const result = await db.runTransaction(async (tx) => {
    const actorRef = db.doc(`users/${actorUid}`), patientRef = db.doc(`users/${patientUid}`);
    const deviceRef = db.doc(`devices/${deviceId}`), hardwareRef = db.doc(`hardwareAccess/${deviceId}`);
    const accessRef = db.doc(`patientHardwareAccess/${patientUid}`);
    const challengeRef = db.doc(`hardwarePairingChallenges/${deviceId}`);
    const [actor, patient, device, hardware, access, challenge] = await Promise.all(
      [actorRef, patientRef, deviceRef, hardwareRef, accessRef, challengeRef].map((ref) => tx.get(ref)));
    if (patient.get("role") !== "patient" || !["patient", "caregiver"].includes(actor.get("role"))) {
      throw new HttpsError("permission-denied", "Use a patient or approved caregiver account.");
    }
    const pairingId: unknown = actor.get("role") === "caregiver" ? actor.get("pairingId") : patient.get("pairingId");
    let caregiverUid = "";
    if (typeof pairingId === "string" && pairingId && !pairingId.includes("/")) {
      const pairing = await tx.get(db.doc(`pairings/${pairingId}`));
      if (pairing.get("status") === "active" && pairing.get("patientUid") === patientUid) {
        const uid: unknown = pairing.get("caregiverUid");
        if (typeof uid === "string" && uid && !uid.includes("/")) caregiverUid = uid;
      }
    }
    if ((actor.get("role") === "patient" && actorUid !== patientUid) ||
        (actor.get("role") === "caregiver" && caregiverUid !== actorUid)) {
      throw new HttpsError("permission-denied", "The patient must approve this caregiver first.");
    }
    const hardwareUid: unknown = hardware.get("deviceUid");
    if (!device.exists || !hardware.exists || typeof hardwareUid !== "string" || !hardwareUid ||
        hardwareUid.length > 128 || hardwareUid.includes("/")) {
      throw new HttpsError("failed-precondition", "This dispenser identity has not been provisioned.");
    }
    for (const owner of [device.get("patientUid"), hardware.get("patientUid")]) {
      if (owner && owner !== patientUid) throw new HttpsError("already-exists", "This dispenser is assigned to another patient.");
    }
    for (const current of [patient.get("deviceId"), access.get("deviceId")]) {
      if (current && current !== deviceId) throw new HttpsError("already-exists", "The patient already has another dispenser.");
    }
    const created: unknown = challenge.get("createdAt");
    const salt: unknown = challenge.get("salt"), expected: unknown = challenge.get("pinHash");
    if (!(created instanceof Timestamp) || Date.now() - created.toMillis() > 600000 ||
        created.toMillis() > Date.now() + 30000 || typeof salt !== "string" || !/^[a-f0-9]{16,64}$/.test(salt) ||
        typeof expected !== "string" || !/^[a-f0-9]{64}$/.test(expected)) {
      throw new HttpsError("deadline-exceeded", "The LCD code expired. Read the current code on the dispenser.");
    }
    const attempts = challenge.get("attemptHash") === expected ? Number(challenge.get("attempts") || 0) : 0;
    if (attempts >= 5) throw new HttpsError("resource-exhausted", "Too many attempts. Wait for a new LCD code.");
    if (!timingSafeEqual(Buffer.from(expected, "hex"), Buffer.from(pairingDigest(deviceId, salt, pin), "hex"))) {
      tx.update(challengeRef, {attemptHash: expected, attempts: attempts + 1});
      return {invalid: true, deviceUid: "", caregivers: [] as string[]};
    }
    const claimedBy: unknown = challenge.get("claimedHash") === expected ? challenge.get("claimedBy") : null;
    if (claimedBy && (claimedBy !== actorUid || challenge.get("claimedPatientUid") !== patientUid)) {
      throw new HttpsError("permission-denied", "This code has already been used.");
    }
    const slots = await Promise.all(Array.from({length: 10}, (_, index) =>
      tx.get(db.doc(`compartments/${deviceId}_comp_${index + 1}`))));
    for (const slot of slots) {
      if (slot.exists && slot.get("patientUid") && slot.get("patientUid") !== patientUid) {
        throw new HttpsError("failed-precondition", "The dispenser contains another patient's inventory.");
      }
    }
    const caregivers = caregiverUid ? [caregiverUid] : [];
    const deviceUid = hardware.get("deviceUid") as string;
    tx.update(hardwareRef, {patientUid, caregiverUids: caregivers, updatedAt: FieldValue.serverTimestamp()});
    tx.set(accessRef, {deviceId, deviceUid, caregiverUids: caregivers, updatedAt: FieldValue.serverTimestamp()}, {merge: true});
    tx.update(deviceRef, {patientUid, patientName: patient.get("name") || "Patient", linkedAt: FieldValue.serverTimestamp()});
    tx.update(patientRef, {deviceId, updatedAt: FieldValue.serverTimestamp()});
    tx.set(db.doc(`patients/${patientUid}`), {deviceId, updatedAt: FieldValue.serverTimestamp()}, {merge: true});
    slots.forEach((slot, index) => {
      if (!slot.exists) tx.create(slot.ref, {deviceId, patientUid, compartmentNumber: index + 1,
        medicationName: "", dosage: "", stockCount: 0, maxCapacity: 20, isActive: false, updatedAt: FieldValue.serverTimestamp()});
    });
    tx.update(challengeRef, {claimedBy: actorUid, claimedPatientUid: patientUid,
      claimedHash: expected,
      claimedAt: FieldValue.serverTimestamp(), attempts: 0, attemptHash: expected});
    return {invalid: false, deviceUid, caregivers};
  });
  if (result.invalid) throw new HttpsError("permission-denied", "The LCD code is incorrect.");
  // Retry with the same code/account safely repairs a partial cross-database sync.
  await rtdb.ref().update({
    [`deviceAuthUids/${deviceId}`]: result.deviceUid,
    [`hardware/${deviceId}/access`]: {deviceUid: result.deviceUid, patientUid,
      caregiverUids: Object.fromEntries(result.caregivers.map((uid) => [uid, true]))},
  });
  return {deviceId, patientUid};
}
