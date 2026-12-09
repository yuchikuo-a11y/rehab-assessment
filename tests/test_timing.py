"""計時與逾時：單元測試 + 透過 API 的情境測試。"""
from datetime import datetime, timedelta

from app.database import SessionLocal
from app.models import ATTEMPT_IN_PROGRESS, Attempt, Exam
from app.services.timing import compute_deadline, should_auto_submit, within_grace

T0 = datetime(2026, 1, 1, 9, 0, 0)


def _exam(duration=30, closes=T0 + timedelta(hours=2)):
    return Exam(duration_minutes=duration, opens_at=T0, closes_at=closes)


def test_deadline_is_start_plus_duration():
    assert compute_deadline(_exam(), T0) == T0 + timedelta(minutes=30)


def test_deadline_capped_by_close_time():
    """晚開始的學生不能超過考試關閉時間。"""
    exam = _exam(closes=T0 + timedelta(minutes=40))
    assert compute_deadline(exam, T0 + timedelta(minutes=20)) == T0 + timedelta(minutes=40)


def test_grace_period():
    a = Attempt(deadline_at=T0, status=ATTEMPT_IN_PROGRESS)
    assert within_grace(a, T0 + timedelta(seconds=30), 30)
    assert not within_grace(a, T0 + timedelta(seconds=31), 30)
    assert not should_auto_submit(a, T0 + timedelta(seconds=30), 30)
    assert should_auto_submit(a, T0 + timedelta(seconds=31), 30)


def _move_deadline(attempt_id, seconds_ago):
    from app.models import utcnow
    with SessionLocal() as db:
        a = db.get(Attempt, attempt_id)
        a.deadline_at = utcnow() - timedelta(seconds=seconds_ago)
        db.commit()


def _first_choice_payload(view):
    item = next(i for i in view["items"] if i["type"] == "single")
    return {"exam_question_id": item["exam_question_id"], "selected": [item["options"][0]["id"]]}


def test_save_rejected_after_grace(client, seeded):
    s = seeded["students"]["S001"]
    view = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=s).json()
    payload = _first_choice_payload(view)
    assert client.put(f"/api/student/attempts/{view['attempt_id']}/answers", json=payload, headers=s).status_code == 200

    _move_deadline(view["attempt_id"], seconds_ago=10)  # 截止後 10 秒：仍在緩衝期內
    assert client.put(f"/api/student/attempts/{view['attempt_id']}/answers", json=payload, headers=s).status_code == 200

    _move_deadline(view["attempt_id"], seconds_ago=120)  # 超過緩衝期
    r = client.put(f"/api/student/attempts/{view['attempt_id']}/answers", json=payload, headers=s)
    assert r.status_code == 409


def test_expired_attempt_auto_submitted_with_saved_answers(client, seeded, teacher):
    """學生斷線沒交卷：下一次讀取時以已儲存的答案自動交卷。"""
    s = seeded["students"]["S001"]
    view = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=s).json()
    client.put(f"/api/student/attempts/{view['attempt_id']}/answers", json=_first_choice_payload(view), headers=s)
    _move_deadline(view["attempt_id"], seconds_ago=120)

    rows = client.get(f"/api/grading/exams/{seeded['exam']['id']}/attempts", headers=teacher).json()["attempts"]
    row = next(r for r in rows if r["student_no"] == "S001")
    assert row["auto_submitted"] is True
    assert row["status"] == "graded"  # 簡答空白 → 0 分，全卷自動完成評分
    assert row["submitted_at"] is not None

    detail = client.get(f"/api/grading/attempts/{view['attempt_id']}", headers=teacher).json()
    assert len(detail["items"]) == 4
    assert all(i["answer_id"] is not None for i in detail["items"])  # 未作答題也補上紀錄


def test_restart_keeps_original_deadline(client, seeded):
    s = seeded["students"]["S002"]
    first = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=s).json()
    again = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=s).json()
    assert first["attempt_id"] == again["attempt_id"]
    assert first["deadline_at"] == again["deadline_at"]


def test_cannot_start_outside_window(client, seeded, teacher):
    client.post(f"/api/exams/{seeded['exam']['id']}/close", headers=teacher)
    r = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=seeded["students"]["S001"])
    assert r.status_code == 409


def test_teacher_close_submits_in_progress(client, seeded, teacher):
    s = seeded["students"]["S001"]
    view = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=s).json()
    client.post(f"/api/exams/{seeded['exam']['id']}/close", headers=teacher)
    got = client.get(f"/api/student/attempts/{view['attempt_id']}", headers=s).json()
    assert got["auto_submitted"] is True and got["items"] == []
