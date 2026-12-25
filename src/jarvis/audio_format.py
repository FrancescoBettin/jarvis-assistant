"""Audio compresso, da e verso il telefono: vocali di Telegram e pagina di Jarvis."""

import io

import av
import numpy as np

from jarvis.speech import VOICE_RATE

OPUS_RATE = 48_000
WHISPER_RATE = 16_000


def encode_voice(samples: np.ndarray) -> bytes:
    """L'audio di Kokoro come OGG Opus, il formato dei vocali di Telegram."""
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)[None]
    frame = av.AudioFrame.from_ndarray(pcm, format="s16", layout="mono")
    frame.sample_rate = VOICE_RATE
    resampler = av.AudioResampler(format="s16", layout="mono", rate=OPUS_RATE)
    out = io.BytesIO()
    with av.open(out, "w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=OPUS_RATE)
        stream.codec_context.layout = "mono"
        stream.codec_context.bit_rate = 32_000
        for resampled in [*resampler.resample(frame), *resampler.resample(None)]:
            container.mux(stream.encode(resampled))
        container.mux(stream.encode(None))
    return out.getvalue()


def decode_audio(data: bytes) -> np.ndarray:
    """Un audio qualsiasi, come lo vuole Whisper."""
    # decode_audio di faster-whisper 1.2.1 non funziona con PyAV 19
    resampler = av.AudioResampler(format="s16", layout="mono", rate=WHISPER_RATE)
    with av.open(io.BytesIO(data)) as container:
        frames = [
            resampled
            for frame in [*container.decode(audio=0), None]
            for resampled in resampler.resample(frame)
        ]
    blocks = [frame.to_ndarray().ravel() for frame in frames]
    pcm = np.concatenate(blocks) if blocks else np.zeros(0, np.int16)
    return pcm.astype(np.float32) / 32768
