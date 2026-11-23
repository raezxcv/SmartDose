# Optional Pi gateway diagnostic

This is an **uninstalled diagnostic**, not a replacement for the dispenser
firmware or the Pi camera. It loads the existing gateway only if its exact
SHA-256 matches the reviewed gateway source. With explicit opt-in, it adds
rate-limited journal events containing only a fixed event category and HTTP
status. It does not send commands, retry requests, inspect patient records,
modify dispensing state, or weaken gateway validation.

The logger never emits URLs, request headers, keys, tokens, addresses, device
identifiers, bodies, or response data. Events include `tls_ok`, `tls_error`,
`key_rejected`, `access_get`, `device_get`, `batch_get`, and `other`; repeated
identical events are limited to one per 15 seconds. These events are **not
attributed to a particular client**. Avoid running other gateway probes while
collecting them. A `batch_get 200` alone does not show that the ESP parsed or
accepted the response; TLS events can also come from other clients.

## Safety and source check

Do not install or restart a gateway while the dispenser is operating or a dose
is due. A gateway interruption can affect connectivity and scheduled work.
Have someone present and check the tray and current command state first. Do
not trigger a dispense to produce diagnostic data: the ESP's existing periodic
sync and heartbeat traffic is sufficient to attempt observation.

On the Pi, **before changing any service**, inspect the deployed file:

```bash
sha256sum /home/admin/smartpill/gateway/gateway_proxy.py
```

The reviewed hash is
`902a1e06c4d0ecac6adea257a32d003a28355ce510ea5d784f920b9276900d55`.
If it differs, stop. The wrapper independently repeats this exact byte-level
check on startup and refuses to launch an unreviewed file. Replacing or
modifying the deployed gateway source is not required.

## Reviewable opt-in setup (not installed automatically)

### Temporary runner

`temporary_runner.py` and `gateway_diagnostic.py` can be placed together in a
Pi folder. After the supervised no-dose and tray checks, run:

```bash
sudo python3 /path/to/temporary_runner.py
```

The runner checks the exact gateway and service source hashes, that the gateway
is active, that no systemd drop-ins exist, and that its effective executable,
service user, working directory and loaded configuration match the reviewed
unit. If a check differs it refuses to change the service. It creates only its
own temporary `/run` wrapper and drop-in with exclusive creation, reloads and
restarts the service, waits 45 seconds for normal traffic, and then attempts to
remove only those files, reload and restart the original service. It verifies
the original source hashes, effective service configuration and active state
after restoration. It prints only fixed diagnostic lines, never credentials.

The restart interrupts gateway traffic and can affect schedules. Do not run
without someone present, while a dose is due, or while any operation/command
is unfinished. The runner does not issue a device request. Ordinary errors,
Ctrl+C, SIGHUP and SIGTERM trigger cleanup, but power loss, SIGKILL, filesystem
failure or systemd failure can defeat it. If restoration is not confirmed,
do not use the dispenser remotely; contact support and check the service.

Offline tests: `python diagnostics/pi_gateway_optin/test_temporary_runner.py`.

### Manual setup reference

After the source check, place `gateway_diagnostic.py` in
`/home/admin/smartpill/gateway/gateway_diagnostic.py` with read permission for
the `admin` service user. Keep `gateway_proxy.py`, `gateway.env`, keys, TLS
certificates, camera files, and the ESP32 unchanged. To temporarily enable
the wrapper, a systemd drop-in for `smartdose-firebase-gateway.service` would
contain exactly:

```ini
[Service]
Environment=SMARTDOSE_GATEWAY_DIAGNOSTICS=1
ExecStart=
ExecStart=/usr/bin/python3 /home/admin/smartpill/gateway/gateway_diagnostic.py
```

Creating or removing a systemd drop-in, daemon reload, and service restart
must be done deliberately by the person administering the Pi, during a
supervised safe window. If the wrapper fails to start, restore the original
service configuration and restart it; do not leave the gateway unavailable.
The gateway and scheduled medication behavior must be checked afterward.

Once explicitly enabled, show only the sanitized lines:

```bash
sudo journalctl -u smartdose-firebase-gateway.service --since '2 minutes ago' --no-pager | grep -F '[gateway-diag]'
```

Removal consists of removing **only the specific drop-in file created for
this diagnostic**, reloading systemd, restarting the service in a safe window,
and confirming the original `ExecStart` and service state. The existing
gateway source is never replaced. An uninstalled wrapper file can then be
removed separately. Do not send the full service environment or logs.

## Offline verification

From the workspace root:

```text
python diagnostics/pi_gateway_optin/test_gateway_diagnostic.py
python diagnostics/pi_gateway_optin/run_gateway_regression.py
```

The first suite checks fixed-output redaction, TLS error propagation, response
pass-through, rate limiting, source hash matching, and failure isolation.
The second runs the existing offline gateway test suite with the wrapper
enabled. No live Firebase or hardware request is sent by these tests.
