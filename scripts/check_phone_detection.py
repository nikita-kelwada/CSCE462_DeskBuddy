"""Inspect real phone detections without initializing or commanding motors.

Stop the robot controller before using the camera, then run:
    python3 scripts/check_phone_detection.py
The saved image shows body boxes in green and phone boxes in yellow.
Use --image /path/to/camera-frame.jpg to inspect an already oriented image instead.
"""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.config import load_config
from deskbuddy.hardware import PersonDetector, PiCamera


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=str(Path(__file__).resolve().parents[1] / 'config.deskbuddy.json'))
    parser.add_argument('--image', help='Use an existing, already oriented camera image')
    parser.add_argument('--frames', type=int, default=6)
    parser.add_argument('--output', default='/tmp/phone_detection_check.jpg')
    parser.add_argument('--baseline', action='store_true', help='Disable the NanoDet close-up pass (NanoDet only)')
    args = parser.parse_args(argv)
    if args.frames < 1:
        parser.error('--frames must be positive')
    config = load_config(args.config)
    if config.vision_backend != 'person':
        parser.error('Phone detection requires vision_backend="person" in the selected configuration')
    import cv2
    detector = PersonDetector(config)
    detector.phone_scan = config.phone_backend == 'emrecan' or not args.baseline
    camera = None
    try:
        image = cv2.imread(args.image) if args.image else None
        if args.image and image is None:
            parser.error(f'Cannot read image: {args.image}')
        if not args.image:
            camera = PiCamera(config)
            time.sleep(1)
        best, best_score = None, -1
        for i in range(1 if args.image else args.frames):
            frame = image.copy() if image is not None else camera.frame()
            if frame is None:
                print('Camera returned no frame', file=sys.stderr)
                return 1
            detector.detect(frame)
            info = detector.phone_diagnostics()
            print(f'frame {i+1}: people={info["people"]} phones={info["phones"]} '
                  f'best_phone_score={info["peak_score"]:.3f} threshold={info["threshold"]:.3f} '
                  f'associated={info["associated"]} closeup={info["closeup"]} '
                  f'model={info["model"]}: {info["message"]}')
            for boxes, name, color in ((detector.person.people, 'person', (70, 210, 100)),
                                       (detector.person.phones, 'phone', (0, 220, 255))):
                for x, y, w, h, score in boxes:
                    cv2.rectangle(frame, (x, y), (x+w, y+h), color, 2)
                    cv2.putText(frame, f'{name} {score:.2f}', (x, max(16, y-5)),
                                cv2.FONT_HERSHEY_SIMPLEX, .5, color, 1)
            if info['peak_score'] > best_score:
                best, best_score = frame, info['peak_score']
            if camera is not None and i+1 < args.frames:
                time.sleep(.3)
        if not cv2.imwrite(args.output, best):
            print(f'Cannot save image: {args.output}', file=sys.stderr)
            return 1
        print(f'Saved highest-scoring frame to {args.output}. No motors were initialized.')
        return 0
    finally:
        detector.close()
        if camera is not None:
            camera.close()


if __name__ == '__main__':
    raise SystemExit(main())
