"""測試共用設定：每個測試使用獨立的暫存 SQLite 資料庫。

必須在匯入 app 之前設定環境變數。
"""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="rehab-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["SECRET_KEY"] = "test-secret"
os.environ["INITIAL_TEACHER_USERNAME"] = "teacher"
os.environ["INITIAL_TEACHER_PASSWORD"] = "pw"
os.environ["AI_GRADING_ENABLED"] = "false"
os.environ["ANTHROPIC_API_KEY"] = ""

from datetime import timedelta  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, engine  # noqa: E402
from app.main import app, init_db  # noqa: E402
from app.models import utcnow  # noqa: E402


@pytest.fixture()
def client():
    from app.services.login_limiter import limiter
    limiter.clear_all()
    Base.metadata.drop_all(engine)
    init_db()
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def teacher(client):
    token = client.post("/api/auth/teacher", json={"username": "teacher", "password": "pw"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def iso(dt):
    return dt.isoformat()


@pytest.fixture()
def seeded(client, teacher):
    """建立一個單元、四種題型各一題、一個班級兩位學生、一份已發布的考試。"""
    unit = client.post("/api/units", json={"name": "推拿手法"}, headers=teacher).json()
    qs = [
        {"unit_id": unit["id"], "type": "single", "difficulty": 1, "stem": "滾法主要使用手的哪個部位？",
         "options": [{"content": "小魚際", "is_correct": True}, {"content": "指尖"}, {"content": "掌心"}],
         "default_points": 2},
        {"unit_id": unit["id"], "type": "multiple", "difficulty": 1, "stem": "下列何者屬於擠壓類手法？",
         "options": [{"content": "按法", "is_correct": True}, {"content": "拿法", "is_correct": True},
                     {"content": "抖法"}], "default_points": 3},
        {"unit_id": unit["id"], "type": "true_false", "difficulty": 1, "stem": "急性扭傷 24 小時內宜熱敷。",
         "options": [{"content": "是"}, {"content": "非", "is_correct": True}], "default_points": 1},
        {"unit_id": unit["id"], "type": "short_answer", "difficulty": 1, "stem": "請列舉推拿的三項禁忌症。",
         "reference_answer": "骨折未癒合、皮膚破損感染、出血性疾病", "rubric": "每答對一項 2 分",
         "default_points": 6},
    ]
    questions = [client.post("/api/questions", json=q, headers=teacher).json() for q in qs]
    cls = client.post("/api/classes", json={"name": "整復一甲", "school_year": "115"}, headers=teacher).json()
    csv_bytes = "學號,姓名\nS001,王小明\nS002,李小華\n".encode("utf-8-sig")
    creds = client.post(f"/api/classes/{cls['id']}/import/commit",
                        files={"file": ("s.csv", csv_bytes, "text/csv")}, headers=teacher).json()["credentials"]
    now = utcnow()
    exam = client.post("/api/exams", headers=teacher, json={
        "title": "期中測驗", "class_id": cls["id"], "duration_minutes": 30,
        "opens_at": iso(now - timedelta(minutes=5)), "closes_at": iso(now + timedelta(hours=2)),
        "rules": [{"unit_id": unit["id"], "difficulty": 1, "count": 4}], "seed": 1,
    }).json()
    client.post(f"/api/exams/{exam['id']}/publish", headers=teacher)
    students = {}
    for c in creds:
        tok = client.post("/api/auth/student", json={"student_no": c["student_no"], "access_code": c["access_code"]}).json()["token"]
        students[c["student_no"]] = {"Authorization": f"Bearer {tok}"}
    return {"unit": unit, "questions": questions, "class": cls, "exam": exam, "students": students}
