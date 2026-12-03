"""啟動 MCP 伺服器（stdio）。由 MCP 客戶端（例如 ollmcp）自動執行，不用自己開。

客戶端設定（fireboard_mcp.json）：
    {"mcpServers": {"fireboard": {"command": "docker",
        "args": ["compose", "-f", "C:\\\\fireboard\\\\docker-compose.yml", "exec", "-T",
                 "web", "python", "manage.py", "mcp_server", "--user", "你的帳戶"]}}}
-T：不要分配終端機，令 stdin / stdout 是純粹的資料管道。

權限：工具按 --user 帳戶的權限運作（例如沒有報告權限就不能搜尋報告）。
價錢：預設不提供；要 .env 寫 FB_MCP_ALLOW_PRICES=1，而且帳戶有價錢權限，加上 --prices 才提供。
"""
import json
import logging
import sys

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import translation

from estimator.activity_log import record
from estimator.i18n import ZH_HANT
from mcpserver.protocol import McpServer
from mcpserver.tools import Context, prices_allowed


class Command(BaseCommand):
    help = "啟動 MCP 伺服器（stdio），給 MCP 客戶端（例如 ollmcp）使用。"

    def add_arguments(self, parser):
        parser.add_argument("--user", required=True, help="以哪個帳戶的權限運作")
        parser.add_argument("--prices", action="store_true",
                            help="提供價錢（要 .env 的 FB_MCP_ALLOW_PRICES=1 及帳戶有價錢權限）")

    def handle(self, *args, user, prices=False, **options):
        # stdout 只可以寫 MCP 訊息：所有記錄改寫到 stderr
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
        account = get_user_model().objects.filter(username=user, is_active=True).first()
        if account is None:
            raise CommandError(f"找不到啟用中的帳戶：{user}")
        if prices and not prices_allowed():
            raise CommandError("伺服器不容許 MCP 提供價錢（.env 未寫 FB_MCP_ALLOW_PRICES=1）。")
        translation.activate(ZH_HANT)
        ctx = Context(user=account, allow_prices=prices)

        def on_call(name, arguments, is_error):
            record("mcp_tool", username=account.get_username(),
                   detail=f"{name} {json.dumps(arguments, ensure_ascii=False)}" + (" [error]" if is_error else ""))

        sys.stderr.write(f"fireboard MCP 伺服器已啟動（帳戶 {account.get_username()}，"
                         f"{'包括' if ctx.show_prices else '不包括'}價錢）\n")
        sys.stderr.flush()
        McpServer(ctx, on_call=on_call).serve()
