"""讀取評估題目（CSV，UTF-8，可以用 Excel 編輯後另存為「CSV UTF-8」）。"""
import csv
import io
import sys
from pathlib import Path

from django.conf import settings

REPORT_COLUMNS = ["id", "mode", "question", "report", "pages", "must_include", "must_not_include",
                  "expect_not_found", "note", "group"]      # group 可以沒有：A / B / C，見 README_eval.txt
MCP_COLUMNS = ["id", "question", "expect_tool", "expect_args", "expect_error", "must_include",
               "must_not_include", "note"]
GENERAL_COLUMNS = ["id", "question", "must_include", "must_not_include", "min_chars", "note"]
DEFAULT_FILES = {"reports": "reports_questions.csv", "mcp": "mcp_questions.csv",
                 "general": "general_questions.csv"}
COLUMNS = {"reports": REPORT_COLUMNS, "mcp": MCP_COLUMNS, "general": GENERAL_COLUMNS}


class QuestionError(ValueError):
    pass


def default_path(suite):
    return Path(settings.BASE_DIR) / "evaluation" / DEFAULT_FILES[suite]


def read_text(path):
    """path = 檔案路徑；「-」= 從 stdin 讀取（docker compose exec -T ... < 檔案）。"""
    if str(path) == "-":
        data = sys.stdin.buffer.read()
    else:
        data = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "cp950", "big5hkscs"):     # Excel 有時存成 Big5
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise QuestionError("看不明白檔案的編碼，請在 Excel 選「CSV UTF-8（逗號分隔）」另存。")


def load(suite, path=None, ids=None):
    columns = COLUMNS[suite]
    text = read_text(path or default_path(suite))
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in ("id", "question") if c not in header]
    if missing:
        raise QuestionError(f"題目檔缺少欄位：{', '.join(missing)}。需要的欄位：{', '.join(columns)}")
    rows, seen = [], set()
    for line_no, raw in enumerate(reader, start=2):
        row = {c: (raw.get(c) or "").strip() for c in columns}
        if not row["question"] or row["id"].startswith("#"):
            continue                                     # 空行、或 id 以 # 開頭 = 暫時不用
        row["id"] = row["id"] or f"L{line_no}"
        if row["id"] in seen:
            raise QuestionError(f"題目編號重複：{row['id']}（第 {line_no} 行）")
        seen.add(row["id"])
        if ids and row["id"] not in ids:
            continue
        rows.append(row)
    return rows
