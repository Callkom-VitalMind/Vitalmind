import copy
import unittest
from window_adapter import adapt

START = 1793467420000000
def window():
    return dict(window_start_unix_us=START, window_end_unix_us=START+5_000_000,
        time_basis="unix_us", complete=True, session_id="software_fixture", window_id="fixture",
        audio=dict(sample_count=220500,sample_rate_hz=44100,channels=1,clipped_samples=0),
        vitals=dict(readings=[]))
def reading(stamp=START+4_000_000, identity=1, **changes):
    r=dict(timestamp_us=stamp,reading_id=identity,source="control_d",timing_basis="esp32_ble_receive",
        valid=True,status="valid",spo2_percent=97,heart_rate_bpm=73)
    r.update(changes)
    return r

class AdapterTests(unittest.TestCase):
    def test_missing_stays_missing_and_audio_unprocessed(self):
        r,a=adapt(window())
        self.assertIsNone(r['measurements']['spo2']['value'])
        self.assertEqual(r['signals']['audio']['processing_status'],'not_run')
        self.assertIsNone(r['signals']['audio']['features']['cough_event_count'])
        self.assertIsNone(r['signals']['audio']['coverage_fraction'])
    def test_valid_values_and_actual_age(self):
        w=window();w['vitals']['readings']=[reading()]
        r,a=adapt(w);self.assertEqual(r['measurements']['spo2']['value'],97)
        self.assertEqual(r['measurements']['pulse_rate']['age_s'],1)
        self.assertEqual(r['measurements']['spo2']['quality'],'not_assessed')
    def test_latest_invalid_can_select_prior_with_true_age(self):
        w=window();w['vitals']['readings']=[reading(),reading(START+4_500_000,2,valid=False,status='invalid',spo2_percent=None,heart_rate_bpm=None)]
        r,a=adapt(w);self.assertEqual(r['measurements']['spo2']['age_s'],1)
        self.assertEqual(a['decisions'][1]['decision'],'device_invalid')
    def test_future_is_excluded(self):
        w=window();w['vitals']['readings']=[reading(START+5_000_000)]
        r,a=adapt(w);self.assertIsNone(r['measurements']['spo2']['value'])
    def test_stale_is_null(self):
        w=window();w['vitals']['readings']=[reading(START+1_000_000)]
        r,a=adapt(w);self.assertEqual(r['measurements']['spo2']['status'],'stale')
        self.assertIsNone(r['measurements']['spo2']['value'])
    def test_nonfinite_is_excluded(self):
        w=window();w['vitals']['readings']=[reading(spo2_percent=float('nan'))]
        r,a=adapt(w);self.assertIsNone(r['measurements']['spo2']['value'])
    def test_duplicate_reading_is_not_new(self):
        w=window();w['vitals']['readings']=[reading(),reading(START+4_800_000)]
        r,a=adapt(w);self.assertEqual(r['measurements']['spo2']['age_s'],1)
        self.assertEqual(a['decisions'][1]['decision'],'duplicate_reading_id')
    def test_unfinished_window_rejected(self):
        w=window();w['complete']=False
        with self.assertRaises(ValueError):adapt(w)
    def test_overflow_rejected(self):
        w=window();w['vitals']['overflow']=True
        with self.assertRaises(ValueError):adapt(w)
    def test_source_mismatch(self):
        w=window();w['vitals']['readings']=[reading(source='other')]
        r,a=adapt(w);self.assertIsNone(r['measurements']['spo2']['value'])

if __name__=='__main__':unittest.main()
