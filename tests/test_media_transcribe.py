import shutil
import subprocess

import pytest

from reel_vault.media import extract_audio, extract_frames

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _make_video(path, with_audio: bool):
    inputs = ["-f", "lavfi", "-i", "color=c=black:s=64x64:d=1"]
    if with_audio:
        inputs += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1"]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-shortest", str(path)], check=True)


@needs_ffmpeg
def test_extract_audio(tmp_path):
    video = tmp_path / "v.mp4"
    _make_video(video, with_audio=True)
    out = extract_audio(video, tmp_path / "a.mp3")
    assert out is not None and out.stat().st_size > 0


@needs_ffmpeg
def test_extract_audio_silent_video_returns_none(tmp_path):
    video = tmp_path / "v.mp4"
    _make_video(video, with_audio=False)
    assert extract_audio(video, tmp_path / "a.mp3") is None


@needs_ffmpeg
@pytest.mark.parametrize("seconds,expected", [(4, 3), (40, 5), (120, 6)])
def test_extract_frames_count_and_size(tmp_path, seconds, expected):
    video = tmp_path / "v.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=s=1080x1920:d={seconds}:r=5",
         str(video)],
        check=True,
    )
    frames = extract_frames(video, tmp_path)
    assert len(frames) == expected
    assert frames[0].name.startswith("frame00_") and frames[0].name.endswith("s.jpg")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(frames[0])],
        capture_output=True, text=True, check=True,
    )
    assert probe.stdout.strip() == "576,1024"  # long edge scaled to 1024


def test_extract_frames_bad_file_is_empty(tmp_path):
    bad = tmp_path / "v.mp4"
    bad.write_bytes(b"not a video")
    assert extract_frames(bad, tmp_path) == []


def test_local_backend_uses_ffmpeg_samples(tmp_path, monkeypatch):
    import sys
    import types

    import numpy as np

    from reel_vault.transcribe import base, local

    seen = {}

    class FakeModel:
        def __init__(self, name, device, compute_type):
            seen["model"] = name

        def transcribe(self, audio, vad_filter):
            seen["samples"] = audio
            seg = types.SimpleNamespace(text=" hello there ")
            return iter([seg]), types.SimpleNamespace(language="en")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeModel))
    monkeypatch.setattr(local, "_decode", lambda path: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(base, "apple_silicon", lambda: False)
    result = base.make_transcriber("tiny").transcribe(tmp_path / "a.mp3")
    assert result.text == "hello there" and result.language == "en"
    assert seen["model"] == "tiny" and len(seen["samples"]) == 16000


@needs_ffmpeg
def test_local_decode_gives_16khz_samples(tmp_path):
    from reel_vault.transcribe.local import _decode

    video = tmp_path / "v.mp4"
    _make_video(video, with_audio=True)  # 1 s of tone
    samples = _decode(video)
    assert 15000 < len(samples) < 17000


def test_apple_silicon_uses_mlx_on_the_same_samples(tmp_path, monkeypatch):
    import sys
    import types

    import numpy as np

    from reel_vault.transcribe import base, mlx

    seen = {}

    def fake_transcribe(audio, path_or_hf_repo):
        seen["repo"], seen["samples"] = path_or_hf_repo, audio
        return {"text": " Hello there. ", "language": "en"}

    monkeypatch.setitem(sys.modules, "mlx_whisper", types.SimpleNamespace(transcribe=fake_transcribe))
    monkeypatch.setattr(mlx, "_decode", lambda path: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(base, "apple_silicon", lambda: True)
    result = base.make_transcriber(None).transcribe(tmp_path / "a.mp3")
    assert (result.text, result.language) == ("Hello there.", "en")
    assert seen["repo"] == "mlx-community/whisper-large-v3-turbo" and len(seen["samples"]) == 16000


def test_mlx_repo_names():
    from reel_vault.transcribe.mlx import mlx_repo

    assert mlx_repo("turbo") == "mlx-community/whisper-large-v3-turbo"
    assert mlx_repo("small") == "mlx-community/whisper-small-mlx"
    assert mlx_repo("someone/custom") == "someone/custom"


def test_download_retries_a_dropped_connection(tmp_path, monkeypatch):
    import requests

    from reel_vault import media, network

    monkeypatch.setattr(network.time, "sleep", lambda s: None)

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            return [b"video"]

    calls = []

    def get(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise requests.ConnectionError("reset by peer")
        return Response()

    monkeypatch.setattr(media.requests, "get", get)
    assert media.download("https://cdn/x.mp4", tmp_path / "v.mp4").read_bytes() == b"video"
    assert len(calls) == 2
