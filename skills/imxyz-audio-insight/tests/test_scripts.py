"""运行：python3 -m unittest discover -s skills/imxyz-audio-insight/tests"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ai  # noqa: E402
import judge as jd  # noqa: E402
import transcript as tr  # noqa: E402
import verify as vf  # noqa: E402


class FormatTest(unittest.TestCase):
    def test_srt(self):
        raw = tr.parse_srt("1\n00:00:01,000 --> 00:00:03,500\n大家好\n\n2\n00:00:04,000 --> 00:00:06,000\n开始吧\n")
        self.assertEqual([(s["start"], s["end"], s["text"]) for s in raw], [(1.0, 3.5, "大家好"), (4.0, 6.0, "开始吧")])

    def test_vtt_voice_tags_and_duplicates(self):
        text = ("WEBVTT\n\n00:00.000 --> 00:02.000\n<v 主持人>欢迎收听\n\n"
                "00:02.000 --> 00:03.000\n<v 主持人>欢迎收听\n\n00:03.000 --> 00:05.000\n<v 嘉宾>谢谢邀请\n")
        doc = tr.build(tr.parse_vtt(text), "import:vtt")
        self.assertEqual([s["text"] for s in doc["segments"]], ["欢迎收听", "谢谢邀请"])
        self.assertEqual(doc["segments"][0]["end"], 3.0)
        self.assertEqual(doc["speakers"], [{"id": 1, "label": "主持人"}, {"id": 2, "label": "嘉宾"}])

    def test_txt_timestamps_and_speakers(self):
        text = "[00:01] 小林：我们开始\n[00:05] 小周：好的\n[00:09] 小林：先看进度\n[00:12] 小周：没问题\n"
        raw = tr.parse_txt(text)
        self.assertEqual(raw[0]["start"], 1.0)
        self.assertEqual(raw[0]["end"], 5.0)
        self.assertEqual(raw[0]["speaker"], "小林")

    def test_txt_colon_in_text_is_not_speaker(self):
        raw = tr.parse_txt("他说：明天再说\n今天天气不错\n")
        self.assertEqual([s["speaker"] for s in raw], [None, None])
        self.assertEqual(raw[0]["text"], "他说：明天再说")

    def test_json_dashscope(self):
        data = {"transcripts": [{"sentences": [
            {"begin_time": 120, "end_time": 4280, "text": "大家好。", "speaker_id": 0},
            {"begin_time": 4300, "end_time": 6000, "text": "你好。", "speaker_id": 1}]}]}
        doc = tr.build(tr.parse_json(data), "dashscope:fun-asr")
        seg = doc["segments"][0]
        self.assertEqual((seg["i"], seg["start"], seg["speaker"]), (1, 0.12, 1))
        self.assertEqual(doc["speakers"], [{"id": 1, "label": None}, {"id": 2, "label": None}])

    def test_json_whisper_and_own_format(self):
        whisper = {"segments": [{"start": 0, "end": 2, "text": " hello"}]}
        self.assertEqual(tr.build(tr.parse_json(whisper), "import:json")["segments"][0]["text"], "hello")
        own = {"segments": [{"i": 1, "start": 0, "end": 1, "speaker": 2, "text": "嗯"}]}
        self.assertEqual(tr.parse_json(own)[0]["speaker"], 2)

    def test_raw_speaker_ids_never_become_labels(self):
        doc = tr.build([{"text": "a", "speaker": "SPEAKER_00"}, {"text": "b", "speaker": "spk1"}], "x")
        self.assertEqual([s["label"] for s in doc["speakers"]], [None, None])
        self.assertIn("说话人 1：a", tr.render_md(doc))

    def test_cleanup(self):
        self.assertEqual(tr.clean_text("<|zh|><|NEUTRAL|>你好"), "你好")
        self.assertEqual(tr.clean_text("我们走吧我们走吧我们走吧我们走吧"), "我们走吧")
        self.assertEqual(tr.clean_text("字幕由 Amara.org 社区提供"), "")
        self.assertEqual(tr.clean_text("对对对"), "对对对")  # 单字附和不算复读
        self.assertEqual(tr.clean_text("融资1000000元"), "融资1000000元")  # 数字里的重复不是复读
        self.assertEqual(tr.clean_text("电话13888888888"), "电话13888888888")
        self.assertEqual(tr.clean_text("增长了 0.5.0.5.0.5"), "增长了 0.5.0.5.0.5")
        segs = [{"start": i, "end": i + 1, "speaker": 0, "text": "谢谢观看"} for i in range(4)]
        segs.append({"start": 5, "end": 6, "speaker": 0, "text": "好"})
        self.assertEqual([s["text"] for s in tr.build(segs, "x")["segments"]], ["谢谢观看", "好"])
        two = [{"speaker": 0, "text": "好的"}, {"speaker": 0, "text": "好的"}]
        self.assertEqual(len(tr.build(two, "x")["segments"]), 2)  # 只重复两次不删

    def test_split_long_segment(self):
        text = "。".join(["这是一句比较长的话用来测试切分逻辑是否正常" * 2] * 8) + "。"
        doc = tr.build([{"start": 0, "end": 80, "speaker": None, "text": text}], "x")
        self.assertGreater(len(doc["segments"]), 1)
        self.assertTrue(all(len(s["text"]) <= tr.MAX_SEGMENT_CHARS for s in doc["segments"]))
        self.assertEqual(doc["segments"][0]["start"], 0)
        self.assertEqual(doc["segments"][-1]["end"], 80)


class MarkerTest(unittest.TestCase):
    def test_clock(self):
        self.assertEqual(tr.clock(192.7), "03:12")
        self.assertEqual(tr.clock(3725), "1:02:05")
        self.assertEqual(tr.clock(None), "")

    def test_marker(self):
        self.assertEqual(tr.marker({"i": 42, "start": 192}), "[S1-42|03:12]")
        self.assertEqual(tr.marker({"i": 3, "start": None}), "[S1-3]")

    def test_render(self):
        doc = tr.build([{"start": 0, "end": 1, "speaker": 0, "text": "你好"}, {"start": 1, "end": 2, "text": "旁白"}], "x")
        lines = tr.render_md(doc).splitlines()
        self.assertEqual(lines[2], "[S1-1|00:00] 说话人 1：你好")
        self.assertEqual(lines[3], "[S1-2|00:01] 旁白")
        self.assertEqual(tr.render_md(doc, {"1": "小林"}).splitlines()[2], "[S1-1|00:00] 小林：你好")

    def test_read_batches_cover_all_lines(self):
        with tempfile.TemporaryDirectory() as d:
            md = Path(d) / "t.md"
            md.write_text("\n".join("字" * 1000 for _ in range(40)), encoding="utf-8")
            batches = ai.read_batches(md)
            self.assertEqual(batches[0][0], 1)
            self.assertEqual(batches[-1][1], 40)
            self.assertTrue(all(b[0] == a[1] + 1 for a, b in zip(batches, batches[1:])))


SEGS = {1: "大家好，今天讨论发布计划。", 2: "我负责测试，周五之前完成。", 3: "那我明天下午三点把文档发出来。", 4: "好的没问题"}


class VerifyTest(unittest.TestCase):
    def statuses(self, md):
        return [(c["ref"], c["status"]) for c in vf.check_markdown(md, SEGS, "summary.md")]

    def test_quote_ok_ignores_punctuation_and_spaces(self):
        self.assertEqual(self.statuses("- 测试“我负责测试 周五之前完成”[[S1-2]]"), [("[[S1-2]]", "ok")])
        self.assertEqual(self.statuses("「周五之前完成」[[S1-2]]"), [("[[S1-2]]", "ok")])

    def test_quote_across_segments(self):
        self.assertEqual(self.statuses("“周五之前完成。那我明天下午”[[S1-2]][[S1-3]]")[0][1], "ok")

    def test_quote_wrong_segment_gives_hint(self):
        r = vf.check_markdown("“周五之前完成”[[S1-1]]", SEGS, "summary.md")[0]
        self.assertEqual(r["status"], "quote_mismatch")
        self.assertIn("S1-2", r["reason"])

    def test_quote_rewritten_fails(self):
        self.assertEqual(self.statuses("“我周五前搞定测试”[[S1-2]]")[0][1], "quote_mismatch")

    def test_ellipsis_not_allowed(self):
        self.assertEqual(self.statuses("“我负责……完成”[[S1-2]]")[0][1], "quote_mismatch")

    def test_bad_ref_and_ref_only(self):
        self.assertEqual(self.statuses("结论[[S1-9]]，另一结论[[S1-1]]"),
                         [("[[S1-9]]", "bad_ref"), ("[[S1-1]]", "ref_only")])
        self.assertEqual(self.statuses("“大家好”[[S2-1]]")[0][1], "bad_ref")

    def test_raw_speaker_labels(self):
        self.assertTrue(vf._raw_speakers("Speaker 0 说", "x"))
        self.assertTrue(vf._raw_speakers("SPEAKER_01：", "x"))
        self.assertTrue(vf._raw_speakers("说话人0提出", "x"))
        self.assertFalse(vf._raw_speakers("说话人 1 和说话人 10", "x"))
        self.assertTrue(vf._raw_speakers("speaker_2 said", "x"))
        self.assertTrue(vf._raw_speakers("spk1", "x"))
        # 英文输出里的 Speaker 1 是正常写法（从 1 开始），不算原始编号
        self.assertFalse(vf._raw_speakers("Speaker 1 agreed; Speaker 10 left", "x"))

    def action(self, **kw):
        item = {"title": "完成测试", "evidence": "我负责测试，周五之前完成", "ref": "S1-2", "raw_time": "周五之前",
                "date": None, "time": None}
        item.update(kw)
        return vf.check_actions({"items": [item]}, SEGS, "2026-03-02T10:00:00+08:00")[0]

    def test_action_ok(self):
        self.assertEqual(self.action()["status"], "ok")
        self.assertEqual(self.action(evidence="明天下午三点把文档发出来", ref="S1-3", raw_time="明天下午三点",
                                     date="2026-03-03", time="15:00")["status"], "ok")

    def test_action_rules(self):
        self.assertIn("钟点", self.action(time="09:00")["reason"])
        self.assertIn("原始时间", self.action(raw_time=None, date="2026-03-06")["reason"])
        self.assertIn("早于", self.action(date="2026-03-01")["reason"])
        self.assertIn("evidence", self.action(evidence="我周五搞定")["reason"])
        self.assertIn("raw_time", self.action(raw_time="下周一")["reason"])
        self.assertIn("段号", self.action(ref="S1-99")["reason"])
        self.assertEqual(self.action(ref=["S1-2", "S1-3"], evidence="周五之前完成。那我明天")["status"], "ok")

    def test_dates_need_reliable_recording_time(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            doc = tr.build([{"start": i, "end": i + 1, "speaker": 0, "text": t} for i, t in SEGS.items()], "x")
            (out / "transcript.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            (out / "source.json").write_text('{"recorded_at": "2026-03-02T10:00:00+08:00", '
                                             '"recorded_at_source": "文件修改时间"}', encoding="utf-8")
            item = {"title": "完成测试", "evidence": "周五之前完成", "ref": "S1-2", "raw_time": "周五之前",
                    "date": "2026-03-06", "time": None}
            actions = {"reference_time": "2026-03-02T10:00:00+08:00", "items": [item]}

            def check():
                (out / "actions.json").write_text(json.dumps(actions, ensure_ascii=False), encoding="utf-8")
                return vf.run(out, {"general"})
            self.assertTrue(any("录音日期" in i["reason"] for i in check()["issues"]))
            actions["reference_confirmed"] = True  # 用户确认过录音日期
            self.assertTrue(check()["ok"])
            del actions["reference_confirmed"]
            item["date"] = None
            self.assertTrue(check()["ok"])

    def test_run_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            doc = tr.build([{"start": i, "end": i + 1, "speaker": 0, "text": t} for i, t in SEGS.items()], "x")
            (out / "transcript.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            (out / "source.json").write_text('{"recorded_at": "2026-03-02T10:00:00+08:00"}', encoding="utf-8")
            (out / "summary.md").write_text("# 纪要\n- “周五之前完成”[[S1-2]]\n- 讨论发布[[S1-1]]\n", encoding="utf-8")
            (out / "meta.json").write_text('{"scene": "meeting", "confidence": 0.9}', encoding="utf-8")
            result = vf.run(out, {"meeting", "general"})
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["stats"]["quotes_ok"], 1)
            (out / "meta.json").write_text('{"scene": "家长会", "confidence": 0.9}', encoding="utf-8")
            self.assertFalse(vf.run(out, {"meeting", "general"})["ok"])


class TemplateTest(unittest.TestCase):
    def test_builtin_templates(self):
        scenes = ai.load_templates("scenes")
        self.assertEqual(set(scenes), {"meeting", "interview", "lecture", "podcast", "memo", "brainstorm", "general"})
        for s in scenes.values():
            self.assertTrue(s["name"] and s["signals"] and s["lenses"], s["id"])
            self.assertIn(s["full_transcript"], (True, False))
        lenses = ai.load_templates("lenses")
        self.assertEqual(set(lenses), {"brief", "actions", "comm-mirror"})
        for s in scenes.values():
            self.assertTrue(set(s["lenses"]) <= set(lenses), s["id"])

    def test_project_overrides_builtin(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d)
            try:
                p = Path(d) / ".audio-insight" / "scenes"
                p.mkdir(parents=True)
                (p / "my-meeting.md").write_text("---\nid: meeting\nname: 站会\nsignals: [每天早上]\n---\n正文", encoding="utf-8")
                (p / "parent.md").write_text("---\nid: parent\nname: 家长会\n---\n正文", encoding="utf-8")
                scenes = ai.load_templates("scenes")
            finally:
                os.chdir(cwd)
        self.assertEqual(scenes["meeting"]["name"], "站会")
        self.assertEqual(scenes["meeting"]["layer"], "project")
        self.assertEqual(scenes["meeting"]["overrides"], "builtin")
        self.assertEqual(scenes["meeting"]["signals"], ["每天早上"])
        self.assertIn("parent", scenes)

    def test_frontmatter(self):
        meta, body = ai.parse_frontmatter("---\nid: x\nflag: true\nlist:\n  - a\n  - b：c\ninline: [p, q]\n---\n正文\n")
        self.assertEqual(meta, {"id": "x", "flag": True, "list": ["a", "b：c"], "inline": ["p", "q"]})
        self.assertEqual(body, "正文\n")


class JudgeTest(unittest.TestCase):
    """判定模型用假的 call 代替，不联网。"""

    def test_claim_extraction(self):
        r = vf.check_markdown("- 发布计划已讨论[[S1-1]]，测试周五完成[[S1-2]]\n| 测试 | 周五完成[[S1-2]] |\n- [ ] 写文档[[S1-3]]"
                              "\n2.0 按期发布[[S1-1]]\n1. 周五完成[[S1-2]]", SEGS, "x")
        self.assertEqual([c["claim"] for c in r],
                         ["发布计划已讨论", "测试周五完成", "周五完成", "写文档", "2.0 按期发布", "周五完成"])
        self.assertEqual(r[0]["refs"], [1])

    def test_paraphrase_supported_unsupported_refusal(self):
        checks = vf.check_markdown("测试周五完成[[S1-2]]\n发布推迟到下月[[S1-1]]\n大家都同意[[S1-4]]\n“好的没问题”[[S1-4]]",
                                   SEGS, "x")
        seen = []

        def support(claims, segs):
            seen.extend(c["claim"] for c in claims)
            return [0.95, 0.1, None]
        vf.judge_paraphrases(checks, SEGS, support)
        self.assertEqual(seen, ["测试周五完成", "发布推迟到下月", "大家都同意"])  # 直接引用不送判定
        self.assertEqual([c["status"] for c in checks], ["supported", "unsupported", "ref_only", "ok"])
        self.assertIn("不支撑", checks[1]["reason"])

    def test_run_with_judge_and_failure_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            doc = tr.build([{"start": i, "end": i + 1, "speaker": 0, "text": t} for i, t in SEGS.items()], "x")
            (out / "transcript.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            (out / "summary.md").write_text("- 发布推迟到下月[[S1-1]]\n", encoding="utf-8")
            r = vf.run(out, {"general"}, lambda claims, segs: [0.2])
            self.assertFalse(r["ok"])
            self.assertEqual(r["stats"]["paraphrases_unsupported"], 1)

            def broken(claims, segs):
                raise jd.JudgeError("余额不足")
            r = vf.run(out, {"general"}, broken)
            self.assertTrue(r["ok"])
            self.assertEqual(r["judge_error"], "余额不足")
            self.assertEqual(r["stats"]["refs_only"], 1)

    def test_scene_choice(self):
        scenes = {"meeting": {"name": "会议", "signals": ["议程"]}, "general": {"name": "通用"}}
        asked = {}

        def call(state, questions):
            asked.update(questions)
            return {"scene": {"type": "choice", "choice": "meeting", "confidence": 0.9, "probabilities": {}}}
        self.assertEqual(jd.scene(call, "采样", scenes)["scene"], "meeting")
        self.assertEqual(set(asked["scene"]["criteria"]), {"meeting", "general"})
        with self.assertRaises(jd.JudgeError):
            jd.scene(lambda s, q: {"scene": {"type": "refusal"}}, "采样", scenes)

    def test_supported_batches_and_state(self):
        calls = []

        def call(state, questions):
            calls.append((state, questions))
            return {k: {"type": "noul", "noul": 0.8} for k in questions}
        claims = [{"claim": f"第{i}条", "refs": [2]} for i in range(jd.BATCH + 1)]
        probs = jd.supported(call, claims, SEGS)
        self.assertEqual(len(probs), jd.BATCH + 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], {"S1-1": SEGS[1], "S1-2": SEGS[2]})  # 被引段落加前面两段上下文
        self.assertIn("S1-2", calls[0][1]["c0"]["instructions"])
        self.assertEqual(calls[0][1]["c0"]["type"], "noul")

    def test_judge_sees_speakers(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            doc = tr.build([{"start": 0, "end": 1, "speaker": 0, "text": "我周五前交"}], "x")
            (out / "transcript.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            (out / "summary.md").write_text("- 说话人 1 周五前交[[S1-1]]\n", encoding="utf-8")
            seen = {}
            vf.run(out, {"general"}, lambda claims, segs: seen.update(segs) or [0.9])
            self.assertEqual(seen[1], "说话人 1：我周五前交")


class OutputDirTest(unittest.TestCase):
    def test_output_dir_and_import_from_original_location(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "录音" / "周会.txt"
            src.parent.mkdir()
            src.write_text("小林：我们开始\n小周：好的\n小林：先看进度\n小周：没问题\n", encoding="utf-8")
            default = ai.ingest(src)
            self.assertEqual(default, src.parent / "周会.insight")
            out = ai.ingest(src, Path(d) / "产出" / "子目录")
            self.assertEqual(out, Path(d) / "产出" / "子目录" / "周会.insight")
            source = json.loads((out / "source.json").read_text(encoding="utf-8"))
            self.assertEqual(ai.pick_engine("auto", out, source), ("import", src))


def run_cmd(fn, **kw):
    """运行一个子命令，返回 (stdout 解析出的 JSON, 退出码)。"""
    args = dict(engine="auto", force=False, yes=False, speakers=None, lang=None, output_dir=None)
    args.update(kw)
    buf, code = io.StringIO(), 0
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        try:
            fn(type("A", (), args))
        except SystemExit as e:
            code = e.code or 0
    return (json.loads(buf.getvalue()) if buf.getvalue().strip() else None), code


class TranscribeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "周会.txt"
        self.src.write_text("小林：我们开始\n小周：好的\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_cache_is_used_before_engine_choice(self):
        info, _ = run_cmd(ai.cmd_transcribe, src=str(self.src))
        out = Path(info["dir"])
        source = json.loads((out / "source.json").read_text(encoding="utf-8"))
        source["kind"] = "audio"  # 假装是音频，原文件也不在了：这台机器上没有可用的转录引擎
        (out / "source.json").write_text(json.dumps(source), encoding="utf-8")
        self.src.unlink()
        old = ai.local_ready, ai.config
        ai.local_ready, ai.config = (lambda: "未下载"), (lambda name: None)
        try:
            info, code = run_cmd(ai.cmd_transcribe, src=str(out))
        finally:
            ai.local_ready, ai.config = old
        self.assertEqual(code, 0)
        self.assertIn("（缓存）", info["engine"])

    def test_new_transcript_moves_old_outputs_aside(self):
        info, _ = run_cmd(ai.cmd_transcribe, src=str(self.src))
        out = Path(info["dir"])
        (out / "summary.md").write_text("旧总结", encoding="utf-8")
        (out / "insights").mkdir()
        (out / "insights" / "brief.md").write_text("旧简报", encoding="utf-8")
        self.src.write_text("小林：改了内容\n小周：好的\n", encoding="utf-8")
        info, _ = run_cmd(ai.cmd_transcribe, src=str(self.src))
        self.assertFalse((out / "summary.md").exists())
        self.assertFalse((out / "insights").exists())
        stale = Path(info["stale"])
        self.assertEqual((stale / "summary.md").read_text(encoding="utf-8"), "旧总结")
        self.assertTrue((stale / "insights" / "brief.md").exists())

    def test_dashscope_resumes_pending_task(self):
        import dashscope_asr as ds
        out = Path(self.tmp.name) / "x.insight"
        out.mkdir()
        (out / "asr_task.json").write_text('{"task_id": "t-1", "sha256": "abc"}', encoding="utf-8")
        calls = []
        old = ds.submit, ds.wait
        ds.submit = lambda *a: calls.append("submit") or "t-2"
        ds.wait = lambda task_id, key, base: calls.append(task_id) or {
            "transcripts": [{"sentences": [{"begin_time": 0, "end_time": 1000, "text": "好", "speaker_id": 0}]}]}
        try:
            ai.run_dashscope(out, {"sha256": "abc"}, None, None)
        finally:
            ds.submit, ds.wait = old
        self.assertEqual(calls, ["t-1"])  # 接着查旧任务，不重新上传和计费
        self.assertFalse((out / "asr_task.json").exists())


class ConfigTest(unittest.TestCase):
    def test_config_set_writes_user_env(self):
        with tempfile.TemporaryDirectory() as d:
            old = ai.USER_DIR
            ai.USER_DIR = Path(d)
            try:
                (Path(d) / ".env").write_text("AUDIO_INSIGHT_JUDGE_MODEL=old\nDASHSCOPE_BASE_URL=x\n", encoding="utf-8")
                ns = type("A", (), {"name": "AUDIO_INSIGHT_JUDGE_MODEL", "value": "liquid/d1.2"})
                with open(os.devnull, "w") as null:
                    sys.stdout, saved = null, sys.stdout
                    try:
                        ai.cmd_config(ns)
                    finally:
                        sys.stdout = saved
                env = Path(d) / ".env"
                self.assertEqual(env.read_text(encoding="utf-8"), "DASHSCOPE_BASE_URL=x\nAUDIO_INSIGHT_JUDGE_MODEL=liquid/d1.2\n")
                self.assertEqual(env.stat().st_mode & 0o777, 0o600)
            finally:
                ai.USER_DIR = old

    def test_capabilities_without_keys(self):
        orig = ai.config
        ai.config = lambda name: None
        try:
            caps = ai.capabilities()
        finally:
            ai.config = orig
        self.assertIsNone(caps["judge"])
        self.assertFalse(caps["transcribe"]["dashscope"])
        self.assertTrue(any("OPENROUTER_API_KEY" in s for s in caps["next_steps"]))


if __name__ == "__main__":
    unittest.main()
