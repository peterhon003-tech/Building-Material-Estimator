"""把 estimator 的大測試檔和配方檔分拆成資料夾。

  estimator/tests.py + test_features.py  →  estimator/tests/test_*.py（按功能分組）
  estimator/seed*.py                     →  estimator/seeds/*.py

可以執行多次：第二次只會搬動新出現的 estimator/test_*.py（例如合併分支後）。

用法（在 C:\\fireboard，先 commit 所有改動）：
    uv run --python 3.12 tools\\split_estimator.py            只檢查，列出會做甚麼
    uv run --python 3.12 tools\\split_estimator.py --apply    真正分拆

只用 Python 標準庫。程式碼內容不變，只是搬到新檔案、更新 import：
  - 測試數目分拆前後必須相同，否則不會寫入任何檔案
  - 不認識的測試 class 放入 test_misc.py，並列出
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EST = ROOT / "estimator"

GROUPS = {
    "test_calc.py": ("計算、面積、單位、排序",
                     ["CalcTests", "AreaTests", "NoRoundUnitTests", "SortingTests"]),
    "test_views.py": ("計價頁、匯出、語言、登入時段、系統類型",
                      ["SeedAndViewTests", "ExportTests", "ViewModeTests", "SystemTypeTests", "LanguageTests",
                       "SessionTests", "AdminCancelButtonTests"]),
    "test_import.py": ("系統管理、Excel 匯入、材料修改紀錄", ["AdminAndImportTests", "MaterialLogTests"]),
    "test_adjust.py": ("臨時調整、更換產品、損耗", ["AdjustTests", "ProductOptionTests", "AdjustWastageTests"]),
    "test_formula.py": ("自訂公式", ["FormulaTests", "ComponentFormulaTests", "FormulaPreviewTests"]),
    "test_security.py": ("登入鎖定、保安事件、活動紀錄", ["LoginLockoutTests", "SecurityEventTests", "ActivityLogTests"]),
    "test_partition.py": ("Partition（Promina、Promat-H）", ["StudPickerTests", "PartitionSystemTests"]),
    "test_membrane.py": ("Ceiling Membrane", ["MembranePickTests", "CeilingMembraneTests"]),
    "test_durasteel.py": ("Durasteel Enclosure", ["DurasteelTests"]),
}
MISC = "test_misc.py"

# 舊模組名稱 → 新模組名稱（長的先換，"seed" 不會誤中 "seed_membrane"）
SEEDS = [("seed_partition", "partition"), ("seed_membrane", "membrane"),
         ("seed_durasteel", "durasteel"), ("seed", "promat_enclosure")]


def rename_seed_imports(text, relative_prefix):
    """estimator.seed_x / .seed_x → estimator.seeds.x / <prefix>seeds.x"""
    for old, new in SEEDS:
        text = re.sub(rf"\bestimator\.{old}\b", f"estimator.seeds.{new}", text)
        text = re.sub(rf"(\bfrom )\.{old}\b", rf"\g<1>{relative_prefix}seeds.{new}", text)
    return text


def one_level_deeper(text):
    """測試搬進 estimator/tests/ 後，"from .x" 要變成 "from ..x"。"""
    return re.sub(r"(^|\s)from \.(?=[A-Za-z_ ])", r"\1from ..", text, flags=re.M)


def count_tests(source):
    tree = ast.parse(source)
    return sum(1 for c in tree.body if isinstance(c, ast.ClassDef)
               for f in c.body if isinstance(f, ast.FunctionDef) and f.name.startswith("test"))


def split(source):
    """→ {檔名: 內容}"""
    lines = source.splitlines(keepends=True)
    tree = ast.parse(source)
    nodes = tree.body
    starts = [min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])]) for n in nodes]
    ends = starts[1:] + [len(lines) + 1]
    first_body = next(i for i, n in enumerate(nodes) if not isinstance(n, (ast.Import, ast.ImportFrom)))
    header = "".join(lines[:starts[first_body] - 1]).rstrip() + "\n"

    classes, common = {}, []          # common: (定義的名稱, 文字)
    for n, s, e in zip(nodes[first_body:], starts[first_body:], ends[first_body:]):
        text = "".join(lines[s - 1:e - 1]).rstrip() + "\n"
        if isinstance(n, ast.ClassDef):
            classes[n.name] = text
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            header += text
        else:
            names = set()
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                names.add(n.name)
            for t in getattr(n, "targets", []) + ([n.target] if isinstance(n, ast.AnnAssign) else []):
                names |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
            common.append((names, text))

    out, used = {}, set()
    groups = dict(GROUPS)
    unknown = [c for c in classes if not any(c in g[1] for g in GROUPS.values())]
    if unknown:
        groups[MISC] = ("其他（未分類）", unknown)
    for fname, (title, names) in groups.items():
        body = [classes[c] for c in names if c in classes]
        if not body:
            continue
        used |= set(names)
        joined = "\n\n".join(body)
        helpers = [t for names_, t in common if any(re.search(rf"\b{re.escape(x)}\b", joined) for x in names_)]
        parts = [f'"""{title}。"""\n', header] + helpers + body
        out[fname] = "\n\n".join(p.rstrip() + "\n" for p in parts)
    return out, unknown


def main():
    apply = "--apply" in sys.argv
    tests_py = EST / "tests.py"
    # estimator/ 直接放着的其他測試檔（例如 test_features.py），一併搬入 tests/
    loose = sorted(p for p in EST.glob("test_*.py"))
    seed_moves = [(EST / f"{old}.py", EST / "seeds" / f"{new}.py") for old, new in SEEDS if (EST / f"{old}.py").exists()]
    if not tests_py.exists() and not loose and not seed_moves:
        sys.exit("沒有需要分拆或搬動的檔案 —— 已經完成。")
    if not (EST / "models.py").exists():
        sys.exit(f"找不到 {EST}。請在 C:\\fireboard 執行。")

    files, unknown, before = {}, [], 0
    if tests_py.exists():
        if any((EST / "tests").glob("test_*.py")):
            sys.exit("estimator/tests.py 和 estimator/tests/ 同時存在，請先檢查。")
        source = tests_py.read_text(encoding="utf-8")
        files, unknown = split(source)
        files = {k: one_level_deeper(rename_seed_imports(v, ".")) for k, v in files.items()}
        before += count_tests(source)
    for p in loose:
        if (EST / "tests" / p.name).exists() or p.name in files:
            sys.exit(f"estimator/tests/{p.name} 已經存在，請先檢查。")
        text = p.read_text(encoding="utf-8")
        files[p.name] = one_level_deeper(rename_seed_imports(text, "."))
        before += count_tests(text)

    after = sum(count_tests(v) for v in files.values())
    print(f"測試數目：搬動前 {before}，搬動後 {after}")
    if before != after:
        sys.exit("數目不同，停止。沒有改動任何檔案。")
    for name, text in sorted(files.items()):
        print(f"  estimator/tests/{name:22} {count_tests(text):4} 個測試")
    if unknown:
        print(f"  未分類（放入 {MISC}）：{', '.join(unknown)}")
    for src, dst in seed_moves:
        print(f"  {src.relative_to(ROOT)} → {dst.relative_to(ROOT)}")

    # 其他引用舊配方模組的 .py 檔
    edits = {}
    skip = {tests_py, Path(__file__).resolve(), *loose}
    for py in ROOT.rglob("*.py"):
        if ".git" in py.parts or py in skip or py.parent.name == "seeds":
            continue
        text = py.read_text(encoding="utf-8")
        new = rename_seed_imports(text, "." if py.parent == EST else "..")
        if new != text:
            edits[py] = new
            print(f"  更新 import：{py.relative_to(ROOT)}")

    if not apply:
        print("\n只是檢查。確認無誤後加 --apply 再執行一次。")
        return

    def write(path, text):
        path.write_text(text, encoding="utf-8", newline="\n")

    (EST / "tests").mkdir(exist_ok=True)        # 可能只剩舊的 __pycache__
    if not (EST / "tests" / "__init__.py").exists():
        write(EST / "tests" / "__init__.py", '"""estimator 的測試，按功能分檔。"""\n')
    for name, text in files.items():
        write(EST / "tests" / name, text)
    if seed_moves:
        (EST / "seeds").mkdir(exist_ok=True)
        if not (EST / "seeds" / "__init__.py").exists():
            write(EST / "seeds" / "__init__.py", '"""各系統的初始配方和所需材料（seed_data 使用）。"""\n')
    for src, dst in seed_moves:
        write(dst, src.read_text(encoding="utf-8"))
        src.unlink()
    for py, text in edits.items():
        write(py, text)
    for p in [tests_py, *loose]:
        if p.exists():
            p.unlink()
    print("\n完成。下一步：docker compose up -d --build，再執行全部測試，數目應該不變。")


if __name__ == "__main__":
    main()
