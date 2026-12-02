import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent/'Code/vitalmind_pc_receiver'))
from voice_chat import answer,parse_chat_reply,reply_problems

class ReplyFormatTests(unittest.TestCase):
    def test_extracts_prose_only(self):
        self.assertEqual(parse_chat_reply({'message':{'content':'{"answer":"Your pulse is 71 bpm."}'}}),'Your pulse is 71 bpm.')
    def test_truncated_output_is_not_accepted(self):
        with self.assertRaises(ValueError):parse_chat_reply({'done_reason':'length','message':{'content':'{"answer":"Your pulse is 71 bpm."}'}})
    def test_repeated_json_objects_rejected(self):
        with self.assertRaises(ValueError):parse_chat_reply({'message':{'content':'{"answer":"first"}{"answer":"second"}'}})
    def test_duplicate_field_rejected(self):
        with self.assertRaises(ValueError):parse_chat_reply({'message':{'content':'{"answer":"first","answer":"second"}'}})
    def test_internal_json_echo_rejected(self):
        context={'status':'valid','heart_rate_bpm':71,'spo2_percent':98}
        raw='```json\n'+json.dumps(context)+'\n```'
        self.assertTrue(reply_problems(raw,'What is my heart rate?',context))
    def test_repeated_sentence_rejected(self):
        self.assertTrue(reply_problems('Your pulse is 71 bpm. Your pulse is 71 bpm.','hello',{}))
    def test_normality_question_needs_qualified_interpretation(self):
        context={'status':'valid','heart_rate_bpm':71,'spo2_percent':98}
        question='What is my heart rate and is it normal?'
        self.assertTrue(reply_problems('Your heart rate is 71 bpm.',question,context))
        self.assertEqual(reply_problems('Your heart rate is 71 bpm. Interpretation depends on age and activity.',question,context),[])
    def test_one_retry_replaces_echo_with_prose(self):
        requests=[]
        class Response:
            def __init__(self,text):self.text=text
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return json.dumps({'message':{'content':self.text}}).encode()
        class Opener:
            def open(self,request,**kw):
                requests.append(json.loads(request.data))
                return Response('{"status":"valid","heart_rate_bpm":71}' if len(requests)==1 else '{"answer":"Your heart rate is 71 bpm."}')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'runtime').mkdir()
            with patch('voice_chat.urllib.request.build_opener',return_value=Opener()):
                reply=answer('How should I interpret my heart rate?',[],root,{'status':'valid','heart_rate_bpm':71,'spo2_percent':98})
        self.assertEqual(reply,'Your heart rate is 71 bpm.')
        self.assertEqual(len(requests),2)
        self.assertEqual(requests[0]['format']['required'],['answer'])
        self.assertNotIn('heart_rate_bpm',requests[0]['messages'][-1]['content'])

    def test_failed_personal_explanation_returns_available_facts(self):
        context = {'status': 'partial', 'heart_rate_bpm': 72, 'spo2_percent': None}
        unsafe = {'message': {'content': '{"answer":"Pulse is 72 bpm and SpO2 is 93%."}'}}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'runtime').mkdir()
            with patch('voice_chat.urllib.request.build_opener') as opener, patch(
                'voice_chat.json.load', return_value=unsafe
            ):
                reply = answer('How should I interpret my pulse and SpO2?', [], root, context)
        self.assertEqual(opener.return_value.open.call_count, 2)
        self.assertIn('Heart rate: 72 bpm', reply)
        self.assertIn('SpO₂: unavailable', reply)
        self.assertNotIn('93%', reply)

if __name__=='__main__':unittest.main()
