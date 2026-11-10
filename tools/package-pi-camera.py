"""Package the USB camera release from an explicit, credential-free file list."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import json

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "camera_stream.py", "evidence_capture.py", "retention.py", "start_stream.sh",
    "requirements.txt", "README.md", ".env.example", ".gitattributes",
    "smartdose-camera.service", "tests/test_camera_stream.py",
    "tests/test_evidence_capture.py", "tests/test_retention.py", "tests/test_pill_detection.py",
    "pill_detection.py", "pill_detector.json", "pill_detector.pt", "boot/smartpill.service",
    "person_capture.py", "yolo11n.pt", "tests/test_person_capture.py",
)


def main():
    version = "1.4.0"
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    destination = release / f"SmartDose-RPi-camera-v{version}.zip"
    expected = {}
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        for relative in FILES:
            source = ROOT / "raspberry_pi" / relative
            data = source.read_bytes() if source.suffix == '.pt' else source.read_text(encoding="utf-8-sig").replace("\r\n", "\n").encode("utf-8")
            name = f"raspberry_pi/{relative}"
            entry = ZipInfo(name, (2026, 10, 28, 0, 0, 0))
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = (0o100755 if relative.endswith(".sh") else 0o100644) << 16
            archive.writestr(entry, data)
            expected[name] = data
    with ZipFile(destination) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == set(expected)
        for name, data in expected.items():
            assert archive.read(name) == data
            if not name.endswith('.pt'):
                assert b"\r" not in data
    manifest = {
        "version": version, "file": destination.name,
        "bytes": destination.stat().st_size,
        "sha256": sha256(destination.read_bytes()).hexdigest(),
        "files": {name: sha256(data).hexdigest() for name, data in expected.items()},
        "credentialsIncluded": False,
    }
    (release / f"SmartDose-RPi-camera-v{version}-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in manifest.items() if key != "files"}))


if __name__ == "__main__":
    main()
