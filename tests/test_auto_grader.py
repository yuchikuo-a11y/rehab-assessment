from app.services.auto_grader import grade_objective

SINGLE = {"type": "single", "options": [
    {"id": 1, "is_correct": True}, {"id": 2, "is_correct": False}, {"id": 3, "is_correct": False}]}
MULTI = {"type": "multiple", "options": [
    {"id": 1, "is_correct": True}, {"id": 2, "is_correct": True}, {"id": 3, "is_correct": False}]}


def test_single_correct():
    assert grade_objective(SINGLE, {"selected": [1]}, 2) == (2, True)


def test_single_wrong():
    assert grade_objective(SINGLE, {"selected": [2]}, 2) == (0, False)


def test_unanswered_is_zero():
    assert grade_objective(SINGLE, {}, 2) == (0, False)
    assert grade_objective(SINGLE, {"selected": []}, 2) == (0, False)


def test_multiple_all_or_nothing():
    assert grade_objective(MULTI, {"selected": [2, 1]}, 3) == (3, True)
    assert grade_objective(MULTI, {"selected": [1]}, 3) == (0, False)          # 少選
    assert grade_objective(MULTI, {"selected": [1, 2, 3]}, 3) == (0, False)    # 多選


def test_question_without_correct_option_never_scores():
    broken = {"type": "single", "options": [{"id": 1, "is_correct": False}]}
    assert grade_objective(broken, {"selected": []}, 1) == (0, False)
