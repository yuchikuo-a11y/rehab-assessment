import pytest

from app.services.csv_import import CsvFormatError, parse_students_csv


def test_utf8_bom_with_chinese_headers():
    raw = "﻿學號,姓名\nA01,王小明\n".encode("utf-8")
    valid, errors = parse_students_csv(raw, "甲班")
    assert valid == [{"row": 2, "student_no": "A01", "name": "王小明", "access_code": ""}]
    assert errors == []


def test_big5_encoding():
    raw = "學號,姓名\nA01,陳大文\n".encode("cp950")
    valid, _ = parse_students_csv(raw, "甲班")
    assert valid[0]["name"] == "陳大文"


def test_english_headers_and_blank_lines():
    raw = b"student_no,name\nA01,Amy\n\n,\nA02,Ben\n"
    valid, errors = parse_students_csv(raw, "x")
    assert [v["student_no"] for v in valid] == ["A01", "A02"]
    assert errors == []


def test_row_errors_are_reported_with_line_numbers():
    raw = "學號,姓名,班級\n,無學號\nA 1,空白\nA02,\nA03,甲,乙班\nA04,丁\nA04,重複\n".encode("utf-8")
    valid, errors = parse_students_csv(raw, "甲班")
    assert [v["student_no"] for v in valid] == ["A04"]
    assert [e["row"] for e in errors] == [2, 3, 4, 5, 7]


def test_missing_required_header():
    with pytest.raises(CsvFormatError, match="姓名"):
        parse_students_csv("學號\nA01\n".encode(), "x")


def test_commit_refuses_file_with_errors(client, teacher):
    cls = client.post("/api/classes", json={"name": "甲班"}, headers=teacher).json()
    bad = "學號,姓名\nA01,王\nA01,李\n".encode()
    r = client.post(f"/api/classes/{cls['id']}/import/commit", files={"file": ("a.csv", bad)}, headers=teacher)
    assert r.status_code == 422
    assert client.get(f"/api/classes/{cls['id']}/students", headers=teacher).json() == []


def test_reimport_updates_without_new_code(client, teacher):
    cls = client.post("/api/classes", json={"name": "甲班"}, headers=teacher).json()
    url = f"/api/classes/{cls['id']}/import/commit"
    first = client.post(url, files={"file": ("a.csv", "學號,姓名\nA01,王\n".encode())}, headers=teacher).json()
    assert first["created"] == 1 and len(first["credentials"]) == 1
    preview = client.post(f"/api/classes/{cls['id']}/import/preview",
                          files={"file": ("a.csv", "學號,姓名\nA01,王大\n".encode())}, headers=teacher).json()
    assert preview["update_count"] == 1
    second = client.post(url, files={"file": ("a.csv", "學號,姓名\nA01,王大\n".encode())}, headers=teacher).json()
    assert second == {"created": 0, "updated": 1, "credentials": []}


def test_custom_code_column():
    raw = "學號,姓名,登入代碼\nA01,王,abc12345\nA02,李,\nA03,張,短\n".encode()
    valid, errors = parse_students_csv(raw, "x")
    assert [(v["student_no"], v["access_code"]) for v in valid] == [("A01", "ABC12345"), ("A02", "")]
    assert [e["row"] for e in errors] == [4]


def test_import_with_custom_codes_and_login(client, teacher):
    cls = client.post("/api/classes", json={"name": "甲班"}, headers=teacher).json()
    url = f"/api/classes/{cls['id']}/import/commit"
    raw = "學號,姓名,登入代碼\nA01,王,MYCODE01\nA02,李,\n".encode()
    preview = client.post(f"/api/classes/{cls['id']}/import/preview", files={"file": ("a.csv", raw)}, headers=teacher).json()
    assert [r["has_code"] for r in preview["valid_rows"]] == [True, False]
    assert "MYCODE01" not in str(preview)  # 預覽不回傳代碼明碼
    creds = {c["student_no"]: c["access_code"] for c in client.post(url, files={"file": ("a.csv", raw)}, headers=teacher).json()["credentials"]}
    assert creds["A01"] == "MYCODE01" and len(creds["A02"]) == 6
    assert client.post("/api/auth/student", json={"student_no": "A01", "access_code": "mycode01"}).status_code == 200
    # 重新匯入：有填代碼的更新，沒填的沿用舊代碼
    raw2 = "學號,姓名,登入代碼\nA01,王,NEWCODE1\nA02,李,\n".encode()
    r = client.post(url, files={"file": ("a.csv", raw2)}, headers=teacher).json()
    assert [c["student_no"] for c in r["credentials"]] == ["A01"]
    assert client.post("/api/auth/student", json={"student_no": "A01", "access_code": "MYCODE01"}).status_code == 401
    assert client.post("/api/auth/student", json={"student_no": "A02", "access_code": creds["A02"]}).status_code == 200
