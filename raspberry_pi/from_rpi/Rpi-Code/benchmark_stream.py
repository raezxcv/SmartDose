"""Measure MJPEG delivery to concurrent viewers, optionally including a slow reader."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import socket
import statistics
import time
from urllib.parse import urlsplit


def watch(url, seconds, delay=0):
    parsed = urlsplit(url)
    connection_type = http.client.HTTPSConnection if parsed.scheme == 'https' else http.client.HTTPConnection
    connection = connection_type(parsed.hostname, parsed.port, timeout=8)
    frames, sizes, times, ages, sequences = 0, 0, [], [], []
    error = None
    started = time.monotonic()
    try:
        connection.connect()
        if delay:
            connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        connection.request('GET', parsed.path or '/stream')
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f'HTTP {response.status}')
        while time.monotonic() - started < seconds:
            boundary = response.readline()
            if not boundary:
                break
            if not boundary.startswith(b'--frame'):
                continue
            headers = {}
            while True:
                line = response.readline()
                if line in (b'\r\n', b'\n', b''):
                    break
                key, value = line.decode().strip().split(':', 1)
                headers[key.lower()] = value.strip()
            length = int(headers['content-length'])
            data = response.read(length)
            if len(data) != length or not data.startswith(b'\xff\xd8'):
                raise RuntimeError('Incomplete or invalid JPEG')
            frames += 1
            sizes += length
            times.append(time.monotonic())
            if 'x-captured-at' in headers:
                ages.append(max(0, time.time() - float(headers['x-captured-at'])))
            if 'x-frame-sequence' in headers:
                sequences.append(int(headers['x-frame-sequence']))
            if delay:
                time.sleep(delay)
    except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
        error = str(exc)
    finally:
        connection.close()
    elapsed = time.monotonic() - started
    return {'slow_reader': bool(delay), 'frames': frames,
            'fps': round((frames-1)/(times[-1]-times[0]), 2) if frames > 1 else 0,
            'megabits_per_second': round(sizes*8/max(elapsed, 0.001)/1e6, 3),
            'mean_frame_age_ms': round(statistics.mean(ages)*1000, 1) if ages else None,
            'max_frame_age_ms': round(max(ages)*1000, 1) if ages else None,
            'skipped_frames': sum(max(0,b-a-1) for a,b in zip(sequences,sequences[1:])),
            'error': error}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://localhost:8080/stream')
    parser.add_argument('--clients', type=int, default=4)
    parser.add_argument('--seconds', type=float, default=6)
    parser.add_argument('--slow-clients', type=int, default=0)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not 1 <= args.clients <= 20 or not 0 <= args.slow_clients <= args.clients or args.seconds <= 0:
        parser.error('Use 1–20 clients, a valid slow-client count, and positive seconds')
    with ThreadPoolExecutor(max_workers=args.clients) as pool:
        futures = [pool.submit(watch, args.url, args.seconds, 0.5 if i < args.slow_clients else 0)
                   for i in range(args.clients)]
        report = {'url': args.url, 'clients': [future.result() for future in futures]}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
