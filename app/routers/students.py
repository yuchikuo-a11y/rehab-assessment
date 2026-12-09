"""班級、學生、CSV 匯入（僅限老師）。"""
import csv
import io

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.models import Attempt, SchoolClass, Student
from app.security import generate_access_code, hash_secret, normalize_access_code, require_teacher
from app.services.csv_import import CsvFormatError, parse_students_csv
from app.services.login_limiter import limiter, student_key

router = APIRouter(prefix="/api", tags=["班級與學生"], dependencies=[Depends(require_teacher)])

MAX_UPLOAD_BYTES = 1_000_000


@router.get("/classes", response_model=list[schemas.ClassOut])
def list_classes(db: Session = Depends(get_db)):
    counts = dict(db.execute(
        select(Student.class_id, func.count()).where(Student.is_active.is_(True)).group_by(Student.class_id)
    ).all())
    classes = db.scalars(select(SchoolClass).order_by(SchoolClass.school_year.desc(), SchoolClass.name)).all()
    return [schemas.ClassOut.model_validate(c).model_copy(update={"student_count": counts.get(c.id, 0)}) for c in classes]


@router.post("/classes", response_model=schemas.ClassOut, status_code=201)
def create_class(body: schemas.ClassIn, db: Session = Depends(get_db)):
    cls = SchoolClass(**body.model_dump())
    db.add(cls)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "同學年已有相同名稱的班級")
    return cls


@router.get("/classes/{class_id}/students", response_model=list[schemas.StudentOut])
def list_students(class_id: int, include_inactive: bool = False, db: Session = Depends(get_db)):
    stmt = select(Student).where(Student.class_id == class_id).order_by(Student.student_no)
    if not include_inactive:
        stmt = stmt.where(Student.is_active.is_(True))
    return [
        schemas.StudentOut.model_validate(s).model_copy(update={"locked_seconds": limiter.locked_seconds(student_key(s.student_no))})
        for s in db.scalars(stmt)
    ]


@router.post("/students/{student_id}/unlock")
def unlock_student(student_id: int, db: Session = Depends(get_db)):
    """解除學生因登入錯誤過多造成的鎖定（例如被同學故意輸錯鎖住）。"""
    student = db.get(Student, student_id)
    if not student:
        raise HTTPException(404, "找不到學生")
    limiter.reset(student_key(student.student_no))
    return {"ok": True}


async def _read_upload(file: UploadFile) -> bytes:
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "檔案過大（上限 1 MB）")
    return raw


def _parse(db: Session, class_id: int, raw: bytes):
    cls = db.get(SchoolClass, class_id)
    if not cls:
        raise HTTPException(404, "找不到班級")
    try:
        valid, errors = parse_students_csv(raw, cls.name)
    except CsvFormatError as exc:
        raise HTTPException(400, str(exc))
    existing = {
        s.student_no: s
        for s in db.scalars(select(Student).where(Student.student_no.in_([r["student_no"] for r in valid])))
    }
    return cls, valid, errors, existing


@router.post("/classes/{class_id}/import/preview", response_model=schemas.ImportPreview)
async def import_preview(class_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """只檢查不寫入。已存在的學號會更新姓名並移到此班級。"""
    _, valid, errors, existing = _parse(db, class_id, await _read_upload(file))
    for row in valid:
        row["action"] = "update" if row["student_no"] in existing else "create"
        row["has_code"] = bool(row.pop("access_code", ""))  # 預覽不回傳代碼明碼
    return {
        "valid_rows": valid,
        "errors": errors,
        "new_count": sum(r["action"] == "create" for r in valid),
        "update_count": sum(r["action"] == "update" for r in valid),
    }


@router.post("/classes/{class_id}/import/commit", response_model=schemas.ImportResult)
async def import_commit(class_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """有任何錯誤列就整批不匯入，請修正檔案後再送。"""
    _, valid, errors, existing = _parse(db, class_id, await _read_upload(file))
    if errors:
        raise HTTPException(422, {"message": "檔案有錯誤，未匯入任何資料", "errors": errors})
    created, updated, credentials = 0, 0, []
    for row in valid:
        student = existing.get(row["student_no"])
        if student:
            student.name, student.class_id, student.is_active = row["name"], class_id, True
            if row.get("access_code"):  # CSV 有填代碼才更新，沒填就沿用舊代碼
                student.access_code_hash = hash_secret(row["access_code"])
                credentials.append({"student_no": row["student_no"], "name": row["name"],
                                    "access_code": row["access_code"]})
            updated += 1
        else:
            code = row.get("access_code") or generate_access_code()
            db.add(Student(class_id=class_id, student_no=row["student_no"], name=row["name"],
                           access_code_hash=hash_secret(code)))
            credentials.append({"student_no": row["student_no"], "name": row["name"], "access_code": code})
            created += 1
    db.commit()
    return {"created": created, "updated": updated, "credentials": credentials}


@router.post("/students/{student_id}/reset-code")
def reset_access_code(student_id: int, body: schemas.AccessCodeIn | None = None, db: Session = Depends(get_db)):
    """設定學生登入代碼：有填就用老師指定的代碼，留空則隨機產生。舊代碼立即失效。"""
    student = db.get(Student, student_id)
    if not student:
        raise HTTPException(404, "找不到學生")
    if body and body.access_code and body.access_code.strip():
        try:
            code = normalize_access_code(body.access_code)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
    else:
        code = generate_access_code()
    student.access_code_hash = hash_secret(code)
    db.commit()
    limiter.reset(student_key(student.student_no))  # 換了新代碼就解除鎖定
    return {"student_no": student.student_no, "name": student.name, "access_code": code}


@router.post("/classes/{class_id}/reset-codes")
def reset_class_codes(class_id: int, db: Session = Depends(get_db)):
    """重新產生全班代碼並下載 CSV（舊代碼立即失效）。"""
    students = db.scalars(
        select(Student).where(Student.class_id == class_id, Student.is_active.is_(True)).order_by(Student.student_no)
    ).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["學號", "姓名", "登入代碼"])
    for s in students:
        code = generate_access_code()
        s.access_code_hash = hash_secret(code)
        writer.writerow([s.student_no, s.name, code])
    db.commit()
    return Response(
        content="﻿" + buf.getvalue(),  # 加 BOM，Excel 開啟中文才不會亂碼
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="class_{class_id}_codes.csv"'},
    )


@router.delete("/students/{student_id}", status_code=204)
def deactivate_student(student_id: int, db: Session = Depends(get_db)):
    """有作答紀錄的學生只停用不刪除，保留歷史成績。"""
    student = db.get(Student, student_id)
    if not student:
        raise HTTPException(404, "找不到學生")
    if db.scalar(select(func.count()).where(Attempt.student_id == student_id)):
        student.is_active = False
    else:
        db.delete(student)
    db.commit()
