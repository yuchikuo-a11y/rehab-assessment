"""依單元與難度隨機組卷，並把題目存成快照。"""
import random

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Exam, ExamQuestion, Question, Unit

DIFFICULTY_LABEL = {1: "易", 2: "中", 3: "難"}


class BuildError(ValueError):
    pass


def snapshot_question(q: Question) -> dict:
    return {
        "type": q.type,
        "unit_id": q.unit_id,
        "unit_name": q.unit.name,
        "difficulty": q.difficulty,
        "stem": q.stem,
        "options": [
            {"id": o.id, "label": o.label, "content": o.content, "is_correct": o.is_correct}
            for o in q.options
        ],
        "reference_answer": q.reference_answer,
        "rubric": q.rubric,
        "explanation": q.explanation,
    }


def pick_questions(db: Session, rules: list[dict], question_ids: list[int], rng: random.Random) -> list[Question]:
    """回傳組卷題目。題數不足時列出所有缺口後一次報錯。"""
    base = select(Question).options(selectinload(Question.options), selectinload(Question.unit))
    chosen: list[Question] = []
    chosen_ids: set[int] = set()

    if question_ids:
        found = {q.id: q for q in db.scalars(base.where(Question.id.in_(question_ids)))}
        missing = [qid for qid in question_ids if qid not in found]
        if missing:
            raise BuildError(f"找不到題目：{missing}")
        inactive = [qid for qid in question_ids if not found[qid].is_active]
        if inactive:
            raise BuildError(f"題目已停用：{inactive}")
        for qid in question_ids:
            if qid not in chosen_ids:
                chosen.append(found[qid])
                chosen_ids.add(qid)

    shortages = []
    for rule in rules:
        stmt = base.where(
            Question.is_active.is_(True),
            Question.unit_id == rule["unit_id"],
            Question.difficulty == rule["difficulty"],
        )
        if rule.get("type"):
            stmt = stmt.where(Question.type == rule["type"])
        pool = [q for q in db.scalars(stmt.order_by(Question.id)) if q.id not in chosen_ids]
        if len(pool) < rule["count"]:
            unit = db.get(Unit, rule["unit_id"])
            unit_name = unit.name if unit else f"#{rule['unit_id']}"
            shortages.append(
                f"{unit_name}／{DIFFICULTY_LABEL[rule['difficulty']]}"
                f"{'／' + rule['type'] if rule.get('type') else ''}：需要 {rule['count']} 題，可用 {len(pool)} 題"
            )
            continue
        for q in rng.sample(pool, rule["count"]):
            chosen.append(q)
            chosen_ids.add(q.id)

    if shortages:
        raise BuildError("題庫題數不足：" + "；".join(shortages))
    if not chosen:
        raise BuildError("沒有選到任何題目")
    return chosen


def build_exam_questions(exam: Exam, questions: list[Question]) -> None:
    exam.questions = [
        ExamQuestion(
            source_question_id=q.id,
            position=i,
            points=q.default_points,
            snapshot=snapshot_question(q),
        )
        for i, q in enumerate(questions, start=1)
    ]


def personal_order(exam: Exam, rng: random.Random) -> dict:
    """為單一學生產生題目與選項順序。是非題選項不打亂（是／非順序固定較直覺）。"""
    eq_ids = [eq.id for eq in exam.questions]
    if exam.shuffle_questions:
        rng.shuffle(eq_ids)
    options: dict[str, list[int]] = {}
    for eq in exam.questions:
        opt_ids = [o["id"] for o in eq.snapshot.get("options", [])]
        if exam.shuffle_options and eq.snapshot["type"] != "true_false":
            rng.shuffle(opt_ids)
        options[str(eq.id)] = opt_ids
    return {"questions": eq_ids, "options": options}
