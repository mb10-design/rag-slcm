"""Bounded, process-local sliding-window protection for generation endpoints."""
from collections import deque, OrderedDict
from time import monotonic
from threading import Lock

class Limiter:
    def __init__(self):
        self.clients = OrderedDict()
        self.total = deque()
        self.lock = Lock()

    def allow(self, key, per_client, global_limit):
        now = monotonic()
        with self.lock:
            while self.total and self.total[0] <= now-60: self.total.popleft()
            if global_limit and len(self.total) >= global_limit: return False
            q = self.clients.setdefault(key, deque())
            while q and q[0] <= now-60: q.popleft()
            if per_client and len(q) >= per_client: return False
            q.append(now); self.total.append(now)
            self.clients.move_to_end(key)
            while len(self.clients)>4096: self.clients.popitem(last=False)
            return True
