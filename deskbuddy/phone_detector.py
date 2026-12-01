"""Local Emrecan YOLO11m phone-usage inference, independent of motor control."""
import logging
import threading

log = logging.getLogger(__name__)


class EmrecanPhoneDetector:
    SIZE = 640

    def __init__(self, path, threshold):
        import cv2
        import numpy as np
        self.cv, self.np = cv2, np
        self.net = cv2.dnn.readNet(str(path))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        self.threshold = threshold

    def detect(self, frame):
        cv, np = self.cv, self.np
        h, w = frame.shape[:2]
        scale = self.SIZE / max(h, w)
        nh, nw = round(h * scale), round(w * scale)
        top, left = (self.SIZE-nh)//2, (self.SIZE-nw)//2
        resized = cv.resize(frame, (nw, nh))
        padded = cv.copyMakeBorder(resized, top, self.SIZE-nh-top, left, self.SIZE-nw-left,
                                   cv.BORDER_CONSTANT, value=(114, 114, 114))
        self.net.setInput(cv.dnn.blobFromImage(padded, 1/255., swapRB=True))
        raw = self.net.forward()
        # YOLOv8/11 output (1, 4+classes, N). Emrecan: 1 class (phone_usage). A YOLO11n fine-tuned
        # from COCO weights (phonetraining/1) keeps all 80 classes: phone = 'cell phone', class 67.
        classes = raw.shape[1] - 4 if raw.ndim == 3 else 0
        phone = 0 if classes == 1 else 67 if classes == 80 else None
        if raw.ndim != 3 or raw.shape[0] != 1 or phone is None or not np.isfinite(raw).all():
            raise ValueError(f'Expected YOLO output (1,5,N) or (1,84,N), got {raw.shape}')
        predictions = raw[0].T[:, [0, 1, 2, 3, 4 + phone]]
        peak = float(predictions[:, 4].max(initial=0))
        boxes, scores = [], []
        for cx, cy, bw, bh, score in predictions[predictions[:, 4] >= self.threshold]:
            if bw > 0 and bh > 0:
                boxes.append([float(cx-bw/2), float(cy-bh/2), float(bw), float(bh)])
                scores.append(float(score))
        found = []
        for index in np.asarray(cv.dnn.NMSBoxes(boxes, scores, self.threshold, .7)).ravel():
            index = int(index)
            x, y, bw, bh = boxes[index]
            x1, y1 = max(0, round((x-left)/scale)), max(0, round((y-top)/scale))
            x2, y2 = min(w, round((x+bw-left)/scale)), min(h, round((y+bh-top)/scale))
            if x2 > x1 and y2 > y1:
                found.append((x1, y1, x2-x1, y2-y1, scores[index]))
        return found, peak


class PhoneInferenceWorker:
    """One inference at a time; at most one pending frame, replaced by newer input."""
    def __init__(self, detector):
        self.detector = detector
        self.condition = threading.Condition()
        self.pending = self.result = None
        self.generation = 0
        self.stopped = False
        self.thread = threading.Thread(target=self._run, name='phone-inference', daemon=True)
        self.thread.start()

    def submit(self, frame, people, timestamp):
        with self.condition:
            self.pending = (frame.copy(), list(people), timestamp, self.generation)
            self.condition.notify()

    def snapshot(self):
        with self.condition:
            return self.result

    def clear(self):
        with self.condition:
            self.generation += 1
            self.pending = self.result = None

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.stopped or self.pending is not None)
                if self.stopped:
                    return
                frame, people, timestamp, generation = self.pending
                self.pending = None
            try:
                phones, peak = self.detector.detect(frame)
                result = (timestamp, people, phones, peak, None)
            except Exception as exc:
                log.exception('Emrecan phone inference failed')
                result = (timestamp, people, [], 0., str(exc))
            with self.condition:
                if generation == self.generation and not self.stopped:
                    self.result = result

    def close(self):
        with self.condition:
            self.stopped = True
            self.pending = self.result = None
            self.condition.notify()
        self.thread.join(timeout=3)
        return not self.thread.is_alive()
