"""Phone notifications through ntfy (https://ntfy.sh)."""

from __future__ import annotations

import os
from typing import Protocol

from curl_cffi import requests


class Notifier(Protocol):
    def send(self, title: str, message: str, *, click: str | None = None,
             tags: tuple[str, ...] = (), priority: int = 3) -> bool: ...


class Ntfy:
    def __init__(self, topic: str, server: str = "https://ntfy.sh", token: str | None = None):
        self.topic = topic
        self.server = server.rstrip("/")
        self.token = token

    def send(self, title, message, *, click=None, tags=(), priority=3) -> bool:
        # JSON publishing keeps £/€ intact; HTTP headers can't carry them reliably.
        payload = {"topic": self.topic, "title": title, "message": message,
                   "tags": list(tags), "priority": priority}
        if click:
            payload["click"] = click
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        try:
            resp = requests.post(self.server + "/", json=payload, headers=headers, timeout=20)
        except Exception as exc:
            print(f"  ! notification failed: {exc}")
            return False
        if resp.status_code >= 300:
            print(f"  ! notification failed: ntfy returned HTTP {resp.status_code}: {resp.text[:200]}")
            return False
        return True


def notifier_from_env(default_server: str) -> Ntfy | None:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return None
    server = os.environ.get("NTFY_SERVER", "").strip() or default_server
    return Ntfy(topic, server=server, token=os.environ.get("NTFY_TOKEN", "").strip() or None)
