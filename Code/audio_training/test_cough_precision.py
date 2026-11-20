import unittest
import numpy as np
from cough_precision import score_blocks,BASE_SHA256

class PrecisionTests(unittest.TestCase):
 def setUp(self):
  self.labels=['class'+str(i) for i in range(521)];self.labels[42]='Cough';self.labels[43]='Throat clearing'
 def test_throat_clearing_and_stronger_unrelated_sound_are_rejected(self):
  s=np.zeros((1,521));s[0,42]=.1;s[0,43]=.1
  self.assertFalse(score_blocks(s,self.labels,BASE_SHA256)['cough_flag'])
  s[0,43]=.01;self.assertTrue(score_blocks(s,self.labels,BASE_SHA256)['cough_flag'])
  s[0,0]=.9;self.assertFalse(score_blocks(s,self.labels,BASE_SHA256)['cough_flag'])
 def test_missing_blocks_are_unknown_not_non_cough(self):
  self.assertIsNone(score_blocks(np.zeros((0,521)),self.labels,BASE_SHA256)['cough_flag'])
 def test_wrong_artifact_is_rejected(self):
  with self.assertRaises(ValueError):score_blocks(np.zeros((1,521)),self.labels,'unknown')
 def test_nonfinite_or_out_of_range_is_rejected(self):
  for value in [np.nan,np.inf,-.1,1.1]:
   s=np.zeros((1,521));s[0,0]=value
   with self.assertRaises(ValueError):score_blocks(s,self.labels,BASE_SHA256)

if __name__=='__main__':unittest.main()
