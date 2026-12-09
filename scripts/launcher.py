"""一鍵啟動：由「啟動-Windows.bat」或「啟動-Mac.command」呼叫，也可直接執行：

    python scripts/launcher.py [--port 8000] [--no-browser]
    python scripts/launcher.py --reset-password     # 忘記老師密碼時使用，資料不會遺失

依序完成：
1. 建立虛擬環境 .venv（第一次執行）
2. 安裝或更新套件（requirements.txt 有變動時才重裝）
3. 建立 .env：自動產生 SECRET_KEY，並請老師設定登入密碼（第一次執行）
4. 顯示老師與學生的連線網址，開啟瀏覽器，啟動伺服器

只使用標準函式庫，才能在安裝套件之前執行。
"""
import argparse
import getpass
import hashlib
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
STAMP = VENV_DIR / ".requirements.sha256"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
MIN_PYTHON = (3, 10)


def say(text: str = "") -> None:
    print(text, flush=True)


def fail(text: str) -> None:
    say()
    say(f"【錯誤】{text}")
    sys.exit(1)


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def in_venv() -> bool:
    try:
        return Path(sys.executable).resolve() == venv_python().resolve()
    except OSError:
        return False


def ensure_venv_and_reexec() -> None:
    """還不在 .venv 裡執行時：建立 .venv，再以 .venv 的 Python 重新執行本程式。"""
    if in_venv():
        return
    if sys.version_info < MIN_PYTHON:
        fail(f"需要 Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} 以上，目前是 {sys.version.split()[0]}。"
             "請到 https://www.python.org/downloads/ 安裝新版。")
    if not venv_python().exists():
        say("第一次執行：建立 Python 虛擬環境（.venv）…")
        try:
            venv.EnvBuilder(with_pip=True).create(VENV_DIR)
        except Exception as exc:  # Linux 有時缺 python3-venv 套件
            fail(f"無法建立虛擬環境：{exc}\n（Ubuntu／Debian 請先執行 sudo apt install python3-venv）")
    result = subprocess.run([str(venv_python()), str(Path(__file__).resolve()), *sys.argv[1:]])
    sys.exit(result.returncode)


def ensure_packages() -> None:
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if STAMP.exists() and STAMP.read_text().strip() == digest:
        return
    say("安裝必要套件（需要網路，第一次約 1–3 分鐘）…")
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(REQUIREMENTS)]
    if subprocess.run(cmd).returncode != 0:
        fail("套件安裝失敗。請確認網路連線後再執行一次。")
    STAMP.write_text(digest)
    say("套件安裝完成。")


def ask_password(intro: str = "第一次執行：請設定老師登入密碼（帳號為 teacher）。") -> str:
    preset = os.environ.get("REHAB_TEACHER_PASSWORD")
    if preset:
        return preset
    if not sys.stdin.isatty():
        fail("需要輸入老師密碼，請在視窗中執行（或設定環境變數 REHAB_TEACHER_PASSWORD）。")
    say()
    say(intro)
    say("輸入時畫面不會顯示字元，這是正常的。")
    while True:
        pw = getpass.getpass("老師密碼（至少 8 碼）：")
        if len(pw) < 8:
            say("密碼太短，請重新輸入。")
            continue
        if getpass.getpass("再輸入一次：") != pw:
            say("兩次輸入不同，請重新輸入。")
            continue
        return pw


def ensure_env_file() -> None:
    if ENV_FILE.exists():
        return
    password = ask_password()
    lines = []
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.startswith("SECRET_KEY="):
            line = f"SECRET_KEY={secrets.token_urlsafe(48)}"
        elif line.startswith("INITIAL_TEACHER_PASSWORD="):
            line = f"INITIAL_TEACHER_PASSWORD={password}"
        lines.append(line)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    say("已建立設定檔 .env。若要使用 AI 建議評分，請用記事本開啟 .env 填入 ANTHROPIC_API_KEY 後重新啟動。")
    if (ROOT / "data" / "assessment.db").exists():
        say("注意：資料庫已存在，老師帳號沿用原本的密碼，剛才輸入的密碼不會生效。")


def reset_teacher_password() -> None:
    """忘記密碼時，直接在這台電腦上重設老師密碼。題庫、學生與成績都保留。"""
    sys.path.insert(0, str(ROOT))
    from sqlalchemy import select

    from app.database import SessionLocal
    from app.main import init_db
    from app.models import Teacher
    from app.security import hash_secret

    init_db()
    with SessionLocal() as db:
        teachers = db.scalars(select(Teacher).order_by(Teacher.id)).all()
        if not teachers:
            fail("資料庫中沒有老師帳號，請直接正常啟動系統。")
        teacher = teachers[0]
        password = ask_password(f"重設老師帳號「{teacher.username}」的密碼。")
        teacher.password_hash = hash_secret(password)
        db.commit()
    say(f"已重設老師帳號「{teacher.username}」的密碼，題庫、學生與成績都沒有變動。")
    say("新密碼立即生效，系統正在執行中也不用重新啟動。")
    say("若老師帳號因輸錯太多次被暫時鎖定，請等 5 分鐘，或關閉啟動視窗後重新啟動系統。")


def lan_addresses() -> list[str]:
    """找出本機在區網的 IP（不會真的送出封包）。"""
    found = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in found:
                found.append(ip)
    except OSError:
        pass
    return [ip for ip in found if not ip.startswith("127.")]


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def wait_and_open(url: str, port: int) -> None:
    for _ in range(60):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(description="傳統整復士評量系統一鍵啟動")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--no-browser", action="store_true", help="不要自動開啟瀏覽器")
    parser.add_argument("--reset-password", action="store_true", help="忘記老師密碼時重設（資料保留）")
    args = parser.parse_args()

    os.chdir(ROOT)
    ensure_venv_and_reexec()
    ensure_packages()
    ensure_env_file()

    if args.reset_password:
        reset_teacher_password()
        return

    if not port_free(args.port):
        fail(f"連接埠 {args.port} 已被使用。系統可能已經在執行中，請直接開啟 http://localhost:{args.port}/ ；"
             "或先關閉另一個啟動視窗。")

    say()
    say("=" * 56)
    say("  傳統整復士評量系統已啟動")
    say(f"  老師（本機）：http://localhost:{args.port}/")
    ips = lan_addresses()
    if ips:
        for ip in ips:
            say(f"  學生作答網址：http://{ip}:{args.port}/exam")
        say("  學生需與這台電腦連在同一個網路（同一個 Wi-Fi 或區網）。")
    else:
        say("  找不到區網 IP，目前只能在本機使用。")
    say("  Windows 若跳出防火牆詢問，請按「允許存取」，學生才能連線。")
    say("  考試期間請勿關閉此視窗；要停止系統請關閉視窗或按 Ctrl+C。")
    say("=" * 56)
    say()

    if not args.no_browser:
        threading.Thread(target=wait_and_open, args=(f"http://localhost:{args.port}/", args.port), daemon=True).start()

    import uvicorn  # 套件安裝完成後才能匯入

    sys.path.insert(0, str(ROOT))
    uvicorn.run("app.main:app", host="0.0.0.0", port=args.port, log_level="warning")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        say("\n系統已停止。")
