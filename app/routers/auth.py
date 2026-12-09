from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.models import Student, Teacher
from app.security import (
    Principal, create_token, current_principal, hash_secret, require_teacher, verify_secret,
)

router = APIRouter(prefix="/api/auth", tags=["登入"])


@router.post("/teacher", response_model=schemas.TokenOut)
def teacher_login(body: schemas.TeacherLogin, db: Session = Depends(get_db)):
    teacher = db.scalar(select(Teacher).where(Teacher.username == body.username))
    if not teacher or not verify_secret(body.password, teacher.password_hash):
        raise HTTPException(401, "帳號或密碼錯誤")
    return {"token": create_token("teacher", teacher.id), "role": "teacher", "name": teacher.username}


@router.post("/student", response_model=schemas.TokenOut)
def student_login(body: schemas.StudentLogin, db: Session = Depends(get_db)):
    student = db.scalar(select(Student).where(Student.student_no == body.student_no.strip()))
    code = body.access_code.strip().upper()
    if not student or not student.is_active or not verify_secret(code, student.access_code_hash):
        raise HTTPException(401, "學號或登入代碼錯誤")
    return {"token": create_token("student", student.id), "role": "student", "name": student.name}


@router.get("/me")
def me(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    if p.role == "teacher":
        t = db.get(Teacher, p.id)
        if not t:
            raise HTTPException(401, "請重新登入")
        return {"role": "teacher", "name": t.username}
    s = db.get(Student, p.id)
    if not s or not s.is_active:
        raise HTTPException(401, "請重新登入")
    return {"role": "student", "name": s.name, "student_no": s.student_no}


@router.post("/teacher/password")
def change_password(body: schemas.PasswordChange, p: Principal = Depends(require_teacher),
                    db: Session = Depends(get_db)):
    teacher = db.get(Teacher, p.id)
    if not teacher or not verify_secret(body.current_password, teacher.password_hash):
        raise HTTPException(400, "目前密碼不正確")
    if body.new_password == body.current_password:
        raise HTTPException(400, "新密碼不可與目前密碼相同")
    teacher.password_hash = hash_secret(body.new_password)
    db.commit()
    return {"ok": True}
