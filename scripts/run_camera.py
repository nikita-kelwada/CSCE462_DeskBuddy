"""Check camera tracking; optionally save the latest hardware JPEG frame."""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.camera import MockCamera, PersonTracker
from deskbuddy.config import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hardware', action='store_true', help='Open configured USB/Pi camera')
    parser.add_argument('--config')
    parser.add_argument('--duration', type=float, default=10)
    parser.add_argument('--output', help='Write a hardware JPEG frame to this path')
    args = parser.parse_args()
    if not 0 < args.duration <= 3600:
        parser.error('duration must be between 0 and 3600 seconds')
    config = load_config(args.config)
    camera = PersonTracker(config) if args.hardware else MockCamera(config)
    print('Camera check:', 'hardware' if args.hardware else 'simulation')
    saved = False
    healthy = False
    try:
        camera.start()
        until = time.monotonic() + args.duration
        while time.monotonic() < until:
            person = camera.snapshot()
            healthy = person.valid and time.monotonic() - person.timestamp <= config.camera_timeout
            print(f'valid={healthy} person={person.detected} horizontal={person.x:+.2f}', flush=True)
            if args.hardware and args.output:
                frame = camera.preview()
                if frame:
                    Path(args.output).write_bytes(frame)
                    saved = True
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        camera.close()
    return 0 if healthy and (not args.output or saved) else 1


if __name__ == '__main__':
    raise SystemExit(main())
