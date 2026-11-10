# SmartDose application and hardware workflow

> Historical reference only. Release names, firmware paths, and procedures below describe an older system. Follow [README.md](README.md) for the current public setup.

Release: app 1.2.2 (44014), ESP32 firmware 3.4.0, Raspberry Pi camera 1.2.1.
The Pi 1.2.1 package adds the retention worker described below.
The current ESP32 source is v3.4.6. It retains v3.4.3's calibrated extraction
wiggle, refill quantity menu and motion, and buzzer feedback, and adds read-only
servo PWM, commanded-motion and reset diagnostics for reported idle twitching.
The LCD now shows the reset reason for 12 seconds after startup for standalone
testing. Supplied v3.4.4 logs reported a brownout reset (reason 9); the physical
source of that voltage dip remains to be isolated. Restart investigation was
stopped at the user's request. v3.4.6 changes dispensing only, adding one bounded
second attempt when the LDR and interrupt latch have not confirmed a drop.
Firebase project: `smart-pill-dispenser-baa02`. The application has patient and
caregiver roles. Approved caregivers manage their linked patient's schedules,
inventory and device. Firebase's server Admin SDK is a backend library, not an
application administrator role.

## Existing wiring and camera

The current wiring and USB webcam are retained. The supplied blueprint's CSI
camera and conflicting GPIO 4 buzzer assignment do not describe this build.

| Component | Current ESP32 GPIO |
| --- | --- |
| Stepper STEP, DIR, ENABLE | 25, 5, 23 |
| Hall home sensor | 35 |
| Pill drop sensor | 34 |
| Servos | 13, 4 |
| I2C SDA, SCL | 21, 22 |
| Buttons B1, B2, B3, B4 | 26, 27, 14, 32 |
| SIM800L RX, TX | 16, 17 |

B3 is the physical SOS button. B4 confirms menu actions. The existing LCD,
motor calibration and servo angles remain. Physical refill now selects the
quantity added (1–100), homes and moves to the selected slot, saves that addition,
and returns home, matching the calibrated sketch's quantity-based refill.
There is no new buzzer or LED output on the servo pins.

## Scheduled dispensing

1. The patient or approved caregiver saves a patient/device-scoped schedule and
   medication inventory in the app. Firebase rules enforce those permissions.
2. While online, the ESP32 checks fresh schedule, medication, stock and revision
   data. Remote commands have priority over optional background work.
3. Immediately before acting, the hardware task checks the schedule's day and
   due window, identity, stock, safety hold and available event storage. It
   durably claims that schedule for the local day before moving the motor.
4. Each requested pill gets at most two calibrated stroke/wiggle attempts, with
   up to three seconds of sensor observation per attempt. After a first miss,
   a 400 ms pause and another sensor/latch check precede the second stroke.
   Monitoring stays active through the pause, so a late first detection cancels
   retry. After two misses, remaining pills stop and the automatic hold remains.
5. A completed, verified release is `dispensed`. Inventory and a stable event
   record synchronize to Firebase. Unknown network acknowledgments retry the
   record upload, not the motor movement.
6. The backend creates recipient-specific in-app notifications and submits
   push notifications subject to preferences. Preparation failures may retry;
   an ambiguous submission is recorded as unknown instead of blindly resent.
7. The patient may explicitly confirm intake in History. Only that patient can
   change `dispensed` to `taken`; this operation never commands the dispenser.
   Known older sensor-only `taken` records display as `dispensed` until confirmed.

A chute sensor or photo establishes release evidence, not ingestion. No face
recognition or medicine intake classification model is included.

## Failed release and SOS

After both attempts fail to confirm release, dispensing stops for inspection.
The operator inspects the mechanism and stock before confirming physical refill
to clear the hold. The user-requested second attempt is bounded: no third stroke
is issued, the gate remains closed until detection, and a late latched drop is
never cleared before retry. Each attempt retains the calibrated sensor-aware
wiggle. Sensor false negatives can cause an extra pill on retry; software-only
checks cannot prove physical dose accuracy. Validate with non-medication test
pieces before medication use.

Physical buttons, stepper/servo motion and sensor sampling run outside Firebase
and cellular networking tasks. Cached emergency contacts allow the SIM800L task
to handle SOS and failed-dose messages even while internet is unavailable.
Contacts and SMS preference must first synchronize online; the cache expires
after 24 hours. Up to four valid numbers are retained.

Submission intent is persisted before the modem job starts. Definite failures
retry at most three times per recipient with a 60-second backoff. A timeout
after SMS submission or a reset during submission records an unknown outcome;
it is not automatically resent. “Accepted by modem” is not handset delivery.
An SMS queue entry has a stable event/recipient identity, and the backend skips
events already handled by the local cellular engine.

## Remote manual dispensing

The app creates a validated RTDB command with lower-case `type: "dispense"`,
patient/device identity, expiry and medication/configuration version. The
registered ESP32 claims the command conditionally before enqueueing it for the
hardware task. The hardware task validates the request again immediately before
execution. Completion is acknowledged with the same command identity.

Timeout and unknown outcomes are visible. An unknown command is not recreated
or repeated automatically. Physical controls stay independent of cloud latency,
but app-to-device commands still require a working network. No fixed internet
latency or SMS delivery deadline is guaranteed.

## Device and caregiver linking

Hardware credentials and the dispenser identity must already be registered.
An unassigned ESP32 displays its six-digit code in System Info, alternating with
the IP address. The code rotates every ten minutes. Firmware uploads a salted
SHA-256 challenge, never the clear code.

The patient, or their approved caregiver, enters the dispenser serial and LCD
code in the app. `claimDispenserWithCode` checks authentication, patient scope,
code age, five-attempt limit, existing ownership and inventory. It creates ten
empty slots only when missing and synchronizes protected Firestore grants with
RTDB hardware authentication/access. It does not transfer another patient's
device. Retrying the same claim can finish a partial cross-database update.

The patient's My QR Code remains a separate patient-to-caregiver pairing flow;
it does not require a paired dispenser or the dispenser's LCD code.

## Internet loss and recovery

The ESP32 keeps a validated NVS cache of at most 50 supported schedules.
Daily, Weekly and Once schedules may run from RTC time for up to 24 hours after
the last successful cache sync. PRN schedules are not automatically executed.
Timezone is Asia/Manila (UTC+8). The start date, current day, a zero-to-four-minute
due window, medication identity, safety hold and ownership must all match.

A persisted per-day journal prevents repeating an online or offline schedule
after reboot. Invalid RTC/cache, failed journal writes, uncertain prior remote
work or an automatic hold stop scheduled movement. Missed windows are not
automatically caught up later. Offline edits and revocations reach the ESP32
only after reconnect; cached authorization is therefore limited to 24 hours.

The persistent event outbox has four slots: three medication/refill events and
one reserved SOS event. When medication event storage is full, another release
is refused until logs synchronize. This is bounded outage support, not an
unlimited offline dosing promise. Do not increase this limit without testing
NVS storage and recovery behavior.

Wi-Fi reconnect uses 5, 10, 20, 40 and 60-second backoff. Successful cloud work,
not Wi-Fi association alone, determines cloud reachability. A prolonged
15-minute outage can queue a cellular alert if valid cached contacts and SMS
preferences are available. Queued event uploads retain their original event
identity and time.

## USB webcam and event photos

The Raspberry Pi opens the existing USB webcam through OpenCV. Threaded MJPEG
video and snapshots travel directly over a token-protected HTTPS tunnel; Firebase
stores connection metadata rather than the video stream. The app follows its
patient's assigned dispenser, including `SD-0124`.

The Pi verifies the protected patient/device binding and publishes an independent
camera heartbeat every 15 seconds. A changed binding or a newer camera session
invalidates the old publisher. Streaming stops if the last successful binding
verification becomes 90 seconds old. With the supplied systemd service, an
unassigned Pi retries until the dispenser is paired.

For a recent dispense event, the Pi selects the buffered frame nearest the
original event time, within two seconds, and watermarks its actual capture time.
The buffer holds up to 60 seconds subject to a 16 MB cap. Old offline events do
not receive a misleading new photo. Upload retries reuse the selected frame.

Photos use private paths under
`dispense_captures/{patientUid}/{deviceId}/{logId}.jpg`. The server checks current
ownership before and after upload and updates only the photo evidence fields.
Storage rules allow the patient and current approved caregiver to read them;
client apps cannot forge capture uploads. There are no public photo URLs or
Firebase download tokens. Live Take Photo previews a current JPEG separately.

## Storage cleanup on Spark

The Pi 1.2.1 service checks actual Firestore storage usage every five minutes.
At 95% of the 1 GiB free storage limit, it can delete one oldest record for the
device's verified patient, provided it is at least one day old. A new measured
storage sample taken after the previous attempt is required for the next
deletion; the checkpoint survives a Pi restart. Missing metrics, a changed
binding, and old history with a Firebase photo reference stop that deletion.

A separate disk check targets one old image in the managed local folder when
the Pi disk reaches 95%. Current event-photo code still uses Firebase Storage;
it does not yet save photos in that folder. Local photo capture and in-app
viewing need further implementation for the Spark plan. Automatic cleanup runs
only while the updated Pi service is running with Firestore and Monitoring read
access. It cannot reset daily operation quotas or purge unsent ESP32 events.
Deleting history is permanent; the app may subsequently show an old scheduled
dose as unconfirmed when its matching history record is no longer available.

## Deployment and verification

Use `release/SmartDose-v1.2.2.apk`, the updated root `SmartDose.ino`, and
`release/SmartDose-RPi-camera-v1.2.1.zip`. The existing APK signing key is retained.
The firmware includes the local hardware credentials already configured in this
workspace; keep it private. No firmware flash or phone install is performed by
this release process.

The release test report records actual cloud deployment results, hashes and test
counts. Firestore/RTDB/Storage emulator tests and simulated ESP32 I/O do not
replace live hardware checks. After the Pi is available, verify its USB webcam,
private service credential, network, live video and event photo. After uploading
firmware, inspect homing, servo travel, sensor polarity/counting, RTC retention,
offline capacity and SIM800L behavior on the physical dispenser before use.

Cloud Functions and Cloud Storage require Firebase's Blaze plan. Enabling a paid
billing account requires the project owner's decision. See the
[Firebase Functions requirements](https://firebase.google.com/docs/functions/get-started)
and [Storage requirements](https://firebase.google.com/docs/storage/faqs-storage-changes-announced-sept-2024).
This release makes no ISO certification, clinical validation or guaranteed
zero-missed-dose claim.

To activate the prepared backend, the project owner must first enable Blaze in
[project usage settings](https://console.firebase.google.com/project/smart-pill-dispenser-baa02/usage/details)
and initialize the default bucket in
[Firebase Storage](https://console.firebase.google.com/project/smart-pill-dispenser-baa02/storage).
Keep the bucket private. Then run these commands from the workspace terminal:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/firebase.ps1 deploy --only storage --config firebase/firebase.json --non-interactive
powershell -NoProfile -ExecutionPolicy Bypass -File tools/firebase.ps1 deploy --only functions --config firebase/firebase.json --non-interactive
```

Confirm all three exported functions deploy, and grant the Storage rules service
agent permission for cross-service Firestore checks if the Firebase deployment
requests it. Verify a real authenticated PIN claim, notification receipt and
private photo after setup; emulator results alone do not prove those production
services are active.
