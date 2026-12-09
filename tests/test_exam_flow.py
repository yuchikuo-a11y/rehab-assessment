"""完整流程：組卷 → 作答 → 自動評分 → 老師覆核 → 統計。"""
from datetime import timedelta

from app.models import utcnow
from tests.conftest import iso


def _answer_all_correct(client, view, s, short_text="骨折未癒合、皮膚破損、出血性疾病"):
    """依題幹找出正解作答（測試用：從老師端取得正解）。"""
    for item in view["items"]:
        payload = {"exam_question_id": item["exam_question_id"]}
        if item["type"] == "short_answer":
            payload["text"] = short_text
        else:
            payload["selected"] = item["_correct"]
        r = client.put(f"/api/student/attempts/{view['attempt_id']}/answers", json=payload, headers=s)
        assert r.status_code == 200, r.text


def _attach_correct(client, teacher, exam_id, view):
    detail = client.get(f"/api/exams/{exam_id}", headers=teacher).json()
    correct = {q["id"]: [o["id"] for o in q["snapshot"]["options"] if o["is_correct"]] for q in detail["questions"]}
    for item in view["items"]:
        item["_correct"] = correct[item["exam_question_id"]]


def test_full_flow(client, seeded, teacher):
    exam_id = seeded["exam"]["id"]
    s1, s2 = seeded["students"]["S001"], seeded["students"]["S002"]

    # 學生看到的試卷不含正解
    v1 = client.post(f"/api/student/exams/{exam_id}/start", headers=s1).json()
    assert len(v1["items"]) == 4
    assert all("is_correct" not in o for i in v1["items"] for o in i["options"])
    assert "rubric" not in str(v1)

    _attach_correct(client, teacher, exam_id, v1)
    _answer_all_correct(client, v1, s1)
    r = client.post(f"/api/student/attempts/{v1['attempt_id']}/submit", headers=s1).json()
    assert r["status"] == "submitted" and r["total_score"] is None  # 簡答尚未覆核

    # S002 只交白卷
    v2 = client.post(f"/api/student/exams/{exam_id}/start", headers=s2).json()
    r2 = client.post(f"/api/student/attempts/{v2['attempt_id']}/submit", headers=s2).json()
    assert r2["status"] == "graded" and r2["total_score"] == 0  # 簡答空白自動 0 分

    # 重複交卷不出錯
    assert client.post(f"/api/student/attempts/{v1['attempt_id']}/submit", headers=s1).status_code == 200

    # 交卷後不能再改答案
    item = v1["items"][0]
    assert client.put(f"/api/student/attempts/{v1['attempt_id']}/answers",
                      json={"exam_question_id": item["exam_question_id"], "selected": [], "text": ""},
                      headers=s1).status_code == 409

    # 老師覆核簡答
    queue = client.get(f"/api/grading/exams/{exam_id}/review-queue", headers=teacher).json()
    pending = [a for a in queue["questions"][0]["answers"] if not a["reviewed"]]
    assert len(pending) == 1
    over = client.put(f"/api/grading/answers/{pending[0]['answer_id']}", json={"final_score": 99}, headers=teacher)
    assert over.status_code == 422
    done = client.put(f"/api/grading/answers/{pending[0]['answer_id']}", json={"final_score": 6}, headers=teacher).json()
    assert done["attempt_status"] == "graded" and done["attempt_total"] == 12  # 2 + 3 + 1 + 6

    # 統計
    stats = client.get(f"/api/stats/exams/{exam_id}", headers=teacher).json()
    assert stats["graded_count"] == 2
    assert stats["summary"]["mean"] == 6 and stats["summary"]["max"] == 12
    assert sum(b["count"] for b in stats["distribution"]) == 2
    assert all(q["correct_rate"] == 0.5 for q in stats["questions"])
    assert all(q["discrimination"] == 1.0 for q in stats["questions"])

    # 學生看到自己的分數
    mine = client.get("/api/student/exams", headers=s1).json()
    assert mine[0]["total_score"] == 12

    # 成績匯出
    csv_text = client.get(f"/api/stats/exams/{exam_id}/export.csv", headers=teacher).text
    assert "S001" in csv_text and "12" in csv_text


def test_editing_bank_does_not_change_exam(client, seeded, teacher):
    q = seeded["questions"][0]
    body = {k: q[k] for k in ("unit_id", "type", "difficulty", "reference_answer", "rubric", "explanation",
                              "default_points", "is_active")}
    body["stem"] = "已修改的題幹"
    body["options"] = [{"content": o["content"], "is_correct": o["is_correct"]} for o in q["options"]]
    client.put(f"/api/questions/{q['id']}", json=body, headers=teacher)
    client.delete(f"/api/questions/{seeded['questions'][1]['id']}", headers=teacher)
    detail = client.get(f"/api/exams/{seeded['exam']['id']}", headers=teacher).json()
    stems = [x["snapshot"]["stem"] for x in detail["questions"]]
    assert "已修改的題幹" not in stems and len(stems) == 4


def test_build_reports_shortage(client, seeded, teacher):
    now = utcnow()
    r = client.post("/api/exams", headers=teacher, json={
        "title": "x", "class_id": seeded["class"]["id"], "duration_minutes": 10,
        "opens_at": iso(now), "closes_at": iso(now + timedelta(hours=1)),
        "rules": [{"unit_id": seeded["unit"]["id"], "difficulty": 3, "count": 2}],
    })
    assert r.status_code == 422 and "題數不足" in r.json()["detail"]


def test_permissions(client, seeded, teacher):
    s = seeded["students"]["S001"]
    assert client.get("/api/questions", headers=s).status_code == 403
    assert client.get("/api/questions").status_code == 401
    assert client.get("/api/student/exams", headers=teacher).status_code == 403
    # 學生不能讀別人的作答
    v = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=seeded["students"]["S002"]).json()
    assert client.get(f"/api/student/attempts/{v['attempt_id']}", headers=s).status_code == 404


def test_single_choice_rejects_multiple_selections(client, seeded):
    s = seeded["students"]["S001"]
    v = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=s).json()
    item = next(i for i in v["items"] if i["type"] == "single")
    r = client.put(f"/api/student/attempts/{v['attempt_id']}/answers", headers=s,
                   json={"exam_question_id": item["exam_question_id"], "selected": [o["id"] for o in item["options"]]})
    assert r.status_code == 422
