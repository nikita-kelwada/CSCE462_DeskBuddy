# Local phone fine-tuning data

The seven `IMG_0187.JPG` through `IMG_0193.JPG` photos are all used for training.
The unrelated PDF in this folder is not a training image. Source photos are
preserved unchanged.

`annotations.json` contains visually reviewed, normalized phone bounding boxes
on EXIF-oriented images. The partially hand-covered phone extents are approximate.
`IMG_0190.JPG` has EXIF rotation; the preparation script applies it before saving
the image and writing its YOLO label. Labels use COCO class 67, `cell phone`.

The training recipe starts from official pretrained `yolo11n.pt` weights, retains
the 80-class pretrained head, freezes the first ten backbone layers, and fine-tunes
phone detections with modest geometric/color augmentation. It does not create a
model architecture or train from scratch. Outputs are local and do not replace
the robot's NanoDet model or its configuration.

## Run

Use an isolated Python environment with `requirements-phone-training.txt` installed.
Download official YOLO11n weights from the Ultralytics assets release to
`data/phone_training/yolo11n.pt`, then run from the repository root:

```sh
python scripts/train_phone_detector.py --epochs 40 --device mps
```

Use `--device cpu` on a machine without an Apple GPU, or `--device auto` to select
MPS when available and CPU otherwise. To inspect the prepared images and labels
without importing the training framework:

```sh
python scripts/train_phone_detector.py --prepare-only
```

Outputs under ignored `data/phone_training/` include:

- `dataset/annotations/`: review images with ground-truth phone boxes.
- `dataset/manifest.json`: source hashes, oriented dimensions, and labels.
- `runs/phone_finetune/weights/best.pt` and `last.pt`: trained checkpoints.
- `runs/phone_finetune/weights/best.onnx`: ONNX export when export succeeds.
- `predictions/pretrained_fit/` and `predictions/finetuned_fit/`: detection previews.
- `pretrained_fit.json`, `finetuned_fit.json`, `training_report.json`: results and settings.
- `requirements-lock.txt`: exact packages used for the local run.

## What the numbers mean

There is no independent validation set: all seven photos are training data, and
the trainer's validation path deliberately points to those same photos for a fit
check. Its precision, recall, and mAP are therefore **training fit, not measured
accuracy on unseen images**. The before/after report counts annotated phones
matched at IoU >= 0.5 with a detection score threshold of 0.25.

These photos show one phone/case, one person, and one room. They contain no
no-phone negative examples. Additional unseen photos with and without phones are
needed to evaluate missed detections and false alarms. This phone-focused artifact
has not been validated as a replacement for person detection or robot steering.

Fine-tuning uses Ultralytics' existing model and library; their upstream licensing
continues to apply. See https://www.ultralytics.com/license.
