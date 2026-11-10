"""Check a pill detector against a labeled image folder at the live threshold."""

import argparse
import json
from pathlib import Path

import cv2


def iou(left, right):
    overlap = max(0, min(left[2], right[2]) - max(left[0], right[0])) * max(
        0, min(left[3], right[3]) - max(left[1], right[1]))
    area_left = (left[2] - left[0]) * (left[3] - left[1])
    area_right = (right[2] - right[0]) * (right[3] - right[1])
    return overlap / max(area_left + area_right - overlap, 1e-9)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--images', type=Path, required=True)
    parser.add_argument('--labels', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--confidence', type=float, default=0.35)
    parser.add_argument('--imgsz', type=int, default=640)
    parser.add_argument('--nms-iou', type=float, default=0.45)
    args = parser.parse_args()
    import torch
    from ultralytics import YOLO
    torch.set_num_threads(2)
    model = YOLO(str(args.model))
    args.output.mkdir(parents=True, exist_ok=False)
    epoch = model.ckpt.get('epoch', -1) if model.ckpt else -1
    report = {'model': str(args.model.resolve()), 'training_epoch': epoch + 1 if epoch >= 0 else None,
              'image_size': args.imgsz, 'confidence_threshold': args.confidence,
              'nms_iou': args.nms_iou, 'iou_threshold': 0.5,
              'images': [], 'true_positives': 0, 'missed_pills': 0, 'false_positives': 0}
    for path in sorted(args.images.glob('*.jpg')):
        image = cv2.imread(str(path))
        if image is None:
            raise ValueError(f'Unreadable image: {path}')
        height, width = image.shape[:2]
        truths = []
        for row in (args.labels / path.with_suffix('.txt').name).read_text().splitlines():
            cls, x, y, w, h = (float(value) for value in row.split())
            if cls != 0:
                raise ValueError('Only class 0 (pill) is supported')
            truths.append([(x-w/2)*width, (y-h/2)*height,
                           (x+w/2)*width, (y+h/2)*height])
        result = model.predict(image, conf=args.confidence, imgsz=args.imgsz,
                               iou=args.nms_iou, device='cpu', verbose=False)[0]
        predictions = result.boxes.xyxy.cpu().tolist()
        matched = set()
        detections = []
        for box, score in zip(predictions, result.boxes.conf.cpu().tolist()):
            available = [(iou(box, truth), index) for index, truth in enumerate(truths)
                         if index not in matched]
            overlap, index = max(available, default=(0, -1))
            correct = overlap >= 0.5
            if correct:
                matched.add(index)
            detections.append({'box': box, 'confidence': score, 'correct': correct,
                               'best_unmatched_iou': overlap})
        missed = len(truths) - len(matched)
        false = len(predictions) - len(matched)
        report['true_positives'] += len(matched)
        report['missed_pills'] += missed
        report['false_positives'] += false
        report['images'].append({'file': path.name, 'expected_pills': len(truths),
                                 'missed_pills': missed, 'detections': detections})
        cv2.imwrite(str(args.output / path.name), result.plot())
    if not report['images']:
        raise ValueError('No JPEG images found')
    (args.output / 'results.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'images'}, indent=2))


if __name__ == '__main__':
    main()
