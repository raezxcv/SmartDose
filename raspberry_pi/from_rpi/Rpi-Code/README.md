# Pill detection

## Automatic startup on this device

The prepared `boot/smartpill.service` runs the camera and pill-detection server
as `admin` at boot, waits for the network startup target, and restarts the
process after an exit. Desktop login is not required for this service.
It selects this device's EMEET camera by its persistent USB ID so changes to
`/dev/video0` numbering after reconnecting do not prevent startup. Set
`SMARTDOSE_CAMERA_DEVICE` to select another camera (default: `/dev/video0`
when running manually).
The existing server also starts its public Cloudflare tunnel and updates
Firestore with the stream URL. Enable it only when that public stream is wanted.

Install and activate it on the Raspberry Pi with:

```sh
sudo bash /home/admin/smartpill/camera/boot/install.sh
systemctl is-enabled smartpill.service
systemctl status smartpill.service
journalctl -u smartpill.service -n 50 --no-pager
```

To open a dashboard after the existing automatic desktop login, save
`boot/dashboard.json` containing `{"url": "https://your-dashboard.example"}`,
then run the installer again. This installs
`~/.config/autostart/smartpill-dashboard.desktop`. The launcher waits up to
two minutes for the local camera server, then opens the configured URL in
Chromium fullscreen (or Firefox if Chromium is unavailable). Internet access
is needed for a remote dashboard and the public camera connection.

To disable automatic startup:

```sh
sudo systemctl disable --now smartpill.service
rm -f /home/admin/.config/autostart/smartpill-dashboard.desktop
```

Do not run a second copy of `camera_stream.py` while this service is active:
both copies would compete for the camera and HTTP port 8080.

A prototype trained on your own camera and clean-phone photos is now active as
`pill_detector.pt`. It searches inside a blue center guide: hold a pill fully
inside that box, keep it sharp, and pause while detection updates. Fresh checks
detected one pill in each of five held-pill photos and returned zero boxes in
each of five empty-hand photos. These are closely spaced photos from one user,
room, and lighting setup, not a general accuracy estimate. Earlier guided
validation still missed two of seven pills.
See `evaluations/hand_pills_round2_report.json` for the training and test results.
It does not identify the medication or verify that a dose was taken.

`pill_detector.json` stores the tested settings: confidence `0.35`, input size
`384`, overlap suppression `0.45`, and guided detection enabled. Environment
variables override these saved settings.

The live stream now draws boxes and a count. The default `auto` mode prefers
trained YOLO pill weights. Without weights, OpenCV marks **pill candidates** by
shape against a plain contrasting surface. Candidates can include other round
or oval objects; this mode does not confirm pills or identify medication/dosage.

From this directory, run the existing camera service:

```sh
./venv/bin/python camera_stream.py
```

Open `http://<device-ip>:8080/stream` or the existing public stream URL. For the
basic shape fallback, place
pills separately on a flat, plain surface with a contrasting color, fully inside
the image, in even lighting. Hands, patterned surfaces, shadows, touching pills,
and colors similar to the surface can prevent detection or produce false
results.

`GET /detections` returns `mode`, `status`, `count`, `detections`, `updated_at`
(Unix seconds), and `stale`. Each detection contains `box` (`[x1,y1,x2,y2]` in
original capture pixels before resizing), `label`, and `confidence`.
In guided mode, `region` contains the search rectangle in original capture
pixels; objects outside that rectangle are not searched. Shape candidates
have null confidence. Check `stale` before using a count: it is true before the
first inference or when fresh camera results stop. The count describes visible
objects, not whether medicine was taken.

Set `SMARTDOSE_DETECTION_MODE` before starting:

- `auto` (default): prefer YOLO, fall back to candidates at startup.
- `contour`: basic shape detector; no PyTorch required.
- `yolo`: require trained weights; show unavailable status if loading fails.
- `off`: disable detection.

## Trained model

Install dependencies with `pip install -r requirements.txt`. Place trained
weights at `camera/pill_detector.pt` or set `SMARTDOSE_YOLO_MODEL` to another
path. The local prototype is already installed there. Generic YOLO weights do not detect pills. Use
weights trained on your pills with a class named `pill`, `tablet`, or `capsule`
(plurals also work). Only those classes appear in results. Inference errors
clear previous boxes and display an error without switching detection methods.

`SMARTDOSE_YOLO_CONFIDENCE` sets the model threshold (default `0.35`).
`SMARTDOSE_YOLO_IMGSZ` sets the model input size (default `640`); use `384`
for the initial model trained on this Pi to reduce CPU inference cost.
`SMARTDOSE_YOLO_IOU` controls suppression of overlapping predictions (default
`0.45`) so one pill is less likely to produce duplicate boxes.
`SMARTDOSE_YOLO_GUIDED=true` restricts inference to the center guide; `false`
searches the full frame. Guided mode is the tested live setup.
The listed defaults apply when there is no saved `pill_detector.json`.
`SMARTDOSE_YOLO_INTERVAL` controls inference in both modes (default `0.5`
seconds).

## Stream latency

Detection uses the full capture resolution. The remote stream defaults to
480x270 at 10 FPS with JPEG quality 50. Tune with:

- `SMARTDOSE_STREAM_WIDTH` (default `480`)
- `SMARTDOSE_STREAM_HEIGHT` (default `270`)
- `SMARTDOSE_STREAM_FPS` (default `10`)
- `SMARTDOSE_JPEG_QUALITY` (default `50`)

Lower these settings if remote viewers fall behind. Higher settings improve
detail but need more upload bandwidth.

Pill inference runs on a separate shared worker. It keeps one pending camera
frame, replacing it with the newest frame while inference is busy. Capture,
JPEG encoding, and delivery continue while detection runs. Detection results
update separately; stale overlays disappear rather than staying on the video.
Capture and pill inference still use the original camera resolution.

All viewers receive the same encoded JPEG packet. Slow viewers skip frames;
the server limits each socket's send buffer and disconnects a reader that
stalls a write longer than `SMARTDOSE_CLIENT_TIMEOUT` (default 5 seconds).
Reconnect a stalled viewer to resume. Each remote viewer still uses its own
share of upload bandwidth; lower the stream settings if the connection saturates.

`GET /health` includes recent published FPS, viewer count, JPEG bytes, frame age,
and detection-worker counters. Multipart frames include `X-Frame-Sequence` and
`X-Captured-At` headers to measure skipped frames and delivery age. Cloudflare's
log output is continuously drained so its pipe cannot fill after startup.

To measure four viewers, including one intentionally slow reader:

```sh
./venv/bin/python benchmark_stream.py --clients 4 --slow-clients 1 --seconds 8
```

Use `--url https://<public-host>/stream` to test the tunnel as well. These are
server-side measurements, not measurements of browser rendering delay.

## Verify without a camera

```sh
./venv/bin/python -m unittest -v test_streaming test_pill_detection test_training_capture
```

Checks cover synthetic scenes, object removal, missing weights, inference
errors, stale results, and the local HTTP endpoint. They do not measure real
pill recognition accuracy. Test with the actual camera before relying on it.

## Train the pill detector

The reviewed photos from your camera session are recorded in
`captures/pill/20261017T082918Z_47365a58/review.json`. The initial prepared dataset
is `datasets/user_pills/data.yaml`: 67 training images, 11 validation images,
and two earlier capture images held out for testing. Fifteen session images
were excluded because of blur, obstruction, or clipping. Extra frames between
the training and validation segments were reserved to reduce overlap. All
images are of the same person, pill, and room, so evaluation is preliminary.

This device now has CPU-only PyTorch and Ultralytics in its virtual environment.
The corrective dataset `datasets/user_pills_corrective` adds 21 background crops
from training photos, with no pill overlapping those crops. A 3-epoch corrective
run produced `runs/detect/user_pills_corrective_v2/weights/best.pt`, the installed
prototype. The fresh test frames were kept out of training.
For future CPU installations, install PyTorch first from its CPU wheel index:

```sh
./venv/bin/python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
./venv/bin/python -m pip install -r requirements.txt
```

`train_pills.py` accepts `--freeze`, `--patience`, and `--cpu-threads` to tune CPU
training. `evaluate_pills.py` checks labeled photos at the live confidence
threshold and saves predictions plus a JSON report. Use a new output folder
for each evaluation; existing output folders are not overwritten.

To detect a pill held in a hand, collect photos of pills held between fingers
and resting on palms. Include different pills, hands, distances, backgrounds,
and lighting, plus empty hands as negative examples. Label only the pill's box
as `pill`, not the hand. The basic shape detector is unsuitable for hands; this
requires trained weights.

With the camera server running, save one unannotated photo:

```sh
./venv/bin/python training_capture.py
```

Or collect a short session while changing the pill's position:

```sh
./venv/bin/python training_capture.py --count 30 --interval 3
```

Images are saved under `camera/captures/pill/<session>/`. To collect empty hands
or scenes without pills, use `--label empty_scene`. The `/snapshot.jpg` endpoint
provides full-resolution photos without detection overlays and rejects frames
older than two seconds. Capture sessions are not annotated datasets: draw pill
boxes before training. Keep different capture sessions for training and
validation, and check results on an additional unseen session.

Collect your own varied photos of pills at different
angles, distances, backgrounds, and lighting. Include some images with no pills
as negative examples. Avoid putting near-identical frames in both the training
and validation splits.

Annotate pill bounding boxes with a tool such as CVAT or Roboflow and export in
YOLO detection format. Use one class named `pill` for this model. Each image
needs a matching `.txt` label file; empty label files are valid for negative
images. The dataset layout should be:

```text
pill-dataset/
	data.yaml
	images/
		train/
		val/
	labels/
		train/
		val/
```

Create `pill-dataset/data.yaml` with your dataset's absolute path:

```yaml
path: /absolute/path/to/pill-dataset
train: images/train
val: images/val
names:
  0: pill
```

Train on a workstation or cloud machine with PyTorch/Ultralytics installed.
From this directory, run:

```sh
pip install ultralytics
python train_pills.py --data /absolute/path/to/pill-dataset/data.yaml --epochs 100
```

The script prints the resulting `best.pt` path. Copy that file to
`camera/pill_detector.pt` on the Pi and restart the camera service. The live
model will detect the generic `pill` class; it will not identify the medication
or dosage.

## Your clean-pill photos

Your 405 original phone photos are in `datasets/clean_pills/` (renamed from
`clean_piils`). Originals are preserved. The reviewed single-class pill boxes
are in `datasets/clean_pills_review/manual_review.json`; automatic proposals
alone are not approved labels.

`datasets/clean_pills_training/` contains 432 training images (344 new photos
plus 88 earlier hand-held/background examples), 42 validation photos, and 19
test photos. Its `data.yaml` is ready for YOLO detection training. Exported
photos are reduced to a quarter of the original width and height. All labels
were checked for valid bounds. Exact image duplicates and 15-second capture
groups do not cross splits. Nearby shots can still look very similar, so these
splits cannot establish accuracy on new hands, rooms, or cameras.

To prepare another plain-background collection, run `prepare_clean_pills.py
propose --source <folder> --output <new-review-folder>`, visually review and
correct every box in its `review.json`, mark accepted records with
`"status": "accepted"` and set `"review_complete": true`, then run
`prepare_clean_pills.py export --review <review.json> --output <new-dataset>`.
White tablets and cast shadows need particular attention. Export also retains
the existing `user_pills_corrective` training examples when that folder exists.

The initial clean-pill fine-tuning run uses:

```sh
./venv/bin/python train_pills.py --data datasets/clean_pills_training/data.yaml \
  --model pill_detector.pt --epochs 5 --imgsz 384 --batch 8 --workers 0 \
  --device cpu --freeze 23 --cpu-threads 2 --optimizer AdamW --lr0 0.001 \
  --mosaic 0 --warmup-epochs 0 --name clean_pills_v1
```

The candidate weights are written under `runs/detect/clean_pills_v1/weights/`.
Training does not replace the live camera model. Compare held-out clean-pill
and hand-held tests before installing a candidate.

This five-epoch run completed. Its best weights are also saved as
`pill_detector_clean_pills.pt`. At confidence 0.6 and image size 384, it detected
17 of 19 held-out clean-photo pills with no false detections; the earlier model
detected 1 of 19 and produced one false detection. These are similar phone
photos, not a measure of general camera accuracy.

The candidate regressed on hand-held camera checks: guided validation detected
1 of 7 pills with three false detections, versus 4 of 7 with one false detection
for the earlier model. It also missed the reserved guided held-pill photo that
the earlier model detects. That clean-only candidate was not activated. The
hand-held training round below produced the current live model. Full results
and model hashes for the clean-only experiment are in
`evaluations/clean_pills_training_report.json`; the clean test contact sheet is
`evaluations/clean_pills_v1_clean_test/contact_sheet.jpg`.

## Hand-held capture collection

The next collection is indexed by `datasets/hand_pills_round2/sessions.json`:
89 reviewed pill photos and 32 no-pill photos from five new camera sessions.
Another 29 unclear photos are excluded but preserved. Some accepted pink-pill
views are soft; their review records include this limitation. Each session has
a `review.json`, full-frame labels, and matching images/labels under `guided/`.
Guided crops and their full frames are the same capture, not independent data.

`prepare_hand_round2.py --output <new-folder>` builds a training dataset from
this collection. `datasets/hand_pills_round2_training/` contains 248 training
images: 121 new guided views, 42 new full views, 61 earlier guided examples,
and 24 earlier clean-phone images retained to reduce forgetting. There are 50
validation images and 19 reserved clean-phone test images. Every new capture
session stays entirely in training. Existing validation images remain reserved;
nearby older photos can still look similar across their original splits.

The guide-focused fine-tuning command is:

```sh
./venv/bin/python train_pills.py --data datasets/hand_pills_round2_training/data.yaml \
  --model pill_detector_clean_pills.pt --epochs 3 --imgsz 384 --batch 8 \
  --workers 0 --device cpu --freeze 23 --cpu-threads 2 --optimizer AdamW \
  --lr0 0.0005 --mosaic 0 --warmup-epochs 0 --name hand_pills_round2_v1
```

Run status and comparisons are recorded in
`evaluations/hand_pills_round2_report.json`. Training never replaces the live
model automatically. Use a fresh held-pill session and a fresh empty-hand
session to check a candidate before activating it; performance on the new
training photos is only a sanity check.

This run completed three epochs. The candidate is `pill_detector_hand_round2.pt`
with proposed settings in `pill_detector_hand_round2.json` (confidence 0.35,
image size 384, overlap suppression 0.45, guided mode). Confidence was selected
on just seven earlier positive guide-validation photos and one negative photo:
5 of 7 pills detected with no false detections, versus 4 of 7 with one false
detection under the existing live model/settings (confidence 0.6). This small
validation set is not a general accuracy estimate.

At the selected confidence the candidate detected 19 of 19 clean test pills,
the held pill in the reserved camera pair, and one of the two earlier camera
test pills. Those checks produced no false detections. It also produced no
detections on the 32 newly collected training background photos; this is a
training sanity check, not evidence from unseen empty hands. The candidate
subsequently passed fresh tests: one pill detected in all five held-pill photos,
and no detections in all five empty-hand photos. Both fresh sessions are kept
under `evaluations/hand_round2_fresh_live/` and excluded from training. The model
and selected settings are now installed as `pill_detector.pt` and
`pill_detector.json`, and the camera service was restarted and checked locally
and through its public connection at about 10 FPS. Previous weights and settings
are preserved in `model_backups/before_hand_round2_20261017T115426Z/`.
See `evaluations/hand_round2_activation.json` and
`evaluations/hand_round2_live_verification.json` for activation details.
