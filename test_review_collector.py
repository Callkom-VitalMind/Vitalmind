import sys
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
sys.path.insert(0, str(Path(__file__).parent/'Code/vitalmind_pc_receiver'))
from dashboard_server import PreviewWindows, RecordingSummary
from vitals_processing import Tmp117Reading
START=1_793_467_420_000_000

class CollectorTests(unittest.TestCase):
    @patch('dashboard_server.time.time_ns')
    def test_timestamp_boundary_and_grace(self, clock):
        clock.return_value=(START+4_000_000)*1000
        c=PreviewWindows()
        c.add_regular_samples('audio',START+4_500_000,2,np.ones((4,1),dtype=np.int32))
        a,b=c.snapshot();self.assertEqual(a['audio']['sample_count'],1)
        self.assertEqual(b['audio']['sample_count'],3)
        clock.return_value=(START+7_999_999)*1000
        self.assertFalse(c.snapshot()[0]['complete'])
        clock.return_value=(START+8_000_000)*1000
        self.assertTrue(c.snapshot()[0]['complete'])
    @patch('dashboard_server.time.time_ns')
    def test_duplicate_and_late_reading(self, clock):
        clock.return_value=(START+4_000_000)*1000
        c=PreviewWindows();r=dict(timestamp_us=START+3_000_000,source='control_d',reading_id=1,valid=True,status='valid')
        c.add_vital_reading(r);c.add_vital_reading(r)
        self.assertEqual(c.snapshot()[0]['vitals']['reading_count'],1)
        clock.return_value=(START+8_000_000)*1000
        c.add_vital_reading(dict(r,reading_id=2))
        self.assertEqual(c.snapshot()[0]['vitals']['reading_count'],1)
        self.assertEqual(c.late_dropped,1)
    @patch('dashboard_server.time.time_ns')
    def test_bounded_retention(self, clock):
        c=PreviewWindows()
        for i in range(20):
            clock.return_value=(START+i*5_000_000)*1000
            c.add_regular_samples('audio',START+i*5_000_000,1,np.ones((1,1),dtype=np.int32))
        self.assertEqual(len(c.snapshot()),12)
    def test_recording_exposes_summary(self):
        c=PreviewWindows()
        class Recorder:
            def advance_vitals(self,*args):self.seen=True
        r=Recorder();both=RecordingSummary(c,r);both.advance_vitals(123)
        self.assertTrue(r.seen);self.assertEqual(both.snapshot(),[])

    def test_tmp117_callback_reaches_recorder_without_changing_review_summary(self):
        c=PreviewWindows()
        class Recorder:
            def add_tmp117(self, reading):self.reading=reading
        recorder=Recorder();both=RecordingSummary(c,recorder)
        reading=Tmp117Reading(START,4320)
        both.add_tmp117(reading)
        self.assertIs(recorder.reading,reading)
        self.assertEqual(both.snapshot(),[])

if __name__=='__main__':unittest.main()
