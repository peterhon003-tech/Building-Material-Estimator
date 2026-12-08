import io
import json
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from estimator.models import ActivityLog, FireSystem

from .matching import (MatchError, match_part, match_system, normalize, parse_area, parse_hours,
                       parse_length_mm)
from .protocol import McpServer
from .tools import Context, ToolError, call_tool

PW = "pw-12345-x"


class RuleTests(TestCase):
    """固定規則：不用資料庫的部分。"""

    def test_normalize(self):
        self.assertEqual(normalize("Ceiling Membrane ２"), "ceilingmembrane2")
        self.assertEqual(normalize("系統二"), "系統2")

    def test_hours(self):
        for value in [2, "2", "2小時", "2 hours", "2hr", "120 min", "120分鐘", "-/120/120", "FRR 120", "兩個鐘", "120"]:
            self.assertEqual(parse_hours(value), 2, value)
        self.assertEqual(parse_hours("4 hours"), 4)
        for bad in ["", "soon", "90 min", "1.5"]:
            with self.assertRaises(MatchError):
                parse_hours(bad)

    def test_length(self):
        for value in [5, "5", "5m", "5米", "5 公尺", "5000", "5000mm", "500cm"]:
            self.assertEqual(parse_length_mm(value), 5000, value)
        self.assertEqual(parse_length_mm("5.2"), 5200)
        self.assertIsNone(parse_length_mm(""))

    def test_area(self):
        self.assertEqual(parse_area("120 m²")[0], Decimal("120.00"))
        self.assertEqual(parse_area(120)[0], Decimal("120.00"))
        area, note = parse_area("1000 平方呎")
        self.assertEqual(area, Decimal("92.90"))
        self.assertIn("平方呎", note)
        self.assertEqual(parse_area(""), (None, ""))
        with self.assertRaises(MatchError):
            parse_area("0")


class MatchingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def sys(self, text, hours, brand=""):
        s = match_system(text, hours, brand)
        return s.get_system_type_display(), s.fire_rating_hours

    def test_membrane_names(self):
        for text in ["天花膜 2", "Ceiling Membrane System 2", "ceiling membrane 2", "天花膜系統二", "membrane #2"]:
            self.assertEqual(self.sys(text, "2小時"), ("Ceiling Membrane System 2", 2), text)

    def test_only_one_system_has_these_hours(self):
        self.assertEqual(self.sys("天花膜", "4 hours"), ("Ceiling Membrane System 3", 4))

    def test_ambiguous_lists_choices(self):
        with self.assertRaisesMessage(MatchError, "Ceiling Membrane System 1、Ceiling Membrane System 2"):
            match_system("天花膜", 2)

    def test_hours_not_available(self):
        with self.assertRaisesMessage(MatchError, "可選：4 小時"):
            match_system("Ceiling Membrane System 3", 2)

    def test_unknown_system_lists_choices(self):
        with self.assertRaisesMessage(MatchError, "Enclosure for Gas Pipe"):
            match_system("防火門", 2)

    def test_gas_pipe_and_ceiling_enclosure(self):
        self.assertEqual(self.sys("煤氣喉", 1, "Promat"), ("Enclosure for Gas Pipe", 1))
        self.assertEqual(self.sys("Promat Enclosure for Ceiling", "1 hour"), ("Enclosure for Ceiling", 1))
        with self.assertRaisesMessage(MatchError, "Enclosure for Ceiling 還是 Enclosure for Gas Pipe"):
            match_system("enclosure", 1)

    def test_two_brands_ask_which(self):
        # Promat 和 Durasteel 都有 Enclosure：沒有寫品牌就要求指明，不會自己猜
        with self.assertRaisesMessage(MatchError, "請指明品牌：Durasteel、Promat"):
            match_system("煤氣喉", 2)
        s = match_system("煤氣喉", 2, "Durasteel")
        self.assertEqual((s.brand, s.system_type, s.fire_rating_hours), ("DURASTEEL", 3, 2))
        self.assertEqual(match_system("杜拉鋼 天花 enclosure", 4).brand, "DURASTEEL")
        self.assertEqual(match_system("天花膜 4", 4).brand, "PROMAT")       # 只有 Promat 有的系統不用指明

    def test_hidden_system_not_matched(self):
        FireSystem.objects.filter(system_type=6).update(active=False)
        with self.assertRaises(MatchError):
            match_system("Ceiling Membrane System 2", 2)

    def test_span_rounds_up_and_limits(self):
        s = match_system("Ceiling Membrane System 2", 2)
        part, notes = match_part(s, span="5.2m")
        self.assertEqual(part.span_mm, 5500)
        self.assertIn("5.2 m 按 5.5 m", notes[0])
        part, notes = match_part(s, span="5")
        self.assertEqual((part.span_mm, notes), (5000, []))
        with self.assertRaisesMessage(MatchError, "最大 6 m"):
            match_part(s, span="7m")
        with self.assertRaisesMessage(MatchError, "要提供 RHS 跨度"):
            match_part(s)

    def test_non_membrane_needs_no_part(self):
        s = match_system("煤氣喉", 2, "Promat")
        self.assertEqual(match_part(s), (None, []))
        # 填了不適用的跨度：照樣計算，但說明已忽略
        self.assertEqual(match_part(s, span="5"), (None, ["Enclosure for Gas Pipe 不需要跨度或牆高，已忽略"]))


class ToolTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("mcp_est", password=PW)
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.plain = User.objects.create_user("mcp_plain", password=PW)

    def test_estimate_text(self):
        text = call_tool(Context(self.estimator), "estimate",
                         {"system": "天花膜 2", "hours": "2小時", "span": "5.2", "area": "120"})
        self.assertIn("Ceiling Membrane System 2 · 2 小時 · 跨度 5.5 m · 面積 120 m²", text)
        self.assertIn("5.2 m 按 5.5 m", text)
        self.assertIn("訂購", text)
        self.assertIn("（不包括價錢）", text)
        self.assertNotIn("HK$", text)

    def test_prices_only_when_allowed_and_permitted(self):
        args = {"system": "Gas Pipe", "hours": 2, "brand": "Promat"}
        self.assertNotIn("HK$", call_tool(Context(self.estimator, allow_prices=False), "estimate", args))
        self.assertIn("HK$", call_tool(Context(self.estimator, allow_prices=True), "estimate", args))
        self.assertNotIn("HK$", call_tool(Context(self.plain, allow_prices=True), "estimate", args))

    def test_missing_and_bad_arguments(self):
        with self.assertRaisesMessage(ToolError, "缺少參數：hours"):
            call_tool(Context(self.estimator), "estimate", {"system": "Gas Pipe"})
        with self.assertRaisesMessage(ToolError, "可以是"):
            call_tool(Context(self.estimator), "estimate", {"system": "天花膜", "hours": 2})

    def test_list_systems(self):
        text = call_tool(Context(self.estimator), "list_systems", {})
        self.assertIn("Ceiling Membrane System 2：2 小時；要提供 RHS 跨度", text)

    @override_settings(FB_REPORTS_ENABLED=True)
    def test_reports_need_permission(self):
        with self.assertRaisesMessage(ToolError, "沒有查看測試報告的權限"):
            call_tool(Context(self.plain), "search_reports", {"query": "span"})
        from reports.embeddings import EmbeddingError
        with mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down")):
            self.assertIn("找不到", call_tool(Context(self.estimator), "search_reports", {"query": "span"}))
        with self.assertRaisesMessage(ToolError, "找不到報告"):
            call_tool(Context(self.estimator), "report_summary", {"report_no": "R00X00"})


class ProtocolTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_superuser("mcp_root", password=PW)

    def run_server(self, *messages, on_call=None):
        stdin = io.BytesIO("\n".join(json.dumps(m, ensure_ascii=False) for m in messages).encode("utf-8") + b"\n")
        stdout = io.BytesIO()
        McpServer(Context(self.user), on_call=on_call).serve(stdin, stdout)
        lines = stdout.getvalue().decode("utf-8").splitlines()
        return [json.loads(line) for line in lines]          # 每一行都一定是 JSON

    def test_handshake_list_and_call(self):
        calls = []
        replies = self.run_server(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "estimate", "arguments": {"system": "Promat 煤氣喉", "hours": "2"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "estimate", "arguments": {"system": "防火門", "hours": "2"}}},
            on_call=lambda *a: calls.append(a),
        )
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4])      # 通知沒有回覆
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", replies[0]["result"]["capabilities"])
        names = [t["name"] for t in replies[1]["result"]["tools"]]
        self.assertEqual(names, ["list_systems", "estimate", "search_reports", "report_summary"])
        self.assertNotIn("handler", replies[1]["result"]["tools"][0])
        self.assertFalse(replies[2]["result"]["isError"])
        self.assertIn("Enclosure for Gas Pipe", replies[2]["result"]["content"][0]["text"])
        self.assertTrue(replies[3]["result"]["isError"])                 # 錯誤交回給 AI，而不是協定錯誤
        self.assertEqual([c[0] for c in calls], ["estimate", "estimate"])

    def test_unknown_version_gets_ours(self):
        r = self.run_server({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999"}})
        self.assertEqual(r[0]["result"]["protocolVersion"], "2025-11-25")

    def test_errors(self):
        stdin = io.BytesIO(b"not json\n")
        stdout = io.BytesIO()
        McpServer(Context(self.user)).serve(stdin, stdout)
        self.assertEqual(json.loads(stdout.getvalue())["error"]["code"], -32700)
        r = self.run_server({"jsonrpc": "2.0", "id": 5, "method": "sampling/createMessage"},
                            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "rm_rf"}},
                            {"jsonrpc": "2.0", "id": 7, "method": "ping"})
        self.assertEqual(r[0]["error"]["code"], -32601)
        self.assertEqual(r[1]["error"]["code"], -32602)
        self.assertEqual(r[2]["result"], {})
        r = self.run_server({"jsonrpc": "2.0", "id": 8, "method": "resources/list"},
                            {"jsonrpc": "2.0", "id": 9, "method": "prompts/list"})
        self.assertEqual((r[0]["result"], r[1]["result"]), ({"resources": []}, {"prompts": []}))

    def test_crash_in_tool_does_not_stop_server(self):
        from . import tools
        with mock.patch.dict(tools.TOOLS[0], {"handler": mock.Mock(side_effect=RuntimeError("boom"))}), \
                self.assertLogs("mcpserver.protocol", "ERROR"):
            r = self.run_server({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_systems"}},
                                {"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(r[0]["error"]["code"], -32603)
        self.assertEqual(r[1]["result"], {})


class CommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("mcp_cmd", password=PW)

    def run_command(self, lines, *args):
        stdin = io.BytesIO(("\n".join(json.dumps(l) for l in lines) + "\n").encode())
        stdout = io.BytesIO()
        with mock.patch("sys.stdin", mock.Mock(buffer=stdin)), mock.patch("sys.stdout", mock.Mock(buffer=stdout)), \
                mock.patch("sys.stderr", io.StringIO()):
            call_command("mcp_server", *args)
        return [json.loads(x) for x in stdout.getvalue().decode().splitlines()]

    def test_command_runs_and_logs(self):
        replies = self.run_command([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": "estimate", "arguments": {"system": "煤氣喉", "hours": 1,
                                                                                  "brand": "Promat"}}}],
                                   "--user", "mcp_cmd")
        self.assertFalse(replies[0]["result"]["isError"])
        log = ActivityLog.objects.get(action="mcp_tool")
        self.assertEqual(log.username, "mcp_cmd")
        self.assertIn("estimate", log.detail)

    def test_unknown_user(self):
        with self.assertRaisesMessage(CommandError, "找不到啟用中的帳戶"):
            call_command("mcp_server", "--user", "nobody")

    @override_settings(FB_MCP_ALLOW_PRICES=False)
    def test_prices_need_server_setting(self):
        with self.assertRaisesMessage(CommandError, "FB_MCP_ALLOW_PRICES"):
            call_command("mcp_server", "--user", "mcp_cmd", "--prices")


class ShortNameTests(TestCase):
    """細模型常只寫板名或填了不適用的參數：伺服器要寬容地理解，並說明忽略了甚麼。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("mcp_short", password=PW)
        cls.user.groups.add(Group.objects.get(name="估價員"))

    def test_board_name_alone_means_partition(self):
        from .matching import _category
        for text in ("Promina", "Promat-H", "promatect-h 2小時"):
            self.assertEqual(_category(normalize(text)), ("partition", ""), text)
        self.assertEqual(_category(normalize("Promat-H 天花膜"))[0], "membrane")      # 寫明類別就照類別
        self.assertIn("請指明", _category(normalize("Promat-H enclosure"))[1])

    def test_ignored_parameters_are_noted(self):
        text = call_tool(Context(self.user), "estimate",
                         {"system": "Gas Pipe", "hours": "2", "wall_height": "4 m", "brand": "Promat"})
        self.assertIn("不需要跨度或牆高，已忽略", text)
        text = call_tool(Context(self.user), "estimate",
                         {"system": "天花膜 2", "hours": "2", "wall_height": "4 m", "span": "5"})
        self.assertIn("牆高不適用於 Ceiling Membrane System 2，已忽略", text)

    def test_tool_descriptions_warn_against_guessing(self):
        from .tools import TOOLS
        props = TOOLS[1]["inputSchema"]["properties"]
        self.assertIn("天花膜", props["system"]["description"])
        self.assertIn("沒有提供就不要填", props["area"]["description"])
        self.assertNotIn("120", props["area"]["description"])
