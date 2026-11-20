import sys
from pathlib import Path
import tempfile
import time
import unittest
import wave
import numpy as np
sys.path.insert(0,str(Path(__file__).parent/'Code/vitalmind_pc_receiver'))
from voice_chat import VoiceChat,MAX_SECONDS

def wait(chat,states):
    limit=time.monotonic()+3
    while time.monotonic()<limit:
        if chat.snapshot()['state'] in states:return
        time.sleep(.01)
    raise AssertionError(chat.snapshot())

class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.paths=[]
        def recognize(path):
            self.paths.append(path)
            with wave.open(str(path)) as w:
                assert w.getframerate()==16000 and w.getnchannels()==1
            return 'Hello MedGemma'
        self.chat=VoiceChat(self.folder.name,recognize,lambda text,history,context:'Hello there')
        self.tone=(np.sin(np.arange(16000)*.1)*1000).astype(np.int32).reshape(-1,1)<<8
        self.chat.feed(16000,self.tone)
    def tearDown(self):
        if self.chat.timer:self.chat.timer.cancel()
        self.folder.cleanup()
    def test_idle_does_not_record(self):self.assertEqual(self.chat.chunks,[])
    def test_speech_transcript_answer_and_cleanup(self):
        self.chat.start();self.chat.feed(16000,self.tone);self.chat.stop();wait(self.chat,{'ready','error'})
        self.assertEqual(self.chat.snapshot()['transcript'],'Hello MedGemma')
        self.assertTrue(all(not p.exists() for p in self.paths))
        self.chat.ask('Hello MedGemma');wait(self.chat,{'replied','error'})
        self.assertEqual(self.chat.snapshot()['reply'],'Hello there');self.chat.clear();self.assertFalse(self.chat.history)
    def test_silence_rejected(self):
        self.chat.start();self.chat.feed(16000,np.zeros_like(self.tone));self.chat.stop();wait(self.chat,{'error'})
        self.assertFalse(self.paths)
    def test_concurrent_turn_rejected(self):
        self.chat.start()
        with self.assertRaises(ValueError):self.chat.start()
        with self.assertRaises(ValueError):self.chat.ask('Hello')
    def test_duration_bound(self):
        self.chat.start();self.chat.feed(16000,np.tile(self.tone,(MAX_SECONDS+2,1)));wait(self.chat,{'ready','error'})
        self.assertEqual(self.chat.frames,MAX_SECONDS*16000)
    def test_length_bound(self):
        with self.assertRaises(ValueError):self.chat.ask('x'*2001)
    def test_stale_microphone_rejected(self):
        self.chat.last_audio=time.monotonic()-5
        with self.assertRaises(ValueError):self.chat.start()
    def test_rate_change_visible(self):
        self.chat.start();self.chat.feed(44100,self.tone)
        self.assertEqual(self.chat.snapshot()['state'],'error')
    def test_model_failure_visible(self):
        def fail(text,history,context):raise RuntimeError('model busy')
        self.chat.responder=fail;self.chat.ask('Hello');wait(self.chat,{'error'})
        self.assertEqual(self.chat.snapshot()['transcript'],'Hello')

if __name__=='__main__':unittest.main()
