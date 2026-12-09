"""Speech-to-text engines.

The default engine is faster-whisper (open-source Whisper on CTranslate2),
which is multilingual and handles Hindi + English. A deterministic MockEngine
exists so the rest of the app can be tested without downloading a model.
"""
from __future__ import annotations

import os
import threading

import numpy as np

SAMPLE_RATE = 16_000

# Whisper is steered by its prompt: a short sample in the expected scripts nudges
# it to keep both scripts instead of forcing everything into one language.
PROMPTS = {
    None: "Namaste, how are you? ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಾ? नमस्ते, आप कैसे हैं? Mixed Kannada, Hindi and English conversation.",
    "kn": "ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಾ? Hello, how are you? Mixed Kannada and English conversation.",
    "hi": "नमस्ते, आप कैसे हैं? Namaste, how are you? Mixed Hindi and English conversation.",
}


class MockEngine:
    name = "mock"

    def transcribe(self, audio: np.ndarray, language: str | None) -> tuple[str, str]:
        return f"mock transcript {len(audio) / SAMPLE_RATE:.1f}s", language or "en"


class WhisperEngine:
    def __init__(self, model_size: str | None = None) -> None:
        self.model_size = model_size or os.getenv("WHISPER_MODEL", "small")
        self.name = f"faster-whisper:{self.model_size}"
        self._model = None
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()

    def preload(self) -> None:
        self._load()

    def _load(self):
        with self._load_lock:
            if self._model is None:
                from faster_whisper import WhisperModel  # lazy: heavy import

                self._model = WhisperModel(
                    self.model_size,
                    device=os.getenv("WHISPER_DEVICE", "cpu"),
                    compute_type=os.getenv("WHISPER_COMPUTE_TYPE", "int8"),
                )
        return self._model

    def transcribe(self, audio: np.ndarray, language: str | None) -> tuple[str, str]:
        model = self._load()
        with self._infer_lock:  # one inference at a time keeps CPU use predictable
            segments, info = model.transcribe(
                audio,
                language=language,  # None = auto-detect
                task="transcribe",
                beam_size=1,
                vad_filter=True,
                condition_on_previous_text=False,
                initial_prompt=PROMPTS.get(language),  # no prompt for plain English
            )
            text = " ".join(s.text.strip() for s in segments).strip()
        return text, info.language


def get_engine():
    if os.getenv("STT_ENGINE", "whisper").lower() == "mock":
        return MockEngine()
    return WhisperEngine()
