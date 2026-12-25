"""Bounded per-experiment read cache, with controlled-write invalidation."""

import time
from collections import OrderedDict
from threading import RLock


class ReadCache:
    def __init__(self, capacity=32, clock=time.monotonic):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self.clock = clock
        self.entries = OrderedDict()
        self.lock = RLock()
        self.hits = 0
        self.misses = 0

    def read(self, key, ttl, loader):
        if ttl <= 0:
            raise ValueError("TTL must be positive")
        with self.lock:
            record = self.entries.get(key)
            if record is not None and self.clock() < min(record[0] + ttl, record[1]):
                self.hits += 1
                self.entries.move_to_end(key)
                return record[2]
            self.misses += 1
            result = tuple(loader())
            created = self.clock()
            self.entries[key] = (created, created + ttl, result)
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
            return result

    def write(self, operation):
        with self.lock:
            try:
                operation()
            finally:
                # A callback may commit and then fail. Invalidate conservatively.
                self.entries.clear()
