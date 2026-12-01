import argparse
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.check_phone_model import PhoneModel, evaluate, filter_boxes, match_boxes, metrics


class PhoneModelToolTests(unittest.TestCase):
    def test_coco_and_single_class_exports_use_their_actual_class_mapping(self):
        import numpy as np
        from unittest.mock import Mock
        for count,phone in ((80,67),(1,0)):
            with self.subTest(classes=count):
                raw = np.zeros((1,4+count,1),dtype=np.float32)
                raw[0,:4,0] = [320,320,80,160]
                raw[0,4+phone,0] = .8
                net = Mock()
                net.forward.return_value = raw
                with patch('cv2.dnn.readNet',return_value=net):
                    detector = PhoneModel('unused.onnx',class_count=count,phone_class=phone)
                boxes,_ = detector.detect(np.zeros((640,640,3),dtype=np.uint8),.25)
                self.assertEqual(len(boxes),1)
                self.assertEqual(boxes[0]['xyxy'],[280,240,360,400])
                self.assertAlmostEqual(boxes[0]['score'],.8)
                net.forward.return_value = np.zeros((1,4+count+1,1),dtype=np.float32)
                with self.assertRaisesRegex(ValueError,'Expected finite YOLO output'):
                    detector.detect(np.zeros((640,640,3),dtype=np.uint8),.25)

    def test_wrong_region_and_duplicate_boxes_do_not_count_as_successes(self):
        truths = [[10,10,30,50]]
        wrong = {'xyxy':[70,60,95,99],'score':.7}
        right = {'xyxy':[10,10,30,50],'score':.8}
        self.assertEqual(match_boxes(truths,[wrong]),{'tp':0,'fp':1,'fn':1})
        self.assertEqual(match_boxes(truths,[right,right,wrong]),{'tp':1,'fp':2,'fn':0})

    def test_false_positive_rate_requires_negative_examples(self):
        result = metrics([True,True],[True,False])
        self.assertEqual(result['recall'], .5)
        self.assertIsNone(result['false_positive_rate'])
        result = metrics([True,False,False],[True,True,False])
        self.assertEqual(result['precision'], .5)
        self.assertEqual(result['false_positive_rate'], .5)

    def test_spatial_filters_are_opt_in_and_can_reject_real_phone_positions(self):
        upright = {'xyxy':[10,20,30,60],'score':.7}
        low = {'xyxy':[10,85,30,99],'score':.7}
        landscape = {'xyxy':[10,20,80,45],'score':.7}
        boxes = [upright,low,landscape]
        self.assertEqual(filter_boxes(boxes,100),boxes)
        self.assertEqual(filter_boxes(boxes,100,ignore_bottom=.2),[upright,landscape])
        self.assertEqual(filter_boxes(boxes,100,max_aspect=1),[upright])

    def test_desk_phone_is_an_object_positive_but_a_use_cue_negative(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for category in ('phone','desk_phone','no_phone'):
                (root/category).mkdir()
                (root/category/'sample.jpg').write_bytes(category.encode())
            class Detector:
                cv = SimpleNamespace(imread=lambda path: SimpleNamespace(shape=(100,100,3)))
                def detect(self, frame, threshold):
                    return [{'xyxy':[10,20,30,60],'score':.48}],{}
            args = argparse.Namespace(data=root,allow_training_images=False,thresholds=[.25,.5],
                                      ignore_bottom=0,min_aspect=0,max_aspect=None)
            with patch('scripts.check_phone_model.training_hashes',return_value=set()):
                report = evaluate(args,Detector())
            low,high = report['summary']
            self.assertEqual(low['object_presence']['tp'],2)
            self.assertEqual(low['object_presence']['fp'],1)
            self.assertEqual(low['baseline_use_cue']['tp'],1)
            self.assertEqual(low['baseline_use_cue']['fp'],2)
            self.assertEqual(high['object_presence']['fn'],2)
            self.assertEqual(high['baseline_use_cue']['tn'],2)

    def test_training_images_are_rejected_unless_explicitly_marked_as_fit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'phone').mkdir()
            (root/'phone/example.jpg').write_bytes(b'training photo')
            args = argparse.Namespace(data=root,allow_training_images=False,thresholds=[.25],
                                      ignore_bottom=0,min_aspect=0,max_aspect=None)
            known = {hashlib.sha256(b'training photo').hexdigest()}
            detector = SimpleNamespace(cv=SimpleNamespace(imread=lambda path:SimpleNamespace(shape=(100,100,3))),
                                       detect=lambda frame,threshold:([],{}))
            with patch('scripts.check_phone_model.training_hashes',return_value=known):
                with self.assertRaisesRegex(ValueError,'used for training'):
                    evaluate(args,detector)
                args.allow_training_images=True
                report = evaluate(args,detector)
            self.assertEqual(report['scope'],'training-image fit only')
            self.assertIsNone(report['summary'][0]['object_presence']['false_positive_rate'])


if __name__ == '__main__':
    unittest.main()
