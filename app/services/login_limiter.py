"""登入錯誤次數限制（依帳號計算）。

規則：同一帳號連續錯誤達 LOGIN_MAX_FAILURES 次就鎖定 LOGIN_LOCK_MINUTES 分鐘，
鎖定期間即使輸入正確也不能登入。登入成功、鎖定期滿、或老師手動解除時重新計算。
距離上次錯誤超過 LOGIN_FAILURE_WINDOW_MINUTES 分鐘，累計次數也會歸零。

為什麼只依帳號、不依 IP：透過 Tailscale Funnel 或學校共用網路連線時，
全班可能共用同一個 IP，依 IP 鎖定會讓整班一起被擋住。
6 碼代碼約有 8.9 億種組合，每 5 分鐘只能試 5 次，實際上猜不到。

紀錄存在記憶體：重新啟動系統會清除所有鎖定（攻擊者無法重新啟動伺服器，不影響安全性）。
"""
import math
import threading
import time
from dataclasses import dataclass

from app.config import settings


@dataclass
class _Entry:
    failures: int = 0
    last_failure: float = 0.0
    locked_until: float = 0.0


class LoginLimiter:
    def __init__(self, max_failures: int, lock_seconds: int, window_seconds: int, clock=time.monotonic):
        self.max_failures = max_failures
        self.lock_seconds = lock_seconds
        self.window_seconds = window_seconds
        self.clock = clock
        self._entries: dict[str, _Entry] = {}
        self._lock = threading.Lock()

    def _get(self, key: str, now: float) -> _Entry | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expired_lock = entry.locked_until and now >= entry.locked_until
        stale = not entry.locked_until and now - entry.last_failure > self.window_seconds
        if expired_lock or stale:
            del self._entries[key]
            return None
        return entry

    def locked_seconds(self, key: str) -> int:
        """仍在鎖定中則回傳剩餘秒數，否則回傳 0。"""
        with self._lock:
            now = self.clock()
            entry = self._get(key, now)
            if entry and entry.locked_until > now:
                return math.ceil(entry.locked_until - now)
            return 0

    def record_failure(self, key: str) -> int:
        """記錄一次錯誤。回傳還可以嘗試的次數；0 表示剛被鎖定。"""
        with self._lock:
            now = self.clock()
            entry = self._get(key, now) or self._entries.setdefault(key, _Entry())
            entry.failures += 1
            entry.last_failure = now
            if entry.failures >= self.max_failures:
                entry.locked_until = now + self.lock_seconds
                return 0
            return self.max_failures - entry.failures

    def reset(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def clear_all(self) -> None:
        with self._lock:
            self._entries.clear()


def teacher_key(username: str) -> str:
    return f"teacher:{username.strip().lower()}"


def student_key(student_no: str) -> str:
    return f"student:{student_no.strip().upper()}"


def lock_message(seconds: int) -> str:
    minutes = max(1, math.ceil(seconds / 60))
    return f"登入錯誤次數過多，此帳號已暫時鎖定，請於 {minutes} 分鐘後再試。"


limiter = LoginLimiter(
    max_failures=settings.login_max_failures,
    lock_seconds=settings.login_lock_minutes * 60,
    window_seconds=settings.login_failure_window_minutes * 60,
)
