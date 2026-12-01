"""Install the pinned Emrecan checkpoint as a local OpenCV ONNX phone model.

Export dependencies: requirements-phone-training.txt (not needed by the robot at runtime).
Alternatively copy the already exported assets/models/phone_usage_emrecan.onnx to the Pi.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REVISION = 'f05fedc16a34825177b39ca9936d28b3e7c8c849'
URL = f'https://raw.githubusercontent.com/emrecanguldogan/Phone_Usage_Detection/{REVISION}/models/best.pt'
SOURCE_SHA256 = 'f2fd7134a6f85745d5e0d409d82a927aa48a23c1831c706176443db0c502eb6c'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT/'data/phone_training/emrecan-phone-usage.pt')
    parser.add_argument('--output', type=Path, default=ROOT/'assets/models/phone_usage_emrecan.onnx')
    args = parser.parse_args(argv)
    metadata_path = args.output.with_suffix('.json')
    if args.output.exists():
        metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
        actual = hashlib.sha256(args.output.read_bytes()).hexdigest()
        if metadata.get('source_sha256') != SOURCE_SHA256 or metadata.get('onnx_sha256') != actual:
            parser.error('Existing model has no matching provenance/hash; use another --output path.')
        print(f'Emrecan model already installed and verified: {args.output}')
        return 0
    cache = ROOT/'data/phone_training'
    cache.mkdir(parents=True, exist_ok=True)
    os.environ['YOLO_CONFIG_DIR'] = str(cache/'.yolo')
    os.environ['MPLCONFIGDIR'] = str(cache/'.matplotlib')
    os.environ['YOLO_OFFLINE'] = 'true'
    try:
        from ultralytics import YOLO, settings
    except ImportError:
        parser.error('Install requirements-phone-training.txt in an export environment, or copy the exported ONNX file.')
    if not args.source.exists():
        args.source.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.source.with_suffix('.download')
        urllib.request.urlretrieve(URL, temporary)
        if hashlib.sha256(temporary.read_bytes()).hexdigest() != SOURCE_SHA256:
            parser.error('Downloaded checkpoint hash differs from the pinned source.')
        temporary.replace(args.source)
    if hashlib.sha256(args.source.read_bytes()).hexdigest() != SOURCE_SHA256:
        parser.error('Source checkpoint hash differs from the pinned source.')
    settings.update({k: False for k in ('sync','hub','wandb','clearml','comet','dvc','mlflow','raytune','tensorboard') if k in settings})
    model = YOLO(str(args.source))
    if model.names != {0: 'phone_usage'}:
        parser.error('Unexpected model class mapping.')
    exported = Path(model.export(format='onnx', imgsz=640, batch=1, opset=17, simplify=False, device='cpu'))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(exported, args.output)
    metadata_path.write_text(json.dumps({'source_url': URL, 'source_revision': REVISION,
                                        'source_sha256': SOURCE_SHA256,
                                        'onnx_sha256': hashlib.sha256(args.output.read_bytes()).hexdigest(),
                                        'classes': {'0': 'phone_usage'}, 'input_size': 640}, indent=2)+'\n')
    print(f'Installed Emrecan phone model: {args.output}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
