# /// script
# requires-python = ">=3.9"
# dependencies = ["sherpa-onnx>=1.12", "numpy"]
# ///
"""全本地转写：Silero VAD 切句 → SenseVoice 识别 → pyannote + 3D-Speaker 说话人分离。

用法：sherpa_asr.py <16kHz 单声道 wav> <模型目录> <输出 json> [--speakers N] [--lang zh]
不联网，模型由 `ai.py setup-local` 预先下载。输出 {"segments": [{start, end, speaker, text}]}。
"""
from __future__ import annotations

import argparse
import json
import os
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx

SENSE_VOICE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
SEGMENTATION = "sherpa-onnx-pyannote-segmentation-3-0"
EMBEDDING = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1, "需要 16kHz 单声道 wav"
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768


def vad_segments(audio: np.ndarray, models: Path) -> list[tuple[float, np.ndarray]]:
    config = sherpa_onnx.VadModelConfig()
    config.silero_vad.model = str(models / "silero_vad.onnx")
    config.silero_vad.min_silence_duration = 0.4
    config.silero_vad.max_speech_duration = 20
    config.sample_rate = 16000
    vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)
    window = config.silero_vad.window_size
    out = []
    for i in range(0, len(audio), window):
        vad.accept_waveform(audio[i:i + window])
        while not vad.empty():
            out.append((vad.front.start / 16000, np.array(vad.front.samples, dtype=np.float32)))
            vad.pop()
    vad.flush()
    while not vad.empty():
        out.append((vad.front.start / 16000, np.array(vad.front.samples, dtype=np.float32)))
        vad.pop()
    return out


def diarize(audio: np.ndarray, models: Path, speakers: int | None) -> list[tuple[float, float, int]]:
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(models / SEGMENTATION / "model.onnx")),
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(models / EMBEDDING)),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=speakers or -1, threshold=0.5),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    sd = sherpa_onnx.OfflineSpeakerDiarization(config)
    return [(r.start, r.end, r.speaker) for r in sd.process(audio).sort_by_start_time()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("wav", type=Path)
    ap.add_argument("models", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--speakers", type=int)
    ap.add_argument("--lang", default="auto")
    a = ap.parse_args()

    audio = read_wav(a.wav)
    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(a.models / SENSE_VOICE / "model.int8.onnx"),
        tokens=str(a.models / SENSE_VOICE / "tokens.txt"),
        num_threads=min(4, os.cpu_count() or 1),
        language=a.lang or "auto",
        use_itn=True,
    )
    turns = [] if a.speakers == 1 else diarize(audio, a.models, a.speakers)

    segments = []
    for start, samples in vad_segments(audio, a.models):
        stream = recognizer.create_stream()
        stream.accept_waveform(16000, samples)
        recognizer.decode_stream(stream)
        end = start + len(samples) / 16000
        segments.append({"start": round(start, 2), "end": round(end, 2), "speaker": _speaker(start, end, turns), "text": stream.result.text})
    a.out.write_text(json.dumps({"segments": segments}, ensure_ascii=False), encoding="utf-8")


def _speaker(start: float, end: float, turns: list[tuple[float, float, int]]):
    """取与这一句重叠时间最长的说话人。"""
    best, best_overlap = None, 0.0
    for s, e, spk in turns:
        overlap = min(end, e) - max(start, s)
        if overlap > best_overlap:
            best, best_overlap = spk, overlap
    return best


if __name__ == "__main__":
    main()
