import http from "node:http";
import {applicationDefault, cert, deleteApp, getApps, initializeApp, ServiceAccount} from "firebase-admin/app";
import {DocumentData, Firestore, getFirestore, Timestamp} from "firebase-admin/firestore";
import {getMessaging, Messaging} from "firebase-admin/messaging";
import {
  notifyDispense,
  notifyStockChange,
  processDoseReminders,
  processMedicationSchedules,
  syncDoseReminderOnUpdate,
} from "./notifications";

export interface WorkerOptions {
  db: Firestore;
  messaging: Pick<Messaging, "sendEachForMulticast">;
  port?: number;
  reminderPollMs?: number;
  lookbackMs?: number;
  onError?: (context: string, error: unknown) => void;
}

export interface NotificationWorkerHandle {
  port: number;
  runRemindersOnce: () => Promise<number>;
  close: () => Promise<void>;
}

function resolveCredential(): ReturnType<typeof cert> | ReturnType<typeof applicationDefault> {
  const rawJson = process.env.FIREBASE_SERVICE_ACCOUNT_JSON?.trim();
  const base64Json = process.env.FIREBASE_SERVICE_ACCOUNT_BASE64?.trim();
  const decoded = rawJson || (base64Json ? Buffer.from(base64Json, "base64").toString("utf8") : "");
  if (decoded) {
    const parsed = JSON.parse(decoded) as ServiceAccount;
    return cert(parsed);
  }
  return applicationDefault();
}

function docEventMillis(data: DocumentData): number | null {
  for (const key of ["requestedAt", "createdAt", "timestamp"]) {
    const value = data[key];
    if (value instanceof Timestamp) return value.toMillis();
  }
  return null;
}

export async function startNotificationWorker(options: WorkerOptions): Promise<NotificationWorkerHandle> {
  const {
    db,
    messaging,
    port = Number(process.env.PORT || 8080),
    reminderPollMs = 60_000,
    lookbackMs = 5 * 60_000,
    onError = (ctx, err) => console.error(`[worker:${ctx}]`, err instanceof Error ? err.message : err),
  } = options;

  const startedAtMs = Date.now();
  const bootCutoff = Timestamp.fromMillis(startedAtMs - lookbackMs);
  let lastReminderCheckAt: string | null = null;
  let reminderInFlight = false;
  let emergencyInitialized = false;
  let compartmentsInitialized = false;
  const compartmentCache = new Map<string, DocumentData>();
  const pendingTasks = new Set<Promise<unknown>>();

  const track = (context: string, task: Promise<unknown>): void => {
    const wrapped = task.catch((err) => onError(context, err)).finally(() => pendingTasks.delete(wrapped));
    pendingTasks.add(wrapped);
  };

  const unsubDispense = db.collection("dispensingLogs")
    .where("createdAt", ">=", bootCutoff)
    .onSnapshot((snapshot) => {
      for (const change of snapshot.docChanges()) {
        if (change.type === "added") {
          track("dispense", notifyDispense(db, messaging, change.doc.id, change.doc.data()));
        } else if (change.type === "modified") {
          track("dispenseUpdate", syncDoseReminderOnUpdate(db, change.doc.id, change.doc.data(), messaging));
        }
      }
    }, (err) => onError("dispensingLogsSnapshot", err));

  // Catch patient "taken" confirmations even on doses dispensed before worker boot.
  const unsubConfirmations = db.collection("dispensingLogs")
    .where("patientConfirmedAt", ">=", bootCutoff)
    .onSnapshot((snapshot) => {
      for (const change of snapshot.docChanges()) {
        if (change.type === "added" || change.type === "modified") {
          track("dispenseConfirm", syncDoseReminderOnUpdate(db, change.doc.id, change.doc.data(), messaging));
        }
      }
    }, (err) => onError("dispenseConfirmSnapshot", err));

  const unsubEmergency = db.collection("emergencyRequests")
    .onSnapshot((snapshot) => {
      const initial = !emergencyInitialized;
      emergencyInitialized = true;
      for (const change of snapshot.docChanges()) {
        if (change.type !== "added") continue;
        const data = change.doc.data();
        if (initial) {
          const tsMs = docEventMillis(data);
          if (tsMs === null || tsMs < startedAtMs - lookbackMs) continue;
        }
        track("emergency", notifyDispense(db, messaging, change.doc.id, {
          ...data,
          notificationType: "sos",
        }));
      }
    }, (err) => onError("emergencySnapshot", err));

  const unsubCompartments = db.collection("compartments")
    .onSnapshot((snapshot) => {
      if (!compartmentsInitialized) {
        compartmentsInitialized = true;
        for (const doc of snapshot.docs) {
          compartmentCache.set(doc.id, doc.data());
        }
        return;
      }
      for (const change of snapshot.docChanges()) {
        const id = change.doc.id;
        if (change.type === "removed") {
          compartmentCache.delete(id);
          continue;
        }
        const after = change.doc.data();
        const before = change.type === "modified" ? compartmentCache.get(id) : undefined;
        compartmentCache.set(id, after);
        track("stock", notifyStockChange(db, messaging, id, before, after));
      }
    }, (err) => onError("compartmentsSnapshot", err));

  const runRemindersOnce = async (): Promise<number> => {
    if (reminderInFlight) return 0;
    reminderInFlight = true;
    try {
      const [reminderCount, scheduleCount] = await Promise.all([
        processDoseReminders(db, messaging),
        processMedicationSchedules(db, messaging),
      ]);
      lastReminderCheckAt = new Date().toISOString();
      return reminderCount + scheduleCount;
    } catch (err) {
      onError("reminders", err);
      return 0;
    } finally {
      reminderInFlight = false;
    }
  };

  const timer = setInterval(() => {
    void runRemindersOnce();
  }, reminderPollMs);
  timer.unref?.();

  const server = http.createServer((req, res) => {
    if (req.url === "/" || req.url === "/health") {
      res.writeHead(200, {"Content-Type": "application/json"});
      res.end(JSON.stringify({
        ok: true,
        service: "smartdose-notification-worker",
        uptimeSec: Math.floor((Date.now() - startedAtMs) / 1000),
        lastReminderCheckAt,
      }));
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "0.0.0.0", () => {
      server.off("error", reject);
      resolve();
    });
  });

  const address = server.address();
  const boundPort = typeof address === "object" && address ? address.port : port;
  void runRemindersOnce();

  return {
    port: boundPort,
    runRemindersOnce,
    close: async () => {
      clearInterval(timer);
      unsubDispense();
      unsubConfirmations();
      unsubEmergency();
      unsubCompartments();
      await Promise.allSettled([...pendingTasks]);
      await new Promise<void>((resolve) => server.close(() => resolve()));
    },
  };
}

async function main(): Promise<void> {
  const projectId = process.env.FIREBASE_PROJECT_ID || process.env.GCLOUD_PROJECT || "smart-pill-dispenser-baa02";
  const app = getApps().length ? getApps()[0] : initializeApp({
    projectId,
    ...(process.env.FIRESTORE_EMULATOR_HOST ? {} : {credential: resolveCredential()}),
  });
  const handle = await startNotificationWorker({
    db: getFirestore(app),
    messaging: getMessaging(app),
  });
  console.log(`SmartDose notification worker listening on :${handle.port} (project: ${projectId})`);

  const shutdown = async () => {
    await handle.close();
    await deleteApp(app);
    process.exit(0);
  };
  process.on("SIGINT", () => void shutdown());
  process.on("SIGTERM", () => void shutdown());
}

if (require.main === module) {
  main().catch((err) => {
    console.error("Worker startup failed:", err instanceof Error ? err.message : err);
    process.exit(1);
  });
}
