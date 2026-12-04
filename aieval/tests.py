import io
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from reports.embeddings import EmbeddingError
from reports.models import Report
from reports.processing import claim_next_report, process_report
from reports.tests import ReportTestData, fake_embed

from . import mcp_eval, questions, reports_eval, scoring

PW = "pw-12345-x"
REPORT_HEADER = "id,mode,question,report,pages,must_include,must_not_include,expect_not_found,note\n"
MCP_HEADER = "id,question,expect_tool,expect_args,expect_error,must_include,must_not_include,note\n"


def write_csv(text, encoding="utf-8-sig"):
    tmp = tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False)
    tmp.write(text.encode(encoding))
    tmp.close()
    return tmp.name


class ScoringTests(TestCase):
    def test_facts_with_alternatives_and_normalising(self):
        found, total, missing = scoring.check_facts("跨度可達 6 米，用 m12 螺栓", "6 m|6米|6000;M12;R22F02")
        self.assertEqual((found, total, missing), (2, 3, ["R22F02"]))
        # 簡體、全形、空格都不影響
        self.assertEqual(scoring.check_facts("报告编号 Ｒ２２Ｆ０２", "報告編號;R22F02")[:2], (2, 2))
        self.assertEqual(scoring.check_facts("anything", "")[:2], (0, 0))

    def test_forbidden(self):
        self.assertEqual(scoring.forbidden_found("每張 HK$ 120", "HK$;價錢"), ["HK$"])
        self.assertEqual(scoring.forbidden_found("沒有", "HK$"), [])

    def test_numbers_skip_codes_and_list_markers(self):
        nums = [str(n) for n in scoring.numbers_in("R22F02-2A 用 M12，RHS 150x69x3.0mm，跨度 5m")]
        self.assertEqual(nums, ["150", "69", "3.0", "5"])
        self.assertEqual(scoring.unsupported_numbers("1. 最高 7 米 [1]\n2. 跨度 5000 mm", "最高 7.7 m，跨度 5 m"),
                         ["7"])

    def test_simplified_detection(self):
        self.assertEqual(scoring.simplified_chars("只提供2小时的耐火时间"), ["时", "间"])
        self.assertIn("这", scoring.simplified_chars("这个系统"))
        self.assertEqual(scoring.simplified_chars("這個系統只有 2 小時"), [])
        self.assertEqual(scoring.simplified_chars("矿物纤维"), ["矿", "纤", "维"])
        self.assertEqual(scoring.simplified_chars("礦物纖維，溫度 830°C"), [])

    def test_parse_args(self):
        self.assertEqual(scoring.parse_args("system=Gas Pipe; hours=1"), {"system": "Gas Pipe", "hours": "1"})


class QuestionFileTests(TestCase):
    def test_load_skips_blank_and_hash_rows_and_filters_ids(self):
        path = write_csv(REPORT_HEADER + "R01,search,問題一,R1,,a,,0,\n#R02,search,暫時不用,,,,,,\n"
                         "R03,,問題三,,,,,1,\n,,,,,,,,\n")
        rows = questions.load("reports", path)
        self.assertEqual([r["id"] for r in rows], ["R01", "R03"])
        self.assertEqual(questions.load("reports", path, ids={"R03"})[0]["question"], "問題三")

    def test_big5_file_and_duplicate_ids(self):
        path = write_csv(MCP_HEADER + "M01,有甚麼系統？,list_systems,,,,,\n", encoding="cp950")
        self.assertEqual(questions.load("mcp", path)[0]["question"], "有甚麼系統？")
        dup = write_csv(MCP_HEADER + "M01,a,,,,,,\nM01,b,,,,,,\n")
        with self.assertRaisesMessage(questions.QuestionError, "重複"):
            questions.load("mcp", dup)

    def test_missing_columns(self):
        with self.assertRaisesMessage(questions.QuestionError, "缺少欄位"):
            questions.load("reports", write_csv("編號,問題\n1,a\n"))

    def test_default_files_load(self):
        self.assertGreaterEqual(len(questions.load("reports")), 20)
        self.assertGreaterEqual(len(questions.load("mcp")), 10)


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_ANSWER_SOURCES=3)
class ReportEvalTests(ReportTestData, TestCase):
    def setUp(self):
        super().setUp()
        self.report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        patcher = mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def row(self, **kw):
        base = {c: "" for c in questions.REPORT_COLUMNS}
        base.update(id="R01", mode="search", question="RHS span 4000 mm", report="R23D34", pages="3",
                    must_include="4000")
        base.update(kw)
        return base

    def run_row(self, reply, **kw):
        with mock.patch("reports.answer.chat", return_value=reply):
            return reports_eval.evaluate(self.row(**kw))

    def test_correct_answer_passes(self):
        r = self.run_row("RHS 跨度最多 4000 mm [1]。")
        self.assertTrue(r.retrieval_ok)
        self.assertEqual(r.rank, 1)
        self.assertTrue(r.cite_ok)
        self.assertEqual((r.facts_found, r.facts_total), (1, 1))
        self.assertTrue(r.passed, r.problems())

    def test_missing_fact_and_no_citation_fail(self):
        r = self.run_row("RHS 跨度大約 4 米。")
        self.assertFalse(r.cite_ok)
        self.assertEqual(r.missing, ["4000"])
        self.assertFalse(r.passed)
        self.assertIn("沒有引用正確報告", r.problems())

    def test_wrong_report_is_retrieval_failure(self):
        r = self.run_row("4000 mm [1]", report="R99Z99")
        self.assertFalse(r.retrieval_ok)
        self.assertFalse(r.passed)

    def test_not_found_questions(self):
        ok = self.run_row("報告中找不到相關資料。", report="", pages="", must_include="", expect_not_found="1",
                          question="Promat 板每張幾多錢？")
        self.assertTrue(ok.passed, ok.problems())
        bad = self.run_row("每張 HK$ 300 [1]", report="", pages="", must_include="", expect_not_found="1",
                           must_not_include="HK$", question="RHS span 4000 mm 價錢？")
        self.assertFalse(bad.passed)
        self.assertEqual(bad.forbidden, ["HK$"])
        wrongly = self.run_row("報告中找不到相關資料。")
        self.assertIn("錯誤地答「找不到」", wrongly.problems())

    def test_search_only(self):
        with mock.patch("reports.answer.chat") as spy:
            r = reports_eval.evaluate(self.row(), answer=False)
        spy.assert_not_called()
        self.assertTrue(r.retrieval_ok)
        self.assertTrue(r.passed)

    def test_chat_mode_uses_summary(self):
        Report.objects.filter(pk=self.report.pk).update(summary="2 小時天花膜，RHS 跨度 4000 mm (p.3)")
        r = self.run_row("報告講 2 小時天花膜，跨度 4000 mm [1]。", mode="chat", pages="",
                         question="總結 R23D34-1A")
        self.assertIn("摘要", r.sources)
        self.assertTrue(r.passed, r.problems())

    def test_ai_error_is_recorded(self):
        from reports.embeddings import OllamaError
        with mock.patch("reports.answer.chat", side_effect=OllamaError("Ollama 回覆太慢")):
            r = reports_eval.evaluate(self.row())
        self.assertIn("太慢", r.error)
        self.assertFalse(r.passed)

    def test_command_writes_csv_and_summary(self):
        path = write_csv(REPORT_HEADER + "R01,search,RHS span 4000 mm,R23D34,3,4000,,0,\n"
                         "N01,search,Promat 板每張幾多錢？,,,,HK$,1,\n")
        out = io.StringIO()
        with mock.patch("reports.answer.chat", side_effect=["4000 mm [1]", "報告中找不到相關資料。"]), \
                mock.patch("reports.embeddings.installed_models", return_value=["qwen2.5:7b"]):
            call_command("evaluate_ai", "reports", questions=path, model="qwen2.5:7b", out=self.tmp, stdout=out)
        text = out.getvalue()
        self.assertIn("模型：qwen2.5:7b", text)
        self.assertIn("全部通過", text)
        self.assertIn("2/2 = 100%", text)
        files = list(Path(self.tmp).glob("*_reports_qwen2.5-7b.csv"))
        self.assertEqual(len(files), 1)
        self.assertIn("R01", files[0].read_text(encoding="utf-8-sig"))
        from django.conf import settings
        self.assertEqual(settings.FB_CHAT_MODEL, "qwen2.5:3b")          # --model 只在評估期間生效

    def test_command_checks_model(self):
        with mock.patch("reports.embeddings.installed_models", return_value=["bge-m3:latest"]):
            with self.assertRaisesMessage(CommandError, "ollama pull qwen2.5:3b"):
                call_command("evaluate_ai", "reports", stdout=io.StringIO())

    def test_command_search_only_needs_no_model(self):
        path = write_csv(REPORT_HEADER + "R01,search,RHS span 4000 mm,R23D34,3,,,0,\n")
        out = io.StringIO()
        call_command("evaluate_ai", "reports", questions=path, no_answer=True, out=self.tmp, stdout=out)
        self.assertIn("只評估搜尋", out.getvalue())
        self.assertIn("1/1 = 100%", out.getvalue())


def tool_reply(name, args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def final(text):
    return {"role": "assistant", "content": text}


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_CHAT_OLLAMA_URL="", FB_CHAT_THINK="",
                   FB_OLLAMA_URL="http://ollama.invalid:11434")
class McpEvalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("eval_est", password=PW)
        cls.user.groups.add(Group.objects.get(name="估價員"))

    def setUp(self):
        from mcpserver.tools import Context
        self.ctx = Context(self.user)

    def row(self, **kw):
        base = {c: "" for c in questions.MCP_COLUMNS}
        base.update(id="M01", question="天花膜 2，2 小時，跨度 5 米，120 平方米要甚麼材料？", expect_tool="estimate",
                    expect_args="system=Ceiling Membrane System 2; hours=2; span=5 m; area=120")
        base.update(kw)
        return base

    def run_row(self, replies, **kw):
        with mock.patch("aieval.mcp_eval.ollama_chat", side_effect=replies) as spy:
            return mcp_eval.evaluate(self.row(**kw), self.ctx, "qwen2.5:3b", 30), spy

    def tool_text(self, args):
        from mcpserver.tools import call_tool
        return call_tool(self.ctx, "estimate", args)

    def test_correct_call_and_faithful_answer(self):
        args = {"system": "天花膜 2", "hours": "2", "span": "5", "area": "120"}
        text = self.tool_text(args)
        line = next(l for l in text.splitlines() if "訂購" in l)
        r, spy = self.run_row([tool_reply("estimate", args), final(f"以下是材料：\n{line}\n（不包括價錢）")])
        self.assertTrue(r.tool_ok)
        self.assertTrue(r.args_ok, r.arg_problems)          # 「天花膜 2」「5」也算對
        self.assertEqual(r.extra_args, [])
        self.assertTrue(r.error_ok)
        self.assertEqual(r.unsupported, [])
        self.assertTrue(r.passed, r.problems())
        # 第二次呼叫模型時，對話已包括工具結果
        tool_msgs = [m for m in spy.call_args_list[1].args[0] if m["role"] == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertIn("訂購", tool_msgs[0]["content"])

    def test_wrong_args_extra_args_and_invented_numbers(self):
        args = {"system": "Ceiling Membrane System 2", "hours": "2", "span": "4.5", "wall_height": "4 m"}
        r, _ = self.run_row([tool_reply("estimate", args), final("需要 999 件板。")])
        self.assertFalse(r.args_ok)
        self.assertIn("參數 span", r.arg_problems[0])
        self.assertIn("參數 area", r.arg_problems[1])
        self.assertEqual(r.extra_args, ["wall_height=4 m"])
        self.assertEqual(r.unsupported, ["999"])
        self.assertFalse(r.passed)

    def test_expected_server_error(self):
        args = {"system": "Ceiling Membrane System 2", "hours": "4", "span": "4.5"}
        r, _ = self.run_row([tool_reply("estimate", args), final("這個系統只有 2 小時。")],
                            expect_args="system=Ceiling Membrane System 2; hours=4; span=4.5 m",
                            expect_error="1", must_include="2 小時")
        self.assertTrue(r.calls[0].is_error)
        self.assertTrue(r.error_ok)
        self.assertTrue(r.passed, r.problems())

    def test_no_tool_used_and_simplified(self):
        r, _ = self.run_row([final("这个系统需要很多材料。")])
        self.assertFalse(r.tool_ok)
        self.assertFalse(r.args_ok)
        self.assertIn("这", r.simplified)
        self.assertFalse(r.passed)

    def test_list_systems_and_string_arguments(self):
        r, _ = self.run_row([tool_reply("list_systems", "{}"), final("有 Ceiling Membrane System 2 等系統。")],
                            expect_tool="list_systems", expect_args="", must_include="Ceiling Membrane")
        self.assertTrue(r.passed, r.problems())

    def test_unknown_tool_and_ollama_error(self):
        r, _ = self.run_row([tool_reply("delete_all", {}), final("完成")], expect_tool="list_systems",
                            expect_args="")
        self.assertTrue(r.calls[0].is_error)
        self.assertFalse(r.tool_ok)
        from reports.embeddings import OllamaError
        r, _ = self.run_row(OllamaError("Ollama 回覆太慢"))
        self.assertIn("太慢", r.error)
        self.assertFalse(r.passed)

    def test_rounds_are_limited(self):
        replies = [tool_reply("list_systems", {})] * mcp_eval.MAX_ROUNDS
        r, _ = self.run_row(replies, expect_tool="list_systems", expect_args="")
        self.assertEqual(len(r.calls), mcp_eval.MAX_ROUNDS)
        self.assertIn("沒有寫出最後答案", r.error)

    def test_alternative_tools_accepted(self):
        r, _ = self.run_row([tool_reply("report_summary", {"report_no": "R00X00"}), final("找不到這份報告。")],
                            expect_tool="search_reports|report_summary", expect_args="report_no=R00X00",
                            must_include="")
        self.assertTrue(r.tool_ok)
        self.assertTrue(r.args_ok, r.arg_problems)

    def test_required_args_are_not_fabricated(self):
        r, _ = self.run_row([tool_reply("search_reports", {"query": "岩棉 厚度", "report_no": "R00X00"}),
                             final("找不到這份報告。")],
                            expect_tool="search_reports", expect_args="report_no=R00X00", must_include="")
        self.assertEqual(r.extra_args, [])

    def test_answer_language_must_match_question(self):
        en_q = "What materials do I need for Gas Pipe, 2 hours?"
        args = {"system": "Gas Pipe", "hours": "2"}
        r, _ = self.run_row([tool_reply("estimate", args), final("你需要以下材料：Promat 板、槽鐵。")],
                            question=en_q, expect_args="system=Gas Pipe; hours=2")
        self.assertFalse(r.language_ok)
        self.assertIn("回答語言和問題不同", r.problems())
        self.assertFalse(r.passed)
        r, _ = self.run_row([tool_reply("estimate", args), final("You need Promat boards (Promat 板) and channels.")],
                            question=en_q, expect_args="system=Gas Pipe; hours=2")
        self.assertTrue(r.language_ok)

    def test_tool_schemas_match_tools(self):
        names = [t["function"]["name"] for t in mcp_eval.tool_schemas()]
        self.assertEqual(names, ["list_systems", "estimate", "search_reports", "report_summary"])

    def test_command(self):
        path = write_csv(MCP_HEADER + "M01,有甚麼系統可以計價？,list_systems,,0,Ceiling Membrane,,\n")
        out = io.StringIO()
        tmp = tempfile.mkdtemp()
        with mock.patch("aieval.mcp_eval.ollama_chat",
                        side_effect=[tool_reply("list_systems", {}), final("有 Ceiling Membrane System 2。")]), \
                mock.patch("reports.embeddings.installed_models", return_value=["qwen2.5:3b"]):
            call_command("evaluate_ai", "mcp", mcp_questions=path, user="eval_est", out=tmp, stdout=out)
        self.assertIn("選對工具", out.getvalue())
        self.assertIn("全部通過", out.getvalue())
        self.assertTrue(list(Path(tmp).glob("*_mcp_qwen2.5-3b.csv")))

    def test_command_needs_user(self):
        with mock.patch("reports.embeddings.installed_models", return_value=["qwen2.5:3b"]):
            with self.assertRaisesMessage(CommandError, "--user"):
                call_command("evaluate_ai", "mcp", stdout=io.StringIO())
            with self.assertRaisesMessage(CommandError, "找不到啟用中的帳戶"):
                call_command("evaluate_ai", "mcp", user="nobody", stdout=io.StringIO())


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_CHAT_OLLAMA_URL="", FB_CHAT_THINK="")
class ThinkOptionTests(TestCase):
    """會先思考的模型（qwen3.5 等）：FB_CHAT_THINK 控制是否思考；只有思考、沒有答案時清楚報錯。"""

    def sent(self, reply):
        calls = []

        def fake(path, payload=None, timeout=None, base=None):
            calls.append(dict(payload, _base=base))
            return {"message": reply}
        return calls, fake

    def test_think_setting_is_sent_only_when_set(self):
        from reports import answer
        for value, expected in (("0", False), ("1", True), ("", None), ("off", False)):
            calls, fake = self.sent({"content": "ok"})
            with override_settings(FB_CHAT_THINK=value), mock.patch("reports.answer.ollama_request", fake):
                self.assertEqual(answer.chat([{"role": "user", "content": "hi"}]), "ok")
            self.assertEqual(calls[0].get("think"), expected, value)
            self.assertEqual("think" in calls[0], expected is not None)

    def test_thinking_without_answer_is_clear_error(self):
        from reports import answer
        from reports.embeddings import OllamaError
        _calls, fake = self.sent({"content": "", "thinking": "Let me think about this..."})
        with mock.patch("reports.answer.ollama_request", fake):
            with self.assertRaisesMessage(OllamaError, "FB_CHAT_THINK=0"):
                answer.chat([{"role": "user", "content": "hi"}])
            out = answer.generate("RHS 跨度？", [mock.Mock(number=1)])
        self.assertIn("FB_CHAT_THINK=0", out.error)

    def test_mcp_chat_uses_think_and_reports_thinking_only(self):
        from reports.embeddings import OllamaError
        calls, fake = self.sent({"content": "", "thinking": "hmm"})
        with override_settings(FB_CHAT_THINK="0"), mock.patch("aieval.mcp_eval.ollama_request", fake):
            with self.assertRaisesMessage(OllamaError, "FB_CHAT_THINK=0"):
                mcp_eval.ollama_chat([{"role": "user", "content": "hi"}], "qwen3.5:4b", 30)
        self.assertIs(calls[0]["think"], False)
        self.assertEqual(calls[0]["model"], "qwen3.5:4b")
        self.assertEqual(len(calls[0]["tools"]), 4)
        # 有工具呼叫但沒有文字：正常
        calls, fake = self.sent({"content": "", "thinking": "x", "tool_calls": [{"function": {"name": "list_systems"}}]})
        with mock.patch("aieval.mcp_eval.ollama_request", fake):
            self.assertTrue(mcp_eval.ollama_chat([], "m", 30)["tool_calls"])

    @override_settings(FB_CHAT_THINK="")
    def test_command_think_flag_is_temporary(self):
        from django.conf import settings
        path = write_csv(REPORT_HEADER + "N01,search,完全沒有的東西 zzz,,,,,1,\n")
        out = io.StringIO()
        tmp = tempfile.mkdtemp()
        with mock.patch("reports.embeddings.installed_models", return_value=["qwen3.5:4b"]):
            call_command("evaluate_ai", "reports", questions=path, model="qwen3.5:4b", think="off", out=tmp,
                         stdout=out)
        self.assertIn("qwen3.5:4b，思考：關", out.getvalue())
        self.assertTrue(list(Path(tmp).glob("*_reports_qwen3.5-4b-nothink.csv")))
        self.assertEqual(settings.FB_CHAT_THINK, "")


class ChatUrlTests(TestCase):
    """AI 回答可以用另一部電腦的 Ollama（FB_CHAT_OLLAMA_URL／--chat-url），搜尋仍用 FB_OLLAMA_URL。"""

    @override_settings(FB_OLLAMA_URL="http://local:11434", FB_CHAT_OLLAMA_URL="")
    def test_default_is_same_ollama(self):
        from reports.embeddings import chat_url
        self.assertEqual(chat_url(), "http://local:11434")

    @override_settings(FB_OLLAMA_URL="http://local:11434", FB_CHAT_OLLAMA_URL="http://192.168.0.67:11434/")
    def test_answers_go_to_chat_url(self):
        from reports import answer
        sent = []

        def urlopen(req, timeout=None):
            sent.append(req.full_url)
            import json as _json
            from reports.tests import FakeResponse
            return FakeResponse(_json.dumps({"message": {"content": "ok"}}).encode())

        with mock.patch("urllib.request.urlopen", urlopen):
            self.assertEqual(answer.chat([{"role": "user", "content": "hi"}]), "ok")
        self.assertEqual(sent, ["http://192.168.0.67:11434/api/chat"])
        self.assertTrue(answer.server_ready())

    @override_settings(FB_OLLAMA_URL="", FB_CHAT_OLLAMA_URL="")
    def test_command_chat_url_is_temporary_and_checked(self):
        from django.conf import settings
        seen = []

        def models(base=None):
            seen.append(base)
            return ["qwen3.5:4b"]

        path = write_csv(REPORT_HEADER + "N01,search,完全沒有的東西 zzz,,,,,1,\n")
        out = io.StringIO()
        with mock.patch("reports.embeddings.installed_models", side_effect=models):
            call_command("evaluate_ai", "reports", questions=path, model="qwen3.5:4b",
                         chat_url="http://192.168.0.67:11434", out=tempfile.mkdtemp(), stdout=out)
        self.assertEqual(seen, ["http://192.168.0.67:11434"])
        self.assertIn("Ollama：http://192.168.0.67:11434", out.getvalue())
        self.assertEqual(settings.FB_CHAT_OLLAMA_URL, "")


class RefusalTests(TestCase):
    def test_paraphrased_refusals(self):
        for text in ("報告中並未包含關於防火門的具體測試數據。", "這些報告沒有提及任何 Knauf 品牌。",
                     "报告中没有相关资料", "The reports do not mention fire doors."):
            self.assertTrue(scoring.is_refusal(text), text)
        self.assertFalse(scoring.is_refusal("RHS 跨度最多 6 米 [1]。"))

    def test_not_found_sentence_followed_by_explanation(self):
        from reports.answer import is_not_found
        self.assertTrue(is_not_found("報告中找不到相關資料。提供的來源文件主要討論火災測試性能、系統構建材料、鋼架規格及防火標準，"
                                     "並未提及該天花板膜的保養期限或維護年限。"))
        self.assertTrue(is_not_found("The reports do not contain this information. They only cover fire tests."))
        self.assertFalse(is_not_found("RHS 跨度最多 6 米 [1]。報告中找不到其他跨度的資料。"))

    def test_prompt_has_new_rules(self):
        from reports.answer import system_prompt
        text = system_prompt("zh")
        self.assertIn("Answer only what was asked", text)
        self.assertIn("several systems", text)
        self.assertIn("9. Use the earlier conversation", system_prompt("zh", chat=True))
