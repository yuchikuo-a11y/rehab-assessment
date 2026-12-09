"""登入錯誤次數限制。預設：連錯 5 次鎖定 5 分鐘。"""
from app.services.login_limiter import LoginLimiter, limiter


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_limiter_unit():
    clock = FakeClock()
    lim = LoginLimiter(max_failures=3, lock_seconds=60, window_seconds=300, clock=clock)
    assert [lim.record_failure("k") for _ in range(3)] == [2, 1, 0]
    assert lim.locked_seconds("k") == 60
    clock.t += 59
    assert lim.locked_seconds("k") == 1
    clock.t += 1
    assert lim.locked_seconds("k") == 0
    assert lim.record_failure("k") == 2  # 鎖定期滿後重新計算


def test_failures_forgotten_after_window():
    clock = FakeClock()
    lim = LoginLimiter(max_failures=3, lock_seconds=60, window_seconds=300, clock=clock)
    lim.record_failure("k"); lim.record_failure("k")
    clock.t += 301
    assert lim.record_failure("k") == 2  # 太久以前的錯誤不再累計


def _teacher(client, pw, user="teacher"):
    return client.post("/api/auth/teacher", json={"username": user, "password": pw})


def test_teacher_locked_after_five_failures(client):
    codes = [_teacher(client, "wrong").status_code for _ in range(5)]
    assert codes == [401, 401, 401, 401, 429]
    r = _teacher(client, "pw")  # 鎖定期間，正確密碼也不能登入
    assert r.status_code == 429 and "分鐘後再試" in r.json()["detail"] and r.headers["Retry-After"]


def test_warning_before_lock(client):
    msgs = [_teacher(client, "wrong").json()["detail"] for _ in range(4)]
    assert "再錯" not in msgs[0] and "再錯" not in msgs[1]
    assert "再錯 2 次" in msgs[2] and "再錯 1 次" in msgs[3]


def test_success_resets_counter(client):
    for _ in range(4):
        _teacher(client, "wrong")
    assert _teacher(client, "pw").status_code == 200
    assert [_teacher(client, "wrong").status_code for _ in range(4)] == [401] * 4


def test_unknown_account_also_limited(client):
    """不存在的帳號也會計次，回應與存在的帳號相同，無法用來猜帳號。"""
    codes = [_teacher(client, "x", user="nobody").status_code for _ in range(5)]
    assert codes == [401, 401, 401, 401, 429]
    assert _teacher(client, "pw").status_code == 200  # 不影響其他帳號


def test_lock_expires(client, monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(limiter, "clock", clock)
    for _ in range(5):
        _teacher(client, "wrong")
    assert _teacher(client, "pw").status_code == 429
    clock.t += limiter.lock_seconds
    assert _teacher(client, "pw").status_code == 200


def _student(client, no, code):
    return client.post("/api/auth/student", json={"student_no": no, "access_code": code})


def _student_id(client, teacher, seeded, no):
    rows = client.get(f"/api/classes/{seeded['class']['id']}/students", headers=teacher).json()
    return next(r for r in rows if r["student_no"] == no)


def test_student_lock_and_teacher_unlock(client, seeded, teacher):
    for _ in range(5):
        _student(client, "s001", "WRONG1")  # 學號大小寫不同也算同一帳號
    assert _student(client, "S001", "WRONG1").status_code == 429
    row = _student_id(client, teacher, seeded, "S001")
    assert row["locked_seconds"] > 0
    assert _student_id(client, teacher, seeded, "S002")["locked_seconds"] == 0  # 只鎖該生

    client.post(f"/api/students/{row['id']}/unlock", headers=teacher)
    assert _student_id(client, teacher, seeded, "S001")["locked_seconds"] == 0
    assert _student(client, "S001", "WRONG1").status_code == 401


def test_setting_new_code_unlocks(client, seeded, teacher):
    for _ in range(5):
        _student(client, "S001", "WRONG1")
    sid = _student_id(client, teacher, seeded, "S001")["id"]
    client.post(f"/api/students/{sid}/reset-code", json={"access_code": "fresh123"}, headers=teacher)
    assert _student(client, "S001", "fresh123").status_code == 200


def test_change_password_wrong_attempts_count(client, teacher):
    url = "/api/auth/teacher/password"
    body = {"current_password": "wrong", "new_password": "newpass123"}
    codes = [client.post(url, json=body, headers=teacher).status_code for _ in range(5)]
    assert codes == [400, 400, 400, 400, 429]
    assert _teacher(client, "pw").status_code == 429
