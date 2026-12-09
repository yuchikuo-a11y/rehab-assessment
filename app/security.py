"""密碼雜湊、登入 token、權限檢查。

只用標準函式庫：PBKDF2 雜湊密碼，HMAC-SHA256 簽發 token。
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings

_ITERATIONS = 200_000
# 學生代碼字元：去掉 0/O、1/I/L 等容易看錯的字
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def hash_secret(plain: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", plain.encode(), salt, _ITERATIONS)
    return f"pbkdf2${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_secret(plain: str, stored: str) -> bool:
    try:
        _, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", plain.encode(), bytes.fromhex(salt_hex), int(iterations))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def generate_access_code(length: int = 6) -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))


ACCESS_CODE_RULE = "6–32 碼英文字母或數字"
_ACCESS_CODE_PATTERN = re.compile(r"^[A-Z0-9]{6,32}$")


def normalize_access_code(code: str) -> str:
    """老師自訂的學生代碼：去空白、轉大寫（登入時也會轉大寫，所以不分大小寫）。不合規則丟 ValueError。"""
    code = (code or "").strip().upper()
    if not _ACCESS_CODE_PATTERN.match(code):
        raise ValueError(f"登入代碼須為{ACCESS_CODE_RULE}")
    return code


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def create_token(role: str, subject_id: int) -> str:
    payload = {"role": role, "sub": subject_id, "exp": int(time.time()) + settings.token_ttl_hours * 3600}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(settings.secret_key.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def decode_token(token: str) -> dict | None:
    try:
        body, sig = token.split(".")
        expected = _b64(hmac.new(settings.secret_key.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64(body))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except (ValueError, json.JSONDecodeError):
        return None


@dataclass
class Principal:
    role: str  # "teacher" | "student"
    id: int


_bearer = HTTPBearer(auto_error=False)


def current_principal(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> Principal:
    payload = decode_token(creds.credentials) if creds else None
    if not payload:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "請先登入")
    return Principal(role=payload["role"], id=int(payload["sub"]))


def require_teacher(p: Principal = Depends(current_principal)) -> Principal:
    if p.role != "teacher":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "僅限老師使用")
    return p


def require_student(p: Principal = Depends(current_principal)) -> Principal:
    if p.role != "student":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "僅限學生使用")
    return p
