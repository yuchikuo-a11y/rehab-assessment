"""老師修改密碼、老師設定學生代碼。"""


def test_change_password(client, teacher):
    url = "/api/auth/teacher/password"
    assert client.post(url, json={"current_password": "wrong", "new_password": "newpass123"}, headers=teacher).status_code == 400
    assert client.post(url, json={"current_password": "pw", "new_password": "short"}, headers=teacher).status_code == 422
    assert client.post(url, json={"current_password": "pw", "new_password": "newpass123"}, headers=teacher).status_code == 200
    login = lambda pw: client.post("/api/auth/teacher", json={"username": "teacher", "password": pw}).status_code
    assert login("pw") == 401 and login("newpass123") == 200


def test_student_cannot_change_teacher_password(client, seeded):
    r = client.post("/api/auth/teacher/password", json={"current_password": "pw", "new_password": "newpass123"},
                    headers=seeded["students"]["S001"])
    assert r.status_code == 403


def test_teacher_sets_student_code(client, seeded, teacher):
    students = client.get(f"/api/classes/{seeded['class']['id']}/students", headers=teacher).json()
    sid = next(s["id"] for s in students if s["student_no"] == "S001")
    url = f"/api/students/{sid}/reset-code"
    assert client.post(url, json={"access_code": "ab"}, headers=teacher).status_code == 422
    assert client.post(url, json={"access_code": "中文代碼123"}, headers=teacher).status_code == 422
    assert client.post(url, json={"access_code": " class2026 "}, headers=teacher).json()["access_code"] == "CLASS2026"
    login = lambda code: client.post("/api/auth/student", json={"student_no": "S001", "access_code": code}).status_code
    assert login("class2026") == 200
    auto = client.post(url, json={"access_code": ""}, headers=teacher).json()["access_code"]  # 留空 → 隨機
    assert len(auto) == 6 and login("CLASS2026") == 401 and login(auto) == 200
    assert len(client.post(url, headers=teacher).json()["access_code"]) == 6  # 不帶內容也可以
