"""Real OpenCV/video smoke tests; no webcam, GPIO, downloads or people recordings."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None

from deskbuddy.camera import PersonTracker
from deskbuddy.config import Config


@unittest.skipIf(cv2 is None, 'Install requirements-vision.txt for OpenCV pipeline checks')
class VisionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.video=Path(self.temp.name)/'blank.avi'
        writer=cv2.VideoWriter(str(self.video),cv2.VideoWriter_fourcc(*'MJPG'),10,(320,240))
        if not writer.isOpened():
            self.temp.cleanup()
            self.skipTest('MJPG writer unavailable')
        try:
            for _ in range(30):
                writer.write(np.zeros((240,320,3),dtype=np.uint8))
        finally:
            writer.release()

    def tearDown(self):
        self.temp.cleanup()

    def run_tracker(self, **kwargs):
        tracker=PersonTracker(Config(camera_hz=10, **kwargs))
        capture=cv2.VideoCapture(str(self.video))
        try:
            with patch.object(cv2,'VideoCapture',return_value=capture):
                tracker.start()
                until=time.monotonic()+2
                while not tracker.snapshot().valid and tracker.thread.is_alive() and time.monotonic()<until:
                    time.sleep(.01)
                person=tracker.snapshot()
                frame=tracker.preview()
        finally:
            tracker.close()
        return person,frame

    def test_real_detector_and_jpeg_preview_on_generated_video(self):
        person,frame=self.run_tracker()
        self.assertTrue(person.valid)
        self.assertFalse(person.detected)
        self.assertFalse(person.face_visible)
        self.assertIsNotNone(frame)
        decoded=cv2.imdecode(np.frombuffer(frame,dtype=np.uint8),cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape,(240,320,3))

    def test_face_target_fallback_when_body_detector_misses_seated_user(self):
        body=MagicMock();body.detectMultiScale.return_value=([],[])
        face=MagicMock();face.empty.return_value=False
        face.detectMultiScale.return_value=np.array([[180,60,60,60]])
        with patch.object(cv2,'HOGDescriptor',return_value=body), patch.object(cv2,'CascadeClassifier',return_value=face):
            person,frame=self.run_tracker()
        self.assertTrue(person.detected)
        self.assertTrue(person.face_visible)
        self.assertAlmostEqual(person.x,.3125)
        self.assertTrue(frame)

    def test_missing_cascade_is_a_camera_fault(self):
        with self.assertLogs('deskbuddy.camera',level='ERROR'):
            person,frame=self.run_tracker(face_cascade_path=str(Path(self.temp.name)/'missing.xml'))
        self.assertFalse(person.valid)
        self.assertIsNone(frame)
