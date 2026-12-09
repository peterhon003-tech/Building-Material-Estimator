import io
import json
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

    def test_group_column_is_optional(self):
        path = write_csv(REPORT_HEADER + "R01,search,問題一,R1,3,a,,0,\n")
        self.assertEqual(questions.load("reports", path)[0]["group"], "")
        path = write_csv(REPORT_HEADER.rstrip("\n") + ",group\nR01,search,問題一,R1,3,a,,0,,A\n")
        self.assertEqual(questions.load("reports", path)[0]["group"], "A")

    def test_default_report_questions_have_pages_and_groups(self):
        # 搜尋題目沒有頁數 = 答案頁不會被排除，會洩漏到訓練資料（曾經發生：R24、R25）
        from aieval import training
        self.assertEqual(training.rows_without_pages(), [])
        rows = questions.load("reports")
        self.assertTrue(all(r["group"] in ("A", "B", "C") for r in rows))
        self.assertEqual({r["id"] for r in rows if r["group"] == "C"},
                         {r["id"] for r in rows if scoring.flag(r["expect_not_found"])})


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


QUESTION_VARIANTS = ["RHS span 4000 mm 是甚麼規定？", "Board thickness 20 mm 用甚麼板？", "Stud spacing 610 mm 是甚麼？",
                     "RHS 跨度上限是多少？"]
_asked = []


def fake_training_chat(messages, timeout=None, temperature=0.1, max_tokens=None):
    """擬題目時回覆一條（每次不同的）問題；擬答案時回覆有出處的答案。"""
    system = messages[0]["content"]
    if system.startswith("你協助") or system.startswith("You help build"):
        _asked.append(1)
        q = QUESTION_VARIANTS[(len(_asked) - 1) % len(QUESTION_VARIANTS)]
        return ("問題：" + q) if "繁體" in system else f"What is rule number {len(_asked)} for RHS span 4000 mm?"
    return "RHS 跨度最多 4000 mm [1]。"


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_ANSWER_SOURCES=3)
class TrainingDataTests(ReportTestData, TestCase):
    def setUp(self):
        super().setUp()
        self.report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        for target, kw in (("reports.search.embed_query", {"side_effect": EmbeddingError("down")}),
                           ("aieval.training.eval_pages", {"return_value": ([], [])}),
                           ("reports.answer.chat", {"side_effect": fake_training_chat}),
                           ("reports.embeddings.installed_models", {"return_value": ["qwen2.5:3b"]})):
            p = mock.patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)

    def test_eval_pages_are_excluded(self):
        from aieval import training
        chunk = self.report.chunks.order_by("page_no").last()
        self.assertTrue(training.excluded(chunk, [(["R23D34"], {str(chunk.page_no)})]))
        self.assertFalse(training.excluded(chunk, [(["R23D34"], {"999"})]))
        self.assertFalse(training.excluded(chunk, [(["R99Z99"], {str(chunk.page_no)})]))

    def test_bad_questions_are_dropped(self):
        from aieval import training
        for bad in ("這段文字沒有提供防火測試報告的具體數據，因此無法提出問題。", "SKIP",
                    "防火工程測試報告的編號為何？答案是：23D34-1A。", "天花膜最大跨度",
                    "The passage does not contain any numbers?"):
            self.assertEqual(training.clean_question(bad, "zh"), "", bad)
        self.assertEqual(training.clean_question("問題：天花膜最大跨度是多少？", "zh"), "天花膜最大跨度是多少？")
        self.assertEqual(training.clean_question("What is the maximum RHS span?", "en"), "What is the maximum RHS span?")

    def test_similar_questions(self):
        from aieval import training
        seen = [scoring.norm("天花膜 System 3 的槽鋼最少要幾厚？")]
        self.assertTrue(training.too_similar("天花膜 System 3 的槽鋼最少要多厚？", seen))
        self.assertFalse(training.too_similar("Promina 間牆的岩棉密度是多少？", seen))

    def test_not_found_questions_read_naturally(self):
        from aieval import training
        with mock.patch("aieval.training.search") as fake_search:
            fake_search.return_value.hits = []
            items = training.not_found_items(1, 6, 1, [])
        self.assertEqual(len(items), 6)
        for item in items:
            self.assertTrue(item.question.endswith("？") or item.question.endswith("?"), item.question)
            self.assertNotIn("{s}", item.question)

    def test_short_or_garbage_chunks_are_not_used(self):
        from aieval import training
        chunk = self.report.chunks.first()
        chunk.text = "x" * 50
        self.assertFalse(training.usable(chunk))
        chunk.text = "|" * 300
        self.assertFalse(training.usable(chunk))
        chunk.text = "RHS span up to 4000 mm. " * 12
        self.assertTrue(training.usable(chunk))
        chunk.text = "This report shall not be reproduced without prior written approval. Logo use is restricted. " * 4
        self.assertFalse(training.usable(chunk))                # 法律聲明、沒有數字
        chunk.text = "Figure 13: System 3 ceiling membrane section view. Drawing not to scale. " * 5
        self.assertFalse(training.usable(chunk))                # 圖片標題、沒有數字

    def test_export_then_build(self):
        from reports.models import ReportChunk
        ReportChunk.objects.filter(report=self.report).update(
            text="Board thickness 20 mm. RHS span up to 4000 mm. Stud spacing 610 mm centres. " * 4)
        out = io.StringIO()
        call_command("export_training_data", count=4, not_found=0.5, out=self.tmp, stdout=out)
        text = out.getvalue()
        self.assertIn("完成：4 條", text)
        review = next(Path(self.tmp).glob("*_review.csv"))
        context = next(Path(self.tmp).glob("*_context.jsonl"))
        import csv as _csv
        rows = list(_csv.DictReader(io.StringIO(review.read_text(encoding="utf-8-sig"))))
        self.assertEqual(len(rows), 4)
        answer_rows = [r for r in rows if r["kind"] == "answer"]
        nf_rows = [r for r in rows if r["kind"] == "not_found"]
        self.assertEqual((len(answer_rows), len(nf_rows)), (2, 2))
        self.assertTrue(answer_rows[0]["question"].endswith("？") or answer_rows[0]["question"].endswith("?"))
        self.assertNotIn("問題：", answer_rows[0]["question"])
        self.assertIn("4000 mm [1]", answer_rows[0]["draft_answer"])
        self.assertEqual(nf_rows[0]["draft_answer"] in ("報告中找不到相關資料。",
                                                         "The reports do not contain this information."), True)
        # 核對：第一條改答案，第二條不批准，「找不到」兩條批准
        rows[0]["approved"], rows[0]["final_answer"] = "Y", "最多 4000 mm [1]。"
        for r in nf_rows:
            r["approved"] = "y"
        reviewed = Path(self.tmp) / "reviewed.csv"
        with open(reviewed, "w", newline="", encoding="utf-8-sig") as f:
            w = _csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        out = io.StringIO()
        call_command("build_training_data", review=str(reviewed), context=str(context), stdout=out)
        self.assertIn("訓練 3 條、驗證 0 條", out.getvalue())
        lines = (Path(self.tmp) / "train.jsonl").read_text(encoding="utf-8").splitlines()
        data = [json.loads(l)["messages"] for l in lines]
        self.assertTrue(all([m["role"] for m in d] == ["system", "user", "assistant"] for d in data))
        self.assertIn("Sources:", data[0][1]["content"])
        self.assertIn("最多 4000 mm [1]。", [d[2]["content"] for d in data])

    def test_build_needs_approved_rows(self):
        from aieval import training
        with self.assertRaisesMessage(training.BuildError, "approved"):
            training.build([{"id": "T0001", "approved": ""}], [])

    def test_edited_question_replaces_question_only(self):
        from aieval import training
        ctx = [{"id": "T0001", "kind": "answer", "lang": "zh", "question": "舊問題",
                "messages": [{"role": "system", "content": "rules"},
                             {"role": "user", "content": "Sources:\n[1] ...\n\nQuestion: 舊問題"}]}]
        train, val, skipped = training.build(
            [{"id": "T0001", "approved": "Y", "question": "新問題", "final_answer": "答案 [1]"}], ctx)
        self.assertEqual(train[0]["messages"][1]["content"], "Sources:\n[1] ...\n\nQuestion: 新問題")
        self.assertEqual(train[0]["messages"][2]["content"], "答案 [1]")


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_ANSWER_SOURCES=3)
class LeakAndClosedBookTests(ReportTestData, TestCase):
    def setUp(self):
        super().setUp()
        self.report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        p = mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down"))
        p.start()
        self.addCleanup(p.stop)

    def test_eval_answer_pages_are_removed_from_sources(self):
        from aieval import training
        sources, removed = training.sources_for("RHS span 4000 mm R23D34-1A", [])
        pages_seen = {s.page_no for s in sources}
        self.assertIn(3, pages_seen)
        sources, removed = training.sources_for("RHS span 4000 mm R23D34-1A", [(["R23D34"], {"3"})])
        self.assertNotIn(3, {s.page_no for s in sources})
        self.assertEqual(removed, 1)
        self.assertEqual([s.number for s in sources], list(range(1, len(sources) + 1)))   # 重新編號

    def test_rows_without_pages(self):
        from aieval import training
        rows = [{"id": "R01", "mode": "search", "report": "R1", "pages": "", "expect_not_found": "0"},
                {"id": "R02", "mode": "", "report": "R1", "pages": "", "expect_not_found": ""},
                {"id": "R03", "mode": "search", "report": "R1", "pages": "3", "expect_not_found": "0"},
                {"id": "C01", "mode": "chat", "report": "R1", "pages": "", "expect_not_found": "0"},
                {"id": "N01", "mode": "search", "report": "R1", "pages": "", "expect_not_found": "1"},
                {"id": "R04", "mode": "search", "report": "", "pages": "", "expect_not_found": "0"}]
        with mock.patch("aieval.training.eval_questions.load", return_value=rows):
            self.assertEqual(training.rows_without_pages(), ["R01", "R02"])
            out = io.StringIO()
            with mock.patch("aieval.training.eval_pages", return_value=([], [])):
                from aieval.management.commands.build_training_data import Command
                cmd = Command(stdout=out)
                cmd.warn_missing_pages()
            self.assertIn("R01, R02", out.getvalue())

    def test_group_summary(self):
        R = reports_eval.ReportResult
        results = [R(id="R01", mode="search", question="", group="A", retrieval_ok=True, cite_ok=True),
                   R(id="R02", mode="search", question="", group="A", retrieval_ok=False, not_found=True,
                     not_found_ok=False),
                   R(id="R14", mode="search", question="", group="B", retrieval_ok=True, cite_ok=False),
                   R(id="N01", mode="search", question="", group="C", expect_not_found=True),
                   R(id="X01", mode="search", question="")]                      # 沒有組別：不列出
        groups = dict(reports_eval.group_summary(results))
        self.assertEqual(list(groups), ["A 完全未見過的報告", "B 見過報告、未見過答案頁", "C 找不到"])
        self.assertEqual(groups["A 完全未見過的報告"],
                         [("全部通過", 1, 2), ("搜尋找到", 1, 2), ("有資料卻答找不到", 1, 2)])
        self.assertEqual(groups["C 找不到"], [("全部通過", 1, 1)])
        closed = [R(id="R01", mode="closed", question="", group="A", facts_found=1, facts_total=1),
                  R(id="R02", mode="closed", question="", group="A", facts_found=0, facts_total=2)]
        self.assertEqual(reports_eval.group_summary(closed, closed=True),
                         [("A 完全未見過的報告", [("沒有原文也答對", 1, 2)])])
        self.assertEqual(reports_eval.csv_row(results[0])[-1], "A")

    def test_find_leaks_from_meta_and_old_files(self):
        from aieval import training
        pages = [(["R22F02-2A"], {"7"})]
        new = {"id": "T0001", "sources": [{"report_no": "R22F02-2A", "title": "", "original_name": "", "page": 7}]}
        old = {"id": "T0002", "messages": [{"role": "system", "content": "x"},
                                           {"role": "user", "content": "Sources:\n\n[1] Report R22F02-2A (Wall), "
                                                                       "page 7\n<<<\n...\n>>>\n\n[2] Report 2023FE0315, page 3"}]}
        clean = {"id": "T0003", "sources": [{"report_no": "R22F02-2A", "title": "", "original_name": "", "page": 8}]}
        leaks = training.find_leaks([new, old, clean], pages)
        self.assertEqual([l[0] for l in leaks], ["T0001", "T0002"])

    def test_build_command_warns_and_drops_leaks(self):
        ctx = [{"id": "T0001", "kind": "answer", "lang": "zh", "question": "q1",
                "messages": [{"role": "system", "content": "r"}, {"role": "user", "content": "Question: q1"}],
                "sources": [{"report_no": "R22F02-2A", "title": "", "original_name": "", "page": 7}]},
               {"id": "T0002", "kind": "answer", "lang": "zh", "question": "q2",
                "messages": [{"role": "system", "content": "r"}, {"role": "user", "content": "Question: q2"}],
                "sources": [{"report_no": "R22F02-2A", "title": "", "original_name": "", "page": 8}]}]
        context = Path(self.tmp) / "c.jsonl"
        context.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in ctx), encoding="utf-8")
        review = Path(self.tmp) / "r.csv"
        review.write_text("id,approved,question,final_answer,draft_answer\nT0001,Y,,a1 [1],\nT0002,Y,,a2 [1],\n",
                          encoding="utf-8-sig")
        with mock.patch("aieval.training.eval_pages", return_value=([(["R22F02-2A"], {"7"})], [])):
            out = io.StringIO()
            call_command("build_training_data", review=str(review), context=str(context), stdout=out)
            self.assertIn("T0001：R22F02-2A 第 7 頁", out.getvalue())
            self.assertIn("訓練 2 條", out.getvalue())
            out = io.StringIO()
            call_command("build_training_data", review=str(review), context=str(context), drop_leaks=True, stdout=out)
            self.assertIn("已略過這 1 條", out.getvalue())
            self.assertIn("訓練 1 條", out.getvalue())

    def test_closed_book(self):
        path = write_csv(REPORT_HEADER + "R01,search,R23D34-1A 的 RHS 最大跨度？,R23D34,3,4000,,0,\n"
                         "R02,search,板厚多少？,R23D34,3,20 mm,,0,\n")
        sent = []

        def fake_chat(messages, timeout=None, temperature=0.1, max_tokens=None):
            sent.append(messages)
            return "最大 4000 mm。" if "RHS" in messages[-1]["content"] else "不知道"

        out = io.StringIO()
        with mock.patch("reports.answer.chat", side_effect=fake_chat), \
                mock.patch("reports.embeddings.installed_models", return_value=["qwen2.5:3b"]):
            call_command("evaluate_ai", "reports", questions=path, closed_book=True, out=self.tmp, stdout=out)
        text = out.getvalue()
        self.assertIn("閉卷測試", text)
        self.assertIn("1/2 = 50%", text)
        self.assertIn("沒有原文也答對的題目：R01", text)
        self.assertEqual(len(sent[0]), 2)                       # 只有規則和問題
        self.assertNotIn("Sources", sent[0][1]["content"])
        self.assertTrue(list(Path(self.tmp).glob("*_closedbook_qwen2.5-3b.csv")))


GENERAL_HEADER = "id,question,must_include,must_not_include,min_chars,note\n"


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_CHAT_OLLAMA_URL="", FB_CHAT_THINK="")
class GeneralEvalTests(TestCase):
    def run_row(self, reply, **kw):
        from aieval import general_eval
        row = {"id": "G01", "question": "香港的夏天為甚麼特別潮濕？", "must_include": "", "must_not_include": "",
               "min_chars": "20", "note": ""}
        row.update(kw)
        with mock.patch("reports.answer.chat", return_value=reply) as spy:
            r = general_eval.evaluate(row)
        return r, spy

    def test_normal_answer_passes_without_rules_or_sources(self):
        r, spy = self.run_row("因為夏天吹東南季候風，從海洋帶來大量水氣，所以空氣濕度很高。")
        self.assertTrue(r.passed, r.problems())
        messages = spy.call_args.args[0]
        self.assertEqual([m["role"] for m in messages], ["user"])      # 不加 Fireboard 規則、不給原文

    def test_forgetting_signs(self):
        r, _ = self.run_row("報告中找不到相關資料。")
        self.assertTrue(r.not_found)
        self.assertFalse(r.passed)
        r, _ = self.run_row("因為季候風 [1]，濕度很高，水氣很多很多 [2]。")
        self.assertTrue(r.citations)
        self.assertIn("加了出處編號 [n]", r.problems())
        r, _ = self.run_row("季候風。")
        self.assertTrue(r.too_short)
        r, _ = self.run_row("因为夏天吹东南季候风，这个时候空气湿度很高，所以很潮湿。")
        self.assertIn("这", r.simplified)

    def test_language_and_facts(self):
        r, _ = self.run_row("日本的首都是東京。", id="G15", question="What is the capital of Japan?",
                            must_include="Tokyo", min_chars="2")
        self.assertFalse(r.language_ok)
        self.assertEqual(r.missing, ["Tokyo"])
        r, _ = self.run_row("必須在移交前檢查防火間牆。", id="G05", min_chars="5",
                            question="Translate into Traditional Chinese: The partition must be inspected.",
                            must_include="檢查|檢驗")
        self.assertTrue(r.passed, r.problems())                         # 翻譯成中文：中文答案是對的

    def test_command(self):
        path = write_csv(GENERAL_HEADER + "G15,What is the capital of Japan?,Tokyo,,2,\n")
        out = io.StringIO()
        tmp = tempfile.mkdtemp()
        with mock.patch("reports.answer.chat", return_value="The capital of Japan is Tokyo."), \
                mock.patch("reports.embeddings.installed_models", return_value=["qwen2.5:3b"]):
            call_command("evaluate_ai", "general", general_questions=path, out=tmp, stdout=out)
        self.assertIn("一般能力", out.getvalue())
        self.assertIn("全部通過", out.getvalue())
        self.assertTrue(list(Path(tmp).glob("*_general_qwen2.5-3b.csv")))

    def test_default_general_file_loads(self):
        self.assertGreaterEqual(len(questions.load("general")), 15)
