"""认证失败限流：内存滑动窗口（登录与 TCP 代理共用，S20 模式通用化）。

- 窗口内失败次数达到阈值 → 锁定一段时间；
- 认证成功清零该 key。

单进程内存实现（现网即单进程部署）；多进程部署需换共享存储（Redis 等），
届时调用方语义不变，仅换本模块实现。
"""
import threading
import time


class SlidingWindowLimiter:
    def __init__(self, window_seconds: float, fail_threshold: int,
                 lock_seconds: float) -> None:
        self._window = float(window_seconds)
        self._threshold = int(fail_threshold)
        self._lock_seconds = float(lock_seconds)
        self._map = {}  # key -> ([fail_timestamps...], lock_until)
        self._lock = threading.Lock()

    def check(self, key: str) -> bool:
        """True = 允许继续；False = 处于锁定期。"""
        now = time.time()
        with self._lock:
            entry = self._map.get(key)
            if not entry:
                return True
            fails, lock_until = entry
            if lock_until > now:
                return False
            self._map[key] = ([t for t in fails if now - t < self._window], 0.0)
            return True

    def record_failure(self, key: str) -> bool:
        """记录一次失败；返回是否因此进入锁定期。"""
        now = time.time()
        with self._lock:
            fails, _ = self._map.get(key, ([], 0.0))
            fails = [t for t in fails if now - t < self._window]
            fails.append(now)
            lock_until = 0.0
            if len(fails) >= self._threshold:
                lock_until = now + self._lock_seconds
            self._map[key] = (fails, lock_until)
            return lock_until > now

    def record_success(self, key: str) -> None:
        with self._lock:
            self._map.pop(key, None)
