import io
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment


def generate_excel_bytes(sheet_title: str, headers: list, rows: list) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]

    header_fill = PatternFill(start_color="0D3B26", end_color="0D3B26", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")

    for row in rows:
        ws.append([str(v) if v is not None else "" for v in row])

    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 42)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
