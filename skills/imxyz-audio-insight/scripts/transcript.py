"""转录稿的统一格式：各种来源 → transcript.json → 带定位标记的 transcript.md。

transcript.json：
{"segments": [{"i", "start", "end", "speaker", "text"}], "speakers": [{"id", "label"}], "engine", "lang"}
i 从 1 开始；start/end 为秒（文稿没有时间时为 null）；speaker 为 1 开始的整数或 null。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

MAX_SEGMENT_CHARS = 200
TRANSCRIPT_EXTS = {".txt", ".srt", ".vtt", ".json"}

# 识别模型在静音、片头音乐处常见的幻觉句，整段出现时删除
HALLUCINATIONS = [
    "字幕由Amara.org社区提供",
    "请不吝点赞订阅转发打赏支持明镜与点点栏目",
    "优优独播剧场——YoYo Television Series Exclusive",
    "Thanks for watching!",
    "Thank you for watching.",
]


# ---------- 时间与标记 ----------

def clock(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = max(0, int(seconds))
    h, m, s = total // 3600, total % 3600 // 60, total % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def marker(seg: dict) -> str:
    t = clock(seg.get("start"))
    return f"[S1-{seg['i']}|{t}]" if t else f"[S1-{seg['i']}]"


def parse_time(text: str) -> float:
    """解析 01:02:03,456 / 01:02:03.456 / 02:03 / 62.5 这几种写法，返回秒。"""
    text = text.strip().replace(",", ".")
    parts = text.split(":")
    seconds = 0.0
    for p in parts:
        seconds = seconds * 60 + float(p)
    return seconds


# ---------- 清理 ----------

REPEAT = re.compile(r"(.{2,30}?)\1{2,}")
NUMERIC = re.compile(r"[\d.,:%\s]+")


def clean_text(text: str) -> str:
    text = re.sub(r"<\|[^|>]*\|>", "", text)  # SenseVoice 的语言、情绪标签
    text = re.sub(r"<[^>]+>", "", text)  # 字幕里的样式标签
    text = re.sub(r"\s+", " ", text).strip()
    # 一句话里同一短语连续出现 3 次以上，只留一次（模型复读）。纯数字的重复是数值本身（1000000、13888888888），保留
    text = REPEAT.sub(lambda m: m.group(0) if NUMERIC.fullmatch(m.group(1)) else m.group(1), text)
    if _squash(text) in {_squash(h) for h in HALLUCINATIONS}:
        return ""
    return text


def _squash(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text).lower()


def drop_repeats(segments: list[dict]) -> list[dict]:
    """同一说话人连续 3 段以上内容相同，只保留第一段。"""
    out: list[dict] = []
    run: list[dict] = []
    for seg in segments + [None]:
        if seg and run and run[0]["speaker"] == seg["speaker"] and _squash(run[0]["text"]) == _squash(seg["text"]):
            run.append(seg)
            continue
        out.extend(run[:1] if len(run) >= 3 else run)
        run = [seg] if seg else []
    return out


def split_long(seg: dict) -> list[dict]:
    """超长段落按句号切开，时间按字数比例分配，方便精确引用。"""
    text = seg["text"]
    if len(text) <= MAX_SEGMENT_CHARS:
        return [seg]
    sentences = [s for s in re.split(r"(?<=[。！？!?；;])|(?<=[.])\s+", text) if s.strip()]
    pieces, cur = [], ""
    for s in sentences:
        if cur and len(cur) + len(s) > MAX_SEGMENT_CHARS:
            pieces.append(cur)
            cur = s
        else:
            cur += s if not cur or re.search(r"[\u4e00-\u9fff]$", cur) else " " + s.strip()
    if cur:
        pieces.append(cur)
    if len(pieces) == 1:
        return [seg]
    start, end = seg.get("start"), seg.get("end")
    total = sum(len(p) for p in pieces)
    out, pos = [], 0
    for p in pieces:
        part = dict(seg, text=p.strip())
        if start is not None and end is not None:
            part["start"] = round(start + (end - start) * pos / total, 2)
            part["end"] = round(start + (end - start) * (pos + len(p)) / total, 2)
        pos += len(p)
        out.append(part)
    return out


# ---------- 组装 ----------

def build(raw: list[dict], engine: str, lang: str | None = None) -> dict:
    """raw 里每段为 {start, end, speaker, text}，speaker 可以是任何原始标签（0、"SPEAKER_1"、人名）。"""
    ids: dict = {}
    labels: dict[int, str | None] = {}
    segments = []
    for r in raw:
        text = clean_text(str(r.get("text") or ""))
        if not text:
            continue
        spk = r.get("speaker")
        if spk is not None and spk != "":
            if spk not in ids:
                ids[spk] = len(ids) + 1
                labels[ids[spk]] = spk if isinstance(spk, str) and not re.fullmatch(r"(?i)(spk|speaker)?[\s_-]*\d+", spk) else None
            spk = ids[spk]
        else:
            spk = None
        seg = {"start": _num(r.get("start")), "end": _num(r.get("end")), "speaker": spk, "text": text}
        segments.extend(split_long(seg))
    segments = drop_repeats(segments)
    for n, seg in enumerate(segments, 1):
        seg["i"] = n
    segments = [{k: s[k] for k in ("i", "start", "end", "speaker", "text")} for s in segments]
    speakers = [{"id": i, "label": labels[i]} for i in sorted(labels)]
    return {"segments": segments, "speakers": speakers, "engine": engine, "lang": lang}


def _num(v):
    return None if v is None else round(float(v), 2)


def speaker_name(seg: dict, speakers: list[dict], names: dict | None = None) -> str:
    sid = seg.get("speaker")
    if sid is None:
        return ""
    if names and names.get(str(sid)):
        return names[str(sid)]
    label = next((s["label"] for s in speakers if s["id"] == sid), None)
    return label or f"说话人 {sid}"


def render_md(doc: dict, names: dict | None = None) -> str:
    lines = [
        "# 转录稿",
        f"<!-- engine: {doc['engine']} · segments: {len(doc['segments'])} · 定位标记 [S1-段号|时间]，引用时写 [[S1-段号]] -->",
    ]
    for seg in doc["segments"]:
        who = speaker_name(seg, doc["speakers"], names)
        lines.append(f"{marker(seg)} {who + '：' if who else ''}{seg['text']}")
    return "\n".join(lines) + "\n"


# ---------- 导入已有文稿 ----------

def load_file(path: Path) -> tuple[list[dict], str]:
    ext = path.suffix.lower()
    text = path.read_text(encoding="utf-8-sig")
    if ext == ".srt":
        return parse_srt(text), "import:srt"
    if ext == ".vtt":
        return parse_vtt(text), "import:vtt"
    if ext == ".json":
        return parse_json(json.loads(text)), "import:json"
    return parse_txt(text), "import:txt"


TIME_RANGE = re.compile(r"([\d:.,]+)\s*-->\s*([\d:.,]+)")


def parse_srt(text: str) -> list[dict]:
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = [ln for ln in block.strip().split("\n") if ln.strip()]
        idx = next((n for n, ln in enumerate(lines) if TIME_RANGE.search(ln)), None)
        if idx is None:
            continue
        m = TIME_RANGE.search(lines[idx])
        body = " ".join(lines[idx + 1:])
        speaker, body = _split_speaker(body)
        out.append({"start": parse_time(m.group(1)), "end": parse_time(m.group(2)), "speaker": speaker, "text": body})
    return _keep_consistent_speakers(out)


def parse_vtt(text: str) -> list[dict]:
    out = []
    voice_tags = "<v " in text or "<v." in text  # 有 <v 名字> 标签时以它为准，不再猜「名字：」前缀
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = [ln for ln in block.strip().split("\n") if ln.strip()]
        idx = next((n for n, ln in enumerate(lines) if TIME_RANGE.search(ln)), None)
        if idx is None:
            continue
        m = TIME_RANGE.search(lines[idx])
        body = " ".join(lines[idx + 1:])
        if voice_tags:
            v = re.match(r"<v(?:\.[^ >]*)?\s+([^>]+)>", body)
            speaker = v.group(1).strip() if v else None
        else:
            speaker, body = _split_speaker(body)
        out.append({"start": parse_time(m.group(1)), "end": parse_time(m.group(2)), "speaker": speaker, "text": body})
    # 自动字幕常把上一条重复带进下一条
    deduped = []
    for seg in out:
        if deduped and clean_text(deduped[-1]["text"]) == clean_text(seg["text"]):
            deduped[-1]["end"] = seg["end"]
            continue
        deduped.append(seg)
    return deduped if voice_tags else _keep_consistent_speakers(deduped)


LINE_TIME = re.compile(r"^\s*[\[(]?((?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d+)?)[\])]?\s*")


def parse_txt(text: str) -> list[dict]:
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        start = None
        m = LINE_TIME.match(line)
        if m:
            start, line = parse_time(m.group(1)), line[m.end():]
        speaker, body = _split_speaker(line)
        out.append({"start": start, "end": None, "speaker": speaker, "text": body})
    # 只有时间起点时，用下一段的起点做终点
    for a, b in zip(out, out[1:]):
        if a["start"] is not None and b["start"] is not None:
            a["end"] = b["start"]
    return _keep_consistent_speakers(out)


def parse_json(data) -> list[dict]:
    if isinstance(data, dict) and isinstance(data.get("segments"), list):
        segs = data["segments"]  # 本工具的 transcript.json，或 Whisper 的输出
    elif isinstance(data, dict) and data.get("transcripts"):
        segs = [
            {"start": s.get("begin_time", 0) / 1000, "end": s.get("end_time", 0) / 1000,
             "speaker": s.get("speaker_id"), "text": s.get("text")}
            for s in data["transcripts"][0].get("sentences", [])
        ]  # DashScope 录音文件识别的结果
    elif isinstance(data, list):
        segs = data
    else:
        raise ValueError("无法识别的 JSON 文稿格式：需要 segments 数组、DashScope 结果或段落数组")
    out = []
    for s in segs:
        out.append({
            "start": s.get("start"), "end": s.get("end"),
            "speaker": s.get("speaker", s.get("speaker_id")),
            "text": s.get("text", ""),
        })
    return out


SPEAKER_PREFIX = re.compile(r"^\s*([^\s:：][^:：]{0,15}?)\s*[:：]\s*(.+)$")


def _split_speaker(line: str) -> tuple[str | None, str]:
    m = SPEAKER_PREFIX.match(line)
    if not m:
        return None, line.strip()
    return m.group(1).strip(), m.group(2).strip()


def _keep_consistent_speakers(segs: list[dict]) -> list[dict]:
    """「XX：」前缀可能只是正文里的冒号。同一前缀至少出现两次、且不超过 10 种时才当成说话人。"""
    counts: dict[str, int] = {}
    for s in segs:
        if s["speaker"]:
            counts[s["speaker"]] = counts.get(s["speaker"], 0) + 1
    valid = {k for k, v in counts.items() if v >= 2}
    if len(valid) > 10:
        valid = set()
    for s in segs:
        if s["speaker"] and s["speaker"] not in valid:
            s["text"] = f"{s['speaker']}：{s['text']}"
            s["speaker"] = None
    return segs
