"""解析與驗證學生名單 CSV。

欄位（標題列必填，中英文皆可）：
    學號 / student_no   必填
    姓名 / name         必填
    班級 / class        選填；若填寫，必須與匯入目標班級名稱相同，避免匯錯檔
    登入代碼 / access_code  選填；老師自訂代碼（6–32 碼英數字）。留空則新學生隨機產生、舊學生沿用原代碼
"""
import csv
import io
import re

from app.security import normalize_access_code

HEADER_ALIASES = {
    "學號": "student_no", "student_no": "student_no", "studentno": "student_no",
    "姓名": "name", "name": "name",
    "班級": "class", "class": "class",
    "登入代碼": "code", "代碼": "code", "access_code": "code", "accesscode": "code",
}
STUDENT_NO_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
MAX_ROWS = 2000


class CsvFormatError(ValueError):
    pass


def decode_bytes(raw: bytes) -> str:
    """依序嘗試 UTF-8（含 BOM）與 Big5（cp950，Windows 版 Excel 常見）。"""
    for encoding in ("utf-8-sig", "cp950"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise CsvFormatError("無法辨識檔案編碼，請另存為 UTF-8 或 Big5 的 CSV")


def parse_students_csv(raw: bytes, class_name: str) -> tuple[list[dict], list[dict]]:
    """回傳 (有效列, 錯誤列)。有效列為 {"row", "student_no", "name"}。"""
    text = decode_bytes(raw)
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise CsvFormatError("檔案是空的")

    columns: dict[str, int] = {}
    for idx, cell in enumerate(header):
        key = HEADER_ALIASES.get(cell.strip().lower().replace(" ", ""))
        if key and key not in columns:
            columns[key] = idx
    missing = [label for key, label in (("student_no", "學號"), ("name", "姓名")) if key not in columns]
    if missing:
        raise CsvFormatError(f"缺少必要欄位：{'、'.join(missing)}（第一列須為標題列）")

    def cell(row: list[str], key: str) -> str:
        idx = columns.get(key)
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    valid: list[dict] = []
    errors: list[dict] = []
    seen: dict[str, int] = {}
    for line_no, row in enumerate(reader, start=2):
        if not any(c.strip() for c in row):
            continue  # 略過空白列
        if len(valid) + len(errors) >= MAX_ROWS:
            raise CsvFormatError(f"單次匯入上限 {MAX_ROWS} 列")
        student_no, name, cls = cell(row, "student_no"), cell(row, "name"), cell(row, "class")
        code = cell(row, "code")
        if not student_no:
            errors.append({"row": line_no, "message": "學號空白"})
        elif not STUDENT_NO_PATTERN.match(student_no):
            errors.append({"row": line_no, "message": f"學號「{student_no}」只能包含英數字、底線或減號"})
        elif not name:
            errors.append({"row": line_no, "message": f"學號 {student_no} 的姓名空白"})
        elif len(name) > 64:
            errors.append({"row": line_no, "message": f"學號 {student_no} 的姓名過長"})
        elif cls and cls != class_name:
            errors.append({"row": line_no, "message": f"班級「{cls}」與匯入目標班級「{class_name}」不同"})
        elif code and not _valid_code(code):
            errors.append({"row": line_no, "message": f"學號 {student_no} 的登入代碼須為 6–32 碼英文字母或數字"})
        elif student_no in seen:
            errors.append({"row": line_no, "message": f"學號 {student_no} 與第 {seen[student_no]} 列重複"})
        else:
            seen[student_no] = line_no
            valid.append({"row": line_no, "student_no": student_no, "name": name,
                          "access_code": normalize_access_code(code) if code else ""})
    return valid, errors


def _valid_code(code: str) -> bool:
    try:
        normalize_access_code(code)
        return True
    except ValueError:
        return False
