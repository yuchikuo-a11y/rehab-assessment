"""AI 評分：以假的回應物件測試解析與防呆，不實際呼叫 API。"""
import json
from types import SimpleNamespace

import pytest

from app.services import ai_grader
from app.services.ai_grader import AIGradingError, build_user_message, clamp_score, parse_response


def fake_response(payload, stop_reason="end_turn"):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(stop_reason=stop_reason, model="claude-opus-5-5",
                           content=[SimpleNamespace(type="text", text=text)])


def test_parse_valid():
    s = parse_response(fake_response({"score": 4, "rationale": "答對兩項", "matched_points": ["骨折"]}), 6)
    assert (s.score, s.rationale, s.matched_points) == (4, "答對兩項", ["骨折"])


@pytest.mark.parametrize("raw,expected", [(9, 6), (-1, 0), (2.3, 2.5), (2.2, 2.0)])
def test_score_clamped_and_rounded(raw, expected):
    assert clamp_score(raw, 6) == expected


def test_refusal_raises():
    with pytest.raises(AIGradingError, match="拒絕"):
        parse_response(fake_response("", stop_reason="refusal"), 6)


def test_bad_json_raises():
    with pytest.raises(AIGradingError):
        parse_response(fake_response("not json"), 6)


def test_prompt_has_no_student_identity():
    msg = build_user_message({"stem": "題目", "rubric": "要點", "reference_answer": "參考"}, "學生答案", 6)
    assert "<student_answer>\n學生答案\n</student_answer>" in msg
    assert "<max_points>6</max_points>" in msg


def test_ai_result_is_only_a_suggestion(client, seeded, teacher, monkeypatch):
    """AI 建議不得寫入最終分數；老師採用後才計入總分。"""
    from app.config import settings
    from app.routers import grading

    monkeypatch.setattr(type(settings), "ai_available", property(lambda self: True))
    monkeypatch.setattr(ai_grader, "suggest_score", lambda snap, text, pts: ai_grader.AISuggestion(
        score=4, rationale="涵蓋兩項", matched_points=["骨折", "皮膚破損"], model="fake"))
    monkeypatch.setattr(grading, "settings", settings)

    s = seeded["students"]["S001"]
    view = client.post(f"/api/student/exams/{seeded['exam']['id']}/start", headers=s).json()
    sa = next(i for i in view["items"] if i["type"] == "short_answer")
    client.put(f"/api/student/attempts/{view['attempt_id']}/answers",
               json={"exam_question_id": sa["exam_question_id"], "text": "骨折、皮膚破損"}, headers=s)
    client.post(f"/api/student/attempts/{view['attempt_id']}/submit", headers=s)  # 背景工作在 TestClient 中同步執行

    queue = client.get(f"/api/grading/exams/{seeded['exam']['id']}/review-queue", headers=teacher).json()
    ans = queue["questions"][0]["answers"][0]
    assert ans["ai_status"] == "done" and ans["ai_suggested_score"] == 4
    assert ans["final_score"] is None
    rows = client.get(f"/api/grading/exams/{seeded['exam']['id']}/attempts", headers=teacher).json()["attempts"]
    assert next(r for r in rows if r["student_no"] == "S001")["total_score"] is None

    r = client.post(f"/api/grading/answers/{ans['answer_id']}/accept-ai", headers=teacher).json()
    assert r["final_score"] == 4 and r["attempt_status"] == "graded"
