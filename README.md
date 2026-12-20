# imxyz-skills

English | [中文](README.zh.md)

Open-source skills for local agents such as Claude Code and Codex.

| Skill | In one line |
|---|---|
| [imxyz-audio-insight](skills/imxyz-audio-insight/SKILL.md) | Hand a recording to your agent. It works out what kind of conversation it is, writes the summary with the matching template, and every claim links back to the exact words said. |

## imxyz-audio-insight

Most open-source options are "Whisper plus one summary prompt". This skill adds three things:

- **Scene detection and template choice.** Meeting, interview / customer call, lecture, podcast, voice memo / journal, brainstorm, or general. Each scene has its own structure.
- **Quotes checked by a script.** Key claims carry a marker such as `[[S1-42]]` that points to segment 42 of the transcript. A script checks that every segment exists and that every quoted phrase really appears in the original. With a decision model configured, it also checks that each unquoted paraphrase is supported by the lines it cites. When a check fails, the agent fixes its own text.
- **Chinese-first ASR.** In the cloud it uses Alibaba Fun-ASR. Locally it uses SenseVoice through sherpa-onnx, with no PyTorch. It can also import existing subtitles and transcripts.

Your agent's own model does the scene detection, the summary and the insights, so you don't need a separate LLM API key.

### Quick start

You need Python 3.9+ and ffmpeg (macOS: `brew install ffmpeg`).

**1. Install the skill**

```bash
npx skills add miracle/imxyz-skills
```

In Claude Code you can also use the plugin marketplace: `/plugin marketplace add miracle/imxyz-skills`, then `/plugin install imxyz-skills@imxyz-skills`.

**2. Pick a transcription mode**

On first use, the agent checks what is available and what is missing, then walks you through it. Pick one:

- **Local, offline:** install [uv](https://docs.astral.sh/uv/), then ask your agent to "set up local transcription for audio-insight" (about 280 MB download).
- **Cloud:** create an API key in the [Alibaba Cloud Model Studio console](https://bailian.console.aliyun.com/) and give it to the agent, or run the command below yourself for hidden input. The key is checked as soon as it is saved.
- **Existing subtitles or transcript:** works as is, no setup.

```bash
python3 <skill folder>/scripts/ai.py config set DASHSCOPE_API_KEY
```

If `DASHSCOPE_API_KEY` is already set in your shell environment, it is used directly.

**3. Ask your agent**

> Summarize samples/meeting.m4a

`samples/` holds three recordings made with macOS `say`: a meeting, a user interview, and a voice memo. Clone the repo to try them. The `.insight/` folder next to each one holds finished output, so you can see the result before setting anything up, for example [samples/meeting.insight/report.md](samples/meeting.insight/report.md). They are in Chinese, and so are the built-in templates. The summary language follows your request or `preferences.md`.

### What you get

By default, output goes to a `<recording>.insight/` folder next to the recording. To put it somewhere else, tell your agent "output to folder xx" and it writes to `xx/<recording>.insight/`. To make that the default, say so in `preferences.md`.

```
meeting.insight/
├── transcript.md      transcript with position markers: [S1-12|01:26] 说话人 1：……
├── meta.json          scene, confidence, reasoning, title, tags
├── scene_judge.json   per-scene probabilities from the decision model (optional)
├── speakers.json      speaker guesses (named only when two signals agree)
├── summary.md         summary written with the scene template
├── insights/          lenses you pick: one-page brief, action items, communication mirror
├── actions.json       structured action items: owner, original time wording, quote, segment
├── verify.json        citation check results
└── report.md          everything in one file
```

Each step saves its output and can be re-run on its own. Switching to another scene template does not need a new transcription.

### Transcription modes

The script picks a mode in this order. You can also name one in the conversation.

| Mode | When | Setup |
|---|---|---|
| Import an existing transcript | The input is `.txt/.srt/.vtt/.json`, or a subtitle file with the same name sits next to the audio | None |
| Local sherpa-onnx + SenseVoice | The local models have been downloaded | Install [uv](https://docs.astral.sh/uv/), then ask your agent to "set up local transcription for audio-insight", or run `python3 scripts/ai.py setup-local` once in the skill folder (about 280 MB) |
| Cloud DashScope Fun-ASR | A key is configured | See step 2. Costs about CNY 0.8 per hour of audio; check Alibaba Cloud's pricing page for current rates. The agent tells you the duration and cost before uploading |

Local mode includes speaker diarization and makes no network calls while transcribing. Cloud mode uploads the audio to DashScope's temporary storage, so you don't need your own bucket.

### Decision model (optional)

Add an [OpenRouter](https://openrouter.ai/) key and the scripts call a decision model (by default [TypeSafe Jev](https://openrouter.ai/docs/guides/features/decisions)) for two jobs:

- **Scene detection:** it picks one scene from the list and returns real probabilities, instead of a confidence the agent estimates itself.
- **Paraphrase checks:** for each unquoted paraphrase, it judges whether the cited lines support it. Unsupported ones go back to the agent to fix.

A decision model only picks from the options it is given and returns probabilities. It writes no text. A recording usually costs well under one US cent. Without a key, the agent judges on its own and nothing else changes.

```bash
python3 <skill folder>/scripts/ai.py config set OPENROUTER_API_KEY
```

To use another decision model on OpenRouter's Decisions endpoint, set `AUDIO_INSIGHT_JUDGE_MODEL` (for example `liquid/d1.2`).

### Scenes and lenses

| Scene | Suggested lenses |
|---|---|
| Meeting | Action items, one-page brief, communication mirror |
| Interview / customer call | Action items, communication mirror, one-page brief |
| Lecture | One-page brief, action items |
| Podcast | One-page brief, communication mirror |
| Voice memo / journal | Action items, one-page brief |
| Brainstorm | One-page brief, action items, communication mirror |
| General | One-page brief, action items |

When the summary is done, the agent lists the suggested lenses for you to choose from.

### Custom templates

Scenes and lenses are Markdown files with YAML frontmatter, and the body is the prompt. You can change a template without touching code. The skill looks for templates in this order:

1. The project: `./.audio-insight/scenes/` and `./.audio-insight/lenses/`
2. Your user folder: `~/.config/audio-insight/scenes/` and `~/.config/audio-insight/lenses/`
3. The built-in `scenes/` and `lenses/` in the skill

A file with the same `id` overrides the one below it. A new `id` adds a new scene. The quickest start is to copy a built-in template and edit it. Fields: `id`, `name`, `signals`, `full_transcript`, `lenses`.

You can also put a `preferences.md` in either folder. Write your preferences in plain language, such as output language, preferred terms, or who the reader is. The agent reads it on every run.

### Privacy

| Mode | Where the audio goes | Where the transcript goes |
|---|---|---|
| Import a transcript | No audio involved | Your agent's model |
| Local | Stays on your machine | Your agent's model |
| Cloud | Uploaded to DashScope temporary storage, deleted after 48 hours | Alibaba Cloud (the recognition result) and your agent's model |
| Decision model (optional, on top of any mode above) | No audio involved | The head-and-tail sample and the lines cited by checked paraphrases go to OpenRouter and the model vendor (TypeSafe by default) |

In every mode, **the transcript enters your agent's context**. That means it is sent to the model provider behind your agent, such as Anthropic or OpenAI. For sensitive recordings, check your agent's and model provider's data policies first.

All output is written locally (next to the recording by default). Apart from the destinations in the table above, the skill uploads nothing. It reads config only from environment variables, `~/.config/audio-insight/.env` and the `.env` in the skill folder, never from other tools' config files.

### Development

```bash
python3 -m unittest discover -s skills/imxyz-audio-insight/tests   # unit tests, standard library only
./samples/make_samples.sh                                          # rebuild the sample recordings (macOS)
```

Not included yet: line-by-line transcript polishing, hotword lists, a detailed-minutes template, more local engines (mlx, whisper.cpp), tracking across recordings, batch processing, and a command-line mode that works without an agent.

### Built with

- Local transcription: [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) with [SenseVoice](https://github.com/FunAudioLLM/SenseVoice), [Silero VAD](https://github.com/snakers4/silero-vad), [pyannote segmentation](https://github.com/pyannote/pyannote-audio) and a [3D-Speaker](https://github.com/modelscope/3D-Speaker) embedding model for speaker diarization
- Cloud transcription: [Alibaba Cloud Model Studio Fun-ASR](https://help.aliyun.com/zh/model-studio/)
- Decision model (optional): [TypeSafe Jev](https://openrouter.ai/docs/guides/features/decisions) through OpenRouter
- Audio conversion: [FFmpeg](https://ffmpeg.org/)

## License

MIT
