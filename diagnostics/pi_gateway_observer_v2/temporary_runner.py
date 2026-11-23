#!/usr/bin/env python3
"""Temporary, read-only-observation gateway wrapper; never sends a device command.

Run only while supervised and with no dose due. A gateway restart interrupts
communication. SIGKILL, power failure and systemd failure cannot be trapped.
"""
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
from collections import namedtuple

SERVICE = 'smartdose-firebase-gateway.service'
GATEWAY_HASH = '902a1e06c4d0ecac6adea257a32d003a28355ce510ea5d784f920b9276900d55'
UNIT_HASH = '4482766e3a1db3b80d8cd739002c9195c04e30e80a72b8ff14e2d6a0adb99abf'
WRAPPER_HASH = '1a04ac8f397689771fa5c8c0f7a7093deb7721c30f695beda2a4ef68b1536003'
GATEWAY = '/home/admin/smartpill/gateway/gateway_proxy.py'
UNIT = '/etc/systemd/system/' + SERVICE
RUNTIME_WRAPPER = '/run/smartdose-temporary-gateway-diagnostic.py'
DROPIN = '/run/systemd/system/' + SERVICE + '.d/97-smartdose-temporary-diagnostic.conf'
Paths = namedtuple('Paths', 'gateway unit wrapper runtime_wrapper dropin')
DIAG_LINE = re.compile(r'^\[gateway-diag\] (?:esp|other|unknown) (?:(?:tls_ok|accept_or_tls_error|key_ok|key_rejected|response_write_failed)|arrival (?:batch_get|device_get|access_get|other)|response (?:batch_get|device_get|access_get|other) (?:200|201|204|400|401|403|404|405|408|409|412|413|429|500|502|503|504|other))$')
DROPIN_CONTENT = ('[Service]\nEnvironment=SMARTDOSE_GATEWAY_DIAGNOSTICS=1\nExecStart=\n'
                  'ExecStart=/usr/bin/python3 ' + RUNTIME_WRAPPER + '\n').encode()


def expected_settings():
    return {'LoadState':'loaded', 'ActiveState':'active', 'FragmentPath':UNIT,
            'DropInPaths':'', 'NeedDaemonReload':'no', 'User':'admin',
            'WorkingDirectory':'/home/admin/smartpill/gateway',
            'ExecStart':'{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 '+GATEWAY+' ; }'}


def safe_settings(settings):
    expected = expected_settings()
    for key in ('LoadState','ActiveState','FragmentPath','DropInPaths','NeedDaemonReload','User','WorkingDirectory'):
        if settings.get(key) != expected[key]:
            return False
    # systemd appends runtime details after the argv semicolon.
    return bool(re.match(r'^\{\s*path=/usr/bin/python3\s*;\s*argv\[\]=/usr/bin/python3 '+re.escape(GATEWAY)+r'\s*;', settings.get('ExecStart','')))


def matches(path, expected):
    return hashlib.sha256(path.read_bytes()).hexdigest() == expected


class Controller:
    def _run(self, argv):
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=25, check=False)
        if result.returncode != 0:
            raise RuntimeError('system service operation failed')
        return result.stdout

    def show(self):
        names = ('LoadState','ActiveState','FragmentPath','DropInPaths','NeedDaemonReload','User','WorkingDirectory','ExecStart')
        output = self._run(['systemctl','show',SERVICE,'--no-pager'] + ['--property='+x for x in names])
        return dict(line.split('=',1) for line in output.splitlines() if '=' in line)

    def reload(self): self._run(['systemctl','daemon-reload'])
    def restart(self): self._run(['systemctl','restart',SERVICE])
    def active(self):
        try: return self._run(['systemctl','is-active',SERVICE]).strip() == 'active'
        except (RuntimeError, subprocess.TimeoutExpired): return False
    def diagnostics(self, since):
        output = self._run(['journalctl','-u',SERVICE,'--since=@'+str(int(since)),'--no-pager','-o','cat'])
        return output.splitlines()


def create_new(path, content, created):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = None
    old_mask = None
    block = getattr(signal, 'pthread_sigmask', None)
    protected = {getattr(signal, n) for n in ('SIGINT','SIGHUP','SIGTERM') if hasattr(signal,n)}
    try:
        # Block ordinary termination only for the tiny create-and-record window;
        # pending signals are delivered immediately after its inode is tracked.
        if block is not None:
            old_mask = block(signal.SIG_BLOCK, protected)
        try:
            descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            identity = os.fstat(descriptor)
            created.append((path, content, identity.st_dev, identity.st_ino))
        finally:
            if old_mask is not None:
                block(signal.SIG_SETMASK, old_mask)
        with os.fdopen(descriptor,'wb') as handle:
            descriptor = None
            handle.write(content)
            os.fchmod(handle.fileno(), 0o644)
    finally:
        if descriptor is not None:
            os.close(descriptor)


def run_session(paths, controller, emit=print, sleeper=time.sleep, now=time.time):
    created = []
    restore_ok = True
    status = 1
    events = []
    try:
        if (not safe_settings(controller.show()) or not matches(paths.gateway,GATEWAY_HASH) or
            not matches(paths.unit,UNIT_HASH) or not matches(paths.wrapper,WRAPPER_HASH) or
            paths.runtime_wrapper.exists() or paths.dropin.exists()):
            emit('Safety check failed; gateway service was not changed.')
            return 1
        # Refuse symlinked diagnostic directories, even if their targets exist.
        if paths.runtime_wrapper.is_symlink() or paths.dropin.is_symlink() or paths.dropin.parent.is_symlink():
            emit('Safety check failed; gateway service was not changed.')
            return 1
        create_new(paths.runtime_wrapper,paths.wrapper.read_bytes(),created)
        create_new(paths.dropin,DROPIN_CONTENT,created)
        since = now()
        controller.reload()
        controller.restart()
        if not controller.active():
            raise RuntimeError('gateway diagnostic did not start')
        emit('Diagnostic is running for 45 seconds. Do not dispense or interrupt this terminal.')
        sleeper(45)
        if not controller.active():
            raise RuntimeError('gateway stopped during observation')
        events = [line for line in controller.diagnostics(since) if DIAG_LINE.fullmatch(line)]
        status = 0
    except BaseException:
        emit('Diagnostic did not complete; attempting to restore the gateway.')
    finally:
        if created:
            service_modified = any(item[0] == paths.dropin for item in created)
            # Never remove a file that was replaced/edited during observation.
            for path, content, device, inode in reversed(created):
                try:
                    current = path.lstat()
                    if (not stat.S_ISREG(current.st_mode) or current.st_dev != device or
                        current.st_ino != inode or not content.startswith(path.read_bytes())):
                        restore_ok = False
                    else:
                        path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    restore_ok = False
            try:
                # Do not restart with an unexpected remaining diagnostic override.
                if paths.dropin.exists() or paths.dropin.is_symlink():
                    restore_ok = False
                elif service_modified:
                    controller.reload()
                    controller.restart()
                    restore_ok = (controller.active() and safe_settings(controller.show()) and
                                  matches(paths.gateway,GATEWAY_HASH) and matches(paths.unit,UNIT_HASH) and
                                  not paths.runtime_wrapper.exists() and not paths.runtime_wrapper.is_symlink() and
                                  not paths.dropin.exists() and not paths.dropin.is_symlink() and restore_ok)
                else:
                    restore_ok = (safe_settings(controller.show()) and controller.active() and
                                  not paths.runtime_wrapper.exists() and restore_ok)
            except BaseException:
                restore_ok = False
            if restore_ok:
                emit('Original gateway service restored and active.' if service_modified
                     else 'Gateway service was not changed and remains active.')
            else:
                emit('Gateway restoration is not confirmed. Stop and contact support.')
                status = 1
    if status == 0 and restore_ok:
        emit('Sanitized diagnostic results:')
        for line in events: emit(line)
        if not events: emit('No diagnostic events were observed.')
    return status


def main():
    if not hasattr(os,'geteuid') or os.geteuid() != 0:
        print('Run with sudo on the Raspberry Pi; no changes made.')
        return 1
    def interrupted(_signum, _frame): raise KeyboardInterrupt()
    for sig in (signal.SIGTERM, signal.SIGHUP): signal.signal(sig, interrupted)
    paths = Paths(Path(GATEWAY),Path(UNIT),Path(__file__).with_name('gateway_diagnostic.py'),
                  Path(RUNTIME_WRAPPER),Path(DROPIN))
    return run_session(paths, Controller())


if __name__ == '__main__': sys.exit(main())
