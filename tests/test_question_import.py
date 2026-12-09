"""題庫 CSV 匯入、匯出、範本。"""
import pytest

from app.services.csv_import import CsvFormatError
from app.services.question_import import COLUMNS, TEMPLATE_ROWS, parse_questions_csv, to_csv

HEADER = ",".join(COLUMNS)


def csv_bytes(*rows: str, encoding="utf-8-sig") -> bytes:
    return ("\n".join([HEADER, *rows]) + "\n").encode(encoding)


def test_template_parses_cleanly():
    valid, errors = parse_questions_csv(to_csv(TEMPLATE_ROWS).encode("utf-8"))
    assert errors == [] and len(valid) == 4
    single, multi, tf, short = (v["payload"] for v in valid)
    assert [o["is_correct"] for o in single["options"]] == [True, False, False, False]
    assert [o["is_correct"] for o in multi["options"]] == [True, True, True, False]
    assert [(o["content"], o["is_correct"]) for o in tf["options"]] == [("是", False), ("非", True)]
    assert short["options"] == [] and short["default_points"] == 6 and short["rubric"]


def test_answer_formats_and_big5():
    raw = csv_bytes("單元一,複選,難,題目,甲,乙,丙,,,,a、c,2,,,", "單元一,是非,1,題目二,,,,,,,O,,,,",
                    encoding="cp950")
    valid, errors = parse_questions_csv(raw)
    assert errors == []
    assert [o["is_correct"] for o in valid[0]["payload"]["options"]] == [True, False, True]
    assert valid[1]["payload"]["options"][0]["is_correct"] is True and valid[1]["payload"]["difficulty"] == 1


def test_row_errors():
    raw = csv_bytes(
        ",單選,易,題,a,b,,,,,A,,,,",          # 2 單元空白
        "U,選擇,易,題,a,b,,,,,A,,,,",          # 3 題型錯
        "U,單選,很難,題,a,b,,,,,A,,,,",        # 4 難度錯
        "U,單選,易,題,a,b,,,,,C,,,,",          # 5 答案沒有對應選項
        "U,單選,易,題,a,b,,,,,AB,,,,",         # 6 單選卻兩個答案
        "U,單選,易,題,a,,c,,,,A,,,,",          # 7 選項跳號
        "U,是非,易,題,,,,,,,也許,,,,",          # 8 是非答案錯
        "U,單選,易,題,a,b,,,,,A,兩分,,,",       # 9 配分非數字
        "U,單選,易,,a,b,,,,,A,,,,",            # 10 題幹空白
        "U,單選,易,好題,a,b,,,,,A,,,,",         # 11 正確
    )
    valid, errors = parse_questions_csv(raw)
    assert [e["row"] for e in errors] == list(range(2, 11))
    assert [v["row"] for v in valid] == [11]


def test_missing_header():
    with pytest.raises(CsvFormatError, match="題幹"):
        parse_questions_csv("單元,題型,難度\nU,單選,易\n".encode())


def test_import_roundtrip_and_duplicates(client, seeded, teacher):
    template = client.get("/api/questions/import/template", headers=teacher).content
    preview = client.post("/api/questions/import/preview", files={"file": ("q.csv", template)}, headers=teacher).json()
    assert preview["errors"] == [] and preview["create_count"] == 4
    assert preview["new_units"] == ["傷科評估與安全"]  # 推拿手法已存在

    r = client.post("/api/questions/import/commit", files={"file": ("q.csv", template)}, headers=teacher).json()
    assert r == {"created": 4, "skipped": 0, "new_units": ["傷科評估與安全"]}
    # 第二次匯入同一檔案：全部視為重複略過
    again = client.post("/api/questions/import/commit", files={"file": ("q.csv", template)}, headers=teacher).json()
    assert again["created"] == 0 and again["skipped"] == 4

    # 匯出後的檔案可以再解析，且題數一致
    exported = client.get("/api/questions/export.csv", headers=teacher).content
    valid, errors = parse_questions_csv(exported)
    assert errors == [] and len(valid) == len(client.get("/api/questions", headers=teacher).json())


def test_commit_rejects_file_with_errors(client, teacher):
    bad = csv_bytes("U,單選,易,題,a,b,,,,,Z,,,,")
    r = client.post("/api/questions/import/commit", files={"file": ("q.csv", bad)}, headers=teacher)
    assert r.status_code == 422
    assert client.get("/api/questions", headers=teacher).json() == []
    assert client.get("/api/units", headers=teacher).json() == []  # 單元也不會被建立
