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
    face_visible: bool | None = None  # frontal-face proxy, never a claim of cognitive attention
    width: float = 0.0  # target box width as a fraction of the frame (a big face = close)
    kind: str = ''  # face / side / body (YuNet tracker); '' for the HOG tracker
    fresh: bool = True  # False = the tracker is only holding a recent box (no detection in this frame)
    phone_visible: bool | None = None  # None = unavailable/ambiguous; not proof of attention
    phone_confidence: float = 0.0
    phone_timestamp: float | None = None  # source frame time; None = synchronous legacy/mock result


class MockCamera:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.detected, self.x, self.failed, self.auto = True, 0.0, False, True
        self.face_visible = True
        self.phone_visible = False
        self.started = time.monotonic()

    def start(self):
        pass

    def set(self, *, detected=None, x=None, failed=None, face_visible=None, width=None, phone_visible=None):
        with self.lock:
            self.auto = False
            if phone_visible is not None:
                self.phone_visible = bool(phone_visible)
            if width is not None:
                self.width = width
            if detected is not None:
                self.detected = detected
            if x is not None:
                self.x = max(-1.0, min(1.0, x))
            if failed is not None:
                self.failed = failed
            if face_visible is not None:
                self.face_visible = face_visible

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            x = 0.65 * math.sin((now - self.started) * 0.35) if self.auto else self.x
            return Person(self.detected, x, now, not self.failed, self.detected and self.face_visible,
                          getattr(self, 'width', 0.2) if self.detected else 0.0, 'person' if self.detected else '',
                          True, self.phone_visible if self.detected else None,
                          1.0 if self.detected and self.phone_visible else 0.0)

    def close(self):
        return True


class PersonTracker:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.latest = Person()
        self.latest_jpeg = None
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name='vision', daemon=True)

    def start(self):
        self.thread.start()

    def snapshot(self):
        with self.lock:
            return self.latest

    def preview(self):
        with self.lock:
            return self.latest_jpeg

    def _run(self):
        capture = None
        try:
            import cv2
            cv2.setNumThreads(1)
            hog = cv2.HOGDescriptor()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            from pathlib import Path
            c = self.config
            candidates = [Path(c.face_cascade_path)] if c.face_cascade_path else [
                Path(getattr(getattr(cv2, 'data', None), 'haarcascades', '/usr/share/opencv4/haarcascades')) / 'haarcascade_frontalface_default.xml',
                Path('/usr/share/opencv/haarcascades/haarcascade_frontalface_default.xml')]
            cascade = next((p for p in candidates if p.is_file()), candidates[0])
            faces = cv2.CascadeClassifier(str(cascade))
            if faces.empty():
                raise RuntimeError('OpenCV frontal-face cascade is unavailable')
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
                face_boxes = faces.detectMultiScale(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
                                                    scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
                targets = list(boxes) if len(boxes) else list(face_boxes)
                x = 0.0
                if targets:
                    # Largest body is a practical single-person heuristic.
                    bx, _, bw, _ = max(targets, key=lambda b: b[2] * b[3])
                    x = 2 * (bx + bw / 2) / c.camera_width - 1
                    smoothed = x if smoothed is None else c.smoothing * x + (1 - c.smoothing) * smoothed
                    x = smoothed
                else:
                    smoothed = None  # never coast on a stale detection
                # Annotate the preview after detection; no frames are saved to disk.
                for bx, by, bw, bh in face_boxes:
                    cv2.rectangle(frame, (bx, by), (bx + bw, by + bh), (150, 205, 175), 1)
                ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                with self.lock:
                    self.latest = Person(bool(targets), x, started, True, bool(len(face_boxes)))
                    self.latest_jpeg = encoded.tobytes() if ok else None
                log.debug('Vision: %s', self.latest)
                self.stop_event.wait(max(0, 1 / c.camera_hz - (time.monotonic() - started)))
        except Exception:
            log.exception('Vision stopped; safety will inhibit motion')
            with self.lock:
                self.latest = Person()
                self.latest_jpeg = None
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
