"""Audio export functionality."""

import os
import warnings
import wave

import numpy as np
from PySide6.QtCore import QObject, QThread, Signal

from utils.logger import get_logger

logger = get_logger(__name__)

# Set ffmpeg path before pydub is imported to suppress warning
try:
    import imageio_ffmpeg

    os.environ["FFMPEG_BINARY"] = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    pass

# Suppress pydub ffmpeg warning
warnings.filterwarnings("ignore", message=".*ffmpeg.*", category=RuntimeWarning)


def _get_ffmpeg_path():
    """Get ffmpeg path, trying imageio_ffmpeg first."""
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        pass
    return "ffmpeg"


def _concat_with_crossfade(
    chunks: list[np.ndarray], sr: int, fade_ms: int = 20
) -> np.ndarray:
    """Concatenate audio chunks with crossfade to remove clicks at boundaries.

    Uses equal-power crossfade (cos/sin ramps) at boundaries, then normalizes
    the entire output to [-1, 1] to prevent any clipping from signal summation.
    """
    if not chunks:
        return np.array([], dtype=np.float32)
    if len(chunks) == 1:
        return chunks[0].astype(np.float32)
    fade_n = int(sr * fade_ms / 1000)
    if fade_n < 2:
        return np.concatenate([c.astype(np.float32) for c in chunks])

    # Equal-power crossfade ramps (cos² + sin² = 1.0 at every point)
    t = np.linspace(0.0, np.pi / 2, fade_n, dtype=np.float32)
    fade_out = np.cos(t)  # 1.0 -> 0.0
    fade_in = np.sin(t)   # 0.0 -> 1.0

    out = chunks[0].astype(np.float32)
    for nxt in chunks[1:]:
        nxt = nxt.astype(np.float32)
        if len(out) >= fade_n and len(nxt) >= fade_n:
            out[-fade_n:] = out[-fade_n:] * fade_out + nxt[:fade_n] * fade_in
            out = np.concatenate([out, nxt[fade_n:]])
        else:
            out = np.concatenate([out, nxt])

    # Normalize to prevent clipping from crossfade summation
    if len(out) == 0:
        return out
    peak = float(np.max(np.abs(out)))
    if peak > 1.0:
        out = out / peak
    return out


def _configure_pydub():
    """Configure pydub to use bundled ffmpeg."""
    try:
        ffmpeg_path = _get_ffmpeg_path()
        if ffmpeg_path:
            import pydub

            pydub.AudioSegment.converter = ffmpeg_path
            # pydub also uses ffprobe for reading; point it to same binary if possible
            try:
                pydub.AudioSegment.ffprobe = ffmpeg_path.replace("ffmpeg", "ffprobe")
            except Exception:
                pass
            os.environ["FFMPEG_BINARY"] = ffmpeg_path
    except Exception:
        pass


class ExportWorker(QThread):
    """Worker thread for audio export."""

    progress_updated = Signal(float)
    progress_text = Signal(str)
    export_complete = Signal(str)
    error_occurred = Signal(str)

    def __init__(
        self,
        tts_engine,
        sentences,
        voice_id,
        output_path,
        format_type,
        speed,
        pitch,
        parent=None,
    ):
        super().__init__(parent)
        self.tts_engine = tts_engine
        self.sentences = sentences
        self.voice_id = voice_id
        self.output_path = output_path
        self.format_type = format_type
        self.speed = speed
        self.pitch = pitch
        self._is_cancelled = False

    def run(self):
        """Perform export."""
        from utils.security import validate_export_path, validate_synthesis_text

        try:
            _configure_pydub()

            # Validate destination early (fail fast, no wasted synthesis).
            validated = validate_export_path(self.output_path, self.format_type)
            self.output_path = str(validated)
            logger.info(
                "Export start: %d sentences -> %s (%s)",
                len(self.sentences),
                self.output_path,
                self.format_type,
            )

            all_audio = []
            sample_rate = None
            total_sentences = len(self.sentences)
            if total_sentences == 0:
                raise ValueError("No text to export")

            for i, sentence in enumerate(self.sentences):
                if self._is_cancelled:
                    return

                self.progress_text.emit(f"Synthesizing {i + 1}/{total_sentences}...")

                try:
                    validate_synthesis_text(sentence)
                except ValueError:
                    logger.debug("SKIP sentence %d: validate failed", i)
                    continue  # skip empty sentences

                logger.info(
                    "Synth [%d/%d] voice=%s engine=%s text=%r",
                    i + 1,
                    total_sentences,
                    self.voice_id,
                    type(self.tts_engine).__name__,
                    sentence[:60],
                )
                result = self.tts_engine.synthesize(
                    sentence, self.voice_id, self.speed, self.pitch
                )
                if result is None:
                    # Synthesis was stopped/cancelled.
                    logger.info("Synth [%d] returned None (cancelled?)", i)
                    return
                audio, sr = result
                if len(audio) == 0:
                    logger.info("Synth [%d] returned empty audio, skipping", i)
                    continue
                logger.info(
                    "Synth [%d] done: %d samples @ %d Hz, min=%.4f max=%.4f",
                    i + 1,
                    len(audio),
                    sr,
                    float(audio.min()),
                    float(audio.max()),
                )
                all_audio.append(audio)
                sample_rate = sr

                progress = (i + 1) / total_sentences
                self.progress_updated.emit(progress)

            if self._is_cancelled:
                return

            if not all_audio:
                raise ValueError("No audio generated (empty input?)")

            self.progress_text.emit("Saving file...")
            total_samples = sum(len(a) for a in all_audio)
            logger.info(
                "Saving %d chunks, total samples %d, sr=%s",
                len(all_audio),
                total_samples,
                sample_rate,
            )

            # Concatenate all audio chunks with crossfade to remove clicks
            audio = _concat_with_crossfade(all_audio, sample_rate or 22050)
            logger.info(
                "Concatenated: %d total samples, sr=%d", len(audio), sample_rate or 22050
            )
            if len(audio) == 0:
                raise ValueError("Audio is empty after concatenation")

            if self.format_type == "wav":
                self._save_wav(audio, sample_rate)
            elif self.format_type == "mp3":
                self._save_mp3(audio, sample_rate)
            else:
                raise ValueError(f"Unsupported format: {self.format_type}")

            self.progress_updated.emit(1.0)
            self.export_complete.emit(str(self.output_path))

        except Exception as e:
            self.error_occurred.emit(f"Export error: {e}")

    def _save_wav(self, audio: np.ndarray, sample_rate: int):
        """Save audio as WAV file."""
        logger.info(
            "_save_wav: %d samples, sr=%d, path=%s",
            len(audio),
            sample_rate,
            self.output_path,
        )
        audio = np.clip(audio, -1.0, 1.0)
        audio_int = (audio * 32767).astype(np.int16)

        with wave.open(str(self.output_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(audio_int.tobytes())
        logger.info("_save_wav done: %d bytes", os.path.getsize(str(self.output_path)))

    def _save_mp3(self, audio: np.ndarray, sample_rate: int):
        """Save audio as MP3 file."""
        try:
            from pydub import AudioSegment

            audio = np.clip(audio, -1.0, 1.0)
            audio_int = (audio * 32767).astype(np.int16)

            audio_segment = AudioSegment(
                audio_int.tobytes(), frame_rate=sample_rate, sample_width=2, channels=1
            )

            audio_segment.export(str(self.output_path), format="mp3", bitrate="192k")
        except ImportError:
            self.progress_text.emit("pydub not installed, saving as WAV...")
            wav_path = str(self.output_path)
            if wav_path.lower().endswith(".mp3"):
                wav_path = wav_path[:-4] + ".wav"
            self.output_path = wav_path
            self._save_wav(audio, sample_rate)
        except Exception as e:
            self.progress_text.emit(f"MP3 error: {e}. Saving as WAV...")
            wav_path = str(self.output_path)
            if wav_path.lower().endswith(".mp3"):
                wav_path = wav_path[:-4] + ".wav"
            self.output_path = wav_path
            self._save_wav(audio, sample_rate)

    def cancel(self):
        """Cancel export."""
        self._is_cancelled = True


class AudioExporter(QObject):
    """Manages audio export operations."""

    export_started = Signal()
    export_progress = Signal(float)
    export_progress_text = Signal(str)
    export_complete = Signal(str)
    export_error = Signal(str)

    def __init__(self, tts_engine, parent=None):
        super().__init__(parent)
        self.tts_engine = tts_engine
        self._worker = None
        self._last_output_path = None

    def export_to_file(
        self,
        sentences: list,
        voice_id: str,
        output_path: str,
        format_type: str = "mp3",
        speed: float = 1.0,
        pitch: float = 1.0,
    ):
        """Export sentences to audio file."""
        if self._worker and self._worker.isRunning():
            self.export_error.emit("Export already in progress")
            return

        if not sentences:
            self.export_error.emit("No text to export")
            return

        if format_type not in ("mp3", "wav"):
            self.export_error.emit(f"Unsupported format: {format_type}")
            return

        if not voice_id:
            self.export_error.emit("No voice selected")
            return

        try:
            from utils.security import validate_export_path

            validated = validate_export_path(output_path, format_type)
            output_path = str(validated)
        except (ValueError, FileNotFoundError) as e:
            self.export_error.emit(str(e))
            return

        self._worker = ExportWorker(
            self.tts_engine, sentences, voice_id, output_path, format_type, speed, pitch
        )

        self._worker.progress_updated.connect(self.export_progress.emit)
        self._worker.progress_text.connect(self.export_progress_text.emit)
        self._worker.export_complete.connect(self._on_export_complete)
        self._worker.error_occurred.connect(self.export_error.emit)

        self._last_output_path = output_path
        self.export_started.emit()
        self._worker.start()

    def _on_export_complete(self, filepath: str):
        """Handle export completion."""
        self._last_output_path = filepath
        self.export_complete.emit(filepath)

    def cancel_export(self):
        """Cancel current export."""
        if self._worker:
            self._worker.cancel()
            self._worker.wait()
            self._worker = None

    @property
    def is_exporting(self):
        return self._worker is not None and self._worker.isRunning()

    @property
    def last_output_path(self):
        return self._last_output_path
