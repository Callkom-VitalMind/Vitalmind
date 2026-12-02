import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent/'Code/vitalmind_pc_receiver'))
from dashboard_server import LiveState
from voice_chat import VoiceChat,answer,reply_problems

def observation(**changes):
    d=dict(status='valid',connected=True,timestamp_us=time.time_ns()//1000-500000,
        age_s=.5,heart_rate_bpm=72.,spo2_percent=98.,reading_id=11)
    d.update(changes);return d

class SensorContextTests(unittest.TestCase):
    def setUp(self):self.state=LiveState(audio=True,vitals=True)
    def test_actual_fresh_values(self):
        with patch.object(self.state.oximeter,'snapshot',return_value=observation()):c=self.state.chat_context()
        self.assertEqual(c['status'],'valid');self.assertEqual(c['heart_rate_bpm'],72)
        self.assertEqual(c['spo2_percent'],98)
    def test_stale_values_removed(self):
        with patch.object(self.state.oximeter,'snapshot',return_value=observation(age_s=4,timestamp_us=time.time_ns()//1000-4000000)):c=self.state.chat_context()
        self.assertIsNone(c['heart_rate_bpm']);self.assertIsNone(c['spo2_percent'])
        self.assertEqual(c['status'],'stale')
        self.assertIsNone(c['measurement_timestamp_us'])

    def test_fresh_snapshot_preserves_each_reading_independently(self):
        for missing in ('heart_rate_bpm', 'spo2_percent'):
            with self.subTest(missing=missing), patch.object(
                self.state.oximeter, 'snapshot', return_value=observation(**{missing: None})
            ):
                context = self.state.chat_context()
                self.assertEqual(context['status'], 'partial')
                self.assertIsNone(context[missing])
                self.assertEqual(context['spo2_percent' if missing == 'heart_rate_bpm' else 'heart_rate_bpm'],
                                 98 if missing == 'heart_rate_bpm' else 72)

    def test_disconnect_drops_cached_readings(self):
        with patch.object(self.state.oximeter, 'snapshot', return_value=observation(connected=False)):
            context = self.state.chat_context()
        self.assertEqual(context['status'], 'disconnected')
        self.assertIsNone(context['heart_rate_bpm'])
        self.assertIsNone(context['spo2_percent'])

    def test_receiver_fault_removes_values(self):
        self.state.errors=['capture stopped']
        with patch.object(self.state.oximeter,'snapshot',return_value=observation()):c=self.state.chat_context()
        self.assertIsNone(c['heart_rate_bpm']);self.assertEqual(c['status'],'acquisition_error')
    def test_question_snapshots_new_context(self):
        with tempfile.TemporaryDirectory() as root:
            current={'status':'valid','heart_rate_bpm':72,'spo2_percent':98}
            seen=[]
            def respond(text,history,context):seen.append(context);return 'ok'
            chat=VoiceChat(root,responder=respond,context_provider=lambda:dict(current))
            for status in ('valid','stale'):
                if status=='stale':current.update(status='stale',heart_rate_bpm=None,spo2_percent=None)
                chat.ask('What is my pulse?')
                limit=time.monotonic()+2
                while chat.snapshot()['state']=='generating' and time.monotonic()<limit:time.sleep(.01)
            self.assertEqual(seen[0]['heart_rate_bpm'],72)
            self.assertIsNone(seen[1]['heart_rate_bpm'])
    def test_reply_checks_values_and_unavailable_context(self):
        self.assertEqual(reply_problems('Your heart rate is 72 bpm.','What is my heart rate?',{'status':'valid','heart_rate_bpm':72}),[])
        self.assertTrue(reply_problems('Your heart rate is 80 bpm.','What is my heart rate?',{'status':'valid','heart_rate_bpm':72}))
        self.assertTrue(reply_problems('Your heart rate is 72 bpm.','What is my heart rate?',{'status':'stale','heart_rate_bpm':None}))
    def test_model_payload_contains_snapshot(self):
        requests=[]
        history = [
            {'role': 'user', 'content': 'What were my readings?'},
            {'role': 'assistant', 'content': 'Pulse was 55 bpm and SpO₂ was 87%.'},
        ]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return json.dumps({'message':{'content':json.dumps({'answer':'Your heart rate is 72 bpm.'})}}).encode()
        class Opener:
            def open(self,request,**kw):requests.append(json.loads(request.data));return Response()
        with tempfile.TemporaryDirectory() as root:
            (Path(root)/'runtime').mkdir()
            with patch('voice_chat.urllib.request.build_opener',return_value=Opener()):
                reply=answer('How should I interpret my heart rate?',history,Path(root),
                             {'status':'partial','heart_rate_bpm':72,'spo2_percent':None})
        self.assertIn('72',reply)
        self.assertIn('DEVICE OBSERVATIONS',requests[0]['messages'][-1]['content'])
        self.assertIn('pulse: 72 bpm',requests[0]['messages'][-1]['content'])
        self.assertIn('oxygen saturation is unavailable', requests[0]['messages'][-1]['content'])
        self.assertNotIn('87%', json.dumps(requests[0]['messages']))

    def test_direct_readback_ignores_older_values_and_skips_ollama(self):
        history = [
            {'role': 'user', 'content': 'What are my pulse and SpO₂?'},
            {'role': 'assistant', 'content': 'Pulse is 55 bpm and SpO₂ is 87%.'},
        ]
        for status, pulse, oxygen, expected_pulse, expected_oxygen, reason in (
            ('valid', 72, 98, 'Heart rate: 72 bpm', 'SpO₂: 98%', ''),
            ('partial', 72, None, 'Heart rate: 72 bpm', 'SpO₂: unavailable', ''),
            ('partial', None, 98, 'Heart rate: unavailable', 'SpO₂: 98%', ''),
            ('missing', None, None, 'Heart rate: unavailable', 'SpO₂: unavailable', ''),
            ('stale', 55, 87, 'Heart rate: unavailable', 'SpO₂: unavailable', 'expired'),
            ('disconnected', 55, 87, 'Heart rate: unavailable', 'SpO₂: unavailable', 'disconnected'),
            ('valid', float('nan'), -1, 'Heart rate: unavailable', 'SpO₂: unavailable', ''),
        ):
            with self.subTest(status=status, pulse=pulse), patch('voice_chat.urllib.request.build_opener') as opener:
                context = dict(status=status, heart_rate_bpm=pulse, spo2_percent=oxygen)
                reply = answer('And now?', history, Path('/unused'), context)
                self.assertIn(expected_pulse, reply)
                self.assertIn(expected_oxygen, reply)
                self.assertIn(reason, reply)
                self.assertNotIn('55 bpm', reply)
                self.assertNotIn('87%', reply)
                opener.assert_not_called()

    def test_unavailable_interpretation_and_historical_query(self):
        context = dict(status='stale', heart_rate_bpm=55, spo2_percent=87)
        reply = answer('What is my current heart rate and is it normal?', [], Path('/unused'), context)
        self.assertIn('Heart rate: unavailable', reply)
        self.assertIn('fresh measurement', reply)
        self.assertNotIn('55', reply)
        reply = answer('What was my oxygen level yesterday?', [], Path('/unused'), context)
        self.assertIn('Historical measurements are unavailable', reply)

    def test_generated_reply_cannot_attach_missing_values_to_personal_readings(self):
        context = dict(status='partial', heart_rate_bpm=72, spo2_percent=None)
        question = 'How should I interpret my heart rate and SpO₂?'
        for reply in ('Heart rate is 72 bpm and SpO₂ at 98%.', 'Heart rate is 72 bpm and it was 98 percent.'):
            with self.subTest(reply=reply):
                self.assertIn('Unsupported current spo2_percent assertion', reply_problems(reply, question, context))

    def test_equivalent_decimal_formatting_is_accepted(self):
        self.assertEqual(reply_problems('Your pulse rate is 67.0 bpm and SpO2 is 98.0%.',
            'What are my pulse and SpO2?',{'status':'valid','heart_rate_bpm':67.,'spo2_percent':98.}),[])

if __name__=='__main__':unittest.main()
