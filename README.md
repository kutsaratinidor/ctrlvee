# CtrlVee

A Discord bot that controls a local VLC player and exposes playback controls, playlist search, queueing, scheduling, watch-folder ingestion, and metadata lookups.

## What It Does

- Controls VLC playback from Discord (`play`, `pause`, `next`, `rewind`, speed, shuffle, etc.)
- Lets users browse/search the active VLC playlist with paginated embeds
- Supports a soft queue system that works with VLC shuffle behavior
- Schedules playlist items using Philippines time (`Asia/Manila`); schedule times are also shown in each viewer's local timezone
- Watches folders for new media and enqueues files automatically
- Enriches now-playing/status messages with TMDB movie/TV metadata
- Optionally shows recent downloads from one or more Radarr instances
- Optionally auto-joins a voice channel so the bot stays visibly present

## Requirements

- Python `3.10+`, with the `venv` and `pip` modules available (see below)
- VLC Media Player with HTTP interface enabled
- A Discord bot token
- TMDB API key (required — the bot won't start without one)

### Installing Python

- **macOS**: `brew install python3` (includes `venv`/`pip`), or download from [python.org](https://www.python.org/downloads/).
- **Windows**: download from [python.org](https://www.python.org/downloads/) and check "Add python.exe to PATH" during install.
- **Debian/Ubuntu**: the system `python3` package alone is not enough — `venv` and `pip` are separate packages:
  ```bash
  sudo apt install python3 python3-venv python3-pip
  ```
  If you already ran `setup.py` before installing `python3-pip`, delete `.venv` and re-run it.

## Quick Setup

The fastest way to get running is the setup script, which creates the virtual environment, installs dependencies, and walks you through the essential `.env` settings:

```bash
# macOS/Linux
python3 setup.py

# Windows
python setup.py
```

Then start the bot:

```bash
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell
# .\.venv\Scripts\Activate.ps1

python bot.py
```

Re-running `setup.py` is safe — it won't recreate an existing `.venv` or overwrite an existing `.env`.

The setup script only configures the essentials needed to get online (Discord token, allowed roles, command mode, VLC connection, TMDB key — required, not optional, since the bot won't start without it). It also disables voice auto-join by default, since no voice channel is collected. For watch folders, Radarr, voice auto-join, and other optional features, edit `.env` directly — see [Configuration](#configuration) below.

### Manual Setup

If you'd rather do it by hand:

1. Clone this repository.
2. Create and activate a virtual environment.
3. Install dependencies.
4. Copy `template.env` to `.env` and configure values.
5. Start the bot.

```bash
# 1) create venv
python3 -m venv .venv

# 2) activate
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell
# .\.venv\Scripts\Activate.ps1

# 3) install deps
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# 4) configure env
cp template.env .env

# 5) run
python bot.py
```

### Run as a Service (Linux, systemd)

To keep the bot running after you log out, start it on boot, and bring it back after `/admin upgrade`, run it under systemd. A sample unit is in `scripts/ctrlvee.service`:

```bash
sudo cp scripts/ctrlvee.service /etc/systemd/system/ctrlvee.service
sudo nano /etc/systemd/system/ctrlvee.service   # set User, WorkingDirectory and ExecStart
sudo systemctl daemon-reload
sudo systemctl enable --now ctrlvee
```

- `User` must be an account that exists and owns the checkout and `.venv`; a missing one fails with `status=217/USER`.
- `ExecStart` points at the venv's Python, so there's no need to activate the venv.
- `WorkingDirectory` is the checkout: `.env` is read from there and the bot's JSON files are written there.
- Keep `Restart=always`: `/admin upgrade` exits cleanly, and `on-failure` would leave the bot stopped.

Logs go to the systemd journal:

```bash
journalctl -u ctrlvee -f                    # follow live
journalctl -u ctrlvee --since "1 hour ago"
journalctl -u ctrlvee -p err                # errors only
systemctl status ctrlvee                    # running or not, plus the last lines
sudo systemctl restart ctrlvee              # restart; use stop to keep it down
```

Add yourself to the `systemd-journal` group to read logs without `sudo`. If the logs vanish on reboot, the journal is in memory only; `sudo mkdir -p /var/log/journal && sudo systemctl restart systemd-journald` keeps them on disk.

### Status Page for a Dashboard

Each bot can serve a read-only JSON status page, so one dashboard can watch several bots. It's off unless you set a port and a token in `.env`:

```bash
STATUS_PORT=8765
STATUS_TOKEN=<long random string>   # python3 -c "import secrets; print(secrets.token_urlsafe(32))"
STATUS_LABEL=living-room            # optional: this bot's name on the dashboard
```

```bash
curl -H "Authorization: Bearer $STATUS_TOKEN" http://bot-host:8765/status
```

It listens on every network interface so other machines on the LAN can reach it. Without a `CONTROL_TOKEN` it answers only `GET /status`, with no actions. A request without the right token gets `401`. If the port is set without a token, or the port is in use, the page stays off and the bot logs why. Use it on a network you trust; it's plain HTTP.

The response holds:

- `bot`: name, label, version, uptime, server name, Discord latency
- `health`: `ok` overall, plus VLC, voice connection and watch-folder scanner each as `ok`, `down`/`stopped` or `off`
- `now_playing`: state, title, episode, position and length in seconds, volume, shuffle, playback rate, and `tmdb` when TMDB matched the file: title, link, poster, plot, release date, runtime, rating and genres. It's the same match as the Now Playing announcement, looked up once per file
- `playlist_size`, `queue` (the soft queue in order) and `schedules` (soonest first, Philippines time)
- `voice_room`: the voice channel and the display names of people in it, leaving out bots and `STATS_EXCLUDED_USER_IDS` (the streaming account), as the watch stats do
- `recently_watched`: the last 5 titles from the `/stats` Recently Watched list
- `host`: CPU, load, memory, free disk, host uptime and the bot's own memory, as on `/system status`
- `recent_errors`: the last 20 warnings and errors since the bot started, newest first, with values like `api_key=` and `token=` masked

#### Dashboard actions

Set `CONTROL_TOKEN` as well, to a different random string from `STATUS_TOKEN`, and the dashboard can run owner actions on the bot through the same port. They're off without it, and also off if it matches `STATUS_TOKEN`, so the token the dashboard reads with can't run anything.

```bash
curl -X POST -H "Authorization: Bearer $CONTROL_TOKEN" http://bot-host:8765/actions/cleanup-playlist
```

- `POST /actions/cleanup-playlist`: the `/admin cleanup-playlist` removal of missing files. Returns `removed` and the cleaned names of up to 50 removed `items`.
- `POST /actions/upgrade`: the `/admin upgrade` pull. Returns `restarting`, the `running_version` and git's `message`. With new code the bot closes a second after answering, and your process manager (systemd, NSSM, pm2) starts it on the new version.

Each action runs one at a time: asking again while it's running gets `409`. The read token, a missing token or a wrong one gets `401`, and an unknown action `404`. Every action is logged as a warning with the caller's address, so it also shows in the dashboard's recent warnings.

It never includes `.env` values, hostnames or file paths.

## VLC Setup

Enable VLC's web interface before running the bot:

1. Open VLC settings.
2. Go to main interface options.
3. Enable `Web` interface.
4. Set password (if desired) and restart VLC.

Use `.env` values for connection:
- `VLC_HOST` (default `localhost`)
- `VLC_PORT` (default `8080`)
- `VLC_PASSWORD` (default `vlc`)

## Discord Setup

### Privileged intents (Developer Portal → Bot)

- **Message Content Intent**: only needed when `ENABLE_PREFIX_COMMANDS=true`. Slash-only setups can leave it off.
- **Server Members** and **Presence** intents are not needed.

### Invite scopes and permissions

Invite with the `bot` and `applications.commands` scopes (the latter is required for slash commands).

| Permission | Why | Needed? |
|---|---|---|
| View Channels | See the command, announcement, and voice channels | Required |
| Send Messages | Prefix replies, now-playing, watch and schedule announcements | Required |
| Embed Links | Nearly every reply is an embed; without it they show up blank | Required |
| Attach Files | Announcements attach the bot avatar as a thumbnail | Required |
| Connect | Voice auto-join | Required if voice auto-join is on |
| Set Voice Channel Status | The `▶ Title (Year)` voice channel status (Manage Channels also works but is much broader) | Required for voice status |
| Mention Everyone | Only so `WATCH_ANNOUNCE_ROLE_ID` pings land when that role isn't set to "Allow anyone to @mention" | Optional |

Not needed: **Speak** (the bot joins self-muted and self-deafened; VLC plays locally), **Manage Messages** (the bot only deletes its own messages), **Read Message History**, **Add Reactions**.

Permission integer: `281474977811456` (recommended), or `281474977942528` with Mention Everyone.

```
https://discord.com/oauth2/authorize?client_id=<APP_ID>&scope=bot+applications.commands&permissions=281474977811456
```

Per-server notes:

- Channel-level overrides beat server-wide grants. Check the announcement and voice channels for denies.
- Slash command replies work even where the bot can't post, but now-playing and watch announcements are regular messages and need the channel permissions above.
- Roles in `ALLOWED_ROLES` must exist in the server; the bot logs a startup warning for any it can't find.

For larger bots (including bots approaching or exceeding 10k servers), Discord may require stronger justification and transparency for privileged intents.
CtrlVee requests Message Content Intent strictly for prefix command parsing, and includes an in-bot privacy statement via `!privacy`.

### Slash Migration Note

CtrlVee now supports hybrid prefix+slash operation during v2 migration.

Default mode is prefix commands for backward compatibility. Slash commands are opt-in.

- `ENABLE_PREFIX_COMMANDS=true|false`
- `ENABLE_SLASH_COMMANDS=true|false`
- `SLASH_COMMAND_GUILD_ID=<guild_id_or_0>`
- `SYNC_GLOBAL_COMMANDS=true|false` (recommended `false` when `SLASH_COMMAND_GUILD_ID` is set)

If you set `ENABLE_PREFIX_COMMANDS=false` and keep slash commands enabled, the bot can run without Message Content Intent dependency for command parsing.

Run `/help` anytime for a list of all available slash commands (the prefix equivalent is `!controls`).

Owner slash maintenance commands:

- `/admin cleanup-playlist` removes missing files from VLC playlist entries.
- `/admin show-config` shows a human-readable config overview for the current server (resolves channel/role IDs to names; owner-only).
- `/admin upgrade` runs `git pull` on the bot's checkout (fast-forward only), installs `requirements.txt` if it changed, and restarts the bot on the new code (owner-only). The bot only exits; run it under a process manager (systemd on Linux, see [Run as a Service](#run-as-a-service-linux-systemd); NSSM on Windows) so it starts again, otherwise it stays down until started by hand. A failed pull or install leaves the current version running.
- `/admin reconnect-voice` forces an immediate voice channel reconnect attempt without restarting the bot process (owner-only).
- `/system clear-global-slash` performs one-time global slash cleanup in dev-guild mode.

### Troubleshooting: Duplicate Slash Commands in Dev Guild

If you see duplicate slash commands in a development server, it usually means both global and guild registrations exist for the same app.

Use this one-time cleanup flow:

1. Set `SLASH_COMMAND_GUILD_ID` to your test guild and `SYNC_GLOBAL_COMMANDS=false`.
2. Restart the bot.
3. Run owner cleanup command once: `/system clear-global-slash` (or `!clearglobalslash`).
4. Restart Discord client once to refresh local command cache.

You do not need to reinvite the bot for this issue.

## Configuration

Edit `.env` (starting from `template.env`).

### Required or Strongly Recommended

- `DISCORD_TOKEN`: Discord bot token (required)
- `ALLOWED_ROLES`: Roles that can run protected commands; supports role names, role IDs, and role mentions
- `TMDB_API_KEY`: Recommended for metadata embeds and lookups

### Core Behavior

- `DISCORD_COMMAND_PREFIX` (default `!`)
- `ENABLE_PREFIX_COMMANDS` (default `true`)
- `ENABLE_SLASH_COMMANDS` (default `true`)
- `SLASH_COMMAND_GUILD_ID` (default `0`, global sync)
- `SYNC_GLOBAL_COMMANDS` (default `false`; avoids duplicate guild+global entries in dev guild mode)
- `COMMAND_CHANNEL_ID` (comma-separated; if set, slash commands are restricted to these channels, independent of where announcements go)
- `WATCH_ANNOUNCE_CHANNEL_ID` (when `COMMAND_CHANNEL_ID=0`, slash commands are restricted to these channels)
- If both are unset/0, guild slash commands are blocked until one is configured.
- `SEARCH_LOG_CHANNEL_ID` (default `0`): channel to log searches that returned no results (movie requests, playlist search/play-search). Logs to the terminal instead when unset.
- `ITEMS_PER_PAGE` (default `20`)
- `QUEUE_BACKUP_FILE` (default `queue_backup.json`)
- `PLAYLIST_AUTOSAVE_FILE` + `PLAYLIST_AUTOSAVE_INTERVAL` (optional autosave)
- `KOFI_URL` (optional support link in embeds)
- `PRIVACY_POLICY_URL` (optional public privacy-policy URL shown by `!privacy` and `!version`)
- `PRIVACY_CONTACT` (optional contact for privacy/data requests)

### Watch Folders

- `WATCH_FOLDERS`: comma/semicolon-separated absolute paths
- `WATCH_FOLDERS_FILE`: optional file containing one path per line (takes precedence over `WATCH_FOLDERS`)
- `WATCH_SCAN_INTERVAL` (default `10`)
- `WATCH_STABLE_AGE` (default `2`)
- `WATCH_ENQUEUE_ON_START` (default `true`)
- `WATCH_ANNOUNCE_CHANNEL_ID`: comma-separated channel IDs
- `WATCH_ANNOUNCE_ROLE_ID`: optional role mention ID for schedule announcements
- `WATCH_ANNOUNCE_MAX_ITEMS`
- `WATCH_ANNOUNCE_THROTTLE_MS`
- `SUPPRESS_SINGLE_TV`

### Presence and Periodic Announcements

- `ENABLE_PRESENCE`
- `PRESENCE_UPDATE_THROTTLE`
- `ENABLE_PRESENCE_PROGRESS`
- `PRESENCE_PROGRESS_UPDATE_INTERVAL`
- `PERIODIC_ANNOUNCE_ENABLED`
- `PERIODIC_ANNOUNCE_INTERVAL`

### Voice Auto-Join / Reconnect

- `ENABLE_VOICE_JOIN`
- `VOICE_JOIN_CHANNEL_ID`
- `VOICE_AUTO_JOIN_ON_START`
- `VOICE_MAX_RECONNECTS`
- `VOICE_RECONNECT_WINDOW`
- `VOICE_RECONNECT_COOLDOWN`
- `VOICE_CONNECT_TIMEOUT`
- `VOICE_CONNECT_RETRY_DELAY`
- `VOICE_ERROR_RETRY_DELAY`
- `VOICE_INITIAL_RETRIES`
- `DISCORD_VOICE_LOG_LEVEL`
- `VOICE_INITIAL_SETTLE_SECONDS`
- `VOICE_DEBOUNCE_SECONDS`
- `ENABLE_VOICE_GUARD`
- `ENABLE_VOICE_EVENTS_RECONNECT`

The **voice room rules** (`ENABLE_VOICE_ROOM_RULES`, default `true`) make the
commands that start or switch playback behave like a music bot tied to the room
voice channel: the person using `play-item`/`play-search` must be inside
`VOICE_JOIN_CHANNEL_ID`, and a different user can't take over the currently
playing item while the person who started it is still in the room. `next`/`previous`
and `queue add-next`/`!queue_next` are guarded the same way, so a non-owner can't
skip or queue an item past the current watcher. Ownership resets automatically
when the item actually changes — auto-advanced/watch-folder screens, `stop`, or
the watcher's own `next` free the slot.

The other playback commands also require being in the room: `play`, `stop`, `restart`,
`rewind`, `forward`, `seek`, changing `speed` or `shuffle`, and clearing or removing queue items.
`pause` stays open to anyone with an allowed role, and only ever pauses.
Commands that just show status are also open. If `VOICE_JOIN_CHANNEL_ID` is `0` these rules do
nothing, and if it's set to a channel the bot can't find, guarded commands are refused until
that's fixed. Either case logs a startup warning. Every command and guard decision is logged
with the user who ran it.

The **schedule proximity guard** (`ENABLE_SCHEDULE_PROXIMITY_GUARD`, default `true`)
prompts whoever runs `play-item`/`play-search`, picks from a `play-search` or `genre` list,
`next`/`previous`, or `queue add-next`/`!queue_next` when an **upcoming** scheduled item would start before the
item being played finishes, using that item's runtime from VLC (for queue add-next, counted
from when it would actually start: after the current item and anything already queued).
If VLC hasn't parsed the file yet, the bot reads its runtime from the file directly.
When the runtime still isn't known (the file can't be read, `next` without a queued item,
or `previous`), it falls back to
`SCHEDULE_PROXIMITY_WINDOW_SECONDS` (default `1800`, i.e. 30 minutes). A schedule that
has already started does not trigger it. The prompt names the scheduled title and who
scheduled it, with **Continue**/**Cancel** buttons — pick Continue to play anyway, Cancel
(or letting it sit for `SCHEDULE_PROXIMITY_CONFIRM_TIMEOUT_SECONDS`, default 30s) to leave
the schedule alone and skip the command.

### Browsing by Genre

`/playlist genre` and `!genre` list the playlist's movies in one genre, so you don't have to scroll the whole playlist. TV episodes are left out.

The reply has two dropdowns over the current page: one plays the movie now, the other queues it to play after the current item (same room and schedule checks as `/queue add-next`). Queueing leaves the picker open, so you can line up several movies from one list; playing closes it.

Genres come from Radarr: every configured instance's movie list is loaded in the background and again every hour, and each playlist file is matched to it by folder and file name, then file name, then title and year (Radarr's original title counts too, and accents and capitals don't matter). If an instance is down, its last list is kept and it's tried again in 5 minutes.

Movies Radarr can't settle go to TMDB, 20 every two minutes, and the answers are remembered in `genre_cache.json`, so each movie is only looked up once. That covers movies Radarr doesn't have, ones it has without genres, and cases where two Radarr movies share a title and year but disagree on genres. TMDB answers are only used when the title matches closely and the year is within one, since wrong genres are worse than none. A failed lookup is tried again on the next run, and "no match" after 30 days. Without Radarr, everything comes from TMDB, which takes longer to fill in on a big playlist. Genres appear a few minutes after startup.

Left out on purpose: TV episodes, streams, non-video files (audio, subtitles, images), and file names too generic to identify (like `movie.mkv` without a year) when their folder doesn't match Radarr's. A file that's in the playlist twice is listed once.

### Radarr (Optional)

Single instance:

```bash
RADARR_HOST=localhost
RADARR_PORT=7878
RADARR_API_KEY=your_key
RADARR_USE_SSL=false
```

Multi-instance:

```bash
RADARR_INSTANCES=main,anime

RADARR_MAIN_HOST=localhost
RADARR_MAIN_PORT=7878
RADARR_MAIN_API_KEY=your_main_key
RADARR_MAIN_USE_SSL=false
RADARR_MAIN_DISPLAY_NAME=Main Movies

RADARR_ANIME_HOST=radarr-anime.local
RADARR_ANIME_PORT=7878
RADARR_ANIME_API_KEY=your_anime_key
RADARR_ANIME_USE_SSL=true
RADARR_ANIME_DISPLAY_NAME=Anime
```

### Movie and TV Requests (Overseerr/Jellyseerr, Optional)

Lets allowed users request movies via `/request movie <title>` and TV series via
`/request tv <title>` (slash-only), tracked locally and announced when available. Availability is checked by polling — no
inbound webhook is needed.

```bash
OVERSEERR_URL=http://localhost:5055
OVERSEERR_API_KEY=your_overseerr_or_jellyseerr_api_key
REQUEST_CHANNEL_ID=123456789012345678
REQUEST_ANNOUNCE_CHANNEL_ID=0
REQUEST_POLL_INTERVAL=900
REQUEST_STORE_FILE=movie_requests.json
# Optional: route every request to a specific Radarr instance configured in Overseerr
# (Settings > Services > find its server ID). Blank uses Overseerr's own default instance.
OVERSEERR_RADARR_SERVER_ID=
# Same for /request tv, using the Sonarr instance's server ID. Sonarr has its own IDs.
OVERSEERR_SONARR_SERVER_ID=
```

`/request tv` asks for every season. A series is announced once Overseerr marks the
whole request available, and can be requested again later to pick up new seasons.

## Commands

Prefix shown as `!` below; replace with your configured `DISCORD_COMMAND_PREFIX`.

### Playback

- `!play`, `!pause`, `!stop`, `!restart`
- `!next`, `!previous`
- `!rewind [seconds]`, `!forward [seconds]`
- `!seek <timestamp>` (`h:mm:ss`, `mm:ss` or seconds; rejected if past the end of the current item)
- `!play_num <number>`
- `!shuffle`, `!shuffle_on`, `!shuffle_off`. Playing an episode by number or search (prefix, slash or a picker) while shuffle is on names the next episode and adds a **Play in order** button that turns shuffle off, for 10 minutes and only for whoever played it. It only shows when the next playlist item is from the same series. If something is queued, the reply names that instead.
- `!speed <rate|preset>` (resets to 1.0 when a new item starts)
- `!speedstatus`

### Playlist

- `!list`
- `!search <query>`
- `!play_search <query>` — shows a dropdown when multiple results are found (same as `/playlist play-search`); plays directly if only one match
- When a search (`!search`, `!play_search`, `/playlist search`, `/playlist play-search`) finds nothing, the bot suggests up to 5 close titles from the playlist, with dropdowns to play or queue one. It compares spelling (`three colours red` finds Three Colors: Red) and Radarr's alternate titles, so a movie's original or foreign name works too. If that finds nothing, it asks TMDB.
- When there's nothing to suggest either and requests are set up, the reply offers **Request movie** and **Request series** buttons. They open the same picker as `/request`; from another channel, the picker is posted in `REQUEST_CHANNEL_ID` with a link to it.
- `!genre [genre]` (alias `genres`), or `/playlist genre` — the playlist's movies in a genre, 20 per page, with a picker to play one. Leave the genre out to see every genre and how many movies it has; part of a name works (`!genre sci`). Slash autocompletes the genre.
- `!roulette [genre]` (alias `random`), or `/playlist roulette` — picks a random movie from the playlist (TV episodes are left out), optionally from one genre. Shows the TMDB card with ▶️ Play, ⏭️ Queue next and 🎲 Spin again buttons.
- `!cleanup` (aliases: `plcleanup`, `cleanup_missing`) removes missing files from VLC playlist

### Subtitles and Audio

- `!sub_list`
- `!sub_set <number|off>`
- `!sub_next`, `!sub_prev`
- `!audio_list`
- `!audio_set <number>`

A track set during an episode (`/audio set`, `/subtitles set`, or the commands above) is **kept for the series**: its next episodes switch to the same audio and subtitles about a second or two after they start, and "off" is kept too. This is matched by language and description rather than track number, so it survives a change of release; if nothing fits, VLC's default stays. It works for `S01E05` and anime-style `Show - 05` names, not for movies. Other shows or a movie in between don't clear it. Choices live in memory only and are dropped once nobody (bots and `STATS_EXCLUDED_USER_IDS` don't count) has been in the voice room for 10 minutes, or when the bot restarts. Without `VOICE_JOIN_CHANNEL_ID`, that's 10 minutes of VLC being stopped. `!sub_next` / `!sub_prev` go through the tracks and off, and the result is kept the same way.

### Queue

- `!queue_next <number>`
- `!queue_status` (alias `qstatus`), or `/queue status` — one card per queued item in play order (up to 10): TMDB poster, title, rating and genres, runtime, queue and playlist position, and when it should start in your own timezone. Start times show only while something is playing, and stop at the first item whose runtime is unknown. The next item is green.
- `!clear_queue`
- `!remove_queue <N|#N>`

### Scheduling

Scheduling commands need an allowed role, but you don't need to be in the voice room.

- `/schedule add` — start typing a movie or series name and pick it from the suggestions, then choose the day, hour and minute (Philippines time) from dropdowns. A series also asks for the first episode and how many in a row: the first plays at the scheduled time and the rest go to the front of the queue, so they play in order even with shuffle on. Series with over 25 episodes take a typed episode such as `S02E14`. The reply has an Undo button for 10 minutes.
- `/schedule list`
- `/schedule remove` — pick one or more schedules from a dropdown
- `!schedule <number> <YYYY-MM-DD> <HH:MM>` — any date and minute; the dropdowns cover today and the next 24 days, in 5-minute steps
- `!schedules`
- `!unschedule <number>`

Two schedules can't start at the same time. If a new one would overlap another, the bot shows both times and schedules it only if you press **Schedule anyway**; otherwise the one that starts later would cut the other off. Lengths come from VLC or from the file itself. If a length can't be read, the item is scheduled with a note that it might overlap. What's playing right now isn't checked.

If VLC doesn't respond at the scheduled time, the bot keeps trying for 15 minutes. After that, or if the bot was off and comes back more than 15 minutes late, it skips the item and says so in the announce channels and the channel it was scheduled from.

`!schedules` / `/schedule list` show one card per schedule, soonest first (up to 10): TMDB poster, title linked to TMDB, rating and genres, start time in your own timezone and in PH time, runtime and end time, and who scheduled it. A series also shows its episodes (`S01E03 to S01E12 · 10 episodes`), with the runtime and end time of all of them together. The colour shows how soon it starts: orange within the hour, green later today, blurple after that. TMDB details are looked up the first time a schedule is listed and kept with the schedule.

### Info / Utility

- `!status`
- `!version`
- `!privacy` (aliases: `policy`, `data_policy`)
- `!changelog` (aliases: `changes`, `whatsnew`)
- `!sysstatus` (alias: `health`), or `/system status` — open to everyone
- `!controls`
- `!stats` (alias: `leaderboard`), or `/stats` — open to everyone
- `!history [@user]`, or `/history [user]` — open to everyone; defaults to you
- `!watched [@user]`, or `/watched [user]` — open to everyone; defaults to you
- `!wrapped [@user] [period]`, or `/wrapped [user] [period]` — open to everyone; defaults to you, all time
- `!server_wrapped [period]` (alias: `serverwrapped`), or `/server-wrapped [period]` — open to everyone

`/system status` and `!sysstatus` show whether the bot is healthy: version and uptime, Discord latency, whether VLC answers and what it's doing, the voice connection, and whether the watch-folder scanner is running. The card is green when all of those are fine and orange otherwise. Below that are a few host numbers from `psutil`: CPU use (measured over one second), load average, memory in use, free disk where the bot keeps its files, host uptime and the bot's own memory. They work on Linux, macOS and Windows. Windows has no load average: it's estimated, starts at 0 and builds up after the bot starts, and is left out if Windows performance counters are disabled. The slash reply is visible only to you, and the card never shows hostnames, paths or keys.

### Watch Leaderboard

`/stats` and `!stats` show the top 10 by hours watched and by titles finished. Everyone in `VOICE_JOIN_CHANNEL_ID`, apart from bots, is credited every 30 seconds while VLC is playing, so this measures presence in the room, not attention. Nothing is tracked if that channel isn't set.

A title counts as finished once a person has been present for 85% of its minutes, across as many sittings as it takes. Each title counts once per person, and each TV episode is its own title. Rewatching still adds hours. Totals are kept in `watch_stats.json`.

To keep an account off the board, such as the one you stream from, add its Discord user ID to `STATS_EXCLUDED_USER_IDS` (comma-separated) and restart. It's hidden from both ladders and from the recently viewed cards, including anything it already earned. Removing the ID brings it back with its totals.

Those same accounts count as nobody for idle shuffle: once only bots and `STATS_EXCLUDED_USER_IDS` have been in the voice room for `IDLE_SHUFFLE_MINUTES` (default 10, `0` turns it off), the bot turns shuffle back on and posts a short note in the command channel. It leaves shuffle alone while a soft queue is pending, since that queue restores shuffle itself.

Below the ladders, a Recently Watched card lists the last titles people actually watched over one image of their TMDB posters, in the same order. The grid grows with what's been watched (1, 2x1, 2x2, 3x2, 3x3) up to `STATS_POSTER_GRID_MAX` posters across and down (default 3, so 9 titles; 1-4 allowed). A title with no poster gets a grey tile with its name. The image is drawn with Pillow; if that fails, the card falls back to Discord's own 4-poster layout. A poster TMDB couldn't find is tried again every hour, on the 30-second updates that run while something is playing. A title is listed once someone other than the excluded accounts has been in the room for 5 minutes of it, so playback to an empty room (or just the streamer) never shows up. Episodes of the same show and season share one line showing the latest episode. The list is kept in `watch_stats_recent.json`: the last 20 titles, where titles under the 5 minutes are dropped first, so they never push watched ones off the grid.

`/history` and `!history` list everything one person watched, newest first, 10 a page with ◀ ▶ buttons: title (linked to TMDB once known), latest episode for a show, hours they were in the room for it, the date, and ✅ for a movie they finished. A title is listed once the person has been in the room for 5 minutes of it, and episodes of one show and season share a line. Each person keeps their last 100 titles in `watch_stats_history.json`. `STATS_EXCLUDED_USER_IDS` accounts have no history.

`/watched` and `!watched` show that person's latest 16 titles as a poster grid (up to 4x4), like the Recently Watched card. Missing posters are looked up on TMDB when the command runs and kept; a title TMDB can't find stays a grey tile.

`/wrapped` and `!wrapped` show a Spotify Wrapped-style recap of everything tracked for that person so far: watch time and rank, movies and episodes seen (5 minutes or more) and finished, top genres (movies Radarr or the genre cache knows), favorite decade, a watch twin (whoever shares the most titles with them), a playful watching style, and their top 5 movies and top 5 TV shows. Movies and shows are ranked apart, by hours, so a binged season doesn't push out a movie; each season of a show is one title. The ranking uses lifetime hours per title, kept by month in `watch_stats_titles.json` and never trimmed. The first start with it copies the hours in each person's history (their last 100 titles); anything older isn't recoverable. `STATS_EXCLUDED_USER_IDS` accounts have no recap and are never someone's twin.

`/server-wrapped` and `!server_wrapped` show the same recap for everyone together: combined watch time, the top 3 watchers, the two people with the most titles in common, and the room's top 5 movies and top 5 TV shows. Times are added up per person, so two people watching a 2-hour movie count as 4 hours; a title several people saw counts once.

Both recaps also show peak hour, biggest day and longest streak (consecutive days with 5 minutes or more), all in Philippines time, so watching past midnight counts toward two days. These are recorded from 1.36.0 on, as `hours` and `days` in `watch_stats.json`; the card's footer says since when.

A couch buddy is the person someone has spent the most time in the room with while something played (5 minutes or more), unlike a watch twin, who may have seen the same titles on other days. The server recap names the pair with the most time together. This is recorded from 1.37.0 on.

Both recaps are drawn as a movie poster (1080x1600 PNG): the watching style is the film's title ("Ann is The Finisher"), or the month or year for a period, and the artwork is strips of the top 5 movies' posters, each as wide as its share of the hours, with a minimum so its label fits. TV shows get a second poster, "On TV", with the top 5 shows, hours of TV, number of seasons, the most-watched season, and the server's biggest TV fan or whoever shares the most seasons with that person. Both come in one message. Someone who watched only movies or only shows gets one poster. Each watching style has its own color; period and server posters are purple. Each poster comes with its top 5 as a list with hours and links, along with the top 3 watchers for the server. Emoji and scripts the fonts don't cover are left out of names; if nothing is left, the person's Discord username is used. When no poster can be loaded or the image can't be drawn, the recap is a regular card instead, with every field listed above. The bundled fonts, Anybody and Archivo, are in `src/assets/fonts` under the SIL Open Font License.

Both recaps take a period: `this month`, `last month`, `this year`, `last year`, a year (`2026`) or a month (`2026-12`), in Philippines time; without one they cover all time. A period's card counts shows instead of episodes and leaves out the watching style, since episodes and unfinished titles aren't dated. Periods only cover what was recorded with a date: watch time and days from 1.36.0, hours per title from 1.37.0, and finished titles, peak hour and time together from 1.38.0. If recording began during the period, the footer says when.

The first start with history rebuilds it from what's already stored: the Recently Watched list (with dates and time), then each person's finished and part-watched titles from `watch_stats.json` that the list no longer holds. Those have no date, and finished ones show no hours, since their minutes aren't kept once finished. To rebuild again, stop the bot and delete `watch_stats_history.json`.

So people know the board exists, the bot posts it to `WATCH_ANNOUNCE_CHANNEL_ID` once a day at `STATS_ANNOUNCE_TIME` (HH:MM, Philippines time, default `20:00`), with a reminder that `/stats` works anytime. It's a fixed time of day rather than an interval, so restarting the bot doesn't move it. Nothing is posted until someone has watch time. On December 31 the `/server-wrapped` recap of that year is posted right after it (all time in 2026, which only has dates for its last week), unless nothing was watched that year; if the bot is offline at that time, it's skipped. Set `STATS_ANNOUNCE_TIME=off` to turn both off.

### Movie and TV Requests (Slash Only)

- `/request movie <title>` — search and request a movie via Overseerr/Jellyseerr
- `/request tv <title>` — search and request every season of a TV series
- `/request status` — check the status of your own requests
- `/request clear` — remove your own declined/failed/removed requests from tracking

## Privacy Statement

CtrlVee includes a built-in privacy statement command: `!privacy`.

Canonical policy file in this repo: [PRIVACY.md](PRIVACY.md).

## Terms of Service

Canonical terms file in this repo: [TERMS.md](TERMS.md).

Use this URL as your public terms link when submitting Discord verification details.

The statement explains:
- what Discord data is processed (including Message Content Intent for command parsing),
- what data may be stored locally (queue/schedule backups, optional autosave, logs),
- what data is not used for (no sale, no ad targeting).

For public deployments, set these in `.env`:
- `PRIVACY_POLICY_URL` (link to your full policy)
- `PRIVACY_CONTACT` (email/support URL/server)

### Upgrade Notes (1.9.15+)

- Add optional privacy metadata to `.env`:
	- `PRIVACY_POLICY_URL=https://your-domain/privacy`
	- `PRIVACY_CONTACT=your-email-or-support-link`
- Run `!privacy` after deploy to verify the in-bot statement renders as expected.
- Update your Discord Developer Portal app description/about text to include your privacy policy URL for easier reviewer/user access.

### Watch Folders

- `!watch_add <path>`
- `!watch_remove [path]` (no path shows a folder picker; append `--keep` to leave its files in the playlist; slash: `/watch remove`)

### Radarr

- `!radarr_recent [instance|all] [days] [limit]`

### Owner-Only

- `!list_guilds` (aliases: `guilds`, `servers`)
- `!leave_server [guild_id]` (aliases: `leave_guild`, `leave`)
- `!upgrade` (alias: `update_bot`; slash: `/admin upgrade`)

## Notes

- Most commands are role-gated via `ALLOWED_ROLES`.
- Commands `set_notification_channel`, `unset_notification_channel`, and `show_notification_channel` are obsolete and not part of the current bot.
- `WATCH_FOLDERS_FILE` overrides `WATCH_FOLDERS` when set.
- Playlist autosave writes XSPF when the target filename ends with `.xspf`; otherwise JSON is written.

## Changelog and Releases

- Detailed history is in `CHANGELOG.md`.
- Version is defined in `src/version.py` and shown with `!version`.

## License

MIT. See `LICENSE`.
