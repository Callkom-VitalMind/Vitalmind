import json
from pathlib import Path
import unittest
import numpy as np
from train_urfd import temporal_features
from train_video_mixed import safe_metrics

class VideoTests(unittest.TestCase):
 def test_unknown_pose_cannot_become_nonfall(self):
  with self.assertRaises(ValueError):temporal_features(np.zeros((8,17,3)))
 def test_gap_is_not_used_as_observed_motion(self):
  p=np.zeros((8,17,3));p[:,:,0]=np.linspace(.1,.9,17);p[:,:,1]=np.linspace(.2,.8,17);p[::2,:,2]=1
  with self.assertRaises(ValueError):temporal_features(p)
 def test_one_class_test_does_not_claim_precision(self):
  result=safe_metrics(np.ones(4),np.ones(4,dtype=bool))
  self.assertIsNone(result['precision']);self.assertIsNone(result['f1']);self.assertIsNone(result['accuracy'])
  self.assertEqual(result['recall'],1)
 def test_source_manifest_keeps_subjects_and_classes_separate(self):
  rows=json.loads(Path(__file__).with_name('gmdcsa_subset.json').read_text())['videos'];subjects={s:{r['subject'] for r in rows if r['split']==s} for s in ['train','validation','test']}
  self.assertFalse(subjects['train']&subjects['test']);self.assertFalse(subjects['validation']&subjects['test']);self.assertFalse(subjects['train']&subjects['validation'])
  for split in subjects:self.assertEqual({r['label'] for r in rows if r['split']==split},{0,1})

if __name__=='__main__':unittest.main()
