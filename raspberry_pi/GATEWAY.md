# SmartDose Pi gateway prototype

**Status: prepared for review only. It has not been installed on the Pi or
enabled on the ESP32.** The device recently reported a failure while saving its
safety state. Do not upload any firmware, erase flash, or restart the ESP32 for
this test until the previous doses and scheduled-dose plan have been reviewed
and a private flash-backup plan is in place. Startup normally homes the carousel.

## What it does

The Pi runs a separate HTTPS service on its private Wi-Fi address. The ESP32
continues to authenticate directly with Firebase; its Firebase password does
not go through the Pi. The Pi forwards only the ESP32's existing Firestore and
project Realtime Database requests, with the device's Firebase token and
permissions unchanged. It cannot choose, claim, retry, or execute a dispense on
its own. The existing ESP32 still owns motors, Hall homing, sensors, its safety
pause and journal, schedules, and SIM800L.

The proxy terminates local TLS, so the trusted Pi process temporarily sees
Firebase ID tokens and request/response data, potentially including medication
or SMS information. It does not log URLs, headers, tokens or bodies, but an
administrator or compromised process on the Pi can inspect its memory. Protect
the Pi account and local network. Do not put the gateway on a public address or
forward its port from the router.

This is a transport experiment, **not full Firebase offloading**: the ESP32
still signs in, opens a TLS connection to the Pi, makes its existing polls, and
parses Firebase JSON. Reduced memory use or faster responses have not been
measured. The Pi forwards through the ordinary Firebase project; moving requests
does not reduce Firebase read/write counts by itself. No Blaze-hosted Cloud
Function is needed for this transport, but normal Spark quotas still apply.

If the Pi connection cannot be established before a request is dispatched, the
ESP32 candidate can fall back to its existing direct Firebase route. Once a
request has started, an interrupted response is **unknown**: neither the proxy
nor the ESP32 adapter should replay that request through the other route. The
ESP32's existing command claim and dose-safety checks remain authoritative.

The service requires Python 3.9 or newer and uses only Python's standard
library. Its tests were run on Python 3.13; the actual Pi runtime and hardware
have not yet been verified.

## Future provisioning on the Pi

These steps are a reviewable plan, not instructions to run during the current
unresolved storage fault. They assume the existing Pi account is `admin` and
the ESP32 and Pi are on the same private Wi-Fi. Adjust the service user and
paths if the Pi uses a different account. Use a private, stable LAN IPv4 address
for the Pi; the service intentionally rejects `0.0.0.0`, public IPs and
loopback addresses. Firewall the port to the ESP32's LAN if possible.

After securely copying `gateway_proxy.py` and
`smartdose-firebase-gateway.service` from this folder to the Pi's Downloads,
prepare a private directory. This creates a **new**, independent gateway key;
it does not use the Firebase service-account key or device password. Never
display or send the shared key in chat.

```bash
umask 077
install -d -m 700 "$HOME/.config/smartdose-gateway"
install -d -m 700 "$HOME/smartpill/gateway"
install -m 700 "$HOME/Downloads/gateway_proxy.py" "$HOME/smartpill/gateway/gateway_proxy.py"
SDGW_DIR="$HOME/.config/smartdose-gateway"
```

The following command **must not overwrite existing keys**. If any listed file
already exists, stop and keep the existing deployment or explicitly plan key
rotation; a changed key or CA must also be provisioned to the ESP32.

```bash
for file in gateway.key ca.key ca.crt server.key server.crt; do
  if [ -e "$SDGW_DIR/$file" ]; then echo "Gateway material already exists; stop."; break; fi
done
```

Only if none exists, generate cryptographically random material. `umask 077`
keeps the shared key and both private keys readable only by the Pi user. The
certificate uses `smartdose-gateway.local` as its DNS subject alternative name;
the same name must be used in the ESP32 header even when the Pi is reached by IP.

```bash
test ! -e "$SDGW_DIR/gateway.key" &&
test ! -e "$SDGW_DIR/ca.key" && test ! -e "$SDGW_DIR/ca.crt" &&
test ! -e "$SDGW_DIR/server.key" && test ! -e "$SDGW_DIR/server.crt" || exit 1
python3 -c 'import secrets; print(secrets.token_hex(32))' > "$SDGW_DIR/gateway.key"
openssl ecparam -name prime256v1 -genkey -noout -out "$SDGW_DIR/ca.key"
openssl req -x509 -new -sha256 -key "$SDGW_DIR/ca.key" -days 3650 \
  -subj '/CN=SmartDose Gateway CA' -addext 'basicConstraints=critical,CA:TRUE' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign' -out "$SDGW_DIR/ca.crt"
openssl ecparam -name prime256v1 -genkey -noout -out "$SDGW_DIR/server.key"
openssl req -new -key "$SDGW_DIR/server.key" \
  -subj '/CN=smartdose-gateway.local' -out "$SDGW_DIR/server.csr"
printf '%s\n' 'subjectAltName=DNS:smartdose-gateway.local' \
  'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
  'extendedKeyUsage=serverAuth' > "$SDGW_DIR/server.ext"
openssl x509 -req -in "$SDGW_DIR/server.csr" -CA "$SDGW_DIR/ca.crt" \
  -CAkey "$SDGW_DIR/ca.key" -CAcreateserial -days 365 -sha256 \
  -extfile "$SDGW_DIR/server.ext" -out "$SDGW_DIR/server.crt"
openssl verify -purpose sslserver -CAfile "$SDGW_DIR/ca.crt" \
  -verify_hostname smartdose-gateway.local "$SDGW_DIR/server.crt"
chmod 600 "$SDGW_DIR/gateway.key" "$SDGW_DIR/ca.key" "$SDGW_DIR/server.key"
```

Do not copy `ca.key` or `server.key` off the Pi. The ESP32 needs only the public
`ca.crt` and the independently random `gateway.key`; `server.crt` is public and
is copied only so the provisioning helper can verify its CA and DNS name.

Set the Pi's actual private IPv4 address in the environment file; it contains
paths rather than key contents. The following prompts for the Pi address and
writes the remaining known settings for this device:

```bash
read -r -p 'Pi private Wi-Fi IPv4 address: ' SDGW_IP
printf '%s\n' \
  "SMARTDOSE_GATEWAY_BIND=$SDGW_IP" \
  'SMARTDOSE_GATEWAY_PORT=8443' \
  'SMARTDOSE_GATEWAY_DEVICE_ID=SD-0124' \
  "SMARTDOSE_GATEWAY_KEY_FILE=$SDGW_DIR/gateway.key" \
  "SMARTDOSE_GATEWAY_TLS_CERT=$SDGW_DIR/server.crt" \
  "SMARTDOSE_GATEWAY_TLS_KEY=$SDGW_DIR/server.key" > "$SDGW_DIR/gateway.env"
chmod 600 "$SDGW_DIR/gateway.env"
```

The included service is separate from `smartpill.service`, so a camera failure
does not intentionally stop the gateway. After reviewing the file and backup
plan, install it without enabling it yet:

```bash
sudo install -m 644 "$HOME/Downloads/smartdose-firebase-gateway.service" \
  /etc/systemd/system/smartdose-firebase-gateway.service
sudo systemctl daemon-reload
```

## Future ESP32 header provisioning on Windows

Use SSH/SCP only after verifying that the Pi host key belongs to your Pi. From
the SmartDose project folder in PowerShell, replace the example IP with the Pi's
actual address. These commands copy **only** the two public certificates and
the shared gateway key, never the Pi TLS private keys:

```powershell
$SdGatewayHost = '192.168.1.50'
New-Item -ItemType Directory -Force -Path '.tools\gateway-secrets' | Out-Null
scp "admin@${SdGatewayHost}:/home/admin/.config/smartdose-gateway/ca.crt" '.tools\gateway-secrets\ca.crt'
scp "admin@${SdGatewayHost}:/home/admin/.config/smartdose-gateway/server.crt" '.tools\gateway-secrets\server.crt'
scp "admin@${SdGatewayHost}:/home/admin/.config/smartdose-gateway/gateway.key" '.tools\gateway-secrets\gateway.key'
python tools\provision_gateway_header.py --ip $SdGatewayHost --tls-name smartdose-gateway.local --port 8443 --ca-file .tools\gateway-secrets\ca.crt --server-cert-file .tools\gateway-secrets\server.crt --key-file .tools\gateway-secrets\gateway.key
```

The helper verifies the server certificate's CA and DNS name using OpenSSL,
then creates only the Git-ignored
`SmartDose_Pi_Gateway/SmartDoseGatewaySecrets.h`. It refuses an existing header
unless `--force` is explicitly supplied. It never needs the Pi's `ca.key` or
`server.key` and does not print the shared key. Do not commit or share the
header, the copied `gateway.key`, or compiled firmware containing them.

On Linux, the helper rejects key files readable by other users. **Windows
`chmod` does not enforce Windows ACLs**: keep both the ignored `.tools` directory
and the ESP32 sketch folder in a private Windows user profile, and verify their
Security permissions before copying secrets. Git ignore is not encryption.

## Testing after safety review

First start the Pi service alone and inspect only generic status, without
uploading the ESP32 candidate or initiating a dose:

```bash
sudo systemctl start smartdose-firebase-gateway.service
systemctl status smartdose-firebase-gateway.service --no-pager
```

An offline loopback test can validate TLS and the gateway key while deliberately
using a **blocked** upstream host. It should print HTTP status `400` and cannot
send a Firebase request. Run this on the Pi, entering its private IPv4 when asked:

```bash
python3 - <<'PY'
import pathlib, socket, ssl
folder = pathlib.Path.home() / '.config/smartdose-gateway'
ip = input('Pi private Wi-Fi IPv4 address: ').strip()
context = ssl.create_default_context(cafile=str(folder / 'ca.crt'))
key = (folder / 'gateway.key').read_text(encoding='ascii').strip()
with socket.create_connection((ip, 8443), timeout=4) as raw:
    with context.wrap_socket(raw, server_hostname='smartdose-gateway.local') as tls:
        request = ('GET /proxy HTTP/1.0\r\n'
                   'X-SmartDose-Gateway-Key: ' + key + '\r\n'
                   'X-SmartDose-Upstream: https://identitytoolkit.googleapis.com/\r\n\r\n')
        tls.sendall(request.encode('ascii'))
        print(tls.makefile('rb').readline().decode('ascii').strip())
PY
```

This test must not print the key, a Firebase token, or any medication data. If
the service has a timeout, an upstream write may already have reached Firebase:
its outcome is unknown. Do not repeat a dispense blindly. Later end-to-end
testing requires the backed-up ESP32, a reviewed schedule and tray, the Pi on
the same Wi-Fi, and a non-dispensing test first. Do not delete dose journals,
clear an automatic pause, or bypass an unfinished command.
