"""阿里云百炼（DashScope）Fun-ASR 录音文件识别。

音频先传到 DashScope 的临时存储（48 小时后自动删除），拿到 oss:// 地址再提交识别，
用户不需要自己准备存储桶。只用标准库。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

MODEL = "fun-asr"
PRICE_PER_HOUR_CNY = 0.79  # 0.00022 元/秒，以阿里云官网价格为准


class AsrError(RuntimeError):
    pass


class TaskFailed(AsrError):
    """任务本身失败了：重跑时应该重新提交。其他错误（网络、HTTP）保留任务号，重跑时接着查。"""


def _call(url: str, key: str | None = None, data: bytes | None = None, headers: dict | None = None) -> dict:
    h = {"Authorization": f"Bearer {key}"} if key else {}
    req = urllib.request.Request(url, data=data, headers={**h, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        if e.code == 401:
            raise AsrError("DashScope key 无效或已过期，请检查 DASHSCOPE_API_KEY") from None
        raise AsrError(f"DashScope 请求失败 HTTP {e.code}：{detail}") from None
    return json.loads(body) if body else {}


def upload(path: Path, key: str, base: str) -> str:
    policy = _call(f"{base}/api/v1/uploads?action=getPolicy&model={MODEL}", key)["data"]
    object_key = f"{policy['upload_dir']}/{path.name}"
    fields = {
        "OSSAccessKeyId": policy["oss_access_key_id"],
        "Signature": policy["signature"],
        "policy": policy["policy"],
        "x-oss-object-acl": policy["x_oss_object_acl"],
        "x-oss-forbid-overwrite": policy["x_oss_forbid_overwrite"],
        "key": object_key,
        "success_action_status": "200",
    }
    boundary = uuid.uuid4().hex
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()
    )
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    _call(policy["upload_host"], data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    return f"oss://{object_key}"


def submit(path: Path, key: str, base: str, speakers: int | None, lang: str | None) -> str:
    """上传并提交识别任务，返回任务号。提交后就开始计费。"""
    url = upload(path, key, base)
    params: dict = {"diarization_enabled": speakers != 1}
    if speakers and speakers > 1:
        params["speaker_count"] = speakers
    if lang:
        params["language_hints"] = [lang]
    body = json.dumps({"model": MODEL, "input": {"file_urls": [url]}, "parameters": params}).encode()
    task = _call(
        f"{base}/api/v1/services/audio/asr/transcription", key, body,
        {"Content-Type": "application/json", "X-DashScope-Async": "enable", "X-DashScope-OssResourceResolve": "enable"},
    )
    task_id = task.get("output", {}).get("task_id")
    if not task_id:
        raise AsrError(f"DashScope 没有返回任务号：{task}")
    return task_id


def wait(task_id: str, key: str, base: str) -> dict:
    """轮询到任务结束，返回原始识别结果（transcription_url 指向的 JSON）。"""
    start = time.time()
    while time.time() - start < 3 * 3600:
        time.sleep(3)
        out = _call(f"{base}/api/v1/tasks/{task_id}", key).get("output", {})
        status = out.get("task_status")
        if status in ("PENDING", "RUNNING"):
            waited = int(time.time() - start)
            if waited and waited % 30 < 3:
                print(f"云端识别中（{status}），已等待 {waited} 秒，任务号 {task_id}", file=sys.stderr, flush=True)
            continue
        result = (out.get("results") or [{}])[0]
        if status == "SUCCEEDED" and result.get("subtask_status", "SUCCEEDED") == "SUCCEEDED":
            return _call(result["transcription_url"])
        code = result.get("code") or out.get("code")
        if code == "ASR_RESPONSE_HAVE_NO_WORDS":
            raise TaskFailed("录音里没有识别到人声")
        raise TaskFailed(f"识别失败：{code} {result.get('message') or out.get('message') or ''}".strip())
    raise TaskFailed("识别超过 3 小时仍未完成，任务号 " + task_id)
