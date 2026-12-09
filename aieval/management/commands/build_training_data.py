"""把核對好的訓練資料轉成 Unsloth 用的 JSONL（每行一條 {"messages": [system, user, assistant]}）。

    python manage.py build_training_data --review /app/private/training/xxx_review.csv \
        --context /app/private/training/xxx_context.jsonl

只用 approved 欄填了 Y 的行；答案用 final_answer（留空就用 draft_answer）。
輸出 train.jsonl（訓練）和 validation.jsonl（約 10%，訓練時檢查有沒有死記）。
"""
import csv
import io
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from aieval import questions, training


class Command(BaseCommand):
    help = "把核對好的訓練資料轉成 train.jsonl 和 validation.jsonl。"

    def add_arguments(self, parser):
        parser.add_argument("--review", required=True, help="核對好的 CSV（Excel 另存為 CSV UTF-8）")
        parser.add_argument("--context", required=True, help="export_training_data 產生的 _context.jsonl")
        parser.add_argument("--val", type=float, default=0.1, help="驗證資料的比例（預設 0.1）")
        parser.add_argument("--out", default="", help="輸出資料夾（預設和 --context 同一個）")
        parser.add_argument("--drop-leaks", action="store_true",
                            help="原文包括評估題目答案頁的資料不用（預設只警告）")

    def handle(self, *args, review, context, val, out, drop_leaks=False, **opt):
        try:
            text = questions.read_text(review)
        except (OSError, questions.QuestionError) as e:
            raise CommandError(str(e))
        rows = list(csv.DictReader(io.StringIO(text)))
        if not rows or "approved" not in rows[0]:
            raise CommandError("核對檔缺少 approved 欄，請用 export_training_data 產生的檔案。")
        try:
            contexts = [json.loads(line) for line in Path(context).read_text(encoding="utf-8").splitlines() if line]
        except (OSError, ValueError) as e:
            raise CommandError(f"讀不到原文檔：{e}")
        # 檢查洩漏：已批准的資料，原文有沒有評估題目的答案頁
        pages, _ = training.eval_pages()
        self.warn_missing_pages()
        approved_ids = {(r.get("id") or "").strip() for r in rows if training.approved(r.get("approved"))}
        leaks = training.find_leaks([c for c in contexts if c["id"] in approved_ids], pages)
        if leaks:
            self.stdout.write(self.style.WARNING(f"注意：{len({l[0] for l in leaks})} 條資料的原文包括評估題目的答案頁"
                                                 "（模型會「見過」評估答案，評估分數可能偏高）："))
            for rid, report, page in leaks:
                self.stdout.write(self.style.WARNING(f"  {rid}：{report} 第 {page} 頁"))
            if drop_leaks:
                bad = {l[0] for l in leaks}
                rows = [r for r in rows if (r.get("id") or "").strip() not in bad]
                self.stdout.write(self.style.WARNING(f"  已略過這 {len(bad)} 條（--drop-leaks）"))
            else:
                self.stdout.write(self.style.WARNING("  要略過這些資料，請加 --drop-leaks"))
        else:
            self.stdout.write("洩漏檢查：沒有發現評估題目的答案頁。")
        try:
            train, valid, skipped = training.build(rows, contexts, val_ratio=val)
        except training.BuildError as e:
            raise CommandError(str(e))

        out_dir = Path(out or Path(context).parent)
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, data in (("train.jsonl", train), ("validation.jsonl", valid)):
            with open(out_dir / name, "w", encoding="utf-8") as f:
                for ex in data:
                    f.write(json.dumps({"messages": ex["messages"]}, ensure_ascii=False) + "\n")
        kinds = {}
        for ex in train + valid:
            kinds[ex["kind"]] = kinds.get(ex["kind"], 0) + 1
        self.stdout.write(self.style.SUCCESS(
            f"完成：訓練 {len(train)} 條、驗證 {len(valid)} 條（答題 {kinds.get('answer', 0)}、"
            f"找不到 {kinds.get('not_found', 0)}）"))
        self.stdout.write(f"  {out_dir / 'train.jsonl'}")
        self.stdout.write(f"  {out_dir / 'validation.jsonl'}")
        for s in skipped:
            self.stdout.write(self.style.WARNING(f"  略過 {s}"))
        if len(train) < 100:
            self.stdout.write(self.style.WARNING("  提示：少於 100 條，訓練效果可能不明顯，建議至少 200 條。"))

    def warn_missing_pages(self):
        ids = training.rows_without_pages()
        if ids:
            self.stdout.write(self.style.WARNING(
                f"注意：評估題目 {', '.join(ids)} 寫了報告但沒有寫頁數，答案頁不會被排除，可能洩漏到訓練資料。"
                "請在 evaluation/reports_questions.csv 的 pages 欄填上答案所在的頁數。"))
