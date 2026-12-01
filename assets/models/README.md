# Shared vision models

- `person_detection_nanodet_2022nov.onnx`: whole-body person detector.
- `face_detection_yunet_2023mar.onnx`: face detector and close-up fallback.
- `phone_usage_emrecan.onnx`: Emrecan YOLO11m, single class `phone_usage`,
  640x640 RGB input scaled to [0,1], centered letterbox fill 114; output (1,5,8400).
  Exported with Ultralytics 8.4.224, ONNX opset 17, CPU, no simplification.
  `phone_usage_emrecan.json` records the pinned upstream revision and source/export
  SHA-256 hashes. Recreate with `scripts/setup_phone_model.py` in the isolated
  export environment (`requirements-phone-training.txt`).

NanoDet and YuNet remain shared by `deskbuddy/hardware.py` and the older
`scripts/hardware/diagnostics.py`. Emrecan is used by the application and production
phone-check scripts, not by that older hardware diagnostics copy. All models load
locally; no runtime model download is required.

Phone weights source:
https://github.com/emrecanguldogan/Phone_Usage_Detection/tree/f05fedc16a34825177b39ca9936d28b3e7c8c849
The upstream repository has no explicit model license file at this revision;
the code repository's availability alone does not establish redistribution terms.
