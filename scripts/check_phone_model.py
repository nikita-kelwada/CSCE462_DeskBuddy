"""Evaluate the trained YOLO11 ONNX model or benchmark the full local pipeline.

Evaluation folders: phone/ (held/in use), no_phone/, desk_phone/ (visible but not held).
This tool initializes no motors and does not change the active robot configuration.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import platform
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
DEFAULT_MODEL = ROOT/'data/phone_training/runs/phone_finetune/weights/best.onnx'
IMAGE_EXTENSIONS = {'.jpg','.jpeg','.png','.webp'}


class PhoneModel:
    """YOLOv8/11 ONNX adapter with explicit classes, RGB input and camera coordinates."""
    def __init__(self, model, threads=2, class_count=80, phone_class=67):
        import cv2
        import numpy as np
        self.cv, self.np = cv2, np
        if class_count < 1 or not 0 <= phone_class < class_count:
            raise ValueError('Phone class must be within the model class count.')
        self.class_count, self.phone_class = class_count, phone_class
        cv2.setNumThreads(threads)
        self.net = cv2.dnn.readNet(str(model))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)

    def detect(self, frame, threshold=.25):
        cv, np = self.cv, self.np
        started = time.perf_counter()
        h,w = frame.shape[:2]
        scale = 640/max(h,w)
        nh,nw = round(h*scale),round(w*scale)
        top,left = (640-nh)//2,(640-nw)//2
        resized = cv.resize(frame,(nw,nh))
        padded = cv.copyMakeBorder(resized,top,640-nh-top,left,640-nw-left,
                                   cv.BORDER_CONSTANT,value=(114,114,114))
        blob = cv.dnn.blobFromImage(padded,1/255.,swapRB=True)
        preprocessed = time.perf_counter()
        self.net.setInput(blob)
        raw = self.net.forward()
        inferred = time.perf_counter()
        channels = 4+self.class_count
        if raw.ndim != 3 or raw.shape[0] != 1 or raw.shape[1] != channels or not np.isfinite(raw).all():
            raise ValueError(f'Expected finite YOLO output (1,{channels},N), got {raw.shape}')
        predictions = raw[0].T
        score_column = 4+self.phone_class
        keep = ((predictions[:,4:].argmax(axis=1)==self.phone_class)
                & (predictions[:,score_column]>=threshold))
        boxes,scores = [],[]
        for p in predictions[keep]:
            cx,cy,bw,bh = map(float,p[:4])
            if bw > 0 and bh > 0:
                boxes.append([cx-bw/2,cy-bh/2,bw,bh])
                scores.append(float(p[score_column]))
        found = []
        for index in np.asarray(cv.dnn.NMSBoxes(boxes,scores,threshold,.7)).ravel():
            index = int(index)
            x,y,bw,bh = boxes[index]
            xyxy = [max(0,(x-left)/scale),max(0,(y-top)/scale),
                    min(w,(x+bw-left)/scale),min(h,(y+bh-top)/scale)]
            if xyxy[2] > xyxy[0] and xyxy[3] > xyxy[1]:
                found.append({'xyxy':xyxy,'score':scores[index]})
        finished = time.perf_counter()
        return found, {'preprocess_ms':(preprocessed-started)*1000,
                       'inference_ms':(inferred-preprocessed)*1000,
                       'postprocess_ms':(finished-inferred)*1000,
                       'detector_total_ms':(finished-started)*1000}


def filter_boxes(boxes, height, *, ignore_bottom=0., min_aspect=0., max_aspect=None):
    kept = []
    for box in boxes:
        x1,y1,x2,y2 = box['xyxy']
        aspect = (x2-x1)/(y2-y1)
        if ignore_bottom and (y1+y2)/2 >= height*(1-ignore_bottom):
            continue
        if aspect < min_aspect or (max_aspect is not None and aspect > max_aspect):
            continue
        kept.append(box)
    return kept


def metrics(truths, predictions):
    tp = sum(t and p for t,p in zip(truths,predictions))
    fp = sum(not t and p for t,p in zip(truths,predictions))
    fn = sum(t and not p for t,p in zip(truths,predictions))
    tn = sum(not t and not p for t,p in zip(truths,predictions))
    return {'tp':tp,'fp':fp,'fn':fn,'tn':tn,
            'precision':tp/(tp+fp) if tp+fp else None,
            'recall':tp/(tp+fn) if tp+fn else None,
            'false_positive_rate':fp/(fp+tn) if fp+tn else None}


def training_hashes():
    path = ROOT/'data/phone_training/dataset/manifest.json'
    if not path.is_file():
        return None
    hashes = set()
    for record in json.loads(path.read_text()):
        hashes.add(record['source_sha256'])
        prepared = Path(record['prepared_image'])
        if prepared.is_file():
            hashes.add(hashlib.sha256(prepared.read_bytes()).hexdigest())
    return hashes


def match_boxes(truths, predictions, threshold=.5):
    from scripts.train_phone_detector import iou
    unmatched = set(range(len(truths)))
    hits = 0
    for prediction in sorted(predictions,key=lambda b:b['score'],reverse=True):
        index = max(unmatched,key=lambda i:iou(truths[i],prediction['xyxy']),default=None)
        if index is not None and iou(truths[index],prediction['xyxy']) >= threshold:
            hits += 1
            unmatched.remove(index)
    return {'tp':hits,'fp':len(predictions)-hits,'fn':len(truths)-hits}


def evaluate(args, detector):
    rows = []
    known = training_hashes()
    annotation_path = getattr(args,'annotations',None)
    annotations = ({r['file']:r['boxes'] for r in json.loads(annotation_path.read_text())['images']}
                   if annotation_path is not None else None)
    for category in ('phone','no_phone','desk_phone'):
        for path in sorted((args.data/category).rglob('*')):
            if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file():
                continue
            reused = known is not None and hashlib.sha256(path.read_bytes()).hexdigest() in known
            if reused and not args.allow_training_images:
                raise ValueError(f'{path} was used for training; use new photos for an independent test.')
            frame = detector.cv.imread(str(path))
            if frame is None:
                raise ValueError(f'Cannot read {path}')
            boxes,timing = detector.detect(frame,min(args.thresholds))
            labels = None
            if annotations is not None:
                if path.name not in annotations:
                    raise ValueError(f'Missing evaluation annotation for {path.name}')
                h,w = frame.shape[:2]
                labels = []
                for x1,y1,x2,y2 in annotations[path.name]:
                    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                        raise ValueError(f'Invalid evaluation box for {path.name}')
                    labels.append([x1*w,y1*h,x2*w,y2*h])
                if category!='no_phone' and not labels:
                    raise ValueError(f'Positive image has no phone annotation: {path.name}')
            filtered = filter_boxes(boxes,frame.shape[0],ignore_bottom=args.ignore_bottom,
                                    min_aspect=args.min_aspect,max_aspect=args.max_aspect)
            rows.append({'file':str(path),'category':category,'training_reuse':bool(reused),
                         'raw_boxes':boxes,'filtered_boxes':filtered,'ground_truth_boxes':labels,'timing':timing})
    if not rows:
        raise ValueError('No images found. Use phone/, no_phone/, and optionally desk_phone/ subfolders.')
    summary = []
    for threshold in args.thresholds:
        raw = [any(b['score']>=threshold for b in r['raw_boxes']) for r in rows]
        filtered = [any(b['score']>=threshold for b in r['filtered_boxes']) for r in rows]
        item = {'threshold':threshold,
                'object_presence':metrics([r['category']!='no_phone' for r in rows],raw),
                'baseline_use_cue':metrics([r['category']=='phone' for r in rows],raw),
                'filtered_use_cue':metrics([r['category']=='phone' for r in rows],filtered),
                'positive_images_removed_by_filter':sum(r['category']=='phone' and a and not b
                                                        for r,a,b in zip(rows,raw,filtered)),
                'by_category':{}}
        for category in ('phone','no_phone','desk_phone'):
            pairs = [(r,p) for r,p in zip(rows,filtered) if r['category']==category]
            item['by_category'][category] = {'images':len(pairs),'triggered':sum(p for _,p in pairs)}
        if annotations is not None:
            for key,source in [('localization','raw_boxes'),('filtered_localization','filtered_boxes')]:
                matches = [match_boxes(r['ground_truth_boxes'],[b for b in r[source] if b['score']>=threshold])
                           for r in rows]
                item[key] = {'iou_threshold':.5,'correctly_localized_images':sum(r['tp']>0 for r in matches),
                             **{k:sum(r[k] for r in matches) for k in ('tp','fp','fn')}}
        summary.append(item)
    return {'scope':'training-image fit only' if any(r['training_reuse'] for r in rows)
                   else 'unseen candidates; exact-file overlap check passed' if known is not None
                   else 'independence unverified: training manifest unavailable',
            'metric_scope':'image-level phone presence and cue eligibility, not mAP or verified phone activity',
            'training_overlap_checked':known is not None,'images':len(rows),
            'coverage':{category:sum(r['category']==category for r in rows)
                        for category in ('phone','no_phone','desk_phone')},
            'limitations':(['No no-phone images: background false positives cannot be estimated.']
                           if not any(r['category']=='no_phone' for r in rows) else [])
                           + (['No desk-phone images: desk-vs-hand filtering is not validated.']
                              if not any(r['category']=='desk_phone' for r in rows) else []),
            'filters':{'ignore_bottom':args.ignore_bottom,'min_aspect':args.min_aspect,'max_aspect':args.max_aspect},
            'summary':summary,'per_image':rows}


def benchmark(args, detector):
    import numpy as np
    camera = None
    if args.camera:
        from deskbuddy.config import load_config
        from deskbuddy.hardware import PiCamera
        camera = PiCamera(load_config(args.config))
    rows = []
    try:
        for i in range(args.warmup+args.frames):
            started = time.perf_counter()
            frame = camera.frame() if camera is not None else detector.cv.imread(str(args.image))
            captured = time.perf_counter()
            if frame is None:
                raise ValueError('No image/frame available')
            _,timing = detector.detect(frame,.25)
            finished = time.perf_counter()
            if i >= args.warmup:
                rows.append(dict(timing,frame_read_ms=(captured-started)*1000,total_ms=(finished-started)*1000))
    finally:
        if camera is not None:
            camera.close()
    result = {'frames':len(rows),'warmup_frames_excluded':args.warmup,
              'source':'live camera capture' if args.camera else 'image file read and decode; not live camera latency',
              'stages':{key:{'mean_ms':float(np.mean([r[key] for r in rows])),
                              'p50_ms':float(np.percentile([r[key] for r in rows],50)),
                              'p95_ms':float(np.percentile([r[key] for r in rows],95))} for key in rows[0]}}
    result['pipeline_fps'] = 1000/result['stages']['total_ms']['mean_ms']
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='mode',required=True)
    for name in ('evaluate','benchmark'):
        sub = commands.add_parser(name)
        sub.add_argument('--model',type=Path,default=DEFAULT_MODEL)
        sub.add_argument('--threads',type=int,default=2)
        sub.add_argument('--class-count',type=int,default=80)
        sub.add_argument('--phone-class',type=int,default=67)
        sub.add_argument('--output',type=Path,required=True)
        if name == 'evaluate':
            sub.add_argument('--data',type=Path,required=True)
            sub.add_argument('--annotations',type=Path,help='Optional normalized phone boxes for correct-region matching')
            sub.add_argument('--thresholds',type=float,nargs='+',default=[.25,.45,.5,.55])
            sub.add_argument('--ignore-bottom',type=float,default=0.)
            sub.add_argument('--min-aspect',type=float,default=0.)
            sub.add_argument('--max-aspect',type=float)
            sub.add_argument('--allow-training-images',action='store_true')
        else:
            source = sub.add_mutually_exclusive_group(required=True)
            source.add_argument('--image',type=Path)
            source.add_argument('--camera',action='store_true')
            sub.add_argument('--config',default=str(ROOT/'config.deskbuddy.json'))
            sub.add_argument('--frames',type=int,default=60)
            sub.add_argument('--warmup',type=int,default=5)
    args = parser.parse_args(argv)
    if (args.threads < 1 or not args.model.is_file()
            or args.class_count < 1 or not 0 <= args.phone_class < args.class_count):
        parser.error('Provide an existing ONNX model, positive thread count, and valid class mapping.')
    if args.mode == 'evaluate':
        if (not args.data.is_dir() or (args.annotations is not None and not args.annotations.is_file())
                or any(not math.isfinite(v) or not 0<v<=1 for v in args.thresholds)
                or not 0<=args.ignore_bottom<1 or not math.isfinite(args.min_aspect) or args.min_aspect<0
                or (args.max_aspect is not None and (not math.isfinite(args.max_aspect) or args.max_aspect<=args.min_aspect))):
            parser.error('Invalid evaluation directory, thresholds, or filter bounds.')
    elif args.frames < 1 or args.warmup < 0:
        parser.error('Use a positive frame count and a nonnegative warmup count.')
    detector = PhoneModel(args.model,args.threads,args.class_count,args.phone_class)
    result = evaluate(args,detector) if args.mode == 'evaluate' else benchmark(args,detector)
    result.update(model=str(args.model.resolve()),model_sha256=hashlib.sha256(args.model.read_bytes()).hexdigest(),
                  opencv=detector.cv.__version__,platform=platform.platform(),machine=platform.machine(),threads=args.threads,
                  class_count=args.class_count,phone_class=args.phone_class)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='per_image'},indent=2))


if __name__ == '__main__':
    main()
