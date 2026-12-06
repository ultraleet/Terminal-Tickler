"""Terminal Tickler hub + bot.

Runs a read-only Discord bot for ONE server and a small TCP hub that fans the feed out
to any number of viewers (viewer.py) and accepts extra messages from sources
(notifier.py on the Windows PC).

    DISCORD_TOKEN=... python hub_bot.py --config config.toml
    python hub_bot.py --config config.toml --no-discord --demo     # test the display without Discord
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
from collections import deque

import common

log = logging.getLogger("hub")

PING_SECONDS = 30
MAX_FIELD = 2000  # cap text fields coming from sources


class Hub:
    def __init__(self, token: str, history: int = 200):
        if not token or token.startswith("change-me"):
            raise SystemExit("Set [hub].token in config.toml (or HUB_TOKEN) to a long random string.")
        self.token = token
        self.history: deque[dict] = deque(maxlen=history)
        self.voice: dict[str, list[str]] = {}
        self.nowplaying: dict | None = None
        self.viewers: set[asyncio.Queue] = set()

    # ---- state ---------------------------------------------------------------
    def publish(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "message":
            self.history.append(ev)
        elif t == "voice":
            if ev.get("channels") == self.voice:
                return
            self.voice = ev.get("channels") or {}
        elif t == "nowplaying":
            if ev.get("track") == self.nowplaying:
                return
            self.nowplaying = ev.get("track")
        for q in list(self.viewers):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass  # a stuck viewer just misses events; it gets a fresh snapshot on reconnect

    def snapshot(self) -> list[dict]:
        return [*self.history,
                {"type": "voice", "channels": self.voice},
                {"type": "nowplaying", "track": self.nowplaying}]

    # ---- network -------------------------------------------------------------
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        try:
            try:
                hello = json.loads(await asyncio.wait_for(reader.readline(), 10))
            except (asyncio.TimeoutError, ValueError, UnicodeDecodeError):
                return
            if not isinstance(hello, dict) or hello.get("token") != self.token:
                log.warning("rejected %s (bad token)", peer)
                writer.write(common.encode({"type": "error", "text": "bad token"}))
                await writer.drain()
                return
            role = hello.get("role")
            log.info("%s connected as %s", peer, role)
            if role == "viewer":
                await self._serve_viewer(writer)
            elif role == "source":
                await self._serve_source(reader, peer)
        except (ConnectionError, OSError):
            pass
        finally:
            log.info("%s disconnected", peer)
            writer.close()

    async def _serve_viewer(self, writer: asyncio.StreamWriter) -> None:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        for ev in self.snapshot():
            writer.write(common.encode(ev))
        await writer.drain()
        self.viewers.add(q)
        try:
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), PING_SECONDS)
                except asyncio.TimeoutError:
                    ev = {"type": "ping"}
                writer.write(common.encode(ev))
                await writer.drain()
        finally:
            self.viewers.discard(q)

    async def _serve_source(self, reader: asyncio.StreamReader, peer) -> None:
        while line := await reader.readline():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict) or ev.get("type") != "message":
                continue
            clean = common.make_message(
                source="notify",
                author=str(ev.get("author") or "?")[:100],
                content=str(ev.get("content") or "")[:MAX_FIELD],
                server=(str(ev["server"])[:100] if ev.get("server") else None),
                channel=(str(ev["channel"])[:100] if ev.get("channel") else None),
                mention=bool(ev.get("mention")),
                ts=str(ev["ts"]) if ev.get("ts") else None,
            )
            self.publish(clean)


# ---- Discord bot ---------------------------------------------------------------
def build_bot(cfg: dict, hub: Hub):
    import discord  # imported here so --no-discord works without the package

    d = cfg["discord"]
    guild_id = int(d["guild_id"])
    my_id = int(d.get("my_user_id") or 0) or None
    allow = {str(x) for x in d.get("channels", [])}
    mute = {str(x) for x in d.get("muted_channels", [])}
    show_spotify = bool(d.get("show_spotify", True)) and my_id is not None

    intents = discord.Intents.default()
    intents.message_content = True                 # privileged: toggle in the Developer Portal
    intents.members = True                         # privileged: needed for reliable voice member names
    intents.presences = show_spotify               # privileged: only needed for Spotify now-playing
    client = discord.Client(intents=intents)

    def channel_names(ch) -> set[str]:
        names = {str(ch.id), getattr(ch, "name", "")}
        parent = getattr(ch, "parent", None)  # threads / forum posts
        if parent is not None:
            names |= {str(parent.id), parent.name}
        return names

    def channel_ok(ch) -> bool:
        names = channel_names(ch)
        if names & mute:
            return False
        return not allow or bool(names & allow)

    def channel_label(ch) -> str:
        parent = getattr(ch, "parent", None)
        return f"{parent.name}/{ch.name}" if parent is not None else ch.name

    def voice_snapshot(guild) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for vc in [*guild.voice_channels, *guild.stage_channels]:
            names = []
            for m in vc.members:
                vs, flag = m.voice, ""
                if vs is not None:
                    if vs.self_deaf or vs.deaf:
                        flag = " (deaf)"
                    elif vs.self_mute or vs.mute:
                        flag = " (muted)"
                    if vs.self_stream:
                        flag += " [live]"
                names.append(m.display_name + flag)
            if names:
                out[vc.name] = names
        return out

    def spotify_of(member) -> dict | None:
        if member is None:
            return None
        for a in member.activities:
            if isinstance(a, discord.Spotify):
                return {"title": a.title, "artist": a.artist, "album": a.album}
        return None

    def push_state(guild) -> None:
        hub.publish({"type": "voice", "channels": voice_snapshot(guild)})
        if show_spotify:
            hub.publish({"type": "nowplaying", "track": spotify_of(guild.get_member(my_id))})

    @client.event
    async def on_ready():
        guild = client.get_guild(guild_id)
        if guild is None:
            log.error("Bot is logged in as %s but is not in guild %s - invite it first.", client.user, guild_id)
            return
        log.info("Logged in as %s, watching '%s'", client.user, guild.name)
        push_state(guild)

    want_images = bool(d.get("images", True))
    image_max = int(d.get("image_max", 2))
    image_bytes_max = 15 * 1024 * 1024
    cdn_hosts = ("cdn.discordapp.com", "media.discordapp.net", "images-ext-1.discordapp.net",
                 "images-ext-2.discordapp.net")
    http: dict = {}

    def is_image(a) -> bool:
        return (a.content_type or "").startswith("image/") or a.filename.lower().endswith(
            (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"))

    async def fetch_cdn(url: str) -> bytes | None:
        """Download from Discord's own CDN / image proxy only (never arbitrary hosts)."""
        import aiohttp
        from urllib.parse import urlparse

        if urlparse(url).hostname not in cdn_hosts:
            return None
        if "s" not in http:
            http["s"] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        try:
            async with http["s"].get(url) as r:
                if r.status != 200:
                    return None
                data = await r.content.read(image_bytes_max + 1)
                return data if len(data) <= image_bytes_max else None
        except Exception:
            return None

    async def grab_images(msg) -> list[dict]:
        """Grayscale grids for the message's images: uploads first, then link previews."""
        import imaging

        raws: list[bytes] = []
        for a in msg.attachments:
            if len(raws) >= image_max:
                break
            if is_image(a) and a.size <= image_bytes_max:
                try:
                    raws.append(await a.read())
                except Exception:
                    pass
        for e in msg.embeds:
            if len(raws) >= image_max:
                break
            src = e.image.proxy_url or e.thumbnail.proxy_url or e.image.url or e.thumbnail.url
            if src and (raw := await fetch_cdn(src)):
                raws.append(raw)
        grids = []
        for raw in raws:
            g = await asyncio.to_thread(imaging.encode_image, raw)  # keep the bot responsive
            if g:
                grids.append(g)
        return grids

    @client.event
    async def on_message(msg):
        if msg.guild is None or msg.guild.id != guild_id or not channel_ok(msg.channel):
            return
        images: list[dict] = []
        if want_images:
            # Discord adds link previews (Tenor GIFs etc.) a moment after the message arrives
            if not msg.embeds and "http" in msg.content and not any(is_image(a) for a in msg.attachments):
                await asyncio.sleep(2)
                try:
                    msg = await msg.channel.fetch_message(msg.id)
                except Exception:
                    pass
            try:
                images = await grab_images(msg)
            except Exception as e:
                log.warning("image conversion failed: %s", e)
        parts = [msg.clean_content] if msg.clean_content else []
        parts += [f"[file: {a.filename}]" for a in msg.attachments if not (images and is_image(a))]
        parts += [f"[sticker: {s.name}]" for s in msg.stickers]
        if not parts and msg.embeds and not images:
            e = msg.embeds[0]
            parts.append(f"[embed: {e.title or e.url or 'link'}]")
        if not parts and not images:
            return
        mention = False
        if my_id:
            ref = msg.reference.resolved if msg.reference else None
            mention = (any(u.id == my_id for u in msg.mentions) or msg.mention_everyone
                       or (isinstance(ref, discord.Message) and ref.author.id == my_id))
        ev = common.make_message(
            source="discord",
            server=msg.guild.name,
            channel=channel_label(msg.channel),
            author=msg.author.display_name,
            content=" ".join(parts),
            mention=mention,
            ts=msg.created_at.isoformat(timespec="seconds"),
        )
        if images:
            ev["images"] = images
        hub.publish(ev)

    @client.event
    async def on_voice_state_update(member, before, after):
        if member.guild.id == guild_id:
            hub.publish({"type": "voice", "channels": voice_snapshot(member.guild)})

    @client.event
    async def on_presence_update(before, after):
        if show_spotify and after.id == my_id and after.guild.id == guild_id:
            hub.publish({"type": "nowplaying", "track": spotify_of(after)})

    return client


# ---- demo feed (no Discord needed) ---------------------------------------------------
async def demo_feed(hub: Hub) -> None:
    people = ["dave", "mike", "sarah", "jt", "HA-bot"]
    lines = ["anyone up for stalker tonight", "ya after 9", "pond pump: OFF", "lol",
             "did the new firmware fix the fan curve?", "brb dinner",
             "this is a deliberately long message to check how wrapping looks on a short wide bar display "
             "when someone pastes a whole paragraph into the channel"]
    hub.publish({"type": "voice", "channels": {"General": ["dave", "mike (muted)"], "AFK": ["jt"]}})
    hub.publish({"type": "nowplaying", "track": {"title": "Wish You Were Here", "artist": "Pink Floyd",
                                                 "album": "Wish You Were Here"}})
    demo_img = None
    try:
        import imaging
        from PIL import Image, ImageDraw
        im = Image.new("L", (240, 160), 20)
        dr = ImageDraw.Draw(im)
        dr.ellipse((70, 20, 170, 120), fill=230)           # a moon over hills
        dr.ellipse((95, 30, 175, 110), fill=20)
        dr.polygon([(0, 160), (60, 100), (130, 150), (200, 90), (240, 130), (240, 160)], fill=120)
        buf = __import__("io").BytesIO()
        im.save(buf, "PNG")
        demo_img = imaging.encode_image(buf.getvalue())
    except ImportError:
        pass
    while True:
        await asyncio.sleep(random.uniform(1.5, 4))
        roll = random.random()
        if demo_img and roll < 0.1:
            ev = common.make_message(source="discord", server="LAN Crew", channel="general",
                                     author="jt", content="check this out")
            ev["images"] = [demo_img]
            hub.publish(ev)
            continue
        if roll < 0.12:
            hub.publish(common.make_message(source="notify", author="sarah", content="hey you around?"))
        else:
            hub.publish(common.make_message(
                source="discord", server="LAN Crew", channel=random.choice(["general", "homelab"]),
                author=random.choice(people), content=random.choice(lines), mention=roll > 0.9))


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--no-discord", action="store_true", help="run the hub only")
    ap.add_argument("--demo", action="store_true", help="generate fake messages for testing the display")
    ap.add_argument("--log-file", help="log here instead of the console (use with pythonw.exe)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        filename=args.log_file)

    cfg = common.load_config(args.config)
    h = cfg.get("hub", {})
    hub = Hub(os.environ.get("HUB_TOKEN") or h.get("token", ""), int(h.get("history", 200)))
    host, port = h.get("host", "0.0.0.0"), int(h.get("port", common.DEFAULT_PORT))
    server = await asyncio.start_server(hub.handle, host, port)
    log.info("hub listening on %s:%s", host, port)

    tasks = [asyncio.create_task(server.serve_forever())]
    if args.demo:
        tasks.append(asyncio.create_task(demo_feed(hub)))
    if not args.no_discord:
        token = os.environ.get("DISCORD_TOKEN")
        if not token:
            raise SystemExit("Set the DISCORD_TOKEN environment variable (or use --no-discord).")
        client = build_bot(cfg, hub)
        tasks.append(asyncio.create_task(client.start(token)))
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
