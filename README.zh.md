# imxyz-skills

[English](README.md) | 中文

给本地 Agent（Claude Code、Codex 等）用的开源 skill 集合。

| Skill | 一句话 |
|---|---|
| [imxyz-audio-insight](skills/imxyz-audio-insight/SKILL.md) | 丢一个录音给你的 Agent，它会判断这是什么场合，用对应的模板写出总结，每条结论都能回到原话。 |

## imxyz-audio-insight

市面上大多数开源方案是「Whisper + 一个总结 prompt」。这个 skill 多做了三件事：

- **自动识别场景、选模板**：会议、访谈 / 客户沟通、讲座学习、播客对谈、个人备忘 / 日记、头脑风暴、通用，每种场景用各自的结构写。
- **结论带原话，由脚本核对**：总结里的关键结论都标着 `[[S1-42]]`，指向转录稿第 42 段。脚本逐条核对段号存在、引号里的话确实是原文；配了判定模型时，不带引号的转述也会核对有没有原文支撑。核对不过 Agent 会自己改。
- **中文优先的转录**：云端用阿里云 Fun-ASR，本地用 SenseVoice（sherpa-onnx，不需要 PyTorch），也能直接导入已有的字幕和文稿。

判断场景、写总结、提洞察都由你的 Agent 自己的模型完成，不需要另配大模型 API key。

### 快速开始

前提：Python 3.9+ 和 ffmpeg（macOS：`brew install ffmpeg`）。

**1. 安装 skill**

```bash
npx skills add miracle/imxyz-skills
```

Claude Code 也可以用插件市场：`/plugin marketplace add miracle/imxyz-skills`，再 `/plugin install imxyz-skills@imxyz-skills`。

**2. 选一种转录方式**

第一次用时，Agent 会先检查现在能用什么、还差什么，再引导你。三种方式任选一种：

- **本地离线**：装好 [uv](https://docs.astral.sh/uv/)，对 Agent 说「帮我装好 audio-insight 的本地转录」（下载约 280MB）。
- **云端**：在[阿里云百炼控制台](https://bailian.console.aliyun.com/)创建 API Key，交给 Agent，或者自己在终端运行下面的命令隐藏输入。写入后会当场验证。
- **已有字幕或文稿**：直接用，不用配置。

```bash
python3 <skill 目录>/scripts/ai.py config set DASHSCOPE_API_KEY
```

已经在 shell 里设过 `DASHSCOPE_API_KEY` 环境变量的，直接生效。

**3. 对 Agent 说**

> 帮我总结 samples/meeting.m4a

`samples/` 里有三段用 macOS `say` 合成的样本录音（会议、用户访谈、个人备忘），克隆本仓库就能试。每段旁边的 `.insight/` 目录是已经跑好的产出，什么都不配也能先看成品，比如 [samples/meeting.insight/report.md](samples/meeting.insight/report.md)。

### 你会得到什么

产物默认放在录音旁边的 `<录音名>.insight/` 目录。想放到别处，对 Agent 说「输出到 xx 目录」，产物会写到 `xx/<录音名>.insight/`；想每次都这样，写进 `preferences.md`。

```
meeting.insight/
├── transcript.md      带定位标记的转录稿：[S1-12|01:26] 说话人 1：……
├── meta.json          场景、置信度、判断理由、标题、标签
├── scene_judge.json   判定模型给出的各场景概率（可选）
├── speakers.json      说话人推测（两个信号一致才署名）
├── summary.md         按场景模板写的总结
├── insights/          你选的视角：一页纸简报、行动项、沟通风格镜子
├── actions.json       结构化行动项：负责人、原始时间表述、原话、段号
├── verify.json        引用核对结果
└── report.md          汇总
```

总结里的一条待办长这样：

```markdown
- [ ] 整理定价相关的数据需求发到群里（负责人：说话人 1；时间：明天下午 3 点前）“明天下午3点前发到群里”[[S1-12]]
```

每一步都落盘，可以单独重跑；换场景模板不用重新转录。

### 转录方式

脚本按下面的顺序自动选择，也可以在对话里指定：

| 方式 | 什么时候用 | 准备 |
|---|---|---|
| 导入已有文稿 | 输入是 `.txt/.srt/.vtt/.json`，或录音旁有同名字幕 | 无 |
| 本地 sherpa-onnx + SenseVoice | 已下载本地模型 | 装 [uv](https://docs.astral.sh/uv/)，对 Agent 说「帮我装好 audio-insight 的本地转录」，或在 skill 目录运行一次 `python3 scripts/ai.py setup-local`（约 280MB） |
| 云端 DashScope Fun-ASR | 配置了 key | 见快速开始第 2 步。约 0.8 元 / 小时（以阿里云官网为准），调用前 Agent 会告诉你时长和费用 |

本地模式带说话人分离，转录时不联网。云端模式会把音频上传到 DashScope 的临时存储，不需要你自己准备存储桶。

### 判定模型（可选）

再配一个 [OpenRouter](https://openrouter.ai/) key，脚本会调用判定模型（默认 [TypeSafe Jev](https://openrouter.ai/docs/guides/features/decisions)）做两件事：

- **判断场景**：从场景列表里选一个，给出真实的概率，而不是 Agent 自己估的置信度。
- **核对转述**：逐条判断不带引号的转述能不能被所引原文支撑，不支撑的退回给 Agent 改。

判定模型只从给定选项里选、返回概率，不写任何文字。一段录音的花费通常不到 1 分钱。没配时由 Agent 自己判断，流程不变。

```bash
python3 <skill 目录>/scripts/ai.py config set OPENROUTER_API_KEY
```

想换成 OpenRouter Decisions 接口下的其他判定模型，设置 `AUDIO_INSIGHT_JUDGE_MODEL`（如 `liquid/d1.2`）。

### 场景和视角

| 场景 | 推荐视角 |
|---|---|
| 会议 | 行动项、一页纸简报、沟通风格镜子 |
| 访谈 / 客户沟通 | 行动项、沟通风格镜子、一页纸简报 |
| 讲座学习 | 一页纸简报、行动项 |
| 播客对谈 | 一页纸简报、沟通风格镜子 |
| 个人备忘 / 日记 | 行动项、一页纸简报 |
| 头脑风暴 | 一页纸简报、行动项、沟通风格镜子 |
| 通用 | 一页纸简报、行动项 |

总结写完后，Agent 会列出推荐的视角让你选。

### 自定义模板

场景和视角都是带 YAML frontmatter 的 Markdown 文件，正文就是 prompt，改模板不用改代码。查找顺序：

1. 项目目录 `./.audio-insight/scenes/`、`./.audio-insight/lenses/`
2. 用户目录 `~/.config/audio-insight/scenes/`、`~/.config/audio-insight/lenses/`
3. skill 内置的 `scenes/`、`lenses/`

同一个 `id` 上层覆盖下层；新 `id` 就是新场景。复制一个内置模板改起来最快：

```markdown
---
id: standup
name: 站会
signals:
  - 每人轮流说昨天做了什么、今天做什么、有什么阻碍
full_transcript: false
lenses: [actions, brief]
---
你在整理一场站会……（写作要求和输出格式）
```

同样的两个目录里还可以放 `preferences.md`，用自然语言写偏好（输出语言、常用术语、读者是谁），Agent 每次都会读。

### 隐私

| 方式 | 音频去哪里 | 转录稿去哪里 |
|---|---|---|
| 导入已有文稿 | 不涉及音频 | 宿主 Agent 的模型 |
| 本地转录 | 留在本机 | 宿主 Agent 的模型 |
| 云端转录 | 上传到阿里云百炼临时存储，48 小时后自动删除 | 阿里云（识别结果）+ 宿主 Agent 的模型 |
| 判定模型（可选，和上面任一方式叠加） | 不涉及音频 | 头尾采样和被核对转述所引的段落发给 OpenRouter 和模型厂商（默认 TypeSafe） |

无论哪种方式，**转录稿都会进入宿主 Agent 的上下文**，也就是会发给你的 Agent 所用的模型服务（如 Anthropic、OpenAI）。敏感录音请先确认你的 Agent 和模型服务的数据政策。

所有产物都写在本地（默认在录音旁边），除上表列出的去向外，skill 不上传任何东西。配置只读环境变量、`~/.config/audio-insight/.env` 和 skill 目录下的 `.env`，不读其他工具的配置文件。

### 开发

```bash
python3 -m unittest discover -s skills/imxyz-audio-insight/tests   # 单元测试，只用标准库
./samples/make_samples.sh                                          # 重新合成样本录音（macOS）
```

暂不包括：逐行精修转录稿、热词表、详细纪要模板、更多本地引擎（mlx / whisper.cpp）、跨录音追踪、批量处理、不依赖 Agent 的命令行模式。

### 用到的模型和工具

- 本地转录：[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) + [SenseVoice](https://github.com/FunAudioLLM/SenseVoice)，语音检测用 [Silero VAD](https://github.com/snakers4/silero-vad)，说话人分离用 [pyannote segmentation](https://github.com/pyannote/pyannote-audio) 和 [3D-Speaker](https://github.com/modelscope/3D-Speaker) 声纹模型
- 云端转录：[阿里云百炼 Fun-ASR](https://help.aliyun.com/zh/model-studio/)
- 判定模型（可选）：通过 OpenRouter 调用 [TypeSafe Jev](https://openrouter.ai/docs/guides/features/decisions)
- 音频转换：[FFmpeg](https://ffmpeg.org/)

## License

MIT
