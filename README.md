# Terminal Tickler

A read-only Discord ticker for a terminal. It shows your server's messages, your Discord DMs,
who's in voice, and your Spotify track, styled like an amber CRT terminal.

```
Discord (your server) ──> hub_bot.py  (UCS container, always on) ──┬──> viewer.py on the bar display
Windows toasts (Discord DMs only) ──> notifier.py (PC) ──────────────┘    viewer.py --plain over SSH / serial
```

| File | Runs on | Purpose |
|---|---|---|
| `hub_bot.py` | UCS (Docker) or the PC | Discord bot for one server, plus the TCP hub that viewers connect to |
| `notifier.py` | Windows PC | Forwards **only Discord** toasts (DMs, group DMs, mentions elsewhere) to the hub |
| `viewer.py` | PC / Pi / anything | Full-screen dashboard, or `--plain` scrolling lines for SSH and serial |
| `common.py` | everywhere | Shared helpers; keep it next to the other scripts |

Requires Python 3.11+. Nothing here can send to Discord: the bot only reads.

---

## 1. Create the bot (5 min)

1. <https://discord.com/developers/applications> → **New Application** → name it (e.g. "Ticker").
2. **Bot** tab → **Reset Token** → copy it. This is your `DISCORD_TOKEN`; treat it like a password.
3. Same tab, **Privileged Gateway Intents**: turn on **Message Content**, **Server Members**, and
   **Presence** (Presence is only needed for Spotify now-playing).
4. **OAuth2 → URL Generator**: scope `bot`; permissions **View Channels** and **Read Message History**.
   Open the generated URL and add the bot to your server.
5. In Discord: Settings → Advanced → **Developer Mode** on. Then right-click your server icon →
   *Copy Server ID* (`guild_id`), and right-click yourself → *Copy User ID* (`my_user_id`).

The bot only sees channels its role can view. To hide a channel, deny the bot's role access to it,
or list it in `muted_channels`.

## 2. Config

Copy `config.example.toml` to `config.toml` and fill it in. Generate the shared token with:

```
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Use the same token in `[hub]`, `[notifier]` and `[viewer]`. In `[notifier].skip_servers`, put your
server's exact name so its toasts don't double up with the bot's feed.

## 3a. Run everything on the PC (local test)

All three programs on one Windows machine; nothing leaves the PC. In PowerShell:

```powershell
cd C:\terminal-tickler
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements-hub.txt -r requirements-pc.txt
```

In `config.toml`, set `[hub].host = "127.0.0.1"` (local only, no firewall prompt) and leave
`hub_host = "127.0.0.1"` in `[notifier]` and `[viewer]`.

Open three terminal tabs, run `.\.venv\Scripts\Activate.ps1` in each, then:

```powershell
# Tab 1: hub + bot (token only lives in this session)
$env:DISCORD_TOKEN = "paste-bot-token-here"
py hub_bot.py --config config.toml

# Tab 2: Discord DM forwarder
py notifier.py --config config.toml

# Tab 3: the display
py viewer.py --config config.toml
```

Tab 1 should log `Logged in as <bot>, watching '<your server>'`. Post in your server, or have someone
DM you while Discord is minimised, and the message shows up in tab 3.

To move to the UCS later: run step 3 there, set `hub_host` in `[notifier]` and `[viewer]` to the
UCS's IP, and stop running `hub_bot.py` on the PC.

## 3b. Hub on the UCS (Docker)

```
mkdir terminal-tickler && cd terminal-tickler      # copy the repo files + config.toml here
echo "DISCORD_TOKEN=xxxxx" > .env
docker compose up -d --build
docker compose logs -f                     # expect: "Logged in as Ticker#1234, watching '<server>'"
```

Port 7777 carries your server's messages in plain text, so firewall it to your LAN or the PC's IP.
This is meant for a trusted LAN; it isn't hardened for the internet.

(No Docker? `pip install -r requirements-hub.txt`, then `DISCORD_TOKEN=... python hub_bot.py`.)

## 4. PC: viewer + notifier (when the hub runs on the UCS)

```
pip install -r requirements-pc.txt
```

**Test the display first, without Discord.** Run a throwaway hub that generates fake messages:

```
py hub_bot.py --config config.toml --no-discord --demo     # in one window (set hub_host to 127.0.0.1)
py viewer.py --config config.toml                          # in another
```

**Notifier:**

1. Settings → Privacy & security → Notifications → allow apps to access your notifications.
2. Discord → User Settings → Notifications → **Enable Desktop Notifications** on.
3. Run `py notifier.py --config config.toml --debug`, then have someone DM you while Discord is
   minimised. You should see lines like `[Discord] ['sarah', 'hey you around?']`. Debug mode prints
   toasts from every app locally and forwards nothing, so you can check exactly what will and
   won't pass the filter.
4. Run it for real: `py notifier.py --config config.toml`

Notes on how toasts work:
- Discord only raises a toast when its window isn't focused, so DMs you read live in the app won't
  appear in the feed. That's usually what you want.
- Do Not Disturb / Focus hides the pop-ups, but the toasts still land in the notification centre,
  so the notifier still sees them.
- Only toasts whose app name contains an entry in `apps` (default `Discord`) are forwarded.
  Snipping Tool, Windows Update, etc. are dropped on the PC and never sent anywhere.

## 5. Bar display: Windows Terminal with the CRT effect

1. Install the **VT323** font (Google Fonts), or change the font face to `Cascadia Mono`.
2. Open Windows Terminal → Settings → **Open JSON file**. Add the `profile` from
   `windows-terminal-profile.json` to `profiles.list` and the `scheme` to `schemes`, then fix the paths.
   `experimental.retroTerminalEffect` adds the scanlines and glow.
3. Open it full screen on the bar display:

```
wt --pos 0,1440 --fullscreen -p "Terminal Tickler"
```

`--pos` is the top-left corner of the bar display in Windows' virtual desktop coordinates; adjust
it to your monitor layout (Settings → System → Display shows the arrangement).

## 6. One-click start (recommended)

1. Save the bot token permanently for your Windows user (once, in PowerShell):
   ```powershell
   [Environment]::SetEnvironmentVariable("DISCORD_TOKEN", "your-token", "User")
   ```
2. Create the desktop shortcuts (once, from this folder):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\make-shortcuts.ps1            # desktop only
   powershell -ExecutionPolicy Bypass -File .\make-shortcuts.ps1 -Startup   # desktop + start at login
   ```
3. **Terminal Tickler** on the desktop starts the hub and notifier hidden and opens the viewer.
   Clicking it again restarts everything. **Stop Terminal Tickler** shuts it all down.
   Logs go to `hub.log` and `notifier.log` in this folder.

When the hub moves to the UCS, set `$RunHubLocally = $false` at the top of `start-feed.ps1`.

## 6b. Start at login (manual alternative)

Press Win+R, type `shell:startup`, and create two shortcuts there:

- `pythonw.exe C:\terminal-tickler\notifier.py --config C:\terminal-tickler\config.toml --log-file C:\terminal-tickler\notifier.log`
  (pythonw runs without a console window)
- `wt.exe --pos 0,1440 --fullscreen -p "Terminal Tickler"`

## Viewer options

```
viewer.py --theme bios                  # or set theme in config.toml; see list below
viewer.py --no-side                     # feed only, no voice / now-playing column
viewer.py --cps 15                      # slower typing (default 25 human / 60 steady; typing_cps in config)
viewer.py --no-typing                   # messages appear instantly
viewer.py --steady                      # even typing pace instead of the human rhythm
viewer.py --image-style braille         # pictures as dot matrix (blocks | braille | ascii)
viewer.py --plain                       # scrolling lines: SSH sessions, Pi, serial terminals
viewer.py --plain --mono --width 80     # no escape codes, 80 columns, for a real VT or teletype
```

New messages type out character by character, with a human rhythm (uneven keystrokes, quick
bursts, pauses after punctuation, the odd hesitation), behind a block cursor, which blinks after the
newest message when the feed is idle. History shown when the viewer connects appears instantly,
and typing speeds up when several messages arrive at once, so the feed never falls behind.
`--plain` mode types too (the terminal's own cursor follows the text).

Images posted in the server (uploads and link previews such as Tenor GIFs, first frame only) are
drawn under the message in the theme's colour and print in row by row. The hub shrinks each one to
a small grayscale grid with Pillow, so viewers on any machine can redraw it at their own size.
Images are only downloaded from Discord's own CDN. DM images can't be shown: Windows notifications
don't carry them. If a style looks wrong, your terminal font may lack those characters: try another
style or font.

In the dashboard, DMs are bold and anything that mentions you, replies to you, or uses @everyone
is shown in reverse video. In `--plain` mode, mentions use reverse video and DMs use bold, both
plain VT100 escape codes. To send to a serial port from a Pi:

```
stty -F /dev/ttyUSB0 9600 cs8 -parenb -cstopb
python3 viewer.py --config config.toml --plain --width 80 > /dev/ttyUSB0
```

## Themes

Set `theme` under `[viewer]` in `config.toml`, then restart. Each theme paints its own background,
so there's no need to change the Windows Terminal colour scheme.

| Theme | Look |
|---|---|
| `amber` | Amber phosphor terminal |
| `green` | Green phosphor terminal |
| `mono` | Grey on black, white-phosphor monitor |
| `dos` | MS-DOS VGA text mode: grey on black, servers in VGA colours |
| `bios` | Award-BIOS setup screen: white on blue, yellow names, red highlight bar, double lines |
| `norton` | Norton Commander: cyan on blue, cyan selection bar |
| `win95` | Windows 95: grey windows with navy title bars on the #008080 teal desktop |
| `teal` | Flat Windows 95 teal, black text, navy highlight |
| `mirc` | mIRC (1995): black on white, mIRC nick colours |
| `matrix` | The Matrix (1999): code green on black |
| `color` | Modern full colour |

## Limits and next steps

- **DM text comes from toasts.** If Discord truncates a long DM in the toast, the feed shows the
  truncated text. Images in DMs show only whatever text Discord puts in the toast.
- **Toast title format:** the notifier assumes `user`, `user (Group)` and
  `user (#channel, Server)`. If `--debug` shows something different, adjust `SERVER_RE` /
  `GROUP_RE` at the top of `notifier.py`.
- **Edits and deletes** aren't reflected; the feed is append-only.
- Things that would be easy to add later: Home Assistant alerts as another source, an unread-DM
  counter, a quiet-hours dim mode, per-channel colours.
