"""Phone coaching: production postprocessing, temporal decisions, API and safety gates."""
from dataclasses import replace
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from deskbuddy.camera import Person
from deskbuddy.config import Config
from deskbuddy.hardware import NanoDetPerson, PersonDetector
from deskbuddy.motors import STOP
from deskbuddy.phone_coach import PhoneCoach
from deskbuddy.sensors import SensorReading
from deskbuddy.web_app import Dashboard


class PhoneCoachTests(unittest.TestCase):
    def setUp(self):
        self.coach = PhoneCoach(Config(phone_grace_seconds=2, phone_min_frames=4))
        self.coach.enabled = True

    def person(self, t, **changes):
        return replace(Person(True, 0, t, True, False, .4, 'person', True, True, .9), **changes)

    def update(self, t, **changes):
        return self.coach.update(self.person(t, **changes), focusing=True, paused=False, now=t)

    def remind(self):
        for t in (10,10.7,11.4):
            self.assertIsNone(self.update(t))
        self.assertIsNotNone(self.update(12.1))

    def test_robot_profile_reminds_on_the_first_phone_sighting(self):
        # 2026-12-01: one Emrecan check takes ~6 s on the Pi; waiting for a second one took ~30 s
        from deskbuddy.config import load_config
        from pathlib import Path
        config = load_config(Path(__file__).resolve().parents[1]/'config.deskbuddy.json')
        self.assertEqual((config.phone_min_frames, config.phone_grace_seconds), (1, 0))
        coach = PhoneCoach(config)
        coach.enabled = True
        first = coach.update(self.person(10), focusing=True, paused=False, now=10)
        self.assertIsNotNone(first)                                   # hiss on the very first sighting
        clear = PhoneCoach(config)
        clear.enabled = True
        self.assertIsNone(clear.update(self.person(10, phone_visible=False), focusing=True, paused=False, now=10))

    def test_sustained_distinct_frames_cooldown_and_writing(self):
        self.remind()
        self.assertEqual(self.coach.nudges,1)
        for t in (13,13.7,14.4,15.1):
            self.assertIsNone(self.update(t))
        self.assertEqual(self.coach.nudges,1)
        self.assertIsNone(self.update(17, phone_visible=False, face_visible=False))
        self.assertEqual(self.coach.status,'clear')
        self.assertEqual(self.coach.frames,0)

    def test_same_camera_frame_cannot_trigger_reminder(self):
        frame = self.person(10)
        for _ in range(100):
            self.assertIsNone(self.coach.update(frame,focusing=True,paused=False,now=10.1))
        self.assertEqual(self.coach.frames,1)

    def test_invalid_and_stale_camera_clear_evidence(self):
        for changes in ({'valid':False}, {'width':.01}, {'x':float('nan')}, {'x':1.2}):
            self.update(10)
            self.assertIsNone(self.update(10.2,**changes))
            self.assertEqual(self.coach.frames,0)
        self.update(10)
        self.assertIsNone(self.coach.update(self.person(10),focusing=True,paused=False,now=20))
        self.assertEqual(self.coach.frames,0)

    def test_off_center_phone_can_trigger_a_reminder(self):
        for t in (10, 10.7, 11.4):
            self.assertIsNone(self.update(t, x=.7))
        self.assertIsNotNone(self.update(12.1, x=.7))

    def test_brief_misses_preserve_evidence_without_counting_as_hits(self):
        for changes in ({'phone_visible':False}, {'phone_visible':None},
                        {'fresh':False}, {'detected':False}, {'phone_confidence':.2}):
            with self.subTest(changes=changes):
                self.setUp()
                self.update(10)
                self.assertIsNone(self.update(10.4, **changes))
                self.assertEqual(self.coach.frames, 1)
                self.assertIsNone(self.update(10.8))
                self.assertIsNone(self.update(11.4))
                self.assertIsNotNone(self.update(12.1))

    def test_long_gap_clears_evidence_and_restarts_observation(self):
        self.update(10)
        self.update(10.5)
        self.update(12.1, phone_visible=False)
        self.assertEqual(self.coach.frames, 0)
        self.assertIsNone(self.update(12.2))
        self.assertEqual(self.coach.frames, 1)
        self.assertEqual(self.coach.first_phone, 12.2)

    def test_missing_frames_without_any_miss_update_restart_evidence(self):
        self.update(10)
        self.assertIsNone(self.update(12))
        self.assertEqual(self.coach.frames, 1)

    def test_misses_alone_never_trigger_and_safety_or_session_changes_reset(self):
        self.update(10)
        for t in (10.5, 11, 11.5, 12, 12.5, 13):
            self.assertIsNone(self.update(t, phone_visible=None))
        self.assertEqual(self.coach.nudges, 0)
        self.assertEqual(self.coach.frames, 0)
        for state in ({'focusing':False}, {'paused':True}, {'blocked':True}):
            with self.subTest(state=state):
                self.update(20)
                args = dict(focusing=True, paused=False, now=20.1)
                args.update(state)
                self.assertIsNone(self.coach.update(self.person(20.1), **args))
                self.assertEqual(self.coach.frames, 0)

    def test_off_pause_break_snooze_and_motion_settle(self):
        for enabled, focusing, paused, snooze in ((False,True,False,0),(True,False,False,0),
                                                  (True,True,True,0),(True,True,False,100)):
            self.coach.enabled=enabled
            self.coach.snooze_until=snooze
            self.coach.approach_until=100
            self.assertIsNone(self.coach.update(self.person(10),focusing=focusing,paused=paused,now=10))
            self.assertEqual(self.coach.frames,0)
            self.assertEqual(self.coach.approach_until,0)
        self.coach.snooze_until=0
        self.coach.update(self.person(10),focusing=True,paused=False,now=10,last_motion=9.5)
        self.assertEqual(self.coach.status,'settling')

    def test_approach_is_optional_bounded_and_stops_when_unsafe(self):
        self.remind()
        reading=SensorReading(.8,12.1,True)
        self.assertEqual(self.coach.motion(self.person(12.1),reading,now=12.1,permitted=True),STOP)
        self.coach.allow_approach=True
        self.coach.approach_until=14.1
        motion=self.coach.motion(self.person(12.1),reading,now=12.1,permitted=True)
        self.assertGreater(motion.left,0)
        self.assertEqual(motion.left,motion.right)
        self.assertLessEqual(motion.left,.3)
        self.assertEqual(self.coach.motion(self.person(14.2),SensorReading(.8,14.2,True),now=14.2,permitted=True),STOP)
        for person, reading, permitted in ((self.person(12.1),reading,False),
                (self.person(12.1,fresh=False),reading,True),
                (self.person(12.1,phone_visible=None),reading,True),
                (self.person(12.1),SensorReading(None,12.1,False),True),
                (self.person(12.1),SensorReading(.1,12.1,True),True),
                (self.person(12.1),SensorReading(9,12.1,True),True),
                (self.person(12.1),SensorReading(.8,1,True),True)):
            self.coach.approach_until=14.1
            self.assertEqual(self.coach.motion(person,reading,now=12.1,permitted=permitted),STOP)
            self.assertEqual(self.coach.approach_until,0)
        self.coach.approach_until=14.1
        self.assertEqual(self.coach.motion(self.person(12.1),SensorReading(.2,12.1,True),now=12.1,permitted=True),STOP)

    def test_stays_parked_until_a_followup_approach_is_requested(self):
        self.update(10,x=.6)
        def move(t, **changes):
            return self.coach.motion(self.person(t,x=changes.get('x',.6)),SensorReading(.8,t,True),now=t,permitted=True)
        self.assertEqual(move(10),STOP)
        self.assertEqual(move(11.1),STOP)
        self.coach.allow_approach = True
        self.coach.approach_until = 12
        motion=move(11.1)
        self.assertGreater(motion.left,0)
        self.assertEqual(motion.left,-motion.right)
        self.assertGreater(move(11.8,x=0).left, 0)
        self.assertEqual(move(12.1),STOP)
        self.coach.config.turn_invert=True
        self.coach.approach_until = 16
        self.assertLess(move(15.1).left,0)
        self.assertEqual(self.coach.motion(self.person(15.2,detected=False),SensorReading(.8,15.2,True),now=15.2,permitted=True),STOP)


class PhoneEpisodeTests(unittest.TestCase):
    def setUp(self):
        # These episode timings were written for a 60 s quiet period; the default is 10 s since 2c39b2d.
        self.coach = PhoneCoach(Config(phone_cooldown_seconds=60))
        self.coach.enabled = self.coach.allow_approach = True

    def observe(self, t, phone=True, **changes):
        frame = replace(Person(True,0,t,True,True,.4,'person',True,phone,.9), **changes)
        return self.coach.update(frame, focusing=True, paused=False, now=t)

    def feed(self, start, end, phone=True):
        return [t for t in range(start, end+1) if self.observe(t, phone) is not None]

    def test_first_cue_followup_and_quiet_period_keep_observing(self):
        self.assertEqual(self.feed(0,8), [8])
        self.assertEqual(self.coach.approach_until, 0)
        self.assertEqual(self.feed(9,22), [])
        self.assertIsNotNone(self.observe(23))
        self.assertEqual(self.coach.nudges, 2)
        self.assertGreater(self.coach.approach_until, 23)
        self.assertEqual(self.coach.quiet_until, 83)
        self.assertEqual(self.feed(24,82), [])
        self.assertEqual(self.coach.last_phone, 82)
        self.assertEqual(self.coach.frames, 83)
        self.assertIsNotNone(self.observe(83))
        self.assertEqual(self.feed(84,98), [98])
        self.assertLessEqual(self.coach.approach_until, 98)  # one approach per episode

    def test_clear_phone_resets_quiet_period_and_allows_new_episode(self):
        self.feed(0,23)
        self.assertEqual(self.feed(24,29,False), [])
        self.assertTrue(self.coach.return_requested)
        self.assertEqual(self.coach.phase, 'watching')
        self.assertEqual(self.coach.quiet_until, 0)
        self.assertEqual(self.feed(30,38), [38])  # before the old quiet deadline of 83
        self.assertEqual(self.coach.approach_until, 0)
        self.assertEqual(self.feed(39,53), [53])
        self.assertGreater(self.coach.approach_until, 53)

    def test_unknown_or_uncertain_frames_cannot_end_an_episode(self):
        for changes in ({'phone_visible':None}, {'detected':False}, {'fresh':False},
                        {'phone_confidence':.1}, {'valid':False}):
            with self.subTest(changes=changes):
                self.setUp()
                self.feed(0,23)
                for t in range(24,31):
                    self.assertIsNone(self.observe(t, **changes))
                    self.assertFalse(self.coach.return_requested)
                self.assertEqual(self.coach.phase, 'quiet')

    def test_same_clear_frame_cannot_accumulate_five_seconds(self):
        self.feed(0,23)
        self.observe(24,False)
        frame = Person(True,0,24,True,True,.4,'person',True,False,0)
        for t in (24.5,25,26,29):
            self.coach.update(frame,focusing=True,paused=False,now=t)
            self.assertFalse(self.coach.return_requested)
        self.assertEqual(self.coach.phase, 'quiet')

    def test_double_tap_grace_keeps_observing_and_does_not_snooze_five_minutes(self):
        self.feed(0,23)
        self.coach.acknowledge(24)
        self.assertEqual(self.coach.ack_until, 44)
        self.assertEqual(self.coach.snooze_until, 0)
        self.assertEqual(self.feed(25,43), [])
        self.assertEqual(self.coach.last_phone, 43)
        self.assertIsNotNone(self.observe(44))
        self.assertEqual(self.coach.approach_until, 0)

    def test_explicit_snooze_and_break_do_not_inherit_followups(self):
        self.feed(0,8)
        self.coach.snooze_until = 308
        self.assertEqual(self.feed(9,307), [])
        self.assertEqual(self.feed(308,316), [316])
        self.coach.update(Person(timestamp=317),focusing=False,paused=False,now=317)
        self.assertEqual(self.coach.phase, 'watching')
        self.assertEqual(self.feed(318,326), [326])


class PhoneIntegrationTests(unittest.TestCase):
    def test_preferences_snooze_and_live_injection_protection(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.sqlite3'
            dashboard=Dashboard(Config(),path)
            restored=None
            try:
                self.assertFalse(dashboard.snapshot()['phone_coach']['enabled'])
                epoch=dashboard.drive_epoch
                dashboard.command('/api/phone-coach',{'action':'toggle'})
                dashboard.command('/api/phone-coach',{'action':'approach'})
                self.assertNotEqual(dashboard.drive_epoch,epoch)
                restored=Dashboard(Config(),path)
                self.assertTrue(restored.app.phone_coach.enabled)
                self.assertTrue(restored.app.phone_coach.allow_approach)
                self.assertTrue(restored.snapshot()['attention']['suppressed_by_phone'])
                dashboard.command('/api/robot',{'action':'phone'})
                self.assertTrue(dashboard.app.camera.snapshot().phone_visible)
                dashboard.app.live_camera=True
                with self.assertRaises(ValueError):
                    dashboard.command('/api/robot',{'action':'phone'})
                dashboard.app.live_camera=False
                dashboard.app.phone_coach.approach_until=time.monotonic()+10
                dashboard.command('/api/phone-coach',{'action':'snooze'})
                self.assertEqual(dashboard.app.phone_coach.approach_until,0)
                self.assertGreater(dashboard.snapshot()['phone_coach']['snooze_seconds'],299)
                dashboard.command('/api/phone-coach',{'action':'toggle'})
                self.assertFalse(dashboard.snapshot()['phone_coach']['enabled'])
            finally:
                if restored: restored.close()
                dashboard.close()

    def test_focus_phone_response_meows_uses_safety_and_does_not_change_timer(self):
        d=Dashboard(Config(phone_grace_seconds=.02,phone_followup_seconds=.03,phone_min_frames=2,cliff_mode='directional'),':memory:')
        a=d.app
        try:
            a.start()
            a.camera.set(x=0,phone_visible=True,face_visible=False)
            a.phone_coach.enabled=a.phone_coach.allow_approach=True
            a.audio.play=Mock()
            deadline=time.monotonic()+2
            while a.motors.inhibited and time.monotonic()<deadline:
                a.motors.command(STOP,time.monotonic())
                time.sleep(.02)
                a.safety.reset()
            self.assertFalse(a.motors.inhibited)
            d.command('/api/timer',{'action':'start'})
            for _ in range(3):
                a.tick(time.monotonic(),render_display=False)
                time.sleep(.015)
            self.assertEqual(a.phone_coach.nudges,1)
            self.assertEqual(a.motors.output, STOP)
            self.assertFalse(a.phone_checkin)
            for _ in range(4):
                a.tick(time.monotonic(),render_display=False)
                time.sleep(.015)
            self.assertEqual(a.phone_coach.nudges,2)
            a.audio.play.assert_any_call('phone_reminder')
            self.assertEqual(a.companion.state.value,'focus')
            self.assertEqual(a.attention.nudges,0)
            self.assertTrue(a.companion.phone_check_in)
            self.assertGreater(a.motors.output.left,0)
            a.sensors.set(edge=True)
            a.safety.check()
            self.assertFalse(a.motors.inhibited, "Directional cliff protection still must cancel the approach")
            a.tick(time.monotonic(),render_display=False)
            self.assertEqual(a.motors.output,STOP)
            self.assertEqual(a.phone_coach.approach_until,0)
            a.acknowledge(time.monotonic())
            self.assertGreater(a.phone_coach.ack_until,time.monotonic()+19)
            self.assertEqual(a.phone_coach.snooze_until, 0)
        finally:
            d.close()


class PhoneDetectionTests(unittest.TestCase):
    def test_nanodet_input_matches_reference_rgb_and_centered_padding(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest('Install requirements-vision.txt')
        from deskbuddy.paths import MODELS
        detector = NanoDetPerson(MODELS/'person_detection_nanodet_2022nov.onnx')
        detector.net = Mock()
        outputs = []
        for anchors in detector.anchors:
            outputs.extend((np.zeros((1,len(anchors),80),np.float32),
                            np.zeros((1,len(anchors),32),np.float32)))
        detector.net.forward.return_value = outputs
        frame = np.full((2,4,3), [10,40,200], np.uint8)  # deliberately different B/G/R
        original = frame.copy()
        detector.detect(frame)
        blob = detector.net.setInput.call_args.args[0]
        self.assertEqual(blob.shape, (1,3,416,416))
        # The reference centers a 416x208 image at row 104 and normalizes R/G/B.
        np.testing.assert_allclose(blob[0,:,104,0],
                                   [(200-103.53)/57.375, (40-116.28)/57.12, (10-123.675)/58.395],
                                   rtol=1e-6)
        padding = -np.array([103.53,116.28,123.675])/np.array([57.375,57.12,58.395])
        np.testing.assert_allclose(blob[0,:,103,0], padding, rtol=1e-6)
        np.testing.assert_allclose(blob[0,:,312,0], padding, rtol=1e-6)
        np.testing.assert_array_equal(frame, original)  # face detector/preview still receive BGR

    def test_nanodet_boxes_unletterbox_to_landscape_and_portrait_coordinates(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest('Install requirements-vision.txt')
        from deskbuddy.paths import MODELS
        detector = NanoDetPerson(MODELS/'person_detection_nanodet_2022nov.onnx')
        outputs = []
        for anchors in detector.anchors:
            outputs.extend((np.zeros((1,len(anchors),80),np.float32),
                            np.zeros((1,len(anchors),32),np.float32)))
        # Stride 8, row 20, column 30: center (243.5,163.5). Uniform regression
        # logits give 28px per side, i.e. model box (215.5,135.5,271.5,191.5).
        outputs[0][0,20*52+30,67] = .9
        detector.net = Mock()
        detector.net.forward.return_value = outputs
        for shape, expected in (((360,640,3),(331,68,86,86)),
                                ((640,360,3),(191,208,86,86))):
            with self.subTest(shape=shape):
                detector.detect(np.zeros(shape,np.uint8))
                self.assertEqual(len(detector.phones), 1)
                self.assertEqual(detector.phones[0][:4], expected)

    def test_closeup_maps_phone_coordinates_and_preserves_person_results(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('Install requirements-vision.txt')
        detector = NanoDetPerson.__new__(NanoDetPerson)
        people, phones = [(10, 20, 100, 200, .9)], []
        detector.people, detector.phones, detector.phone_peak_score = people, phones, .1
        def infer(crop):
            self.assertEqual(crop.shape, (100, 150, 3))
            detector.people = []
            detector.phones = [(5, 8, 10, 20, .7)]
            detector.phone_peak_score = .7
        detector.detect = Mock(side_effect=infer)
        boxes, peak = detector.detect_phone_region(np.zeros((360,640,3)), (100,50,250,150))
        self.assertEqual(boxes, [(105,58,10,20,.7)])
        self.assertEqual(peak, .7)
        self.assertIs(detector.people, people)
        self.assertIs(detector.phones, phones)
        self.assertEqual(detector.phone_peak_score, .1)

    def test_closeup_recovers_phone_without_changing_person_target(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('Install requirements-vision.txt')
        people = [(100,20,160,300,.9)]
        detector = PersonDetector.__new__(PersonDetector)
        detector.phone_scan, detector.phone_zoomed = True, False
        detector.phone_visible, detector.phone_confidence = False, 0
        detector.person = SimpleNamespace(people=people, phones=[], phone_peak_score=.1,
                                         detect_phone_region=Mock(return_value=([(170,180,20,35,.6)],.6)))
        detector._scan_phone_closeup(np.zeros((360,640,3)), people)
        self.assertTrue(detector.phone_visible)
        self.assertEqual(detector.phone_confidence, .6)
        self.assertIs(detector.person.people, people)
        self.assertTrue(detector.phone_zoomed)

    def test_closeup_is_skipped_when_disabled_ambiguous_or_already_detected(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('Install requirements-vision.txt')
        for enabled, seen, people in ((False,False,[(100,20,160,300,.9)]),
                                     (True,True,[(100,20,160,300,.9)]),
                                     (True,False,[]),
                                     (True,False,[(100,20,160,300,.9)]*2),
                                     (True,False,[(0,0,640,360,.9)])):
            with self.subTest(enabled=enabled, seen=seen, people=people):
                detector = PersonDetector.__new__(PersonDetector)
                detector.phone_scan, detector.phone_visible = enabled, seen
                detector.person = Mock()
                detector._scan_phone_closeup(np.zeros((360,640,3)), people)
                detector.person.detect_phone_region.assert_not_called()

    def test_diagnostics_distinguish_model_miss_from_association_failure(self):
        detector = PersonDetector.__new__(PersonDetector)
        detector.phone_visible = None
        detector.person = SimpleNamespace(people=[], phones=[(10, 10, 20, 30, .8)],
                                          phone_peak_score=.8, phone_threshold=.25)
        info = detector.phone_diagnostics()
        self.assertEqual((info['people'], info['phones']), (0, 1))
        self.assertIn('No body detected', info['message'])
        detector.person.people = [(0, 0, 100, 100, .9)]
        detector.person.phones = []
        detector.person.phone_peak_score = .2
        info = detector.phone_diagnostics()
        self.assertEqual(info['peak_score'], .2)
        self.assertIn('no phone boxes', info['message'])
        detector.person = None
        self.assertFalse(detector.phone_diagnostics()['available'])

    def test_phone_check_script_runs_real_inference_without_motor_initialization(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest('Install requirements-vision.txt')
        from unittest.mock import patch
        from scripts.check_phone_detection import main
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder)/'blank.jpg', Path(folder)/'result.jpg'
            cv2.imwrite(str(source), np.zeros((360, 640, 3), np.uint8))
            printed = io.StringIO()
            with redirect_stdout(printed), patch('deskbuddy.hardware.TrimmedL298NDriver',
                                                 side_effect=AssertionError('Must not initialize motors')):
                self.assertEqual(main(['--image', str(source), '--output', str(output)]), 0)
            self.assertEqual(cv2.imread(str(output)).shape, (360, 640, 3))
            self.assertIn('people=0 phones=0', printed.getvalue())
            self.assertIn('best_phone_score=', printed.getvalue())

    def test_association_rejects_unrelated_phone_and_ambiguous_people(self):
        person=(100,40,100,250,.9)
        phone=(150,120,15,25,.8)
        self.assertEqual(PersonDetector.associate_phone([person],[phone]),(True,.8))
        self.assertEqual(PersonDetector.associate_phone([person],[(400,120,15,25,.9)]),(False,0))
        self.assertEqual(PersonDetector.associate_phone([person,person],[phone]),(None,0))
        self.assertEqual(PersonDetector.associate_phone([],[phone]),(None,0))

    def test_real_nanodet_inference_and_person_phone_class_decoding(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest('Install requirements-vision.txt')
        from deskbuddy.paths import MODELS
        detector=NanoDetPerson(MODELS/'person_detection_nanodet_2022nov.onnx')
        frame=np.zeros((360,640,3),np.uint8)
        self.assertEqual(detector.detect(frame),[])
        self.assertEqual(detector.phones,[])
        original_people, original_peak = detector.people, detector.phone_peak_score
        cropped, _ = detector.detect_phone_region(frame, (100,50,300,300))
        self.assertEqual(cropped, [])
        self.assertIs(detector.people, original_people)
        self.assertEqual(detector.phone_peak_score, original_peak)
        # Inject network outputs, then exercise the actual shared decoder and NMS.
        outputs=[]
        for anchors in detector.anchors:
            outputs.extend((np.zeros((1,len(anchors),80),np.float32),
                            np.zeros((1,len(anchors),32),np.float32)))
        outputs[0][0,1000,0]=.9
        outputs[0][0,1400,67]=.85
        detector.net=Mock()
        detector.net.forward.return_value=outputs
        self.assertEqual(len(detector.detect(frame)),1)
        self.assertEqual(len(detector.phones),1)
        self.assertAlmostEqual(detector.phones[0][4],.85,places=5)
        self.assertAlmostEqual(detector.phone_peak_score,.85,places=5)
        detector.net.forward.assert_called_once()


if __name__ == '__main__':
    unittest.main()
