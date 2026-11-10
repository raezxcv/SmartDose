# SmartDose ESP32 scheduler firmware

This public template is based on the v3.4.39 scheduler candidate. It contains no deployed device credentials. The candidate reduces schedule-query memory pressure with ArduinoJson 6; the cause of earlier missed schedules remains unconfirmed. It is not validated for medication use by these source files alone.

## Local configuration

1. Copy `SmartDoseDeviceConfig.h.example` to `SmartDoseDeviceConfig.h` in this directory and fill in the device-specific Wi-Fi and Firebase settings locally. Do not commit or share that private file.
2. If using the Raspberry Pi gateway, copy `SmartDoseGatewaySecrets.h.example` to `SmartDoseGatewaySecrets.h` and fill in the gateway address, TLS name, port, key, and CA locally. These values must match your provisioned gateway. Without this file the gateway defaults are empty.
3. Open `SmartDose_Pi_Scheduler.ino` from the complete folder in Arduino IDE. Install ESP32 board support, RTClib, LiquidCrystal I2C, ESP32Servo, and ArduinoJson. Use ArduinoJson 6.21.5 for the bounded adaptive schedule-query behavior; version 7 uses a single dynamically allocated attempt.

Before any upload or test, ensure no medication dose is due and the dispenser and tray have been checked. Keep **Erase All Flash Before Sketch Upload** disabled so existing device records are preserved. Test with a supervised non-medication test piece before considering use. Do not clear a pending or processing command or safety hold to make a test proceed.

The private `SmartDoseDeviceConfig.h` and `SmartDoseGatewaySecrets.h` files are ignored by Git. Do not paste their contents into issues or public messages.
