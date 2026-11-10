"""Propose pill boxes for plain-background photos, then export reviewed boxes to YOLO."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import random
import shutil

import cv2
import numpy as np


def bright_box(image, anchor=None):
    """Separate a bright tablet from smooth paper illumination and its dark shadow."""
    height, width = image.shape[:2]
    if anchor is None:
        left, top, right, bottom = 0, 0, width, height
    else:
        x1,y1,x2,y2 = anchor
        radius = max(100, 2*max(x2-x1,y2-y1))
        cx,cy = (x1+x2)//2,(y1+y2)//2
        left,top,right,bottom = max(0,cx-radius),max(0,cy-radius),min(width,cx+radius),min(height,cy+radius)
    patch = image[top:bottom,left:right]
    h,w = patch.shape[:2]
    light = cv2.cvtColor(cv2.GaussianBlur(patch,(5,5),0),cv2.COLOR_BGR2LAB)[:,:,0].astype(np.float32)
    yy,xx = np.mgrid[-1:1:complex(h),-1:1:complex(w)]
    features = np.stack([np.ones_like(xx),xx,yy,xx*yy,xx*xx,yy*yy],axis=-1)
    border = (abs(xx)>.8)|(abs(yy)>.8)
    fit = np.linalg.lstsq(features[border],light[border],rcond=None)[0]
    mask = (light-features@fit>3).astype(np.uint8)*255
    mask = cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
    mask = cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
    contours,_ = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    options = []
    for contour in contours:
        x,y,bw,bh = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)
        if area<50 or area>width*height*.04 or min(bw,bh)<8 or max(bw,bh)/min(bw,bh)>5:
            continue
        if x<4 or y<4 or x+bw>w-4 or y+bh>h-4:
            continue
        options.append((area,[x+left,y+top,x+bw+left,y+bh+top]))
    return max(options,default=(0,None))[1]


def candidates(image):
    height, width = image.shape[:2]
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    border = np.concatenate([hsv[0, :, 1], hsv[-1, :, 1], hsv[:, 0, 1], hsv[:, -1, 1]])
    saturation = ((hsv[:, :, 1] > max(40, float(np.median(border)) + 25)) &
                  (hsv[:,:,2]>70)).astype(np.uint8) * 255
    saturation = cv2.morphologyEx(saturation, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 15, 45)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    for method, mask in [('color', saturation), ('edge', edges)]:
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        proposals = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            area = cv2.contourArea(contour)
            if not width*height*.0002 < area < width*height*.06:
                continue
            if min(w, h) < 8 or max(w, h)/min(w, h) > 5:
                continue
            if x < 8 or y < 8 or x+w > width-8 or y+h > height-8:
                continue
            distance = np.hypot((x+w/2-width/2)/width, (y+h/2-height/2)/height)
            if distance > .4:
                continue
            score = area * (1-distance)
            proposals.append((score, [x, y, x+w, y+h]))
        if proposals:
            proposals.sort(reverse=True)
            box = proposals[0][1]
            if method=='edge':
                refined = bright_box(image,box)
                if refined is not None:
                    return refined,'bright'
            return box, method
    box = bright_box(image)
    return box, 'bright' if box is not None else 'manual_required'


def propose(source, output):
    output.mkdir(parents=True, exist_ok=False)
    thumbs = []
    records = []
    files = sorted(source.glob('*.jpg'))
    if not files:
        raise ValueError('No JPEG files found')
    for index, path in enumerate(files, 1):
        image = cv2.imread(str(path), cv2.IMREAD_REDUCED_COLOR_4)
        if image is None:
            raise ValueError(f'Unreadable photo: {path}')
        box, method = candidates(image)
        height, width = image.shape[:2]
        records.append({'id': index, 'file': path.name, 'width': width, 'height': height,
                        'box': box, 'method': method, 'status': 'proposed'})
        tile = np.full((220, 280, 3), 240, np.uint8)
        if box:
            x1, y1, x2, y2 = box
            margin = max(30, max(x2-x1, y2-y1)//2)
            left, top = max(0,x1-margin), max(0,y1-margin)
            right, bottom = min(width,x2+margin), min(height,y2+margin)
            crop = image[top:bottom, left:right].copy()
            cv2.rectangle(crop, (x1-left,y1-top), (x2-left,y2-top), (0,255,0), 1)
        else:
            crop = image
        scale = min(260/crop.shape[1], 170/crop.shape[0])
        crop = cv2.resize(crop, None, fx=scale, fy=scale)
        tile[5:5+crop.shape[0], 5:5+crop.shape[1]] = crop
        cv2.putText(tile, f'{index:03d} {method}', (5,195), 0, .5, (0,0,0), 1)
        cv2.putText(tile, path.stem, (5,213), 0, .36, (0,0,0), 1)
        thumbs.append(tile)
        if index % 25 == 0 or index == len(files):
            sheet = np.full((220*5,280*5,3),240,np.uint8)
            for position, thumb in enumerate(thumbs):
                row, col = divmod(position, 5)
                sheet[row*220:(row+1)*220,col*280:(col+1)*280] = thumb
            cv2.imwrite(str(output/f'review_{(index-1)//25+1:02d}.jpg'),sheet)
            thumbs = []
            print(f'Proposed {index}/{len(files)}', flush=True)
    manifest = {'source': str(source.resolve()), 'review_complete': False,
                'coordinate_system': 'OpenCV IMREAD_REDUCED_COLOR_4 decoded image', 'images': records}
    (output/'review.json').write_text(json.dumps(manifest,indent=2)+'\n')


def export(review_path, output):
    manifest = json.loads(review_path.read_text())
    if not manifest['review_complete']:
        raise ValueError('Review and correct all box proposals before exporting')
    output.mkdir(parents=True, exist_ok=False)
    for split in ('train','val','test'):
        for kind in ('images','labels'):
            (output/kind/split).mkdir(parents=True)
    records = [record for record in manifest['images'] if record['status']=='accepted']
    # Keep short capture bursts together and stratify across acquisition sessions.
    sessions, session = [], []
    previous = None
    for record in records:
        timestamp = datetime.strptime(record['file'][:19], 'IMG_%Y%m%d_%H%M%S')
        if previous is not None and (timestamp-previous).total_seconds() > 45:
            sessions.append(session)
            session = []
        record['capture_time'] = timestamp.isoformat()
        record['burst_group'] = int(timestamp.timestamp()) // 15
        session.append(record)
        previous = timestamp
    if session:
        sessions.append(session)
    rng = random.Random(42)
    for session in sessions:
        groups = sorted({record['burst_group'] for record in session})
        rng.shuffle(groups)
        held = max(1, round(len(groups)*.15)) if len(groups)>=4 else 0
        validation, testing = set(groups[:held]), set(groups[held:2*held])
        for record in session:
            record['split'] = ('val' if record['burst_group'] in validation else
                               'test' if record['burst_group'] in testing else 'train')
    for record in records:
        image = cv2.imread(str(Path(manifest['source'])/record['file']), cv2.IMREAD_REDUCED_COLOR_4)
        if image is None or image.shape[:2] != (record['height'], record['width']):
            raise ValueError(f'Photo changed after review: {record["file"]}')
        x1,y1,x2,y2 = record['box']; width,height = record['width'],record['height']
        if not 0<=x1<x2<=width or not 0<=y1<y2<=height:
            raise ValueError(f'Invalid box: {record["file"]}')
        split = record['split']
        cv2.imwrite(str(output/'images'/split/record['file']),image,[cv2.IMWRITE_JPEG_QUALITY,92])
        (output/'labels'/split/Path(record['file']).with_suffix('.txt')).write_text(
            f'0 {(x1+x2)/2/width:.6f} {(y1+y2)/2/height:.6f} {(x2-x1)/width:.6f} {(y2-y1)/height:.6f}\n')
    # Retain held-in-hand examples and negatives, exclusively in training.
    previous_data = Path(__file__).parent/'datasets/user_pills_corrective'
    for image in (previous_data/'images/train').glob('*.jpg'):
        name = 'hand_'+image.name
        shutil.copy2(image,output/'images/train'/name)
        shutil.copy2(previous_data/'labels/train'/image.with_suffix('.txt').name,
                     output/'labels/train'/Path(name).with_suffix('.txt'))
    (output/'data.yaml').write_text(f'path: {output.resolve()}\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n  0: pill\n')
    (output/'manifest.json').write_text(json.dumps({'review':str(review_path.resolve()),
        'split_note':'15-second capture groups are not shared across splits; nearby shots across group boundaries can still be similar.',
        'images':records},indent=2)+'\n')
    print({split:len(list((output/'images'/split).glob('*.jpg'))) for split in ('train','val','test')})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['propose','export'])
    parser.add_argument('--source',type=Path,default=Path('datasets/clean_pills'))
    parser.add_argument('--review',type=Path,default=Path('datasets/clean_pills_review/review.json'))
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    if args.stage=='propose':
        propose(args.source,args.output)
    else:
        export(args.review,args.output)
