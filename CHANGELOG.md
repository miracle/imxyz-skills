# Changelog

## imxyz-audio-insight 0.1.0

- First release.
- Three ways to get a transcript: import an existing one, local sherpa-onnx (SenseVoice + speaker diarization), or cloud DashScope Fun-ASR. Long cloud runs resume an interrupted task instead of paying again.
- Scene detection with seven scene templates and three lenses.
- Every quote is checked against the transcript segment it cites.
- Optional decision model through OpenRouter (TypeSafe Jev by default): scores the scene and checks that each paraphrase is supported by the lines it cites.
- `ai.py status` shows what is available; `ai.py config set` saves and checks a key.
- Output goes to `<recording>.insight/` next to the recording, or to `--output-dir`.
