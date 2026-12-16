from __future__ import annotations

import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

DEFAULT_MODEL = "large-v3-turbo"


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None = None


class TranscribeError(RuntimeError):
    pass


class Transcriber(Protocol):
    def transcribe(self, audio: Path) -> Transcript: ...


def apple_silicon() -> bool:
    # Same condition as the mlx-whisper dependency marker in pyproject.toml.
    return sys.platform == "darwin" and platform.machine() == "arm64"


def make_transcriber(model: str | None = None) -> Transcriber:
    """mlx-whisper on the GPU of an Apple Silicon Mac, faster-whisper on the CPU anywhere else."""
    model = model or DEFAULT_MODEL
    if apple_silicon():
        from reel_vault.transcribe.mlx import MlxWhisperTranscriber

        print(f"transcribing with mlx-whisper ({model}, Apple GPU)", file=sys.stderr)
        return MlxWhisperTranscriber(model)
    from reel_vault.transcribe.local import LocalWhisperTranscriber

    print(f"transcribing with faster-whisper ({model}, CPU)", file=sys.stderr)
    return LocalWhisperTranscriber(model)
