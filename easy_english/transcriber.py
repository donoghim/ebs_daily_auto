import json
import os
from pathlib import Path


def transcribe(path):
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio

    audio = decode_audio(str(path))
    duration = len(audio) / 16000
    if not 900 <= duration <= 1500:
        raise ValueError("Unexpected broadcast duration")
    # Separate English pass helps recover the short dialogues inside Korean commentary.
    tracks = {}
    for model, language in [('small', 'ko'), ('base.en', 'en')]:
        engine = WhisperModel(model, device='cpu', compute_type='int8',
                              download_root=os.getenv('WHISPER_CACHE'))
        segments, _ = engine.transcribe(audio, language=language, beam_size=3,
                                        condition_on_previous_text=False)
        tracks[language] = [[int(s.start), s.text.strip()] for s in segments
                            if s.text.strip() and s.avg_logprob > -1.2]
        del engine
    if any(len(lines) < 20 or lines[-1][0] < duration * .8 for lines in tracks.values()):
        raise ValueError("Incomplete transcription")
    return {'seconds': int(duration), **tracks}


if __name__ == '__main__':
    import sys
    Path(sys.argv[2]).write_text(json.dumps(transcribe(sys.argv[1]), ensure_ascii=False),
                                 encoding='utf-8')
