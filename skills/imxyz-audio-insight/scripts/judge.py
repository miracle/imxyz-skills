"""判定模型（decision model）：只返回结构化的选择和概率，不生成文字。

通过 OpenRouter 的 Decisions 接口调用，默认用 TypeSafe Jev，可用 AUDIO_INSIGHT_JUDGE_MODEL 换成
同一接口下的其他判定模型。只用标准库。没配 OPENROUTER_API_KEY 时整个功能关闭，由宿主 Agent 自己判断。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

URL = "https://openrouter.ai/api/v1/decisions"
DEFAULT_MODEL = "~typesafe/jev-latest"
BATCH = 50  # 每次请求最多带的问题数
CONTEXT = 2  # 被引段落前面附带几段上下文，用来理解指代和话题


class JudgeError(RuntimeError):
    pass


def decide(key: str, model: str, state, questions: dict) -> dict:
    """返回 {问题名: 答案}。答案形如 {"type": "noul", "noul": 0.9} 或 {"type": "choice", "choice": ..., "confidence": ...}。"""
    body = json.dumps({"model": model, "state": state, "questions": questions}, ensure_ascii=False).encode()
    req = urllib.request.Request(URL, data=body, headers={"Authorization": f"Bearer {key}",
                                                         "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())["answers"]
    except urllib.error.HTTPError as e:
        reason = {401: "OpenRouter key 无效，请检查 OPENROUTER_API_KEY",
                  402: "OpenRouter 余额不足，到 https://openrouter.ai/settings/credits 充值"}.get(e.code)
        raise JudgeError(reason or f"判定请求失败 HTTP {e.code}：{e.read().decode('utf-8', 'replace')[:300]}") from None
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as e:
        raise JudgeError(f"判定请求失败：{e}") from None


def scene(call, sample: str, scenes: dict) -> dict:
    """从场景列表里选一个。call(state, questions) -> answers。"""
    criteria = {sid: f"{t['name']}：{'、'.join(t.get('signals') or [])}" for sid, t in scenes.items()}
    a = call(sample, {"scene": {"type": "choice", "criteria": criteria,
                                "instructions": "这是一段录音转录稿的开头和结尾。判断这段录音属于哪种场合。"}})["scene"]
    if a.get("type") != "choice" or a.get("choice") not in scenes:
        raise JudgeError("判定模型没有给出场景")
    return {"scene": a["choice"], "confidence": a.get("confidence"), "probabilities": a.get("probabilities")}


def supported(call, claims: list[dict], segs: dict[int, str]) -> list[float | None]:
    """逐条判断转述是否被所引原文支撑。claims: [{"claim": 文本, "refs": [段号]}]。返回概率，拒答为 None。"""
    probs: list[float | None] = []
    for start in range(0, len(claims), BATCH):
        part = claims[start:start + BATCH]
        wanted = sorted({k for c in part for n in c["refs"] for k in range(n - CONTEXT, n + 1) if k in segs})
        state = {f"S1-{k}": segs[k] for k in wanted}
        questions = {f"c{i}": {
            "type": "noul",
            "instructions": f"转述：「{c['claim']}」。它引用的原文段落是 {'、'.join(f'S1-{n}' for n in c['refs'])}。"
                            "前面的段落只用来理解指代和话题；转述里的事实、数字、承诺和负责人必须出自所引段落。"
                            "改正 ASR 同音错字（如把「竞价」写成「定价」）不算添加内容。判断这句转述是否被原文支撑。",
            "criteria": {"true": "原文说了这个意思，转述没有加原文没有的事实、数字、人物或结论",
                         "false": "原文没有这个意思，或转述加了原文没有的内容"},
        } for i, c in enumerate(part)}
        answers = call(state, questions)
        probs += [answers.get(f"c{i}", {}).get("noul") for i in range(len(part))]
    return probs
