# 用 Claude Code 開發新功能

1. 在 `C:\fireboard` 開 Claude Code。它會自動讀 `CLAUDE.md`（項目規則）。
2. 寫好簡報 `docs/briefs/<名稱>.md`（範本：`docs/briefs/_template.md`）。
3. 對 Claude Code 說：

   > 按 docs/briefs/<名稱>.md 開始：先用 architect agent 寫設計，存到 docs/design/<名稱>.md，然後停下等我確認。

4. 確認設計後說：

   > 設計已確認。用 coder agent 在 feature/<名稱> 分支開發，完成後用 reviewer agent 檢查，結果存到 docs/reviews/<名稱>.md，然後停下。

5. 看檢查結果，決定修改還是 commit、合併。commit 和合併由你做。

三個角色的設定在 `.claude/agents/`：
- `architect`：只讀，寫設計
- `coder`：在 feature 分支寫程式和測試
- `reviewer`：只讀 + 跑測試，寫檢查結果，不可改程式
