# Laptop Google speech test

Uses SpeechRecognition.recognize_google (shared no-key recognition service), deep-translator.GoogleTranslator, and sounddevice for laptop microphone capture. Internet is required; audio and text are sent to online Google services. This is a prototype using unofficial access, not Google Cloud paid APIs. Services may fail or be rate-limited.

From Code/vitalmind_pc_receiver:

```powershell
python -m pip install -r requirements-speech.txt
python cloud_speech_test.py --list-devices
python cloud_speech_test.py --language hi-IN --target en
```

Use en-IN for spoken English or gu-IN for Gujarati. --target accepts translation language codes. --device selects a microphone index. Default is three continuous eight-second segments; --segments 10 runs ten. --seconds changes chunk length. Text appears after each chunk plus service latency, not word-by-word. Chunk boundaries can split words. A full processing queue or audio overflow stops the test instead of silently dropping data.

Transcripts and translations save as JSONL in speech_sessions; raw audio is not saved. Unintelligible segments are skipped. Translation failures preserve transcripts. Ctrl+C discards unfinished audio. Laptop microphone only: ESP32 integration and dashboard captions remain future work. No API key is needed. The former OpenAI path has been replaced.

References: https://github.com/Uberi/speech_recognition and https://deep-translator.readthedocs.io/en/latest/usage.html

AI disclosure: Codex implemented this test following the user's request to use no-key Google libraries. Syntax and offline encoding checked; microphone and live Google responses have not been verified.
