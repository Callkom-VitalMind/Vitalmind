"""Bounded push-to-talk using the existing Jetson microphone stream and local models."""
from collections import deque
import fcntl
import json
import math
import re
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import urllib.request
import wave
import numpy as np
from scipy.signal import resample_poly

MAX_SECONDS = 15
MAX_TEXT = 2000

def make_asr_wav(path, chunks, rate):
    audio=np.concatenate(chunks).astype(np.float64)
    audio-=audio.mean()
    if not len(audio) or np.sqrt(np.mean(audio**2)) < 4:
        raise ValueError("No audible speech captured. Move closer and try again.")
    audio/=max(1,float(np.max(np.abs(audio))))
    divisor=math.gcd(int(rate),16000)
    audio=resample_poly(audio,16000//divisor,int(rate)//divisor)
    pcm=(np.clip(audio,-.99,.99)*30000).astype('<i2')
    with wave.open(str(path),'wb') as out:
        out.setparams((1,2,16000,0,'NONE','not compressed'))
        out.writeframes(pcm.tobytes())

def transcribe(path, root):
    binary=root/'tools/whisper.cpp/build/bin/whisper-cli'
    model=root/'models/ggml-tiny.en.bin'
    output=path.with_suffix('')
    result=subprocess.run([str(binary),'-m',str(model),'-f',str(path),'-l','en',
        '-t','2','-ng','-nt','-otxt','-of',str(output)],capture_output=True,timeout=90)
    if result.returncode:
        raise RuntimeError("Local speech recognition failed: "+result.stderr.decode(errors='replace')[-300:])
    text=output.with_suffix('.txt').read_text().strip()
    if not text or text.strip('[] ').upper() in {'BLANK_AUDIO','SILENCE','MUSIC'}:
        raise ValueError("No speech recognized. Please record again.")
    if len(text)>MAX_TEXT:
        raise ValueError("Transcript is too long; record a shorter question.")
    return text

VITAL_FIELDS = {
    'heart_rate_bpm': ('Heart rate', ' bpm', 1, 254),
    'spo2_percent': ('SpO₂', '%', 1, 100),
}
PULSE = r'(?:heart[ -]rate|pulse(?: rate)?|bpm)'
OXYGEN = r'(?:sp[o0][2₂]|(?:blood )?oxygen(?: saturation| levels?)?)'
READ_REQUEST = re.compile(r"\b(?:my|our|current|latest|readings?|show|report|give|read|check|patient'?s)\b", re.I)
HISTORICAL = re.compile(r'\b(?:earlier|previous|last (?:time|night|reading)|yesterday|history)\b', re.I)


def available_readings(context):
    # Return each usable reading independently from a validated snapshot.
    readings = dict.fromkeys(VITAL_FIELDS)
    if context.get('status') in {'valid', 'partial'}:
        for key, (_, _, low, high) in VITAL_FIELDS.items():
            value = context.get(key)
            if type(value) in (int, float) and low <= value <= high:
                readings[key] = value
    return readings


def requested_readings(text):
    if re.search(r'\bvitals\b', text, re.I):
        return tuple(VITAL_FIELDS)
    return tuple(key for key, pattern in zip(VITAL_FIELDS, (PULSE, OXYGEN))
                 if re.search(rf'\b{pattern}\b', text, re.I))


def vital_readback(text, history, context):
    # Compose direct reading answers without prompting MedGemma for numbers.
    fields = requested_readings(text)
    read_request = READ_REQUEST.search(text)
    if not fields and re.fullmatch(r'(?:and |what about )?now[?! .]*', text, re.I):
        previous = next((message['content'] for message in reversed(history)
                         if message.get('role') == 'user'), '')
        if READ_REQUEST.search(previous):
            fields = requested_readings(previous)
            read_request = True
    bare_readout = re.fullmatch(rf'(?:{PULSE}|{OXYGEN}|vitals)[?.! ]*', text, re.I)
    if not fields or not (read_request or bare_readout):
        return None
    if re.search(r'\b(?:why|how|explain|compare|trend|cough|fall|camera|temperature|ecg)\b', text, re.I):
        return None
    if HISTORICAL.search(text):
        return 'Historical measurements are unavailable in this chat.'

    reply = vital_summary(fields, context)
    if re.search(r'\b(?:normal|safe|healthy|okay|good|low|high|dangerous)\b', text, re.I):
        if any(available_readings(context)[key] is None for key in fields):
            reply += ' Interpreting it requires a fresh measurement and context such as activity and symptoms.'
        else:
            reply += ' Interpretation depends on context such as age, activity, and symptoms.'
    return reply


def vital_summary(fields, context):
    readings = available_readings(context)
    facts = [f"{VITAL_FIELDS[key][0]}: {readings[key]:g}{VITAL_FIELDS[key][1]}"
             if readings[key] is not None else f"{VITAL_FIELDS[key][0]}: unavailable"
             for key in fields]
    reply = 'Oximeter readings when you sent the question. ' + '. '.join(facts) + '.'
    reason = {
        'stale': 'The last oximeter reading expired.',
        'disconnected': 'The oximeter is disconnected.',
        'invalid': 'The oximeter has no usable reading.',
        'waiting': 'The oximeter is waiting for a fresh reading.',
        'acquisition_error': 'The receiver could not verify the oximeter reading.',
    }.get(context.get('status'))
    if reason:
        reply += ' ' + reason
    return reply


def reply_problems(reply, text, context):
    """Narrow measurement grounding checks, not general medical validation."""
    issues=[]
    if ('```' in reply or reply.lstrip().startswith(('{','[')) or any(key in reply for key in
            ('attached_at_unix_us','measurement_timestamp_us','heart_rate_bpm','spo2_percent','SENSOR_CONTEXT','interpretation_context'))):
        issues.append('Return an answer in ordinary prose, not internal sensor JSON or code')
    sentences=[s.strip().casefold() for s in re.split(r'(?<=[.!?])\s+|\n+',reply) if len(s.strip())>=15]
    if len(sentences)!=len(set(sentences)):
        issues.append('Repeated answer text')
    if (re.search(r'\b(normal|safe|healthy)\b',text,re.I)
        and re.search(rf'{PULSE}|{OXYGEN}',text,re.I)
        and not re.search(r'age|activity|symptom|context|rest|interpret|cannot|can.t',reply,re.I)):
        issues.append('Address whether interpretation needs age, activity or symptoms; do not answer only the measurement')
    readings = available_readings(context)
    fields = requested_readings(text)
    numbers = re.findall(r'(?<![\w.])\d+(?:\.\d+)?(?![\w.])', reply)
    for key, label, unit in zip(VITAL_FIELDS, (PULSE, OXYGEN), (r'bpm\b|beats per minute\b', r'%|percent\b')):
        expected = readings[key]
        if expected is not None and key in fields:
            if not any(float(token) == expected for token in numbers):
                issues.append(f'Requested measurement must preserve {key}={expected:g}')
        assertions = re.findall(rf'\b{label}\s*(?:is|was|reads?|:|=|of)\s*(-?\d+(?:\.\d+)?)', reply, re.I)
        if key in fields and READ_REQUEST.search(text):
            assertions += re.findall(rf'(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:{unit})', reply, re.I)
        if any(expected is None or float(value) != expected for value in assertions):
            issues.append('Unsupported current ' + key + ' assertion')
    return list(dict.fromkeys(issues))

def context_text(context):
    readings = available_readings(context)
    facts = [
        f'Device-reported {label}: {readings[key]:g}{unit}.' if readings[key] is not None
        else f'Current {label} is unavailable.'
        for key, label, unit in (('heart_rate_bpm', 'pulse', ' bpm'),
                                 ('spo2_percent', 'oxygen saturation', '%'))
    ]
    if any(value is not None for value in readings.values()):
        age = context.get('age_s_at_send')
        if age is not None:
            facts.append(f'Reading age when sent: {age} seconds.')
        facts.append('Source: Control D oximeter via ESP32 BLE receipt.')
    return ' '.join(facts)


def parse_chat_reply(result):
    if result.get('done_reason')=='length':
        raise ValueError('Generation was truncated')
    content=result.get('message',{}).get('content','')
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:raise ValueError('Repeated response field')
            out[key]=value
        return out
    value=json.loads(content,object_pairs_hook=unique)
    if not isinstance(value,dict) or set(value)!={'answer'} or not isinstance(value['answer'],str):
        raise ValueError('Expected one answer field')
    reply=value['answer'].strip()
    if not 1<=len(reply)<=900:raise ValueError('Answer must be concise and nonempty')
    return reply

def answer(text, history, root, sensor_context=None):
    context=sensor_context or dict(status='unavailable',heart_rate_bpm=None,spo2_percent=None)
    readback = vital_readback(text, history, context)
    if readback is not None:
        return readback
    # Previous device readouts are time-bound and must not seed a later generation.
    history = [message for user, assistant in zip(history[::2], history[1::2])
               if not (requested_readings(user['content']) or requested_readings(assistant['content']))
               for message in (user, assistant)]
    with (root/'runtime/single_review.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError("MedGemma is busy reviewing another window. Try Send again shortly.")
        system=("You are VitalMind, a local conversational assistant. Answer the user's actual question concisely, "
            "in at most four sentences. A speech transcript can contain errors; ask for clarification if needed. "
            "Application-provided device observations follow the question. They replace all readings in older chat turns. "
            "When an observation provides a number, preserve the exact value and unit. "
            "Handle pulse and SpO2 independently. For each unavailable observation, state it is unavailable and never supply a value for it. "
            "Readings describe the moment the question was sent, not necessarily the moment you reply. "
            "Never invent measurements, symptoms or history. Treat user statements as self-reported. "
            "If asked whether a reading is normal, explain that age, activity and symptoms are needed for interpretation; "
            "avoid an unconditional normal/safe judgement and do not add reference-range numbers. Do not diagnose. "
            "Return exactly one JSON object with a single answer field. That field must contain only a short natural-language "
            "answer to the question. Do not copy observation metadata, repeat sentences, include code fences or output sensor JSON.")
        payload=dict(model='vitalmind-medgemma:latest',stream=False,
            messages=[dict(role='system',content=system)]+history+[dict(role='user',content=text+
                '\n\nDEVICE OBSERVATIONS AT QUESTION SEND TIME:\n'+context_text(context))],
            format=dict(type='object',properties=dict(answer=dict(type='string',minLength=1,maxLength=900)),
                required=['answer'],additionalProperties=False),
            options=dict(temperature=0,num_ctx=4096,num_predict=256,num_gpu=8,repeat_penalty=1.15,repeat_last_n=256),keep_alive='5m')
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for attempt in range(2):
            request=urllib.request.Request('http://127.0.0.1:11435/api/chat',
                data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
            with opener.open(request,timeout=180) as response:result=json.load(response)
            raw=result.get('message',{}).get('content','')
            try:
                reply=parse_chat_reply(result)
                issues=reply_problems(reply,text,context)
            except (ValueError,TypeError,AttributeError) as error:
                issues=[str(error)]
            if not issues:
                return reply[:6000]
            payload['messages'] += [dict(role='assistant',content=raw[:4000]),dict(role='user',content=
                'That answer failed response checks: '+json.dumps(issues)+
                '. Return one complete JSON object with an answer containing concise prose answering the original question. '
                'Use only the attached device observations; never copy metadata or invent current readings.')]
        fields = requested_readings(text)
        if fields and READ_REQUEST.search(text):
            return vital_summary(fields, context) + ' MedGemma did not produce a verified explanation.'
        raise RuntimeError('MedGemma could not produce a complete grounded answer. Please retry.')

class VoiceChat:
    def __init__(self, root, transcriber=None, responder=None, context_provider=None):
        self.root=Path(root)
        self.transcriber=transcriber or (lambda path:transcribe(path,self.root))
        self.responder=responder or (lambda text,history,context:answer(text,history,self.root,context))
        self.context_provider=context_provider or (lambda:dict(status='unavailable',heart_rate_bpm=None,spo2_percent=None))
        self.sensor_context={}
        self.injected=transcriber is not None
        self.lock=threading.Lock()
        self.state='idle';self.error=None;self.transcript='';self.reply=''
        self.rate=None;self.last_audio=None;self.frames=0;self.chunks=[]
        self.history=deque(maxlen=4);self.timer=None;self.elapsed=None
        (self.root/'runtime/voice').mkdir(parents=True,exist_ok=True)

    def snapshot(self):
        with self.lock:
            available=self.injected or ((self.root/'tools/whisper.cpp/build/bin/whisper-cli').is_file()
                and (self.root/'models/ggml-tiny.en.bin').is_file())
            return dict(state=self.state,error=self.error,transcript=self.transcript,reply=self.reply,
                available=available,language='English',max_seconds=MAX_SECONDS,
                duration_s=round(self.frames/self.rate,2) if self.rate else 0,
                elapsed_seconds=self.elapsed, sensor_context=dict(self.sensor_context), microphone_fresh=self.last_audio is not None
                    and time.monotonic()-self.last_audio<3)

    def microphone_interrupted(self):
        with self.lock:
            self.last_audio = None
            if self.state == 'recording':
                if self.timer:
                    self.timer.cancel()
                self.chunks = []
                self.frames = 0
                self.state = 'error'
                self.error = 'Microphone capture was interrupted. Record again after it reconnects.'

    def feed(self, rate, samples):
        stop=False
        with self.lock:
            self.last_audio=time.monotonic()
            if self.state!='recording':self.rate=int(rate);return
            if int(rate)!=self.rate:
                self.state='error';self.error='Microphone rate changed; record again';self.chunks=[];return
            pcm=(np.asarray(samples,dtype=np.int32)>>8)
            if pcm.ndim==2:pcm=pcm.astype(np.float64).mean(axis=1)
            pcm=pcm.astype(np.int16)
            remaining=MAX_SECONDS*self.rate-self.frames
            pcm=pcm[:remaining].copy()
            if len(pcm):self.chunks.append(pcm);self.frames+=len(pcm)
            stop=self.frames>=MAX_SECONDS*self.rate
        if stop:self.stop()

    def start(self):
        if not self.snapshot()['available']:raise ValueError('Local speech recognizer is not ready')
        with self.lock:
            if self.state in ('recording','transcribing','generating'):raise ValueError('A voice turn is already active')
            if self.last_audio is None or time.monotonic()-self.last_audio>=3:
                raise ValueError('No fresh Jetson microphone audio. Check the acquisition status.')
            self.state='recording';self.error=None;self.transcript='';self.reply=''
            self.chunks=[];self.frames=0;self.elapsed=None
            self.sensor_context={}
            self.timer=threading.Timer(MAX_SECONDS,self.stop);self.timer.daemon=True;self.timer.start()
        return self.snapshot()

    def stop(self):
        with self.lock:
            if self.state!='recording':return None
            if self.timer:self.timer.cancel()
            chunks=self.chunks;self.chunks=[];rate=self.rate
            self.state='transcribing';self.error=None
        threading.Thread(target=self._transcribe,args=(chunks,rate),daemon=True).start()
        return True

    def _transcribe(self,chunks,rate):
        begin=time.monotonic()
        try:
            if sum(map(len,chunks))<rate//2:raise ValueError('Record at least half a second of speech')
            with tempfile.TemporaryDirectory(dir=self.root/'runtime/voice') as folder:
                path=Path(folder)/'utterance.wav';make_asr_wav(path,chunks,rate)
                text=self.transcriber(path)
            with self.lock:self.transcript=text;self.state='ready';self.elapsed=round(time.monotonic()-begin,3)
        except Exception as error:
            with self.lock:self.state='error';self.error=str(error)

    def ask(self,text):
        if not isinstance(text,str) or not 1<=len(text.strip())<=MAX_TEXT:
            raise ValueError('Enter a question of 1–2000 characters')
        # The provider takes the acquisition lock; call before the voice lock to avoid inversion.
        context=self.context_provider()
        with self.lock:
            if self.state in ('recording','transcribing','generating'):raise ValueError('A voice turn is already active')
            self.transcript=text.strip();self.reply='';self.error=None;self.state='generating'
            self.elapsed=None
            history=list(self.history)
            self.sensor_context=context
        threading.Thread(target=self._answer,args=(text.strip(),history,context),daemon=True).start()

    def _answer(self,text,history,context):
        begin=time.monotonic()
        try:
            reply=self.responder(text,history,context)
            with self.lock:
                self.history.append(dict(role='user',content=text[:1000]))
                self.history.append(dict(role='assistant',content=reply[:1000]))
                self.reply=reply;self.state='replied';self.elapsed=round(time.monotonic()-begin,3)
        except Exception as error:
            with self.lock:self.state='error';self.error=str(error);self.elapsed=round(time.monotonic()-begin,3)

    def clear(self):
        with self.lock:
            if self.state in ('recording','transcribing','generating'):raise ValueError('Wait until the current turn finishes')
            self.history.clear();self.transcript='';self.reply='';self.error=None;self.state='idle'
            self.sensor_context={}
