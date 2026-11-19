import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'Code/vitalmind_pc_receiver'))
from voice_chat import VoiceChat
from dashboard_server import handler_for

class VoiceHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.voice=VoiceChat(self.tmp.name,lambda path:'hello',lambda text,history,context:'reply')
        self.server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(SimpleNamespace(voice=self.voice),None,b'',None))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url='http://127.0.0.1:'+str(self.server.server_port)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def post(self,headers,body=b'{"text":"hello"}'):
        return urllib.request.urlopen(urllib.request.Request(self.url+'/api/voice/ask',data=body,headers=headers),timeout=2)
    def test_cross_origin_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.post({'Content-Type':'application/json','Origin':'https://unrelated.example'})
        self.assertEqual(e.exception.code,403)
    def test_non_json_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.post({'Content-Type':'text/plain'})
        self.assertEqual(e.exception.code,400)
    def test_question_accepted(self):
        with self.post({'Content-Type':'application/json'}) as response:
            self.assertEqual(response.status,200)
            self.assertIn(json.load(response)['state'],('generating','replied'))

if __name__=='__main__':unittest.main()
