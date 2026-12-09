import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.models import Student, Teacher
from app.security import (
    Principal, create_token, current_principal, hash_secret, require_teacher, verify_secret,
)
from app.services.login_limiter import limiter, lock_message, student_key, teacher_key

router = APIRouter(prefix="/api/auth", tags=["登入"])

# 帳號不存在時也做一次同樣耗時的比對，避免從回應時間猜出哪些學號存在
_DUMMY_HASH = hash_secret(secrets.token_hex(16))


def _check_locked(key: str) -> None:
    seconds = limiter.locked_seconds(key)
    if seconds:
        raise HTTPException(429, lock_message(seconds), headers={"Retry-After": str(seconds)})


def _fail(key: str, message: str) -> None:
    remaining = limiter.record_failure(key)
    if remaining == 0:
        raise HTTPException(429, lock_message(limiter.lock_seconds),
                            headers={"Retry-After": str(limiter.lock_seconds)})
    if remaining <= 2:
        message += f"（再錯 {remaining} 次將暫時鎖定）"
    raise HTTPException(401, message)


@router.post("/teacher", response_model=schemas.TokenOut)
def teacher_login(body: schemas.TeacherLogin, db: Session = Depends(get_db)):
    key = teacher_key(body.username)
    _check_locked(key)
    teacher = db.scalar(select(Teacher).where(Teacher.username == body.username))
    if not verify_secret(body.password, teacher.password_hash if teacher else _DUMMY_HASH) or not teacher:
        _fail(key, "帳號或密碼錯誤")
    limiter.reset(key)
    return {"token": create_token("teacher", teacher.id), "role": "teacher", "name": teacher.username}


@router.post("/student", response_model=schemas.TokenOut)
def student_login(body: schemas.StudentLogin, db: Session = Depends(get_db)):
    key = student_key(body.student_no)
    _check_locked(key)
    student = db.scalar(select(Student).where(Student.student_no == body.student_no.strip()))
    code = body.access_code.strip().upper()
    ok = verify_secret(code, student.access_code_hash if student else _DUMMY_HASH)
    if not ok or not student or not student.is_active:
        _fail(key, "學號或登入代碼錯誤")
    limiter.reset(key)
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
    if not teacher:
        raise HTTPException(401, "請重新登入")
    key = teacher_key(teacher.username)
    _check_locked(key)
    if not verify_secret(body.current_password, teacher.password_hash):
        try:
            _fail(key, "目前密碼不正確")
        except HTTPException as exc:
            if exc.status_code == 401:  # 修改密碼時答錯不應讓前端以為登入過期
                exc.status_code = 400
            raise
    if body.new_password == body.current_password:
        raise HTTPException(400, "新密碼不可與目前密碼相同")
    teacher.password_hash = hash_secret(body.new_password)
    db.commit()
    return {"ok": True}
