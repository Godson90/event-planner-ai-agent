"""Runtime backends for distributed task state, queueing, and rate limiting.

This module provides Redis-backed primitives and safe local fallbacks so the
application can run in development while supporting multi-instance production.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

try:  # pragma: no cover - import availability is environment-dependent
    from redis import Redis
except Exception:  # noqa: BLE001
    Redis = None  # type: ignore[assignment]

try:  # pragma: no cover - import availability is environment-dependent
    from rq import Queue
except Exception:  # noqa: BLE001
    Queue = None  # type: ignore[assignment]


@dataclass
class RateLimitResult:
    allowed: bool
    count: int
    retry_after_seconds: int


class DistributedRateLimiter:
    """Redis-backed fixed-window rate limiter with local fallback."""

    def __init__(self, redis_client: Any | None = None) -> None:
        self.redis = redis_client
        self._lock = threading.Lock()
        self._local: Dict[str, Dict[str, float | int]] = {}

    def check(self, key: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        now = time.time()
        if self.redis is not None:
            counter = int(self.redis.incr(key))
            if counter == 1:
                self.redis.expire(key, window_seconds)
            ttl = int(self.redis.ttl(key))
            if ttl < 0:
                ttl = window_seconds
            return RateLimitResult(
                allowed=counter <= limit,
                count=counter,
                retry_after_seconds=max(ttl, 1),
            )

        # Local fallback for non-Redis development scenarios.
        with self._lock:
            record = self._local.get(key)
            if record is None or now >= float(record.get("reset_at", 0.0)):
                record = {
                    "count": 0,
                    "reset_at": now + float(window_seconds),
                }
                self._local[key] = record

            record["count"] = int(record.get("count", 0)) + 1
            retry_after = int(max(float(record["reset_at"]) - now, 1.0))
            count = int(record["count"])
            return RateLimitResult(
                allowed=count <= limit,
                count=count,
                retry_after_seconds=retry_after,
            )

    def reset(self, key: str) -> None:
        if self.redis is not None:
            self.redis.delete(key)
            return
        with self._lock:
            self._local.pop(key, None)


class TaskStateStore:
    """Store for distributed task metadata and streamed messages."""

    def __init__(self, redis_client: Any | None = None) -> None:
        self.redis = redis_client
        self._lock = threading.Lock()
        self._local_tasks: Dict[str, Dict[str, Any]] = {}

    def _task_key(self, task_id: str) -> str:
        return f"task:{task_id}:data"

    def _messages_key(self, task_id: str) -> str:
        return f"task:{task_id}:messages"

    def create_task(self, task_id: str, data: Dict[str, Any]) -> None:
        if self.redis is not None:
            self.redis.set(self._task_key(task_id), json.dumps(data))
            return
        with self._lock:
            self._local_tasks[task_id] = dict(data)

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        if self.redis is not None:
            raw = self.redis.get(self._task_key(task_id))
            if not raw:
                return None
            try:
                return json.loads(raw)
            except Exception:  # noqa: BLE001
                return None
        with self._lock:
            task = self._local_tasks.get(task_id)
            return dict(task) if task else None

    def update_task(self, task_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        task = self.get_task(task_id)
        if task is None:
            return None
        task.update(updates)
        self.create_task(task_id, task)
        return task

    def append_message(self, task_id: str, message: Dict[str, Any]) -> None:
        if self.redis is not None:
            self.redis.rpush(self._messages_key(task_id), json.dumps(message))
            return
        with self._lock:
            task = self._local_tasks.setdefault(task_id, {})
            messages = task.setdefault("messages", [])
            if isinstance(messages, list):
                messages.append(message)

    def get_messages_since(self, task_id: str, start_index: int) -> list[Dict[str, Any]]:
        if self.redis is not None:
            items = self.redis.lrange(self._messages_key(task_id), start_index, -1) or []
            results: list[Dict[str, Any]] = []
            for item in items:
                try:
                    results.append(json.loads(item))
                except Exception:  # noqa: BLE001
                    continue
            return results

        with self._lock:
            task = self._local_tasks.get(task_id, {})
            messages = task.get("messages", [])
            if isinstance(messages, list):
                return [m for m in messages[start_index:] if isinstance(m, dict)]
            return []

    def message_count(self, task_id: str) -> int:
        if self.redis is not None:
            return int(self.redis.llen(self._messages_key(task_id)) or 0)
        with self._lock:
            task = self._local_tasks.get(task_id, {})
            messages = task.get("messages", [])
            if isinstance(messages, list):
                return len(messages)
            return 0


class BackgroundQueue:
    """RQ-backed queue helper with no-op fallback when unavailable."""

    def __init__(self, *, redis_client: Any | None, queue_name: str = "default") -> None:
        self.redis = redis_client
        self.queue_name = queue_name
        self._queue = None

        if self.redis is not None and Queue is not None:
            try:
                self._queue = Queue(queue_name, connection=self.redis)
            except Exception:  # noqa: BLE001
                self._queue = None

    @property
    def enabled(self) -> bool:
        return self._queue is not None

    def enqueue(self, func: str | Callable[..., Any], *args: Any, job_timeout: int = 1800, **kwargs: Any) -> bool:
        if not self._queue:
            return False
        self._queue.enqueue(func, *args, job_timeout=job_timeout, **kwargs)
        return True


def create_redis_client(redis_url: str | None) -> Any | None:
    """Create a Redis client from REDIS_URL when possible."""
    if not redis_url or Redis is None:
        return None
    try:
        client = Redis.from_url(redis_url, decode_responses=True)
        client.ping()
        return client
    except Exception:  # noqa: BLE001
        return None
