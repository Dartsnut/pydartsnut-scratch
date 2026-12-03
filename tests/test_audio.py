import struct
import time
from queue import Queue

import miniaudio
import pytest

from pydartsnut_scratch.audio import open_audio


@pytest.fixture
def sink(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    audio = open_audio()
    assert audio is not None
    try:
        yield audio
    finally:
        audio.close()


def test_native_output_retires_completed_and_stopped_voices(sink):
    pcm = struct.pack("<h", 8192) * 4800
    finished = sink.play(pcm, 48000, 1, volume=1, pitch=1, pan=0)
    long = sink.play(pcm, 48000, 1, volume=0, pitch=0.125, pan=0)
    assert finished is not None and long is not None

    deadline = time.monotonic() + 2
    while sink.is_playing(finished) and time.monotonic() < deadline:
        time.sleep(0.005)
    assert not sink.is_playing(finished)
    assert sink.is_playing(long)

    sink.stop_all()
    assert not sink.is_playing(long)
    replacement = sink.play(pcm, 48000, 1, volume=1, pitch=0.125, pan=0)
    assert replacement is not None and sink.is_playing(replacement)
    assert not sink.is_playing(finished)
    sink.close()
    assert not sink.is_playing(replacement)


def test_native_callback_receives_clamped_and_live_effects(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    packets = Queue()
    start = miniaudio.PlaybackDevice.start

    def record_start(device, callback):
        def record():
            frames = yield
            while True:
                pcm = callback.send(frames)
                if pcm:
                    packets.put(bytes(pcm[:8]))
                frames = yield pcm

        recorder = record()
        next(recorder)
        start(device, recorder)

    monkeypatch.setattr(miniaudio.PlaybackDevice, "start", record_start)
    audio = open_audio()
    assert audio is not None
    try:
        # The first two frames of this ramp reveal the initial playback rate.
        ramp = struct.pack("<32h", *range(8192, 9216, 32))
        pcm = struct.pack("<32h", *range(1000, 4200, 100)) + ramp * 3000
        voice = audio.play(pcm, 48000, 1, volume=3, pitch=20, pan=-2)
        assert voice is not None
        assert struct.unpack("<4h", packets.get(timeout=2)) == (1000, 0, 1800, 0)

        audio.set_effects(voice, volume=0.5, pitch=0.125, pan=2)
        deadline = time.monotonic() + 2
        while (remaining := deadline - time.monotonic()) > 0:
            left, right, _, next_right = struct.unpack("<4h", packets.get(timeout=remaining))
            if left == 0 and 4096 <= right < 4608 and next_right - right == 2:
                break
        else:
            pytest.fail("updated volume, pitch, and pan never reached the native callback")
    finally:
        audio.close()


def test_missing_native_backend_returns_no_sink(monkeypatch):
    monkeypatch.delenv("SDL_AUDIODRIVER", raising=False)
    monkeypatch.setattr(miniaudio, "get_enabled_backends", lambda: {miniaudio.Backend.NULL})
    assert open_audio() is None
