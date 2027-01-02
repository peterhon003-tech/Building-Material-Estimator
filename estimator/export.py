"""把計價結果匯出為 Excel。"""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

# (欄名, 闊度, 是否價錢欄, 是否只在有總面積時顯示)
COLUMNS = [
    ("#", 5, False, False), ("項目", 16, False, False), ("材料 / 規格", 30, False, False),
    ("計算方式", 10, False, False), ("計算依據", 36, False, False),
    ("每 m² 用量", 12, False, False), ("單位", 7, False, False),
    ("總用量", 11, False, True), ("訂購數量", 10, False, True),
    ("單價 (HK$)", 12, True, False), ("供應商", 24, True, False), ("價錢日期", 12, True, False),
    ("每 m² 價錢 (HK$)", 16, True, False), ("總價 (HK$)", 16, True, True), ("備註", 34, False, False),
]


def _no_translate(text, **kwargs):
    return text.format(**kwargs) if kwargs else text


def _partition_info(result, t):
    """Partition：牆高、屈服強度、揀選的 stud；Ceiling Membrane：跨度、揀選的 RHS。"""
    part = getattr(result, "partition", None)
    if not part:
        return []
    if result.system.is_vent_duct:
        from .vent_duct import heights, range_text, side_text, widths
        brand = result.system.brand
        rows = [(t("風管闊度 (mm)"), range_text(part.stress, widths(brand))),
                (t("風管高度 (mm)"), range_text(part.height_mm, heights(brand)))]
        if getattr(part, "side", ""):
            rows.append((t("風管火向"), t(side_text(part.side))))
        return rows
    if result.system.is_membrane:
        rows = [(t("RHS 跨度"), f"{part.height_mm} mm")]
        if not getattr(result, "adjusted", False):
            rows.append(("RHS", getattr(result, "rhs", "") or t("材料表沒有合用的 RHS")))
        return rows
    rows = [(t("牆高"), f"{part.height_mm} mm"), (t("Stud 屈服強度"), f"{part.stress} N/mm²")]
    if not getattr(result, "adjusted", False):        # 調整後的 stud 以明細為準
        rows.append((t("Stud"), getattr(result, "stud", "") or t("材料表沒有合用的槽鐵")))
    return rows


def build_calc_xlsx(result, user="", show_prices=True, t=_no_translate, adjusted=False):
    """show_prices=False：不包括任何價錢欄和合計（給沒有價錢權限的用戶）。
    t：翻譯函數（estimator.i18n.tr），令 Excel 內容跟隨介面語言。"""
    has_area = result.area is not None
    cols = [c for c in COLUMNS if (show_prices or not c[2]) and (has_area or not c[3])]
    names = [c[0] for c in cols]
    s = result.system
    wb = Workbook()
    ws = wb.active
    ws.title = t("每 m² 材料及價錢")[:31]

    bold = Font(bold=True)
    title = Font(bold=True, size=14)
    head_fill = PatternFill("solid", fgColor="EEEEEE")
    pending_font = Font(color="9A6700")
    thin = Side(style="thin", color="CCCCCC")
    border = Border(bottom=thin)

    ws.append([t("防火板計價：{name}", name=getattr(result, "label", str(s)))])
    ws["A1"].font = title
    info = [
        ("F.R.R.", s.frr_label),
        (t("測試報告"), s.report_no),
        (t("系統總厚度"), f"{s.overall_thickness_mm} mm" if s.overall_thickness_mm else ""),
        (t("圖則"), s.drawing_ref),
        *_partition_info(result, t),
        *([(t("價錢日期"), result.on_date.isoformat())] if show_prices else []),
        *([(t("總面積"), f"{result.area} m²")] if has_area else []),
        (t("匯出人"), user),
        *([(t("備註"), t("已手動調整（未儲存到系統）"))] if adjusted else []),
    ]
    for k, v in info:
        ws.append([k, v])
        ws.cell(ws.max_row, 1).font = bold
    ws.append([])

    ws.append([t(n) for n in names])
    head_row = ws.max_row
    for c in ws[head_row]:
        c.font = bold
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for l in result.lines:
        values = {
            "#": l.item_no, "項目": l.description, "材料 / 規格": l.material,
            "計算方式": l.method, "計算依據": l.basis,
            "每 m² 用量": float(l.qty) if l.qty is not None else t("待定"), "單位": l.unit,
            "單價 (HK$)": float(l.unit_price) if l.unit_price is not None else t("待提供"),
            "供應商": l.supplier, "價錢日期": l.price_date.isoformat() if l.price_date else "",
            "每 m² 價錢 (HK$)": float(l.cost) if l.cost is not None else None, "備註": l.note,
            "總用量": float(l.total_qty) if l.total_qty is not None else t("待定"),
            "訂購數量": float(l.order_qty) if l.order_qty is not None else "",
            "總價 (HK$)": float(l.total_cost) if l.total_cost is not None else None,
        }
        ws.append([values[n] for n in names])
        r = ws.max_row
        formats = {"每 m² 用量": "0.0000", "單價 (HK$)": "#,##0.00", "每 m² 價錢 (HK$)": "#,##0.00",
                   "總用量": "0.00", "訂購數量": "0.##", "總價 (HK$)": "#,##0.00"}
        for n, fmt in formats.items():
            if n in names:
                ws.cell(r, names.index(n) + 1).number_format = fmt
        is_pending = l.pending if show_prices else l.qty_pending
        for c in ws[r]:
            c.border = border
            c.alignment = Alignment(vertical="top", wrap_text=True)
            if is_pending:
                c.font = pending_font

    first, last = head_row + 1, ws.max_row
    if show_prices:
        cost_col = names.index("每 m² 價錢 (HK$)") + 1
        letter = ws.cell(head_row, cost_col).column_letter
        ws.append([])
        total = [""] * len(names)
        total[1] = t("合計（已計項目）") if has_area else t("每 m² 合計（已計項目）")
        total[cost_col - 1] = f"=SUM({letter}{first}:{letter}{last})"
        ws.append(total)
        total_row = ws.max_row
        ws.cell(total_row, 2).font = bold
        ws.cell(total_row, cost_col).font = bold
        ws.cell(total_row, cost_col).number_format = "#,##0.00"
        if has_area:
            tc = names.index("總價 (HK$)") + 1
            tl = ws.cell(head_row, tc).column_letter
            ws.cell(total_row, tc).value = f"=SUM({tl}{first}:{tl}{last})"
            ws.cell(total_row, tc).font = bold
            ws.cell(total_row, tc).number_format = "#,##0.00"

    pending = result.pending_lines
    if pending:
        label = t("未計入合計（用量或價錢待定）：") if show_prices else t("用量待定：")
        ws.append([])
        ws.append(["", label + "、".join(f"{l.item_no}. {l.description}" for l in pending)])
        ws.cell(ws.max_row, 2).font = pending_font

    for i, w in enumerate([c[1] for c in cols], start=1):
        ws.column_dimensions[ws.cell(head_row, i).column_letter].width = w
    ws.freeze_panes = ws.cell(head_row + 1, 1)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
