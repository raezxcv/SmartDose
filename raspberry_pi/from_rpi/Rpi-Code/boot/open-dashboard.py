#!/usr/bin/python3
"""Open the configured dashboard once the desktop session starts."""

import fcntl
import json
from pathlib import Path
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit


def main():
    # A per-login lock avoids duplicate windows if autostart runs twice.
    lock_path = Path.home() / ".cache" / "smartpill-dashboard.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        config = Path(__file__).with_name("dashboard.json")
        url = json.loads(config.read_text())["url"]
        if urlsplit(url).scheme not in {"http", "https"}:
            raise ValueError("Dashboard URL must use HTTP or HTTPS")
        # Give the camera and network time to come up, then open the dashboard
        # even when offline so the user can see its connection status.
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=3):
                    break
            except (OSError, urllib.error.URLError):
                time.sleep(2)
        browser = shutil.which("chromium") or shutil.which("chromium-browser")
        if browser:
            args = [browser, "--start-fullscreen", "--no-first-run", url]
        else:
            browser = shutil.which("firefox")
            if not browser:
                raise RuntimeError("Install Chromium or Firefox to open the dashboard")
            args = [browser, "--new-window", url]
        subprocess.run(args, check=True)


if __name__ == "__main__":
    main()
