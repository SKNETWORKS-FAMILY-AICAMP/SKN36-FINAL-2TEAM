from threading import Lock
from time import monotonic


class LoginRateLimiter:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._window = -1
        self._attempts: dict[str, int] = {}
        self._lock = Lock()

    def allow(self, client_host: str) -> bool:
        with self._lock:
            minute = int(monotonic() // 60)
            if minute != self._window:
                self._attempts.clear()
                self._window = minute
            count = self._attempts.get(client_host, 0)
            if count >= self.limit:
                return False
            self._attempts[client_host] = count + 1
            return True
