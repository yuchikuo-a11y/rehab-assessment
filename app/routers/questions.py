"""題庫與單元管理（僅限老師）。"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app import schemas
from app.database import get_db
from app.models import Question, QuestionOption, Unit
from app.security import require_teacher

router = APIRouter(prefix="/api", tags=["題庫"], dependencies=[Depends(require_teacher)])

LABELS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


# ---------- 單元 ----------
@router.get("/units", response_model=list[schemas.UnitOut])
def list_units(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Question.unit_id, func.count()).group_by(Question.unit_id)).all())
    units = db.scalars(select(Unit).order_by(Unit.sort_order, Unit.id)).all()
    return [schemas.UnitOut.model_validate(u).model_copy(update={"question_count": counts.get(u.id, 0)}) for u in units]


@router.post("/units", response_model=schemas.UnitOut, status_code=201)
def create_unit(body: schemas.UnitIn, db: Session = Depends(get_db)):
    unit = Unit(**body.model_dump())
    db.add(unit)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "單元名稱已存在")
    return unit


@router.put("/units/{unit_id}", response_model=schemas.UnitOut)
def update_unit(unit_id: int, body: schemas.UnitIn, db: Session = Depends(get_db)):
    unit = db.get(Unit, unit_id) or _404("單元")
    for k, v in body.model_dump().items():
        setattr(unit, k, v)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "單元名稱已存在")
    return unit


@router.delete("/units/{unit_id}", status_code=204)
def delete_unit(unit_id: int, db: Session = Depends(get_db)):
    unit = db.get(Unit, unit_id) or _404("單元")
    if db.scalar(select(func.count()).where(Question.unit_id == unit_id)):
        raise HTTPException(409, "此單元仍有題目，請先移動或刪除題目")
    db.delete(unit)
    db.commit()


# ---------- 題目 ----------
@router.get("/questions", response_model=list[schemas.QuestionOut])
def list_questions(
    unit_id: int | None = None,
    difficulty: int | None = Query(None, ge=1, le=3),
    type: str | None = None,
    active: bool | None = None,
    q: str | None = None,
    db: Session = Depends(get_db),
):
    stmt = select(Question).options(selectinload(Question.options)).order_by(Question.unit_id, Question.id)
    if unit_id is not None:
        stmt = stmt.where(Question.unit_id == unit_id)
    if difficulty is not None:
        stmt = stmt.where(Question.difficulty == difficulty)
    if type:
        stmt = stmt.where(Question.type == type)
    if active is not None:
        stmt = stmt.where(Question.is_active.is_(active))
    if q:
        stmt = stmt.where(Question.stem.contains(q))
    return db.scalars(stmt).all()


@router.get("/questions/{question_id}", response_model=schemas.QuestionOut)
def get_question(question_id: int, db: Session = Depends(get_db)):
    return db.get(Question, question_id) or _404("題目")


@router.post("/questions", response_model=schemas.QuestionOut, status_code=201)
def create_question(body: schemas.QuestionIn, db: Session = Depends(get_db)):
    db.get(Unit, body.unit_id) or _404("單元")
    question = Question(**body.model_dump(exclude={"options"}))
    question.options = _build_options(body)
    db.add(question)
    db.commit()
    return question


@router.put("/questions/{question_id}", response_model=schemas.QuestionOut)
def update_question(question_id: int, body: schemas.QuestionIn, db: Session = Depends(get_db)):
    """修改題庫不影響已組好的試卷（試卷使用快照）。"""
    question = db.get(Question, question_id) or _404("題目")
    db.get(Unit, body.unit_id) or _404("單元")
    for k, v in body.model_dump(exclude={"options"}).items():
        setattr(question, k, v)
    question.options = _build_options(body)
    db.commit()
    return question


@router.delete("/questions/{question_id}", status_code=204)
def delete_question(question_id: int, db: Session = Depends(get_db)):
    """刪除題目。已用於試卷的題目仍保有快照，成績與統計不受影響。"""
    question = db.get(Question, question_id) or _404("題目")
    db.delete(question)
    db.commit()


def _build_options(body: schemas.QuestionIn) -> list[QuestionOption]:
    return [
        QuestionOption(label=LABELS[i], content=o.content, is_correct=o.is_correct, sort_order=i)
        for i, o in enumerate(body.options)
    ]


def _404(what: str):
    raise HTTPException(404, f"找不到{what}")
