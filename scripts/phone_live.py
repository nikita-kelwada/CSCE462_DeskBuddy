#!/usr/bin/env python3
"""Live view + log of the phone detector, exactly as the app runs it (no motors, no GPIO).

Shows the camera on the robot screen with every box drawn:
  green  = person boxes (the phone check only runs with EXACTLY one)
  blue   = the table line: while you're there a phone anywhere above it counts; below = on the table
  orange = phone boxes above the threshold, with their score
and the reason the reminder is or isn't firing. Every phone inference is logged with its
time, raw best score and boxes, so we can see whether the model sees the phone at all,
whether the threshold is too high, or whether it is just too slow.

Stop the app first (it owns the camera):
  pkill -f "scripts/start_deskbuddy[.]sh"; pkill -f "python3 web_app[.]py"
Then on the robot (or over SSH with DISPLAY=:0 so the window opens on the robot screen):
  DISPLAY=:0 python3 scripts/phone_live.py          (fills the robot screen; --small for a window)
Q in the window (or Ctrl-C) quits. Log: data/phone_live.log. Snapshots: data/phone_live/.
"""
import argparse
import logging
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deskbuddy.camera import Person
from deskbuddy.config import load_config
from deskbuddy.phone_coach import PhoneCoach

ORANGE, GREEN, BLUE, WHITE, RED = (0, 160, 255), (0, 220, 0), (255, 140, 0), (255, 255, 255), (0, 0, 255)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=str(ROOT / 'config.deskbuddy.json'))
    parser.add_argument('--minutes', type=float, default=10)
    parser.add_argument('--no-window', action='store_true', help='log + snapshots only (no screen)')
    parser.add_argument('--fps', type=float, default=10, help='picture refresh rate (detection runs at the app rate)')
    parser.add_argument('--small', action='store_true', help='normal window instead of filling the robot screen')
    parser.add_argument('--screen', default='1280x720', help='robot screen size the picture is scaled to (landscape)')
    parser.add_argument('--threshold', type=float, help='override phone_score for this run (e.g. 0.3)')
    parser.add_argument('--log', default=str(ROOT / 'data' / 'phone_live.log'))
    parser.add_argument('--snapshots', default=str(ROOT / 'data' / 'phone_live'),
                        help='folder for annotated frames (every 3 s, and when a phone box appears)')
    args = parser.parse_args()

    import cv2
    from deskbuddy.hardware import PiCamera, PersonDetector

    config = load_config(args.config)
    if args.threshold is not None:
        config.phone_score = args.threshold
    snaps = Path(args.snapshots)
    snaps.mkdir(parents=True, exist_ok=True)
    for old in snaps.glob('*.jpg'):
        old.unlink()
    log = logging.getLogger('phone_live')
    log.setLevel(logging.INFO)
    for handler in (logging.FileHandler(args.log, mode='w'), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(logging.Formatter('%(asctime)s.%(msecs)03d %(message)s', '%H:%M:%S'))
        log.addHandler(handler)
    log.info('config: backend=%s model=%s threshold=%.2f grace=%ss min_frames=%s timeout=%ss camera=%dx%d@%sHz',
             config.phone_backend, config.phone_model, config.phone_score, config.phone_grace_seconds,
             config.phone_min_frames, config.phone_timeout, config.camera_width, config.camera_height,
             config.phone_scan_hz or config.camera_hz)

    # Same detector + background phone worker the app uses (async_phone=True)
    detector = PersonDetector(config, async_phone=True)
    detector.phone_scan = True                 # app: on during an unpaused focus while the robot is still
    coach = PhoneCoach(config)
    coach.enabled = True

    # Time every phone inference and keep its raw output (the app hides this)
    stats = {'n': 0, 'ms': 0.0, 'last': None}
    lock = threading.Lock()
    phone_model = detector.phone_detector
    if phone_model is not None:
        real_detect = phone_model.detect

        def timed_detect(frame):
            t0 = time.monotonic()
            phones, peak = real_detect(frame)
            ms = (time.monotonic() - t0) * 1000
            with lock:
                stats['n'] += 1
                stats['ms'] = ms
                stats['last'] = (time.monotonic(), phones, peak)
            boxes = ' '.join(f'[{x},{y} {w}x{h} {s:.2f}]' for x, y, w, h, s in phones) or '-'
            log.info('INFER #%d %4.0f ms  best score=%.2f (threshold %.2f)  phone boxes: %s',
                     stats['n'], ms, peak, config.phone_score, boxes)
            return phones, peak
        phone_model.detect = timed_detect      # the worker looks this up on each call
    else:
        log.info('NO PHONE MODEL LOADED (phone_backend=%s): only the NanoDet COCO phone class runs',
                 config.phone_backend)

    camera = PiCamera(config)
    window = None if args.no_window else 'DeskBuddy phone detector (Q quits)'
    screen_w, screen_h = (int(v) for v in args.screen.lower().split('x'))
    if window:
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        if not args.small:
            cv2.moveWindow(window, 0, 0)
            cv2.resizeWindow(window, screen_w, screen_h)
            cv2.setWindowProperty(window, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    deadline = time.monotonic() + args.minutes * 60
    last_snap = last_phone_snap = last_line = 0.0
    last_reason = None
    frames = 0
    detect_every = 1 / (config.phone_scan_hz or config.camera_hz)   # as the app does while phone-checking
    last_detect = -1e9
    people, phones, person, hiss, diag = [], [], Person(), None, {}
    hiss_until = 0.0
    try:
        while time.monotonic() < deadline:
            started = time.monotonic()
            frame = camera.frame()
            if frame is None:
                log.info('CAMERA: no frame')
                time.sleep(0.2)
                continue
            frames += 1
            h, w = frame.shape[:2]
            now = time.monotonic()

            # ---- detection + reminder logic at the app's phone-check rate; the picture updates every pass
            if now - last_detect >= detect_every:
                last_detect = now
                hit = detector.detect(frame, timestamp=started)
                people = list(detector.person.people) if detector.person else []
                phones = list(detector.person.phones) if detector.person else []
                if hit:
                    x, y, bw, bh, kind = hit
                    person = Person(True, 2 * (x + bw / 2) / w - 1, started, True, detector.face_seen, bw / w, kind,
                                    True, detector.phone_visible, detector.phone_confidence, detector.phone_timestamp)
                else:
                    person = Person(False, 0.0, started, True, detector.face_seen)
                now = time.monotonic()
                hiss = coach.update(person, focusing=True, paused=False, now=now)
                if hiss:
                    hiss_until = now + 3                       # keep HISS! on screen long enough to see
                diag = detector.phone_diagnostics()
                reason = (len(people), person.phone_visible, coach.status, coach.phase, diag.get('message'))
                if hiss or reason != last_reason or now - last_line >= 1:
                    log.info('FRAME people=%d kind=%s width=%.2f  assessed=%s conf=%.2f  coach=%s/%s evidence=%s%s  | %s',
                             len(people), person.kind or '-', person.width, person.phone_visible,
                             person.phone_confidence, coach.status, coach.phase, coach.frames,
                             '  >>> WOULD HISS' if hiss else '', diag.get('message', ''))
                    last_reason, last_line = reason, now

            # ---- draw the latest results on the current frame
            view = frame.copy()
            for px, py, pw, ph, *_ in people:
                cv2.rectangle(view, (int(px), int(py)), (int(px + pw), int(py + ph)), GREEN, 2)
            main = detector.main_person(people, w)
            if len(main) == 1:                 # table line (hardware.phone_in_view): phones below it don't count
                py, ph = main[0][1], main[0][3]
                table = int(min(py + ph, h) - 0.02 * h)
                cv2.line(view, (0, table), (w, table), BLUE, 2)
                cv2.putText(view, 'table: phones below this line do not count', (6, max(12, table - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, .42, BLUE, 1)
            seen = detector.phone_timestamp
            phone_age = now - seen if seen else None    # boxes are where the phone was when that frame was taken
            for fx, fy, fw, fh, score in phones:
                cv2.rectangle(view, (fx, fy), (fx + fw, fy + fh), ORANGE, 3)
                label = f'phone {score:.2f}' + (f' ({phone_age:.0f}s ago)' if phone_age is not None else '')
                cv2.putText(view, label, (fx, max(14, fy - 4)), cv2.FONT_HERSHEY_SIMPLEX, .5, ORANGE, 2)
            with lock:
                n, ms, last = stats['n'], stats['ms'], stats['last']
            age = now - last[0] if last else None
            peak = last[2] if last else 0.0
            hissing = now < hiss_until
            lines = [
                f'people={len(people)}  phone={person.phone_visible}  best={peak:.2f}/{config.phone_score:.2f}',
                f'phone check: {ms / 1000:.1f} s each ({n} done)' + (f', last one {age:.1f}s ago' if age is not None else ''),
                f'coach: {coach.status} [{coach.phase}] evidence={coach.frames}/{config.phone_min_frames}'
                + ('  HISS!' if hissing else ''),
                diag.get('message', '')[:70],
            ]
            for i, text in enumerate(lines):
                y0 = 18 + 18 * i
                cv2.putText(view, text, (6, y0), cv2.FONT_HERSHEY_SIMPLEX, .48, (0, 0, 0), 3)
                cv2.putText(view, text, (6, y0), cv2.FONT_HERSHEY_SIMPLEX, .48, RED if hissing else WHITE, 1)

            if now - last_snap >= 3 or (phones and now - last_phone_snap >= 1) or hiss:
                name = time.strftime('%H%M%S') + f'_{int(now * 10) % 10}' + ('_phone' if phones else '') + '.jpg'
                cv2.imwrite(str(snaps / name), view)
                last_snap = now
                if phones:
                    last_phone_snap = now
                files = sorted(snaps.glob('*.jpg'))
                for old in files[:-300]:
                    old.unlink()
                hiss = None
            if window:
                # camera 640x360 -> robot screen 1280x720: exactly 2x, boxes and text scale with it
                cv2.imshow(window, view if args.small else cv2.resize(view, (screen_w, screen_h)))
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
            time.sleep(max(0, 1 / args.fps - (time.monotonic() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        log.info('done: %d camera frames, %d phone inferences (last %.0f ms)', frames, stats['n'], stats['ms'])
        detector.close()
        camera.close()
        if window:
            cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
