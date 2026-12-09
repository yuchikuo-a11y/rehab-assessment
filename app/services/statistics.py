"""成績統計：平均、標準差、分布、答對率、鑑別度、單元與難度掌握度。

只納入「已評分」（所有題目都有最終分數）的作答。
"""
import math
import statistics as st
from collections import defaultdict

from app.models import ATTEMPT_GRADED, Attempt, Exam


def describe(scores: list[float]) -> dict:
    if not scores:
        return {"count": 0, "mean": None, "median": None, "stdev": None, "max": None, "min": None}
    return {
        "count": len(scores),
        "mean": round(st.fmean(scores), 2),
        "median": round(st.median(scores), 2),
        # 母體標準差：這一班就是全體，而非樣本
        "stdev": round(st.pstdev(scores), 2),
        "max": max(scores),
        "min": min(scores),
    }


def distribution(percentages: list[float]) -> list[dict]:
    """以百分比分成 0-9、10-19 ... 90-100 共十級。"""
    buckets = [0] * 10
    for p in percentages:
        buckets[min(9, int(p // 10))] += 1
    return [
        {"range": f"{i * 10}-{i * 10 + 9 if i < 9 else 100}", "count": c}
        for i, c in enumerate(buckets)
    ]


def _ratio(earned: float, possible: float) -> float | None:
    return round(earned / possible, 4) if possible else None


def exam_statistics(exam: Exam, attempts: list[Attempt]) -> dict:
    total_points = sum(eq.points for eq in exam.questions)
    graded = [a for a in attempts if a.status == ATTEMPT_GRADED and a.total_score is not None]
    scores = [a.total_score for a in graded]
    percents = [s / total_points * 100 for s in scores] if total_points else []

    # 鑑別度：依總分排序，取前後各 27%（至少 1 人）
    ranked = sorted(graded, key=lambda a: a.total_score, reverse=True)
    k = max(1, math.ceil(len(ranked) * 0.27)) if ranked else 0
    high = {a.id for a in ranked[:k]}
    low = {a.id for a in ranked[-k:]} if k else set()

    per_q: dict[int, dict] = {eq.id: {"earned": 0.0, "n": 0, "hi": [], "lo": []} for eq in exam.questions}
    unit_acc: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    diff_acc: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
    eq_map = {eq.id: eq for eq in exam.questions}

    for a in graded:
        for ans in a.answers:
            eq = eq_map.get(ans.exam_question_id)
            if eq is None or ans.final_score is None:
                continue
            rate = ans.final_score / eq.points if eq.points else 0
            d = per_q[eq.id]
            d["earned"] += rate
            d["n"] += 1
            if a.id in high:
                d["hi"].append(rate)
            if a.id in low:
                d["lo"].append(rate)
            unit_acc[eq.snapshot["unit_name"]][0] += ans.final_score
            unit_acc[eq.snapshot["unit_name"]][1] += eq.points
            diff_acc[eq.snapshot["difficulty"]][0] += ans.final_score
            diff_acc[eq.snapshot["difficulty"]][1] += eq.points

    questions = []
    for eq in exam.questions:
        d = per_q[eq.id]
        discrimination = None
        if d["hi"] and d["lo"] and len(graded) >= 2:
            discrimination = round(st.fmean(d["hi"]) - st.fmean(d["lo"]), 3)
        questions.append({
            "exam_question_id": eq.id,
            "position": eq.position,
            "type": eq.snapshot["type"],
            "unit_name": eq.snapshot["unit_name"],
            "difficulty": eq.snapshot["difficulty"],
            "stem": eq.snapshot["stem"][:60],
            # 簡答題以「平均得分率」呈現
            "correct_rate": round(d["earned"] / d["n"], 4) if d["n"] else None,
            "discrimination": discrimination,
        })

    return {
        "exam_id": exam.id,
        "title": exam.title,
        "total_points": total_points,
        "attempt_count": len(attempts),
        "graded_count": len(graded),
        "pending_review_count": sum(1 for a in attempts if a.status != ATTEMPT_GRADED and a.submitted_at),
        "summary": describe(scores),
        "distribution": distribution(percents),
        "questions": questions,
        "by_unit": [
            {"unit_name": name, "rate": _ratio(e, p)} for name, (e, p) in sorted(unit_acc.items())
        ],
        "by_difficulty": [
            {"difficulty": dif, "rate": _ratio(e, p)} for dif, (e, p) in sorted(diff_acc.items())
        ],
    }
