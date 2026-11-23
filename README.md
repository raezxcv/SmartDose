# SmartDose

> Private project repository: it contains real device credentials, signing material, a Firebase service-account key, and camera images. Everyone granted repository access can access those files. Keep this repository private.

SmartDose combines an Android-first Flutter app, an ESP32-controlled pill dispenser, Firebase, and a Raspberry Pi camera. The app supports **patient** and **caregiver** accounts; there is no administrator application role.

The ESP32 controls the carousel, dispensing servos, Hall and pill sensors, LCD, physical buttons, and optional SMS modem. The app manages linked patients, medication inventory and schedules, dispenser status, and dispensing requests. Emergency dispensing lets an authorized user select a compartment. The Raspberry Pi runs the USB camera and an optional local HTTPS Firebase gateway used by the ESP32.

## Safety and current status

The SD-0124 hotspot prototype uses the [V5 calibrated ESP32 sketch and gateway header](release/SmartDose-ESP32-Calibrated-Release-V5.zip), the [SmartDose 1.2.12 schedule-review APK](release/SmartDose-v1.2.12-schedule-review.apk), and the [Pi camera package](release/SmartDose-RPi-camera-no-sleep.zip). V5 runs without Sleep Mode. The ESP32 handles physical buttons, motion and drop sensing. Remote requests use the Pi gateway and Firebase.

In supervised V5 tests, one C7 emergency test piece and one C9 scheduled test piece reached the tray. A C2 local attempt and some scheduled attempts failed to deliver the piece to the tray. Confirm delivery at the tray when testing with non-medication pieces.

### SD-0124 network settings

| Connection | Setting used on the Bulakti hotspot |
| --- | --- |
| ESP32 to Raspberry Pi | The V5 header sets `SMARTDOSE_PI_GATEWAY_IPV4` to `172.20.10.3`, port `8443`, TLS name `smartdose-gateway.local`. |
| Raspberry Pi gateway listener | The [gateway settings](raspberry_pi/gateway.env.example) bind to `172.20.10.3:8443`. The Pi service reads `/home/admin/.config/smartdose-gateway/gateway.env`. |
| ESP32 Wi-Fi address | The hotspot assigns it by DHCP. The last reported address was `172.20.10.2`. |
| Raspberry Pi remote administration | The enrolled Pi uses Tailscale address `100.121.32.63` for SSH from an authorized computer. |

After changing or restarting the hotspot, check the Pi's address with `ip -4 -br addr show wlan0`. If its address changes, update both the Pi listener and the ESP32 gateway header to match.

## Repository layout

| Path | Contents |
| --- | --- |
| `flutter_app/` | Patient and caregiver Flutter application. |
| `release/` | V5 firmware, Pi packages and the Android APK listed above. |
| [V5 Arduino sketch folder](firmware/SmartDose_Pi_CalibratedRelease/) | Source and provisioned gateway header included in the V5 ZIP. |
| `SmartDose_Pi_Scheduler_Fix/` | Earlier scheduler firmware and its private device configuration. |
| `firmware/SmartDose_Pi_Scheduler/` | Sanitized firmware template and local-configuration examples. |
| `raspberry_pi/` | USB camera, person detection, and local Firebase gateway sources. |
| `firebase/` | Firestore, Realtime Database and Storage rules, indexes, and optional functions. |
| `tools/` | Selected build, packaging and configuration helpers. |

## ESP32 setup

1. Extract the V5 ZIP. Open `SmartDose_Pi_CalibratedRelease.ino` in Arduino IDE with the included `SmartDoseGatewaySecrets.h` beside it.
2. Select **ESP32 Dev Module** and use the ESP32 board package 3.3.12 and ArduinoJson 6.21.5 used for the prototype. The [firmware setup guide](firmware/SmartDose_Pi_Scheduler/README.md) lists the hardware libraries.
3. Confirm the GPIO wiring and calibration against the actual dispenser. Upload only during a supervised maintenance window when no dose is due and the tray and dispenser have been checked. Leave **Erase All Flash Before Sketch Upload disabled** to preserve existing local records.

This private repository intentionally includes credentials and signing files at the owner's request. Do not publish the repository or copy these values into public messages. Separate Firebase configuration and device provisioning are required for each installation.

## Flutter app

Install Flutter and the Android development tools, then provide Firebase configuration for your own project locally. The repository includes private Android configuration and signing materials; local paths in the signing settings may need adjustment on another computer.

```sh
cd flutter_app
flutter pub get
flutter analyze
flutter test
```

An Android release requires the appropriate local signing configuration. The scripts and local build outputs are not a substitute for confirming the installed app's behavior with the dispenser.

## Raspberry Pi and Firebase

The Pi camera uses the existing USB webcam and runs a separate camera service. The optional local gateway and ESP32 need a suitable shared network, matching private gateway configuration, and a stable Pi address. Keep the gateway off the public internet; being connected to the same phone hotspot does not guarantee that its clients can communicate.

See [the Pi camera guide](raspberry_pi/README.md) and [gateway guide](raspberry_pi/GATEWAY.md) for component details. These guides include deployment-specific history and should be reviewed against the target device rather than executed blindly. Person detection reports a person, not the patient's identity, and does not prove a dose was taken.

Review and test the Firebase rules against the intended project before deploying them. Cloud services and storage are subject to the project's plan and quotas; local deletion does not guarantee that all Firebase usage stays within a free plan.

`SmartDose_Pi_Storage_Check/` is an unfinished diagnostic work area and must not be uploaded. `SMARTDOSE_WORKFLOW.md` describes an earlier system release and is retained as historical context; its old firmware, APK, and deployment references are not the current installation instructions.
