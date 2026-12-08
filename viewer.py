"""Terminal Tickler viewer: shows the hub's feed in a terminal.

    py viewer.py --config config.toml                    # full-screen dashboard (bar display)
    py viewer.py --config config.toml --theme green
    py viewer.py --config config.toml --no-typing         # no typewriter animation
    python3 viewer.py --config config.toml --plain       # scrolling lines (SSH, serial terminal)
    python3 viewer.py --config config.toml --plain --mono > /dev/ttyUSB0
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import sys
import time
from collections import deque
from datetime import datetime

import common

# Each theme paints its own background, so it looks the same whatever Windows Terminal scheme is set.
# VGA 16-colour palette for the DOS-era themes:
#   0000AA blue  00AAAA cyan  AAAAAA lt grey  555555 dk grey  5555FF lt blue  55FF55 lt green
#   55FFFF lt cyan  FF5555 lt red  FF55FF lt magenta  FFFF55 yellow  FFFFFF white
THEMES = {
    # ~1980s terminal phosphors
    "amber": {"bg": "#120c00", "base": "#ffb000", "dim": "#8a5f00", "accent": "bold #ffd060",
              "mention": "bold #1a1200 on #ffb000", "dm": "bold #ffd060", "border": "#8a5f00",
              "box": "rounded", "servers": None, "img": ((18, 12, 0), (255, 190, 40))},
    "green": {"bg": "#000a00", "base": "#33ff33", "dim": "#1a7f1a", "accent": "bold #b3ffb3",
              "mention": "bold #001100 on #33ff33", "dm": "bold #b3ffb3", "border": "#1a7f1a",
              "box": "rounded", "servers": None, "img": ((0, 10, 0), (80, 255, 80))},
    "mono": {"bg": "#0a0a0a", "base": "#bcbcbc", "dim": "#5c5c5c", "accent": "bold #ffffff",
             "mention": "bold #000000 on #c8c8c8", "dm": "bold #ffffff", "border": "#5c5c5c",
             "box": "square", "servers": None, "img": ((10, 10, 10), (235, 235, 235))},
    # MS-DOS / PC text mode, late 80s - 90s
    "dos": {"bg": "#000000", "base": "#aaaaaa", "dim": "#555555", "accent": "bold #ffffff",
            "mention": "bold #000000 on #aaaaaa", "dm": "bold #ffff55", "border": "#aaaaaa",
            "box": "square", "servers": ["#55ffff", "#55ff55", "#ffff55", "#ff55ff", "#5555ff", "#ff5555"],
            "img": ((0, 0, 0), (255, 255, 255))},
    "bios": {"bg": "#0000aa", "base": "#ffffff", "dim": "#aaaaaa", "accent": "bold #ffff55",
             "mention": "bold #ffffff on #aa0000", "dm": "bold #55ffff", "border": "#ffffff",
             "box": "double", "servers": None, "img": ((0, 0, 170), (255, 255, 255))},
    "norton": {"bg": "#0000aa", "base": "#55ffff", "dim": "#00aaaa", "accent": "bold #ffffff",
               "mention": "bold #000000 on #00aaaa", "dm": "bold #ffff55", "border": "#55ffff",
               "box": "double", "servers": None, "img": ((0, 0, 170), (85, 255, 255))},
    # Windows 95 era
    "win95": {"desktop": "#008080", "bg": "#c0c0c0", "base": "#000000", "dim": "#404040",
              "accent": "bold #000000", "title": "bold #ffffff on #000080",
              "mention": "bold #ffffff on #000080", "dm": "bold #800080", "border": "#808080", "titlebar": True,
              "box": "square", "servers": ["#000080", "#800000", "#008000", "#800080", "#808000", "#008080"],
              "img": ((0, 0, 0), (255, 255, 255))},
    "teal": {"bg": "#008080", "base": "#000000", "dim": "#002424", "accent": "bold #000000",
             "title": "bold #ffffff on #000080",
             "mention": "bold #ffffff on #000080", "dm": "bold #ffffff", "border": "#000000",
             "box": "square", "servers": None, "img": ((0, 50, 50), (255, 255, 255))},
    "mirc": {"bg": "#ffffff", "base": "#000000", "dim": "#7f7f7f", "accent": "bold #000000",
             "mention": "bold #ffffff on #fc0000", "dm": "bold #9c009c", "border": "#7f7f7f",
             "box": "square", "servers": ["#00007f", "#009300", "#fc0000", "#9c009c", "#fc7f00", "#009393"],
             "img": ((0, 0, 0), (255, 255, 255))},
    "matrix": {"bg": "#000000", "base": "#00ff41", "dim": "#008f11", "accent": "bold #d0ffd8",
               "mention": "bold #000000 on #00ff41", "dm": "bold #d0ffd8", "border": "#005f0b",
               "box": "heavy", "servers": None, "img": ((0, 0, 0), (0, 255, 65))},
    # modern, full colour
    "color": {"bg": "#000000", "base": "grey89", "dim": "grey50", "accent": "bold white",
              "mention": "bold black on yellow", "dm": "bold bright_magenta", "border": "grey37",
              "box": "rounded", "servers": ["#5fd7ff", "#87d75f", "#ffd75f", "#d787ff", "#ff8787", "#5fffd7",
                                            "#ffaf5f"],
              "img": ((0, 0, 0), (235, 235, 235))},
}


# ---- typing rhythm ---------------------------------------------------------------
PAUSE_AFTER = {",": 2.5, ";": 2.5, ":": 2.5, ".": 4.0, "!": 4.0, "?": 4.0, "\u2026": 5.0}


def keystroke_times(text: str, cps: float, max_seconds: float, human: bool = True) -> list[float]:
    """Seconds from the start of a message until each character appears.

    Human mode: every key takes a slightly different time (log-normal jitter), short words come
    out in quick bursts, there are pauses after spaces and punctuation, and now and then a
    longer hesitation mid-sentence. The whole message is then scaled so it averages `cps`
    and never takes longer than `max_seconds`.
    """
    if not text:
        return []
    if not human:
        return [(i + 1) / cps for i in range(len(text))]
    delays, burst = [], 0
    for i, ch in enumerate(text):
        d = random.lognormvariate(0, 0.45)           # natural key-to-key variation
        if burst:                                    # a familiar word typed in one go
            d *= 0.45
            burst -= 1
        elif ch.isalpha() and random.random() < 0.12:
            burst = random.randint(2, 5)
        prev = text[i - 1] if i else ""
        if prev == " ":
            d *= random.uniform(1.2, 2.0)            # small gap between words
        if prev in PAUSE_AFTER:
            d *= PAUSE_AFTER[prev] * random.uniform(0.7, 1.3)
        if random.random() < 0.025:
            d += random.uniform(6, 16)               # stops to think
        delays.append(d)
    target = min(len(text) / cps, max_seconds)       # average speed, capped
    scale = target / sum(delays)
    out, t = [], 0.0
    for d in delays:
        t += d * scale
        out.append(t)
    return out


class State:
    """Feed state plus the typewriter queue.

    Messages carry a private "_reveal" key while they are animated: -1 = waiting their turn
    (not shown yet), 0..n = characters typed so far. No key = fully shown. Messages with images
    also get "_scan" (0..1) while their pictures print in, top to bottom, after the text.
    """

    def __init__(self, keep: int = 500, cps: float = 25, max_seconds: float = 6, human: bool = True,
                 scan_seconds: float = 1.5):
        self.messages: deque[dict] = deque(maxlen=keep)
        self.voice: dict[str, list[str]] = {}
        self.track: dict | None = None
        self.status = "connecting..."
        self.cps = cps                    # typing speed; 0 = no animation
        self.max_seconds = max_seconds    # long messages type faster so none takes longer than this
        self.loading = False              # True while the hub's connect-time snapshot is arriving
        self.loading_since = 0.0
        self.pending: deque[dict] = deque()
        self.typing: dict | None = None
        self.human = human
        self._clock = 0.0
        self._times: list[float] = []
        self.scan_seconds = scan_seconds  # time for one picture to print in

    def start_snapshot(self, now: float) -> None:
        self.messages.clear()  # the hub resends history in its snapshot
        self.pending.clear()
        self.typing = None
        self.loading, self.loading_since = True, now

    def apply(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "message":
            ev["_text"] = common.one_line(ev.get("content", ""))
            if self.cps > 0 and not self.loading:
                ev["_reveal"] = -1
                self.pending.append(ev)
            self.messages.append(ev)
        elif t == "voice":
            self.voice = ev.get("channels") or {}
        elif t == "nowplaying":
            self.track = ev.get("track")
            self.loading = False  # nowplaying is always the last event of the snapshot
        elif t == "error":
            self.status = f"hub error: {ev.get('text')}"

    def advance(self, dt: float) -> bool:
        """Type more characters. Returns True while something is being typed."""
        if self.typing is None:
            if not self.pending:
                return False
            self.typing, self._clock = self.pending.popleft(), 0.0
            self._times = keystroke_times(self.typing["_text"], self.cps, self.max_seconds, self.human)
            self.typing["_reveal"] = 0
        self._clock += dt * (1 + len(self.pending))  # catch up when messages are waiting
        typed = 0
        while typed < len(self._times) and self._times[typed] <= self._clock:
            typed += 1
        if typed < len(self._times):
            self.typing["_reveal"] = typed
            return True
        n_img = len(self.typing.get("images") or [])
        text_end = self._times[-1] if self._times else 0.0
        if n_img and self.scan_seconds > 0:
            frac = (self._clock - text_end) / (self.scan_seconds * n_img)
            if frac < 1:
                self.typing["_reveal"] = typed
                self.typing["_scan"] = max(0.0, frac)
                return True
        self.typing.pop("_reveal", None)
        self.typing.pop("_scan", None)
        self.typing = None
        return True


# ---- network ---------------------------------------------------------------------
async def follow(host: str, port: int, token: str, on_event, on_status) -> None:
    """Connect to the hub and call on_event for every event; reconnects forever."""
    while True:
        try:
            reader, writer = await asyncio.open_connection(host, port)
            writer.write(common.encode({"token": token, "role": "viewer"}))
            await writer.drain()
            on_status("connected", reset=True)
            while True:
                line = await asyncio.wait_for(reader.readline(), 90)  # hub pings every 30 s
                if not line:
                    raise ConnectionError("hub closed the connection")
                ev = json.loads(line)
                if ev.get("type") != "ping":
                    on_event(ev)
        except (OSError, ConnectionError, asyncio.TimeoutError, ValueError) as e:
            on_status(f"offline ({type(e).__name__}) - retrying", reset=False)
            await asyncio.sleep(5)


# ---- dashboard mode (rich) ------------------------------------------------------------
CURSOR = "\u2588"  # full block


def make_renderer(console, state: State, theme: dict, no_side: bool = False, blink=lambda: True,
                  image_style: str = "blocks", image_rows: int = 16):
    from rich.color import Color
    from rich.console import Group
    from rich.layout import Layout
    from rich.panel import Panel
    from rich.style import Style
    from rich.text import Text

    from rich import box as rbox
    BOX = {"rounded": rbox.ROUNDED, "square": rbox.SQUARE, "double": rbox.DOUBLE, "heavy": rbox.HEAVY}[theme["box"]]
    PANEL_STYLE = f"on {theme['bg']}"
    TITLE = theme.get("title", theme["accent"])
    DESKTOP = theme.get("desktop")
    TITLEBAR = theme.get("titlebar", False)  # full-width, left-aligned title bars (Windows 95 style)
    size = {"side": 30}  # outer width of the side column, set in render()

    def title_of(label: str, outer_width: int):
        """Panel title: a centred label, or a full-width Windows-style title bar."""
        if not TITLEBAR:
            return Text(f" {label.upper()} ", style=TITLE), "center"
        n = max(len(label) + 2, outer_width - 4)
        buttons = "_ X "
        bar = f" {label}"
        bar = bar + " " * max(1, n - len(bar) - len(buttons)) + buttons
        return Text(bar[:n], style=TITLE), "left"  # if set: panels become "windows" with a margin of desktop colour
    dark, bright = theme["img"]
    shades = [Color.from_rgb(*(round(d + (b - d) * (v / 255) ** 1.1) for d, b in zip(dark, bright)))
              for v in range(256)]
    dot_style = Style(color=shades[230])

    def image_rows_for(ev: dict, width: int) -> list:
        """Rendered rows (rich Text) for all of a message's pictures, cached per size."""
        key = (image_style, width, image_rows)
        cache = ev.setdefault("_img_cache", {})
        if key in cache:
            return cache[key]
        out = []
        try:
            import imaging
            for img in ev.get("images") or []:
                cols, rows = imaging.fit(img, max(4, width - 2), image_rows, image_style)
                for row in imaging.to_rows(img, cols, rows, image_style):
                    t = Text("  ")
                    if image_style == "blocks":
                        for ch, top, bot in row:
                            t.append(ch, Style(color=shades[top], bgcolor=shades[bot]))
                    else:
                        t.append(row, dot_style)
                    out.append(t)
        except ImportError:
            out = [Text("  [image - install Pillow to see it]", style=theme["dim"])]
        except Exception:
            out = [Text("  [image could not be shown]", style=theme["dim"])]
        cache.clear()  # only keep the current size
        cache[key] = out
        return out

    def server_style(name: str) -> str:
        servers = theme["servers"]
        return servers[common.stable_index(name, len(servers))] if servers else theme["accent"]

    def message_text(ev: dict, cursor: bool, width: int = 80) -> Text:
        t = header_text(ev, cursor)
        if ev.get("images") and not ("_reveal" in ev and "_scan" not in ev):  # pictures follow the text
            rows = image_rows_for(ev, width)
            if "_scan" in ev:
                rows = rows[:math.ceil(len(rows) * ev["_scan"])]
            for r in rows:
                t.append("\n")
                t.append_text(r)
        return t

    def header_text(ev: dict, cursor: bool) -> Text:
        content = ev.get("_text") or common.one_line(ev.get("content", ""))
        if "_reveal" in ev:
            content = content[:ev["_reveal"]]
        tail = CURSOR if cursor else ""
        if ev.get("mention"):
            return Text(f"{common.local_hhmm(ev.get('ts'))} {common.where(ev)} {ev.get('author')}: {content}{tail}",
                        style=theme["mention"])
        t = Text(style=theme["base"])
        t.append(common.local_hhmm(ev.get("ts")) + " ", style=theme["dim"])
        if common.is_dm(ev):
            t.append(common.where(ev) + " ", style=theme["dm"])
        else:
            t.append(common.where(ev) + " ", style=server_style(ev.get("server") or ""))
        t.append(f"{ev.get('author')}: ", style=theme["accent"])
        t.append(content)
        if tail:
            t.append(tail, style=theme["accent"])
        return t

    def feed_panel(width: int, height: int):
        rows_left, picked = height, []
        newest = True
        for ev in reversed(state.messages):
            if ev.get("_reveal") == -1:
                continue  # queued behind the message being typed
            # solid cursor while typing; blinking cursor on the newest line when idle
            if "_scan" in ev:
                cursor = False  # picture is printing
            else:
                cursor = newest and ("_reveal" in ev or (state.cps > 0 and blink()))
            newest = False
            txt = message_text(ev, cursor, width)
            rows = sum(max(1, math.ceil(len(line) / max(width, 1))) for line in txt.plain.split("\n"))
            if rows > rows_left:
                if not picked:  # one huge message: show as much as fits rather than nothing
                    txt.truncate(width * rows_left, overflow="ellipsis")
                    picked.append(txt)
                break
            picked.append(txt)
            rows_left -= rows
        body = Group(*([Text("")] * rows_left), *reversed(picked)) if picked else Text("no messages yet", style=theme["dim"])
        title, align = title_of("Discord", width + 4)
        sub = Text(f" {state.status} | {datetime.now():%H:%M} ", style=theme["dim"])
        return Panel(body, title=title, title_align=align, subtitle=sub, subtitle_align="right", box=BOX,
                     style=PANEL_STYLE,
                     border_style=theme["border"], padding=(0, 1))

    def voice_panel():
        t = Text(style=theme["base"])
        if not state.voice:
            t.append("nobody in voice", style=theme["dim"])
        for i, (channel, people) in enumerate(state.voice.items()):
            if i:
                t.append("\n")
            t.append(f"{channel}\n", style=theme["accent"])
            t.append("\n".join(f"  {p}" for p in people))
        title, align = title_of("Voice", size["side"])
        return Panel(t, title=title, title_align=align, border_style=theme["border"], padding=(0, 1),
                     box=BOX, style=PANEL_STYLE)

    def track_panel():
        tr = state.track
        if tr:
            t = Text(style=theme["base"])
            t.append(f"{tr.get('title')}\n", style=theme["accent"])
            t.append(str(tr.get("artist") or ""))
        else:
            t = Text("nothing playing", style=theme["dim"])
        title, align = title_of("Now Playing", size["side"])
        return Panel(t, title=title, title_align=align, border_style=theme["border"],
                     padding=(0, 1), box=BOX, style=PANEL_STYLE)

    def window(panel, pad):
        """Put a panel on the 'desktop' (themes with a desktop colour, e.g. win95)."""
        if not DESKTOP:
            return panel
        from rich.padding import Padding
        return Padding(panel, pad, style=f"on {DESKTOP}", expand=True)

    def render():
        w, h = console.size
        dx, dy = (3, 2) if DESKTOP else (0, 0)  # extra columns / rows taken by the desktop margin
        if no_side:
            return window(feed_panel(w - 4 - dx - 1, h - 2 - dy), (1, 2, 1, 2))
        side_w = max(26, w // 4)
        size["side"] = side_w - dx
        layout = Layout()
        layout.split_row(Layout(name="feed"), Layout(name="side", size=side_w))
        layout["side"].split_column(
            Layout(window(voice_panel(), (1, 2, 0, 1)), name="voice"),
            Layout(window(track_panel(), (1, 2, 1, 1)), name="np", size=4 + dy))
        layout["feed"].update(window(feed_panel(w - side_w - 4 - dx, h - 2 - dy), (1, 1, 1, 2)))
        return layout

    return render


def run_dashboard(args, theme: dict) -> None:
    from rich.console import Console
    from rich.live import Live

    console = Console()
    state = State(cps=args.cps, max_seconds=args.max_seconds, human=args.human, scan_seconds=args.scan_seconds)
    blink_hz = 1.0  # cursor on/off cycles per second when idle

    def blink() -> bool:
        return int(time.monotonic() * blink_hz * 2) % 2 == 0

    render = make_renderer(console, state, theme, args.no_side, blink, args.image_style, args.image_rows)

    async def amain():
        with Live(render(), console=console, screen=True, auto_refresh=False) as live:
            def redraw():
                live.update(render(), refresh=True)

            def on_event(ev):
                state.apply(ev)
                if not state.loading:  # don't redraw 200 times while history loads
                    redraw()

            def on_status(text, reset):
                if reset:
                    state.start_snapshot(time.monotonic())
                state.status = text
                redraw()

            async def ticker():  # typing animation, cursor blink, clock, terminal resize
                last = time.monotonic()
                last_draw, last_blink, last_reveal = 0.0, None, None
                while True:
                    now = time.monotonic()
                    dt, last = now - last, now
                    if state.loading and now - state.loading_since > 5:
                        state.loading = False  # safety net if the snapshot never finishes
                    busy = state.advance(dt)
                    reveal = ((id(state.typing), state.typing.get("_reveal"), round(state.typing.get("_scan", 0), 2))
                              if state.typing else None)
                    b = blink()
                    # redraw only when a character appeared, the cursor blinked, or every 2 s (clock/resize)
                    if reveal != last_reveal or b != last_blink or now - last_draw > 2:
                        redraw()
                        last_draw, last_blink, last_reveal = now, b, reveal
                    await asyncio.sleep(1 / 120 if busy else 0.05)

            await asyncio.gather(follow(args.host, args.port, args.token, on_event, on_status), ticker())

    asyncio.run(amain())


# ---- plain mode (SSH / serial / dumb terminals) -------------------------------------------
def run_plain(args) -> None:
    ansi = not args.mono
    width = args.width

    queue: asyncio.Queue = asyncio.Queue()
    loading = {"on": False}

    def write(text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    def on_event(ev):
        if ev.get("type") == "nowplaying":
            loading["on"] = False  # end of the connect-time snapshot
        if ev.get("type") != "message":
            return
        prefix = f"{common.local_hhmm(ev.get('ts'))} {common.where(ev)} {ev.get('author')}: "
        body = common.one_line(ev.get("content", ""))
        if width:
            body = body[:max(0, width - len(prefix))]
            prefix = prefix[:width]
        start = ""
        if ansi and ev.get("mention"):
            start = "\x1b[7m"    # reverse video (works on real VT100/VT220s)
        elif ansi and common.is_dm(ev):
            start = "\x1b[1m"    # bold
        instant = loading["on"] or args.cps <= 0
        queue.put_nowait((start, prefix, body, instant))
        if ev.get("images"):
            try:
                import imaging
                cols_max = (width or 80) - 2
                for img in ev["images"]:
                    cols, rows = imaging.fit(img, cols_max, args.image_rows, "ascii")
                    lines = imaging.to_rows(img, cols, rows, "ascii")
                    for line in lines:
                        queue.put_nowait(("", "  " + line, "", instant, args.scan_seconds / max(1, len(lines))))
            except ImportError:
                queue.put_nowait(("", "  [image - install Pillow to see it]", "", True))

    def on_status(text, reset):
        if reset:
            loading["on"] = True
        queue.put_nowait(("", f"-- {text} --", "", True))

    async def printer():
        # the terminal's own cursor follows the text, so it looks typed on a real terminal too
        while True:
            start, prefix, body, instant, *row_delay = await queue.get()
            if row_delay and not instant:
                await asyncio.sleep(row_delay[0] / (1 + queue.qsize() // 20))  # printer-style row feed
            write(start + prefix)
            if instant or not body:
                write(body)
            else:
                prev = 0.0
                for ch, at in zip(body, keystroke_times(body, args.cps, args.max_seconds, args.human)):
                    await asyncio.sleep((at - prev) / (1 + queue.qsize()))
                    prev = at
                    write(ch)
            write(("\x1b[0m" if start else "") + "\r\n")

    async def amain():
        await asyncio.gather(follow(args.host, args.port, args.token, on_event, on_status), printer())

    asyncio.run(amain())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--theme", choices=sorted(THEMES))
    ap.add_argument("--no-side", action="store_true", help="feed only, no voice / now-playing column")
    ap.add_argument("--plain", action="store_true", help="scrolling plain lines instead of the dashboard")
    ap.add_argument("--mono", action="store_true", help="plain mode: no escape codes at all")
    ap.add_argument("--width", type=int, default=0, help="plain mode: cut lines to N columns (e.g. 80)")
    ap.add_argument("--cps", type=float, help="typing speed in characters per second (0 = no typing effect)")
    ap.add_argument("--no-typing", action="store_true", help="show messages instantly")
    ap.add_argument("--steady", action="store_true", help="type at an even pace instead of human rhythm")
    ap.add_argument("--image-style", choices=["blocks", "braille", "ascii"], help="how pictures are drawn")
    args = ap.parse_args()

    v = common.load_config(args.config).get("viewer", {})
    args.host = args.host or v.get("hub_host", "127.0.0.1")
    args.port = args.port or int(v.get("hub_port", common.DEFAULT_PORT))
    args.token = v["token"]
    args.human = not args.steady and v.get("typing_style", "human") != "steady"
    default_cps = 25 if args.human else 60    # human rhythm needs room between keys to be visible
    args.cps = 0 if args.no_typing else (args.cps if args.cps is not None
                                         else float(v.get("typing_cps", default_cps)))
    args.max_seconds = float(v.get("typing_max_seconds", 6))
    args.image_style = args.image_style or v.get("image_style", "blocks")
    args.image_rows = int(v.get("image_rows", 16))
    args.scan_seconds = float(v.get("image_scan_seconds", 1.5)) if args.cps > 0 else 0
    theme = THEMES[args.theme or v.get("theme", "amber")]
    try:
        run_plain(args) if args.plain else run_dashboard(args, theme)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
