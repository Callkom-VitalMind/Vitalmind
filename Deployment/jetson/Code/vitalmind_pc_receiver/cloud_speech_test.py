"""Laptop microphone test: Google speech recognition and text translation, no API key."""
import argparse
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import queue
import threading
import wave


def wav_bytes(pcm, rate):
    out = io.BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list-devices', action='store_true')
    parser.add_argument('--device', type=int)
    parser.add_argument('--language', default='en-IN', help='speech recognition locale, e.g. hi-IN, en-IN, gu-IN')
    parser.add_argument('--target', default='en', help='translation language, e.g. en, hi, gu')
    parser.add_argument('--seconds', type=int, default=8)
    parser.add_argument('--rate', type=int, default=16000)
    parser.add_argument('--segments', type=int, default=3, help='finite test; default three segments')
    parser.add_argument('--output', default='speech_sessions')
    args = parser.parse_args()
    import sounddevice as sd
    if args.list_devices:
        print(sd.query_devices())
        return
    if not 2 <= args.seconds <= 30 or args.segments < 1 or args.rate < 8000:
        parser.error('seconds must be 2..30; segments positive; rate at least 8000')
    import speech_recognition as sr
    from deep_translator import GoogleTranslator
    recognizer = sr.Recognizer()
    recognizer.operation_timeout = 20
    translator = GoogleTranslator(source='auto', target=args.target)
    sd.check_input_settings(device=args.device, channels=1, dtype='int16', samplerate=args.rate)
    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    output = folder / f'transcript_{stamp}.jsonl'
    chunks = queue.Queue(maxsize=4)
    failure = threading.Event()
    pending = bytearray()
    target_bytes = args.rate * args.seconds * 2
    captured = 0
    def callback(indata, frames, timing, status):
        nonlocal captured
        if status:
            failure.set()
            return
        if captured >= args.segments:
            return
        pending.extend(bytes(indata))
        while len(pending) >= target_bytes and captured < args.segments:
            block = bytes(pending[:target_bytes])
            del pending[:target_bytes]
            try:
                chunks.put_nowait(block)
                captured += 1
            except queue.Full:
                failure.set()
                return
    print(f'Recording laptop microphone; sending {args.segments} x {args.seconds}s segments to Google speech recognition.')
    print(f'Translation target: {args.target}. Online library test, no API key. Ctrl+C stops.')
    print(f'Text output: {output.resolve()}', flush=True)
    try:
        with output.open('a', encoding='utf-8') as log, sd.RawInputStream(
            device=args.device, samplerate=args.rate, channels=1, dtype='int16',
            blocksize=args.rate // 10, callback=callback,
        ):
            for index in range(args.segments):
                while True:
                    if failure.is_set():
                        raise RuntimeError('Audio input overflow/error or processing backlog. Test stopped; no silent dropping.')
                    try:
                        pcm = chunks.get(timeout=.25)
                        break
                    except queue.Empty:
                        pass
                audio = sr.AudioData(pcm, args.rate, 2)
                try:
                    text = recognizer.recognize_google(audio, language=args.language)
                except sr.UnknownValueError:
                    print(f'Segment {index + 1}: no intelligible speech; skipped.', flush=True)
                    continue
                row = {'segment': index + 1, 'start_s': index * args.seconds,
                       'end_s': (index + 1) * args.seconds, 'transcript': text,
                       'target_language': args.target, 'translation': None}
                print(f"\n[{row['start_s']}-{row['end_s']}s] Transcript: {text}", flush=True)
                try:
                    row['translation'] = translator.translate(text)
                    print(f"Translation ({args.target}): {row['translation']}", flush=True)
                except Exception as error:
                    row['translation_error'] = type(error).__name__
                    print(f'Translation unavailable: {type(error).__name__}; transcript saved.', flush=True)
                finally:
                    log.write(json.dumps(row, ensure_ascii=False) + '\n')
                    log.flush()
            if failure.is_set():
                raise RuntimeError('Audio capture reported an error; results may be incomplete.')
    except KeyboardInterrupt:
        print('\nStopped. Partial unfinished audio is discarded.')
    except sr.RequestError:
        print('Google speech recognition request failed. Check internet; the shared service may be unavailable or rate-limited.')
        raise SystemExit(1)
    except (RuntimeError, sd.PortAudioError) as error:
        print(f'Test stopped: {error}')
        raise SystemExit(1)


if __name__ == '__main__':
    main()
