#!/usr/bin/env python3
"""Run the production phone detector with no motor/GPIO initialization.

Stop the running controller first so this process can own the Pi camera.
Optional --window shows local annotations; no frames are served over the network.
"""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.camera import Person
from deskbuddy.config import load_config
from deskbuddy.phone_coach import PhoneCoach


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default='config.deskbuddy.json')
    parser.add_argument('--duration', type=float, default=60)
    parser.add_argument('--window', action='store_true', help='Show annotated local camera window; Q quits')
    parser.add_argument('--image', help='Inspect one saved photo instead of opening a camera')
    parser.add_argument('--output', help='Save the last annotated frame to this image path')
    args = parser.parse_args()
    if not 0 < args.duration <= 3600:
        parser.error('--duration must be from 0 to 3600 seconds')
    import cv2
    from deskbuddy.hardware import PiCamera, PersonDetector

    config = load_config(args.config)
    if config.vision_backend != 'person':
        parser.error('Phone detection requires vision_backend="person"')
    detector = PersonDetector(config)
    detector.phone_scan = True
    coach = PhoneCoach(config)
    coach.enabled = True
    camera = None
    frame = None
    try:
        if args.image:
            still = cv2.imread(args.image)
            if still is None:
                parser.error('Could not read --image')
        else:
            camera = PiCamera(config)
        deadline = time.monotonic()+args.duration
        while time.monotonic() < deadline:
            started = time.monotonic()
            frame = still.copy() if args.image else camera.frame()
            if frame is None:
                raise RuntimeError('Camera frame unavailable')
            hit = detector.detect(frame, timestamp=started)
            if hit:
                x, y, w, h, kind = hit
                person = Person(True, 2*(x+w/2)/frame.shape[1]-1, started, True,
                                detector.face_seen, w/frame.shape[1], kind, True,
                                detector.phone_visible, detector.phone_confidence, detector.phone_timestamp)
                cv2.rectangle(frame, (x,y), (x+w,y+h), (0,255,0), 2)
            else:
                person = Person(timestamp=started, valid=True)
            reminder = coach.update(person, focusing=True, paused=False, now=time.monotonic())
            for x,y,w,h,score in detector.person.phones:
                cv2.rectangle(frame, (x,y), (x+w,y+h), (0,160,255), 2)
                cv2.putText(frame, f'phone {score:.2f}', (x,max(15,y)), cv2.FONT_HERSHEY_SIMPLEX,.45,(0,160,255),1)
            label = f'{coach.status}: phone={person.phone_visible} score={person.phone_confidence:.2f}'
            cv2.putText(frame,label,(8,20),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1)
            print(f'{label} phase={coach.phase} frames={coach.frames} reminders={coach.nudges}' + (' WOULD HISS' if reminder else ''), flush=True)
            if args.window:
                cv2.imshow('Deskbuddy phone detector (no motors)',frame)
                if cv2.waitKey(1)&0xff == ord('q'):
                    break
            if args.image:
                break
            time.sleep(max(0, 1/config.camera_hz-(time.monotonic()-started)))
        if args.output and frame is not None and not cv2.imwrite(args.output,frame):
            raise RuntimeError('Could not save --output')
    finally:
        detector.close()
        if camera:
            camera.close()
        if args.window:
            cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
