# Temporary gateway observer, version 2

This is a separate, uninstalled diagnostic. It issues no dispenser command,
retries no requests, and does not modify the original gateway source or weaken
its access checks. Run only with someone supervising the dispenser, its tray
checked, no unfinished commands, and no medication dose due during the test.
It briefly restarts the gateway and waits 45 seconds for existing traffic.

The runner validates the exact reviewed gateway source and unit hashes, active
service, user, working directory, original command, and lack of existing
drop-ins. It installs an exclusive temporary `/run` wrapper and override,
then attempts to restore and verify the original gateway even after ordinary
errors, SIGINT, SIGTERM or SIGHUP. Power failure, SIGKILL, systemd/filesystem
failure, or concurrent administrative changes can defeat restoration. If
the final output does not confirm restoration, do not use remote dispensing;
check the gateway service and original override state with an administrator.

The observer prints only rate-limited, fixed categories and HTTP status codes.
It never logs addresses, usernames, IDs, request URLs, headers, tokens, keys,
bodies, responses, exception details or patient information. `esp` means a
peer address matched the previously observed local ESP address 172.20.10.2;
re-check it before interpreting logs because hotspot addresses may change.
It is not proof of an authenticated ESP identity. `other` is any other peer;
`unknown` is unavailable peer information, including accept/TLS errors.

Events are `tls_ok`, `accept_or_tls_error`, request `arrival` category,
`key_ok`/`key_rejected`, `response` category/status before the response write,
and `response_write_failed`. Seeing a status alone does not prove the ESP
received, parsed, accepted, or acted on a response. No log can verify physical
dispensing. Repeated identical events are suppressed for 15 seconds; absence
of an event is inconclusive.

Place `temporary_runner.py` and `gateway_diagnostic.py` together and run:

```
sudo python3 /path/to/temporary_runner.py
```

Do not trigger dispensing to generate traffic. Review only the runner's
sanitized output and verify `Original gateway service restored and active.`
The host service or diagnostic is not deployed automatically by this package.
