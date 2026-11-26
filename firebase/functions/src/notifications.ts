import {createHash} from "node:crypto";
import {DocumentData, FieldValue, Firestore, Timestamp} from "firebase-admin/firestore";
import {Messaging} from "firebase-admin/messaging";

export const ANDROID_ALERT_CHANNEL_ID = "smartdose_alerts";
export const REMINDER_INTERVAL_MS = 3 * 60 * 1000;
export const REMINDER_WINDOW_MS = 30 * 60 * 1000;
export const DEFAULT_COMPARTMENT_CAPACITY = 20;
export const LOW_STOCK_THRESHOLDS = [15, 10, 5] as const;

export function dispenseAlert(status: unknown): {title: string; body: string} | null {
  switch (status) {
  case "dispensed":
    return {title: "Medication dispensed", body: "The dispenser recorded a pill release. This does not confirm medication was taken."};
  case "taken":
    return {title: "Medication event recorded", body: "Open the dose history to review this medication event."};
  case "partial":
    return {title: "Partial dispense", body: "Only part of the requested dose was confirmed. Inspect the dispenser before another attempt."};
  case "missed": case "failed": case "unconfirmed": case "dispense_blocked":
    return {title: "Dispense needs attention", body: "The dose release was not confirmed. Inspect the tray and dispenser."};
  default:
    return null;
  }
}

async function verifyDevicePatientBinding(db: Firestore, patientUid: string, deviceId: string): Promise<string[] | null> {
  const [hardware, patient] = await Promise.all([
    db.doc(`hardwareAccess/${deviceId}`).get(), db.doc(`patientHardwareAccess/${patientUid}`).get(),
  ]);
  if (hardware.get("patientUid") !== patientUid || patient.get("deviceId") !== deviceId) return null;
  const caregivers: unknown = patient.get("caregiverUids");
  return Array.isArray(caregivers) ?
    caregivers.filter((uid): uid is string => typeof uid === "string" && !uid.includes("/")) : [];
}

async function queueCaregiverSms(db: Firestore, options: {
  patientUid: string;
  deviceId: string;
  caregiverUids: string[];
  smsDocPrefix: string;
  sourceEventId: string;
  triggeredBy: string;
  message: string;
}): Promise<number> {
  const {patientUid, deviceId, caregiverUids, smsDocPrefix, sourceEventId, triggeredBy, message} = options;
  const profile = await db.doc(`users/${patientUid}`).get();
  if (profile.get("preferences.smsToCaregiver") === false) return 0;
  const contacts = await db.collection("contacts").where("patientUid", "==", patientUid).limit(20).get();
  const approved = new Set(caregiverUids.filter((uid) => uid !== patientUid));
  const queued = new Set<string>();
  let created = 0;
  for (const contact of contacts.docs) {
    const caregiverUid: unknown = contact.get("caregiverUid");
    if (typeof caregiverUid !== "string" || !approved.has(caregiverUid)) continue;
    const phone: unknown = contact.get("phone");
    if (typeof phone !== "string" || !/^\+?[0-9]{8,15}$/.test(phone) || queued.has(phone)) continue;
    queued.add(phone);
    const phoneId = createHash("sha256").update(phone).digest("hex").slice(0, 32);
    const reference = db.doc(`sms_queue/${smsDocPrefix}_${phoneId}`);
    const wrote = await db.runTransaction(async (tx) => {
      if ((await tx.get(reference)).exists) return false;
      tx.create(reference, {patientUid, deviceId, to: phone, status: "pending",
        message, triggeredBy, sourceEventId, createdAt: FieldValue.serverTimestamp()});
      return true;
    });
    if (wrote) created++;
  }
  return created;
}

async function deliverAlertToRecipients(db: Firestore, messaging: Pick<Messaging, "sendEachForMulticast">, options: {
  kind: string;
  id: string;
  patientUid: string;
  deviceId: string;
  recipients: string[];
  inAppAlert: {title: string; body: string; extra?: Record<string, unknown>};
  pushNotification: {title: string; body: string};
  dataExtras?: Record<string, string>;
}): Promise<number> {
  const {kind, id, patientUid, deviceId, recipients, inAppAlert, pushNotification, dataExtras} = options;
  const {extra, ...alertText} = inAppAlert;
  let delivered = 0;
  for (const uid of recipients) {
    const receipt = db.doc(`notificationDeliveries/${kind}_${id}/recipients/${uid}`);
    if ((await receipt.get()).exists) continue;
    // Complete all retriable preparation before marking an FCM submission.
    const profile = await db.doc(`users/${uid}`).get();
    const disabled = profile.get("preferences.pushNotifications") === false;
    const recent = Timestamp.fromMillis(Date.now() - 30 * 86400000);
    const registrations = disabled ? null : await db.collection(`pushTokens/${uid}/items`)
      .where("updatedAt", ">=", recent).limit(10).get();
    const valid = registrations?.docs.filter((doc) => typeof doc.get("token") === "string") || [];
    const tokens = [...new Set(valid.map((doc) => doc.get("token") as string))];
    const claimed = await db.runTransaction(async (transaction) => {
      const prior = await transaction.get(receipt);
      if (prior.exists) return false;
      transaction.create(receipt, {state: "sending", patientUid, deviceId,
        startedAt: FieldValue.serverTimestamp()});
      transaction.set(db.doc(`notifications/${uid}/items/${kind}_${id}`), {
        ...alertText, ...(extra || {}), type: kind, patientUid, deviceId, logId: id,
        isRead: false, createdAt: FieldValue.serverTimestamp(),
      });
      return true;
    });
    if (!claimed) continue;
    if (disabled || !tokens.length) {
      await receipt.update({state: disabled ? "disabled" : "no_tokens", finishedAt: FieldValue.serverTimestamp()});
      continue;
    }
    try {
      const result = await messaging.sendEachForMulticast({tokens,
        // Lock-screen text is deliberately generic; details require app auth.
        notification: pushNotification,
        data: {recipientUid: uid, patientUid, deviceId, logId: id, type: kind, ...(dataExtras || {})},
        android: {priority: "high", collapseKey: `${kind}_${id}`,
          notification: {tag: `${kind}_${id}`, channelId: ANDROID_ALERT_CHANNEL_ID}},
      });
      const removals = result.responses.flatMap((response, index) => {
        const code = response.error?.code;
        return code === "messaging/registration-token-not-registered" || code === "messaging/invalid-registration-token" ?
          valid.filter((doc) => doc.get("token") === tokens[index]).map((doc) => doc.ref.delete()) : [];
      });
      await Promise.all(removals);
      await receipt.update({state: "finished", successCount: result.successCount,
        failureCount: result.failureCount, finishedAt: FieldValue.serverTimestamp()});
      delivered += result.successCount;
    } catch (error) {
      // Delivery might have reached FCM. Do not resend after an ambiguous error.
      await receipt.update({state: "unknown", finishedAt: FieldValue.serverTimestamp()});
    }
  }
  return delivered;
}

function eventTimestampMillis(event: Record<string, unknown>, fallbackMs: number): number {
  for (const field of [event.timestamp, event.createdAt]) {
    if (field instanceof Timestamp) return Math.min(field.toMillis(), fallbackMs);
  }
  return fallbackMs;
}

export async function notifyDispense(db: Firestore, messaging: Pick<Messaging, "sendEachForMulticast">,
  id: string, event: Record<string, unknown>, nowMs = Date.now()): Promise<number> {
  const kind = event.notificationType === "sos" ? "emergency" : "dispense";
  const alert = kind === "emergency" ? {title: "Emergency request recorded",
    body: "Open SmartDose to review the emergency request and check the patient."} : dispenseAlert(event.status);
  const patientUid = event.patientUid, deviceId = event.deviceId;
  if (!alert || typeof patientUid !== "string" || typeof deviceId !== "string" ||
      !/^[A-Za-z0-9_.-]{1,128}$/.test(id)) return 0;
  const caregiverUids = await verifyDevicePatientBinding(db, patientUid, deviceId);
  if (!caregiverUids) return 0;
  if (kind === "dispense" && ["partial", "missed", "failed", "unconfirmed", "dispense_blocked"].includes(String(event.status)) &&
      event.offlineSmsHandled !== true) {
    await queueCaregiverSms(db, {
      patientUid, deviceId, caregiverUids,
      smsDocPrefix: `dispense_${id}`,
      sourceEventId: id,
      triggeredBy: "dispense_attention",
      message: `SMARTDOSE ${deviceId}: Dose release was not fully confirmed. Inspect the tray and dispenser before another attempt.`,
    });
  }
  if (kind === "dispense" && event.status === "dispensed" && event.eventTimeKnown !== false) {
    const baseMs = eventTimestampMillis(event, nowMs);
    const reminderRef = db.doc(`doseReminders/${id}`);
    await db.runTransaction(async (tx) => {
      if ((await tx.get(reminderRef)).exists) return;
      tx.create(reminderRef, {
        logId: id,
        patientUid,
        deviceId,
        active: true,
        reminderCount: 0,
        dispensedAt: Timestamp.fromMillis(baseMs),
        nextReminderAt: Timestamp.fromMillis(baseMs + REMINDER_INTERVAL_MS),
        expiresAt: Timestamp.fromMillis(baseMs + REMINDER_WINDOW_MS),
        updatedAt: FieldValue.serverTimestamp(),
      });
    });
  }
  const recipients = [...new Set([patientUid, ...caregiverUids])];
  return deliverAlertToRecipients(db, messaging, {
    kind, id, patientUid, deviceId, recipients,
    inAppAlert: alert,
    pushNotification: {title: "SmartDose update", body: "Open SmartDose Alerts to review an update."},
  });
}

export async function syncDoseReminderOnUpdate(db: Firestore, logId: string,
  after: Record<string, unknown> | undefined): Promise<void> {
  if (!after || after.status === "dispensed" || !/^[A-Za-z0-9_.-]{1,128}$/.test(logId)) return;
  const reminderRef = db.doc(`doseReminders/${logId}`);
  await db.runTransaction(async (tx) => {
    const snap = await tx.get(reminderRef);
    if (!snap.exists || snap.get("active") !== true) return;
    tx.update(reminderRef, {active: false, updatedAt: FieldValue.serverTimestamp()});
  });
}

export async function processDoseReminders(db: Firestore, messaging: Pick<Messaging, "sendEachForMulticast">,
  nowMs = Date.now()): Promise<number> {
  const due = await db.collection("doseReminders")
    .where("active", "==", true)
    .where("nextReminderAt", "<=", Timestamp.fromMillis(nowMs))
    .limit(50)
    .get();
  let totalDelivered = 0;
  for (const reminderDoc of due.docs) {
    const logId = reminderDoc.id;
    const data = reminderDoc.data();
    const patientUid = data.patientUid;
    const deviceId = data.deviceId;
    if (typeof patientUid !== "string" || typeof deviceId !== "string") {
      await reminderDoc.ref.update({active: false, updatedAt: FieldValue.serverTimestamp()});
      continue;
    }
    const [logSnap, caregiverUids] = await Promise.all([
      db.doc(`dispensingLogs/${logId}`).get(),
      verifyDevicePatientBinding(db, patientUid, deviceId),
    ]);
    if (!logSnap.exists || logSnap.get("status") !== "dispensed" || !caregiverUids) {
      await reminderDoc.ref.update({active: false, updatedAt: FieldValue.serverTimestamp()});
      continue;
    }
    const claimed = await db.runTransaction(async (tx) => {
      const snap = await tx.get(reminderDoc.ref);
      if (!snap.exists || snap.get("active") !== true) return null;
      const nextDue = snap.get("nextReminderAt");
      const expiresAt = snap.get("expiresAt");
      if (!(nextDue instanceof Timestamp) || !(expiresAt instanceof Timestamp)) {
        tx.update(reminderDoc.ref, {active: false, updatedAt: FieldValue.serverTimestamp()});
        return null;
      }
      const dueMs = nextDue.toMillis();
      if (dueMs > nowMs) return null;
      if (dueMs > expiresAt.toMillis()) {
        tx.update(reminderDoc.ref, {active: false, updatedAt: FieldValue.serverTimestamp()});
        return null;
      }
      const nextCount = Number(snap.get("reminderCount") || 0) + 1;
      const nextReminderMs = dueMs + REMINDER_INTERVAL_MS;
      const stillActive = nextReminderMs <= expiresAt.toMillis();
      tx.update(reminderDoc.ref, {
        reminderCount: nextCount,
        lastReminderAt: Timestamp.fromMillis(nowMs),
        nextReminderAt: Timestamp.fromMillis(nextReminderMs),
        active: stillActive,
        updatedAt: FieldValue.serverTimestamp(),
      });
      return nextCount;
    });
    if (!claimed) continue;
    const recipients = [...new Set([patientUid, ...caregiverUids])];
    totalDelivered += await deliverAlertToRecipients(db, messaging, {
      kind: "reminder",
      id: `${logId}_r${claimed}`,
      patientUid,
      deviceId,
      recipients,
      inAppAlert: {
        title: "Medication reminder",
        body: "Your dispensed dose has not been confirmed as taken yet. Please take your medication and confirm in SmartDose.",
        extra: {sourceLogId: logId, reminderNumber: claimed},
      },
      pushNotification: {
        title: "SmartDose reminder",
        body: "Open SmartDose Alerts to review a reminder.",
      },
      dataExtras: {sourceLogId: logId, reminderNumber: String(claimed)},
    });
  }
  return totalDelivered;
}

export async function notifyStockChange(db: Firestore, messaging: Pick<Messaging, "sendEachForMulticast">,
  compartmentId: string, before: DocumentData | undefined, after: DocumentData | undefined): Promise<number> {
  if (!after || !/^[A-Za-z0-9_.-]{1,128}$/.test(compartmentId)) return 0;
  const patientUid = after.patientUid;
  const deviceId = after.deviceId;
  const slot = after.compartmentNumber;
  const newStock = after.stockCount;
  const medName = typeof after.medicationName === "string" ? after.medicationName.trim() : "";
  if (typeof patientUid !== "string" || typeof deviceId !== "string" || !medName ||
      typeof slot !== "number" || !Number.isInteger(slot) || slot < 1 || slot > 10 ||
      typeof newStock !== "number" || !Number.isInteger(newStock) || newStock < 0) {
    return 0;
  }
  const caregiverUids = await verifyDevicePatientBinding(db, patientUid, deviceId);
  if (!caregiverUids) return 0;

  const prevMedName = typeof before?.medicationName === "string" ? before.medicationName.trim() : "";
  const prevStock = typeof before?.stockCount === "number" && Number.isInteger(before.stockCount) ?
    before.stockCount : null;
  const ownerChanged = !before || before.patientUid !== patientUid || prevMedName !== medName;
  const stockIncreased = prevStock !== null && newStock > prevStock;
  const stateRef = db.doc(`stockAlertStates/${compartmentId}`);

  if (ownerChanged || stockIncreased) {
    await db.runTransaction(async (tx) => {
      const snap = await tx.get(stateRef);
      const currentCycle = snap.exists ? Number(snap.get("cycle") || 1) : 0;
      const alreadyReset = snap.exists && snap.get("lastStock") === newStock &&
        snap.get("patientUid") === patientUid && snap.get("medicationName") === medName &&
        Array.isArray(snap.get("alertedThresholds")) && (snap.get("alertedThresholds") as unknown[]).length === 0;
      if (alreadyReset) return;
      tx.set(stateRef, {
        patientUid, deviceId, medicationName: medName,
        cycle: currentCycle + 1, alertedThresholds: [], lastStock: newStock,
        updatedAt: FieldValue.serverTimestamp(),
      });
    });
    if (stockIncreased) return 0;
  }

  const crossed = LOW_STOCK_THRESHOLDS.filter((threshold) => {
    if (prevStock !== null) return prevStock > threshold && newStock <= threshold;
    return newStock === threshold;
  });
  if (!crossed.length) return 0;
  const targetThreshold = crossed[crossed.length - 1];

  const claimedCycle = await db.runTransaction(async (tx) => {
    const snap = await tx.get(stateRef);
    const cycle = snap.exists ? Number(snap.get("cycle") || 1) : 1;
    const rawAlerted = snap.exists ? snap.get("alertedThresholds") : [];
    const alerted = Array.isArray(rawAlerted) ? rawAlerted.filter((n): n is number => typeof n === "number") : [];
    if (alerted.includes(targetThreshold)) return null;
    const merged = [...new Set([...alerted, ...crossed])];
    tx.set(stateRef, {
      patientUid, deviceId, medicationName: medName,
      cycle, alertedThresholds: merged, lastStock: newStock,
      updatedAt: FieldValue.serverTimestamp(),
    });
    return cycle;
  });
  if (claimedCycle === null) return 0;

  const eventKey = `${compartmentId}_c${claimedCycle}_t${targetThreshold}`;
  const pillWord = newStock === 1 ? "pill" : "pills";
  await queueCaregiverSms(db, {
    patientUid, deviceId, caregiverUids,
    smsDocPrefix: `stock_${eventKey}`,
    sourceEventId: eventKey,
    triggeredBy: "low_stock",
    message: `SMARTDOSE ${deviceId}: Low stock alert for Compartment C${slot}. ${newStock} ${pillWord} remaining. Please restock soon.`,
  });

  const recipients = [...new Set([patientUid, ...caregiverUids])];
  return deliverAlertToRecipients(db, messaging, {
    kind: "stock",
    id: eventKey,
    patientUid,
    deviceId,
    recipients,
    inAppAlert: {
      title: `Low stock alert (C${slot})`,
      body: `${medName} in Compartment C${slot} has ${newStock} ${pillWord} remaining. Please restock soon.`,
      extra: {compartmentNumber: slot, stockCount: newStock, threshold: targetThreshold},
    },
    pushNotification: {
      title: `Low stock alert (C${slot})`,
      body: `Compartment C${slot} has ${newStock} ${pillWord} remaining. Open SmartDose Alerts to review.`,
    },
    dataExtras: {
      compartmentId,
      compartmentNumber: String(slot),
      stockCount: String(newStock),
      threshold: String(targetThreshold),
    },
  });
}
