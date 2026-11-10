"""Build a guide-focused dataset from reviewed camera sessions and earlier data."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil

import cv2

from pill_detection import center_region


def prepare(output):
    output.mkdir(parents=True, exist_ok=False)
    for split in ("train", "val", "test"):
        for kind in ("images", "labels"):
            (output / kind / split).mkdir(parents=True)
    records = []

    def add(image_path, label_path, split, name, group, crop=False):
        image = cv2.imread(str(image_path))
        if image is None:
            raise ValueError(f"Unreadable image: {image_path}")
        height, width = image.shape[:2]
        boxes = []
        for line in label_path.read_text().splitlines():
            cls, x, y, w, h = map(float, line.split())
            box = [(x-w/2)*width, (y-h/2)*height,
                   (x+w/2)*width, (y+h/2)*height]
            if cls != 0 or w <= 0 or h <= 0 or not (
                -0.01 <= box[0] < box[2] <= width+0.01
                and -0.01 <= box[1] < box[3] <= height+0.01
            ):
                raise ValueError(f"Invalid label: {label_path}")
            boxes.append(box)
        if crop:
            left, top, right, bottom = center_region(image)
            if any(not (left <= a < c <= right and top <= b < d <= bottom)
                   for a, b, c, d in boxes):
                return False
            image = image[top:bottom, left:right]
            height, width = image.shape[:2]
            boxes = [[a-left, b-top, c-left, d-top] for a, b, c, d in boxes]
        destination = output / "images" / split / name
        if destination.exists():
            raise ValueError(f"Duplicate destination: {destination}")
        if crop:
            if not cv2.imwrite(str(destination), image, [cv2.IMWRITE_JPEG_QUALITY, 95]):
                raise RuntimeError(f"Could not write {destination}")
        else:
            shutil.copy2(image_path, destination)
        rows = [f"0 {(a+c)/2/width:.6f} {(b+d)/2/height:.6f} "
                f"{(c-a)/width:.6f} {(d-b)/height:.6f}\n"
                for a, b, c, d in boxes]
        (output / "labels" / split / Path(name).with_suffix(".txt")).write_text("".join(rows))
        records.append({"file": name, "split": split, "group": group,
                        "source": str(image_path.resolve()), "guided_crop": crop,
                        "pill_count": len(boxes),
                        "sha256": hashlib.sha256(destination.read_bytes()).hexdigest()})
        return True

    index = json.loads(Path("datasets/hand_pills_round2/sessions.json").read_text())
    for session in index["sessions"]:
        review = json.loads(Path(session["review"]).read_text())
        if not review["review_complete"]:
            raise ValueError(f"Unreviewed session: {session['session']}")
        root = Path(session["capture_path"])
        eligible = [r for r in review["images"] if r["status"] in ("accepted", "negative")]
        for position, record in enumerate(eligible):
            filename = record["file"]
            label = Path(filename).with_suffix(".txt")
            stem = session["session"] + "_" + filename
            add(root/"guided/images"/filename, root/"guided/labels"/label,
                "train", "guide_"+stem, session["session"])
            # Keep some wider views without letting them dominate the guide views.
            if position % 3 == 0:
                add(root/filename, root/"labels"/label,
                    "train", "full_"+stem, session["session"])

    old = Path("datasets/user_pills_corrective")
    for path in sorted((old/"images/train").glob("*.jpg")):
        add(path, old/"labels/train"/path.with_suffix(".txt").name,
            "train", "earlier_"+path.name, "earlier_training:"+path.stem, crop=True)

    clean = Path("datasets/clean_pills_training")
    clean_manifest = json.loads((clean/"manifest.json").read_text())
    used_groups = set()
    for record in clean_manifest["images"]:
        if record["split"] != "train" or record["burst_group"] in used_groups:
            continue
        used_groups.add(record["burst_group"])
        name = record["file"]
        add(clean/"images/train"/name, clean/"labels/train"/Path(name).with_suffix(".txt"),
            "train", "clean_"+name, "phone:"+str(record["burst_group"]))
    for split in ("val", "test"):
        for path in sorted((clean/"images"/split).glob("*.jpg")):
            add(path, clean/"labels"/split/path.with_suffix(".txt").name,
                split, "clean_"+path.name, "reserved_phone:"+path.stem)
    old_validation = Path("evaluations/hand_validation_center")
    for path in sorted((old_validation/"images").glob("*.jpg")):
        add(path, old_validation/"labels"/path.with_suffix(".txt").name,
            "val", "hand_"+path.name, "earlier_validation:"+path.stem)

    hashes, groups = {}, {}
    for record in records:
        for key, seen in (("sha256", hashes), ("group", groups)):
            value = record[key]
            if value in seen and seen[value] != record["split"]:
                raise ValueError(f"Cross-split overlap: {record}")
            seen[value] = record["split"]
    counts = {split: sum(r["split"] == split for r in records)
              for split in ("train", "val", "test")}
    manifest = {"counts": counts, "new_distinct_captures": index["counts"],
                "note": "All new camera sessions are training-only. Full frames and "
                "guide crops stay in the same split. Validation uses earlier reserved "
                "camera frames and clean phone photos; similar older frames can remain "
                "across earlier splits. Fresh camera sessions are still needed for testing.",
                "no_exact_duplicates_across_splits": True, "images": records}
    (output/"manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
    (output/"data.yaml").write_text(f"path: {output.resolve()}\ntrain: images/train\n"
                                    "val: images/val\ntest: images/test\nnames:\n  0: pill\n")
    print(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    prepare(args.output)
