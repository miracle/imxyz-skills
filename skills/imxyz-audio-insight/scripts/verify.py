"""核对 Agent 写出的产物：每个 [[S1-42]] 段号存在，紧挨着的引文是原文的连续子串。

引用写法：“原话”[[S1-42]]，跨段时把标记连写 “……”[[S1-42]][[S1-43]]。
标记前没有引号时是转述：默认只核对段号存在；配置了判定模型时，再判断所引原文是否支撑这句转述。
比较前去掉空白和标点、统一大小写，因为 Agent 常会改动标点。
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

REF_GROUP = re.compile(r"(?:\[\[S\d+-\d+\]\])+")
REF_ONE = re.compile(r"\[\[S(\d+)-(\d+)\]\]")
QUOTE_BEFORE = re.compile(r"(?:“([^“”]*)”|「([^「」]*)」|\"([^\"]*)\")\s*$")
# 原始编号泄漏：Speaker 0、SPEAKER_01、spk1、说话人0。我们的编号从 1 开始，英文输出写 Speaker 1 是正常的
RAW_SPEAKER = re.compile(r"(?i)\bspeaker[\s-]*0\d*\b|\bspeaker_\d+\b|\bspk[\s_-]*\d+\b|说话人\s*0(?!\d)")
LIST_PREFIX = re.compile(r"^\s*(?:[-*+>#]+\s*|\d+(?:[.)]\s+|、))?(?:\[[ xX]\]\s*)?")
EDGE_PUNCT = " \t：:，,；;、。.（(）)"
SUPPORT_MIN = 0.5  # 判定模型给出的支撑概率低于这个值，转述判为不通过
CLOCK = re.compile(r"\d{1,2}\s*[:：点]|[一二两三四五六七八九十]+\s*点|\d{1,2}\s*(?:am|pm)\b", re.I)


def norm(text: str) -> str:
    return "".join(c for c in text.lower() if unicodedata.category(c)[0] not in "PZC")


def check_markdown(text: str, segs: dict[int, str], file: str) -> list[dict]:
    results = []
    for line_no, line in enumerate(text.split("\n"), 1):
        prev = 0
        for m in REF_GROUP.finditer(line):
            pairs = REF_ONE.findall(m.group(0))
            refs = sorted({int(n) for _, n in pairs})
            item = {"file": file, "line": line_no, "ref": m.group(0)}
            missing = [n for s, n in pairs if s != "1" or int(n) not in segs]
            q = QUOTE_BEFORE.search(line[: m.start()])
            quote = next((g for g in q.groups() if g is not None), None) if q else None
            if quote is not None:
                item["quote"] = quote
            if missing:
                item.update(status="bad_ref", reason="段号不存在")
            elif quote is None:
                item.update(status="ref_only", refs=refs, claim=_claim(line[prev:m.start()]))
            else:
                item.update(_match(quote, refs, segs))
            results.append(item)
            prev = m.end()
    return results


def _claim(text: str) -> str:
    """标记前面、上一个标记之后的那句话：去掉表格分隔、列表符号和首尾标点。"""
    return LIST_PREFIX.sub("", text.split("|")[-1]).strip(EDGE_PUNCT)


def judge_paraphrases(checks: list[dict], segs: dict[int, str], support) -> None:
    """support(claims, segs) -> 每条的支撑概率（拒答为 None）。就地改写 checks。"""
    todo = [c for c in checks if c["status"] == "ref_only" and norm(c.get("claim", ""))]
    probs = support([{"claim": c["claim"], "refs": c["refs"]} for c in todo], segs)
    for c, p in zip(todo, probs):
        if not isinstance(p, (int, float)):
            continue
        c["support"] = round(p, 2)
        if p >= SUPPORT_MIN:
            c["status"] = "supported"
        else:
            c.update(status="unsupported", reason=f"判定模型认为所引原文不支撑这句转述（概率 {p:.2f}）；"
                                                   "对照原文改写、换成真正支撑它的段号，或删掉这句")


def _match(quote: str, refs: list[int], segs: dict[int, str]) -> dict:
    if "…" in quote or "..." in quote:
        return {"status": "quote_mismatch", "reason": "引文里有省略号，不是连续原文；拆成两段分别引用"}
    target = norm(quote)
    if not target:
        return {"status": "quote_mismatch", "reason": "引文为空"}
    # 跨段引文：被引段落按顺序拼接；允许引用相邻的段落
    span = "".join(norm(segs[n]) for n in range(refs[0], refs[-1] + 1) if n in segs)
    if target in span:
        return {"status": "ok"}
    found = [n for n in segs if target in norm(segs[n])]
    hint = f"；原文在 S1-{found[0]}" if found else "；全文都找不到这句原话"
    return {"status": "quote_mismatch", "reason": "引文不在所引段落里" + hint}


def check_actions(data: dict, segs: dict[int, str], reference: str | None) -> list[dict]:
    results = []
    for n, item in enumerate(data.get("items", []), 1):
        r = {"file": "actions.json", "item": n, "ref": item.get("ref")}
        refs = item.get("ref") or []
        refs = [refs] if isinstance(refs, str) else refs
        nums = sorted(int(m.group(2)) for x in refs for m in [re.fullmatch(r"S(\d+)-(\d+)", str(x).strip())] if m)
        evidence = item.get("evidence") or ""
        raw_time = item.get("raw_time")
        problems = []
        if not nums or len(nums) != len(refs) or any(x not in segs for x in nums):
            problems.append("ref 段号不存在或格式不对（应为 S1-42）")
        else:
            m = _match(evidence, nums, segs)
            if m["status"] != "ok":
                problems.append("evidence " + m["reason"])
            span = "".join(norm(segs[x]) for x in range(nums[0], nums[-1] + 1) if x in segs)
            if raw_time and norm(raw_time) not in span:
                problems.append("raw_time 不是原话里的时间表述")
        if item.get("date") and not raw_time:
            problems.append("没有原始时间表述却填了 date")
        if item.get("time") and not (raw_time and CLOCK.search(raw_time)):
            problems.append("原话没有具体钟点，不能填 time")
        if item.get("date") and reference and str(item["date"]) < reference[:10]:
            problems.append("date 早于录音日期")
        if item.get("date") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(item["date"])):
            problems.append("date 格式应为 YYYY-MM-DD")
        r.update(status="bad_action", reason="；".join(problems)) if problems else r.update(status="ok")
        results.append(r)
    return results


def run(out_dir: Path, scene_ids: set[str], support=None) -> dict:
    doc = json.loads((out_dir / "transcript.json").read_text(encoding="utf-8"))
    segs = {s["i"]: s["text"] for s in doc["segments"]}
    # 交给判定模型的段落带上说话人，否则涉及负责人的转述没法判断
    spoken = {s["i"]: _speaker(s, doc) + s["text"] for s in doc["segments"]}
    source = _load(out_dir / "source.json") or {}
    checks: list[dict] = []
    issues: list[dict] = []

    files = [out_dir / "summary.md", *sorted((out_dir / "insights").glob("*.md"))]
    for f in files:
        if f.exists():
            rel = str(f.relative_to(out_dir))
            text = f.read_text(encoding="utf-8")
            checks += check_markdown(text, segs, rel)
            issues += _raw_speakers(text, rel)

    actions = _load(out_dir / "actions.json")
    if actions is not None:
        reference = source.get("recorded_at")
        if source.get("recorded_at_source") == "文件修改时间":
            reference = actions.get("reference_time") if actions.get("reference_confirmed") else None
            if not actions.get("reference_confirmed") and any(i.get("date") for i in actions.get("items", [])):
                issues.append({"file": "actions.json", "reason": "录音时间只来自文件修改时间，可能是拷贝或下载的时间，"
                               "不能据此推算日期：问用户录音日期，写进 reference_time 并加 \"reference_confirmed\": true；"
                               "或者把 date 都改为 null"})
        checks += check_actions(actions, segs, reference)
        issues += _raw_speakers(json.dumps(actions, ensure_ascii=False), "actions.json")

    judge_error = None
    if support:
        try:
            judge_paraphrases(checks, spoken, support)
        except RuntimeError as e:  # 判定失败不影响其余核对，转述退回只核对段号
            judge_error = str(e)

    meta = _load(out_dir / "meta.json")
    if meta is not None:
        if meta.get("scene") not in scene_ids:
            issues.append({"file": "meta.json", "reason": f"scene「{meta.get('scene')}」不在场景列表里，应改为最接近的场景或 general"})
        c = meta.get("confidence")
        if not isinstance(c, (int, float)) or not 0 <= c <= 1:
            issues.append({"file": "meta.json", "reason": "confidence 应为 0 到 1 之间的数字"})
        issues += _raw_speakers(json.dumps(meta, ensure_ascii=False), "meta.json")
    speakers = _load(out_dir / "speakers.json")
    if speakers is not None:
        issues += _raw_speakers(json.dumps(speakers, ensure_ascii=False), "speakers.json")

    failed = [c for c in checks if c["status"] not in ("ok", "ref_only", "supported")]
    stats = {
        "refs": len(checks),
        "quotes_ok": sum(c["status"] == "ok" and "quote" in c for c in checks),
        "refs_only": sum(c["status"] == "ref_only" for c in checks),
        "paraphrases_supported": sum(c["status"] == "supported" for c in checks),
        "paraphrases_unsupported": sum(c["status"] == "unsupported" for c in checks),
        "actions_ok": sum(c["status"] == "ok" and "item" in c for c in checks),
        "failed": len(failed),
        "issues": len(issues),
    }
    result = {"ok": not failed and not issues, "stats": stats, "failed": failed, "issues": issues, "checks": checks}
    if judge_error:
        result["judge_error"] = judge_error
    return result


def _raw_speakers(text: str, file: str) -> list[dict]:
    hits = sorted(set(m.group(0) for m in RAW_SPEAKER.finditer(text)))
    return [{"file": file, "reason": f"出现原始说话人编号 {', '.join(hits)}，改成「说话人 1」或核实过的名字"}] if hits else []


def _speaker(seg: dict, doc: dict) -> str:
    if seg.get("speaker") is None:
        return ""
    label = next((s.get("label") for s in doc.get("speakers", []) if s["id"] == seg["speaker"]), None)
    return f"{label or '说话人 ' + str(seg['speaker'])}："


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
