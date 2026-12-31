## 1.45.0 - 2026-12-31

### Changed
- **Play in order**: the shuffle suggestion after playing an episode names the next episode, and its button says "Play in order" instead of "Turn off shuffle".
- **What's queued is named**: when something is in the queue, the reply after playing a title says what's up next.
- **`!play_search` has a dropdown**: several matches show the same list and dropdown as `/playlist play-search`, instead of asking for a number in chat.
- **Pickers turn into the result**: picking from a search, suggestion, genre list or roulette replaces the picker with what's playing, in place of a second message under a dead list. If it can't play, or you cancel at the schedule warning, the picker comes back.
- Pickers and the shuffle button respond right away, before waiting for VLC.
- Cancel is grey instead of red, and a cancelled or expired picker says so instead of leaving disabled controls.

## 1.44.1 - 2026-12-30

### Fixed
- **Anime matched to the wrong title**: files numbered like `Show 2 - 22` were looked up as movies, and a `Season 02` folder was then searched as if it were a title, so an anime could show up as a football season review. They are now matched as episodes, also without the season number at the end of the title or by the series folder. Now Playing shows the episode number too.
- **Anime counted as movies in Wrapped and stats**: those files now count as episodes of their show. Hours already recorded move to the show at the next start, and wrong posters are looked up again. The stats files are first copied to `watch_stats*.before-1.44.1.json`.
- Folders like `Movies` or `Anime` are no longer searched as movie titles.
- `!status` and new-media posts pick between a movie and a series the way Now Playing does.

## 1.44.0 - 2026-12-30

### Added
- **Turn off shuffle for a series**: playing an episode while shuffle is on adds a "Turn off shuffle" button to the bot's reply, so the next episode follows. Only shown when the next playlist item is from the same series.
- **"Did you mean…" for searches**: when a playlist search finds nothing, the bot suggests the closest titles, with dropdowns to play or queue one. It handles spelling variants and typos (`three colours red` finds Three Colors: Red) and other names of a movie, from Radarr's alternate titles or TMDB.
- **Request what's missing**: when a search has no suggestion either, the reply has "Request movie" and "Request series" buttons that open the usual request picker. Only when requests are set up.

### Fixed
- `/request` finds a title typed with its year, like `inception 2010`.

## 1.43.0 - 2026-12-27

### Added
- **Schedule clash check**: two schedules can't start at the same time any more, even for different titles. If a new one overlaps another, the bot shows both times before scheduling and offers "Change it" or "Schedule anyway". Works for `/schedule add` and `!schedule`, and counts every episode of a series.

### Changed
- `!schedule` replies with the same poster card and Undo button as `/schedule add`.

## 1.42.1 - 2026-12-27

### Fixed
- **Boxes between words on Wrapped posters**: on Windows, every space on the posters was followed by a crossed box, which also cut titles and names short.

## 1.42.0 - 2026-12-26

### Added
- **Series scheduling**: `/schedule add` can schedule several episodes in a row. The first plays at the scheduled time and the rest go to the front of the queue, in order even with shuffle on.

### Changed
- **Scheduling without numbers or typed dates**: `/schedule add` finds a movie or series by name as you type, then opens a form with dropdowns for the day (up to 24 days ahead), hour and minute in Philippines time. The reply is the poster card with an Undo button. `!schedule` still takes a playlist number and any date.
- `/schedule remove` shows a dropdown of what's scheduled instead of asking for a number.

### Fixed
- A scheduled episode whose file was replaced could start a different episode when the filename has a year before the episode, like `Show (2024) - S02E03`.
- Queued items could play out of order when VLC moved on by itself to one that was queued but not next.

## 1.41.0 - 2026-12-26

### Added
- **Audio and subtitles stick during a binge**: set them once with `/audio set` and `/subtitles set` (or `!audio_set` / `!sub_set`) and the next episodes of that series use the same ones, including subtitles off. They are matched by language and description, so it works when another release orders its tracks differently, and signs-only subtitles never replace full ones. Choices are dropped once nobody has been watching for 10 minutes, or when the bot restarts.

### Changed
- `/subtitles list` and `/audio list` no longer mark the track picked for the previous video as the current one.

### Fixed
- **Next and previous subtitle work**: `/subtitles next` did nothing and `/subtitles previous` turned subtitles off, because VLC 3 can't step through tracks. The bot now picks the track itself, says which one it is, and passes through "off" after the last one.

## 1.40.2 - 2026-12-24

### Fixed
- **Scheduled movies no longer get lost**: if VLC doesn't respond at the scheduled time, the bot keeps trying for 15 minutes instead of deleting the schedule, and only says "is now playing" once VLC accepted it. If it still can't start, or the bot was off and is over 15 minutes late, it is skipped with a message instead of interrupting what's on.
- **Bot no longer freezes when VLC or TMDB is slow**: the background VLC checks and Now Playing lookups don't hold up commands anymore, and a TMDB request that gets no response is dropped after 10 seconds.
- **Missing posters are retried**: a poster that `/watched` or a recap couldn't get from TMDB is looked up again after an hour, instead of staying blank.
- The log no longer shows the first letters of the VLC password when login fails.

## 1.40.1 - 2026-12-24

### Fixed
- **Shows counted as movies**: episodes named like `Dark Matter (2024) - S02E03`, with a year before the episode, all counted as one movie, and finishing one episode finished the show. Each episode now counts on its own in `/stats` and the recaps. Old entries that belong to a known show stop counting, so movie and finished totals can go down; which episodes they were wasn't recorded. They are kept under `set_aside` in `watch_stats.json`. Watch hours are unchanged.

## 1.40.0 - 2026-12-24

### Changed
- **Movies and TV shows get their own poster**: `/wrapped`, `/server-wrapped` and the year-end post now rank a top 5 of each, so a binged show no longer pushes out a movie several people watched. Shows are on a second poster, "On TV", with TV hours, seasons, the most-watched season and the biggest fan. Someone who only watched one kind gets one poster.
- **Easier-to-read posters**: small text is bigger for phones and uses fewer sizes. A two-line title has one size and letter width instead of stretching each line, and breaks more evenly. Long names are condensed to fit.

### Fixed
- Poster text had cramped word gaps and credits that sat slightly off each other's line, "10.0 h" could appear beside "10 h", "Ranma½" became "Ranma1/2", and decorated names left stray punctuation.

## 1.39.0 - 2026-12-24

### Changed
- **Wrapped is a movie poster**: `/wrapped`, `/server-wrapped` and the year-end post now send a designed image. Your watching style is the title ("Ann is The Finisher"), the artwork is strips of your top 5 posters sized by hours, each style has its own color, and the numbers read like film credits. Links to the titles are underneath. If the image can't be made, the previous card is sent.

## 1.38.1 - 2026-12-24

### Changed
- **Year-end post covers the year**: from 2027 on, the December 31 post shows the server recap for that year instead of all time, and is skipped if nothing was watched that year. The 2026 post stays all-time, since dates were only recorded for its last week.

## 1.38.0 - 2026-12-24

### Added
- **Monthly and yearly recaps**: `/wrapped` and `/server-wrapped` take a `period`: this or last month, this or last year, a year like `2026` or a month like `2026-12` (also `!wrapped @user last month`). Watch time, rank, top titles, genres, watch twin and couch buddy are all for that period. Finish dates, and peak hour and time together by month, are recorded from this version on, so periods before it are missing those.

## 1.37.0 - 2026-12-24

### Added
- **Couch buddies**: the bot now records how long people are in the room together during playback. `/wrapped` shows who someone has watched with the most, and `/server-wrapped` the pair with the most time together. Only time from this version on is counted.
- **Year-end recap**: on December 31 the server recap is posted to the watch announce channels right after the daily stats, at `STATS_ANNOUNCE_TIME`. Turning the daily post off turns this off too.

### Changed
- **Most watched covers every title**: the recaps used each person's last 100 titles, so older favorites dropped off. Hours per title are now kept for good, by month, in `watch_stats_titles.json`, starting from the hours already in the history.

## 1.36.0 - 2026-12-24

### Added
- **CtrlVee Wrapped**: `/wrapped [user]` (or `!wrapped [@user]`) shows someone's all-time watch recap: hours and rank, movies and episodes, finished titles, top genres, favorite decade, the person they share the most titles with, a playful watching style, and their 6 most-watched titles over a poster grid. It uses the stats already collected, so it works right away.
- **Server Wrapped**: `/server-wrapped` (or `!server_wrapped`) shows the same recap for everyone together, with combined watch time, the top 3 watchers and the two people with the most titles in common.
- **Time-of-day and daily tracking**: watch time is now also recorded by hour and by date (Philippines time), and both recaps show peak hour, biggest day and longest daily streak. Only time watched from this version on is counted.

## 1.35.0 - 2026-12-17

### Added
- **Dashboard actions**: with a `CONTROL_TOKEN` set, the status page also takes `POST /actions/cleanup-playlist` and `POST /actions/upgrade`, the same work as `/admin cleanup-playlist` and `/admin upgrade`, so a dashboard can run them on several bots. Actions are off without the token, and off if it matches `STATUS_TOKEN`, so the read token can't run anything. Each action runs one at a time (a second request while it runs gets `409`) and is logged as a warning with the caller's address. An upgrade with new code answers first, then the bot closes a second later for the process manager to restart it.

## 1.34.6 - 2026-12-17

### Fixed
- **Movies matched by their IMDb ID**: Radarr puts the IMDb ID in filenames (`{imdb-tt21100400}`), and TMDB is now asked for that ID before any title search. *Maybe Today* (2022) is listed on TMDB only as *Ngayon Kaya*, so the title search matched an unrelated film by year alone; the ID finds the right one. Files without an ID are searched by title as before.
- **`{…}` tags in TV searches**: Radarr's `{imdb-…}` tag was left in the title sent to the TMDB TV search; it is now stripped.
- **Bot activity status showed the raw filename**: the "Watching" status now shows the cleaned title, like the voice channel status (e.g. "Maybe Today (2022) — 24:29/99:08" instead of the full Radarr filename with its tags).
- **Display names without an extension cut at the last dot**: cleaning a name with no file extension treated the text after the last dot as one ("V.H.S" became "V.H"). Only video extensions are removed now.

## 1.34.5 - 2026-12-15

### Fixed
- **Dotted titles like V.H.S shown as "V S"**: cleaning a filename for display dropped any lone "H" as a leftover codec tag, so *V.H.S* showed as "V S" in the voice channel status and other places that show a cleaned filename, and dotted initialisms were split up ("S W A T", "P Lovecraft"). Dotted initialisms are now kept whole ("V.H.S. 94", "S.W.A.T.", "L.A. Confidential", "H.P. Lovecraft"), and `H.264`/`H_265`-style codec tags are still removed.

## 1.34.4 - 2026-12-15

### Fixed
- **Movies known by an alternative title matched as TV**: TMDB finds a movie by any of its titles, but the match score only compared the main and original titles. *Deadly Games* (1989), listed on TMDB as *Dial Code Santa Claus* (*3615 code Père Noël*), scored no title points, so the 1995 TV series *Deadly Games* won and was announced instead. When a year-matched movie's titles don't match the filename, its alternative titles are now scored too.

## 1.34.3 - 2026-12-13

### Fixed
- **Scheduled TV episodes announced as a movie**: when a schedule started, the scheduler sent its own TMDB embed from a movie-only lookup by title, so an episode of *Percy Jackson and the Olympians* also got announced as the 2010 movie. The scheduler no longer sends that embed; its "now playing" line stays, followed by the regular Now Playing announcement, which picks TV or movie correctly.
- **No Now Playing for a scheduled title that was already playing**: the Now Playing announcement only fired on a track or state change, so a schedule that started the title already playing got no details. The scheduler now sends the announcement itself, as play commands do.

### Changed
- **Schedule wording fits TV too**: schedule messages, help text and the confirmation card say "item" instead of "movie" (e.g. "🎬 Scheduled item #42 (…) is now playing!"), since a schedule can be an episode.

## 1.34.2 - 2026-12-11

### Fixed
- **Status page on Windows with performance counters off**: on Windows, psutil estimates the load average from performance counters, and where those are disabled the whole status page failed. The load average is now left out there; everything else still shows.

## 1.34.1 - 2026-12-11

### Fixed
- **Status page on some VLC builds**: the dashboard status page failed with an error when VLC reported the volume as a decimal (e.g. `302.0`). It now reads VLC's numbers either way.

### Changed
- **Streamer left out of the dashboard's room list**: the status page's voice-room watchers now skip `STATS_EXCLUDED_USER_IDS`, like the watch stats, so the streaming account isn't listed as watching.

## 1.34.0 - 2026-12-11

### Added
- **Movie details on the status page**: `now_playing` on the dashboard status page now carries the playing title's TMDB details (poster, plot, release date, runtime, rating, genres and link), matched the same way as the Now Playing announcement and looked up once per file.

## 1.33.0 - 2026-12-11

### Added
- **Status page for a dashboard**: with `STATUS_PORT` and `STATUS_TOKEN` set, the bot serves read-only JSON at `GET /status`: health, now playing, playlist size, queue, schedules, who's in the voice room, recently watched, host numbers and the last 20 warnings and errors. Every request needs the token; it's off by default. `STATUS_LABEL` names the bot on the dashboard.

### Fixed
- **Steadier CPU reading**: `/system status` measures CPU over one second instead of half, which on macOS sometimes read 0%.

## 1.32.1 - 2026-12-11

### Changed
- **CPU in system status**: `/system status` now shows CPU use, and its host numbers (memory, uptime, the bot's own memory) work on macOS and Windows too. This adds `psutil` to `requirements.txt`; `/admin upgrade` installs it.

## 1.32.0 - 2026-12-11

### Added
- **System status**: `/system status` (or `!sysstatus`) shows bot health at a glance, with version, uptime, Discord latency, whether VLC answers, the voice connection and the watch-folder scanner, plus host load, memory, free disk and uptime. Open to everyone; the slash reply is only visible to you.

## 1.31.0 - 2026-12-06

### Added
- **Watch history**: `/history [user]` (or `!history [@user]`) lists everything someone watched, newest first, 10 a page: hours in the room, date, and ✅ for finished movies. The last 100 titles per person are kept in `watch_stats_history.json`, rebuilt on first start from the Recently Watched list and the leaderboard's finished and part-watched titles.
- **Watched grid**: `/watched [user]` (or `!watched [@user]`) shows someone's latest 16 titles over a poster grid, up to 4x4.

## 1.30.1 - 2026-12-03

### Fixed
- **Better movie matching for re-released titles**: a movie whose main TMDB release date is a later re-release now still matches the year in its filename, so `Hamilton (2020)` finds the 2020 filmed musical instead of the TV series "Agent Hamilton" and gets its genres. Files without an episode marker now go to a TV match only when it scores clearly better than the movie match.

## 1.30.0 - 2026-11-27

### Added
- **Upgrade from Discord**: `/admin upgrade` (or `!upgrade`, bot owner only) pulls the latest code, installs `requirements.txt` if it changed, and restarts the bot on it. It needs a process manager (systemd, NSSM) to start the bot again after it exits. A failed pull or install keeps the current version running.

## 1.29.2 - 2026-11-27

### Changed
- **Fixes in the startup message**: the "What's new" list on startup now includes a release's Fixed entries too, and marks each line by kind: ✨ added, 🔄 changed, 🐛 fixed.

## 1.29.1 - 2026-11-27

### Fixed
- **Fuller Recently Watched grid**: the 20 titles kept for the grid now drop short drop-ins (under 5 minutes) before anything people actually watched, so a run of skipped or empty-room titles no longer pushes watched ones off and leaves the grid short.

## 1.29.0 - 2026-11-26

### Added
- **Idle shuffle**: once nobody but bots and `STATS_EXCLUDED_USER_IDS` (the streaming account) has been in the voice room for `IDLE_SHUFFLE_MINUTES` (default 10, `0` turns it off), the bot turns shuffle back on and posts a short note in the command channel, so a series binge with shuffle off doesn't leave it off. It leaves shuffle alone while a soft queue is pending.

## 1.28.0 - 2026-11-25

### Changed
- **Queue as poster cards**: `/queue status` and `!queue_status` show one card per queued item in play order (up to 10): TMDB poster, title linked to TMDB, rating and genres, runtime, queue and playlist position, and when it should start in each viewer's timezone. Start times show only while something is playing and stop at the first item with an unknown runtime. The next item is green. TMDB details are looked up once per file and reused.

## 1.27.2 - 2026-11-25

### Changed
- **Roulette buttons**: the roulette pick now has ▶️ Play and ⏭️ Queue next buttons, next to 🎲 Spin again and ✕ Cancel, instead of one-option dropdowns. They do the same room and schedule checks as before.

## 1.27.1 - 2026-11-25

### Added
- **What's new on startup**: the startup message lists this version's new and changed features by name, one line each (up to 4), with the command to try for new ones (slash or prefix, whichever is enabled) and a pointer to the full changelog for details. The list comes from the bold titles in `CHANGELOG.md`.

## 1.27.0 - 2026-11-25

### Added
- **Movie roulette**: `/playlist roulette` and `!roulette` (alias `random`) pick a random movie from the playlist, leaving out TV episodes. An optional genre narrows the draw (part of a name works; slash autocompletes it), and an unknown genre shows the genre list instead. The pick shows its TMDB card with dropdowns to play it now or queue it next, plus a 🎲 Spin again button that draws a different movie.

## 1.26.0 - 2026-11-16

### Added
- **Queue from the genre picker**: `/playlist genre` and `!genre` now have a second dropdown that queues the picked movie to play after the current one, with the same room and schedule checks as `/queue add-next` (the schedule check uses when the movie would actually start). The picker stays open after queueing, so several movies can be lined up from one list.

### Changed
- **Schedule list as poster cards**: `/schedule list` and `!schedules` show one card per scheduled movie, soonest first (up to 10): TMDB poster, title linked to TMDB, rating and genres, start time in each viewer's timezone and in PH time, runtime and end time, and who scheduled it. The card colour shows how soon it starts: orange within the hour, green later today, blurple after that. TMDB details are looked up the first time a schedule is listed and kept with it.

## 1.25.0 - 2026-11-15

### Added
- **Browse the playlist by genre**: `/playlist genre` (genre autocompletes with counts) and `!genre` (alias `genres`; part of a name works, like `!genre sci`) list the playlist's movies in a genre, 20 per page, with a picker to play one. Without a genre they list every genre and how many movies it has. TV episodes are left out.
- **Where the genres come from**: Radarr's movie lists, loaded in the background and hourly, matched by folder and file name, then title and year (original titles and accented names included). Movies Radarr can't settle (not in Radarr, no genres there, or two Radarr movies that disagree) are looked up on TMDB a few at a time, accepted only on a close title and year match, and cached in `genre_cache.json`. A Radarr instance that's down keeps its last list and is retried in 5 minutes.

### Changed
- **The play-search picker checks for a nearby schedule when you pick**, using the picked item's runtime, instead of before showing the list with the fixed 30-minute window. Genre picks work the same way.

## 1.24.1 - 2026-11-15

### Changed
- **Cleaner poster grid**: The number badges on the `/stats` posters are gone for a more minimal look. The posters stay in the same order as the numbered list above them.

## 1.24.0 - 2026-11-15

### Added
- **Daily stats post**: Once a day the bot posts the `/stats` leaderboard and poster grid to the watch announce channels, with a reminder that `/stats` works anytime, so people know it's there. It runs at `STATS_ANNOUNCE_TIME` (HH:MM, Philippines time, default `20:00`), a fixed time of day so restarts don't move it. Nothing is posted until someone has watch time. Set `STATS_ANNOUNCE_TIME=off` to turn it off.

## 1.23.0 - 2026-11-15

### Added
- **Bigger poster grid on `/stats`**: Recently Watched is now one image of TMDB posters, up to 3x3 (9 titles) by default, numbered to match the list above it. The grid grows with what's been watched (1, 2x1, 2x2, 3x2, 3x3), and `STATS_POSTER_GRID_MAX` sets the largest size (1-4). A title without a poster gets a grey tile with its name. If the image can't be made, the card falls back to Discord's 4-poster layout.

### Changed
- **New dependency: Pillow**, used to draw the grid. Run `pip install -r requirements.txt` after updating; without it, `/stats` keeps the 4-poster layout.
- **`/stats` shows "thinking…" briefly** while a new grid is drawn, so slow poster downloads can't run past Discord's reply window.

## 1.22.3 - 2026-11-15

### Changed
- **Recently watched is one poster grid**: Instead of a card per title, `/stats` and `!stats` show one Recently Watched card with the last 4 titles and their TMDB posters in a 2x2 grid. It lists titles only (and the episode for TV), since the leaderboard already covers who watched and for how long.

### Fixed
- **A missed poster never came back**: TMDB returns nothing both when there's no match and when the lookup fails, and either was kept as "no poster" for good. Missing posters are now tried again every hour, one title per stats update, including entries saved without one by 1.22.0–1.22.2.

## 1.22.2 - 2026-11-15

### Fixed
- **Excluded users still showed on recently viewed cards**: Adding someone to `STATS_EXCLUDED_USER_IDS` hid them from the ladders but not from cards recorded before, and a title only they watched kept its card. They're now left out of every card, and a card with nobody else left drops off. Cards show each viewer's own time instead of one room total, so an excluded person's time goes too. Entries saved by 1.22.0 give each viewer the old room total.

## 1.22.1 - 2026-11-15

### Changed
- **Recently viewed posters use the Now Playing match**: Files without an `SxxEyy` episode number were looked up as movies only, so a TV special could get the wrong poster. They now go through the same movie-vs-TV comparison as Now Playing, and the better match wins.

## 1.22.0 - 2026-11-15

### Added
- **Recently viewed titles on `/stats` and `!stats`**: Below the leaderboard, the last 5 titles people actually watched each get a card with the TMDB poster, who was in the room, and when. A title counts once someone other than the `STATS_EXCLUDED_USER_IDS` accounts has been in the voice room for 5 minutes of it, so playback to an empty room or just the streamer is left out. Episodes of the same show and season share one card showing the latest episode. Kept in `watch_stats_recent.json`.

## 1.21.0 - 2026-11-15

### Added
- **Seek to a timestamp**: `/playback seek` and `!seek` (alias `!goto`) jump to an exact point in the current item. Timestamps can be `h:mm:ss`, `mm:ss` or plain seconds. A time at or past the end of the item is refused, as is seeking when nothing with a known length is playing. Same role and voice room rules as `rewind` and `forward`.

## 1.20.4 - 2026-11-12

### Fixed
- **Playback speed carried over to the next item**: The reset to 1.0 when a new item starts never ran, so a speed set with `/playback speed` or `!speed` stayed on for every following file. It now resets when the playing item changes: a file ending, `next`, the queue starting, or picking an item. Seeking, pausing and playlist cleanup leave it alone.

## 1.20.3 - 2026-11-12

### Fixed
- **Playlist cleanup re-sent Now Playing over and over**: The bot spotted track changes by the current item's position number in the playlist. Removing missing files above it shifted that number on each delete, so the same title was announced repeatedly. If something was queued, it could also jump to the queued item mid-cleanup. Track changes are now spotted by the item's VLC ID.

## 1.20.2 - 2026-11-10

### Fixed
- **`/playlist play-search` failed with many matches**: The results preview went over Discord's 1024-character limit for an embed field when titles were long, so the reply and picker never appeared. The preview is now split across fields, and all 25 results still show.
- **`!play_search` could exceed Discord's message limit**: A very long search text could push the results message over 2000 characters. The query shown in the header is now cut at 60 characters.

## 1.20.1 - 2026-11-10

### Fixed
- **`/playback next` skipped the queue**: It moved to VLC's next playlist item instead of the first queued item. `next` now plays the queue first on both slash and prefix commands.
- **The queue was ignored when a file ended and VLC moved on by itself**: The bot only picked up the queue when VLC stopped or paused at the end of a file, so queued items were often skipped. Choosing a specific item to play still takes priority, and the queue waits until it ends.
- **Queued items could vanish without playing**: After VLC restarted or the playlist reloaded, a queued item could point at an ID VLC no longer has, or at a different file. It was removed as if it had played. These entries are now skipped with a log warning and the next queued item plays.
- **Stop didn't stick while something was queued**: The queue started again within about half a second. Stop now holds the queue until playback resumes.

## 1.20.0 - 2026-11-05

### Changed
- **Schedule commands need an allowed role**: `/schedule add`, `list` and `remove`, plus `!schedule`, `!schedules` and `!unschedule`, had no role check, so anyone could schedule a movie to start a minute later or remove a schedule. They don't require being in the voice room.
- **More playback commands need you in the voice room**: `play`, `stop`, `restart`, `rewind`, `forward`, changing `speed` or `shuffle`, and clearing or removing queue items now follow the voice room rules. `pause` and status-only commands stay open.
- **A configured voice room that can't be found now blocks playback commands**: A wrong `VOICE_JOIN_CHANNEL_ID`, or one that isn't a voice channel, used to turn the rules off for everyone without warning. A startup warning now also covers this, and a room that isn't set at all.

### Fixed
- **Playback could be skipped from outside the voice room**: `forward` (also `!skip`) had no room check, and seeking past the end of an item moves VLC to the next one.
- **Leaving voice during the schedule prompt still worked**: The room check only ran before the Continue/Cancel prompt. It now runs again after Continue, which also stops the click replacing something another user started during the wait.
- **`/playback pause` could resume or start playback**: VLC's `pl_pause` is a toggle. Pause now only pauses.

### Added
- **Command and guard logging**: Every command and voice room decision is logged with the user who ran it, so reports can be traced.

## 1.19.1 - 2026-11-05

### Fixed
- **`/request tv` showed an error for series you already have**: Requesting a series whose seasons were all in the library or already requested showed `❌ Request failed: No seasons available to request (HTTP 202)`. It now shows `ℹ️ Nothing new to request` and says every season is already available or requested.

## 1.19.0 - 2026-11-05

### Added
- **TV series requests**: `/request tv <title>` searches TMDB and requests every season through Overseerr/Jellyseerr, with the same picker, tracking and availability announcement as `/request movie`. `OVERSEERR_SONARR_SERVER_ID` sends these requests to a specific Sonarr instance, and blank uses Overseerr's default. A series that's already available can be requested again to pick up new seasons.

### Fixed
- **Duplicate check after a re-request**: The check read a title's oldest tracked request, so after a declined or failed request was retried, the title could be requested again while the retry was still live. It now reads the latest request.

## 1.18.0 - 2026-11-05

### Added
- **Watch leaderboard**: `/stats` and `!stats` show the top 10 by hours watched and by titles finished, and anyone can use them. Everyone in the voice room is credited while VLC is playing. A title counts as finished at 85% of its minutes, even across several sittings, and only once per person. Each TV episode counts as its own title, and a Radarr upgrade stays the same title. Totals are kept in `watch_stats.json`. Tracking needs `VOICE_JOIN_CHANNEL_ID` and starts from zero. Set `STATS_EXCLUDED_USER_IDS` to keep accounts such as the streaming account off the board.

### Fixed
- **`/help` disappeared after a global slash cleanup**: `/system clear-global-slash` and `!clearglobalslash` removed `/help` until the bot restarted, because only the command groups were restored afterwards. `/help` is now restored with them.

## 1.17.16 - 2026-11-03

### Added
- **Multiple command channels**: `COMMAND_CHANNEL_ID` now accepts a comma-separated list (e.g. `111,222`). Slash commands work in every listed channel, separately from `WATCH_ANNOUNCE_CHANNEL_ID`, so commands can run in two channels while announcements go to just one. Prefix-command replies stay in the channel they were typed in when that channel is listed, and otherwise go to the first listed channel. A single ID works as before.

## 1.17.15 - 2026-11-02

### Fixed
- **Scheduled movies played the wrong item after playlist cleanup**: A schedule only used its playlist number when it fired. After `/admin cleanup-playlist` removed missing files, every later number shifted and the schedule played whatever item now had that number. A schedule now finds its movie by file path. If that file is gone, for example because Radarr replaced it with an upgrade, the schedule switches to the newest playlist item with the same title and year and updates its number. This also covers an old file that was deleted from disk before cleanup removed it from the playlist. This runs from 10 minutes before start, so the reminder shows the correct number. If nothing matches, the schedule is skipped and logged rather than playing a different movie.

## 1.17.14 - 2026-10-31

### Fixed
- **Removed watch folder came back seconds later**: If a background watch scan read the folder list just before `/watch remove` (or `!watch_remove`) saved it, the scan re-added the folder. Its files were then queued again, because removal had cleared the record of files already seen. A scan already walking the folder could also queue its files again right after the playlist purge. Scans and removals now take turns, so the removed folder stays removed.
- **Partial reads of the watch folder list**: `.env` and `WATCH_FOLDERS_FILE` are now written to a temporary file and renamed into place, so a scan can't read a half-written list. Background reloads also no longer clear the record of files already seen, so a folder that briefly drops out of the config isn't queued again in full when it returns. Only an explicit removal clears it.

## 1.17.13 - 2026-10-30

### Fixed
- **Year in square brackets was ignored for TMDB lookups**: A filename like `Red Sorghum (紅高粱) [1988].mkv` lost its year because every `[...]` tag was stripped, so the TMDB match couldn't tell the 1988 film from the 2014 TV series and picked the series. A bracketed year such as `[1988]` is now kept, and other bracketed tags are still removed.
- **Non-Latin alternate titles polluted the TMDB search**: A parenthesized alternate title like `(紅高粱)` was searched as part of the title (`Red Sorghum 紅高粱`), which kept it from matching exactly. It is now dropped when there is a Latin title to search with. Latin parentheticals such as `(US)` are unchanged.

## 1.17.12 - 2026-10-30

### Fixed
- **Wrong TMDB match for titles with `&` or short titles**: Now-playing and other TMDB lookups could pick an unrelated title. `&` was dropped during matching, so `Love & Death` matched `Love Death Dog`, and `Love.and.Death` didn't match the real `Love & Death`. A short title that merely appeared inside a longer one (`Love and Death` in `10 Stories About Love and Death`) also scored almost like an exact match. `&` and `and` are now treated as equal, and partial matches score by how much of the title they cover. Movie and TV lookups now share one scoring function.
- **Stray `( )` in parsed TV titles**: A filename like `Show (2023).mkv` was parsed as the series `Show ( )`. The empty brackets are now removed.

## 1.17.11 - 2026-10-30

### Added
- **Remove a watch folder**: New owner-only `!watch_remove <path>` and `/watch remove` take a folder out of the watch list, stop scanning it right away, and remove its files from the VLC playlist. The item that's currently playing is left in place. `/watch remove` (and `!watch_remove` with no path) shows the watched folders in an embed with a dropdown to pick from. Use `--keep` or `purge_playlist:False` to leave the playlist untouched.

### Fixed
- **Removed watch folders kept being scanned**: Taking a folder out of `WATCH_FOLDERS` (or `WATCH_FOLDERS_FILE`) while the bot was running had no effect until a restart, so a deleted folder logged "Watch folder not found" on every scan. The watcher now drops removed folders on its next scan.

## 1.17.10 - 2026-10-28

### Fixed
- **Relative playlist autosave path saved outside the project**: A relative `PLAYLIST_AUTOSAVE_FILE` (such as the `template.env` default `ctrlvee_playlist.xspf`) was written two folders above the project. It's now saved next to `bot.py`. Absolute paths are unaffected. If you used a relative path, an old copy may still be sitting two folders up.
- **Truncated playlist autosave on crash**: Autosave now writes to a temporary file and renames it into place, so a crash or power loss mid-save can't leave a half-written playlist.
- **One startup failure skipped the rest**: If starting the watch folder failed, the movie request tracker, playlist autosave, and voice join were skipped too, and the log only said "Failed to start WatchFolderService". Each now starts independently and logs its own error.
- **Startup crash on an unexpected VLC status**: The startup VLC check no longer fails when VLC's status has no playback state; it logs `unknown` instead.

### Changed
- **Reconnects no longer repeat startup work**: Discord reconnects re-ran the startup sequence (config and command logs, VLC check, role check, notifier setup). Now only voice join and presence are refreshed on a reconnect.
- **Startup doesn't stall the bot**: The startup VLC check and the wait for the initial watch-folder scan now run in the background.

## 1.17.9 - 2026-10-28

### Fixed
- **Duplicate "Total Size" in watch-folder announcements**: A batch of new files that didn't match a TMDB season showed the **Total Size** field twice. It now appears once.
- **Unneeded TMDB lookups for new-media announcements**: A single new movie was looked up on TMDB twice (the first result was discarded). Files found on the initial scan were still looked up once even though the announcement doesn't use TMDB, and single TV episodes hidden by `SUPPRESS_SINGLE_TV` were looked up before being suppressed. Each now does only the lookups it needs.

### Changed
- **New-media announcements no longer stall the bot**: The TMDB lookups and VLC playlist read for a watch-folder announcement now run in the background, so other commands and voice handling keep responding while it's being built.

## 1.17.8 - 2026-10-28

### Changed
- **Schedule proximity guard reads runtimes VLC hasn't parsed yet**: When a playlist entry has no runtime in VLC (for example, a freshly added file that hasn't been played), the bot now reads the file's runtime itself using libvlc (the already-required `python-vlc`). The overlap check therefore uses the real runtime rather than the fixed `SCHEDULE_PROXIMITY_WINDOW_SECONDS`, including for items already queued ahead of a `queue add-next`. The fixed window is still used when the file can't be read (libvlc missing, unreachable share, or a 2-second timeout), and for `next` with nothing queued, `previous`, and a multi-result `/playlist play-search`. The read runs in the background so it doesn't hold up the rest of the bot, and slash commands that go through the guard (`/playback next`, `previous`, `play`, `/playlist play-search`, `/queue add-next`) now acknowledge the interaction ("CtrlVee is thinking…") before checking, so a slow read can't trigger `404 Unknown interaction`.

## 1.17.7 - 2026-10-21

### Added
- **Original language in TMDB embeds**: Movie and TV info embeds (now playing, scheduled-start announcements) now include an **Original Language** field from TMDB, e.g. `Korean`. Shows the ISO code (e.g. `TL`) if TMDB doesn't provide a name for it.

### Changed
- **Schedule proximity guard uses the real runtime**: Instead of a fixed 30-minute window, the Continue/Cancel prompt now fires when an upcoming scheduled movie would start before the item you're playing finishes, based on that item's runtime from VLC. A 2-hour movie started 90 minutes before a schedule now prompts, and a short clip that ends before the schedule no longer does. The prompt shows the item's runtime and when it would end. `queue add-next`/`!queue_next` count from when the queued item would actually start (after the current item and anything already queued). `SCHEDULE_PROXIMITY_WINDOW_SECONDS` is still used when the runtime isn't known: VLC hasn't parsed the file yet, `next` with nothing queued, `previous`, or a multi-result `/playlist play-search`.

## 1.17.6 - 2026-10-16

### Fixed
- **"Unknown interaction" (404) on slow slash commands**: Discord drops a slash command that isn't answered within 3 seconds. `/playlist search`, `/playlist play-search`, `/playlist list`, `/queue add-next`, `/queue status`, and `/queue remove` fetched the playlist from VLC before replying, so a slow VLC response or large playlist made the reply fail with `404 Unknown interaction`, even when the action (e.g. queueing the item) had already succeeded. These commands now acknowledge the interaction first ("CtrlVee is thinking…") and then post the result.

## 1.17.5 - 2026-10-16

### Changed
- **Schedule times shown in each viewer's timezone**: Schedule confirmations, the schedule list, the "already scheduled" error, and the schedule-proximity prompt now show the time in Philippine time followed by a Discord timestamp, e.g. `2026-10-20 20:00 PST · <local date/time> (in 4 days)`. Each person's Discord app renders the timestamp in their own timezone and keeps the relative part counting down. Schedules are still entered and run in Philippine time.

## 1.17.4 - 2026-10-14

### Fixed
- **Duplicate voice guard tasks after a gateway reconnect**: `on_ready` fires again when Discord starts a new gateway session, and each time it started another voice connection guard (and initial voice-join retry). The copies shared the same reconnect counters and could try to rejoin voice at the same moment. Each task now starts only if one isn't already running.

## 1.17.3 - 2026-10-14

### Fixed
- **Raw connection errors in Overseerr/Radarr responses**: When Overseerr or Radarr was down or returned an error, the bot showed the full `requests` exception (e.g. `HTTPConnectionPool(host=..., port=5055): Max retries exceeded ... Connection refused`) or the raw response body. It now shows a short message such as `Overseerr is unreachable (is it running?)`, `didn't respond in time`, `rejected the API key (HTTP 401)`, or `had an internal error (HTTP 502)`. The full error is still logged. Overseerr's own request errors (e.g. already requested) are still shown as-is.

## 1.17.2 - 2026-10-03

### Fixed
- **Voice channel status reverting to ▶ while paused or stopped**: The Now Playing announcer always set the voice status as playing, and the monitor calls it on every VLC state change (and the periodic announcer calls it on a timer). Pausing or stopping showed `⏸ Title` or the idle text for a moment, then flipped back to `▶ Title`. The announcer now uses VLC's actual state (commands that just started playback still count as playing), and a stopped state always shows `VOICE_STATUS_IDLE_NAME` or clears the status.

## 1.17.1 - 2026-10-03

### Fixed
- **Voice channel status not showing ⏸ on pause**: The status was only refreshed on track changes, so pausing or resuming left it on `▶ Title`. It now also updates when VLC switches between playing and paused.
- **Voice channel status stuck after a movie ends**: When a movie finished paused with nothing queued, the bot's presence was cleared but the voice status stayed on `⏸ Title`. It now switches to `VOICE_STATUS_IDLE_NAME` (or clears if that's empty), the same as when VLC is stopped.

## 1.17.0 - 2026-10-03

### Changed
- **Shorter voice channel status**: The now-playing voice channel status now reads `▶ Title` while playing and `⏸ Title` while paused, replacing `Now Playing: Title [Paused]`. `VOICE_STATUS_PREFIX` now defaults to `▶`, and `VOICE_STATUS_SHOW_PAUSED` swaps the prefix for `⏸` instead of appending `[Paused]`.

### Fixed
- **Voice channel status skipped without Manage Channels**: Status updates were skipped unless the bot had Manage Channels, even though Discord only requires Set Voice Channel Status while the bot is in the channel. Either permission is now accepted.

## 1.16.1 - 2026-09-28

### Fixed
- **`/playlist play-search` crashing on more than 25 matches**: The result picker trimmed matches to Discord's 25-option select limit but built the dropdown from the untrimmed list, raising `ValueError: maximum number of options already provided (25)`. The dropdown now uses the trimmed list, matching the embed's "top 25" preview.

## 1.16.0 - 2026-09-20

### Changed
- **Schedule proximity guard now confirms instead of just warning**: `play-item`/`play-search`, `next`/`previous`, and `queue add-next`/`!queue_next` now prompt the issuer with **Continue**/**Cancel** buttons when an upcoming scheduled movie is close (previously it only posted a non-blocking warning and proceeded regardless). Clicking Cancel, or leaving the prompt untouched for `SCHEDULE_PROXIMITY_CONFIRM_TIMEOUT_SECONDS` (default 30s), now stops the command instead of playing anyway.

## 1.15.0 - 2026-09-19

### Added
- **Schedule proximity guard**: `play-item`/`play-search`, `next`/`previous`, and `queue add-next`/`!queue_next` now warn (without blocking) the issuer when an upcoming scheduled movie is due to start within `SCHEDULE_PROXIMITY_WINDOW_SECONDS` (default 30 minutes), naming the movie and who scheduled it. A schedule that has already started does not trigger it. Controlled by `ENABLE_SCHEDULE_PROXIMITY_GUARD` (default: on).
- **"Scheduled By" on schedule embeds**: `!schedule`/`!schedules` and `/schedule add`/`/schedule list` now show who scheduled each movie — the scheduler's identity was already tracked internally but never surfaced.

## 1.14.0 - 2026-09-17

### Added
- **`/admin reconnect-voice`**: Owner-only command to force an immediate voice channel reconnect attempt without restarting the bot process, for when the background voice guard leaves the bot missing from its channel without reconnecting on its own.

### Fixed
- **Changelog embed field overflow**: `!changelog` / `/system changelog` capped sections to 5 items but not by character count, so a long section (e.g. v1.13.2's Fixed, 1600 chars) could still exceed Discord's 1024-char field cap and fail to send. Both command paths now share one helper that clips by character count instead.
- **`setup.py` failing with "No module named pip"**: `python -m venv` can report success even when the created venv has no pip bundled (common on Debian/Ubuntu without `python3-pip` installed alongside `python3-venv`). `setup.py` now detects this and self-heals via `ensurepip` before giving up with an actionable error.
- **`setup.py` reusing a broken `.venv` with no `activate` script**: A venv left behind by the failure above is missing `bin/activate` (Python's `venv` module only writes it after its own pip bootstrap succeeds), but `setup.py` only checked for `bin/python` and happily reused it on the next run — so `source .venv/bin/activate` kept failing even after the pip fix. It now also checks for `activate` and rebuilds the venv from scratch if it's incomplete.

## 1.13.2 - 2026-09-16

### Fixed
- **Readable allowed roles in `/admin show-config`**: ALLOWED_ROLES now render as `@role-name` names resolved against the server the command is run in — both ID and name entries — and configured roles that don't exist in that server (deleted, renamed, or from another guild) are omitted instead of showing a bare role ID.
- **show-config no longer overflows Discord's field limit**: When `ALLOWED_ROLES` / `WATCH_FOLDERS` etc. were long, `/admin show-config` could exceed Discord's 1024-char embed-field cap and fail with a 400. Fields are now clipped with a "… and N more" note.
- **Readable roles in access-denied messages**: Denial messages now say the readable role name (e.g. "CtrlVee admin") instead of a raw role ID when the user lacks one of `ALLOWED_ROLES`.
- **Playback advance/queue commands now respect the voice-room hijack guard**: `!next`, `!previous`, `/playback next`, `/playback previous`, `!queue_next`, and `/queue add-next` (previously unguarded beyond the role check) are now blocked while the person who started the current item is still in the voice room — the "hijacked by a `next`" path. Ownership still frees as soon as the item actually changes (auto-advance, `stop`, or the watcher's own `next`).
- **Stable order for TV-series search results**: `!search` / `!play_search` matched episodes of a series against a filename-length penalty, so a short-titled episode (e.g. `S01E07 AIM`) could outrank `S01E01 First Day` and scramble the picker. Relevance scoring no longer penalizes longer filenames; tied episodes now fall out in playlist order, keeping a season sequential.

## 1.13.1 - 2026-09-15

### Fixed
- **Cleanup no longer disconnects the bot**: `!cleanup` (`cleanup_missing`) and `/admin cleanup-playlist` ran the whole playlist scan synchronously on Discord's event loop — for large playlists or slow/missing network shares, file-existence and VLC HTTP checks could block past heartbeat expiry and silently drop the gateway connection. The scan now runs in a worker thread. Also, the "Bot is Online" banner is now sent once per process, so a reconnect no longer re-posts it.

## 1.13.0 - 2026-09-15

### Changed
- **Play-Search Picker**: When `/playlist play-search` or `!play_search` returns more than one result, a numbered list and interactive picker (slash) or reply-to-select prompt (prefix) is shown instead of auto-playing the top match, with a cancel/dismiss option on both. Single-result searches still play immediately without any picker.

## 1.12.0 - 2026-09-14

### Added
- **Voice Room Rules**: Playback-start commands now behave like music bots, gated by the designated voice channel (`VOICE_JOIN_CHANNEL_ID`). A user must be in the room to use `/playback play-item` and `/playlist play-search` (or `!play_num` / `!play_search`), and another user cannot take over the currently playing item while the person who started it is still in the room — they're asked to coordinate instead. Ownership is per-track, so once the item changes (auto-advance, watch folder, `next`/`stop`) the slot is free again. Controlled by `ENABLE_VOICE_ROOM_RULES` (default: on); `queue add-next` / `!queue_next` remain unguarded.

## 1.11.4 - 2026-09-13

### Added
- **Playlist Numbers in Watch-Folder Announcements**: New-media announcements now show the playlist position of each added file, plus the exact command to play it (`!play_num <n>` in prefix mode, `/playback play-item <n>` in slash mode) — no need to check the list first. Single files get a "Playback" field; multi-file batches get a "Playlist Positions" list.

## 1.11.3 - 2026-09-12

### Changed
- **Sequential Episode Enqueueing**: Files detected by the watch folder service are now enqueued in episode order (season, then episode) instead of filesystem directory order, so a freshly added TV season plays in the right sequence.

## 1.11.2 - 2026-09-12

### Changed
- **Help Output Cleanup**: `/help` and `/system help` no longer list owner-only `/admin` commands. Added the previously-missing `/request` group (`movie`, `status`, `clear`) to the listings.

## 1.11.1 - 2026-09-09

### Changed
- **Public `/playlist play-search`**: The `/playlist play-search` response is no longer ephemeral — other users in the channel can now see which item was loaded.
- **Root `/help` Slash Command**: Added a top-level `/help` command (outside `/system` and `/admin`) that lists all available commands. Made `/system help` non-ephemeral as well.

## 1.11.0 - 2026-09-09

### Added
- **Owner Config Overview**: Added `/admin show-config` (owner-only) to quickly glance at the current configuration for the guild the bot is in. Channel IDs and role IDs are resolved to readable names, secrets and voice-chat timing/tuning numbers are omitted, and the output is an ephemeral embed.

## 1.10.1 - 2026-09-03

### Fixed
- **Stuck "Failed" Movie Requests Never Notifying**: A request that failed once (e.g. Overseerr's grab attempt errored) stopped being polled forever, so if the media later became available anyway (a manual Radarr retry, another request for the same title) the requester was never notified. Declined/failed requests now stay pollable until the media is actually available or the request is removed from Seerr.

## 1.10.0 - 2026-08-31

### Added
- **Movie Requests (Overseerr/Jellyseerr)**: Added `/request movie <title>`, which searches TMDB, lets you pick the right match, and submits the request to a self-hosted Overseerr/Jellyseerr instance, tracking who requested it.
- **Movie Request Status & Cleanup**: Added `/request status` to show your own tracked requests with a live status check, and `/request clear` to remove your declined/failed/removed requests from tracking.
- **Availability & Removal Detection**: Background polling detects when a requested movie becomes available and posts an announcement (with an @mention and metadata) in a configurable channel; it also detects when a request is declined, fails, or is removed on the Seerr side and updates its status quietly, without blocking a future re-request of the same title.
- **Overseerr Radarr Instance Routing**: Added `OVERSEERR_RADARR_SERVER_ID` to route new requests to a specific Radarr instance configured in Overseerr, for setups with multiple Radarr instances.
- **No-Results Search Logging**: Added `SEARCH_LOG_CHANNEL_ID` to optionally log searches that return no results (`/request movie`, `/playlist search`, `/playlist play-search`) — query, requester, guild, channel, and a jump link — falling back to the terminal log when unset.
- **Movie Request Picker Cancel Button**: The `/request movie` picker now has a Cancel button so users aren't stuck waiting out the selection timeout.

### Fixed
- **Slash Command Interaction Timeouts**: `/playback status` and `/playback speed` now defer before making VLC HTTP calls, preventing "Unknown interaction" errors when VLC is slow to respond.
- **Duplicate Movie Requests**: Requesting an already-active (or already-available) title now shows its existing status instead of submitting a duplicate request to Overseerr.

## 1.9.31 - 2026-08-07

### Added
- **First-Time Setup Script**: Added `setup.py` and `scripts/configure_env.py`, a cross-platform one-command setup (`python3 setup.py` / `python setup.py`) that creates the virtual environment, installs dependencies, and walks through the essential `.env` settings (Discord token, allowed roles, command mode, VLC connection, TMDB key) — replacing five manual commands and a hand-edited 58-variable `template.env`.

## 1.9.30 - 2026-08-07

### Changed
- **Startup Command Mode Messaging**: Updated startup announcement text to show only the active command method(s) and a matching usage hint (prefix-only, slash-only, or hybrid).
- **Prefix-First Defaults**: Switched default command mode behavior to prefix-first by making slash commands opt-in (`ENABLE_SLASH_COMMANDS=false` by default) for backward compatibility with existing deployments.

## 1.9.29 - 2026-08-05

### Changed
- **Slash Cleanup Command Placement**: Moved playlist-missing-file cleanup to owner admin scope via `/admin cleanup-playlist`.
- **Legacy Alias Removal**: Removed the temporary `/playback cleanup` slash alias now that admin cleanup is established.

## 1.9.28 - 2026-08-01

### Changed
- **Slash Playback Command Cleanup**: Renamed `/playback play-num` to `/playback play-item` for clearer intent when selecting a playlist entry by number.
- **Speed Command Consolidation**: Merged `/playback speed-status` into `/playback speed`, which now supports both status checks and rate changes from a single command.
- **Shuffle Command Consolidation**: Replaced separate slash shuffle commands with a single `/playback shuffle` command that supports `status`, `toggle`, `on`, and `off` actions.

## 1.9.27 - 2026-07-29

### Changed
- **Slash Command Channel Policy Hardening (Tracking Checkpoint)**: Enforced channel restrictions for slash commands using a global CommandTree check so guild slash commands only execute in allowed channels derived from config.
- **Point-In-Time Marker**: This release marks the enforcement checkpoint for channel-scoped slash execution policy rollout (2026-07-29), including deny-path logging for verification.
- **Policy Behavior Clarification**: When `COMMAND_CHANNEL_ID>0`, slash commands are restricted to that channel; otherwise they are restricted to `WATCH_ANNOUNCE_CHANNEL_ID`. If both are unset/`0`, guild slash commands are blocked until one is configured.

## 1.9.26 - 2026-07-29

### Added
- **Startup Sync Scope Warning**: Added a startup warning when both `SLASH_COMMAND_GUILD_ID` and `SYNC_GLOBAL_COMMANDS=true` are configured, to highlight potential duplicate slash command entries (guild + global) in the same server.

### Changed
- **Dev Slash Sync Scope Control**: In development guild mode (`SLASH_COMMAND_GUILD_ID>0`), slash sync is now guild-only by default and global sync runs only when `SYNC_GLOBAL_COMMANDS=true`.
- **Sync Diagnostics Output**: Updated owner sync outputs (`!syncslash` and `/system sync`) to explicitly report when global sync is skipped.
- **Configuration Surface**: Added and documented `SYNC_GLOBAL_COMMANDS` in config logging, template env, and README migration notes.

## 1.9.25 - 2026-07-29

### Added
- **Playback Advanced Slash Controls (Slice 6)**: Added `/playback speed`, `/playback speed-status`, `/playback shuffle-on`, `/playback shuffle-off`, and `/playback shuffle-toggle`.

### Changed
- **Slash Help Coverage**: Updated `/system help` to include the new playback advanced controls.
- **Hybrid Migration Continuation**: Prefix and slash playback advanced controls now run in parallel for staged rollout.

## 1.9.24 - 2026-07-29

### Changed
- **Shared Query Visibility**: Updated read-only slash query outputs to be channel-visible (non-ephemeral) for `/playlist list`, `/playlist search`, `/queue status`, and `/schedule list` so non-issuers can view results.

## 1.9.23 - 2026-07-29

### Changed
- **Watch Command Permission Tightening**: Updated watch-folder add command to owner-only for both prefix (`watch_add`) and slash (`/watch add`) usage.

## 1.9.22 - 2026-07-29

### Added
- **Schedule, Watch, and Admin Slash Commands (Slice 5)**: Added `/schedule` slash group with `add`, `list`, and `remove`; `/watch add`; and owner-only `/admin list-guilds` plus `/admin leave-server`.

### Changed
- **Slash Help Coverage**: Updated `/system help` to include `/schedule`, `/watch`, and `/admin` command groups.
- **Hybrid Migration Continuation**: Prefix and slash commands for schedule/watch/admin now run in parallel for staged rollout.

## 1.9.21 - 2026-07-29

### Added
- **Subtitles and Audio Slash Commands (Slice 4)**: Added `/subtitles` slash group with `list`, `set`, `next`, and `previous`, plus `/audio` slash group with `list` and `set`.
- **Owner Cleanup Slash Command**: Added owner-only `/playback cleanup` command for removing missing files from VLC playlist.

### Changed
- **Cleanup Permission Tightening**: Updated prefix `cleanup` command to owner-only.
- **Slash Help Coverage**: Updated `/system help` to include `/subtitles` and `/audio` command groups.
- **Hybrid Migration Continuation**: Prefix and slash subtitle/audio commands now run in parallel for staged rollout.

## 1.9.20 - 2026-07-29

### Added
- **Playlist and Queue Slash Commands (Slice 3)**: Added `/playlist` slash group with `list`, `search`, and `play-search`, plus `/queue` slash group with `add-next`, `status`, `clear`, and `remove`.

### Changed
- **Slash Help Coverage**: Updated `/system help` to include the new `/playlist` and `/queue` command groups.
- **Hybrid Migration Continuation**: Prefix and slash commands for playlist and queue now run in parallel for staged rollout.

## 1.9.19 - 2026-07-29

### Added
- **Playback Slash Commands (Slice 2)**: Added `/playback` slash command group with `play`, `pause`, `stop`, `restart`, `rewind`, `forward`, `next`, `previous`, `play-num`, and `status`.

### Changed
- **Slash Role Permission Parity**: Added role-check logic for slash playback commands to mirror existing `ALLOWED_ROLES` behavior used by prefix commands.
- **Hybrid Migration Path**: Prefix commands remain available while slash playback commands are introduced in parallel.

## 1.9.18 - 2026-07-29

### Added
- **Slash Command Foundation**: Added initial `/system` slash command group with `help`, `version`, `privacy`, `changelog`, and `radarr-recent` commands.
- **Slash Migration Config Toggles**: Added `ENABLE_PREFIX_COMMANDS`, `ENABLE_SLASH_COMMANDS`, and `SLASH_COMMAND_GUILD_ID` configuration values to support staged migration and faster development sync.

### Changed
- **Message Content Intent Dependency Control**: Bot now enables `message_content` intent only when prefix commands are enabled. This allows deployments to disable prefix commands and run slash-only mode without Message Content Intent.
- **Startup Slash Sync Behavior**: Added startup command-tree sync logic for global or guild-scoped slash command registration depending on configuration.

## 1.9.17 - 2026-07-29

### Added
- **Repository Terms of Service Document**: Added `TERMS.md` as a public Terms of Service page suitable for Discord bot verification submissions.

### Changed
- **Search Result Title Truncation UX**: Long `!search` results now use middle truncation so filename suffix details (such as `SxxEyy`) remain visible instead of being cut off at the end.
- **Command Input Error Messages**: Improved command error handling to show command-specific, example-based guidance for invalid or missing arguments (for example `play_num`, `queue_next`, `schedule`, `unschedule`, `rewind`, `forward`, `remove_queue`, and others).

## 1.9.16 - 2026-07-08

### Added
- **Dedicated Command Channel**: Added optional `COMMAND_CHANNEL_ID` environment variable. When set to a text channel ID, all bot responses are redirected to that channel instead of the channel the command was typed in. Commands are still accepted from any channel (e.g. voice channel text chat), so the voice channel stays clean while responses appear in one central place. Falls back to the originating channel if the configured channel cannot be resolved.

### Upgrade Notes
- Add `COMMAND_CHANNEL_ID=<your_text_channel_id>` to your `.env` file to enable this feature.
- Leave it at `0` or unset to keep the existing behavior (replies in-channel).

## 1.9.15 - 2026-06-19

### Added
- **Built-in Privacy Command**: Added `!privacy` (aliases: `!policy`, `!data_policy`) to provide an in-bot privacy statement covering data processing, storage, and usage boundaries.
- **Repository Privacy Document**: Added `PRIVACY.md` as the canonical privacy statement file for public reference.
- **Privacy Config Fields**: Added optional `PRIVACY_POLICY_URL` and `PRIVACY_CONTACT` environment variables for linking a full policy and support contact.

### Changed
- **Help and Version UX**: Updated `!controls` to include `!privacy`, and updated `!version` to surface privacy-policy link information when configured.
- **Discord Intent Transparency Docs**: Updated README and environment template guidance to clarify Message Content Intent usage and where users can view policy details.

### Upgrade Notes
- Add optional privacy metadata to your `.env` file:
  - `PRIVACY_POLICY_URL=https://your-domain/privacy`
  - `PRIVACY_CONTACT=your-email-or-support-link`
- Run `!privacy` after deploy to verify the in-bot statement renders as expected.
- Update your Discord Developer Portal app description/about text to include your privacy policy URL for easier reviewer/user access.

## 1.9.14 - 2026-04-16

### Added
- **Audio Track Selection Commands**: Added `!audio_list` and `!audio_set <number>` to support selecting among multiple embedded audio streams (for example, English dub vs Japanese).

### Changed
- **Audio Command UX**: Updated controls/help text and README command reference to document audio track listing and direct selection.

## 1.9.13 - 2026-03-23

### Fixed
- **AKA Title Fallback for Metadata Lookup**: When a movie filename contains `AKA` (e.g., `Hachikô monogatari AKA Hachi-ko`), each alternative title is now tried as a separate TMDB search term before giving up, improving hit rate for foreign/dubbed releases with dual titles.
- **Folder Name Fallback for Metadata Lookup**: If all title-based TMDB searches fail, the parent folder name of the file is parsed and used as a final search candidate. Movie folders typically contain a clean title and year, recovering metadata for files with ambiguous or garbled names.

## 1.9.12 - 2026-03-18

### Changed
- **Owner Utility Command Visibility**: Removed owner-only guild management commands from the public `!controls` help embed to reduce discoverability by non-owners.
- **Search Results UX**: `!search` now uses interactive pagination for multi-page results instead of truncating output in a single embed field.

### Fixed
- **Search Result Field Overflow Handling**: Search result rendering now enforces character-aware page splitting to stay within Discord embed field limits.
- **Playlist List Pagination Integrity**: `!list` pagination now respects both item count and character limits, preventing long entries from causing hidden/skipped items on a page.

## 1.9.11 - 2026-03-16

### Added
- **Owner Utility Commands for Guild Management**: Added `!list_guilds` (aliases: `!guilds`, `!servers`) to list all guilds the bot is in, and `!leave_server [guild_id]` (aliases: `!leave_guild`, `!leave`) to leave the current guild or a specific guild by ID.
- **Startup Role-Config Diagnostics**: Added startup validation warnings for `ALLOWED_ROLES` mismatches (missing names, case-only name mismatches, missing role IDs) per guild, plus a compact aggregate summary line for quick log scanning.

### Changed
- **Flexible Role Authorization Inputs**: `ALLOWED_ROLES` now accepts a mixed list of role names and role IDs, including role mention format (e.g., `<@&123...>`), making role checks resilient for special-character role names.
- **Role Requirement Display Formatting**: Help/footer and permission error messaging now render configured role IDs clearly (e.g., `ID:123456789012345678`) alongside role names.
- **Configuration Documentation Updates**: Updated `template.env` and README guidance to document mixed role-name/role-ID usage for `ALLOWED_ROLES`.

### Fixed
- **Voice Reconnect Debounce Scope Error**: Fixed an `UnboundLocalError` in `on_voice_state_update` for `_voice_debounce_until` by correcting variable scope handling during reconnect debounce updates.

## 1.9.10 - 2026-03-09

### Changed
- **Voice Stack Dependency Upgrade**: Updated `discord.py[voice]` baseline to `>=2.6.4,<3.0.0` to align with current Discord voice behavior and improve compatibility with post-migration voice requirements.
- **Crypto Dependency Constraint**: Explicitly constrained `PyNaCl` to `>=1.5.0,<2.0.0` in `requirements.txt` for consistent voice runtime behavior across environments.

## 1.9.9 - 2026-03-09

### Fixed
- **TV Filename Parsing for Metadata**: Improved `parse_tv_filename()` to avoid release-group/tracker suffix pollution (e.g., `-iKA[eztv.re]`) when building TMDB queries.
- **Movie Filename Parsing Parity**: Applied the same robust suffix/extension handling to `parse_movie_filename()` so movie metadata lookups are not skewed by scene tags.
- **Safer Extension Handling**: Parsers now strip only known video extensions (instead of generic `splitext()` behavior), preventing malformed title extraction on filenames containing dotted bracket tags.

## 1.9.8 - 2026-03-08

### Fixed
- **Voice Reconnect Attempt Exhaustion**: Reconnect counters now increment only on failed reconnects and reset on successful joins, reducing false exhaustion during transient voice events.
- **Reconnect Debounce State Reliability**: Voice debounce and settle windows are now consistently updated in shared state after successful connect/move flows, preventing rapid re-attempt loops.
- **Reconnect Path Consistency**: `join_voice_channel()` now returns explicit success/failure, and both guard/event reconnect handlers use that result for accurate retry behavior.

## 1.9.7 - 2026-03-06

### Fixed
- **Status vs Periodic Metadata Consistency**: Unified metadata resolution behavior so periodic now-playing announcements and `!status` use the same robust lookup path.
- **VLC Name Fallbacks**: Improved `get_status_embed()` fallback order to better resolve the currently playing item name from playlist and VLC status information when one source is temporarily missing.
- **Duplicate Status Handler Override**: Removed command override behavior from a legacy status implementation so the intended `!status` command path is consistently used.

## 1.9.6 - 2026-03-03

### Changed
- **Playlist Search Matching**: Improved normalization for playlist search so punctuation/spacing variants match reliably (e.g., `V H S 2`, `V.H.S.2`, and `VHS2`).
- **Ranked Search Results**: Search results are now ranked by relevance, prioritizing exact/closest matches first.

### Added
- **Top Match Hint in `play_search`**: When multiple matches exist, the bot now indicates that the top-ranked match was selected.

## 1.9.5 - 2026-02-16

### Added
- **Watch Folder File Support**: New `WATCH_FOLDERS_FILE` option lets you store one watch folder per line in a separate file.

### Changed
- **Watch Folder Parsing**: `WATCH_FOLDERS` now supports commas or semicolons, and paths with commas must be wrapped in double quotes.

### Breaking
- **WATCH_FOLDERS_FILE precedence**: If `WATCH_FOLDERS_FILE` is set, it overrides `WATCH_FOLDERS`. If the file path is invalid, no watch folders are loaded.

## 1.9.4 - 2026-02-12

### Added
- **Movie Edition Tags**: Movie embeds now surface `{edition-...}` tags from filenames (e.g., IMAX, Remastered, Directors Cut) for clearer status and announcements.
- **TV Episode Labels**: Status and now-playing embeds for TV episodes now include an `SxxExx` episode label when present in the filename.
- **Scheduled Announcements Broadcast**: Heads-up reminders and “now playing” notices for scheduled movies are now sent to all configured announce channels (in addition to the scheduling channel).

## 1.9.3 - 2026-01-27

### Fixed
- **TMDB Metadata Matching**: Significantly improved accuracy of movie and TV show metadata retrieval to resolve incorrect matches for similar titles.
  - **Dual-lookup strategy applied everywhere**: For files without explicit episode markers, the bot now tries both movie and TV series lookups and intelligently selects the better match based on scoring. This fix is now applied to:
    - Playback track changes (now playing)
    - Watch folder announcements
    - Status command lookups
  - This resolves cases where TV shows like "Hell's Paradise" or "Memory of a Killer" were being looked up as movies and returning completely wrong results.
  - Enhanced scoring algorithm: Uses multi-factor scoring (title similarity, year proximity, popularity) instead of simple ranking to better distinguish between similar results.
  - **Original title support**: Now checks both `title` and `original_title` fields, fixing issues with anime and foreign films (e.g., "Hell's Paradise" was incorrectly matched to "My Paradise Is Darker Than Your Hell").
  - **Year-based disambiguation**: Implements year proximity scoring (exact match +50pts, 1-year difference +40pts, etc.) to resolve cases like "Memory of a Killer (2026)" being matched to "The Memory of a Killer (2010)".
  - **TV show year extraction**: `parse_tv_filename()` now extracts year from filenames like "Show.Name.2026.S01E01.mkv" and passes it to TMDB API for better filtering.
  - **Improved logging**: Metadata lookups now log the matched title, original title, year, and confidence score for better debugging.

## 1.9.2 - 2026-01-23

### Fixed
- **Subtitle Selection Tracking**: Subtitle selection is now properly tracked and displayed. Since VLC's HTTP API doesn't expose the currently active subtitle track, the bot now maintains client-side tracking. When you use `!sub_set` to change subtitles, the bot remembers your selection and displays it with ✅ in `!sub_list`.
- **Windows Playlist Cleanup Bug**: Fixed critical bug in `!cleanup` command on Windows that was incorrectly marking all files as missing. The issue was in path URI-to-path conversion where `.lstrip('/')` was removing multiple leading slashes instead of just the first one. Now uses `[1:]` for proper single-slash removal.
- Added comprehensive debug logging to playlist cleanup to help diagnose file path resolution issues on all platforms.

### Changed
- `!sub_list` now displays subtitle selection more clearly with a dedicated "Current" field showing the selected track with ✅ or ⚪ (Off).
- Improved error handling and logging in URI-to-path conversion for cross-platform compatibility.

## 1.9.1 - 2026-01-22

### Fixed
- **SUPPRESS_SINGLE_TV**: Added missing Config class attribute to properly load `SUPPRESS_SINGLE_TV` from environment variables. Previously, the setting was ignored, causing single TV episodes to always be suppressed regardless of the `.env` value.

### Added
- **Watch Folder Management**: New `!watch_add <path>` command to add watch folders directly from Discord without manually editing `.env`. The command validates the directory, normalizes the path, and updates the `.env` file immediately with hot-reload support.

## 1.9.0 - 2025-12-22

### Added
- **Radarr Integration**: New multi-instance Radarr support to view recently downloaded movies from one or more Radarr servers.
  - Single-instance mode: Configure `RADARR_HOST`, `RADARR_PORT`, `RADARR_API_KEY`, `RADARR_USE_SSL` for simple setups.
  - Multi-instance mode: Set `RADARR_INSTANCES` (comma-separated names) and configure each instance with `RADARR_<NAME>_*` environment variables.
  - New command: `!radarr_recent [instance|all] [days] [limit]` - Shows recently added movies in a clean embed with Title (Year) grouped by instance.
  - Examples: `!radarr_recent` (all instances, last 7 days), `!radarr_recent asian 14 15` (specific instance, 14 days, max 15 items).
  - Help integration: Radarr commands appear in `!controls` when configured.
- Config helper method `get_radarr_instances()` to retrieve all configured Radarr instances with display names.

### Changed
- `RadarrService` now safely handles missing config attributes using `getattr()` with fallbacks.
- Updated `template.env` and README with comprehensive Radarr configuration examples.

## 1.8.0 - 2025-12-22

### Changed
- Subtitles UX: `sub_set` now uses GUI order only (no `#`), making selection intuitive in Discord. `sub_list` shows a clean, aligned, monospaced list (e.g., `[x]  2. English`).
- Help text updated: Controls/help and usage strings reflect the simpler `sub_set <number|off>` syntax.

### Fixed
- Subtitle selection reliability: Use VLC stream index where available and filter out the "Disable" pseudo-track so numbering matches what users expect.
- Confirmation message: When VLC doesn't immediately mark selection, show the intended track without noisy suffixes.

### Added
- Extra logging around subtitle parsing/selection to aid troubleshooting (IDs, stream indexes, names).

## 1.7.2 - 2025-12-09

### Changed
- Watch-folder announcements: tightened TV detection for single-file additions. Only treat as TV when an explicit episode token is present (SxxExx or 1x02). Prefer movie metadata when both TV and movie parse but no episode token is found.
- Announcement scheduling: added completion/error callbacks so failures in the async announcement task are logged explicitly.
- Commands: replaced obsolete `_update_now_playing` with unified `_announce_now_playing` to avoid AttributeError.

### Added
- Config toggle `SUPPRESS_SINGLE_TV` (default: true) to control whether single-episode TV additions are suppressed. Set to `false` to announce single episodes immediately.

## 1.7.1 - 2025-12-09

### Changed
- Unified "Now Playing" announcements via a single announcer function to de-duplicate command-initiated and auto monitor events.
- Added cooldowns and a suppression window to prevent redundant messages; values are configurable.
- Refined the admin cleanup command to produce a concise names-only embed with a footer indicating it's not broadcasted.
- Minor robustness tweaks around voice reconnect handling and logging based on config.

## 1.7.0 - 2025-12-09

### Changed
- **Voice Reconnect Hardening & Noise Suppression**: Unified voice connection checks, added debounce windows and an initial settle period to avoid thrashing after reconnects. Suppressed noisy internal `discord.voice_state` and `discord.gateway` logs by adjusting logger levels and handlers.
- **Startup → New Media Ordering**: Ensured the startup announcement is sent before any new media announcements, even when `WATCH_ENQUEUE_ON_START=true`.
- **Initial Scan Simplification**: On first watch-folder scan, announcements are compact lists without TMDB metadata to reduce churn.

### Added
- **Config Toggles for Voice Behavior**: New `.env` keys to tune or disable reconnect behavior and logging:
	- `DISCORD_VOICE_LOG_LEVEL`, `DISCORD_GATEWAY_LOG_LEVEL`
	- `VOICE_INITIAL_SETTLE_SECONDS`, `VOICE_DEBOUNCE_SECONDS`
	- `ENABLE_VOICE_GUARD`, `ENABLE_VOICE_EVENTS_RECONNECT`
- **File Sizes in Announcements**: Batch and single-file announcements now include file size or total batch size.
- **TV Season Batch Embeds**: Multi-episode TV additions produce a season summary and, when possible, TMDB show/season context.

### Fixed
- **TV Title Normalization**: Removed trailing year markers from TV folder names before TMDB queries; improved parsing and fallback logging to avoid empty embeds.
- **Presence Log Spam Reduction**: Deduplicated “presence cleared” logs when playback stops.

## 1.6.1 - 2025-12-04

### Changed
- **Smarter Periodic Announcements**: The periodic announcement system has been refactored to be event-driven. It now only activates when playback starts and deactivates when playback stops. This prevents redundant checks and ensures announcements are only made during active sessions.

## 1.6.0 - 2025-12-03

### Added
- **Periodic "Now Playing" Announcements**: The bot can now periodically announce the currently playing media at a configurable interval. This is useful for users who join mid-playback.
    - Controlled by `PERIODIC_ANNOUNCE_ENABLED` (default: `false`) and `PERIODIC_ANNOUNCE_INTERVAL` (default: `300` seconds) in the `.env` file.
- **Genre in Metadata Embeds**: The "Genre" field is now included in TMDB metadata embeds for `!status` and new file announcements.

### Changed
- **Rich Track Change Announcements**: Automatic announcements for track changes are now rich embeds with TMDB metadata, consistent with `!status`.
- **Configuration-driven Announcements**: The notification system now exclusively uses `WATCH_ANNOUNCE_CHANNEL_ID` from the `.env` file, making it more robust.
- **Announcement De-duplication**: A timestamp-based mechanism prevents duplicate announcements when a track change is triggered by both a user command (e.g., `!next`) and the background monitor.

### Removed
- The `set_notification_channel`, `unset_notification_channel`, and `show_notification_channel` commands have been removed as they are now obsolete.

### Fixed
- The periodic announcement will now wait for the configured interval before sending its first message, preventing a misleading announcement immediately on bot startup.

## 1.5.14 - 2025-11-14

### Fixed
- Fixed a startup race condition where the bot's presence would be cleared before the initial media scan could enqueue files. This occurred when the playlist was empty and `WATCH_ENQUEUE_ON_START` was enabled. A guard has been added to prevent presence clearing until the initial scan is complete.

## 1.5.13 - 2025-11-03

### Added
- Voice reconnect and connection tuning are now configurable via `.env`:
	- `VOICE_MAX_RECONNECTS`, `VOICE_RECONNECT_WINDOW`, `VOICE_RECONNECT_COOLDOWN`
	- `VOICE_CONNECT_TIMEOUT`, `VOICE_CONNECT_RETRY_DELAY`, `VOICE_ERROR_RETRY_DELAY`
	- `VOICE_INITIAL_RETRIES` (controls initial join retry count)

### Other
- Updated template.env to include the new voice configuration options.

## 1.5.12 - 2025-11-02

### Added
- Subtitles: `sub_set <id|off>` to explicitly select a subtitle track by ID or disable subtitles.
- Subtitles: `sub_list` to list available subtitle tracks and show the currently selected one.

### Other
- Bump version to 1.5.12

## 1.5.11 - 2025-11-02

### Added
- Presence progress in activity: the bot can now append playback progress (mm:ss/MM:SS) to the title while VLC is playing or paused.
- Config flags:
	- `ENABLE_PRESENCE_PROGRESS` (default: true) — toggles progress-in-presence updates.
	- `PRESENCE_PROGRESS_UPDATE_INTERVAL` (default: 30) — seconds between progress refreshes.
 - Subtitles control: new commands `sub_next` and `sub_prev` to cycle subtitle tracks via VLC's HTTP interface (when supported).

### Notes
- Progress updates respect presence toggles and run in a lightweight periodic task.
- Title length is trimmed to keep the full presence string within a safe display size.

### Other
- Bump version to 1.5.11

## 1.5.10 - 2025-11-02

### Added
- Presence logging reasons: all presence updates now include a concise "reason" in logs, e.g., `startup sync`, `track change`, `auto-queue`, `paused at end`, `stopped`, and more.

### Changed
- Presence activity switched to Watching (🎬) to ensure visibility without requiring a streaming URL.
- Presence throttling refined: new titles update immediately; throttling only suppresses identical titles within the configured window.

### Fixed
- Presence now updates on normal playlist transitions (organic track changes, not just queue/commands).
- Presence is cleared when VLC pauses at the end of a track and no queued item exists, preventing stale titles.
- Voice connection reliability: reduced duplicate join attempts and improved reconnect handling for WebSocket codes 4006/4009.

### Dependencies
- Upgraded `discord.py[voice]` to `>=2.4.0,<3.0.0` for improved Python 3.13 stability.
- Relaxed `PyNaCl` to `>=1.5.0` and `requests` to `>=2.31.0`.

### Other
- Bump version to 1.5.10

## 1.5.9 - 2025-11-02

### Added
- Optional voice channel join: the bot can join a specified voice channel on startup (muted and deafened) to make presence visible in the member list. Controlled by:
  - `ENABLE_VOICE_JOIN`: Enable/disable voice channel join (default: true)
  - `VOICE_JOIN_CHANNEL_ID`: Discord voice channel ID to join
  - `VOICE_AUTO_JOIN_ON_START`: Whether to join immediately on startup (default: true)

### Other
- Bump version to 1.5.9

## 1.5.8 - 2025-11-01

### Changed
- Discord presence now uses the Streaming activity with a clapperboard emoji, e.g., "🎬 Title". No streaming URL is required.
- Presence text and behavior clarified; continues to respect `ENABLE_PRESENCE` and `PRESENCE_UPDATE_THROTTLE`.

### Removed
- `STREAMING_URL` configuration option (no longer needed).

### Other
- Bump version to 1.5.8.

## 1.5.7 - 2025-11-01

### Added
- Optional Discord presence updates: the bot can show the currently playing media as its activity (e.g., "Watching <title>"). Controlled by the `.env` flag `ENABLE_PRESENCE` and throttled by `PRESENCE_UPDATE_THROTTLE`.
- `template.env` updated with `ENABLE_PRESENCE` and `PRESENCE_UPDATE_THROTTLE` entries.

### Changed
- `Playback` cog: presence updates implemented and now respect the `ENABLE_PRESENCE` config. Presence is also cleared at startup when presence updates are disabled.

### Other
- Bump version to 1.5.7.

## 1.5.6 - 2025-10-29

### Added
- `src/utils/command_utils.py`: small helper functions `format_cmd` and `format_cmd_inline` to format command usage strings using the configured `DISCORD_COMMAND_PREFIX`.
 - Playback: added `speed` and `speedstatus` commands to control VLC playback rate. `speed` accepts numeric rates (e.g., `1.5`) and presets/aliases (e.g., `normal`, `spd`, `speed15`) and the bot will attempt to reset the rate back to `1.0` when a file finishes.

### Changed
- Refactored cogs to use the new command formatting helpers (`playback`, `playlist`, `scheduler`) so help and inline usage messages always match the configured command prefix.

### Fixed
- Fixed several help-string occurrences and indentation issues discovered while refactoring.

### Other
- Bump version to 1.5.6.

## 1.5.5 - 2025-10-14

### Fixed
- Watch-folder notifier: avoid local 'os' shadowing which could raise UnboundLocalError in some environments when formatting announcement lines. This improves robustness when announcing files from deeply nested folders.

### Other
- Bump version to 1.5.5.

## 1.5.4 - 2025-10-14

### Added
- TMDB: TV/Season metadata lookup for watch-folder season batches. When a season of episodes is added, the bot will attempt to fetch TV/show + season metadata and send a season embed (poster, overview, rating, episode count) after the compact season-summary announcement.

### Changed
- Watch Folders / Announcements: multi-episode season batches now produce a compact "Added Season N" summary embed and, when possible, a TV/season metadata embed to give context about the show.

### Other
- Bump version to 1.5.4.

## 1.5.3

### Changed
- Watch Folders: per-file announcements after the initial scan (instead of grouping) so the bot can fetch and present TMDB metadata per file.
- Watch Folders: added a configurable throttle `WATCH_ANNOUNCE_THROTTLE_MS` (default 500ms) to avoid hammering TMDB/Discord during bursts.
- Playlist Autosave: skip saving when VLC is unreachable or when the playlist has no entries to avoid overwriting the saved playlist with an empty file.

### Other
- Bump version to 1.5.3.

## 1.5.2

### Changed
- Scheduler: Now-playing announcements for scheduled movies include the configured announce role mention (if `WATCH_ANNOUNCE_ROLE_ID` is set).

### Other
- Bump version to 1.5.2.

## 1.5.1

### Changed
- UI: Convert playback control responses to Discord embeds for consistency (play/stop/rewind/forward). Embeds include icons and color cues.

### Other
- Bump version to 1.5.1.

## 1.5.0

### Added
- Optional Playlist Autosave: periodically saves the current VLC playlist to a file.
	- Supports XSPF when `PLAYLIST_AUTOSAVE_FILE` ends with `.xspf` (load directly in VLC).
	- Falls back to JSON when the filename uses a different extension.
	- Controlled via `.env`:
		- `PLAYLIST_AUTOSAVE_FILE` (blank to disable)
		- `PLAYLIST_AUTOSAVE_INTERVAL` (seconds; min 10)

### Changed
- Autosave now prints an info log whenever a playlist is saved (file path and format), for easy tracking.
- Startup announcement can be delayed until the initial watch-folder enqueue is finished when `WATCH_ENQUEUE_ON_START=true`.

### Fixed
- Watch Folders: improved hot-reload parsing and normalization (comma or semicolon separators, trims quotes, absolute normpaths).
- Watch Folders: prevent re-enqueueing previously discovered files when the order of `WATCH_FOLDERS` changes by marking files as seen on the first pass even if not enqueued.

### Other
- Bump version to 1.5.0.

## 1.4.1

### Improved
- Watch Folder Service performance: replaced per-file sleep-based stability checks with non-blocking, cross-scan tracking. This removes a 2s sleep per file and greatly speeds up large imports.
- Incremental media size caching: adds sizes of newly enqueued files instead of rescanning the entire library every cycle.
- New config `WATCH_STABLE_AGE` (seconds) controls how long a file must remain unchanged to be considered stable (default 2s).

### Other
- Bump version to 1.4.1.

## 1.4.0

### Added
- Command: `remove_queue` (aliases: `qremove`, `unqueue`) to remove a queued entry either by queue order (e.g., `1`) or by playlist number (e.g., `#10`).
- Watch-folder announcements now include TMDB metadata when exactly one item is added (if TMDB API key is configured).

### Other
- Bump version to 1.4.0 for these additions.

## 1.3.0

### Added
- **10-Minute Pre-Announcement:** The bot now sends a reminder to all announce channels 10 minutes before a scheduled movie starts.
- **Optional Role Mention:** You can set `WATCH_ANNOUNCE_ROLE_ID` in `.env` to mention a specific role in the pre-announcement. If unset or 0, no role is mentioned.

### Fixed
- **Scheduler Robustness:** Added a safeguard to always initialize the pre-announcement tracking set, preventing rare attribute errors.

### Other
- Bump version to 1.3.0 for these features and fixes.
## 1.2.0

### Added
- **Embedded Startup Message:** On startup, the bot now sends an embedded "CtrlVee Bot is Online!" message to all configured announcement channels, showing the version and command prefix.

### Improved
- **Media Duration Handling:** Improved cross-platform extraction of media duration from VLC playlist items, with robust fallback for Windows and missing/invalid data.

### Other
- Bump version to 1.2.0 for these enhancements.
## 1.1.1

### Fixed
- **Cross-Platform Timezone Handling**: The bot now correctly handles the "Asia/Manila" timezone on both Windows and Unix systems. On Windows, it falls back to "Singapore Standard Time" or the system local timezone if needed. This prevents errors when scheduling movies in PH time on Windows.

### Other
- Bump version to 1.1.1 for this fix.
## 1.1.0

### Added
- **Configurable Command Prefix**: You can now set the bot's command prefix using the `DISCORD_COMMAND_PREFIX` variable in your `.env` file. Supports any string, including multi-character prefixes (e.g., `!`, `!!`, `$`).

### Changed
- The command prefix is now shown in the config printout and documented in the README and template.env.

### Migration Notes
- Add `DISCORD_COMMAND_PREFIX=!!` (or your preferred prefix) to your `.env` to change the prefix. If not set, the default is `!`.

### Other
- Bump version to 1.1.0 for this feature.

## 1.0.0

### Added
- **Multiple Announce Channel Support**: Announcements can now be sent to multiple Discord channels. Configure `WATCH_ANNOUNCE_CHANNEL_ID` in `.env` as a comma-separated list of channel IDs.
- **Dynamic Config Loading**: Announcement channel IDs are now always loaded dynamically from `.env` at runtime.
- **Startup Diagnostics**: The bot prints the resolved announce channel IDs as a list on startup for easier debugging.

### Changed
- Refactored config: `WATCH_ANNOUNCE_CHANNEL_ID` is no longer a static class variable, but is accessed via a static method for live reloads.
- Improved logging for channel resolution and announcement delivery.

### Breaking Changes
- The config variable for announce channels must now be set as `WATCH_ANNOUNCE_CHANNEL_ID` (singular, not plural) in `.env`.
- Code and cogs that accessed `Config.WATCH_ANNOUNCE_CHANNEL_ID` must now use `Config.get_announce_channel_ids()`.

### Migration Notes
- Update your `.env` to use `WATCH_ANNOUNCE_CHANNEL_ID=123,456,...` (comma-separated, no spaces).
- Update any custom code to use the new static method for channel IDs.

### Other
- Bump version to 1.0.0 for breaking changes and new features.

## 0.3.0

### Added
- Media library size is now displayed in `!status` and `!list` commands (shows total size of all watched folders).
- Hot reloading of watch folders: add new folders to `.env` and they are picked up live, no restart needed.
- Log progress indicator (N/total) for each file enqueued from watch folders.

### Changed
- Major performance improvement: media size is now cached and updated after each scan, making commands instant even for large libraries.
- Only log new folders and progress, not every .env reload.

## 0.2.0

### Added
- Optional Watch Folders service: poll configured directories and auto-enqueue new media to VLC.
- Config keys: WATCH_FOLDERS, WATCH_SCAN_INTERVAL.

### Changed
- Bump version to 0.2.0.

# Changelog

All notable changes to this project will be documented in this file.

The format is based on Keep a Changelog and this project adheres to Semantic Versioning.