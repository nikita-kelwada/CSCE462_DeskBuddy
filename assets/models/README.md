# Shared vision models

- `person_detection_nanodet_2022nov.onnx`: whole-body person detector.
- `face_detection_yunet_2023mar.onnx`: face detector and close-up fallback.

These are the existing project model files, preserved unchanged and shared by
`deskbuddy/hardware.py` and `scripts/hardware/diagnostics.py`. Default paths are in
`deskbuddy/config.py`. Both load locally; no runtime model download is required.
