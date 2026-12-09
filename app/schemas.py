"""Pydantic 請求與回應格式。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models import MULTIPLE, QUESTION_TYPES, SHORT_ANSWER, SINGLE, TRUE_FALSE


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- 登入 ----------
class TeacherLogin(BaseModel):
    username: str
    password: str


class StudentLogin(BaseModel):
    student_no: str
    access_code: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


class AccessCodeIn(BaseModel):
    # 留空則由系統隨機產生
    access_code: str | None = None


class TokenOut(BaseModel):
    token: str
    role: str
    name: str


# ---------- 題庫 ----------
class UnitIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    sort_order: int = 0


class UnitOut(ORM):
    id: int
    name: str
    description: str
    sort_order: int
    question_count: int = 0


class OptionIn(BaseModel):
    content: str = Field(min_length=1)
    is_correct: bool = False


class OptionOut(ORM):
    id: int
    label: str
    content: str
    is_correct: bool


class QuestionIn(BaseModel):
    unit_id: int
    type: str
    difficulty: int = Field(ge=1, le=3)
    stem: str = Field(min_length=1)
    options: list[OptionIn] = Field(default=[], max_length=6)
    reference_answer: str = ""
    rubric: str = ""
    explanation: str = ""
    default_points: float = Field(default=1.0, gt=0)
    is_active: bool = True

    @model_validator(mode="after")
    def _check_options(self):
        if self.type not in QUESTION_TYPES:
            raise ValueError(f"題型必須是 {', '.join(QUESTION_TYPES)} 之一")
        correct = sum(o.is_correct for o in self.options)
        if self.type == SHORT_ANSWER:
            if self.options:
                raise ValueError("簡答題不需要選項")
        elif self.type == TRUE_FALSE:
            if len(self.options) != 2 or correct != 1:
                raise ValueError("是非題需要恰好兩個選項（是／非），且只有一個正確")
        elif self.type == SINGLE:
            if len(self.options) < 2 or correct != 1:
                raise ValueError("單選題至少兩個選項，且恰好一個正確")
        elif self.type == MULTIPLE:
            if len(self.options) < 2 or correct < 1:
                raise ValueError("複選題至少兩個選項，且至少一個正確")
        return self


class QuestionOut(ORM):
    id: int
    unit_id: int
    type: str
    difficulty: int
    stem: str
    options: list[OptionOut]
    reference_answer: str
    rubric: str
    explanation: str
    default_points: float
    is_active: bool
    updated_at: datetime


# ---------- 班級與學生 ----------
class ClassIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    school_year: str = ""


class ClassOut(ORM):
    id: int
    name: str
    school_year: str
    student_count: int = 0


class StudentOut(ORM):
    id: int
    class_id: int
    student_no: str
    name: str
    is_active: bool
    locked_seconds: int = 0  # 登入錯誤過多而暫時鎖定的剩餘秒數


class ImportRowError(BaseModel):
    row: int
    message: str


class ImportPreview(BaseModel):
    valid_rows: list[dict]
    errors: list[ImportRowError]
    new_count: int
    update_count: int


class ImportResult(BaseModel):
    created: int
    updated: int
    # 只有新建的學生才會產生代碼；這是唯一能看到明碼的時候
    credentials: list[dict]


# ---------- 組卷與施測 ----------
class BuildRuleItem(BaseModel):
    unit_id: int
    difficulty: int = Field(ge=1, le=3)
    count: int = Field(ge=1)
    type: str | None = None  # 不指定則不限題型


class ExamIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    class_id: int
    duration_minutes: int = Field(ge=1, le=600)
    opens_at: datetime
    closes_at: datetime
    shuffle_questions: bool = True
    shuffle_options: bool = True
    rules: list[BuildRuleItem] = []
    question_ids: list[int] = []  # 也可以直接指定題目
    seed: int | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.closes_at <= self.opens_at:
            raise ValueError("結束時間必須晚於開始時間")
        if not self.rules and not self.question_ids:
            raise ValueError("請至少設定一條組卷條件或指定題目")
        return self


class ExamQuestionOut(ORM):
    id: int
    position: int
    points: float
    snapshot: dict


class ExamOut(ORM):
    id: int
    title: str
    class_id: int
    duration_minutes: int
    opens_at: datetime
    closes_at: datetime
    shuffle_questions: bool
    shuffle_options: bool
    status: str
    total_points: float = 0
    question_count: int = 0


class ExamDetail(ExamOut):
    questions: list[ExamQuestionOut]


class PointsUpdate(BaseModel):
    points: float = Field(gt=0)


class SaveAnswer(BaseModel):
    exam_question_id: int
    selected: list[int] | None = None
    text: str | None = Field(default=None, max_length=5000)


# ---------- 評分 ----------
class ReviewIn(BaseModel):
    final_score: float = Field(ge=0)
    teacher_comment: str | None = None
