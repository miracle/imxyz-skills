#!/usr/bin/env python3
"""audio-insight 的确定性步骤：转码、转录、核对、汇总。语言相关的工作由宿主 Agent 完成。

  ai.py ingest <音频>               转成 16kHz 单声道 wav，按文件哈希缓存
  ai.py transcribe <音频或产物目录>   转录，输出 transcript.json / transcript.md
                                    产物默认在录音旁的 <录音名>.insight/，--output-dir 指定别的目录
  ai.py sample <产物目录>            给场景判断用的头尾采样
  ai.py stats <产物目录>             按说话人统计发言占比、提问、口头禅
  ai.py verify <产物目录>            核对引用，写 verify.json
  ai.py report <产物目录>            汇总成 report.md
  ai.py status [产物目录]            当前能用哪些转录和判定方式；给目录时再加各步骤完成情况
  ai.py config set <名称> [值]       写入 ~/.config/audio-insight/.env 并验证 key
  ai.py templates                   列出可用的场景和视角（含覆盖关系）
  ai.py setup-local                 下载本地转录模型（约 280MB，只需一次）
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge as jd  # noqa: E402
import transcript as tr  # noqa: E402
import verify as vf  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent
USER_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "audio-insight"
MODELS_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "audio-insight" / "models"
SAMPLE_HEAD, SAMPLE_TAIL = 6000, 2000
READ_BATCH_CHARS = 15000
LONG_TRANSCRIPT_CHARS = 60000
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
LOCAL_MODELS = {
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17": f"{RELEASES}/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2",
    "sherpa-onnx-pyannote-segmentation-3-0": f"{RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx": f"{RELEASES}/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
    "silero_vad.onnx": f"{RELEASES}/asr-models/silero_vad.onnx",
}
FILLERS = ["就是", "然后", "那个", "这个", "其实", "对吧", "反正", "基本上", "怎么说呢", "你知道", "嗯", "呃", "啊",
           "like", "you know", "basically", "actually", "um", "uh"]


def fail(msg: str, code: int = 1):
    print(f"错误：{msg}", file=sys.stderr)
    sys.exit(code)


def emit(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ---------- 配置 ----------

def config(name: str) -> str | None:
    """环境变量 > ~/.config/audio-insight/.env > skill 目录下的 .env。不读其他工具的配置。"""
    if os.environ.get(name):
        return os.environ[name]
    for f in (USER_DIR / ".env", SKILL_DIR / ".env"):
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                k, _, v = line.partition("=")
                if k.strip() == name and v.strip():
                    return v.strip().strip("\"'")
    return None


CONFIG_NAMES = ["DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL", "OPENROUTER_API_KEY", "AUDIO_INSIGHT_JUDGE_MODEL"]


def judge_call():
    """配置了 OPENROUTER_API_KEY 时返回 call(state, questions) -> answers，否则 None。"""
    key = config("OPENROUTER_API_KEY")
    if not key:
        return None
    model = config("AUDIO_INSIGHT_JUDGE_MODEL") or jd.DEFAULT_MODEL
    return lambda state, questions: jd.decide(key, model, state, questions)


def capabilities() -> dict:
    local = local_ready()
    dashscope = bool(config("DASHSCOPE_API_KEY"))
    openrouter = bool(config("OPENROUTER_API_KEY"))
    steps = []
    if local and not dashscope:
        steps.append("还不能转录音频（已有文稿可以直接导入）：运行 `ai.py setup-local` 下载本地模型（约 280MB，之后离线可用），"
                     "或 `ai.py config set DASHSCOPE_API_KEY` 用云端转录")
    elif local:
        steps.append("可选：运行 `ai.py setup-local` 下载本地模型，之后音频不用上传")
    if not dashscope:
        steps.append("可选：`ai.py config set DASHSCOPE_API_KEY`（阿里云百炼），云端转录更快更准，约 0.79 元/小时")
    if not openrouter:
        steps.append("可选：`ai.py config set OPENROUTER_API_KEY`，用判定模型给场景打置信度、核对转述有没有原文支撑，"
                     "每段录音不到 1 分钱")
    return {
        "transcribe": {"import": True, "local": local is None, "dashscope": dashscope,
                       "default": "local" if local is None else "dashscope" if dashscope else "import"},
        "judge": (config("AUDIO_INSIGHT_JUDGE_MODEL") or jd.DEFAULT_MODEL) if openrouter else None,
        "next_steps": steps,
    }


def cmd_config(a):
    if a.name not in CONFIG_NAMES:
        fail(f"不认识的配置项 {a.name}，可用：{', '.join(CONFIG_NAMES)}")
    value = a.value
    if value is None:
        value = getpass.getpass(f"{a.name}: ") if sys.stdin.isatty() else sys.stdin.readline()
    value = value.strip()
    if not value:
        fail("值为空，没有写入")
    USER_DIR.mkdir(parents=True, exist_ok=True)
    env = USER_DIR / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    lines = [ln for ln in lines if ln.partition("=")[0].strip() != a.name] + [f"{a.name}={value}"]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    env.chmod(0o600)
    info = {"saved": str(env), "name": a.name}
    if os.environ.get(a.name) and os.environ[a.name] != value:
        info["warning"] = f"环境变量里已有不同的 {a.name}，它优先于文件里的值"
    try:
        if a.name == "OPENROUTER_API_KEY":
            model = config("AUDIO_INSIGHT_JUDGE_MODEL") or jd.DEFAULT_MODEL
            jd.decide(value, model, "ping", {"ok": {"type": "noul", "instructions": "这是一条连通性测试。",
                                                    "criteria": {"true": "是", "false": "否"}}})
            info["check"] = f"ok，判定模型 {model} 可用"
        elif a.name == "DASHSCOPE_API_KEY":
            import dashscope_asr
            base = (config("DASHSCOPE_BASE_URL") or "https://dashscope.aliyuncs.com").rstrip("/")
            dashscope_asr._call(f"{base}/api/v1/uploads?action=getPolicy&model={dashscope_asr.MODEL}", value)
            info["check"] = "ok，DashScope 可用"
    except RuntimeError as e:
        emit({**info, "check": f"失败：{e}"})
        sys.exit(1)
    emit(info)


# ---------- ingest ----------

def out_dir_for(src: Path, root: Path | None = None) -> Path:
    return (root or src.parent) / f"{src.stem}.insight"


def resolve_dir(arg: str) -> Path:
    p = Path(arg).expanduser().resolve()
    if p.is_dir():
        return p
    d = out_dir_for(p)
    if not d.exists():
        fail(f"找不到产物目录 {d}，先运行 ingest / transcribe")
    return d


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        fail(f"ffprobe 读不了这个文件：{r.stderr.strip()[-300:]}")
    return json.loads(r.stdout).get("format", {})


def ingest(src: Path, root: Path | None = None) -> Path:
    if not src.is_file():
        fail(f"文件不存在：{src}")
    out = out_dir_for(src, root)
    out.mkdir(parents=True, exist_ok=True)
    digest = sha256(src)
    old = read_json(out / "source.json") if (out / "source.json").exists() else {}
    is_text = src.suffix.lower() in tr.TRANSCRIPT_EXTS
    if old.get("sha256") == digest and (is_text or (out / "audio.wav").exists()):
        return out

    source = {"file": src.name, "path": str(src), "sha256": digest, "kind": "transcript" if is_text else "audio"}
    mtime = datetime.fromtimestamp(src.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    if is_text:
        source["recorded_at"] = mtime
    else:
        for tool in ("ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                fail(f"需要 {tool}：macOS 用 `brew install ffmpeg`，Linux 用系统包管理器安装")
        fmt = probe(src)
        created = (fmt.get("tags") or {}).get("creation_time")
        source["duration"] = round(float(fmt.get("duration", 0)), 2)
        source["recorded_at"] = created or mtime
        source["recorded_at_source"] = "文件元数据" if created else "文件修改时间"
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
                            "-c:a", "pcm_s16le", str(out / "audio.wav")], capture_output=True, text=True)
        if r.returncode != 0:
            fail(f"转码失败：{r.stderr.strip()[-300:]}")
    write_json(out / "source.json", source)
    for stale in ("transcript.json", "transcript.md"):
        (out / stale).unlink(missing_ok=True)
    return out


def output_root(a) -> Path | None:
    return Path(a.output_dir).expanduser().resolve() if a.output_dir else None


def cmd_ingest(a):
    out = ingest(Path(a.src).expanduser().resolve(), output_root(a))
    emit({"dir": str(out), **read_json(out / "source.json")})


# ---------- transcribe ----------

def local_ready() -> str | None:
    """本地引擎可用时返回 None，否则返回原因。"""
    missing = [m for m in LOCAL_MODELS if not (MODELS_DIR / m).exists()]
    if missing:
        return f"本地模型未下载（{len(missing)} 个），运行 `ai.py setup-local`"
    if not shutil.which("uv"):
        try:
            import sherpa_onnx  # noqa: F401
        except ImportError:
            return "缺少 sherpa-onnx：安装 uv（推荐），或 `pip install sherpa-onnx numpy`"
    return None


def source_path(out: Path, source: dict) -> Path:
    """录音本身的位置；旧的 source.json 没记 path 时，录音在产物目录旁边。"""
    return Path(source["path"]) if source.get("path") else out.parent / source["file"]


def sibling_transcript(out: Path, source: dict) -> Path | None:
    src = source_path(out, source)
    for ext in (".srt", ".vtt", ".txt"):
        p = src.with_suffix(ext)
        if p.exists():
            return p
    return None


def pick_engine(want: str, out: Path, source: dict) -> tuple[str, Path | None]:
    if source["kind"] == "transcript":
        return "import", source_path(out, source)
    if want in ("auto", "import"):
        side = sibling_transcript(out, source)
        if side:
            return "import", side
        if want == "import":
            fail("没有找到同名的 .srt / .vtt / .txt 文稿")
    if want in ("auto", "local"):
        problem = local_ready()
        if not problem:
            return "local", None
        if want == "local":
            fail(problem)
    if want in ("auto", "dashscope"):
        if config("DASHSCOPE_API_KEY"):
            return "dashscope", None
        if want == "dashscope":
            fail("没有配置 DASHSCOPE_API_KEY，写到 ~/.config/audio-insight/.env")
    fail("没有可用的转录方式：\n"
         f"  - 本地：{local_ready()}\n"
         "  - 云端：在 ~/.config/audio-insight/.env 写入 DASHSCOPE_API_KEY=sk-...\n"
         "  - 或者把已有文稿（.srt/.vtt/.txt）放在录音旁边、与录音同名")


def run_local(out: Path, speakers: int | None, lang: str | None) -> list[dict]:
    script = Path(__file__).resolve().parent / "sherpa_asr.py"
    raw = out / "asr_raw.json"
    args = [str(out / "audio.wav"), str(MODELS_DIR), str(raw)]
    if speakers:
        args += ["--speakers", str(speakers)]
    if lang:
        args += ["--lang", lang]
    cmd = ["uv", "run", "--offline", "--quiet", "--script", str(script), *args] if shutil.which("uv") \
        else [sys.executable, str(script), *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        fail(f"本地转录失败：{(r.stderr or r.stdout).strip()[-800:]}")
    return read_json(raw)["segments"]


def pending_task(out: Path, source: dict) -> str | None:
    """已提交、还没取回结果的云端任务号（同一段音频）。"""
    f = out / "asr_task.json"
    task = read_json(f) if f.exists() else {}
    return task.get("task_id") if task.get("sha256") == source["sha256"] else None


def run_dashscope(out: Path, source: dict, speakers: int | None, lang: str | None) -> list[dict]:
    import dashscope_asr as ds
    base = (config("DASHSCOPE_BASE_URL") or "https://dashscope.aliyuncs.com").rstrip("/")
    key = config("DASHSCOPE_API_KEY")
    task_file = out / "asr_task.json"
    try:
        # 之前提交过、被中断的任务接着查，不重新上传，也不重复计费
        task_id = pending_task(out, source)
        if not task_id:
            with tempfile.TemporaryDirectory() as tmp:
                # 上传压缩后的音频，1 小时约 20MB，比 wav 小一个数量级
                up = Path(tmp) / "audio.mp3"
                r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(out / "audio.wav"), "-c:a", "libmp3lame",
                                    "-b:a", "48k", str(up)], capture_output=True, text=True)
                if r.returncode != 0:
                    fail(f"转码失败：{r.stderr.strip()[-300:]}")
                task_id = ds.submit(up, key, base, speakers, lang)
            write_json(task_file, {"task_id": task_id, "sha256": source["sha256"]})
        print(f"已提交云端识别，任务号 {task_id}；中断后重跑同一命令会接着查这个任务", file=sys.stderr, flush=True)
        result = ds.wait(task_id, key, base)
    except ds.TaskFailed as e:
        task_file.unlink(missing_ok=True)
        fail(str(e))
    except ds.AsrError as e:
        fail(f"{e}。重跑同一命令即可" + ("接着查询已提交的任务，不会重复计费" if task_file.exists() else ""))
    task_file.unlink(missing_ok=True)
    write_json(out / "asr_raw.json", result)
    return tr.parse_json(result)


def estimate(source: dict) -> dict:
    import dashscope_asr as ds
    hours = source.get("duration", 0) / 3600
    return {
        "engine": "dashscope",
        "audio_goes_to": "阿里云百炼（DashScope）临时存储，48 小时后自动删除",
        "duration_min": round(hours * 60, 1),
        "cost_cny": round(hours * ds.PRICE_PER_HOUR_CNY, 2),
        "eta": "通常 1–3 分钟（含上传）",
    }


def cmd_transcribe(a):
    src = Path(a.src).expanduser().resolve()
    out = src if src.is_dir() else ingest(src, output_root(a))
    source = read_json(out / "source.json")
    tj = out / "transcript.json"
    # 先查缓存：已经转录过的，不需要任何转录引擎可用
    if tj.exists() and not a.force:
        doc = read_json(tj)
        if doc.get("source_sha256") == source["sha256"] and a.engine in ("auto", doc["engine"].split(":")[0]):
            return emit(summary_of(out, doc, cached=True))
    engine, text_file = pick_engine(a.engine, out, source)

    # 已经提交过的云端任务不再确认：费用在提交时就产生了
    if engine == "dashscope" and not a.yes and not pending_task(out, source):
        emit({"needs_confirmation": True, **estimate(source),
              "next": "把以上时长和费用告诉用户，然后加 --yes 重新运行"})
        sys.exit(2)

    if engine == "import":
        raw, label = tr.load_file(text_file)
    elif engine == "local":
        raw, label = run_local(out, a.speakers, a.lang), "local:sherpa-onnx-sensevoice"
    else:
        raw, label = run_dashscope(out, source, a.speakers, a.lang), "dashscope:fun-asr"
    doc = tr.build(raw, label, a.lang)
    if not doc["segments"]:
        fail("转录结果为空：录音里可能没有人声")
    doc["source_sha256"] = source["sha256"]
    write_json(tj, doc)
    (out / "transcript.md").write_text(tr.render_md(doc), encoding="utf-8")
    emit({**summary_of(out, doc), **move_stale(out)})


DOWNSTREAM = ["meta.json", "speakers.json", "scene_judge.json", "points.md", "summary.md", "insights",
              "actions.json", "stats.json", "verify.json", "report.md"]


def move_stale(out: Path) -> dict:
    """转录稿变了，之前的段号全部失效：把基于旧转录稿写的产物移到 stale/<时间>/，返回位置。"""
    old = [n for n in DOWNSTREAM if (out / n).exists()]
    if not old:
        return {}
    stale = out / "stale" / datetime.now().strftime("%Y%m%d-%H%M%S")
    stale.mkdir(parents=True, exist_ok=True)
    for n in old:
        shutil.move(str(out / n), str(stale / n))
    return {"stale": str(stale), "note": "转录稿已更新，旧的总结和洞察已移到 stale/，需要重写"}


def read_batches(md: Path) -> list[list[int]]:
    """把 transcript.md 按约 1.5 万字切成行号区间，Agent 分批读完全文。"""
    batches, start, size = [], 1, 0
    lines = md.read_text(encoding="utf-8").split("\n")
    for n, line in enumerate(lines, 1):
        size += len(line)
        if size >= READ_BATCH_CHARS:
            batches.append([start, n])
            start, size = n + 1, 0
    if start <= len(lines):
        batches.append([start, len(lines)])
    return batches


def summary_of(out: Path, doc: dict, cached: bool = False) -> dict:
    chars = sum(len(s["text"]) for s in doc["segments"])
    return {
        "dir": str(out),
        "engine": doc["engine"] + ("（缓存）" if cached else ""),
        "segments": len(doc["segments"]),
        "speakers": len(doc["speakers"]),
        "chars": chars,
        "long_transcript": chars > LONG_TRANSCRIPT_CHARS,
        "transcript_md": str(out / "transcript.md"),
        "read_batches": read_batches(out / "transcript.md"),
    }


# ---------- sample / stats ----------

def cmd_sample(a):
    out = resolve_dir(a.dir)
    lines = (out / "transcript.md").read_text(encoding="utf-8").split("\n")[2:]
    text = "\n".join(lines)
    if len(text) > SAMPLE_HEAD + SAMPLE_TAIL:
        text = f"{text[:SAMPLE_HEAD]}\n\n[中间省略 {len(text) - SAMPLE_HEAD - SAMPLE_TAIL} 字]\n\n{text[-SAMPLE_TAIL:]}"
    print(text)
    call = judge_call()
    if call:
        try:
            result = {**jd.scene(call, text, load_templates("scenes")),
                      "model": config("AUDIO_INSIGHT_JUDGE_MODEL") or jd.DEFAULT_MODEL}
            write_json(out / "scene_judge.json", result)
            print(f"\n[判定模型：{result['scene']}，置信度 {result['confidence']}，已写入 scene_judge.json]")
        except RuntimeError as e:
            print(f"\n[判定模型不可用：{e}。请你自己判断场景]")


def stats(doc: dict) -> dict:
    per: dict = {}
    for s in doc["segments"]:
        name = tr.speaker_name(s, doc["speakers"]) or "未标注"
        p = per.setdefault(name, {"segments": 0, "chars": 0, "seconds": 0.0, "questions": 0, "fillers": {}})
        p["segments"] += 1
        p["chars"] += len(s["text"])
        if s["start"] is not None and s["end"] is not None:
            p["seconds"] += s["end"] - s["start"]
        p["questions"] += len(re.findall(r"[？?]", s["text"]))
        low = s["text"].lower()
        for f in FILLERS:
            n = len(re.findall(rf"\b{f}\b", low)) if f.isascii() else low.count(f)
            if n:
                p["fillers"][f] = p["fillers"].get(f, 0) + n
    total = sum(p["chars"] for p in per.values()) or 1
    for p in per.values():
        p["share"] = round(p["chars"] / total, 3)
        p["seconds"] = round(p["seconds"], 1)
        p["fillers"] = dict(sorted(p["fillers"].items(), key=lambda kv: -kv[1])[:8])
    return {"by_speaker": per, "note": "share 按字数计；questions 为问号个数；fillers 为常见口头禅出现次数"}


def cmd_stats(a):
    out = resolve_dir(a.dir)
    result = stats(read_json(out / "transcript.json"))
    write_json(out / "stats.json", result)
    emit(result)


# ---------- templates ----------

def template_dirs(kind: str) -> list[tuple[str, Path]]:
    return [("project", Path.cwd() / ".audio-insight" / kind), ("user", USER_DIR / kind), ("builtin", SKILL_DIR / kind)]


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """只支持模板用到的 YAML 子集：key: value、[a, b] 行内列表、- 开头的块列表、true/false。"""
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return {}, text
    meta: dict = {}
    key = None
    for line in m.group(1).split("\n"):
        if re.match(r"\s+-\s", line) and key:
            meta.setdefault(key, []).append(_scalar(line.split("-", 1)[1]))
            continue
        k, sep, v = line.partition(":")
        if not sep or line.startswith(" "):
            continue
        key, v = k.strip(), v.strip()
        if v.startswith("[") and v.endswith("]"):
            meta[key] = [_scalar(x) for x in v[1:-1].split(",") if x.strip()]
        elif v:
            meta[key] = _scalar(v)
    return meta, m.group(2)


def _scalar(v: str):
    v = v.strip().strip("\"'")
    return {"true": True, "false": False}.get(v.lower(), v)


def load_templates(kind: str) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for layer, d in reversed(template_dirs(kind)):
        for f in sorted(d.glob("*.md")) if d.is_dir() else []:
            meta, _ = parse_frontmatter(f.read_text(encoding="utf-8"))
            tid = meta.get("id") or f.stem
            overrides = found.get(tid, {}).get("layer")
            found[tid] = {**meta, "id": tid, "layer": layer, "path": str(f), **({"overrides": overrides} if overrides else {})}
    return found


def cmd_templates(a):
    prefs = [str(p) for p in (Path.cwd() / ".audio-insight" / "preferences.md", USER_DIR / "preferences.md") if p.exists()]
    emit({"scenes": list(load_templates("scenes").values()), "lenses": list(load_templates("lenses").values()),
          "preferences": prefs})


# ---------- verify / report / status ----------

def cmd_verify(a):
    out = resolve_dir(a.dir)
    call = judge_call()
    support = (lambda claims, segs: jd.supported(call, claims, segs)) if call else None
    result = vf.run(out, set(load_templates("scenes")), support)
    write_json(out / "verify.json", result)
    emit({k: result[k] for k in ("ok", "stats", "failed", "issues", "judge_error") if k in result})
    sys.exit(0 if result["ok"] else 1)


def cmd_report(a):
    out = resolve_dir(a.dir)
    source = read_json(out / "source.json")
    doc = read_json(out / "transcript.json")
    meta = read_json(out / "meta.json") if (out / "meta.json").exists() else {}
    names = speaker_names(out)
    scenes = load_templates("scenes")
    lines = [f"# {meta.get('title') or source['file']}", ""]
    scene = scenes.get(meta.get("scene"), {}).get("name", meta.get("scene", "未判断"))
    conf = meta.get("confidence")
    lines += [
        "| 项目 | 内容 |", "|---|---|",
        f"| 文件 | {source['file']} |",
        f"| 时长 | {tr.clock(source.get('duration')) or '—'} |",
        f"| 录音时间 | {source.get('recorded_at', '—')} |",
        f"| 场景 | {scene}{f'（置信度 {conf:.2f}）' if isinstance(conf, (int, float)) else ''} |",
        f"| 说话人 | {'、'.join(names.values()) or '、'.join(tr.speaker_name({'speaker': s['id']}, doc['speakers']) for s in doc['speakers']) or '—'} |",
        f"| 转录 | {doc['engine']}，{len(doc['segments'])} 段 |",
    ]
    if meta.get("tags"):
        lines.append(f"| 标签 | {'、'.join(meta['tags'])} |")
    if (out / "verify.json").exists():
        v = read_json(out / "verify.json")
        s = v["stats"]
        lines.append(f"| 引用核对 | {'全部通过' if v['ok'] else '有未通过项'}：{s['refs']} 处引用，"
                     f"{s['quotes_ok']} 处原话核对一致，"
                     + (f"{s['paraphrases_supported']} 处转述经判定模型确认有原文支撑，" if s.get("paraphrases_supported") else "")
                     + f"{s['failed']} 处失败 |")
    else:
        lines.append("| 引用核对 | 未运行 |")
    lines.append("")
    if (out / "summary.md").exists():
        lines += ["## 总结", "", _demote((out / "summary.md").read_text(encoding="utf-8")), ""]
    insights = sorted((out / "insights").glob("*.md")) if (out / "insights").is_dir() else []
    for f in insights:
        lens = load_templates("lenses").get(f.stem, {}).get("name", f.stem)
        lines += [f"## {lens}", "", _demote(f.read_text(encoding="utf-8")), ""]
    lines += ["---", "", "引用标记 [[S1-42]] 对应 transcript.md 里的第 42 段，可按时间回听原录音。", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    emit({"report": str(out / "report.md")})


def speaker_names(out: Path) -> dict:
    sp = read_json(out / "speakers.json") if (out / "speakers.json").exists() else {}
    return {k: (v.get("name") if isinstance(v, dict) else v) for k, v in sp.items()}


def _demote(md: str) -> str:
    """嵌入报告时，把各文件里的标题降一级；去掉文件自己的一级标题。"""
    md = re.sub(r"\A# .*\n+", "", md.strip() + "\n")
    return re.sub(r"^(#{1,4}) ", lambda m: "#" * min(6, len(m.group(1)) + 1) + " ", md, flags=re.M).strip()


def cmd_status(a):
    if not a.dir:
        emit(capabilities())
        return
    out = resolve_dir(a.dir)
    steps = {
        "ingest": (out / "source.json").exists(),
        "transcribe": (out / "transcript.json").exists(),
        "classify": (out / "meta.json").exists(),
        "summarize": (out / "summary.md").exists(),
        "insight": sorted(p.stem for p in (out / "insights").glob("*.md")) if (out / "insights").is_dir() else [],
        "verify": read_json(out / "verify.json")["ok"] if (out / "verify.json").exists() else None,
        "report": (out / "report.md").exists(),
    }
    info = {"dir": str(out), "steps": steps, "capabilities": capabilities()}
    if steps["transcribe"]:
        info.update({k: v for k, v in summary_of(out, read_json(out / "transcript.json")).items() if k != "dir"})
    emit(info)


# ---------- setup-local ----------

def cmd_setup_local(a):
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name, url in LOCAL_MODELS.items():
        if (MODELS_DIR / name).exists():
            print(f"已存在 {name}", file=sys.stderr)
            continue
        print(f"下载 {url}", file=sys.stderr)
        tmp = MODELS_DIR / (Path(url).name + ".part")
        urllib.request.urlretrieve(url, tmp)
        if url.endswith(".tar.bz2"):
            with tarfile.open(tmp) as t:
                t.extractall(MODELS_DIR, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(MODELS_DIR)
            tmp.unlink()
        else:
            tmp.rename(MODELS_DIR / name)
    if shutil.which("uv"):
        # 预装依赖，之后转录用 --offline 运行，不再联网
        script = Path(__file__).resolve().parent / "sherpa_asr.py"
        subprocess.run(["uv", "run", "--quiet", "--script", str(script), "--help"], check=True, capture_output=True)
    problem = local_ready()
    emit({"models": str(MODELS_DIR), "ready": problem is None, **({"problem": problem} if problem else {})})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    out_help = "产物写到 <目录>/<录音名>.insight/；默认在录音旁边"
    p = sub.add_parser("ingest"); p.add_argument("src"); p.add_argument("--output-dir", help=out_help)
    p.set_defaults(fn=cmd_ingest)
    p = sub.add_parser("transcribe")
    p.add_argument("src")
    p.add_argument("--output-dir", help=out_help)
    p.add_argument("--engine", default="auto", choices=["auto", "import", "local", "dashscope"])
    p.add_argument("--speakers", type=int, help="已知说话人数；1 表示单人录音，关闭说话人分离")
    p.add_argument("--lang", help="语言提示，如 zh、en；默认自动识别")
    p.add_argument("--yes", action="store_true", help="已告知用户云端费用，确认上传")
    p.add_argument("--force", action="store_true", help="忽略缓存重新转录")
    p.set_defaults(fn=cmd_transcribe)
    for name, fn in (("sample", cmd_sample), ("stats", cmd_stats), ("verify", cmd_verify), ("report", cmd_report)):
        p = sub.add_parser(name); p.add_argument("dir"); p.set_defaults(fn=fn)
    p = sub.add_parser("status"); p.add_argument("dir", nargs="?"); p.set_defaults(fn=cmd_status)
    p = sub.add_parser("config")
    p.add_argument("action", choices=["set"])
    p.add_argument("name")
    p.add_argument("value", nargs="?", help="省略时从终端隐藏输入或标准输入读取")
    p.set_defaults(fn=cmd_config)
    sub.add_parser("templates").set_defaults(fn=cmd_templates)
    sub.add_parser("setup-local").set_defaults(fn=cmd_setup_local)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
