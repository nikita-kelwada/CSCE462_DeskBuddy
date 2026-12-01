import threading
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deskbuddy.camera import Person
from deskbuddy.config import Config, load_config
from deskbuddy.hardware import PersonDetector
from deskbuddy.paths import MODELS, ROOT
from deskbuddy.phone_coach import PhoneCoach
from deskbuddy.phone_detector import EmrecanPhoneDetector, PhoneInferenceWorker

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None


class PhoneObservationTests(unittest.TestCase):
    def test_distinct_person_frames_do_not_recount_one_phone_result(self):
        coach = PhoneCoach(Config(phone_miss_grace_seconds=6, phone_timeout=8))
        coach.enabled = True
        person = Person(True, 0, 10, True, True, .5, 'person', True, True, .9, 10)
        for t in (10, 11, 12, 13):
            self.assertIsNone(coach.update(replace(person, timestamp=t), focusing=True,
                                           paused=False, now=t+.1))
        self.assertEqual(coach.frames, 1)
        for t in (13, 16):
            self.assertIsNone(coach.update(replace(person, timestamp=t, phone_timestamp=t),
                                           focusing=True, paused=False, now=t+.1))
        self.assertIsNotNone(coach.update(replace(person, timestamp=19, phone_timestamp=19),
                                         focusing=True, paused=False, now=19.1))
        self.assertEqual(coach.status, 'reminded')
        self.assertEqual(coach.frames, 4)

    def test_waiting_for_inference_does_not_hide_an_older_completed_result(self):
        coach = PhoneCoach(Config())
        coach.enabled = True
        person = Person(True, 0, 20, True, True, .5, 'person', True, None, 0, 0)
        coach.update(person, focusing=True, paused=False, now=20.1)
        coach.update(replace(person, timestamp=21, phone_timestamp=19, phone_visible=True,
                             phone_confidence=.9), focusing=True, paused=False, now=21.1)
        self.assertEqual(coach.frames, 1)

    def test_stale_phone_result_and_pre_motion_result_cannot_trigger(self):
        for observed, last_motion in ((1, -100), (19, 19.5)):
            coach = PhoneCoach(Config())
            coach.enabled = True
            person = Person(True, 0, 21, True, True, .5, 'person', True, True, .9, observed)
            self.assertIsNone(coach.update(person, focusing=True, paused=False, now=21.1,
                                           last_motion=last_motion))
            self.assertEqual(coach.frames, 0)
            self.assertIn(coach.status, ('unknown', 'settling'))

    def test_invalid_phone_configuration_is_rejected(self):
        for changes in ({'phone_backend':'other'}, {'phone_timeout':float('nan')},
                        {'phone_model':None}, {'phone_backend':'emrecan','vision_backend':'hog'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                Config(**changes).validate()


@unittest.skipIf(cv2 is None, 'Install requirements-vision.txt')
class EmrecanIntegrationTests(unittest.TestCase):
    def test_transient_person_miss_does_not_cancel_phone_inference(self):
        detector = PersonDetector.__new__(PersonDetector)
        detector.person = SimpleNamespace(phones=[], phone_peak_score=0.)
        detector.phone_scan = True
        detector.phone_timeout = 8
        detector.phone_worker = Mock()
        detector.phone_worker.snapshot.return_value = None
        frame = np.zeros((360,640,3), dtype=np.uint8)
        people = [(0,0,640,360,.9)]
        now = time.monotonic()
        detector._scan_emrecan(frame, people, now)
        detector._scan_emrecan(frame, [], now+.01)
        self.assertIsNone(detector.phone_visible)
        self.assertEqual(detector.phone_state, 'no_person')
        detector._scan_emrecan(frame, people*2, now+.02)
        self.assertEqual(detector.phone_state, 'ambiguous')
        detector.phone_worker.clear.assert_not_called()
        detector.phone_worker.snapshot.return_value = (now, people, [(200,100,30,60,.9)], .9, None)
        detector._scan_emrecan(frame, people, now+.03)
        self.assertTrue(detector.phone_visible)
        self.assertEqual(detector.phone_timestamp, now)
        self.assertEqual(detector.phone_state, 'ready')
        detector.phone_scan = False
        detector._scan_emrecan(frame, people, now+.04)
        detector.phone_worker.clear.assert_called_once()
        self.assertEqual(detector.phone_state, 'paused')

    def test_expired_inference_is_reported_without_claiming_phone_absence(self):
        detector = PersonDetector.__new__(PersonDetector)
        people = [(0,0,640,360,.9)]
        detector.person = SimpleNamespace(people=people, phones=[], phone_peak_score=0., phone_threshold=.45)
        detector.phone_backend, detector.phone_scan, detector.phone_timeout = 'emrecan', True, 8
        now = time.monotonic()
        detector.phone_worker = Mock()
        detector.phone_worker.snapshot.return_value = (now-9, people, [(200,100,30,60,.9)], .9, None)
        detector._scan_emrecan(np.zeros((360,640,3)), people, now)
        self.assertIsNone(detector.phone_visible)
        info = detector.phone_diagnostics()
        self.assertEqual(info['scan_state'], 'stale')
        self.assertIn('expired', info['message'])
        self.assertGreater(info['observation_age_seconds'], 8)

    def test_single_class_decode_rgb_padding_and_camera_coordinates(self):
        raw = np.array([[[320], [320], [80], [160], [.9]]], dtype=np.float32)
        net = Mock()
        net.forward.return_value = raw
        with patch('cv2.dnn.readNet', return_value=net):
            detector = EmrecanPhoneDetector('unused.onnx', .45)
        frame = np.full((360, 640, 3), (10, 20, 30), dtype=np.uint8)
        boxes, peak = detector.detect(frame)
        self.assertEqual(boxes[0][:4], (280, 100, 80, 160))
        self.assertAlmostEqual(peak, .9)
        blob = net.setInput.call_args.args[0]
        np.testing.assert_allclose(blob[0, :, 320, 320], np.array([30, 20, 10])/255, atol=1e-6)
        np.testing.assert_allclose(blob[0, :, 0, 0], 114/255, atol=1e-6)
        net.forward.return_value = np.zeros((1, 11, 1), dtype=np.float32)    # 7 classes: unknown layout
        with self.assertRaisesRegex(ValueError, 'Expected YOLO output'):
            detector.detect(frame)

    def test_configured_model_replaces_nanodet_phone_boxes_and_respects_scan_gate(self):
        config = load_config(ROOT/'config.deskbuddy.json')
        self.assertEqual(config.phone_backend, 'emrecan')
        detector = PersonDetector(config)
        try:
            people = [(0, 0, 640, 360, .9)]
            def body_detect(frame):
                detector.person.people = people
                detector.person.phones = [(400, 100, 30, 60, .99)]
                return people
            detector.person.detect = body_detect
            detector.yunet = None
            detector.phone_detector.detect = Mock(return_value=([(200,100,30,60,.8)], .8))
            frame = np.zeros((360,640,3), dtype=np.uint8)
            detector.detect(frame)
            detector.phone_detector.detect.assert_not_called()
            self.assertIsNone(detector.phone_visible)
            self.assertEqual(detector.person.phones, [])
            detector.phone_scan = True
            detector.detect(frame)
            self.assertTrue(detector.phone_visible)
            self.assertEqual(detector.person.phones[0][0], 200)
            self.assertEqual(detector.phone_diagnostics()['backend'], 'emrecan')
            detector.phone_detector.detect.side_effect = RuntimeError('inference failed')
            self.assertIsNotNone(detector.detect(frame))  # person tracking remains usable
            self.assertIsNone(detector.phone_visible)
            self.assertFalse(detector.phone_diagnostics()['available'])
        finally:
            detector.close()

    def test_reads_a_coco_80_class_yolo_export_as_class_67(self):
        # Nikita's fine-tuned YOLO11n keeps the COCO head: (1, 84, N), cell phone = class 67
        from deskbuddy.phone_detector import EmrecanPhoneDetector
        detector = EmrecanPhoneDetector.__new__(EmrecanPhoneDetector)
        import cv2
        detector.cv, detector.np, detector.threshold = cv2, np, .45
        raw = np.zeros((1, 84, 3), dtype=np.float32)
        raw[0, :4, 0] = [320, 320, 60, 120]
        raw[0, 4 + 67, 0] = .8                  # phone
        raw[0, :4, 1] = [100, 320, 60, 120]
        raw[0, 4 + 0, 1] = .9                   # a person: must not count as a phone
        detector.net = Mock(forward=Mock(return_value=raw))
        found, peak = detector.detect(np.zeros((360, 640, 3), dtype=np.uint8))
        self.assertAlmostEqual(peak, .8, places=5)
        self.assertEqual(len(found), 1)
        self.assertGreater(found[0][0], 250)    # the phone box, not the person box

    def test_phone_scan_rate_and_vision_threads_config(self):
        # 2026-12-01: tracking at 8 Hz starved the phone model (7 s/check); 2 Hz + 3 threads = ~5 s
        config = load_config(ROOT/'config.deskbuddy.json')
        self.assertLess(config.phone_scan_hz, config.camera_hz)
        self.assertEqual(config.vision_threads, 3)
        for bad in ({'phone_scan_hz': -1}, {'vision_threads': 0}, {'vision_threads': 8}):
            with self.assertRaises(ValueError):
                Config(**bad).validate()

    def test_phone_anywhere_in_view_counts_but_not_on_the_table(self):
        user = (0, 0, 330, 240, .9)                                  # the table hides the body below y=240
        held_aside = (500, 60, 60, 100, .7)                          # off to the side, above the table
        on_table = (450, 250, 80, 40, .9)                            # lying on the desk
        self.assertEqual(PersonDetector.phone_in_view([user], [held_aside], 360), (True, .7))
        self.assertEqual(PersonDetector.phone_in_view([user], [on_table], 360), (False, 0.0))
        self.assertEqual(PersonDetector.phone_in_view([user], [on_table, held_aside], 360), (True, .7))
        self.assertEqual(PersonDetector.phone_in_view([], [held_aside], 360), (None, 0.0))   # nobody there

    def test_background_people_do_not_block_the_phone_check(self):
        # 2026-12-01: tiny people across the lab (and a partner beside the user) made every
        # frame 'multiple people', so the phone check never ran (phone=None)
        config = load_config(ROOT/'config.deskbuddy.json')
        detector = PersonDetector(config)
        try:
            people = [(0, 0, 330, 300, .9), (480, 0, 150, 350, .8), (460, 160, 30, 70, .6)]  # user, partner, far away
            def body_detect(frame):
                detector.person.people = people
                return people
            detector.person.detect = body_detect
            detector.yunet = None
            detector.phone_scan = True
            detector.phone_detector.detect = Mock(return_value=([(100, 80, 60, 90, .8)], .8))
            detector.detect(np.zeros((360, 640, 3), dtype=np.uint8))
            self.assertTrue(detector.phone_visible)                      # assessed for the biggest person
            self.assertEqual(detector.phone_diagnostics()['people'], 1)
            people[:] = [(460, 160, 30, 70, .6)]                         # only someone far away
            detector.detect(np.zeros((360, 640, 3), dtype=np.uint8))
            self.assertIsNone(detector.phone_visible)
        finally:
            detector.close()

    def test_worker_does_not_block_person_updates_and_discards_cancelled_results(self):
        entered, finish = threading.Event(), threading.Event()
        def detect(frame):
            entered.set()
            finish.wait(3)
            return [(10,20,30,40,.9)], .9
        worker = PhoneInferenceWorker(SimpleNamespace(detect=detect))
        try:
            worker.submit(np.zeros((100,100,3)), [(0,0,100,100,.9)], 1)
            self.assertTrue(entered.wait(1))
            self.assertIsNone(worker.snapshot())
            worker.clear()  # focus stopped/movement began while inference was running
            finish.set()
        finally:
            finish.set()
            self.assertTrue(worker.close())
        self.assertIsNone(worker.snapshot())

    def test_real_export_runs_locally_on_a_blank_frame(self):
        path = MODELS/'phone_usage_emrecan.onnx'
        if not path.exists():
            self.skipTest('Run scripts/setup_phone_model.py')
        detector = EmrecanPhoneDetector(path, .45)
        boxes, peak = detector.detect(np.zeros((360,640,3),dtype=np.uint8))
        self.assertEqual(boxes, [])
        self.assertGreaterEqual(peak, 0)


if __name__ == '__main__':
    unittest.main()
