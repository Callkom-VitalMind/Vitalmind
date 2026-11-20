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
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return json.dumps({'message':{'content':json.dumps({'answer':'Your heart rate is 72 bpm.'})}}).encode()
        class Opener:
            def open(self,request,**kw):requests.append(json.loads(request.data));return Response()
        with tempfile.TemporaryDirectory() as root:
            (Path(root)/'runtime').mkdir()
            with patch('voice_chat.urllib.request.build_opener',return_value=Opener()):
                reply=answer('What is my heart rate?',[],Path(root),{'status':'valid','heart_rate_bpm':72,'spo2_percent':98})
        self.assertIn('72',reply)
        self.assertIn('DEVICE OBSERVATIONS',requests[0]['messages'][-1]['content'])
        self.assertIn('pulse: 72 bpm',requests[0]['messages'][-1]['content'])
    def test_equivalent_decimal_formatting_is_accepted(self):
        self.assertEqual(reply_problems('Your pulse rate is 67.0 bpm and SpO2 is 98.0%.',
            'What are my pulse and SpO2?',{'status':'valid','heart_rate_bpm':67.,'spo2_percent':98.}),[])

if __name__=='__main__':unittest.main()
