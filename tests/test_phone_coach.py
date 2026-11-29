"""Phone coaching: production postprocessing, temporal decisions, API and safety gates."""
from dataclasses import replace
from pathlib import Path
import tempfile
import time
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

    def test_sustained_distinct_frames_cooldown_and_writing(self):
        self.remind()
        self.assertEqual(self.coach.nudges,1)
        for t in (13,13.7,14.4,15.1):
            self.assertIsNone(self.update(t))
        self.assertEqual(self.coach.nudges,1)
        self.assertIsNone(self.update(16, phone_visible=False, face_visible=False))
        self.assertEqual(self.coach.status,'clear')
        self.assertEqual(self.coach.frames,0)

    def test_same_camera_frame_cannot_trigger_reminder(self):
        frame = self.person(10)
        for _ in range(100):
            self.assertIsNone(self.coach.update(frame,focusing=True,paused=False,now=10.1))
        self.assertEqual(self.coach.frames,1)

    def test_unknown_held_stale_multiple_and_off_center_clear_evidence(self):
        for changes in ({'valid':False},{'detected':False},{'fresh':False},
                        {'phone_visible':None},{'x':.7},{'phone_confidence':.2},
                        {'width':.01},{'x':float('nan')}):
            self.update(10)
            self.assertIsNone(self.update(10.2,**changes))
            self.assertEqual(self.coach.frames,0)
        self.update(10)
        self.assertIsNone(self.coach.update(self.person(10),focusing=True,paused=False,now=20))
        self.assertEqual(self.coach.frames,0)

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

    def test_facing_is_short_centered_stops_and_no_blind_search(self):
        self.update(10,x=.6)
        def move(t, **changes):
            return self.coach.motion(self.person(t,x=changes.get('x',.6)),SensorReading(.8,t,True),now=t,permitted=True)
        self.assertEqual(move(10),STOP)
        motion=move(11.1)
        self.assertGreater(motion.left,0)
        self.assertEqual(motion.left,-motion.right)
        self.assertEqual(move(11.8),STOP)
        self.assertEqual(move(12,x=0),STOP)
        self.coach.config.turn_invert=True
        move(14)
        self.assertLess(move(15.1).left,0)
        self.assertEqual(self.coach.motion(self.person(15.2,detected=False),SensorReading(.8,15.2,True),now=15.2,permitted=True),STOP)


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
        d=Dashboard(Config(phone_grace_seconds=.02,phone_min_frames=2,cliff_mode='directional'),':memory:')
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
            for _ in range(5):
                a.tick(time.monotonic(),render_display=False)
                time.sleep(.015)
            self.assertEqual(a.phone_coach.nudges,1)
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
            self.assertGreater(a.phone_coach.snooze_until,time.monotonic()+299)
        finally:
            d.close()


class PhoneDetectionTests(unittest.TestCase):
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
        detector.net.forward.assert_called_once()


if __name__ == '__main__':
    unittest.main()
