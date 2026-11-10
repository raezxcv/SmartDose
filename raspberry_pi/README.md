# Raspberry Pi camera for SmartDose 1.5.0

This package adds camera standby support. Standby requires matching app and
ESP32 firmware plus the tested Firestore rules; installing the Pi package alone
does not turn the dispenser off or enable remote wake. The Pi operating system,
Wi-Fi, camera control process, and separate Firebase gateway remain running.
The camera stops only after the ESP32 has confirmed standby; waking requires a
new camera frame before the Pi reports ready. Physical operation and power use
must be tested on the actual system.

## Update the existing `admin` Pi camera

This release combines the Pi's existing trained pill detector and EMEET USB
camera configuration with the SmartDose app camera bridge for `SD-0124`.
It uses the existing `/home/admin/smartpill/camera/venv` when present. The
service-account key stays on the Pi and is not included in the release ZIP.

Once the complete update has been reviewed and a supervised maintenance window
is available, copy `SmartDose-RPi-camera-v1.5.0.zip` to the Pi's Downloads
folder, then run the following only when no dispense is in progress or due.
The camera is unavailable during the service restart. Keep the existing
`service_account_key.json`, `.env`, and the separate Firebase gateway service.
Do not erase the ESP32's saved records when installing its matching firmware.

```bash
mkdir -p ~/smartdose-update
unzip -o ~/Downloads/SmartDose-RPi-camera-v1.5.0.zip -d ~/smartdose-update
sudo systemctl stop smartpill.service
cd /home/admin/smartpill/camera
cp -p camera_stream.py camera_stream.py.before-smartdose-update
cp ~/smartdose-update/raspberry_pi/{camera_stream.py,camera_standby.py,evidence_capture.py,retention.py,pill_detection.py,pill_detector.json,pill_detector.pt,person_capture.py,yolo11n.pt,start_stream.sh,requirements.txt} .
sudo install -m 644 ~/smartdose-update/raspberry_pi/boot/smartpill.service /etc/systemd/system/smartpill.service
sudo systemctl daemon-reload
sudo systemctl enable smartpill.service
sudo systemctl restart smartpill.service
systemctl status smartpill.service --no-pager
journalctl -u smartpill.service -n 60 --no-pager
```

The unit retains the EMEET `/dev/v4l/by-id/` camera path. An existing `.env`
can override that path; if necessary set `SMARTDOSE_CAMERA_DEVICE` there to the
same path shown in `boot/smartpill.service`. Keep the existing
`service_account_key.json` in the camera folder. Stop any other camera service
before starting this one so only one process uses the webcam and port 8080.
The first startup may install missing Python packages and take several minutes.

The camera stream includes the Pi's existing guided pill-detection overlay.
Its trained model is a prototype and can miss or misidentify objects; it does
not identify medicine or confirm that a dose was taken. Network connectivity,
Firebase binding, camera frames and recognition must be checked on the Pi.
The app's snapshot is a live preview. Automatic event photos still require
Firebase Storage, which is not configured on this project's free plan.

For person detection, the Pi runs the COCO-trained `yolo11n.pt` alongside the
existing pill model. If a person is visible within 10 seconds of a recent
recorded dispensing event, the Pi saves one local photo and creates a
"Person detected" alert for each currently linked caregiver. It also attempts
to send a push notification directly through Firebase Cloud Messaging; the
Pi and internet connection must be available. The model does not identify the
person or prove the medicine was taken. It can miss people and produce false
positives, particularly if the camera does not show the person. Delayed offline
events cannot receive a newly captured photo as if it were from the event.
Aim the USB camera so the person is visible, and keep the Pi clock and ESP32
RTC synchronized; a clock difference greater than the matching window can
prevent a capture. A scheduled dose needs a recorded dispensing event to trigger
this feature; a schedule entry by itself does not start a capture.
Install SmartDose 1.2.3 or newer to open a capture from caregiver Alerts.
Photos stay on the Pi in the managed `photos` directory. The existing cleanup
checks disk usage and removes eligible old photos at 95% full; it is not an
immediate guarantee against a full disk. The Pi must be online to view a photo.

## Other Pi setups

The default camera device is **SD-0124**, in Firebase project
**smart-pill-dispenser-baa02**. The app follows the patient's assigned dispenser.
The Pi previously used `SMARTDOSE_DEV_001`, so its video was published on a
different device record. This update publishes independent camera fields under
`devices/SD-0124` and supports a patient and approved caregiver watching together.

## Run when the Pi is available

1. Install `release/SmartDose-v1.2.3.apk` on the phone.
2. Back up the existing `camera_stream.py` and `start_stream.sh` on the Pi, then
   replace this folder's files, including `camera_standby.py`, `evidence_capture.py`, `retention.py` and
   `requirements.txt`. Stop the previous camera process/service
   so it does not keep publishing the old device ID or occupying the USB camera.
3. Keep the Pi's existing `service_account_key.json` beside `camera_stream.py`.
   It must belong to `smart-pill-dispenser-baa02`. If it is stored elsewhere,
   set `GOOGLE_APPLICATION_CREDENTIALS` to its absolute path in `.env`.
   No service account private key is included in this download or in the APK.
   If it is missing, the project owner can obtain a server service account key
   from Firebase Console > Project settings > Service accounts. Keep it on the Pi.
4. Connect the USB webcam. On Raspberry Pi OS, run in this folder:

   ```bash
   sudo apt update
   sudo apt install -y python3-opencv python3-venv
   cp .env.example .env
   chmod 600 .env service_account_key.json
   bash start_stream.sh
   ```

   For a different key location, run `chmod 600` on that key's path instead.
   The startup script creates a Python virtual environment, installs Firebase's
   server library, and installs cloudflared into the current user's local bin
   folder if needed. It uses OpenCV for the USB webcam, not Picamera2.
5. Sign in as the patient linked to SD-0124, or their approved caregiver, and
   open **Live Camera Feed**. The Pi publishes a heartbeat every 15 seconds.
   The app follows a changed tunnel address automatically. **Take Photo** now
   fetches and previews a real JPEG from the Pi; it does not save to the gallery
   or claim that medicine was taken.

The existing `devices/SD-0124.patientUid` must match protected
`hardwareAccess/SD-0124.patientUid`. The Pi checks both in a transaction; it never
creates a device, transfers ownership, or adds an application administrator role.

## Check a problem on the Pi

```bash
ls -l /dev/video*
curl --fail http://127.0.0.1:8080/health
```

Health returns `{"cameraOnline": true}` only while recent frames arrive. HTTP
503 means no fresh camera frame. If the webcam is not `/dev/video0`, change
`SMARTDOSE_CAMERA_DEVICE` in `.env`. The server reopens a disconnected webcam.
If the Pi has weak upload bandwidth, try width 640, height 480 and FPS 10.
Restart after changing `.env`.

If there is no heartbeat/address in the app, check the Pi terminal for a missing
key, a different Firebase project, an unassigned device, or an unavailable tunnel.
The app marks a camera offline after 90 seconds without a camera heartbeat,
independently of ESP32 status. Firestore only holds camera connection metadata;
video frames travel directly from the Pi through the tunnel to the app.

Stream and snapshot URLs contain a random access token. The server requires that
token and the URLs stay in the device record protected by the existing Firebase
rules. Do not post them publicly. A Pi restart creates a new token. A newer Pi
session supersedes the old one, and old cleanup cannot erase the new address.
Changing the patient binding stops the old publisher on its next heartbeat.
Streaming also stops after 90 seconds without a successful binding verification.
An unassigned or changed binding exits with failure so the supplied service can
retry after 15 seconds; a superseded camera session exits normally.

## Camera standby

The Pi can acknowledge a bound device's standby request while retaining its OS,
network, service and Firebase transport gateway. Standby releases the USB camera,
stops new inference work and invalidates buffered frames. A wake is acknowledged
only after the camera produces a fresh frame. A request remains unconfirmed if the
Pi is offline or an in-flight operation cannot finish. This mode does not remove
electrical power from the Pi and does not prove the ESP32 is in standby. Camera
and person-detection captures are unavailable while capture is suspended.

## Automatic event photos

`evidence_capture.py` watches this device's recent dispensing events. It selects
the buffered frame nearest the event time within two seconds, adds the actual
capture timestamp, and uploads a private JPEG to
`dispense_captures/{patientUid}/{deviceId}/{logId}.jpg`. It never attaches a new
frame to an old offline event. The bounded buffer retains up to 60 seconds or
16 MB; retries reuse the original selected frame. Capture failure does not stop
live video or change dispense outcomes.

This feature needs a configured Firebase Storage bucket, the deployed Storage
rules, and the `dispensingLogs` index on `deviceId` ascending / `createdAt`
descending. Set `SMARTDOSE_STORAGE_BUCKET` in `.env` if using a different bucket.
The Pi's server credential needs authorized Firestore and object upload access.
The app reads photos using the patient's or approved caregiver's Firebase
session. The upload does not make objects public or create download tokens.
Firebase Functions and Storage setup status is recorded in the release report.

## Automatic cleanup on the free Firebase plan

The camera service checks the default Firestore database's actual data and index
storage metric every five minutes. At 95% of 1 GiB it deletes one oldest history
record for this device's currently verified patient. A record must be at least
one day old. The service waits for a new storage measurement taken after the
previous attempt before deleting another, including after a restart. It never
deletes schedules, inventory, other patients' history, or the ESP32's unsent
events. If usage or ownership cannot be verified, history cleanup pauses.

The Pi service account needs Firestore access plus Google Cloud Monitoring read
access (for example, Monitoring Viewer), and the Cloud Monitoring API must be
available. The oldest-history Firestore composite index must be ready. Check
`journalctl --user -u smartdose-camera.service` for cleanup errors.

The separate Pi disk check can delete one old JPEG at a time from the managed
`photos/{patientUid}/{deviceId}` folder when the disk reaches 95%; it ignores
symlinks, other folders, and images under one day old. Current event photos are
still written to Firebase Storage, not this local folder. Firebase Storage is
unavailable on Spark, so automatic local capture and viewing still need to be
implemented. For safety, an old history record with a Firebase photo reference
is left intact rather than orphaning that photo. No existing photos are moved.

Deletes are permanent and remove that part of the patient's history. The app may
show an older scheduled dose as unconfirmed after its history record is removed.
The free plan also has daily read, write and delete quotas; deleting old records
does not reset those quotas. This worker runs only while the Pi service is on.

The automatic Cloudflare URL is temporary and restarts when its process exits.
For a stable deployment, configure a named HTTPS tunnel to port 8080 and put its
origin, for example `https://camera.example.com`, in `SMARTDOSE_PUBLIC_URL`.
Leave this setting empty for the automatic tunnel. No router port forwarding is
needed. Use HTTPS for phone access; plain HTTP is intended for local diagnostics.

## Optional start on boot

Run the startup script successfully once. If these files live at
`~/SmartDose/raspberry_pi`, copy `smartdose-camera.service` to
`~/.config/systemd/user/`, then:

```bash
systemctl --user daemon-reload
systemctl --user enable --now smartdose-camera.service
journalctl --user -u smartdose-camera.service -f
```

Edit the two paths in the unit if your folder is different. To run before login,
an authorized Pi operator can enable lingering with `sudo loginctl enable-linger
"$USER"`. Disable the older camera autostart entry first to avoid two processes.

## Tests and limits

`python -m unittest discover -s raspberry_pi/tests -v` tests HTTP concurrency,
fresh frames, token checks, publisher/session binding and tunnel recovery. Two
additional publisher tests use the real Firebase Python SDK when
`FIRESTORE_EMULATOR_HOST` is set; they target only `demo-smartdose-rules`.
An additional evidence integration test needs `STORAGE_EMULATOR_HOST` as well
and verifies actual OpenCV watermarking, Firestore watching and private upload.
The release workflow runs 37 Pi tests with both emulators enabled.

The Pi was unavailable during this update. Its physical webcam, credentials,
network and live phone video still need verification after copying these files.
This is a camera streaming/snapshot bridge; it contains no face recognition or
medicine intake detection model.

References: [Cloudflare tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/),
[Firebase server setup](https://firebase.google.com/docs/admin/setup),
[Python threaded HTTP server](https://docs.python.org/3/library/http.server.html#http.server.ThreadingHTTPServer).
