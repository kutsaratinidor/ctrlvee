"""Runnable self-check for the /schedule add form: finding titles, dropdowns, submitting, undo and remove.

Run from the repo root:  python tests/test_schedule_form.py
"""
import asyncio
import os
import sys
import tempfile
import types
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.cogs import schedule_form as sf  # noqa: E402
from src.cogs import scheduler as sc  # noqa: E402

FILES = [
    "Heat (1995).mkv", "Dark Matter (2007).mkv", "Up (2009) 720p.mkv", "Up (2009) 2160p.mkv",
    "Dark Matter (2024) - S01E10.mkv", "Dark Matter (2024) - S01E02.mkv", "Dark.Matter.S02E01.1080p.mkv", "Dark Matter (2024) - S01E02 2160p.mkv",
    "[Grp] Frieren - 02 (1080p).mkv", "[Grp] Frieren - 01 (1080p).mkv",
    "Fargo (2014) - S01E01.mkv", "Fargo (1990) - S01E01.mkv",
] + [f"Long Show S{s:02d}E{e:02d}.mkv" for s in (1, 2) for e in range(1, 21)]


def playlist(files=FILES):
    root = ET.Element("node")
    for n, name in enumerate(files, 1):
        ET.SubElement(root, "leaf", id=str(n), name=name, uri=f"file:///m/{quote(name)}", duration="3600")
    return root


def find(titles, name):
    return next(t for t in titles if t["name"] == name)


def make_cog():
    cog = sc.Scheduler.__new__(sc.Scheduler)
    cog.vlc = mock.Mock()
    cog.vlc.get_playlist.side_effect = playlist
    cog.tmdb = mock.Mock(lookup_media_embed=mock.Mock(return_value=(None, False)))
    cog.scheduled = []
    return cog


def interaction(user=7):
    i = mock.Mock(user=types.SimpleNamespace(id=user), channel_id=9)
    i.response.send_message = mock.AsyncMock()
    i.response.edit_message = mock.AsyncMock()
    i.response.send_modal = mock.AsyncMock()
    i.response.defer = mock.AsyncMock()
    i.followup.send = mock.AsyncMock()
    return i


def choose(form, **values):
    for name, value in values.items():
        field = getattr(form, name)
        if isinstance(field, sf.discord.ui.TextInput):
            field._value = value
        else:
            assert value in [o.value for o in field.options], (name, value)
            field._values = [value]


def check_titles():
    titles = sf.build_titles(playlist().findall(".//leaf"))
    # Year or not, it's one show; the movie of the same name and same-named shows stay apart
    dark = find(titles, "Dark Matter (2024)")
    assert [label for label, _ in dark["items"]] == ["S01E02", "S01E10", "S02E01"]
    assert dark["label"] == "📺 Dark Matter (2024) · 3 episodes" and not find(titles, "Dark Matter (2007)")["series"]
    assert [label for label, _ in find(titles, "Frieren")["items"]] == ["E01", "E02"]
    assert {t["name"] for t in titles if t["name"].startswith("Fargo")} == {"Fargo (1990)", "Fargo (2014)"}
    assert {t["label"] for t in titles if t["name"] == "Up (2009)"} == {"🎬 Up (2009) · #3", "🎬 Up (2009) · #4"}
    assert len({t["id"] for t in titles}) == len(titles) and all(len(t["id"]) <= 100 for t in titles)
    names = lambda typed: [t["name"] for t in sf.search_titles(titles, typed)]
    assert names("dark ma") == ["Dark Matter (2007)", "Dark Matter (2024)"] and names("matter 2024") == ["Dark Matter (2024)"]
    assert names(dark["id"]) == ["Dark Matter (2024)"] and names("nope") == [] and names("id:gone") == []
    assert len(names("")) == len(titles)


def check_form():
    titles, cog = sf.build_titles(playlist().findall(".//leaf")), make_cog()
    for name, fields in (("Heat (1995)", 3), ("Dark Matter (2024)", 5), ("Long Show", 5)):
        data = sf.ScheduleForm(cog, find(titles, name)).to_dict()
        assert len(data["components"]) == fields and len(data["title"]) <= 45
        for label in data["components"]:
            options = label["component"].get("options", [])
            assert len(options) <= 25 and len(label["label"]) <= 45 and sum(o.get("default", False) for o in options) <= 1
    days = sf.day_choices(datetime(2026, 12, 26).date())
    assert days[0] == ("2026-12-26", "Today, Sat Dec 26") and days[1][1] == "Tomorrow, Sun Dec 27" and days[24][0] == "2027-01-19"

    long = find(titles, "Long Show")["items"]
    picked = lambda start, n: [label for label, _ in sf.pick_episodes(long, start, n)]
    assert picked("s02e01", 2) == picked("2x1", 2) == ["S02E01", "S02E02"] and picked("20", 2) == ["S01E20", "S02E01"]
    assert picked("S02E19", 9) == ["S02E19", "S02E20"]
    for bad in ("S03E01", "abc", ""):
        try:
            picked(bad, 1)
        except ValueError as e:
            assert "S01E01 to S02E20" in str(e)
        else:
            raise AssertionError(bad)


async def check_submit():
    titles, cog = sf.build_titles(playlist().findall(".//leaf")), make_cog()
    tomorrow = (datetime.now(sc.PH_TZ) + timedelta(days=1)).date().isoformat()

    form, i = sf.ScheduleForm(cog, find(titles, "Dark Matter (2024)")), interaction()
    choose(form, start="S01E10", count="2", day=tomorrow, hour="20", minute="30")
    await form.on_submit(i)
    entry, = cog.scheduled
    assert entry["dt"].isoformat() == f"{tomorrow}T20:30:00+08:00" and entry["number"] == 5 and entry["duration"] == 7200
    assert entry["title"] == "Dark Matter (2024) S01E10" and entry["episodes"] == ["S01E10", "S02E01"] and len(entry["then"]) == 1
    sent = i.followup.send.call_args.kwargs
    assert "Scheduled" in sent["content"] and "S01E10, S02E01" in sent["embed"].description
    loaded = sc.Scheduler._load_schedule_backup(cog)
    assert loaded[0]["then"] == entry["then"] and loaded[0]["dt"] == entry["dt"]  # survives a restart

    await form.on_submit(i)  # the same again
    assert len(cog.scheduled) == 1 and "already scheduled" in i.followup.send.call_args.kwargs["content"]

    other = interaction(user=8)
    await sent["view"].undo.callback(other)
    assert len(cog.scheduled) == 1 and "Only the person" in other.response.send_message.call_args.args[0]
    await sent["view"].undo.callback(i)
    assert cog.scheduled == [] and "removed" in i.response.edit_message.call_args.kwargs["content"]

    # A time that passed, or an unknown episode: nothing saved, and the form comes back filled in
    form, i = sf.ScheduleForm(cog, find(titles, "Long Show")), interaction()
    choose(form, start="S09E01", count="3", day=tomorrow, hour="20", minute="0")
    await form.on_submit(i)
    assert cog.scheduled == [] and "S09E01" in i.response.send_message.call_args.args[0]
    await i.response.send_message.call_args.kwargs["view"].retry.callback(i)
    again = i.response.send_modal.call_args.args[0]
    assert again.start.default == "S09E01" and [o.value for o in again.hour.options if o.default] == ["20"]
    form = sf.ScheduleForm(cog, find(titles, "Heat (1995)"))
    choose(form, day=form.day.options[0].value, hour="0", minute="0")
    await form.on_submit(i)
    assert cog.scheduled == [] and "already passed" in i.response.send_message.call_args.args[0]

    # Remove two of three from the dropdown
    now = datetime.now(sc.PH_TZ)
    cog.scheduled = [{"number": n, "title": f"T{n}", "dt": now + timedelta(hours=n)} for n in (3, 1, 2)]
    view = sf.RemoveView(cog)
    assert [o.label for o in view.pick.options] == ["T1", "T2", "T3"]
    view.pick._values = ["0", "2"]
    await view._remove(i)
    assert [s["title"] for s in cog.scheduled] == ["T2"]

    # Titles are cached, and a VLC that's down isn't
    cog.vlc.get_playlist.reset_mock()
    assert await sf.playlist_titles(cog) is await sf.playlist_titles(cog) and cog.vlc.get_playlist.call_count == 1
    cog = make_cog()
    cog.vlc.get_playlist.side_effect = lambda: None
    assert await sf.playlist_titles(cog) is None and not hasattr(cog, "_titles_cache")


async def check_clashes():
    titles, cog = sf.build_titles(playlist().findall(".//leaf")), make_cog()
    day = (datetime.now(sc.PH_TZ) + timedelta(days=2)).replace(hour=20, minute=0, second=0, microsecond=0)
    heat, dark, long = (find(titles, n) for n in ("Heat (1995)", "Dark Matter (2007)", "Long Show"))
    chosen = {"day": day.date().isoformat(), "hour": "20", "minute": "0"}

    async def add(title, minutes, items=None, **kw):
        return await sf.add_schedule(cog, title, items or title["items"], day + timedelta(minutes=minutes), 7, 9, **kw)
    buttons = lambda m: [b.label for b in m["view"].children] if "view" in m else []

    assert buttons(await add(heat, 0)) == ["Undo"]  # 8 to 9 PM, every file is an hour
    # Another title at the same time is refused, even with "anyway"
    for kw in ({}, {"anyway": True}):
        m = await add(dark, 0, chosen=chosen, **kw)
        assert "Heat" in m["content"] and "already scheduled" in m["content"] and buttons(m) == ["Change it"], m
    # Overlaps from either side, or the same movie again, are asked about; back to back is fine
    for title, minutes, items in ((dark, 30, None), (dark, -30, None), (heat, 5, None), (long, -120, long["items"][:3])):
        m = await add(title, minutes, items, chosen=chosen)
        assert "Not scheduled yet" in m["content"] and "Heat" in m["content"] and buttons(m) == ["Change it", "Schedule anyway"], m
    assert buttons(await add(dark, 30)) == ["Schedule anyway"] and len(cog.scheduled) == 1
    assert buttons(await add(dark, 60)) == buttons(await add(long, -120, long["items"][:2])) == ["Undo"]
    assert len(cog.scheduled) == 3

    # Only whoever is scheduling gets to choose
    cog.scheduled = cog.scheduled[:1]
    view, i, other = (await add(dark, 30, chosen=chosen))["view"], interaction(), interaction(user=8)
    assert await view.interaction_check(i) and not await view.interaction_check(other)
    await view.change.callback(i)
    assert [o.value for o in i.response.send_modal.call_args.args[0].hour.options if o.default] == ["20"]
    i.edit_original_response = mock.AsyncMock()
    await view.force.callback(i)
    assert len(cog.scheduled) == 2 and "Scheduled" in i.edit_original_response.call_args.kwargs["content"]

    # A runtime VLC doesn't know is read from the file; if that fails too, the reply says it might overlap
    cog.scheduled = [{"number": 1, "title": "Heat", "uri": "file:///m/x.mkv", "dt": day, "duration": "Loading..."}]
    with mock.patch.object(sc.MediaUtils, "probe_duration", return_value=None):
        m = await add(dark, 30)
        assert "might overlap **Heat**" in m["content"] and len(cog.scheduled) == 2
    cog.scheduled = cog.scheduled[:1]
    with mock.patch.object(sc.MediaUtils, "probe_duration", return_value=7200):
        assert "Not scheduled yet" in (await add(dark, 90))["content"] and cog.scheduled[0]["duration"] == 7200

    # !schedule has the same checks
    ctx = mock.MagicMock(author=types.SimpleNamespace(id=7), channel=types.SimpleNamespace(id=9))
    ctx.send = mock.AsyncMock()
    say = lambda: ctx.send.call_args.kwargs.get("content") or ctx.send.call_args.args[0]
    command, date = sc.Scheduler.schedule_movie.callback, day.date().isoformat()
    for number, when, reply in ((2, "20:00", "already scheduled"), (2, "21:00", "Not scheduled yet"), (999, "23:00", "out of bounds"),
                                (2, "25:00", "Invalid date"), (2, "23:00", "✅")):
        await command(cog, ctx, number, date, when)
        assert reply in say(), (when, say())
    assert len(cog.scheduled) == 2 and cog.scheduled[1]["number"] == 2


if __name__ == "__main__":
    check_titles()

    async def run():
        check_form()
        await check_submit()
        await check_clashes()
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sc, "SCHEDULE_BACKUP_FILE", os.path.join(tmp, "s.json")):
        asyncio.run(run())
    print("schedule form: all checks passed")
