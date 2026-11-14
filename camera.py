"""Throttled OpenCV HOG/SVM full-body detector. Latest result only, no frame queue."""
from dataclasses import dataclass
import logging
import math
import threading
import time

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Person:
    detected: bool = False
    x: float = 0.0  # -1 left, +1 right, in robot-facing coordinates
    timestamp: float = 0.0
    valid: bool = False  # capture/detection success, including a frame with no person


class MockCamera:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.detected, self.x, self.failed, self.auto = True, 0.0, False, True
        self.started = time.monotonic()

    def start(self):
        pass

    def set(self, *, detected=None, x=None, failed=None):
        with self.lock:
            self.auto = False
            if detected is not None:
                self.detected = detected
            if x is not None:
                self.x = max(-1.0, min(1.0, x))
            if failed is not None:
                self.failed = failed

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            x = 0.65 * math.sin((now - self.started) * 0.35) if self.auto else self.x
            return Person(self.detected, x, now, not self.failed)

    def close(self):
        return True


class PersonTracker:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.latest = Person()
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name='vision', daemon=True)

    def start(self):
        self.thread.start()

    def snapshot(self):
        with self.lock:
            return self.latest

    def _run(self):
        capture = None
        try:
            import cv2
            cv2.setNumThreads(1)
            hog = cv2.HOGDescriptor()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            c = self.config
            if c.camera_backend == 'picamera2':
                from picamera2 import Picamera2
                capture = Picamera2()
                capture.configure(capture.create_video_configuration(main={
                    'size': (c.camera_width, c.camera_height), 'format': 'RGB888'}, buffer_count=2))
                capture.start()
            else:
                capture = cv2.VideoCapture(c.camera_index)
                if not capture.isOpened():
                    raise RuntimeError('Cannot open USB camera')
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, c.camera_width)
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, c.camera_height)
                capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            smoothed = None
            while not self.stop_event.is_set():
                started = time.monotonic()
                if c.camera_backend == 'picamera2':
                    frame = capture.capture_array('main')  # RGB888 is BGR byte order for OpenCV
                else:
                    ok, frame = capture.read()
                    if not ok:
                        raise RuntimeError('Camera frame read failed')
                frame = cv2.resize(frame, (c.camera_width, c.camera_height))
                if c.camera_flip:
                    frame = cv2.flip(frame, 1)
                boxes, weights = hog.detectMultiScale(frame, winStride=(8, 8), padding=(8, 8), scale=1.1)
                x = 0.0
                if len(boxes):
                    # Largest body is a practical single-person heuristic.
                    bx, _, bw, _ = max(boxes, key=lambda b: b[2] * b[3])
                    x = 2 * (bx + bw / 2) / c.camera_width - 1
                    smoothed = x if smoothed is None else c.smoothing * x + (1 - c.smoothing) * smoothed
                    x = smoothed
                else:
                    smoothed = None  # never coast on a stale detection
                with self.lock:
                    self.latest = Person(bool(len(boxes)), x, started, True)
                log.debug('Vision: %s', self.latest)
                self.stop_event.wait(max(0, 1 / c.camera_hz - (time.monotonic() - started)))
        except Exception:
            log.exception('Vision stopped; safety will inhibit motion')
            with self.lock:
                self.latest = Person()
        finally:
            if capture is not None:
                if self.config.camera_backend == 'picamera2':
                    capture.stop()
                    capture.close()
                else:
                    capture.release()

    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)
        return not self.thread.is_alive()
