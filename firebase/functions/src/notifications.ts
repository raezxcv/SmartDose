import {createHash} from "node:crypto";
import {DocumentData, FieldValue, Firestore, Timestamp} from "firebase-admin/firestore";
import {Messaging} from "firebase-admin/messaging";

export const ANDROID_ALERT_CHANNEL_ID = "smartdose_alerts";
export const REMINDER_INTERVAL_MS = 3 * 60 * 1000;
export const REMINDER_WINDOW_MS = 30 * 60 * 1000;
export const SCHEDULE_DUE_WINDOW_MS = 5 * 60 * 1000;
export const SCHEDULE_MISSED_AFTER_MS = 30 * 60 * 1000;
export const SCHEDULE_MISSED_WINDOW_MS = 60 * 60 * 1000;
export const LOCAL_TIME_OFFSET_MS = 8 * 60 * 60 * 1000; // Asia/Manila (UTC+8)
export const DEFAULT_COMPARTMENT_CAPACITY = 20;
export const LOW_STOCK_THRESHOLDS = [15, 10, 5] as const;

export function dispenseAlert(status: unknown): {title: string; body: string} | null {
  switch (status) {
  case "dispensed":
    return {title: "Medication dispensed", body: "The dispenser recorded a pill release. This does not confirm medication was taken."};
  case "taken":
    return {title: "Medication taken", body: "The patient confirmed taking the medication."};
  case "late":
    return {title: "Medication taken (late)", body: "The patient confirmed taking the medication after the reminder window."};
  case "partial":
    return {title: "Partial dispense", body: "Only part of the requested dose was confirmed. Inspect the dispenser before another attempt."};
  case "missed":
    return {title: "Missed dose", body: "A scheduled dose was missed and could not be released. Inspect the tray and check the patient."};
  case "failed": case "unconfirmed": case "dispense_blocked":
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

function normalizeSmsPhone(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const cleaned = raw.trim().replace(/[\s()-]/g, "");
  return /^\+?[0-9]{8,15}$/.test(cleaned) ? cleaned : null;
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
  const approvedList = [...new Set(caregiverUids.filter((uid) => uid !== patientUid))];
  if (approvedList.length === 0) return 0;
  const approved = new Set(approvedList);

  const [contacts, caregiverProfiles] = await Promise.all([
    db.collection("contacts").where("patientUid", "==", patientUid).limit(20).get(),
    Promise.all(approvedList.map((uid) => db.doc(`users/${uid}`).get())),
  ]);

  // Firmware's caregiverPhoneAllowed() only accepts users/{caregiverUid}.phone/phoneNumber
  // when role == "caregiver", so prefer that exact value and fall back to contacts.
  const profilePhoneByUid = new Map<string, string>();
  for (let i = 0; i < approvedList.length; i++) {
    const cgDoc = caregiverProfiles[i];
    if (!cgDoc.exists || cgDoc.get("role") !== "caregiver") continue;
    const phone = normalizeSmsPhone(cgDoc.get("phone")) ??
      normalizeSmsPhone(cgDoc.get("phoneNumber"));
    if (phone) profilePhoneByUid.set(approvedList[i], phone);
  }

  const contactPhoneByUid = new Map<string, string>();
  for (const contact of contacts.docs) {
    const caregiverUid: unknown = contact.get("caregiverUid");
    if (typeof caregiverUid !== "string" || !approved.has(caregiverUid) ||
        contactPhoneByUid.has(caregiverUid)) continue;
    const phone = normalizeSmsPhone(contact.get("phone"));
    if (phone) contactPhoneByUid.set(caregiverUid, phone);
  }

  const queued = new Set<string>();
  let created = 0;
  for (const uid of approvedList) {
    const phone = profilePhoneByUid.get(uid) ?? contactPhoneByUid.get(uid);
    if (!phone || queued.has(phone)) continue;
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
  inboxDocId?: string;
  pushTag?: string;
  patientUid: string;
  deviceId: string;
  recipients: string[];
  inAppAlert: {title: string; body: string; extra?: Record<string, unknown>};
  pushNotification: {title: string; body: string};
  dataExtras?: Record<string, string>;
}): Promise<number> {
  const {kind, id, inboxDocId, pushTag, patientUid, deviceId, recipients, inAppAlert, pushNotification, dataExtras} = options;
  const {extra, ...alertText} = inAppAlert;
  const targetInboxId = inboxDocId || `${kind}_${id}`;
  const targetTag = pushTag || `${kind}_${id}`;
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
      transaction.set(db.doc(`notifications/${uid}/items/${targetInboxId}`), {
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
        android: {priority: "high", collapseKey: targetTag,
          notification: {tag: targetTag, channelId: ANDROID_ALERT_CHANNEL_ID}},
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

function formatSlotLabel(data: Record<string, unknown>): string {
  const compCode = typeof data.compCode === "string" ? data.compCode.trim() : "";
  if (/^C([1-9]|10)$/.test(compCode)) return compCode;
  const slot = data.slot;
  if (typeof slot === "number" && Number.isInteger(slot) && slot >= 1 && slot <= 10) return `C${slot}`;
  const comp = typeof data.compartment === "string" ? data.compartment.trim() : "";
  const match = comp.match(/([1-9]|10)$/);
  return match ? `C${match[1]}` : "";
}

function formatLocalTime(ms: number): string {
  const local = new Date(ms + LOCAL_TIME_OFFSET_MS);
  const hour24 = local.getUTCHours();
  const minute = String(local.getUTCMinutes()).padStart(2, "0");
  const period = hour24 >= 12 ? "PM" : "AM";
  const hour12 = hour24 % 12 || 12;
  return `${hour12}:${minute} ${period}`;
}

function localDateParts(ms: number): {year: number; month: number; day: number; weekday: number;
  hour: number; minute: number; dateKey: string} {
  const d = new Date(ms + LOCAL_TIME_OFFSET_MS);
  const year = d.getUTCFullYear();
  const month = d.getUTCMonth() + 1;
  const day = d.getUTCDate();
  return {
    year, month, day,
    weekday: d.getUTCDay(),
    hour: d.getUTCHours(),
    minute: d.getUTCMinutes(),
    dateKey: `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`,
  };
}

function localDayStartMillis(year: number, month: number, day: number): number {
  return Date.UTC(year, month - 1, day, 0, 0, 0, 0) - LOCAL_TIME_OFFSET_MS;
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
  const slotLabel = formatSlotLabel(event);
  if (kind === "dispense" && ["partial", "missed", "failed", "unconfirmed", "dispense_blocked"].includes(String(event.status)) &&
      event.offlineSmsHandled !== true) {
    const smsText = event.status === "missed" ?
      `SMARTDOSE ${deviceId}: Scheduled dose was MISSED${slotLabel ? ` at ${slotLabel}` : ""}. Inspect the dispenser and check on the patient.` :
      `SMARTDOSE ${deviceId}: Dose release was not fully confirmed. Inspect the tray and dispenser before another attempt.`;
    await queueCaregiverSms(db, {
      patientUid, deviceId, caregiverUids,
      smsDocPrefix: `dispense_${id}`,
      sourceEventId: id,
      triggeredBy: event.status === "missed" ? "dose_missed" : "dispense_attention",
      message: smsText,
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
        slotLabel,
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

const syncChains = new Map<string, Promise<unknown>>();

function serializeSync<T>(key: string, fn: () => Promise<T>): Promise<T> {
  const previous = syncChains.get(key) ?? Promise.resolve();
  const next = previous.catch(() => undefined).then(fn);
  const tracked = next.finally(() => {
    if (syncChains.get(key) === tracked) syncChains.delete(key);
  });
  syncChains.set(key, tracked);
  return next;
}

async function resolvePriorDoseAlerts(
  db: Firestore,
  logId: string,
  recipients: string[],
): Promise<void> {
  for (const uid of recipients) {
    const itemsRef = db.collection(`notifications/${uid}/items`);
    const [dispenseSnap, reminderSnap, linkedSnaps] = await Promise.all([
      itemsRef.doc(`dispense_${logId}`).get(),
      itemsRef.doc(`reminder_${logId}`).get(),
      itemsRef.where("sourceLogId", "==", logId).limit(25).get(),
    ]);
    const batch = db.batch();
    const seen = new Set<string>();
    let writes = 0;
    if (dispenseSnap.exists && dispenseSnap.get("isRead") === false) {
      batch.update(dispenseSnap.ref, {isRead: true});
      seen.add(dispenseSnap.id);
      writes++;
    }
    for (const doc of [reminderSnap, ...linkedSnaps.docs]) {
      if (!doc.exists || seen.has(doc.id)) continue;
      seen.add(doc.id);
      const type = doc.get("type");
      if (type === "reminder") {
        batch.delete(doc.ref);
        writes++;
      } else if (type === "dispense" && doc.get("isRead") === false) {
        batch.update(doc.ref, {isRead: true});
        writes++;
      }
    }
    if (writes > 0) await batch.commit();
  }
}

async function markInboxDocRead(db: Firestore, docId: string, recipients: string[]): Promise<void> {
  for (const uid of recipients) {
    const ref = db.doc(`notifications/${uid}/items/${docId}`);
    const snap = await ref.get();
    if (snap.exists && snap.get("isRead") === false) {
      await ref.update({isRead: true});
    }
  }
}

export function syncDoseReminderOnUpdate(db: Firestore, logId: string,
  after: Record<string, unknown> | undefined,
  messaging?: Pick<Messaging, "sendEachForMulticast">,
  before?: Record<string, unknown>): Promise<number> {
  if (!after || after.status === "dispensed" || !/^[A-Za-z0-9_.-]{1,128}$/.test(logId)) {
    return Promise.resolve(0);
  }
  return serializeSync(logId, async () => {
    const reminderRef = db.doc(`doseReminders/${logId}`);
    const reminderMeta = await db.runTransaction(async (tx) => {
      const snap = await tx.get(reminderRef);
      if (!snap.exists) return null;
      const wasActive = snap.get("active") === true;
      if (wasActive) {
        tx.update(reminderRef, {active: false, updatedAt: FieldValue.serverTimestamp()});
      }
      return {
        patientUid: typeof snap.get("patientUid") === "string" ? snap.get("patientUid") as string : null,
        deviceId: typeof snap.get("deviceId") === "string" ? snap.get("deviceId") as string : null,
      };
    });
    const hadActiveReminder = reminderMeta !== null;

    const status = after.status;
    const confirmedIntake = status === "taken" || status === "late";
    const resolvedDose = confirmedIntake || status === "missed";
    const targetPatient = typeof after.patientUid === "string" ?
      after.patientUid : (reminderMeta?.patientUid ?? null);
    const targetDevice = typeof after.deviceId === "string" ?
      after.deviceId : (reminderMeta?.deviceId ?? null);
    if (resolvedDose && targetPatient && targetDevice) {
      const linkedCaregivers = await verifyDevicePatientBinding(db, targetPatient, targetDevice);
      if (linkedCaregivers) {
        await resolvePriorDoseAlerts(db, logId, [...new Set([targetPatient, ...linkedCaregivers])]);
      }
    }
    const transitionedFromDispensed = before ? before.status === "dispensed" :
      (hadActiveReminder || Boolean(after.patientConfirmedBy));
    if (!messaging || !confirmedIntake || !transitionedFromDispensed) return 0;

    const patientUid = after.patientUid;
    const deviceId = after.deviceId;
    if (typeof patientUid !== "string" || typeof deviceId !== "string") return 0;
    const caregiverUids = await verifyDevicePatientBinding(db, patientUid, deviceId);
    if (!caregiverUids) return 0;

    const slotLabel = formatSlotLabel(after);
    const lateSuffix = status === "late" ? " (late)" : "";
    await queueCaregiverSms(db, {
      patientUid,
      deviceId,
      caregiverUids,
      smsDocPrefix: `taken_${logId}`,
      sourceEventId: logId,
      triggeredBy: "dose_taken",
      message: `SMARTDOSE ${deviceId}: Patient confirmed taking the medication${slotLabel ? ` from ${slotLabel}` : ""}${lateSuffix}.`,
    });

    const recipients = [...new Set([patientUid, ...caregiverUids])];
    return deliverAlertToRecipients(db, messaging, {
      kind: "taken",
      id: logId,
      patientUid,
      deviceId,
      recipients,
      inAppAlert: {
        title: status === "late" ? "Medication taken (late)" : "Medication taken",
        body: `The patient confirmed taking the medication${slotLabel ? ` (${slotLabel})` : ""}.`,
        extra: {sourceLogId: logId, ...(slotLabel ? {compCode: slotLabel} : {})},
      },
      pushNotification: {
        title: slotLabel ? `Dose taken (${slotLabel})` : "Dose taken",
        body: "Patient confirmed taking the scheduled dose. Open SmartDose Alerts to review.",
      },
      dataExtras: {sourceLogId: logId, ...(slotLabel ? {compCode: slotLabel} : {})},
    });
  });
}

export async function confirmDoseTaken(
  db: Firestore,
  messaging: Pick<Messaging, "sendEachForMulticast">,
  options: {logId: string; actorUid: string},
): Promise<{status: number; ok: boolean; alreadyConfirmed?: boolean; error?: string}> {
  const {logId, actorUid} = options;
  if (!actorUid || !/^[A-Za-z0-9_.-]{1,128}$/.test(logId)) {
    return {status: 400, ok: false, error: "Invalid dose log ID."};
  }
  const logRef = db.doc(`dispensingLogs/${logId}`);
  const reminderRef = db.doc(`doseReminders/${logId}`);
  const txResult = await db.runTransaction(async (tx) => {
    const [logSnap, reminderSnap] = await Promise.all([tx.get(logRef), tx.get(reminderRef)]);
    if (!logSnap.exists) {
      return {status: 404, ok: false as const, error: "Medication log not found."};
    }
    const before = logSnap.data() || {};
    if (before.patientUid !== actorUid) {
      return {status: 403, ok: false as const, error: "Only the patient can confirm medication taken."};
    }
    if (reminderSnap.exists && reminderSnap.get("active") === true) {
      tx.update(reminderRef, {active: false, updatedAt: FieldValue.serverTimestamp()});
    }
    const currentStatus = typeof before.status === "string" ? before.status.toLowerCase() : "";
    const legacyRelease = currentStatus === "taken" &&
      before.irVerified === true &&
      typeof before.sourceEventId === "string" && before.sourceEventId.length > 0 &&
      !before.patientConfirmedBy;
    if (currentStatus === "taken" && before.patientConfirmedBy === actorUid) {
      return {status: 200, ok: true as const, alreadyConfirmed: true, before, after: before};
    }
    if (currentStatus !== "dispensed" && !legacyRelease) {
      return {status: 409, ok: false as const, error: "Only a dispensed dose can be marked taken."};
    }
    tx.update(logRef, {
      status: "taken",
      patientConfirmedBy: actorUid,
      patientConfirmedAt: FieldValue.serverTimestamp(),
    });
    return {
      status: 200,
      ok: true as const,
      alreadyConfirmed: false,
      before,
      after: {...before, status: "taken", patientConfirmedBy: actorUid},
    };
  });
  if (!txResult.ok) {
    return {status: txResult.status, ok: false, error: txResult.error};
  }
  await syncDoseReminderOnUpdate(db, logId, txResult.after, messaging, txResult.before);
  return {status: 200, ok: true, alreadyConfirmed: txResult.alreadyConfirmed};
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
    const logRef = db.doc(`dispensingLogs/${logId}`);
    const [logSnap, caregiverUids] = await Promise.all([
      logRef.get(),
      verifyDevicePatientBinding(db, patientUid, deviceId),
    ]);
    if (!logSnap.exists || logSnap.get("status") !== "dispensed" || !caregiverUids) {
      await reminderDoc.ref.update({active: false, updatedAt: FieldValue.serverTimestamp()});
      continue;
    }
    const action = await db.runTransaction(async (tx) => {
      const [snap, currentLog] = await Promise.all([tx.get(reminderDoc.ref), tx.get(logRef)]);
      if (!snap.exists || snap.get("active") !== true) return null;
      if (!currentLog.exists || currentLog.get("status") !== "dispensed") {
        tx.update(reminderDoc.ref, {active: false, updatedAt: FieldValue.serverTimestamp()});
        return null;
      }
      const nextDue = snap.get("nextReminderAt");
      const expiresAt = snap.get("expiresAt");
      if (!(nextDue instanceof Timestamp) || !(expiresAt instanceof Timestamp)) {
        tx.update(reminderDoc.ref, {active: false, updatedAt: FieldValue.serverTimestamp()});
        return null;
      }
      const dueMs = nextDue.toMillis();
      const expiresMs = expiresAt.toMillis();
      if (dueMs > nowMs) return null;
      if (dueMs >= expiresMs) {
        const missedAt = Timestamp.fromMillis(nowMs);
        tx.update(reminderDoc.ref, {
          active: false,
          missedNotified: true,
          missedAt,
          updatedAt: FieldValue.serverTimestamp(),
        });
        tx.update(logRef, {
          status: "missed",
          missedAt,
          reason: "Not confirmed taken within 30 minutes",
        });
        return {type: "missed" as const};
      }
      const nextCount = Number(snap.get("reminderCount") || 0) + 1;
      const nextReminderMs = dueMs + REMINDER_INTERVAL_MS;
      tx.update(reminderDoc.ref, {
        reminderCount: nextCount,
        lastReminderAt: Timestamp.fromMillis(nowMs),
        nextReminderAt: Timestamp.fromMillis(nextReminderMs),
        active: true,
        updatedAt: FieldValue.serverTimestamp(),
      });
      return {type: "reminder" as const, count: nextCount};
    });
    if (!action) continue;
    const logData = logSnap.data() || {};
    const slotLabel = formatSlotLabel(logData) || (typeof data.slotLabel === "string" ? data.slotLabel : "");
    const recipients = [...new Set([patientUid, ...caregiverUids])];
    if (action.type === "missed") {
      await resolvePriorDoseAlerts(db, logId, recipients);
      await queueCaregiverSms(db, {
        patientUid,
        deviceId,
        caregiverUids,
        smsDocPrefix: `missed_unconfirmed_${logId}`,
        sourceEventId: logId,
        triggeredBy: "dose_missed_unconfirmed",
        message: `SMARTDOSE ${deviceId}: Medication dispensed${slotLabel ? ` at ${slotLabel}` : ""} was NOT confirmed taken within 30 minutes. Please check on the patient.`,
      });
      totalDelivered += await deliverAlertToRecipients(db, messaging, {
        kind: "missed",
        id: logId,
        patientUid,
        deviceId,
        recipients,
        inAppAlert: {
          title: slotLabel ? `Missed dose (${slotLabel})` : "Missed dose",
          body: "The dispensed dose was not confirmed taken within 30 minutes. Please check on the patient.",
          extra: {sourceLogId: logId, ...(slotLabel ? {compCode: slotLabel} : {})},
        },
        pushNotification: {
          title: slotLabel ? `Missed dose (${slotLabel})` : "Missed dose",
          body: "A dispensed dose was not confirmed within 30 minutes. Open SmartDose Alerts to review.",
        },
        dataExtras: {sourceLogId: logId, ...(slotLabel ? {compCode: slotLabel} : {})},
      });
      continue;
    }
    totalDelivered += await deliverAlertToRecipients(db, messaging, {
      kind: "reminder",
      id: `${logId}_r${action.count}`,
      inboxDocId: `reminder_${logId}`,
      pushTag: `reminder_${logId}`,
      patientUid,
      deviceId,
      recipients,
      inAppAlert: {
        title: "Medication reminder",
        body: "Your dispensed dose has not been confirmed as taken yet. Please take your medication and confirm in SmartDose.",
        extra: {sourceLogId: logId, reminderNumber: action.count},
      },
      pushNotification: {
        title: "SmartDose reminder",
        body: "Open SmartDose Alerts to review a reminder.",
      },
      dataExtras: {sourceLogId: logId, reminderNumber: String(action.count)},
    });
  }
  return totalDelivered;
}

export async function processMedicationSchedules(db: Firestore, messaging: Pick<Messaging, "sendEachForMulticast">,
  nowMs = Date.now()): Promise<number> {
  const activeSchedules = await db.collection("schedules")
    .where("isActive", "==", true)
    .limit(100)
    .get();
  const today = localDateParts(nowMs);
  const todayStartMs = localDayStartMillis(today.year, today.month, today.day);
  let totalDelivered = 0;

  for (const schedDoc of activeSchedules.docs) {
    const data = schedDoc.data();
    const patientUid = data.patientUid;
    const deviceId = data.deviceId;
    const scheduledTs = data.scheduledTime;
    if (typeof patientUid !== "string" || typeof deviceId !== "string" ||
        !(scheduledTs instanceof Timestamp) || !/^[A-Za-z0-9_.-]{1,128}$/.test(schedDoc.id)) {
      continue;
    }
    const start = localDateParts(scheduledTs.toMillis());
    const startDayMs = localDayStartMillis(start.year, start.month, start.day);
    if (todayStartMs < startDayMs) continue;

    const frequency = typeof data.frequency === "string" ? data.frequency.trim().toLowerCase() : "";
    const isDueToday = frequency === "daily" ? true :
      frequency === "weekly" ? today.weekday === start.weekday :
        frequency === "once" ? todayStartMs === startDayMs : false;
    if (!isDueToday) continue;

    const dueTodayMs = todayStartMs + (start.hour * 60 + start.minute) * 60_000;
    const ageMs = nowMs - dueTodayMs;
    if (ageMs < 0) continue;

    const inDueWindow = ageMs < SCHEDULE_DUE_WINDOW_MS;
    const inMissedWindow = ageMs >= SCHEDULE_MISSED_AFTER_MS && ageMs < SCHEDULE_MISSED_WINDOW_MS;
    if (!inDueWindow && !inMissedWindow) continue;

    const caregiverUids = await verifyDevicePatientBinding(db, patientUid, deviceId);
    if (!caregiverUids) continue;

    const stateId = `${schedDoc.id}_${today.dateKey}`;
    const stateRef = db.doc(`scheduleAlertStates/${stateId}`);
    const slotLabel = formatSlotLabel(data);
    const medName = typeof data.medicationName === "string" && data.medicationName.trim() ?
      data.medicationName.trim() : "Medication";
    const dosage = typeof data.dosage === "string" ? data.dosage.trim() : "";
    const timeLabel = formatLocalTime(dueTodayMs);
    const recipients = [...new Set([patientUid, ...caregiverUids])];

    if (inDueWindow) {
      const claimedDue = await db.runTransaction(async (tx) => {
        const snap = await tx.get(stateRef);
        if (snap.exists && snap.get("dueNotified") === true) return false;
        tx.set(stateRef, {
          scheduleId: schedDoc.id,
          patientUid,
          deviceId,
          dateKey: today.dateKey,
          dueNotified: true,
          dueNotifiedAt: FieldValue.serverTimestamp(),
        }, {merge: true});
        return true;
      });
      if (!claimedDue) continue;

      await queueCaregiverSms(db, {
        patientUid,
        deviceId,
        caregiverUids,
        smsDocPrefix: `sched_due_${stateId}`,
        sourceEventId: stateId,
        triggeredBy: "schedule_due",
        message: `SMARTDOSE ${deviceId}: Medication schedule due now (${timeLabel})${slotLabel ? ` at ${slotLabel}` : ""}.`,
      });
      totalDelivered += await deliverAlertToRecipients(db, messaging, {
        kind: "reminder",
        id: `sched_${stateId}`,
        patientUid,
        deviceId,
        recipients,
        inAppAlert: {
          title: `Medication time (${timeLabel})`,
          body: `It is time for ${medName}${dosage ? ` (${dosage})` : ""}${slotLabel ? ` in ${slotLabel}` : ""}.`,
          extra: {scheduleId: schedDoc.id, ...(slotLabel ? {compCode: slotLabel} : {})},
        },
        pushNotification: {
          title: slotLabel ? `Scheduled dose (${slotLabel})` : "Scheduled dose due",
          body: `It is ${timeLabel}. Open SmartDose Alerts to review.`,
        },
        dataExtras: {scheduleId: schedDoc.id, ...(slotLabel ? {compCode: slotLabel} : {})},
      });
      continue;
    }

    if (inMissedWindow) {
      const existingState = await stateRef.get();
      if (existingState.exists && existingState.get("missedNotified") === true) continue;

      const windowStart = Timestamp.fromMillis(dueTodayMs - 60 * 60_000);
      const windowEnd = Timestamp.fromMillis(dueTodayMs + 60 * 60_000);
      const logs = await db.collection("dispensingLogs")
        .where("patientUid", "==", patientUid)
        .where("deviceId", "==", deviceId)
        .where("timestamp", ">=", windowStart)
        .where("timestamp", "<=", windowEnd)
        .get();
      const targetMedLower = medName.toLowerCase();
      const hasMatchingLog = logs.docs.some((doc) => {
        const log = doc.data();
        if (log.eventTimeKnown === false) return false;
        const sameSchedule = log.scheduleId === schedDoc.id;
        const logMedLower = typeof log.medicationName === "string" ? log.medicationName.trim().toLowerCase() : "";
        return sameSchedule || (targetMedLower.length > 0 && logMedLower === targetMedLower);
      });
      if (hasMatchingLog) continue;

      const claimedMissed = await db.runTransaction(async (tx) => {
        const snap = await tx.get(stateRef);
        if (snap.exists && snap.get("missedNotified") === true) return false;
        tx.set(stateRef, {
          scheduleId: schedDoc.id,
          patientUid,
          deviceId,
          dateKey: today.dateKey,
          missedNotified: true,
          missedNotifiedAt: FieldValue.serverTimestamp(),
        }, {merge: true});
        return true;
      });
      if (!claimedMissed) continue;

      await markInboxDocRead(db, `reminder_sched_${stateId}`, recipients);
      await queueCaregiverSms(db, {
        patientUid,
        deviceId,
        caregiverUids,
        smsDocPrefix: `sched_missed_${stateId}`,
        sourceEventId: stateId,
        triggeredBy: "schedule_missed",
        message: `SMARTDOSE ${deviceId}: Scheduled dose (${timeLabel})${slotLabel ? ` at ${slotLabel}` : ""} was MISSED with no dispense recorded. Check the dispenser and patient.`,
      });
      totalDelivered += await deliverAlertToRecipients(db, messaging, {
        kind: "missed",
        id: `sched_${stateId}`,
        patientUid,
        deviceId,
        recipients,
        inAppAlert: {
          title: slotLabel ? `Missed scheduled dose (${slotLabel})` : "Missed scheduled dose",
          body: `${medName} scheduled for ${timeLabel} was not dispensed or confirmed within 30 minutes.`,
          extra: {scheduleId: schedDoc.id, ...(slotLabel ? {compCode: slotLabel} : {})},
        },
        pushNotification: {
          title: slotLabel ? `Missed dose (${slotLabel})` : "Missed scheduled dose",
          body: `The ${timeLabel} scheduled dose was missed. Open SmartDose Alerts to review.`,
        },
        dataExtras: {scheduleId: schedDoc.id, ...(slotLabel ? {compCode: slotLabel} : {})},
      });
    }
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
