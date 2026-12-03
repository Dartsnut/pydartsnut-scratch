"""Engine-side audio seam and Scratch archive WAV decoding."""

from __future__ import annotations

import io
import struct
import sys
import wave
from typing import Protocol

import numpy as np


class AudioSink(Protocol):
    """An engine-owned, nonblocking mixer. Each play returns a separate voice."""

    def play(
        self, pcm: bytes, sample_rate: int, channels: int, *, volume: float, pitch: float, pan: float
    ) -> object | None:
        """Queue interleaved signed 16-bit little-endian PCM, or return None if rejected.

        Volume ranges from 0 to 1, pitch is a playback-rate ratio from 1/8 to 8,
        and pan ranges from -1 (left) to 1 (right).
        """
        ...

    def is_playing(self, handle: object) -> bool: ...

    def set_effects(self, handle: object, *, volume: float, pitch: float, pan: float) -> None: ...

    def stop_all(self) -> None: ...

    def close(self) -> None:
        """Stop playback and release the mixer."""
        ...


def decode_wav(asset: bytes) -> tuple[bytes, int, int] | None:
    # shortcut: PCM WAV only, extend the decoder when compressed assets are supported.
    try:
        with wave.open(io.BytesIO(asset), "rb") as sound:
            channels = sound.getnchannels()
            rate = sound.getframerate()
            width = sound.getsampwidth()
            frames = sound.getnframes()
            frame_size = channels * width
            if channels not in (1, 2) or width not in (1, 2, 3, 4) or rate <= 0:
                return None
            if not 0 < frames <= len(asset) // frame_size:
                return None
            pcm = sound.readframes(frames)
    except (EOFError, struct.error, wave.Error):
        return None
    if len(pcm) != frames * frame_size:
        return None
    if width == 1:
        # WAV's 8-bit samples are unsigned; all other widths are signed.
        samples = np.frombuffer(pcm, dtype=np.uint8).astype("<i2")
        samples -= 128
        samples <<= 8
        pcm = samples.tobytes()
    elif width != 2 or sys.byteorder != "little":
        # wave returns samples in native byte order. Keep the most significant 16 bits.
        samples = np.frombuffer(pcm, dtype=np.uint8).reshape(-1, width)
        significant = samples[:, -2:] if sys.byteorder == "little" else samples[:, 1::-1]
        pcm = significant.tobytes()
    return pcm, rate, channels
