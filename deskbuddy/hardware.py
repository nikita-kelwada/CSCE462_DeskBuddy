"""Real-robot adapters ported from scripts/hardware/diagnostics.py, where they were tuned on DeskBuddy.

Only imported in hardware / live-camera mode, so simulation needs no GPIO, I2C or OpenCV.

  TrimmedL298NDriver  L298N with ENA+ENB joined; PWM on the IN pins so each wheel can be
                      trimmed, minimum duty so slow commands don't stall, kick-start, active brake.
  GpiozeroRange       HC-SR04 through gpiozero.DistanceSensor (Echo via 1k/2k divider).
  MPUTapSource        MPU6050 tap detector in its own fast thread; reports tap GROUPS (1, 2, 3...).
  NanoDetPerson       NanoDet-Plus (OpenCV Zoo) whole-body person detector: finds you whether or
                      not your face is visible (looking down at the desk, turned away).
  YuNetTracker        Pi camera + PersonDetector (vision_backend 'person': NanoDet, YuNet face as a
                      close-up fallback; 'yunet': YuNet + Haar fallbacks) with confirm/hold
                      smoothing. Same interface as camera.PersonTracker.
"""
from collections import deque
import logging
import math
import os
from pathlib import Path
import threading
import time
import warnings

from .camera import Person
from .motors import STOP

log = logging.getLogger(__name__)
from .paths import ROOT


# ---------------------------------------------------------------- motors
class TrimmedL298NDriver:
    """Write a Motion (left/right in -1..1). Zero on both wheels = brake, then coast."""
    BRAKE_HOLD = 0.3  # s of active braking after motion stops, then coast (no holding current)

    def __init__(self, config, *, clock=time.monotonic):
        from gpiozero import PWMOutputDevice
        self.config, self.clock = config, clock
        self.en = None
        self.left = self.right = ()
        self.signs = (-1 if config.invert_left else 1, -1 if config.invert_right else 1)
        self.trims = (config.left_trim, config.right_trim)
        self.previous = [0.0, 0.0]
        self.kick_until = [0.0, 0.0]
        self.brake_until = 0.0
        self.lock = threading.Lock()
        try:
            self.en = PWMOutputDevice(config.motor_enable_pin, frequency=1000)
            self.left = tuple(PWMOutputDevice(pin, frequency=500) for pin in config.left_pins)
            self.right = tuple(PWMOutputDevice(pin, frequency=500) for pin in config.right_pins)
            self.write(STOP)
        except BaseException:
            self.close()
            raise

    def _power(self, index, value, now, trim):
        previous = self.previous[index]
        if previous == 0 or (previous > 0) != (value > 0):
            self.kick_until[index] = now + self.config.kick_seconds
        if now < self.kick_until[index]:
            return trim                                   # full power (trimmed) to break friction
        power = min(1.0, abs(value)) * trim
        return min(1.0, max(self.config.min_duty, power))  # below min_duty the motor just hums

    def write(self, motion):
        now = self.clock()
        with self.lock:
            values = (motion.left * self.signs[0], motion.right * self.signs[1])
            if values == (0.0, 0.0):
                if self.previous != [0.0, 0.0]:
                    self.brake_until = now + self.BRAKE_HOLD
                braking = now < self.brake_until
                for pin in (*self.left, *self.right):
                    pin.value = 1.0 if braking else 0.0   # both inputs high + enable = short brake
                if self.en is not None:
                    self.en.value = 1.0 if braking else 0.0
            else:
                # Trims only matter for driving straight. Turning in place (wheels in opposite
                # directions) takes the most torque, so both wheels get full power: on the weak
                # 5 V motor supply, trimmed pivots just hummed without rotating the robot.
                pivot = values[0] * values[1] < 0
                for index, (pins, value) in enumerate(zip((self.left, self.right), values)):
                    trim = 1.0 if pivot else self.trims[index]
                    power = 0.0 if value == 0 else self._power(index, value, now, trim)
                    pins[0].value = power if value > 0 else 0.0
                    pins[1].value = power if value < 0 else 0.0
                self.en.value = 1.0
            self.previous = list(values)

    def close(self):
        error = None
        for device in (*self.left, *self.right, self.en):
            if device is None:
                continue
            try:
                device.value = 0
                device.close()
            except Exception as exc:
                error = exc
        if error is not None:
            raise error


# ---------------------------------------------------------------- range
class GpiozeroRange:
    """HC-SR04 exactly as diagnostics.py used it. No echo = nothing in range = max distance."""
    def __init__(self, config):
        from gpiozero import DistanceSensor
        warnings.filterwarnings('ignore', message='no echo received')
        self.config = config
        self.device = DistanceSensor(echo=config.ultrasonic_echo_pin, trigger=config.ultrasonic_trigger_pin,
                                     max_distance=config.max_range_m)

    def read_m(self):
        distance = self.device.distance
        if distance is None or not math.isfinite(distance):
            return None
        # Touching the sensor reads ~0: report the minimum (= "too close") rather than invalid.
        return min(self.config.max_range_m, max(self.config.min_range_m, distance))

    def close(self):
        self.device.close()


# ---------------------------------------------------------------- taps
class TapDetector:
    """Counts taps from the MPU6050 (diagnostics.py). A tap is a SHORT spike away from a slowly
    following baseline; sustained deviations (driving, tilting, rocking) become the new baseline."""
    DEBOUNCE = 0.12   # s ignored after a tap (the frame keeps ringing)
    WINDOW = 0.5      # s: taps closer than this are one group
    MAX_LEN = 0.12    # s: longer spikes are movement, not taps
    NOISE_MULT = 3.0  # threshold >= this x the background shaking measured at calibration

    def __init__(self, bus, config, *, clock=time.monotonic):
        self.bus, self.config, self.clock = bus, config, clock
        self.address = config.mpu_address
        bus.write_byte_data(self.address, 0x6B, 0x00)   # wake up
        bus.write_byte_data(self.address, 0x1A, 0x00)   # low-pass filter off: sharp spikes survive
        bus.write_byte_data(self.address, 0x1C, 0x08)   # +-4 g so hard taps don't clip
        self.base = None
        self.count = 0
        self.last_tap = 0.0
        self.mute_until = 0.0
        self.spike_start = None
        self.threshold = config.tap_threshold
        self.noise = 0.0

    def accel(self):
        d = self.bus.read_i2c_block_data(self.address, 0x3B, 6)
        out = []
        for i in (0, 2, 4):
            v = (d[i] << 8) | d[i + 1]
            out.append((v - 65536 if v > 32767 else v) / 8192.0)   # 8192 LSB/g at +-4 g
        return out

    def calibrate(self, seconds=1.0):
        # Readings right after wake-up are garbage (e.g. all zeros = "1 g of shaking"),
        # which would push the threshold to its maximum. Let the chip settle first.
        time.sleep(0.1)
        for _ in range(20):
            self.accel()
            time.sleep(0.002)
        samples = []
        end = self.clock() + seconds
        while self.clock() < end:
            samples.append(self.accel())
            time.sleep(0.002)
        n = len(samples)
        self.base = [sum(s[k] for s in samples) / n for k in range(3)]
        self.noise = max(sum((x - b) ** 2 for x, b in zip(s, self.base)) ** 0.5 for s in samples)
        self.threshold = min(self.config.tap_max_threshold,
                             max(self.config.tap_threshold, self.noise * self.NOISE_MULT))
        self.count, self.spike_start = 0, None
        return self.noise, self.threshold

    def mute(self, seconds):
        self.mute_until = max(self.mute_until, self.clock() + seconds)

    def update(self):
        """Returns (tapped_now, finished_group_size); the group size is 0 until a group ends."""
        now = self.clock()
        a = self.accel()
        if self.base is None:
            self.base = a
        dev = sum((x - b) ** 2 for x, b in zip(a, self.base)) ** 0.5
        tapped = False
        if dev > self.threshold:
            if self.spike_start is None:
                self.spike_start = now
            elif now - self.spike_start > self.MAX_LEN:
                self.base = a                  # moved/tilted/settled: new resting position
                self.spike_start = None
        else:
            if self.spike_start is not None:
                short = now - self.spike_start <= self.MAX_LEN
                self.spike_start = None
                if short and now - self.last_tap > self.DEBOUNCE and now > self.mute_until:
                    self.count += 1
                    self.last_tap = now
                    tapped = True
            self.base = [b + 0.02 * (x - b) for x, b in zip(a, self.base)]
        if self.count and now - self.last_tap > self.WINDOW:
            n, self.count = self.count, 0
            return tapped, n
        return tapped, 0


class MPUTapSource:
    """Polls the MPU6050 ~400x/s in its own thread. mute_check() -> True while the robot's own
    speaker or wheels would shake the frame (those vibrations must not count as taps)."""
    def __init__(self, config, *, bus_number=1):
        from smbus2 import SMBus
        self.config = config
        self.bus = SMBus(bus_number)
        try:
            self.detector = TapDetector(self.bus, config)
        except BaseException:
            self.bus.close()
            raise
        self.groups = deque(maxlen=8)
        self.lock = threading.Lock()
        self.mute_check = None
        self.ready = False
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name='taps', daemon=True)
        self.thread.start()

    def _run(self):
        try:
            noise, threshold = self.detector.calibrate()
            log.info('Tap sensor: background %.3f g -> threshold %.2f g', noise, threshold)
            self.ready = True
            while not self.stop_event.is_set():
                try:
                    if self.mute_check is not None and self.mute_check():
                        self.detector.mute(0.5)
                    _, n = self.detector.update()
                    if n:
                        with self.lock:
                            self.groups.append(n)
                except OSError:
                    log.warning('MPU6050 read failed; retrying', exc_info=True)
                    self.stop_event.wait(0.5)
                self.stop_event.wait(0.002)
        except Exception:
            log.exception('Tap sensor stopped')

    def pop_groups(self):
        with self.lock:
            groups = list(self.groups)
            self.groups.clear()
        return groups

    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=1)
        self.bus.close()


# ---------------------------------------------------------------- vision
class PiCamera:
    """Picamera2 (Camera Module 3, full-sensor binned mode = widest view), USB fallback."""
    def __init__(self, config):
        import cv2
        self.cv2, self.config = cv2, config
        self.size = (config.camera_width, config.camera_height)
        self.picam = self.cap = None
        try:
            from picamera2 import Picamera2
            self.picam = Picamera2()
            try:
                cfg = self.picam.create_preview_configuration(
                    main={'size': self.size, 'format': 'RGB888'}, sensor={'output_size': (2304, 1296)})
            except Exception:
                cfg = self.picam.create_preview_configuration(main={'size': self.size, 'format': 'RGB888'})
            self.picam.configure(cfg)
            self.picam.start()
            for controls in ({'AfMode': 2}, {'ExposureValue': float(config.camera_exposure_ev)}):
                try:
                    self.picam.set_controls(controls)
                except Exception:
                    pass
            time.sleep(0.5)
        except Exception as exc:
            if self.picam is not None:
                try:
                    self.picam.close()
                except Exception:
                    pass
            if 'busy' in f'{exc} {exc.__cause__ or ""}'.lower():
                raise RuntimeError('Camera is busy: stop the other program using it '
                                   '(old diagnostics.py / rpicam-hello / second controller)') from None
            log.warning('Picamera2 unavailable (%s); trying USB camera', exc)
            self.picam = None
            self.cap = cv2.VideoCapture(config.camera_index)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.size[0])
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.size[1])
            if not self.cap.isOpened():
                raise RuntimeError('No camera found')

    def frame(self):
        if self.picam is not None:
            frame = self.picam.capture_array()
        else:
            ok, frame = self.cap.read()
            if not ok:
                return None
            frame = self.cv2.resize(frame, self.size)
        if self.config.camera_rotate_180:
            frame = self.cv2.rotate(frame, self.cv2.ROTATE_180)
        if self.config.camera_flip:
            frame = self.cv2.flip(frame, 1)
        return frame

    def close(self):
        if self.picam is not None:
            self.picam.stop()
            self.picam.close()
        if self.cap is not None:
            self.cap.release()


class NanoDetPerson:
    """NanoDet-Plus-m 416x416 (OpenCV Zoo, Apache-2.0) through cv2.dnn, COCO classes 0 (person) and 67 (cell phone).

    detect(frame) -> list of (x, y, w, h, score) in frame pixels, biggest-first. About 0.35 s per
    frame on a warm Pi 4 (the model input is fixed at 416x416, so it can't be shrunk)."""
    STRIDES, SIZE, REG_MAX = (8, 16, 32, 64), 416, 7

    def __init__(self, path, threshold=0.4):
        import cv2
        import numpy as np
        self.cv2, self.np = cv2, np
        self.net = cv2.dnn.readNet(str(path))
        self.threshold = threshold
        self.phone_threshold = 0.55
        self.phones = []
        self.people = []
        self.phone_peak_score = 0.0
        self.mean = np.array([103.53, 116.28, 123.675], np.float32)
        self.std = np.array([57.375, 57.12, 58.395], np.float32)
        self.project = np.arange(self.REG_MAX + 1, dtype=np.float32)
        self.anchors = []
        for s in self.STRIDES:
            n = self.SIZE // s
            xv, yv = np.meshgrid(np.arange(n) * s, np.arange(n) * s)
            self.anchors.append(np.column_stack((xv.ravel() + 0.5 * (s - 1), yv.ravel() + 0.5 * (s - 1))))

    def detect(self, frame):
        """Accept an OpenCV BGR frame; NanoDet's reference input is normalized RGB."""
        cv2, np = self.cv2, self.np
        h, w = frame.shape[:2]
        # Match OpenCV Zoo's demo: RGB conversion BEFORE channel normalization,
        # aspect-preserving resize, and centered black letterboxing.
        if h >= w:
            nh, nw = self.SIZE, max(1, int(self.SIZE * w / h))
        else:
            nh, nw = max(1, int(self.SIZE * h / w)), self.SIZE
        top, left = (self.SIZE-nh)//2, (self.SIZE-nw)//2
        canvas = np.zeros((self.SIZE, self.SIZE, 3), np.float32)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        canvas[top:top+nh, left:left+nw] = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA)
        self.net.setInput(cv2.dnn.blobFromImage((canvas - self.mean) / self.std))
        outs = self.net.forward(self.net.getUnconnectedOutLayersNames())
        found_by_class = {}
        self.phone_peak_score = 0.0
        for class_id, threshold in ((0, self.threshold), (67, self.phone_threshold)):
            boxes, scores = [], []
            for stride, cls, reg, anchors in zip(self.STRIDES, outs[::2], outs[1::2], self.anchors):
                confidence = cls.reshape(-1, cls.shape[-1])[:, class_id]
                if class_id == 67:
                    peak = float(confidence.max())
                    if math.isfinite(peak):
                        self.phone_peak_score = max(self.phone_peak_score, peak)
                keep = confidence > threshold
                if not keep.any():
                    continue
                selected = reg.reshape(-1, 4, self.REG_MAX + 1)[keep]
                e = np.exp(selected - selected.max(axis=2, keepdims=True))
                d = (e / e.sum(axis=2, keepdims=True)) @ self.project * stride
                a = anchors[keep]
                x1, y1 = a[:, 0] - d[:, 0], a[:, 1] - d[:, 1]
                boxes += np.column_stack((x1, y1, a[:, 0] + d[:, 2] - x1, a[:, 1] + d[:, 3] - y1)).tolist()
                scores += confidence[keep].tolist()
            found = []
            if boxes:
                for i in np.array(cv2.dnn.NMSBoxes(boxes, scores, threshold, 0.6)).ravel():
                    x, y, bw, bh = boxes[i]
                    # Undo the padding before returning camera coordinates. Width
                    # and height ratios differ slightly when resizing rounds down.
                    x2, y2 = min(w, (x+bw-left)*w/nw), min(h, (y+bh-top)*h/nh)
                    x, y = max(0, (x-left)*w/nw), max(0, (y-top)*h/nh)
                    if x2 > x and y2 > y:
                        found.append((int(x), int(y), int(x2-x), int(y2-y), float(scores[i])))
            found_by_class[class_id] = sorted(found, key=lambda b: b[2]*b[3], reverse=True)
        self.phones = found_by_class[67]
        self.people = found_by_class[0]
        return self.people

    def detect_phone_region(self, frame, region):
        """Inspect a closer crop; preserve full-frame person tracking coordinates."""
        x1, y1, x2, y2 = region
        original = self.people, self.phones, self.phone_peak_score
        try:
            self.detect(frame[y1:y2, x1:x2])
            phones = [(x+x1, y+y1, w, h, score) for x, y, w, h, score in self.phones]
            return phones, self.phone_peak_score
        finally:
            self.people, self.phones, self.phone_peak_score = original


class PersonDetector:
    """vision_backend 'person': NanoDet whole-body person first, YuNet face (half resolution, cheap)
    only when no body is found, e.g. right up close with the body cut off. No Haar.
    vision_backend 'yunet': YuNet face DNN first, then Haar side-face and upper-body (diagnostics.py)."""
    def __init__(self, config, *, async_phone=False):
        import cv2
        self.cv2 = cv2
        cv2.setNumThreads(getattr(config, 'vision_threads', 2))  # leave a core free for motor PWM / sensors
        self.retry = True                       # contrast-boosted second pass (only while still)
        self.phone_scan = False                 # closer phone pass: enabled by stationary focus checks
        self.phone_zoomed = False
        self.yunet = None
        self.person = None
        self.phone_backend = config.phone_backend
        self.phone_timeout = config.phone_timeout
        self.min_person_width = config.presence_min_width
        self.phone_people = []
        self.phone_detector = self.phone_worker = None
        self.phone_timestamp = None
        self.phone_error = None
        self.phone_state = 'paused'
        self.phone_age = None
        self.phone_visible, self.phone_confidence = None, 0.0
        self.face_seen = False                  # 'person' backend: a face was found in the last frame
        if config.vision_backend == 'person':
            path = Path(config.person_model)
            path = path if path.is_absolute() else ROOT / path
            if not path.is_file():
                raise RuntimeError(f'Person model {path} not found')
            self.person = NanoDetPerson(path, config.person_score)
            self.person.phone_threshold = config.phone_score
            if config.phone_backend == 'emrecan':
                from .phone_detector import EmrecanPhoneDetector, PhoneInferenceWorker
                phone_path = Path(config.phone_model)
                phone_path = phone_path if phone_path.is_absolute() else ROOT / phone_path
                if not phone_path.is_file():
                    raise RuntimeError(f'Emrecan phone model {phone_path} not found; run scripts/setup_phone_model.py')
                self.phone_detector = EmrecanPhoneDetector(phone_path, config.phone_score)
        model = Path(config.yunet_model)
        model = model if model.is_absolute() else ROOT / model
        if model.is_file() and hasattr(cv2, 'FaceDetectorYN'):
            try:
                self.yunet = cv2.FaceDetectorYN.create(str(model), '', (config.camera_width, config.camera_height),
                                                       config.yunet_score, 0.3, 50)
            except Exception:
                log.warning('YuNet failed to load; using Haar cascades', exc_info=True)
        else:
            log.warning('YuNet model %s not available; using Haar cascades', model)
        self.clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
        if self.person is not None:
            if self.yunet is None:
                log.warning('YuNet unavailable: person detector only (no close-up face fallback)')
            self.face = self.profile = self.upper = None
            if self.phone_detector is not None and async_phone:
                self.phone_worker = PhoneInferenceWorker(self.phone_detector)
            return
        self.face = self._load('haarcascade_frontalface_default.xml')
        self.profile = self._load('haarcascade_profileface.xml')
        self.upper = self._load('haarcascade_upperbody.xml')
        if self.yunet is None and self.face is None and self.upper is None:
            raise RuntimeError('No face detector available: sudo apt install opencv-data')

    def _load(self, name):
        dirs = [self.cv2.data.haarcascades] if hasattr(self.cv2, 'data') else []
        dirs += ['/usr/share/opencv4/haarcascades', '/usr/share/opencv/haarcascades']
        for folder in dirs:
            path = os.path.join(folder, name)
            if os.path.exists(path):
                cascade = self.cv2.CascadeClassifier(path)
                if not cascade.empty():
                    return cascade
        return None

    @staticmethod
    def associate_phone(people, phones):
        """Only assess a single person; phone center must fall near their body box."""
        if len(people) != 1:
            return None, 0.0
        x, y, w, h = people[0][:4]
        associated = [b[4] for b in phones
                      if x-.15*w <= b[0]+b[2]/2 <= x+1.15*w
                      and y-.05*h <= b[1]+b[3]/2 <= y+1.1*h]
        return bool(associated), max(associated, default=0.0)

    @staticmethod
    def phone_in_view(people, phones, frame_height):
        """Emrecan rule (2026-12-01, agreed with the team): while the user is at the desk, a phone
        ANYWHERE in view counts (held off to the side too), except one lying on the table. The robot
        sits on the desk, so the table hides the user's body: the bottom of their body box is the
        table line, and a phone whose centre is at or below it is on the table."""
        if len(people) != 1:
            return None, 0.0
        _, y, _, h = people[0][:4]
        table = min(y + h, frame_height) - 0.02 * frame_height
        held = [b[4] for b in phones if b[1] + b[3] / 2 < table]
        return bool(held), max(held, default=0.0)

    def boost(self, frame):
        cv2 = self.cv2
        l, a, b = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2LAB))
        return cv2.cvtColor(cv2.merge((self.clahe.apply(l), a, b)), cv2.COLOR_LAB2BGR)

    def phone_diagnostics(self):
        if self.person is None:
            return {'available': False, 'message': 'Phone detection needs the person vision backend.'}
        backend = getattr(self, 'phone_backend', 'nanodet')
        people = getattr(self, 'phone_people', []) if backend == 'emrecan' else self.person.people
        phones = self.person.phones
        error = getattr(self, 'phone_error', None)
        state = getattr(self, 'phone_state', None)
        if error:
            message = f'Emrecan phone detector unavailable: {error}'
        elif backend == 'emrecan' and state == 'paused':
            message = 'Phone scan paused: enable reminders during active focus with the robot settled and safety ready.'
        elif backend == 'emrecan' and state == 'stale':
            message = (f'Emrecan result expired ({self.phone_age:.1f}s old; limit {self.phone_timeout:g}s). '
                       'Phone inference is not keeping up; this is not a no-phone result.')
        elif backend == 'emrecan' and self.phone_visible is None and len(people) == 1:
            message = 'Waiting for Emrecan phone inference to finish.'
        elif not people:
            message = 'No body detected; a face alone cannot associate a phone with you.'
        elif len(people) > 1:
            message = 'Multiple people detected; phone association is ambiguous.'
        elif not phones:
            message = 'The model has no phone boxes above the detection threshold.'
        elif not self.phone_visible:
            message = ('Phone is on the table (below your body box); it does not count.' if backend == 'emrecan'
                       else 'Phone detected outside the person area; it is not associated with you.')
        else:
            message = 'Phone detected near the person.'
        return {'available': not bool(error), 'message': message, 'people': len(people), 'phones': len(phones),
                'peak_score': self.person.phone_peak_score, 'threshold': self.person.phone_threshold,
                'associated': self.phone_visible, 'closeup': getattr(self, 'phone_zoomed', False),
                'backend': backend, 'model': 'Emrecan YOLO11m phone_usage' if backend == 'emrecan' else 'NanoDet-Plus',
                'observation_timestamp': getattr(self, 'phone_timestamp', None),
                'scan_state': state, 'observation_age_seconds': getattr(self, 'phone_age', None)}

    def main_person(self, people, frame_width):
        """The user = the biggest body box. People narrower than presence_min_width (far across the
        room) don't count, and a smaller person beside the user is ignored: 2026-12-01 the lab
        behind the desk always had 1-3 tiny people in view, so the 'exactly one person' rule
        skipped nearly every phone check (phone=None)."""
        near = [p for p in people if p[2] >= getattr(self, 'min_person_width', 0.0) * frame_width]
        if len(near) > 1 and near[1][2] * near[1][3] >= 0.8 * near[0][2] * near[0][3]:
            return near[:2]                     # two people about the same size: still ambiguous
        return near[:1]

    def _scan_emrecan(self, frame, people, timestamp):
        people = self.phone_people = self.main_person(people, frame.shape[1])
        self.person.phones, self.person.phone_peak_score = [], 0.
        self.phone_timestamp = 0.  # no completed inference; never substitute the newer person-frame time
        self.phone_visible, self.phone_confidence = None, 0.
        self.phone_error = None
        self.phone_age = None
        if not self.phone_scan:
            self.phone_state = 'paused'
            if self.phone_worker is not None:
                self.phone_worker.clear()
            return
        if len(people) != 1:
            # A slow inference must survive brief body-detector misses. Mask its
            # result while association is ambiguous, without cancelling the job.
            self.phone_state = 'no_person' if not people else 'ambiguous'
            return
        self.phone_state = 'processing'
        if self.phone_worker is None:
            try:
                phones, peak = self.phone_detector.detect(frame)
                result = (timestamp, people, phones, peak, None)
            except Exception as exc:
                result = (timestamp, people, [], 0., str(exc))
        else:
            self.phone_worker.submit(frame, people, timestamp)
            result = self.phone_worker.snapshot()
        if result is None:
            return
        observed, source_people, phones, peak, error = result
        self.phone_error = error
        if error:
            self.phone_state = 'error'
            return
        self.phone_age = time.monotonic()-observed
        if not 0 <= self.phone_age <= self.phone_timeout:
            self.phone_state = 'stale'
            return
        self.phone_state = 'ready'
        self.phone_timestamp = observed
        self.person.phones, self.person.phone_peak_score = phones, peak
        self.phone_visible, self.phone_confidence = self.phone_in_view(source_people, phones, frame.shape[0])

    def close(self):
        return self.phone_worker.close() if self.phone_worker is not None else True

    def _scan_phone_closeup(self, frame, people):
        """One extra inference on the person area, with the original score threshold."""
        if not self.phone_scan or len(people) != 1 or self.phone_visible:
            return
        height, width = frame.shape[:2]
        x, y, w, h = people[0][:4]
        region = (max(0, int(x-.15*w)), max(0, int(y-.05*h)),
                  min(width, int(x+1.15*w)), min(height, int(y+1.1*h)))
        x1, y1, x2, y2 = region
        # A nearly full-frame crop adds latency without giving the phone more pixels.
        if x2 <= x1 or y2 <= y1 or max(x2-x1, y2-y1) >= .9*max(height, width):
            return
        phones, peak = self.person.detect_phone_region(frame, region)
        self.phone_zoomed = True
        self.person.phones = self.person.phones + phones
        self.person.phone_peak_score = max(self.person.phone_peak_score, peak)
        self.phone_visible, self.phone_confidence = self.associate_phone(people, self.person.phones)

    def detect(self, frame, *, timestamp=None):
        """(x, y, w, h, kind) of the biggest person, kind in person/face/side/body; or None."""
        cv2 = self.cv2
        self.phone_visible, self.phone_confidence = None, 0.0
        self.phone_zoomed = False
        self.phone_timestamp = None
        if self.person is not None:
            face = None
            if self.yunet is not None:
                # YuNet at half size (~40 ms) every frame: the attention check-ins need a face
                # signal, and it is the fallback when you're so close the body is cut off.
                h, w = frame.shape[:2]
                self.yunet.setInputSize((w // 2, h // 2))
                _, faces = self.yunet.detect(cv2.resize(frame, (w // 2, h // 2)))
                if faces is not None and len(faces):
                    x, y, fw, fh = (2 * v for v in max(faces, key=lambda f: f[2] * f[3])[:4])
                    face = int(x), int(y), int(fw), int(fh), 'face'
            self.face_seen = face is not None
            people = self.person.detect(frame)
            if getattr(self, 'phone_backend', 'nanodet') == 'emrecan':
                self._scan_emrecan(frame, people, time.monotonic() if timestamp is None else timestamp)
            else:
                self.phone_visible, self.phone_confidence = self.associate_phone(people, self.person.phones)
                self._scan_phone_closeup(frame, people)
            if people:
                return (*people[0][:4], 'person')
            return face
        if self.yunet is not None:
            h, w = frame.shape[:2]
            self.yunet.setInputSize((w, h))
            for image in ([frame, self.boost(frame)] if self.retry else [frame]):
                _, faces = self.yunet.detect(image)
                if faces is not None and len(faces):
                    x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])[:4]
                    return int(x), int(y), int(fw), int(fh), 'face'
        # Haar fallbacks at half resolution (measured on the Pi 4: the full-size mirrored
        # profile pass alone took ~0.6 s/frame). Boxes are scaled back to full size.
        gray = self.clahe.apply(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        gray = cv2.resize(gray, (gray.shape[1] // 2, gray.shape[0] // 2))

        def biggest(boxes):
            return [2 * int(v) for v in max(boxes, key=lambda b: b[2] * b[3])]
        if self.yunet is None and self.face is not None:
            boxes = self.face.detectMultiScale(gray, scaleFactor=1.10, minNeighbors=4, minSize=(12, 12))
            if len(boxes):
                return (*biggest(boxes), 'face')
        if self.profile is not None:
            # The profile cascade knows one side only: alternate the mirrored pass per frame.
            self.flip_next = not getattr(self, 'flip_next', False)
            g = cv2.flip(gray, 1) if self.flip_next else gray
            boxes = self.profile.detectMultiScale(g, scaleFactor=1.10, minNeighbors=4, minSize=(12, 12))
            if len(boxes):
                x, y, w, h = biggest(boxes)
                return (2 * gray.shape[1] - x - w if self.flip_next else x), y, w, h, 'side'
        if self.upper is not None:
            boxes = self.upper.detectMultiScale(gray, scaleFactor=1.10, minNeighbors=3, minSize=(30, 30))
            if len(boxes):
                return (*biggest(boxes), 'body')
        return None


class Tracker:
    """A person must be seen CONFIRM times to count and stays 'seen' through HOLD misses."""
    CONFIRM, HOLD = 2, 6

    def __init__(self):
        self.reset()

    def reset(self):
        self.box, self.kind, self.hits, self.misses = None, None, 0, self.HOLD + 1

    def update(self, hit):
        if hit:
            x, y, w, h, self.kind = hit
            self.box = [x, y, w, h] if self.box is None else [0.5 * o + 0.5 * n for o, n in zip(self.box, (x, y, w, h))]
            self.hits += 1
            self.misses = 0
        else:
            self.misses += 1
            if self.misses > self.HOLD:
                self.box, self.hits = None, 0
        if self.box is not None and self.hits >= self.CONFIRM:
            return (*self.box, self.kind)
        return None


class YuNetTracker:
    """Background vision worker. snapshot() -> camera.Person; restarts the camera after faults."""
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.latest = Person()
        self.phone_debug = {'available': False, 'message': 'Waiting for the first camera frame.'}
        self.moving = False   # set by the controller: skip the slow contrast retry while driving
        self.phone_scan = False
        self.preview_until = 0.0
        self.preview_jpeg = None
        self.preview_at = 0.0
        self.preview_events = deque(maxlen=60)
        self.preview_person_seen = False
        self.preview_phone_seen = None
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name='vision', daemon=True)

    def start(self):
        self.thread.start()

    def snapshot(self):
        with self.lock:
            return self.latest

    def preview(self):
        """Request a short-lived, low-rate JPEG from the existing camera worker."""
        now = time.monotonic()
        with self.lock:
            self.preview_until = now + 2.0
            if self.preview_jpeg is None or now - self.preview_at > 1.5:
                return None
            return self.preview_jpeg

    def detection_events(self):
        with self.lock:
            return list(self.preview_events)

    def _preview_event(self, message):
        with self.lock:
            self.preview_events.append({'at': time.time(), 'message': message})

    def phone_diagnostics(self):
        with self.lock:
            return dict(self.phone_debug)

    def _run(self):
        while not self.stop_event.is_set():
            camera = None
            detector = None
            try:
                camera = PiCamera(self.config)
                detector, tracker = PersonDetector(self.config, async_phone=True), Tracker()
                preview_encoded_at = 0.0
                log.info('Vision running (%s)', 'NanoDet person' + (' + YuNet face' if detector.yunet else '')
                         if detector.person else 'YuNet' if detector.yunet else 'Haar')
                while not self.stop_event.is_set():
                    started = time.monotonic()
                    frame = camera.frame()
                    if frame is None:
                        raise RuntimeError('Camera frame read failed')
                    with self.lock:
                        preview_active = started < self.preview_until
                    detector.retry = not self.moving
                    detector.phone_scan = (self.phone_scan or preview_active) and not self.moving
                    raw = detector.detect(frame, timestamp=started)
                    hit = tracker.update(raw)
                    person_seen = hit is not None
                    if person_seen != self.preview_person_seen:
                        self._preview_event('Person detected' if person_seen else 'Person no longer detected')
                        self.preview_person_seen = person_seen
                    phone_seen = detector.phone_visible
                    if phone_seen is not None and phone_seen != self.preview_phone_seen:
                        score = detector.phone_confidence
                        label = 'Phone use detected' if phone_seen else 'Phone use not detected'
                        if phone_seen:
                            label += f' ({score:.0%} confidence)'
                        self._preview_event(label)
                        self.preview_phone_seen = phone_seen
                    width = frame.shape[1]
                    phone_timestamp = detector.phone_timestamp if self.config.phone_backend == 'emrecan' else None
                    face =detector.face_seen if detector.person is not None else (raw is not None and raw[4] == 'face')
                    if hit:
                        x, _, w, _, kind = hit
                        person = Person(True, max(-1.0, min(1.0, 2 * (x + w / 2) / width - 1)), started, True,
                                        face, w / width, kind, raw is not None,
                                        detector.phone_visible if raw is not None else None,
                                        detector.phone_confidence if raw is not None else 0.0,
                                        phone_timestamp)
                    else:
                        person = Person(False, 0.0, started, True, face, phone_timestamp=phone_timestamp)
                    with self.lock:
                        self.latest = person
                        self.phone_debug = dict(detector.phone_diagnostics(), timestamp=started)
                    if preview_active and started - preview_encoded_at >= 0.4:
                        preview = frame.copy()
                        cv2 = detector.cv2
                        if hit:
                            x, y, box_w, box_h, kind = hit
                            x, y, box_w, box_h = map(int, (x, y, box_w, box_h))
                            cv2.rectangle(preview, (x, y), (x + box_w, y + box_h), (80, 210, 110), 2)
                            cv2.putText(preview, 'PERSON', (x, max(18, y - 7)), cv2.FONT_HERSHEY_SIMPLEX,
                                        0.55, (80, 210, 110), 2, cv2.LINE_AA)
                        diag = detector.phone_diagnostics()
                        phone = diag.get('associated')
                        phone_label = ('PHONE USE: DETECTED' if phone is True else
                                       'PHONE USE: NOT DETECTED' if phone is False else
                                       'PHONE SCAN: PAUSED' if diag.get('scan_state') == 'paused' else
                                       'PHONE SCAN: CHECKING')
                        cv2.putText(preview, phone_label, (10, 24), cv2.FONT_HERSHEY_SIMPLEX,
                                    0.55, (50, 210, 240), 2, cv2.LINE_AA)
                        ok, encoded = cv2.imencode('.jpg', preview, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
                        if ok:
                            with self.lock:
                                self.preview_jpeg = encoded.tobytes()
                                self.preview_at = time.monotonic()
                        preview_encoded_at = started
                    hz = self.config.camera_hz
                    if detector.phone_scan and self.config.phone_scan_hz:
                        hz = self.config.phone_scan_hz     # phone check running: track slower, phone model gets the CPU
                    self.stop_event.wait(max(0, 1 / hz - (time.monotonic() - started)))
            except Exception:
                log.exception('Vision stopped; motion is inhibited until the camera recovers')
                with self.lock:
                    self.latest = Person()
                    self.phone_debug = {'available': False, 'message': 'Camera or detector unavailable; waiting to recover.'}
                self.stop_event.wait(2)
            finally:
                if detector is not None:
                    detector.close()
                if camera is not None:
                    try:
                        camera.close()
                    except Exception:
                        log.exception('Camera close failed')

    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=3)
        return not self.thread.is_alive()
