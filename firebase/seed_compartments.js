// =============================================================================
//  SmartDose — Seed Compartments via Firebase REST API
//  Uses the Firebase CLI token already authenticated on this machine.
//  No service account needed.
//
//  Usage (from SmartDose/ root):
//    node firebase/seed_compartments.js
// =============================================================================

const https = require("https");
const { execSync } = require("child_process");

const PROJECT_ID = "smart-pill-dispenser-baa02";

// ── Pill data — matches pillNames[] in SmartDose.ino ─────────────────────────
const compartments = [
  { slot: 1,  name: "Losartan",           dosage: "1 tablet" },
  { slot: 2,  name: "Centrum",            dosage: "1 tablet" },
  { slot: 3,  name: "Atorvastatin 20mg",  dosage: "1 tablet" },
  { slot: 4,  name: "Metformin 500mg",    dosage: "1 tablet" },
  { slot: 5,  name: "Simvastatin 40mg",   dosage: "1 tablet" },
  { slot: 6,  name: "Carvedilol 6.25",    dosage: "1 tablet" },
  { slot: 7,  name: "Amlodipine Bes.",    dosage: "1 tablet" },
  { slot: 8,  name: "Vitamin B",          dosage: "1 tablet" },
  { slot: 9,  name: "Clopidogrel Bis.",   dosage: "1 tablet" },
  { slot: 10, name: "Vitamin D",          dosage: "1 tablet" },
];

// ── Get access token from Firebase CLI ───────────────────────────────────────
function getToken() {
  try {
    const token = execSync(
      "firebase --project smart-pill-dispenser-baa02 apps:list --json 2>nul || " +
      "npx --yes firebase-tools print-access-token 2>nul || " +
      "firebase --non-interactive --project smart-pill-dispenser-baa02 login:ci 2>nul",
      { stdio: ["pipe", "pipe", "pipe"] }
    );
    return token.toString().trim();
  } catch (_) {
    return null;
  }
}

// ── Build Firestore REST document body ───────────────────────────────────────
function makeDoc(c) {
  return JSON.stringify({
    fields: {
      compartmentNumber: { integerValue: c.slot },
      comp:              { stringValue: `C${c.slot}` },
      medicationName:    { stringValue: c.name },
      dosage:            { stringValue: c.dosage },
      stockCount:        { integerValue: 15 },
      maxCapacity:       { integerValue: 20 },
      deviceId:          { stringValue: "SMARTDOSE_DEV_001" },
      patientUid:        { stringValue: "" },
      patientName:       { stringValue: "Unassigned" },
      scheduleTime:      { stringValue: "--:--" },
      frequency:         { stringValue: "Daily" },
      isActive:          { booleanValue: true },
    },
  });
}

// ── PATCH a single Firestore document ────────────────────────────────────────
function patchDoc(token, docId, body) {
  return new Promise((resolve, reject) => {
    const path =
      `/v1/projects/${PROJECT_ID}/databases/(default)/documents/compartments/${docId}`;
    const options = {
      hostname: "firestore.googleapis.com",
      path,
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${token}`,
        "Content-Length": Buffer.byteLength(body),
      },
    };
    const req = https.request(options, (res) => {
      let data = "";
      res.on("data", (chunk) => (data += chunk));
      res.on("end", () =>
        res.statusCode >= 200 && res.statusCode < 300
          ? resolve(res.statusCode)
          : reject(new Error(`HTTP ${res.statusCode}: ${data}`))
      );
    });
    req.on("error", reject);
    req.write(body);
    req.end();
  });
}

// ── Main ─────────────────────────────────────────────────────────────────────
async function seed() {
  console.log("\n🔑  Getting Firebase access token via CLI...");

  let token;
  try {
    // firebase-tools stores a token; print-access-token works when logged in
    token = execSync("firebase --non-interactive login:list 2>&1 || echo none", {
      stdio: ["pipe", "pipe", "pipe"],
    })
      .toString()
      .trim();
  } catch (_) {}

  // Simpler: use gcloud if available
  try {
    token = execSync("gcloud auth print-access-token 2>nul", {
      stdio: ["pipe", "pipe", "pipe"],
    })
      .toString()
      .trim();
    console.log("   ✔  Using gcloud credentials");
  } catch (_) {
    token = null;
  }

  if (!token || token.includes("\n") || token.length < 20) {
    // Fallback: try firebase-tools built-in token
    try {
      const ftPath = require.resolve("firebase-tools/lib/auth", {
        paths: [
          require("path").join(__dirname, "functions", "node_modules"),
          require("path").join(__dirname, "..", "node_modules"),
        ],
      });
      const { getAccessToken } = require(ftPath);
      token = await getAccessToken({});
    } catch (_) {}
  }

  if (!token || token.length < 20) {
    console.error(`
❌  Could not obtain an access token automatically.

    Please run this one-time command to get a token, then paste it below:
      firebase --project smart-pill-dispenser-baa02 experiments:enable webframeworks 2>nul
      OR
      gcloud auth print-access-token

    Then set it in the script:  const MANUAL_TOKEN = "ya29.xxx...";
    `);
    process.exit(1);
  }

  console.log("   ✔  Token obtained\n");
  console.log("🌱  Seeding compartments...\n");

  for (const c of compartments) {
    const docId = `comp_${c.slot}`;
    try {
      await patchDoc(token, docId, makeDoc(c));
      console.log(`  ✅  comp_${c.slot}  →  ${c.name}`);
    } catch (e) {
      console.error(`  ❌  comp_${c.slot} failed: ${e.message}`);
    }
  }

  console.log("\n🎉  Done! Open Firebase Console → Firestore → compartments to verify.\n");
}

seed();
