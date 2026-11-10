"""Save your own pill training photos; boxes still need annotation."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
import time
from urllib.request import urlopen
from uuid import uuid4

import cv2
import numpy as np


class RawFrameBuffer:
    """Keep an unannotated capture for on-demand snapshots."""

    def __init__(self):
        self._lock = threading.Lock()
        self._frame = None
        self._captured_at = None

    def write(self, frame):
        with self._lock:
            self._frame = frame.copy()
            self._captured_at = time.monotonic()

    def jpeg(self):
        with self._lock:
            if self._frame is None or time.monotonic() - self._captured_at > 2:
                return None
            frame = self._frame.copy()
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        return encoded.tobytes() if ok else None


def collect(label, count=1, interval=2.0, url='http://localhost:8080',
            output=Path(__file__).parent / 'captures'):
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', label):
        raise ValueError('Use a label of 1–64 letters, numbers, underscores, or hyphens')
    if not 1 <= count <= 500 or not np.isfinite(interval) or interval < 1:
        raise ValueError('Count must be 1–500 and interval at least 1 second')
    session = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid4().hex[:8]
    destination = Path(output) / label / session
    destination.mkdir(parents=True, exist_ok=False)
    manifest = {'label': label, 'session': session, 'annotation_required': True,
                'note': 'Label supplied by user; not inferred from camera', 'images': []}
    manifest_path = destination / 'session.json'
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
    for index in range(count):
        with urlopen(url.rstrip('/') + '/snapshot.jpg', timeout=10) as response:
            if response.headers.get_content_type() != 'image/jpeg':
                raise RuntimeError('Camera did not return a JPEG snapshot')
            data = response.read(20 * 1024 * 1024 + 1)
        if len(data) > 20 * 1024 * 1024 or cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) is None:
            raise RuntimeError('Camera returned an invalid or oversized image')
        name = f'{index + 1:04d}.jpg'
        (destination / name).write_bytes(data)
        manifest['images'].append(name)
        manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
        print(f'Saved {index + 1}/{count}: {destination / name}', flush=True)
        if index + 1 < count:
            time.sleep(interval)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', default='pill', choices=['pill', 'empty_scene'],
                        help='Pill present or negative scene without pills')
    parser.add_argument('--count', type=int, default=1)
    parser.add_argument('--interval', type=float, default=2)
    parser.add_argument('--url', default='http://localhost:8080')
    parser.add_argument('--output', type=Path, default=Path(__file__).parent / 'captures')
    args = parser.parse_args()
    try:
        collect(args.label, args.count, args.interval, args.url, args.output)
    except Exception as exc:
        raise SystemExit(f'Capture stopped: {exc}') from exc


if __name__ == '__main__':
    main()
