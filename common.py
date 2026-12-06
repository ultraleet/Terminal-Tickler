"""Shared helpers for Terminal Tickler: config, event schema, wire encoding, formatting.

Wire protocol (TCP, newline-delimited JSON, UTF-8):
  1. Client sends a hello line:  {"token": "...", "role": "viewer" | "source"}
  2. viewer  -> hub streams events (snapshot first, then live), plus a ping every 30 s.
     source  -> client streams message events into the hub (used by notifier.py).

Event types:
  message     {"type","ts","source","server","channel","author","content","mention"}
              source = "discord" (bot) or "notify" (Windows toast)
  voice       {"type","channels": {"Voice channel": ["name", "name (muted)"]}}
  nowplaying  {"type","track": {"title","artist","album"} | null}
  ping        {"type"}
  error       {"type","text"}
"""
from __future__ import annotations

import json
import tomllib
import zlib
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PORT = 7777


def load_config(path: str | Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_message(*, source: str, author: str, content: str, server: str | None = None,
                 channel: str | None = None, mention: bool = False, ts: str | None = None) -> dict:
    return {
        "type": "message",
        "ts": ts or now_iso(),
        "source": source,
        "server": server,
        "channel": channel,
        "author": author,
        "content": content,
        "mention": bool(mention),
    }


def encode(event: dict) -> bytes:
    return (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")


def local_hhmm(ts: str | None) -> str:
    try:
        return datetime.fromisoformat(ts).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return "--:--"


def where(ev: dict) -> str:
    """Short location label: '[Server] #channel', 'DM', or 'DM:Group name'."""
    server, channel = ev.get("server"), ev.get("channel")
    if server:
        return f"[{server}] #{channel}" if channel else f"[{server}]"
    if channel:
        return f"DM:{channel}"
    return "DM"


def is_dm(ev: dict) -> bool:
    return not ev.get("server")


def stable_index(name: str, n: int) -> int:
    """Deterministic colour slot for a server name (same colour every run)."""
    return zlib.crc32(name.encode("utf-8")) % n


def one_line(text: str) -> str:
    return " ".join(str(text).split())
