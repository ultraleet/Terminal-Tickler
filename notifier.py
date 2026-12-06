"""Terminal Tickler notifier (Windows only).

Reads toast notifications from the Windows notification centre, keeps ONLY the ones
from the apps listed in [notifier].apps (default: Discord), and forwards them to the hub.
Everything else (Snipping Tool, Windows Update, ...) is ignored and never leaves the PC.

    py notifier.py --config config.toml
    py notifier.py --config config.toml --debug     # print every toast (all apps) locally, forward nothing

One-time: Settings > Privacy & security > Notifications > allow apps to access notifications.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import re
from datetime import datetime

import common

try:  # current PyWinRT packages
    from winrt.windows.ui.notifications import NotificationKinds
    from winrt.windows.ui.notifications.management import (
        UserNotificationListener, UserNotificationListenerAccessStatus)
except ImportError:  # older all-in-one 'winsdk' package
    from winsdk.windows.ui.notifications import NotificationKinds
    from winsdk.windows.ui.notifications.management import (
        UserNotificationListener, UserNotificationListenerAccessStatus)

log = logging.getLogger("notifier")

# Discord desktop toast titles (check with --debug and adjust if Discord changes them):
#   DM:                 "username"
#   Group DM:           "username (Group name)"
#   Server message:     "username (#channel, Server name)"
SERVER_RE = re.compile(r"^(?P<author>.+?) \(#(?P<channel>[^,]+), (?P<server>.+)\)$")
GROUP_RE = re.compile(r"^(?P<author>.+?) \((?P<group>.+)\)$")


def toast_texts(n) -> list[str]:
    """All text lines from a toast (title first, then body lines)."""
    try:
        for binding in n.notification.visual.bindings:
            texts = [t.text for t in binding.get_text_elements() if t.text]
            if texts:
                return texts
    except Exception:  # some system toasts have no visual / bindings
        pass
    return []


def app_name(n) -> str:
    try:
        return n.app_info.display_info.display_name or ""
    except Exception:
        return ""


def to_iso(dt) -> str | None:
    return dt.isoformat(timespec="seconds") if isinstance(dt, datetime) else None


def classify(texts: list[str], ncfg: dict, ts: str | None) -> dict | None:
    """Turn Discord toast text into a feed message, or None to drop it."""
    if not texts:
        return None
    title = texts[0].strip()
    body = common.one_line(" ".join(texts[1:])) or "(no text)"

    m = SERVER_RE.match(title)
    if m:
        server = m["server"].strip()
        if server in ncfg.get("skip_servers", []):        # the bot already covers this server
            return None
        if not ncfg.get("forward_server_mentions", True):
            return None
        return common.make_message(source="notify", author=m["author"], server=server,
                                   channel=m["channel"], content=body, mention=True, ts=ts)
    m = GROUP_RE.match(title)
    if m:
        return common.make_message(source="notify", author=m["author"], channel=m["group"],
                                   content=body, ts=ts)
    return common.make_message(source="notify", author=title, content=body, ts=ts)


async def poll(queue: asyncio.Queue, ncfg: dict, debug: bool) -> None:
    listener = UserNotificationListener.current
    status = await listener.request_access_async()
    if status != UserNotificationListenerAccessStatus.ALLOWED:
        raise SystemExit("Notification access denied. Enable it in Settings > Privacy & security > "
                         "Notifications ('Let apps access your notifications'), then run again.")

    apps = [a.lower() for a in ncfg.get("apps", ["Discord"])]
    interval = float(ncfg.get("poll_seconds", 2))
    seen: set[int] = set()
    first = True
    log.info("watching toasts from: %s", ", ".join(ncfg.get("apps", ["Discord"])))

    while True:
        current = set()
        for n in await listener.get_notifications_async(NotificationKinds.TOAST):
            current.add(n.id)
            if n.id in seen:
                continue
            seen.add(n.id)
            name = app_name(n)
            texts = toast_texts(n)
            if debug:
                print(f"[{name or '?'}] {texts}")
                continue
            if first and ncfg.get("skip_existing", True):
                continue  # don't replay what was already in the notification centre at startup
            if not any(a in name.lower() for a in apps):
                continue  # not Discord: never forwarded
            ev = classify(texts, ncfg, to_iso(n.creation_time))
            if ev:
                await queue.put(ev)
        seen &= current  # forget toasts that were dismissed, so the set doesn't grow forever
        first = False
        await asyncio.sleep(interval)


async def sender(queue: asyncio.Queue, ncfg: dict) -> None:
    host, port = ncfg.get("hub_host", "127.0.0.1"), int(ncfg.get("hub_port", common.DEFAULT_PORT))
    pending: dict | None = None
    while True:
        try:
            reader, writer = await asyncio.open_connection(host, port)
            writer.write(common.encode({"token": ncfg["token"], "role": "source"}))
            await writer.drain()
            log.info("connected to hub %s:%s", host, port)
            while True:
                pending = pending or await queue.get()
                writer.write(common.encode(pending))
                await writer.drain()
                log.info("forwarded: %s", common.where(pending))
                pending = None
        except (OSError, ConnectionError) as e:
            log.warning("hub unavailable (%s); retrying in 5 s", e)
            await asyncio.sleep(5)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--debug", action="store_true", help="print all toasts locally; forward nothing")
    ap.add_argument("--log-file", help="log here instead of the console (use with pythonw.exe at login)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s",
                        filename=args.log_file)
    ncfg = common.load_config(args.config)["notifier"]

    queue: asyncio.Queue = asyncio.Queue(maxsize=500)
    tasks = [poll(queue, ncfg, args.debug)]
    if not args.debug:
        tasks.append(sender(queue, ncfg))
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
