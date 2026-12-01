# Phone-model evaluation and latency checks

The reports below record comparisons made before activating a replacement.
The robot profile now selects Emrecan (`phone_backend: "emrecan"`), as requested,
accepting the known calculator confusion. NanoDet remains the person detector.
The evaluation CLI itself runs separately from the robot pipeline.
These tools initialize no motors and do not enable a detector or spatial filter
in the application. They use OpenCV CPU inference; training dependencies are not
required to run an exported ONNX model.

## Unseen examples

Create a dataset directory containing `phone/`, `no_phone/`, and optionally
`desk_phone/`. Put held/used phone images in `phone/`; put visible phones resting
on the desk in `desk_phone/`. The latter are phone-object positives but should not
trigger an in-use cue. No-phone images should include wallets, calculators,
notebooks, and hands near a face without a phone. Subfolders can organize angles,
cases, lighting, and near/far positions.

Do not train on this set. Near-identical exports or successive frames do not
constitute independent trials. The script checks exact hashes against the local
training manifest when available; this does not detect all resized or recompressed
copies. `--allow-training-images` is available for debugging but marks the report
as training fit. Supply the training manifest with the project when moving this
evaluation to another machine, or the independence check will be unavailable.

```sh
.venv/bin/python scripts/check_phone_model.py evaluate \
  --data phoneevaluation \
  --thresholds 0.25 0.45 0.50 0.55 \
  --output data/phone_training/unseen_evaluation_report.json
```

Reports contain per-image boxes/scores, counts by category, image-level recall,
and false-positive rate when negative examples exist. They do not compute mAP or
prove that a detected phone is being used. Positive-only results cannot establish
false-positive performance; the report explicitly records missing categories.

For location-aware evaluation, supply `--annotations phonetraining/2/annotations.json`
with the prepared `--data data/phone_training/unseen_evaluation` dataset. These
manually reviewed labels describe the phone boxes in the 19 held-out photos,
after EXIF orientation. A match requires IoU of at least 0.5; duplicate boxes and
boxes on unrelated clothing count as false detections. Image-level presence alone
can overstate success when the detector labels the wrong object.

The local December 1 comparison, using identical OpenCV inference and these labels:

| Confidence | Pretrained YOLO11n: correctly located | Fine-tuned: correctly located |
| --- | --- | --- |
| 0.25 | 5/19 | 16/19 |
| 0.45 | 2/19 | 10/19 |
| 0.50 | 2/19 | 7/19 |
| 0.55 | 2/19 | 4/19 |

At 0.25 the fine-tuned model also produced 17 unmatched boxes, including duplicates,
poorly aligned boxes, and incorrect objects. This is not 17 no-phone false alarms:
all 19 photos contain a held phone. No-phone and desk-phone performance remains
unmeasured in that first report. Several photos have very similar poses, limiting independence. The
combined bottom-20%/maximum-aspect-1.0 filter reduced correct localization from
16 to 11 images at 0.25, so these filters remain disabled. These results describe
the candidate YOLO model, not the active NanoDet application.

### No-phone follow-up

`phonetraining/3` adds 18 visually reviewed no-phone examples: a book, calculator
(including its phone-like back), laptop, and empty hands near the face. Originals
remain untouched and none were used for training. The prepared combined test is
`data/phone_training/unseen_evaluation`, with labels in its `combined_annotations.json`.
Reports `combined_evaluation_report.json` and `combined_pretrained_report.json`
include all 37 photos. At confidence 0.25 the fine-tuned model triggers on 9/18
negative images (50%); at 0.45, 0.50, and 0.55 it still triggers on 7/18 (38.9%).
The pretrained nano model triggers on 6/18 at 0.25 and 4/18 at higher tested
thresholds, while detecting fewer real phones. Raising the threshold does not
resolve the fine-tuned model's calculator confusion. The annotated negative
preview is `data/phone_training/negative_detections_preview.jpg`.

These are image-level detections, not measured live reminder events: application
persistence rules are not exercised. Desk-phone behavior remains untested.

The stronger, unmodified official YOLO11s weights were also exported to ONNX and
tested using the identical adapter, inputs, and labels. See
`data/phone_training/combined_yolo11s_report.json`:

| Confidence | Correctly located held phones | No-phone images incorrectly flagged |
| --- | --- | --- |
| 0.25 | 12/19 | 6/18 |
| 0.45 | 9/19 | 4/18 |
| 0.50 | 7/19 | 4/18 |
| 0.55 | 6/19 | 4/18 |

The calculator remains a high-confidence phone prediction, including its front
at approximately 0.88. Larger generic weights help some cases but do not solve
this confusion. No candidate replaces the active application model in this check.

### Rejected phone-specific candidate

The downloadable `IndUSV/yolov8n-mobile-phone` checkpoint was tested at revision
`297dae382bea800d4f946f8055bf58119ba4c24c`. Its actual class mapping is
`{0: mobile_phone}`. The evaluator supports this single-class YOLOv8 export with
`--class-count 1 --phone-class 0`; the default remains 80-class COCO with phone 67.
The checkpoint was exported locally at 640 pixels, opset 17, without simplification.
At 0.25 it correctly localized 0/19 phones and flagged 18/18 negatives. At 0.55
it still localized 0/19 and flagged 11/18 negatives. Original PyTorch predictions
on IMG_7070 and IMG_0227 agreed with the ONNX behavior (missing the phone and
labeling people, respectively). The model card is not evidence of fitness for
this application; this candidate is rejected. Full results:
`data/phone_training/combined_specialist_report.json`.

Source: https://huggingface.co/IndUSV/yolov8n-mobile-phone

The `aliheibatian/yolo-mobile-use-detection` published YOLO11m ONNX model was also
checked with its declared single `mobile_used` class. At 0.25 it correctly located
phones in 5/19 images and flagged 12/18 negatives; at 0.55 it correctly located
2/19 and flagged 6/18 negatives. It is also unsuitable on this test set. Report:
`data/phone_training/combined_mobile_use_report.json`.
Source: https://github.com/aliheibatian/yolo-mobile-use-detection

### User-supplied Emrecan and Aarya108 checkpoints

Both original checkpoints were downloaded and exported locally with the same
640-pixel/opset-17 settings, without retraining. Both declare a single class
(Emrecan: `phone_usage`; Aarya108: `phone`). Source and export hashes and class
names are recorded in `data/phone_training/<name>-metadata.json`.

| Model | Confidence | Tight phone localization (IoU >= 0.5) | No-phone false alarms |
| --- | --- | --- | --- |
| Emrecan YOLO11m | 0.25 | 6/19 | 5/18 |
| Emrecan YOLO11m | 0.50 | 5/19 | 3/18 |
| Emrecan YOLO11m | 0.80 | 5/19 | 3/18 |
| Aarya108 YOLOv8m | 0.25 | 4/19 | 8/18 |
| Aarya108 YOLOv8m | 0.50 | 3/19 | 6/18 |
| Aarya108 YOLOv8m | 0.80 | 2/19 | 4/18 |

Tight localization is not equivalent to phone-use recall: Emrecan frequently
draws a larger hand-and-phone box. Visual review also found genuine failures:
missed raised/angled phones and phone-usage boxes on the other person's clothing.
At 0.50, Emrecan's three negative triggers are the calculator-back images
IMG_0217/0218/0219, with scores about 0.87; these persist at 0.80. Aarya108 also
flags that calculator, the laptop, and a background object. Neither checkpoint
resolves the demonstrated calculator confusion. Pi latency remains unmeasured;
these medium models have roughly 20M and 26M parameters, respectively.

Reports and annotated previews are saved under `data/phone_training` as
`combined_emrecan-phone-usage_report.json`, `emrecan-phone-usage-preview.jpg`,
`combined_aarya-smartphone_report.json`, and `aarya-smartphone-preview.jpg`.
Original photos and active detector configuration remain unchanged.

Sources:
- https://github.com/emrecanguldogan/Phone_Usage_Detection
- https://github.com/Aarya108/Smartphone-Detection-YOLO

## Optional spatial-filter ablation

Filters default to off. A table-region filter rejects boxes whose center lies in
the bottom fraction of the frame; the aspect ratio is box width divided by height.
Test both against real positives before enabling anything: a phone held low or in
landscape orientation can otherwise be incorrectly discarded.

```sh
.venv/bin/python scripts/check_phone_model.py evaluate \
  --data phoneevaluation --ignore-bottom 0.20 --max-aspect 1.0 \
  --output data/phone_training/spatial_filter_ablation.json
```

The report includes baseline and filtered cue metrics and the number of positive
images removed by the filter. These are candidate rules, not enabled app behavior.

## End-to-end timing

Run the camera benchmark on the target Pi after stopping the main controller
so the camera is available:

```sh
python3 scripts/check_phone_model.py benchmark --camera \
  --config config.deskbuddy.json \
  --model data/phone_training/runs/phone_finetune/weights/best.onnx \
  --frames 100 --warmup 10 --threads 2 \
  --output data/phone_training/pi_camera_benchmark.json
```

This measures frame capture, preprocessing, OpenCV ONNX inference, postprocessing,
and overall processing latency, with mean, median, p95 and pipeline throughput.
Warmup frames are excluded. Throughput excludes application scheduling delays and
is not a guarantee of complete robot control-loop performance.

An image-file benchmark works without a camera, but its read stage measures file
decoding, not camera capture. The report identifies the source and host platform:

```sh
.venv/bin/python scripts/check_phone_model.py benchmark \
  --image phonetraining/2/IMG_7070.jpeg --frames 30 --warmup 5 \
  --output data/phone_training/mac_cpu_pipeline_benchmark.json
```

If Pi latency is too high, evaluate NCNN using Ultralytics' official ARM deployment
instructions: https://docs.ultralytics.com/guides/raspberry-pi/ . Measure the same
input set and full pipeline for both formats, including agreement at the selected
score threshold. A twofold speedup or identical predictions is not assumed.
