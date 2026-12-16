"""On-device Whisper on Apple Silicon via mlx-whisper: runs on the Mac's GPU, audio never leaves it.

The model is downloaded once from the Hugging Face Hub on first use and cached.
"""

from __future__ import annotations

from pathlib import Path

from reel_vault.transcribe.base import TranscribeError, Transcript
from reel_vault.transcribe.local import _decode


def mlx_repo(model: str) -> str:
    """mlx-community's repo for a Whisper size name; full repo ids pass through."""
    if "/" in model:
        return model
    if model in ("large-v3-turbo", "turbo"):
        return "mlx-community/whisper-large-v3-turbo"
    return f"mlx-community/whisper-{model}-mlx"  # e.g. whisper-small-mlx


class MlxWhisperTranscriber:
    def __init__(self, model: str = "large-v3-turbo"):
        try:
            import mlx_whisper
        except ImportError as e:
            raise TranscribeError("mlx-whisper is not installed: uv sync") from e
        self._mlx = mlx_whisper
        self._repo = mlx_repo(model)

    def transcribe(self, audio: Path) -> Transcript:
        try:
            result = self._mlx.transcribe(_decode(audio), path_or_hf_repo=self._repo)
        except TranscribeError:
            raise
        except Exception as e:
            raise TranscribeError(f"mlx whisper failed: {e}") from e
        return Transcript(text=result["text"].strip(), language=result.get("language") or None)
