import {createHash} from "node:crypto";
import {FieldValue, Firestore, Timestamp} from "firebase-admin/firestore";
import {Messaging} from "firebase-admin/messaging";

export function dispenseAlert(status: unknown): {title: string; body: string} | null {
  switch (status) {
  case "dispensed":
    return {title: "Medication dispensed", body: "The dispenser recorded a pill release. This does not confirm medication was taken."};
  case "taken":
    return {title: "Medication event recorded", body: "Open the dose history to review this medication event."};
  case "partial":
    return {title: "Partial dispense", body: "Only part of the requested dose was confirmed. Inspect the dispenser before another attempt."};
  case "missed": case "failed":
    return {title: "Dispense needs attention", body: "The dose release was not confirmed. Inspect the tray and dispenser."};
  default:
    return null;
  }
}

export async function notifyDispense(db: Firestore, messaging: Pick<Messaging, "sendEachForMulticast">,
  id: string, event: Record<string, unknown>): Promise<number> {
  const kind = event.notificationType === "sos" ? "emergency" : "dispense";
  const alert = kind === "emergency" ? {title: "Emergency request recorded",
    body: "Open SmartDose to review the emergency request and check the patient."} : dispenseAlert(event.status);
  const patientUid = event.patientUid, deviceId = event.deviceId;
  if (!alert || typeof patientUid !== "string" || typeof deviceId !== "string" ||
      !/^[A-Za-z0-9_.-]{1,128}$/.test(id)) return 0;
  const [hardware, patient] = await Promise.all([
    db.doc(`hardwareAccess/${deviceId}`).get(), db.doc(`patientHardwareAccess/${patientUid}`).get(),
  ]);
  if (hardware.get("patientUid") !== patientUid || patient.get("deviceId") !== deviceId) return 0;
  if (kind === "dispense" && ["partial", "missed", "failed"].includes(String(event.status)) && event.offlineSmsHandled !== true) {
    const profile = await db.doc(`users/${patientUid}`).get();
    if (profile.get("preferences.smsToCaregiver") !== false) {
      const contacts = await db.collection("contacts").where("patientUid", "==", patientUid).limit(20).get();
      const approved: unknown = patient.get("caregiverUids");
      const caregiverUids = new Set(Array.isArray(approved) ? approved.filter((uid): uid is string => typeof uid === "string" && uid !== patientUid) : []);
      const queued = new Set<string>();
      for (const contact of contacts.docs) {
        const caregiverUid: unknown = contact.get("caregiverUid");
        if (typeof caregiverUid !== "string" || !caregiverUids.has(caregiverUid)) continue;
        const phone: unknown = contact.get("phone");
        if (typeof phone !== "string" || !/^\+?[0-9]{8,15}$/.test(phone) || queued.has(phone)) continue;
        queued.add(phone);
        const phoneId = createHash("sha256").update(phone).digest("hex").slice(0, 32);
        const reference = db.doc(`sms_queue/dispense_${id}_${phoneId}`);
        await db.runTransaction(async (tx) => {
          if ((await tx.get(reference)).exists) return;
          tx.create(reference, {patientUid, deviceId, to: phone, status: "pending",
            message: `SMARTDOSE ${deviceId}: Dose release was not fully confirmed. Inspect the tray and dispenser before another attempt.`,
            triggeredBy: "dispense_attention", sourceEventId: id, createdAt: FieldValue.serverTimestamp()});
        });
      }
    }
  }
  const caregivers: unknown = patient.get("caregiverUids");
  const recipients = [...new Set([patientUid, ...(Array.isArray(caregivers) ?
    caregivers.filter((uid): uid is string => typeof uid === "string" && !uid.includes("/")) : [])])];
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
        ...alert, type: kind, patientUid, deviceId, logId: id,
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
        notification: {title: "SmartDose update", body: "Open SmartDose Alerts to review an update."},
        data: {recipientUid: uid, patientUid, deviceId, logId: id, type: kind},
        android: {priority: "high", collapseKey: `${kind}_${id}`,
          notification: {tag: `${kind}_${id}`}},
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
