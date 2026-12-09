"""題庫與單元管理（僅限老師）。"""
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app import schemas
from app.database import get_db
from app.models import Question, QuestionOption, Unit
from app.security import require_teacher
from app.services.csv_import import CsvFormatError
from app.services.question_import import TEMPLATE_ROWS, parse_questions_csv, question_to_row, to_csv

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


# ---------- 題庫 CSV 匯入／匯出 ----------
MAX_UPLOAD_BYTES = 2_000_000


def _csv_response(text: str, filename: str) -> Response:
    return Response(content=text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/questions/import/template")
def question_template():
    return _csv_response(to_csv(TEMPLATE_ROWS), "question_template.csv")


@router.get("/questions/export.csv")
def export_questions(unit_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(Question).options(selectinload(Question.options), selectinload(Question.unit)) \
        .order_by(Question.unit_id, Question.id)
    if unit_id is not None:
        stmt = stmt.where(Question.unit_id == unit_id)
    return _csv_response(to_csv([question_to_row(q, q.unit.name) for q in db.scalars(stmt)]), "questions.csv")


async def _analyze_import(file: UploadFile, db: Session) -> dict:
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "檔案過大（上限 2 MB）")
    try:
        valid, errors = parse_questions_csv(raw)
    except CsvFormatError as exc:
        raise HTTPException(400, str(exc))
    units = {u.name: u for u in db.scalars(select(Unit))}
    existing = {(q.unit_id, q.stem.strip()) for q in db.scalars(select(Question))}
    seen: dict[tuple[str, str], int] = {}
    rows = []
    for item in valid:
        key = (item["unit_name"], item["payload"]["stem"].strip())
        unit = units.get(item["unit_name"])
        if key in seen:
            action = "duplicate_in_file"
        elif unit and (unit.id, key[1]) in existing:
            action = "duplicate"
        else:
            action = "create"
            seen[key] = item["row"]
        rows.append({**item, "action": action})
    new_units = sorted({r["unit_name"] for r in rows if r["action"] == "create" and r["unit_name"] not in units})
    return {"rows": rows, "errors": errors, "units": units, "new_units": new_units}


def _summary(result: dict) -> dict:
    rows = result["rows"]
    return {
        "create_count": sum(r["action"] == "create" for r in rows),
        "duplicate_count": sum(r["action"] != "create" for r in rows),
        "new_units": result["new_units"],
        "errors": result["errors"],
        "rows": [
            {"row": r["row"], "unit_name": r["unit_name"], "type": r["payload"]["type"],
             "difficulty": r["payload"]["difficulty"], "stem": r["payload"]["stem"][:80], "action": r["action"]}
            for r in rows
        ],
    }


@router.post("/questions/import/preview")
async def import_preview(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """只檢查不寫入。與題庫中「同單元、同題幹」的題目視為重複，匯入時略過。"""
    return _summary(await _analyze_import(file, db))


@router.post("/questions/import/commit")
async def import_commit(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """有任何錯誤列就整批不匯入。重複題目略過不算錯誤。"""
    result = await _analyze_import(file, db)
    if result["errors"]:
        raise HTTPException(422, {"message": "檔案有錯誤，未匯入任何題目", "errors": result["errors"]})
    units = result["units"]
    max_order = max((u.sort_order for u in units.values()), default=-1)
    for name in result["new_units"]:
        max_order += 1
        units[name] = Unit(name=name, sort_order=max_order)
        db.add(units[name])
    db.flush()
    created = 0
    for r in result["rows"]:
        if r["action"] != "create":
            continue
        body = schemas.QuestionIn(**{**r["payload"], "unit_id": units[r["unit_name"]].id})
        question = Question(**body.model_dump(exclude={"options"}))
        question.options = _build_options(body)
        db.add(question)
        created += 1
    db.commit()
    return {"created": created, "skipped": sum(r["action"] != "create" for r in result["rows"]),
            "new_units": result["new_units"]}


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
