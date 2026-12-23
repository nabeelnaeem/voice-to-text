"""Loads Whisper and turns one audio file into text. No GUI code here."""
import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
MODEL_DIR = APP_DIR / "models"
MODEL_FILES = ("config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "model.bin")
SAMPLE_RATE = 16000
UNSURE_BELOW = 0.5

os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

# ctranslate2 looks up the CUDA 12 libraries by name on PATH the first time it uses the card.
_nvidia = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
os.environ["PATH"] = os.pathsep.join(
    [str(_nvidia / "cublas" / "bin"), str(_nvidia / "cudnn" / "bin"), os.environ["PATH"]]
)


@dataclass
class Part:
    text: str
    start: float  # seconds into the audio
    unsure: bool


class Engine:
    def __init__(self):
        self.model = None
        self.path = None
        self.fallback_reason = ""

    @property
    def on_gpu(self):
        return self.model is not None and self.model.model.device == "cuda"

    @property
    def compute_type(self):
        return self.model.model.compute_type

    def find_model(self):
        """Return True if the whole model is already on disk. Never uses the network."""
        from faster_whisper import download_model

        try:
            path = Path(download_model("large-v3", cache_dir=str(MODEL_DIR), local_files_only=True))
        except Exception:
            return False
        if not all((path / name).exists() for name in MODEL_FILES):
            return False
        self.path = str(path)
        return True

    def download(self):
        from faster_whisper import download_model

        self.path = download_model("large-v3", cache_dir=str(MODEL_DIR))

    def load(self):
        from faster_whisper import WhisperModel
        import numpy as np

        try:
            self.model = WhisperModel(self.path, device="cuda", compute_type="float16")
            # Missing CUDA libraries only show up on first use, so use the card once now.
            segments, _ = self.model.transcribe(np.zeros(SAMPLE_RATE, np.float32), language="en")
            list(segments)
        except Exception as error:
            self.use_cpu(error)

    def use_cpu(self, reason):
        from faster_whisper import WhisperModel

        self.fallback_reason = str(reason)
        self.model = None
        self.model = WhisperModel(self.path, device="cpu", compute_type="int8")

    def read_audio(self, path):
        from faster_whisper import decode_audio

        return decode_audio(str(path), sampling_rate=SAMPLE_RATE)

    def transcribe(self, audio, words, on_progress):
        segments, _ = self.model.transcribe(
            audio,
            language="en",
            beam_size=5,
            hotwords=", ".join(words) or None,
            vad_filter=True,
            word_timestamps=True,
        )
        heard = []
        for segment in segments:
            heard.extend(segment.words)
            on_progress(min(1.0, float(segment.end) * SAMPLE_RATE / len(audio)))
        return group_words(heard)


def group_words(heard):
    """Join words into parts: one per sentence, with unsure words split out on their own."""
    parts = []
    sentence_ended = True
    for word in heard:
        unsure = word.probability < UNSURE_BELOW
        if sentence_ended or parts[-1].unsure != unsure:
            parts.append(Part("", float(word.start), unsure))
        parts[-1].text += word.word
        sentence_ended = word.word.endswith((".", "?", "!"))
    if parts:
        parts[0].text = parts[0].text.lstrip()
    return parts
