"""Fine-tune official YOLO11 weights on all annotated local phone photos.

Requires a separate environment with ultralytics, torch, pillow and onnx.
All images are training data; reported fit checks are NOT held-out accuracy.
The active robot detector and its configuration are never modified.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def prepare(source, annotations, output):
    from PIL import Image, ImageDraw, ImageOps
    records = json.loads(annotations.read_text())['images']
    images = sorted(p for p in source.iterdir() if p.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'})
    if {p.name for p in images} != {r['file'] for r in records}:
        raise ValueError('Every source image must have an annotation; update annotations.json before training.')
    image_dir, label_dir = output/'images/train', output/'labels/train'
    image_dir.mkdir(parents=True, exist_ok=True)
    label_dir.mkdir(parents=True, exist_ok=True)
    previews = output/'annotations'
    previews.mkdir(exist_ok=True)
    for record in records:
        path = source/record['file']
        record['source_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as raw:
            image = ImageOps.exif_transpose(raw).convert('RGB')
        record['oriented_size'] = list(image.size)
        target = image_dir/(path.stem+'.jpg')
        image.save(target, quality=95)
        lines = []
        for x1,y1,x2,y2 in record['boxes']:
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError(f'Invalid phone box in {path.name}')
            lines.append(f'67 {(x1+x2)/2:.8f} {(y1+y2)/2:.8f} {x2-x1:.8f} {y2-y1:.8f}')
        (label_dir/(path.stem+'.txt')).write_text('\n'.join(lines)+'\n')
        record['prepared_image'] = str(target.resolve())
        image.thumbnail((1200,1200))
        draw = ImageDraw.Draw(image)
        w,h = image.size
        for x1,y1,x2,y2 in record['boxes']:
            draw.rectangle((round(x1*w),round(y1*h),round(x2*w),round(y2*h)), outline='yellow', width=3)
        image.save(previews/(path.stem+'.jpg'))
    (output/'manifest.json').write_text(json.dumps(records,indent=2)+'\n')
    return records


def iou(a, b):
    overlap = max(0,min(a[2],b[2])-max(a[0],b[0])) * max(0,min(a[3],b[3])-max(a[1],b[1]))
    union = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - overlap
    return overlap/union if union > 0 else 0


def fit_check(model, records, output, name, device):
    results = model.predict(source=[r['prepared_image'] for r in records], classes=[67],
                            imgsz=640, conf=.25, device=device, save=True,
                            project=str(output/'predictions'), name=name, exist_ok=True, verbose=False)
    rows = []
    for record,result in zip(records,results):
        h,w = result.orig_shape
        boxes = result.boxes.xyxy.cpu().tolist()
        scores = result.boxes.conf.cpu().tolist()
        truths = [[x1*w,y1*h,x2*w,y2*h] for x1,y1,x2,y2 in record['boxes']]
        matches = [max((iou(truth,box) for box in boxes),default=0) for truth in truths]
        rows.append({'image':record['file'], 'phone_boxes':boxes, 'scores':scores,
                     'best_iou_per_label':matches, 'labels_matched_at_iou_50':sum(v >= .5 for v in matches)})
    report = {'scope':'training-image fit check; not held-out accuracy', 'images':len(rows),
              'labels':sum(len(r['boxes']) for r in records),
              'matched_labels':sum(r['labels_matched_at_iou_50'] for r in rows), 'per_image':rows}
    (output/(name+'.json')).write_text(json.dumps(report,indent=2)+'\n')
    print(f'{name}: matched {report["matched_labels"]}/{report["labels"]} training labels at IoU >= .5', flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=ROOT/'phonetraining/1')
    parser.add_argument('--output',type=Path,default=ROOT/'data/phone_training')
    parser.add_argument('--model',type=Path,default=ROOT/'data/phone_training/yolo11n.pt')
    parser.add_argument('--epochs',type=int,default=40)
    parser.add_argument('--device',default='auto')
    parser.add_argument('--name',default='phone_finetune')
    parser.add_argument('--prepare-only',action='store_true')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True,exist_ok=True)
    records = prepare(args.source,args.source/'annotations.json',output/'dataset')
    print(f'Prepared {len(records)} annotated training photos. No held-out validation set.',flush=True)
    if args.prepare_only:
        return
    if not args.model.is_file():
        parser.error('Download the official pretrained YOLO11n weights to --model first.')
    if args.epochs < 1:
        parser.error('--epochs must be positive')
    # Local-only training; keep package caches/settings inside the output directory.
    os.environ['YOLO_CONFIG_DIR'] = str(output/'.yolo')
    os.environ['MPLCONFIGDIR'] = str(output/'.matplotlib')
    os.environ['YOLO_OFFLINE'] = 'true'
    os.environ['PYTORCH_ENABLE_MPS_FALLBACK'] = '1'
    import torch
    import ultralytics
    from ultralytics import YOLO, settings
    settings.update({key:False for key in ('sync','hub','wandb','clearml','comet','dvc','mlflow','raytune','tensorboard') if key in settings})
    torch.set_num_threads(4)
    device = args.device if args.device != 'auto' else 'mps' if torch.backends.mps.is_available() else 'cpu'
    print(f'Training device: {device}',flush=True)
    model = YOLO(str(args.model.resolve()))
    if model.names.get(67) != 'cell phone':
        raise ValueError('Expected pretrained COCO phone class 67')
    # Retain the pretrained 80-class head rather than randomly initializing a
    # new one-class classifier. This artifact is trained/evaluated for phones only.
    dataset = {'path':str((output/'dataset').resolve()), 'train':'images/train', 'val':'images/train',
               'names':[model.names[i] for i in range(len(model.names))]}
    data = output/'dataset/data.yaml'
    data.write_text(json.dumps(dataset,indent=2)+'\n')  # JSON is valid YAML
    before = fit_check(model,records,output,'pretrained_fit',device)
    model.train(data=str(data),epochs=args.epochs,imgsz=640,batch=4,device=device,workers=0,
                classes=[67],freeze=10,optimizer='AdamW',lr0=.0005,lrf=.1,cos_lr=True,
                patience=0,seed=42,deterministic=True,amp=False,cache='ram',
                degrees=12,translate=.08,scale=.25,fliplr=.5,mosaic=.3,close_mosaic=5,
                project=str(output/'runs'),name=args.name,exist_ok=False,plots=True)
    run = Path(model.trainer.save_dir)
    weights = run/'weights/best.pt'
    if not weights.is_file():
        weights = run/'weights/last.pt'
    trained = YOLO(str(weights))
    after = fit_check(trained,records,output,'finetuned_fit',device)
    exported = trained.export(format='onnx',imgsz=640,batch=1,opset=17,simplify=False,device='cpu')
    report = {'base_model':str(args.model.resolve()),'weights':str(weights.resolve()),'onnx':str(exported),
              'base_sha256':hashlib.sha256(args.model.read_bytes()).hexdigest(),
              'weights_sha256':hashlib.sha256(weights.read_bytes()).hexdigest(),
              'onnx_sha256':hashlib.sha256(Path(exported).read_bytes()).hexdigest(),
              'epochs':args.epochs,'device':device,'ultralytics':ultralytics.__version__,
              'torch':torch.__version__,'source_images':len(records),'training_scope':'cell phone class 67 only',
              'validation_scope':'All photos used in training; fit numbers do not measure generalization.',
              'pretrained_matched_labels':before['matched_labels'],'finetuned_matched_labels':after['matched_labels'],
              'active_robot_model_changed':False}
    (output/'training_report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2),flush=True)


if __name__ == '__main__':
    main()
