import {initializeApp} from "firebase-admin/app";
import {getFirestore} from "firebase-admin/firestore";
import {getDatabase} from "firebase-admin/database";
import {getMessaging} from "firebase-admin/messaging";
import {onDocumentCreated, onDocumentUpdated, onDocumentWritten} from "firebase-functions/v2/firestore";
import {HttpsError, onCall} from "firebase-functions/v2/https";
import {onSchedule} from "firebase-functions/v2/scheduler";
import {
  notifyDispense,
  notifyStockChange,
  processDoseReminders,
  processMedicationSchedules,
  syncDoseReminderOnUpdate,
} from "./notifications";
import {claimDispenser} from "./provisioning";

initializeApp();

export const dispenseNotifications = onDocumentCreated({document: "dispensingLogs/{logId}",
  region: "us-central1", retry: true, maxInstances: 2}, async (event) => {
  if (event.data) await notifyDispense(getFirestore(), getMessaging(), event.params.logId, event.data.data());
});

export const dispenseReminderSync = onDocumentUpdated({document: "dispensingLogs/{logId}",
  region: "us-central1", retry: true, maxInstances: 2}, async (event) => {
  if (event.data) {
    await syncDoseReminderOnUpdate(
      getFirestore(),
      event.params.logId,
      event.data.after.data(),
      getMessaging(),
      event.data.before.data(),
    );
  }
});

export const doseReminderScheduler = onSchedule({schedule: "every 1 minutes",
  region: "us-central1", maxInstances: 1}, async () => {
  const db = getFirestore();
  const messaging = getMessaging();
  await Promise.all([
    processDoseReminders(db, messaging),
    processMedicationSchedules(db, messaging),
  ]);
});

export const compartmentStockAlerts = onDocumentWritten({document: "compartments/{compartmentId}",
  region: "us-central1", retry: true, maxInstances: 2}, async (event) => {
  await notifyStockChange(
    getFirestore(),
    getMessaging(),
    event.params.compartmentId,
    event.data?.before.data(),
    event.data?.after.data(),
  );
});

export const claimDispenserWithCode = onCall({region: "us-central1", maxInstances: 2,
  timeoutSeconds: 30}, async (request) => {
  if (!request.auth) throw new HttpsError("unauthenticated", "Sign in before linking a dispenser.");
  return claimDispenser(getFirestore(), getDatabase(), request.auth.uid, request.data || {});
});

export const emergencyNotifications = onDocumentCreated({document: "emergencyRequests/{requestId}",
  region: "us-central1", retry: true, maxInstances: 2}, async (event) => {
  if (event.data) await notifyDispense(getFirestore(), getMessaging(), event.params.requestId,
    {...event.data.data(), notificationType: "sos"});
});
