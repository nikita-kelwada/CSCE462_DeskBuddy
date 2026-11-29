"""Camera orientation + person-detection check with the robot's REAL detector (NanoDet + YuNet).

Stop the robot app first (it owns the camera). Sit where you normally study, about 50 cm in front
of the robot, hands away from the lens, then run:
    python3 scripts/camera_check.py
It takes 6 frames, runs the detector on each as-is AND rotated 180 degrees, and saves
/tmp/camera_check.jpg (as-is) so you can see what the robot sees. If 'rotated 180' finds you
much more often, the camera is mounted upside down: set "camera_rotate_180": true in
config.deskbuddy.json.
"""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.config import load_config
from deskbuddy.hardware import PersonDetector, PiCamera


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=str(Path(__file__).resolve().parents[1] / 'config.deskbuddy.json'))
    parser.add_argument('--frames', type=int, default=6)
    parser.add_argument('--output', default='/tmp/camera_check.jpg')
    args = parser.parse_args()
    config = load_config(args.config)
    import cv2
    camera = PiCamera(config)
    detector = PersonDetector(config)
    hits = {'as-is': 0, 'rotated 180': 0}
    try:
        time.sleep(1.0)                                  # let exposure settle
        frame = None
        for i in range(args.frames):
            frame = camera.frame()
            if frame is None:
                print('camera returned no frame'); return 1
            for name, img in (('as-is', frame), ('rotated 180', cv2.rotate(frame, cv2.ROTATE_180))):
                found = detector.detect(img)
                hits[name] += found is not None
                what = f'{found[4]} x={(found[0] + found[2] / 2) / img.shape[1] * 2 - 1:+.2f} w={found[2] / img.shape[1]:.2f}' if found else 'nobody'
                print(f'frame {i + 1}  {name:12s} {what}')
            time.sleep(0.3)
        cv2.imwrite(args.output, frame)
        print(f'\nsaved {args.output}  (camera_rotate_180 is currently {config.camera_rotate_180})')
        print(f'found you: as-is {hits["as-is"]}/{args.frames}, rotated 180 {hits["rotated 180"]}/{args.frames}')
        if hits['rotated 180'] > hits['as-is'] + 1:
            print('-> the camera looks upside down: set "camera_rotate_180": true in config.deskbuddy.json')
        return 0
    finally:
        camera.close()


if __name__ == '__main__':
    raise SystemExit(main())
