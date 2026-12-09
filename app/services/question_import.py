"""題庫 CSV 匯入與匯出。

欄位（第一列為標題，順序不拘）：
    單元       必填；不存在的單元會自動建立
    題型       必填：單選、複選、是非、簡答
    難度       必填：易、中、難（或 1、2、3）
    題幹       必填
    選項A … 選項F   選擇題用；是非題可留空，自動使用「是／非」
    正確答案   選擇題必填：A、A,C 或 AC；是非題填 是／非（或 O／X）
    配分       選填，預設 1
    參考答案、評分要點、詳解   選填

匯入與匯出使用同一種格式，可以先匯出、在 Excel 修改後再匯入新題目。
"""
import csv
import io
import re

from pydantic import ValidationError

from app.models import MULTIPLE, SHORT_ANSWER, SINGLE, TRUE_FALSE
from app.schemas import QuestionIn
from app.services.csv_import import CsvFormatError, decode_bytes

OPTION_LETTERS = "ABCDEF"
COLUMNS = (["單元", "題型", "難度", "題幹"] + [f"選項{c}" for c in OPTION_LETTERS]
           + ["正確答案", "配分", "參考答案", "評分要點", "詳解"])
TYPE_ALIASES = {
    "單選": SINGLE, "單選題": SINGLE, "single": SINGLE,
    "複選": MULTIPLE, "複選題": MULTIPLE, "多選": MULTIPLE, "multiple": MULTIPLE,
    "是非": TRUE_FALSE, "是非題": TRUE_FALSE, "true_false": TRUE_FALSE,
    "簡答": SHORT_ANSWER, "簡答題": SHORT_ANSWER, "問答": SHORT_ANSWER, "short_answer": SHORT_ANSWER,
}
TYPE_NAMES = {SINGLE: "單選", MULTIPLE: "複選", TRUE_FALSE: "是非", SHORT_ANSWER: "簡答"}
DIFF_ALIASES = {"易": 1, "簡單": 1, "1": 1, "中": 2, "中等": 2, "2": 2, "難": 3, "困難": 3, "3": 3}
DIFF_NAMES = {1: "易", 2: "中", 3: "難"}
TF_TRUE = {"是", "O", "○", "對", "T", "TRUE", "Y"}
TF_FALSE = {"非", "否", "X", "×", "錯", "F", "FALSE", "N"}
MAX_ROWS = 2000

TEMPLATE_ROWS = [
    ["推拿手法", "單選", "易", "滾法主要以手的哪個部位著力？", "小魚際及掌背尺側", "指尖", "掌根", "拇指指腹", "", "",
     "A", "2", "", "", "滾法以小魚際及掌背尺側吸定於治療部位。"],
    ["推拿手法", "複選", "中", "下列哪些屬於擠壓類手法？", "按法", "拿法", "捏法", "抖法", "", "",
     "A,B,C", "3", "", "", ""],
    ["傷科評估與安全", "是非", "易", "急性扭傷 48 小時內宜熱敷。", "", "", "", "", "", "",
     "非", "1", "", "", "急性期應冰敷以減少腫脹。"],
    ["推拿手法", "簡答", "難", "請列舉三項推拿的禁忌症。", "", "", "", "", "", "",
     "", "6", "骨折未復位、皮膚破損感染、出血性疾病", "每列出一項正確禁忌症給 2 分，最多 6 分", ""],
]


def _norm_header(cell: str) -> str:
    return cell.strip().replace(" ", "").upper()


def parse_questions_csv(raw: bytes) -> tuple[list[dict], list[dict]]:
    """回傳 (有效題目, 錯誤列)。有效題目含 row、unit_name、payload（QuestionIn 欄位，unit_id 待補）。"""
    reader = csv.reader(io.StringIO(decode_bytes(raw)))
    try:
        header = next(reader)
    except StopIteration:
        raise CsvFormatError("檔案是空的")
    index = {}
    for i, cell in enumerate(header):
        key = _norm_header(cell)
        for col in COLUMNS:
            if key == col.upper() and col not in index:
                index[col] = i
    missing = [c for c in ("單元", "題型", "難度", "題幹") if c not in index]
    if missing:
        raise CsvFormatError(f"缺少必要欄位：{'、'.join(missing)}（請使用題庫範本的標題列）")

    def get(row, col):
        i = index.get(col)
        return row[i].strip() if i is not None and i < len(row) else ""

    valid, errors = [], []
    for line_no, row in enumerate(reader, start=2):
        if not any(c.strip() for c in row):
            continue
        if len(valid) + len(errors) >= MAX_ROWS:
            raise CsvFormatError(f"單次匯入上限 {MAX_ROWS} 題")
        try:
            valid.append({"row": line_no, **_parse_row(get, row)})
        except ValueError as exc:
            errors.append({"row": line_no, "message": str(exc)})
    return valid, errors


def _parse_row(get, row) -> dict:
    unit_name = get(row, "單元")
    if not unit_name:
        raise ValueError("單元空白")
    if len(unit_name) > 100:
        raise ValueError("單元名稱過長")
    qtype = TYPE_ALIASES.get(get(row, "題型").lower()) or TYPE_ALIASES.get(get(row, "題型"))
    if not qtype:
        raise ValueError(f"題型「{get(row, '題型')}」無法辨識，請填 單選、複選、是非 或 簡答")
    difficulty = DIFF_ALIASES.get(get(row, "難度"))
    if not difficulty:
        raise ValueError(f"難度「{get(row, '難度')}」無法辨識，請填 易、中 或 難")
    points_text = get(row, "配分") or "1"
    try:
        points = float(points_text)
    except ValueError:
        raise ValueError(f"配分「{points_text}」不是數字")

    answer = get(row, "正確答案").upper().replace("，", ",").replace("、", ",").replace(" ", "")
    options: list[dict] = []
    if qtype == TRUE_FALSE:
        if answer in TF_TRUE or answer == "A":
            correct = 0
        elif answer in TF_FALSE or answer == "B":
            correct = 1
        else:
            raise ValueError(f"是非題的正確答案「{get(row, '正確答案')}」請填 是 或 非")
        labels = [get(row, "選項A") or "是", get(row, "選項B") or "非"]
        options = [{"content": labels[i], "is_correct": i == correct} for i in range(2)]
    elif qtype in (SINGLE, MULTIPLE):
        contents = [get(row, f"選項{c}") for c in OPTION_LETTERS]
        # 允許中間有空白欄，但選項必須連續（A、B、C… 不可跳號）
        last = max((i for i, c in enumerate(contents) if c), default=-1)
        if any(not contents[i] for i in range(last + 1)):
            raise ValueError("選項不可跳號（例如有選項C卻沒有選項B）")
        contents = contents[: last + 1]
        letters = [c for c in re.split(r",", answer) if c] if "," in answer else list(answer)
        if not letters:
            raise ValueError("正確答案空白")
        bad = [c for c in letters if c not in OPTION_LETTERS[: len(contents)]]
        if bad:
            raise ValueError(f"正確答案「{','.join(bad)}」沒有對應的選項")
        options = [{"content": c, "is_correct": OPTION_LETTERS[i] in letters} for i, c in enumerate(contents)]

    payload = {
        "unit_id": 0, "type": qtype, "difficulty": difficulty, "stem": get(row, "題幹"),
        "options": options, "default_points": points,
        "reference_answer": get(row, "參考答案"), "rubric": get(row, "評分要點"), "explanation": get(row, "詳解"),
    }
    try:
        QuestionIn(**payload)
    except ValidationError as exc:
        raise ValueError("；".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())) from None
    return {"unit_name": unit_name, "payload": payload}


def question_to_row(q, unit_name: str) -> list[str]:
    opts = list(q.options)
    if q.type == TRUE_FALSE:
        answer = "是" if opts and opts[0].is_correct else "非"
        contents = ["", ""]
    elif q.type == SHORT_ANSWER:
        answer, contents = "", []
    else:
        answer = ",".join(OPTION_LETTERS[i] for i, o in enumerate(opts) if o.is_correct)
        contents = [o.content for o in opts]
    contents = (contents + [""] * 6)[:6]
    points = f"{q.default_points:g}"
    return ([unit_name, TYPE_NAMES[q.type], DIFF_NAMES[q.difficulty], q.stem] + contents
            + [answer, points, q.reference_answer, q.rubric, q.explanation])


def to_csv(rows: list[list[str]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    w.writerows(rows)
    return "﻿" + buf.getvalue()  # BOM：Excel 開啟中文不亂碼
