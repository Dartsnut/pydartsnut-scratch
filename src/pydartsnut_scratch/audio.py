"""Scratch archive WAV decoding and native PCM playback."""

from __future__ import annotations

import io
import logging
import math
import os
import struct
import sys
import wave
from collections.abc import Generator
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, Protocol

import numpy as np

if TYPE_CHECKING:
    import miniaudio

_log = logging.getLogger(__name__)
_RATE = 48_000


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


def _clamp(value: float, lower: float, upper: float) -> float:
    return min(upper, max(lower, value))


@dataclass(slots=True)
class _Voice:
    samples: np.ndarray
    sample_rate: int
    position: float = 0.0
    step: float = 1.0
    left: float = 1.0
    right: float = 1.0

    def set_effects(self, volume: float, pitch: float, pan: float) -> None:
        gain = _clamp(volume, 0, 1)
        balance = _clamp(pan, -1, 1)
        self.step = self.sample_rate / _RATE * _clamp(pitch, 0.125, 8)
        self.left = gain * (1 - max(0, balance))
        self.right = gain * (1 + min(0, balance))


class _NativeAudioSink:
    """Mix independently controlled PCM voices onto one native audio stream."""

    def __init__(self, device: miniaudio.PlaybackDevice) -> None:
        self._device: miniaudio.PlaybackDevice | None = device
        self._lock = Lock()
        self._voices: dict[object, _Voice] = {}

    def play(
        self, pcm: bytes, sample_rate: int, channels: int, *,
        volume: float, pitch: float, pan: float,
    ) -> object | None:
        if channels not in (1, 2) or not 0 < sample_rate <= 0xFFFFFFFF:
            return None
        if not pcm or len(pcm) % (2 * channels):
            return None
        with self._lock:
            if self._device is None or not self._device.running:
                return None
            handle = object()
            voice = _Voice(np.frombuffer(pcm, dtype="<i2").reshape(-1, channels), sample_rate)
            voice.set_effects(volume, pitch, pan)
            self._voices[handle] = voice
            return handle

    def is_playing(self, handle: object) -> bool:
        with self._lock:
            return self._device is not None and self._device.running and handle in self._voices

    def set_effects(self, handle: object, *, volume: float, pitch: float, pan: float) -> None:
        with self._lock:
            voice = self._voices.get(handle)
            if voice is not None:
                voice.set_effects(volume, pitch, pan)

    def stop_all(self) -> None:
        with self._lock:
            self._voices.clear()

    def close(self) -> None:
        with self._lock:
            device, self._device = self._device, None
            self._voices.clear()
        if device is not None:
            device.close()

    def _stream(self) -> Generator[bytes | memoryview, int, None]:
        frames = yield b""
        while True:
            frames = yield self._mix(frames)

    def _mix(self, frames: int) -> bytes | memoryview:
        mix = None
        with self._lock:
            if not self._voices:
                return b""  # Miniaudio pre-fills the output with silence.
            finished = []
            for handle, voice in self._voices.items():
                remaining = len(voice.samples) - voice.position
                if remaining <= 0:
                    # Wait for the next native request after submitting the last frame.
                    finished.append(handle)
                    continue
                count = min(frames, math.ceil(remaining / voice.step))
                if voice.left or voice.right:
                    if mix is None:
                        mix = np.zeros((frames, 2), dtype=np.float32)
                    positions = voice.position + np.arange(count) * voice.step
                    last = len(voice.samples) - 1
                    lower = np.minimum(positions.astype(np.intp), last)
                    upper = np.minimum(lower + 1, last)
                    samples = voice.samples[lower].astype(np.float32)
                    samples += (voice.samples[upper] - samples) * (positions - lower)[:, None]
                    mix[:count, 0] += samples[:, 0] * voice.left
                    mix[:count, 1] += samples[:, -1] * voice.right
                voice.position += count * voice.step
            for handle in finished:
                del self._voices[handle]
        if mix is None:
            return b""
        np.clip(mix, -32768, 32767, out=mix)
        return memoryview(mix.astype(np.int16)).cast("B")


def open_audio() -> AudioSink | None:
    """Open native output, using the null output for a muted emulator."""
    try:
        import miniaudio
    except (ImportError, OSError) as exc:
        _log.warning("Could not load miniaudio: %s", exc)
        return None

    try:
        if os.environ.get("SDL_AUDIODRIVER") == "dummy":
            backends = [miniaudio.Backend.NULL]
        else:
            enabled = miniaudio.get_enabled_backends()
            backends = [backend for backend in miniaudio.Backend
                        if backend in enabled and backend != miniaudio.Backend.NULL]
            if not backends:
                raise miniaudio.MiniaudioError("no native audio backend is available")
        device = miniaudio.PlaybackDevice(sample_rate=_RATE, buffersize_msec=20, backends=backends)
        sink = _NativeAudioSink(device)
        stream = sink._stream()
        next(stream)
        try:
            device.start(stream)
        except (OSError, miniaudio.MiniaudioError):
            sink.close()
            raise
    except (OSError, miniaudio.MiniaudioError) as exc:
        _log.warning("Could not open audio: %s", exc)
        return None
    return sink
