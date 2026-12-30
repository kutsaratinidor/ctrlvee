import sys
import os
import asyncio
import functools
import logging
import threading
import re
import json
import time
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import unquote
from src.config import Config
from discord.ext import commands
import discord
from discord import app_commands

# Get logger for this module
logger = logging.getLogger(__name__)

# Reduce noisy discord voice_state logs (optional)
try:
    vs_logger = logging.getLogger('discord.voice_state')
    level_name = getattr(Config, 'DISCORD_VOICE_LOG_LEVEL', 'CRITICAL')
    level = getattr(logging, level_name.upper(), logging.CRITICAL)
    vs_logger.setLevel(level)
    # Prevent double logging through root handlers
    vs_logger.propagate = False
    # Replace handlers with a NullHandler to silence library prints in some versions
    try:
        from logging import NullHandler
        vs_logger.handlers = [NullHandler()]
    except Exception:
        vs_logger.handlers = []

    # Also tune discord.gateway which can emit ratelimit/reconnect noise
    gw_logger = logging.getLogger('discord.gateway')
    gw_logger.setLevel(getattr(logging, getattr(Config, 'DISCORD_GATEWAY_LOG_LEVEL', 'WARNING').upper(), logging.WARNING))
    gw_logger.propagate = False
    try:
        from logging import NullHandler
        gw_logger.handlers = [NullHandler()]
    except Exception:
        gw_logger.handlers = []
except Exception:
    pass

# Validate configuration
config_errors = Config.validate()
if config_errors:
    logger.error("Configuration Errors:")
    for error in config_errors:
        logger.error(f"- {error}")
    logger.error("Please fix these errors in your .env file and try again.")
    sys.exit(1)

# Log current configuration
Config.print_config()

# Bot setup
intents = discord.Intents.default()
intents.message_content = bool(getattr(Config, 'ENABLE_PREFIX_COMMANDS', True))
intents.voice_states = True  # Needed for voice events
intents.guilds = True        # Needed for channel resolution
command_prefix = Config.DISCORD_COMMAND_PREFIX if getattr(Config, 'ENABLE_PREFIX_COMMANDS', True) else commands.when_mentioned
bot = commands.Bot(command_prefix=command_prefix, intents=intents)
_STARTED = time.monotonic()  # for the uptime in /system status
_status_runner = None  # the status page's web server, while it runs
_now_playing_tmdb = [None, {}]  # (file uri, TMDB details) of the last file the status page looked up

# Initialize services
from src.services.vlc_controller import VLCController
from src.services.tmdb_service import TMDBService
from src.services.watch_folder_service import WatchFolderService
from src.utils import sticky_tracks
from src.utils.media_utils import MediaUtils
from src.utils.self_update import pull_update
from src.utils.system_status import format_duration, host_lines, host_stats
from src.services import status_server

_recent_errors = status_server.RecentErrors()  # last warnings and errors, for the status page
logging.getLogger().addHandler(_recent_errors)
from src.services.radarr_service import RadarrService
from src.services.overseerr_service import OverseerrService, STATUS_LABELS, REQUEST_STATUS_DECLINED, REQUEST_STATUS_FAILED
from src.services.movie_request_tracker import MovieRequestTracker
from src.services.stats_service import StatsService
from src.services.genre_service import GenreService

vlc = VLCController(bot=bot)
tmdb_service = TMDBService()
watch_service = WatchFolderService(vlc)
overseerr_service = OverseerrService()
stats_service = StatsService(excluded=Config.STATS_EXCLUDED_USER_IDS)
movie_request_tracker = MovieRequestTracker(overseerr_service)
_radarr_services = []
try:
    # Build Radarr service instances from config (multi or single)
    instances = Config.get_radarr_instances()
    for inst in instances:
        svc = RadarrService(host=inst['host'], port=inst['port'], api_key=inst['api_key'], use_ssl=inst['use_ssl'])
        _radarr_services.append({
            'name': inst['name'],
            'display': inst['display_name'],
            'service': svc,
        })
    if _radarr_services:
        logger.info(f"Configured Radarr instances: {[i['display'] for i in _radarr_services]}")
    else:
        logger.info("No Radarr instances configured")
except Exception as e:
    logger.warning(f"Failed to initialize Radarr services: {e}")
genre_service = GenreService([i['service'] for i in _radarr_services], tmdb_service)
_startup_announced = False

# Shared voice reconnect debounce
_voice_debounce_until = 0.0
_initial_voice_settle_until = 0.0

def _is_connected_to_channel(guild: discord.Guild, channel_id: int) -> bool:
    try:
        existing = discord.utils.get(bot.voice_clients, guild=guild)
        return bool(existing and existing.is_connected() and getattr(existing, 'channel', None) and existing.channel.id == channel_id)
    except Exception:
        return False

def _format_bytes(n: int) -> str:
    try:
        units = ["B", "KB", "MB", "GB", "TB"]
        size = float(max(0, int(n)))
        for u in units:
            if size < 1024 or u == units[-1]:
                return f"{size:.2f}{u}"
            size /= 1024
    except Exception:
        return "-"


def _format_allowed_roles_for_display(guild=None) -> str:
    """Format ALLOWED_ROLES for logs/help/denial text.

    Resolves role IDs to their role names in the given guild (falling back to
    the raw ID when the role isn't present there) and keeps configured role
    names as-is. Duplicate names — e.g. the same role listed once by name and
    once by ID — collapse to a single entry.
    """
    parts = []
    seen = set()
    for role in Config.ALLOWED_ROLES:
        display = role if isinstance(role, str) else None
        if isinstance(role, int) and guild is not None:
            resolved = guild.get_role(role)
            if resolved is not None:
                display = resolved.name
        if display is None:
            display = f"ID:{role}"  # unresolved role ID
        key = display.lower()
        if key in seen:
            continue
        seen.add(key)
        parts.append(display)
    return ", ".join(parts)
    
def _get_slash_allowed_channel_ids() -> tuple[list[int], str]:
    """Return allowed channel IDs for slash commands and their policy source.

    Policy:
    1. If COMMAND_CHANNEL_ID lists channels, only those are allowed.
    2. Otherwise, allow only channels in WATCH_ANNOUNCE_CHANNEL_ID.
    """
    if Config.COMMAND_CHANNEL_IDS:
        return list(Config.COMMAND_CHANNEL_IDS), "command"

    announce_ids = [cid for cid in Config.get_announce_channel_ids() if int(cid) > 0]
    return announce_ids, "announce"


def _filter_allowed_channel_ids_for_guild(allowed_ids: list[int], guild: discord.Guild) -> list[int]:
    """Return only allowed channel IDs that belong to the provided guild."""
    in_guild: list[int] = []
    for cid in allowed_ids:
        ch = guild.get_channel(cid)
        if ch is None:
            ch = bot.get_channel(cid)
        if ch is None:
            continue
        if getattr(ch, 'guild', None) and ch.guild.id == guild.id:
            in_guild.append(cid)
    return in_guild


async def _enforce_slash_channel_policy(interaction: discord.Interaction) -> bool:
    """Enforce configured slash-command channel policy for guild interactions."""
    # This policy is intended for server channels only.
    if interaction.guild is None:
        return True

    # /request commands enforce their own channel restriction against
    # Config.REQUEST_CHANNEL_ID via _check_request_channel_for_interaction —
    # skip the global gate entirely for this group so a dedicated request
    # channel doesn't have to also be COMMAND_CHANNEL_ID.
    command = interaction.command
    if command is not None and getattr(command, 'root_parent', None) is request_group:
        return True

    allowed_ids, source = _get_slash_allowed_channel_ids()
    if not allowed_ids:
        msg = (
            "Slash commands are currently restricted by configuration, but no allowed channels are set. "
            "Set `COMMAND_CHANNEL_ID` or configure `WATCH_ANNOUNCE_CHANNEL_ID`."
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            logger.debug("Failed to send slash channel policy warning", exc_info=True)
        return False

    allowed_ids_guild = _filter_allowed_channel_ids_for_guild(allowed_ids, interaction.guild)
    if not allowed_ids_guild:
        msg = (
            "Slash commands are restricted, but no allowed command channels are configured for this server. "
            "Ask the bot owner to configure a channel in this guild."
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            logger.debug("Failed to send slash channel policy warning", exc_info=True)
        logger.info(
            "Slash channel policy deny (no in-guild channels): guild=%s source=%s configured=%s user=%s",
            getattr(interaction.guild, 'id', None),
            source,
            allowed_ids,
            getattr(interaction.user, 'id', None),
        )
        return False

    current_channel_id = int(interaction.channel_id or 0)
    if current_channel_id in allowed_ids_guild:
        logger.debug(
            "Slash channel policy allow: guild=%s channel=%s source=%s allowed=%s",
            getattr(interaction.guild, 'id', None),
            current_channel_id,
            source,
            allowed_ids_guild,
        )
        return True

    if source == "command" and len(allowed_ids_guild) == 1:
        msg = (
            f"Slash commands are restricted to <#{allowed_ids_guild[0]}>. "
            "Please run this command there."
        )
    else:
        allowed_mentions = ", ".join(f"<#{cid}>" for cid in allowed_ids_guild)
        msg = (
            f"Slash commands are restricted to these channels: {allowed_mentions}. "
            "Please run this command there."
        )

    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        logger.debug("Failed to send slash channel policy warning", exc_info=True)
    logger.info(
        "Slash channel policy deny: guild=%s channel=%s source=%s allowed=%s user=%s",
        getattr(interaction.guild, 'id', None),
        current_channel_id,
        source,
        allowed_ids_guild,
        getattr(interaction.user, 'id', None),
    )
    return False

# Global CommandTree check for all slash commands.
async def global_slash_channel_policy_check(interaction: discord.Interaction) -> bool:
    if interaction.type is discord.InteractionType.application_command and interaction.command is not None:
        logger.info(
            f"Command /{interaction.command.qualified_name}: user={interaction.user} ({interaction.user.id}) "
            f"channel={interaction.channel_id}"
        )
    return await _enforce_slash_channel_policy(interaction)


# Some discord.py versions do not expose CommandTree.check decorator.
# Assigning interaction_check directly keeps this compatible.
bot.tree.interaction_check = global_slash_channel_policy_check


def _log_slash_channel_policy() -> None:
    """Log effective slash channel policy at startup for easier troubleshooting."""
    announce_ids = [cid for cid in Config.get_announce_channel_ids() if int(cid) > 0]

    if Config.COMMAND_CHANNEL_IDS:
        logger.info("Slash channel policy: restricted to COMMAND_CHANNEL_ID=%s", Config.COMMAND_CHANNEL_IDS)
        return

    if announce_ids:
        logger.info("Slash channel policy: restricted to WATCH_ANNOUNCE_CHANNEL_ID=%s", announce_ids)
        return

    logger.warning(
        "Slash channel policy: no allowed channels configured. "
        "Guild slash commands will be blocked until COMMAND_CHANNEL_ID or WATCH_ANNOUNCE_CHANNEL_ID is set."
    )


def _build_privacy_embed() -> discord.Embed:
    """Build a user-facing privacy statement embed.

    This is intended to satisfy Discord transparency requirements around
    privileged intents (especially Message Content Intent) at larger scale.
    """
    prefix = Config.DISCORD_COMMAND_PREFIX
    description = (
        "CtrlVee uses Discord data only to run media-control features in your server. "
        "It does not sell user data."
    )
    embed = discord.Embed(
        title="CtrlVee Privacy Statement",
        description=description,
        color=discord.Color.blurple(),
    )

    embed.add_field(
        name="What data is processed",
        value=(
            "• Message content (for command parsing only, via Message Content Intent)\n"
            "• Basic Discord metadata needed to execute commands (user ID, guild ID, channel ID, role checks)\n"
            "• Voice state and channel info if voice auto-join/reconnect features are enabled"
        ),
        inline=False,
    )
    embed.add_field(
        name="What data may be stored",
        value=(
            "• Queue backup and schedule backup files (local bot storage)\n"
            "• Movie request records (requester user ID/username, kept indefinitely to notify on availability)\n"
            "• Optional playlist autosave output files\n"
            "• Operational logs for troubleshooting"
        ),
        inline=False,
    )
    embed.add_field(
        name="What data is NOT used for",
        value=(
            "• No selling of personal data\n"
            "• No ad targeting\n"
            "• No use beyond bot functionality and maintenance"
        ),
        inline=False,
    )

    privacy_url = getattr(Config, 'PRIVACY_POLICY_URL', '').strip()
    contact = getattr(Config, 'PRIVACY_CONTACT', '').strip()
    if privacy_url:
        embed.add_field(name="Full policy", value=f"<{privacy_url}>", inline=False)
    if contact:
        embed.add_field(name="Privacy contact", value=contact, inline=False)

    embed.set_footer(text=f"Use {prefix}privacy anytime to view this statement")
    return embed


def _warn_voice_room_rules_on_startup() -> None:
    """Say so when the voice room rules can't do their job, since the effect is otherwise silent."""
    if not getattr(Config, 'ENABLE_VOICE_ROOM_RULES', True):
        return
    channel_id = int(getattr(Config, 'VOICE_JOIN_CHANNEL_ID', 0) or 0)
    if channel_id <= 0:
        logger.warning("Voice room rules are on but VOICE_JOIN_CHANNEL_ID is not set, so anyone with an allowed role can control playback from anywhere.")
    elif not isinstance(bot.get_channel(channel_id), discord.VoiceChannel):
        logger.warning(f"VOICE_JOIN_CHANNEL_ID={channel_id} is not a voice channel the bot can see, so playback commands will be refused until this is fixed.")


def _warn_unknown_allowed_roles_on_startup() -> None:
    """Log startup warnings when configured ALLOWED_ROLES do not match guild roles."""
    try:
        configured_names = [r.strip() for r in Config.ALLOWED_ROLES if isinstance(r, str) and r.strip()]
        configured_ids = [r for r in Config.ALLOWED_ROLES if isinstance(r, int)]
        if not configured_names and not configured_ids:
            return

        total_guilds = len(bot.guilds)
        guilds_with_issues = 0
        total_missing_names = 0
        total_case_mismatches = 0
        total_missing_ids = 0

        for guild in bot.guilds:
            exact_names = {role.name for role in guild.roles}
            lowercase_names = {role.name.lower() for role in guild.roles}

            unknown_names = []
            case_mismatch_names = []
            for wanted in configured_names:
                if wanted in exact_names:
                    continue
                if wanted.lower() in lowercase_names:
                    case_mismatch_names.append(wanted)
                else:
                    unknown_names.append(wanted)

            missing_ids = [rid for rid in configured_ids if guild.get_role(rid) is None]

            has_issue = bool(unknown_names or case_mismatch_names or missing_ids)
            if has_issue:
                guilds_with_issues += 1
                total_missing_names += len(unknown_names)
                total_case_mismatches += len(case_mismatch_names)
                total_missing_ids += len(missing_ids)

            if unknown_names:
                formatted = ", ".join(f"'{name}'" for name in unknown_names)
                logger.warning(
                    "ALLOWED_ROLES names not found in guild '%s' (%s): %s",
                    guild.name,
                    guild.id,
                    formatted,
                )

            if case_mismatch_names:
                formatted = ", ".join(f"'{name}'" for name in case_mismatch_names)
                logger.warning(
                    "ALLOWED_ROLES name case mismatch in guild '%s' (%s): %s",
                    guild.name,
                    guild.id,
                    formatted,
                )

            if missing_ids:
                formatted = ", ".join(str(rid) for rid in missing_ids)
                logger.warning(
                    "ALLOWED_ROLES IDs not found in guild '%s' (%s): %s",
                    guild.name,
                    guild.id,
                    formatted,
                )

        logger.info(
            "ALLOWED_ROLES startup check: guilds=%s, guilds_with_issues=%s, missing_names=%s, case_mismatches=%s, missing_ids=%s",
            total_guilds,
            guilds_with_issues,
            total_missing_names,
            total_case_mismatches,
            total_missing_ids,
        )
    except Exception as e:
        logger.debug(f"Skipping ALLOWED_ROLES startup validation due to error: {e}")

# Optional: background playlist autosave
_autosave_thread = None
_autosave_stop = threading.Event()

# Import cogs
from src.cogs.playback import PlaybackCommands
from src.cogs.playlist import PlaylistCommands, PlaylistView, SearchResultsView
from src.cogs.scheduler import Scheduler, PH_TZ, embed_info
from src.cogs.schedule_form import RemoveView, ScheduleForm, playlist_titles, search_titles
from src.cogs.watch import WatchCommands, _write_env_watch_folders, build_watch_remove_picker
from src.cogs.stats import (
    PERIOD_CHOICES, PERIOD_ERROR, StatsCommands, build_history_message, build_server_wrapped_message,
    build_stats_message, build_watched_message, build_wrapped_message, parse_period, view_info,
)
from src.version import __version__
from changelog_helper import parse_changelog, whats_new
from src.config import get_watch_folders_from_env

# -------- Voice connection management --------
# Reconnect guard variables (configurable)
_last_voice_disconnect_ts = 0.0
_reconnect_attempts = 0
_MAX_RECONNECTS = int(getattr(Config, 'VOICE_MAX_RECONNECTS', 3))
_RECONNECT_WINDOW = int(getattr(Config, 'VOICE_RECONNECT_WINDOW', 60))  # seconds
_RECONNECT_COOLDOWN = int(getattr(Config, 'VOICE_RECONNECT_COOLDOWN', 30))  # seconds

# Voice connect constants (configurable)
_VOICE_CONNECT_TIMEOUT = float(getattr(Config, 'VOICE_CONNECT_TIMEOUT', 20.0))
_VOICE_CONNECT_RETRY_DELAY = float(getattr(Config, 'VOICE_CONNECT_RETRY_DELAY', 2.0))
_VOICE_ERROR_RETRY_DELAY = float(getattr(Config, 'VOICE_ERROR_RETRY_DELAY', 5.0))

# Known Discord voice error codes
_VOICE_ERROR_CODES = {
    4006: "Session invalidated - server may be having issues",
    4009: "Session timed out",
    4014: "Disconnected due to channel being deleted or moved",
    4015: "Server missed last heartbeat",
}

# Serialize voice join attempts to avoid overlapping connects
_voice_join_lock = asyncio.Lock()
__last_connect_attempt_ts = 0.0

# Background voice tasks; on_ready can fire again after a gateway reconnect,
# so these are kept to avoid spawning duplicates.
_voice_guard_task = None
_voice_retry_task = None

async def _retry_initial_voice_join():
    """Keep retrying the startup voice join, up to VOICE_MAX_RECONNECTS times.

    on_voice_state_update only fires when the bot's voice state actually
    changes (e.g. connected -> disconnected); if join_voice_channel() exhausts
    its attempts without ever establishing a connection, there's no prior
    connected state to transition away from, so that event never fires. With
    ENABLE_VOICE_GUARD off (the default), nothing would otherwise ever retry.
    This loop's only job is to get the bot into voice at least once — ongoing
    health monitoring after that remains ENABLE_VOICE_GUARD's opt-in job.

    Bounded (rather than retrying forever) so a persistent underlying issue
    doesn't repeatedly flash join attempts in the channel indefinitely.
    """
    for attempt in range(_MAX_RECONNECTS):
        if bot.is_closed() or not getattr(Config, 'ENABLE_VOICE_JOIN', False):
            return
        ch = await _resolve_voice_channel()
        if ch and _is_connected_to_channel(ch.guild, ch.id):
            return
        try:
            if await join_voice_channel():
                return
        except Exception as e:
            logger.debug(f"Initial voice join retry failed: {e}")
        await asyncio.sleep(_VOICE_ERROR_RETRY_DELAY)
    logger.warning(
        f"Giving up on initial voice join after {_MAX_RECONNECTS} attempts. "
        "Restart the bot once the underlying connectivity issue is resolved."
    )


async def _voice_connection_guard():
    """Monitor voice connection and gracefully reconnect on common disconnects.

    Uses backoff and windowed limits defined by VOICE_* config. Avoids log spam by
    throttling reconnect attempts and respecting a cooldown after repeated failures.
    """
    try:
        await bot.wait_until_ready()
    except Exception:
        return

    global _last_voice_disconnect_ts, _reconnect_attempts, _voice_debounce_until
    while not bot.is_closed():
        try:
            if not getattr(Config, 'ENABLE_VOICE_JOIN', False):
                await asyncio.sleep(5)
                continue

            # Determine target channel
            ch = await _resolve_voice_channel()
            if not ch:
                await asyncio.sleep(5)
                continue

            # Debounce guard if recent attempts occurred
            now_t = time.time()
            # Skip guard during initial settle window and active debounce
            if now_t < _initial_voice_settle_until or now_t < _voice_debounce_until:
                await asyncio.sleep(1)
                continue

            is_ok = _is_connected_to_channel(ch.guild, ch.id)

            # If connected, reset counters and sleep
            if is_ok:
                _reconnect_attempts = 0
                await asyncio.sleep(5)
                continue

            # If recently disconnected a lot, observe cooldown
            now = time.time()
            if _reconnect_attempts >= _MAX_RECONNECTS and (now - _last_voice_disconnect_ts) < _RECONNECT_COOLDOWN:
                await asyncio.sleep(3)
                continue

            # Window reset
            if (now - _last_voice_disconnect_ts) > _RECONNECT_WINDOW:
                _reconnect_attempts = 0

            # Attempt reconnect using existing join logic
            try:
                joined = await join_voice_channel()
                # Post-verify after short delay; if healthy, set debounce window
                await asyncio.sleep(1.0)
                if joined and _is_connected_to_channel(ch.guild, ch.id):
                    _reconnect_attempts = 0
                    _voice_debounce_until = time.time() + max(5.0, float(getattr(Config, 'VOICE_DEBOUNCE_SECONDS', 5.0)))
                else:
                    _reconnect_attempts += 1
                    _last_voice_disconnect_ts = now
            except Exception as e:
                _reconnect_attempts += 1
                _last_voice_disconnect_ts = now
                logger.debug(f"Voice guard reconnect attempt failed: {e}")
            # Small delay before next guard check
            await asyncio.sleep(_VOICE_ERROR_RETRY_DELAY)
        except Exception as e:
            logger.debug(f"Voice guard loop error: {e}")
            await asyncio.sleep(5)

async def _resolve_voice_channel() -> discord.VoiceChannel | None:
    """Resolve and validate the configured voice channel."""
    try:
        if not getattr(Config, 'ENABLE_VOICE_JOIN', False):
            return None
        channel_id = getattr(Config, 'VOICE_JOIN_CHANNEL_ID', 0)
        if not isinstance(channel_id, int) or channel_id <= 0:
            logger.warning("Voice join enabled but VOICE_JOIN_CHANNEL_ID is not configured or invalid")
            return None

        ch = bot.get_channel(channel_id)
        if not ch:
            try:
                ch = await bot.fetch_channel(channel_id)
            except Exception as e:
                logger.warning(f"Failed to fetch voice channel {channel_id}: {e}")
                return None
        if not isinstance(ch, discord.VoiceChannel):
            logger.warning(f"Configured channel {channel_id} is not a voice channel")
            return None

        # Permission check
        perms = ch.permissions_for(ch.guild.me)
        if not perms.connect:
            logger.warning(f"Missing CONNECT permission in voice channel '{ch.name}'")
            return None
        if not perms.speak:
            logger.info(f"No SPEAK permission in '{ch.name}' (ok if presence-only)")

        return ch
    except Exception as e:
        logger.warning(f"Error resolving voice channel: {e}")
        return None

async def join_voice_channel() -> bool:
    """Join the configured voice channel with retries and verification."""
    if not getattr(Config, 'ENABLE_VOICE_JOIN', False) or not getattr(Config, 'VOICE_AUTO_JOIN_ON_START', True):
        logger.info("Voice auto-join is disabled by configuration")
        return False

    async with _voice_join_lock:
        # Debounce overlapping attempts between guard and initial join
        global __last_connect_attempt_ts, _initial_voice_settle_until, _voice_debounce_until
        try:
            if (time.time() - __last_connect_attempt_ts) < (_VOICE_CONNECT_RETRY_DELAY * 0.8):
                await asyncio.sleep(_VOICE_CONNECT_RETRY_DELAY)
        except Exception:
            pass
        __last_connect_attempt_ts = time.time()
        ch = await _resolve_voice_channel()
        if not ch:
            return False

        guild = ch.guild

        # If already connected correctly, do nothing
        if _is_connected_to_channel(guild, ch.id):
            logger.info(f"Already connected to voice channel: {ch.name}")
            return True

        # If connected to a different channel in the same guild, try moving first
        existing = discord.utils.get(bot.voice_clients, guild=guild)
        if existing and existing.is_connected() and getattr(existing, 'channel', None) and existing.channel.id != ch.id:
            try:
                logger.info(f"Moving voice client from '{existing.channel.name}' to '{ch.name}'")
                await existing.move_to(ch)
                await asyncio.sleep(1)
                if existing.channel and existing.channel.id == ch.id:
                    logger.info("Voice client moved to configured channel successfully")
                    _initial_voice_settle_until = time.time() + max(20.0, float(getattr(Config, 'VOICE_INITIAL_SETTLE_SECONDS', 20.0)))
                    _voice_debounce_until = time.time() + max(5.0, float(getattr(Config, 'VOICE_DEBOUNCE_SECONDS', 5.0)))
                    return True
            except Exception as e:
                logger.warning(f"Failed to move voice client; will reconnect: {e}")

        # Clean up any stale client in the same guild
        if existing:
            try:
                await existing.disconnect(force=True)
                await asyncio.sleep(1)
            except Exception:
                pass

        retries = max(0, int(getattr(Config, 'VOICE_INITIAL_RETRIES', 2)))
        for attempt in range(retries + 1):
            # Abort further attempts if we detect a good connection
            if _is_connected_to_channel(guild, ch.id):
                logger.info("Detected active connection to target channel; stopping retries")
                return True

            if attempt > 0:
                logger.info(f"Waiting {_VOICE_CONNECT_RETRY_DELAY}s before retry...")
                await asyncio.sleep(_VOICE_CONNECT_RETRY_DELAY)

            logger.info(f"Attempting to connect to voice channel: {ch.name} ({ch.id}) [attempt {attempt+1}/{retries+1}]")
            try:
                # Sanity: ensure channel still exists
                try:
                    await guild.fetch_channel(ch.id)
                except Exception as e:
                    logger.warning(f"Channel verification failed before connect: {e}")
                    continue

                await ch.connect(timeout=_VOICE_CONNECT_TIMEOUT, self_mute=True, self_deaf=True)
                # Post-verify after short delay to avoid transient false negatives
                await asyncio.sleep(0.8)
                verify = discord.utils.get(bot.voice_clients, guild=guild)
                if _is_connected_to_channel(guild, ch.id):
                    logger.info(f"Successfully joined voice channel: {ch.name}")
                    # Longer initial settle period to avoid library auto-reconnect noise
                    _initial_voice_settle_until = time.time() + max(20.0, float(getattr(Config, 'VOICE_INITIAL_SETTLE_SECONDS', 20.0)))
                    _voice_debounce_until = time.time() + max(5.0, float(getattr(Config, 'VOICE_DEBOUNCE_SECONDS', 5.0)))
                    return True
                if verify and verify.is_connected() and getattr(verify, 'channel', None) and verify.channel.id != ch.id:
                    try:
                        logger.info(f"Connected to {verify.channel.name}; moving to '{ch.name}'")
                        await verify.move_to(ch)
                        await asyncio.sleep(0.8)
                        if verify.channel and verify.channel.id == ch.id:
                            logger.info("Voice client moved to configured channel successfully")
                            _initial_voice_settle_until = time.time() + max(20.0, float(getattr(Config, 'VOICE_INITIAL_SETTLE_SECONDS', 20.0)))
                            _voice_debounce_until = time.time() + max(5.0, float(getattr(Config, 'VOICE_DEBOUNCE_SECONDS', 5.0)))
                            return True
                    except Exception as e:
                        logger.debug(f"Move after connect failed: {e}")
                # If we reached here, treat as unclear and retry without spamming warnings
                logger.debug("Voice connection unclear; will retry")
            except discord.ClientException as ce:
                if "already connected to a voice channel" in str(ce).lower():
                    existing = discord.utils.get(bot.voice_clients, guild=guild)
                    if existing and existing.is_connected():
                        logger.info("Detected existing active voice connection; keeping it")
                        _initial_voice_settle_until = time.time() + max(20.0, float(getattr(Config, 'VOICE_INITIAL_SETTLE_SECONDS', 20.0)))
                        _voice_debounce_until = time.time() + max(5.0, float(getattr(Config, 'VOICE_DEBOUNCE_SECONDS', 5.0)))
                        return True
                    logger.info("Detected stale voice connection; cleaning up and retrying")
                    try:
                        if existing:
                            await existing.disconnect(force=True)
                    except Exception:
                        pass
                    continue
                logger.warning(f"Voice client error: {ce}")
            except discord.ConnectionClosed as cc:
                code = getattr(cc, 'code', None)
                msg = _VOICE_ERROR_CODES.get(code, 'Unknown error')
                logger.warning(f"Voice WebSocket closed with code {code} ({msg})")
                # 4006 (session invalid) and 4009 (timeout) are recoverable with delay
                if code in (4006, 4009):
                    await asyncio.sleep(_VOICE_ERROR_RETRY_DELAY)
                    continue
            except Exception as e:
                logger.warning(f"Voice connect attempt failed: {type(e).__name__}: {e}")
                # Backoff before next retry
                await asyncio.sleep(_VOICE_ERROR_RETRY_DELAY)

        logger.warning("Voice connection attempts exhausted; will rely on reconnection handler")
        return False


def _format_synced_top_level_commands(commands_list) -> str:
    """Return a stable comma-separated list of top-level slash command names."""
    try:
        names = sorted({c.name for c in commands_list if getattr(c, 'name', None)})
        return ", ".join(names) if names else "(none)"
    except Exception:
        return "(unknown)"


async def _sync_app_commands_now() -> tuple[list | None, list | None]:
    """Sync slash commands and return (global_synced_or_none, guild_synced_or_none)."""
    guild_id = int(getattr(Config, 'SLASH_COMMAND_GUILD_ID', 0) or 0)
    global_sync_enabled = bool(getattr(Config, 'SYNC_GLOBAL_COMMANDS', False))

    if guild_id > 0 and global_sync_enabled:
        logger.warning(
            "Both SLASH_COMMAND_GUILD_ID and SYNC_GLOBAL_COMMANDS are enabled; "
            "Discord may show duplicate slash entries in that guild (guild + global)."
        )

    if guild_id > 0:
        dev_guild = discord.Object(id=guild_id)
        bot.tree.copy_global_to(guild=dev_guild)
        synced_guild = await bot.tree.sync(guild=dev_guild)
        synced_global = None
        if global_sync_enabled:
            synced_global = await bot.tree.sync()
        return synced_global, synced_guild

    synced_global = await bot.tree.sync()
    return synced_global, None


def _register_app_command_groups() -> None:
    """Register top-level slash command groups on the command tree."""
    groups = [
        system_group,
        playback_group,
        playlist_group,
        queue_group,
        subtitles_group,
        audio_group,
        schedule_group,
        watch_group,
        admin_group,
        request_group,
        root_help,
        root_stats,
        root_history,
        root_watched,
        root_wrapped,
        root_server_wrapped,
    ]
    for group in groups:
        try:
            bot.tree.add_command(group)
        except app_commands.CommandAlreadyRegistered:
            # Safe when called after a partial re-registration path.
            continue


async def _purge_global_commands_once() -> tuple[int, int, int | None]:
    """Clear global command registrations once and resync guild scope.

    Returns:
        (global_before_count, global_after_count, guild_after_count_or_none)
    """
    global_before = await bot.tree.fetch_commands()

    # Push an empty global command set to remove stale global registrations.
    bot.tree.clear_commands(guild=None)
    global_after = await bot.tree.sync()

    # Restore local groups for ongoing runtime behavior and future sync operations.
    _register_app_command_groups()

    _, synced_guild = await _sync_app_commands_now()
    guild_after_count = len(synced_guild) if synced_guild is not None else None

    return len(global_before), len(global_after), guild_after_count


@bot.event
async def on_voice_state_update(member, before, after):
    """When the bot itself gets disconnected from voice, attempt a controlled reconnect."""
    global _last_voice_disconnect_ts, _reconnect_attempts, _voice_debounce_until

    try:
        if not getattr(Config, 'ENABLE_VOICE_JOIN', False):
            return
        if not getattr(Config, 'ENABLE_VOICE_EVENTS_RECONNECT', True):
            return
        if not bot.user or member.id != bot.user.id:
            return

        # Ignore non-disconnect events; only act when bot ends up with no channel
        if after.channel is not None:
            return

        # If already connected to the configured target, suppress reconnect noise
        target_ch = await _resolve_voice_channel()
        if target_ch and _is_connected_to_channel(target_ch.guild, target_ch.id):
            logger.info("Voice disconnect event observed but client is already connected to target; suppressing reconnect")
            return

        now = time.time()

        # Debounce: if within recent successful verify window, skip
        if now < _voice_debounce_until:
            logger.info("Reconnect suppressed due to active debounce window")
            return
        # Suppress during initial settle window after a healthy join
        if now < _initial_voice_settle_until:
            logger.info("Reconnect suppressed due to initial settle window")
            return

        # cooldown check
        if now - _last_voice_disconnect_ts < _RECONNECT_COOLDOWN:
            logger.warning("Reconnection attempt blocked - in cooldown period")
            return

        # windowed attempts
        if now - _last_voice_disconnect_ts > _RECONNECT_WINDOW:
            _reconnect_attempts = 0

        if _reconnect_attempts >= _MAX_RECONNECTS:
            logger.warning("Too many reconnection attempts - entering cooldown")
            _last_voice_disconnect_ts = now
            return

        logger.info(f"Bot was disconnected from voice. Attempting reconnect... (Attempt {_reconnect_attempts + 1}/{_MAX_RECONNECTS})")

        # Clean up any existing client in this guild
        try:
            if before and before.channel:
                existing = discord.utils.get(bot.voice_clients, guild=before.channel.guild)
                if existing:
                    await existing.disconnect(force=True)
                    await asyncio.sleep(1)
        except Exception:
            pass

        # Try to rejoin the configured channel
        joined = await join_voice_channel()
        if joined:
            _reconnect_attempts = 0
            _voice_debounce_until = time.time() + max(5.0, float(getattr(Config, 'VOICE_DEBOUNCE_SECONDS', 5.0)))
        else:
            _reconnect_attempts += 1
            _last_voice_disconnect_ts = now
    except Exception as e:
        logger.warning(f"Error in voice reconnection handler: {e}")
async def _action_cleanup_playlist() -> dict:
    """Dashboard action: the /admin cleanup-playlist removal, as JSON."""
    result = await asyncio.to_thread(vlc.remove_missing_playlist_items)
    items = result.get('items', []) or []
    return {
        "removed": int(result.get('removed', 0)),
        "items": [MediaUtils.clean_filename_for_display(it.get('name') or '<unknown>') for it in items[:50]],
    }


async def _action_upgrade() -> dict:
    """Dashboard action: the /admin upgrade pull. On new code the bot closes a moment after
    answering, so the reply gets out, and the process manager starts it on the new version."""
    global _upgrade_close_task
    restart, message = await pull_update(os.path.dirname(os.path.abspath(__file__)))
    if restart:
        async def close_soon():
            await asyncio.sleep(1)
            await bot.close()
        _upgrade_close_task = asyncio.create_task(close_soon())  # kept so it isn't garbage-collected
    return {"restarting": restart, "running_version": __version__, "message": message}


_upgrade_close_task = None
_DASHBOARD_ACTIONS = {"cleanup-playlist": _action_cleanup_playlist, "upgrade": _action_upgrade}


async def _start_status_page() -> None:
    """The read-only status page for a dashboard, when STATUS_PORT is set. A missing
    token or a busy port only keeps the page off; the bot still starts."""
    global _status_runner
    if not Config.STATUS_PORT:
        return
    if not Config.STATUS_TOKEN:
        logger.error("STATUS_PORT is set but STATUS_TOKEN is empty, so the status page stays off")
        return
    control_token = Config.CONTROL_TOKEN
    if control_token and control_token == Config.STATUS_TOKEN:
        logger.error("CONTROL_TOKEN matches STATUS_TOKEN, so dashboard actions stay off; give it its own token")
        control_token = ""
    try:
        _status_runner = await status_server.start(
            _collect_status, Config.STATUS_PORT, Config.STATUS_TOKEN,
            actions=_DASHBOARD_ACTIONS, control_token=control_token,
        )
        logger.info(
            f"Status page listening on port {Config.STATUS_PORT} at /status"
            + (f", with actions: {', '.join(_DASHBOARD_ACTIONS)}" if control_token else "")
        )
    except OSError as e:
        logger.error(f"Status page couldn't listen on port {Config.STATUS_PORT}: {e}")


@bot.event
async def setup_hook():
    """This is called when the bot is starting up"""
    logger.info("Setting up bot...")
    try:
        # Add cogs
        await bot.add_cog(PlaybackCommands(bot, vlc, tmdb_service, watch_service))
        playlist_cog = PlaylistCommands(bot, vlc, tmdb_service, watch_service, genre_service)
        playlist_cog.request_offer = _request_offer
        await bot.add_cog(playlist_cog)
        await bot.add_cog(Scheduler(bot, vlc))
        await bot.add_cog(WatchCommands(bot, watch_service, vlc))
        await bot.add_cog(StatsCommands(bot, vlc, stats_service, tmdb_service, genre_service))
        logger.info("Cogs loaded successfully")
        await _start_status_page()

        # Sync slash commands (global or development guild).
        if getattr(Config, 'ENABLE_SLASH_COMMANDS', True):
            synced_global, synced_guild = await _sync_app_commands_now()
            if synced_guild is not None:
                logger.info(
                    "Slash commands synced to guild %s: %s command(s) [%s]",
                    int(getattr(Config, 'SLASH_COMMAND_GUILD_ID', 0) or 0),
                    len(synced_guild),
                    _format_synced_top_level_commands(synced_guild),
                )
            if synced_global is not None:
                logger.info(
                    "Slash commands synced globally: %s command(s) [%s]",
                    len(synced_global),
                    _format_synced_top_level_commands(synced_global),
                )
            elif synced_guild is not None:
                logger.info("Slash global sync skipped (SYNC_GLOBAL_COMMANDS=false with dev guild mode)")
        else:
            logger.info("Slash command sync skipped (ENABLE_SLASH_COMMANDS=false)")
    except Exception as e:
        logger.error(f"Error loading cogs: {e}")
        sys.exit(1)

def _detect_season(paths_list):
    """Season number and its folder from the first path that names one (S01E02, 1x02, or a 'Season 1' folder)."""
    for p in paths_list:
        bn = os.path.basename(p)
        par = os.path.dirname(p)
        m = (re.search(r'[sS]?(\d{1,2})[xXeE](\d{1,2})', bn)
             or re.search(r'(?<!\d)(\d{1,2})[xX](\d{1,2})(?!\d)', bn)
             or re.search(r'[sS]eason[\s_\-]?(\d{1,2})', par))
        if m:
            return int(m.group(1)), par
    return None, None


def _announce_list_line(path: str) -> str:
    name = os.path.basename(path)
    try:
        return f"• {MediaUtils.get_media_icon(name)} {MediaUtils.clean_filename_for_display(name)}"
    except Exception as e:
        logger.error(f"Error formatting announcement line for {path}: {e}")
        return f"• {name}"


def _lookup_season_embed(paths: list, season_num: int, season_parent: str | None):
    """TMDB season embed for a batch, naming the series after the folder above 'Season N'."""
    try:
        series_name, series_year = None, None
        if season_parent:
            show_dir = os.path.dirname(season_parent)
            series_name = os.path.basename(show_dir) if show_dir else None
        if not series_name:
            first = os.path.basename(paths[0])
            s_title, _, _, series_year = MediaUtils.parse_tv_filename(first)
            series_name = s_title or MediaUtils.clean_movie_title(first)
        if series_name:
            logger.info(f"Announcement TV parse: series='{series_name}' year={series_year} season={season_num}")
            return tmdb_service.get_tv_metadata(series_name, season_num, series_year)
    except Exception as e:
        logger.debug(f"TV metadata lookup failed: {e}")
    return None


def _lookup_single_embed(fname: str, tv: tuple, has_explicit_episode: bool):
    """(embed, is_movie) for one file: an explicit episode prefers TV; otherwise the
    better-scoring of the movie and TV matches. Falls back to a TV lookup by the movie title."""
    tv_title, tv_season, _, tv_year = tv
    clean_title, year = MediaUtils.parse_movie_filename(fname)
    logger.info(f"Announcement single parse (Movie): title='{clean_title}' year={year} from '{fname}'")
    if has_explicit_episode:
        if tv_title:
            embed = tmdb_service.get_tv_metadata(tv_title, tv_season, tv_year)
        elif clean_title:
            embed = tmdb_service.get_movie_metadata(clean_title, year, file_path=fname)
            if embed:
                return embed, True
        else:
            embed = None
    else:
        movie_embed, movie_score = None, 0.0
        tv_embed, tv_score = None, 0.0
        if clean_title:
            movie_embed = tmdb_service.get_movie_metadata(clean_title, year, file_path=fname)
            movie_score = getattr(tmdb_service, '_last_match_score', 0.0)
            logger.info(f"Movie lookup score: {movie_score:.1f}")
        if tv_title:
            tv_embed = tmdb_service.get_tv_metadata(tv_title, tv_season, tv_year)
            tv_score = getattr(tmdb_service, '_last_match_score', 0.0)
            logger.info(f"TV lookup score: {tv_score:.1f}")
        if movie_embed and not (tv_embed and tv_score > movie_score):
            logger.info(f"Chose movie (score {movie_score:.1f}) over TV (score {tv_score:.1f})")
            return movie_embed, True
        embed = tv_embed
    if not embed and clean_title:
        embed = tmdb_service.get_tv_metadata(clean_title)
    return embed, False


def _media_added_embed(paths: list, is_initial: bool, max_items: int) -> discord.Embed | None:
    """The "New Media Added" embed for files the watch folder just enqueued.

    A batch gets the TMDB season embed when a season is detected, a single file the
    better movie/TV match; otherwise the plain file list. No TMDB lookups on the
    initial scan. None when SUPPRESS_SINGLE_TV suppresses a single episode.
    """
    sizes = {}
    for p in paths:
        try:
            sizes[p] = os.path.getsize(p)
        except Exception:
            sizes[p] = None
    total_size = sum(s for s in sizes.values() if s)
    shown = paths[:max_items]
    file_list = "\n".join(_announce_list_line(p) for p in shown)
    purple = discord.Color.purple()

    if len(paths) > 1:
        if len(paths) > len(shown):
            file_list += f"\n… and {len(paths) - len(shown)} more"
        season_num, season_parent = _detect_season(paths)
        tv_embed = None
        if not is_initial and season_num is not None and tmdb_service:
            tv_embed = _lookup_season_embed(paths, season_num, season_parent)
        if tv_embed:
            tv_embed.title = f"✨ New Media Added: {tv_embed.title}"
            overview = (tv_embed.description or '').strip()
            tv_embed.description = f"{overview}\n\n{file_list}" if overview else file_list
            tv_embed.color = purple
            tv_embed.add_field(name="Total Size", value=_format_bytes(total_size), inline=True)
            return tv_embed
        embed = discord.Embed(title="✨ New Media Added", description=file_list, color=purple)
        embed.add_field(name="Total Size", value=_format_bytes(total_size), inline=True)
        if Config.KOFI_URL:
            embed.add_field(name="Support kutsaratinidor by supporting CtrlVee", value=f"☕ <{Config.KOFI_URL}>", inline=False)
        return embed

    path = paths[0]
    fname = os.path.basename(path)
    edition_tag = MediaUtils.extract_edition_tag(path)
    size = sizes.get(path)
    tmdb_embed, is_movie = None, False
    if tmdb_service:
        try:
            tv = MediaUtils.parse_tv_filename(fname)
            if tv[0]:
                logger.info(f"Announcement single parse (TV): series='{tv[0]}' year={tv[3]} season={tv[1]} episode={tv[2]} from '{fname}'")
            # Only an explicit episode marker (S01E02 / 1x02) counts as a TV episode for suppression
            has_explicit_episode = bool(tv[2]) or bool(re.search(r"(?i)(s\d{1,2}e\d{1,2}|\d{1,2}x\d{1,2})", fname))
            if tv[0] and has_explicit_episode and bool(getattr(Config, 'SUPPRESS_SINGLE_TV', True)):
                logger.info("Single TV episode announcement suppressed by rule (set SUPPRESS_SINGLE_TV=false to send)")
                return None
            if not is_initial:
                tmdb_embed, is_movie = _lookup_single_embed(fname, tv, has_explicit_episode)
        except Exception as e:
            logger.error(f"Error preparing TMDB embed for announcement: {e}")
            tmdb_embed = None

    if tmdb_embed:
        tmdb_embed.title = f"✨ New Media Added: {tmdb_embed.title}"
        pretty = MediaUtils.clean_filename_for_display(fname)
        overview = (tmdb_embed.description or '').strip()
        added = f"**{pretty}** has been added to the library."
        tmdb_embed.description = f"{added}\n\n{overview}" if overview else added
        tmdb_embed.color = purple
        if edition_tag and is_movie:
            tmdb_embed.add_field(name="Edition", value=edition_tag, inline=True)
        if size is not None:
            tmdb_embed.add_field(name="File Size", value=_format_bytes(size), inline=True)
        return tmdb_embed
    embed = discord.Embed(title="✨ New Media Added", description=file_list, color=purple)
    if size is not None:
        embed.add_field(name="File Size", value=_format_bytes(size), inline=True)
    if edition_tag:
        embed.add_field(name="Edition", value=edition_tag, inline=True)
    return embed


def _add_playlist_positions(embed: discord.Embed, paths: list, max_items: int) -> None:
    """Add each announced file's playlist number (1-based leaf order, matching
    play_num / /playback play-item) so users can play it right away."""
    pos_map = {}
    try:
        playlist = vlc.get_playlist()
        if playlist is not None:
            for idx, leaf in enumerate(playlist.findall('.//leaf'), 1):
                p = vlc._uri_to_path(leaf.get('uri'))
                if p:
                    pos_map[os.path.normpath(p)] = idx
    except Exception as e:
        logger.debug(f"Could not map playlist positions for announcement: {e}")
    if not pos_map:
        return
    # Command hint matches whichever command mode is active.
    if Config.ENABLE_PREFIX_COMMANDS:
        play_cmd = f"{Config.DISCORD_COMMAND_PREFIX}play_num {{n}}"
    else:
        play_cmd = "/playback play-item {n}"
    if len(paths) == 1:
        num = pos_map.get(os.path.normpath(paths[0]))
        if num:
            embed.add_field(
                name="Playback",
                value=f"**#{num}** in the playlist — run `{play_cmd.format(n=num)}` to play it",
                inline=False,
            )
        return
    lines = []
    for p in paths[:max_items]:
        num = pos_map.get(os.path.normpath(p))
        if num:
            pretty = MediaUtils.clean_filename_for_display(os.path.basename(p), max_length=60)
            lines.append(f"`#{num}` {pretty}")
    remaining = len(paths) - max_items
    if remaining > 0:
        lines.append(f"… and {remaining} more (see `/playlist list`)")
    if lines:
        embed.add_field(name="Playlist Positions", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"Run `{play_cmd.format(n='<number>')}` to play a specific one")


def _build_watch_announcement_embed(paths: list, is_initial: bool, max_items: int) -> discord.Embed | None:
    """Announcement embed with playlist positions, or None if suppressed. Blocking (TMDB, VLC, filesystem)."""
    embed = _media_added_embed(paths, is_initial, max_items)
    if embed is not None:
        try:
            _add_playlist_positions(embed, paths, max_items)
        except Exception as e:
            logger.debug(f"Could not add playlist numbers to announcement: {e}")
    return embed


async def _resolve_announce_channels() -> list:
    """Configured announce channels, from cache or fetched; unresolvable ones are logged and skipped."""
    channels = []
    for cid in Config.get_announce_channel_ids():
        ch = bot.get_channel(cid)
        if not ch:
            try:
                ch = await bot.fetch_channel(cid)
            except Exception as e:
                logger.warning(f"Could not resolve announce channel {cid}: {e}")
                continue
        channels.append(ch)
    return channels


def _schedule_on_bot_loop(coro, label: str) -> None:
    """Run `coro` on the bot's event loop from a service thread, logging if it fails."""
    try:
        future = asyncio.run_coroutine_threadsafe(coro, bot.loop)
    except Exception as e:
        coro.close()
        logger.error(f"Failed to schedule {label} task: {e}", exc_info=True)
        return

    def _log_result(fut):
        try:
            fut.result()
        except Exception as e:
            logger.error(f"{label} task failed: {e}", exc_info=True)

    future.add_done_callback(_log_result)


async def _send_startup_announcement() -> None:
    """Post the "CtrlVee Bot is Online!" embed to the announce channels, once per process."""
    global _startup_announced
    if _startup_announced or not Config.get_announce_channel_ids():
        return

    prefix = Config.DISCORD_COMMAND_PREFIX
    prefix_enabled = bool(getattr(Config, 'ENABLE_PREFIX_COMMANDS', True))
    slash_enabled = bool(getattr(Config, 'ENABLE_SLASH_COMMANDS', False))
    if prefix_enabled and slash_enabled:
        command_mode_line = "Command mode: Prefix + Slash"
        command_hint_line = f"Prefix: `{prefix}` • Try `{prefix}controls` or `/system help`"
    elif prefix_enabled:
        command_mode_line = "Command mode: Prefix"
        command_hint_line = f"Prefix: `{prefix}` • Try `{prefix}controls`"
    else:
        command_mode_line = "Command mode: Slash"
        command_hint_line = "Try `/system help`"

    embed = discord.Embed(
        title="🤖 CtrlVee Bot is Online!",
        description=(
            f"Version: {__version__}\n"
            f"{command_mode_line}\n"
            f"{command_hint_line}\n"
            "Ready to receive commands."
        ),
        color=discord.Color.green()
    )
    embed.set_footer(text="Thank you for using CtrlVee!")
    try:
        new_items = whats_new(__version__)
    except Exception as e:
        logger.debug(f"Skipping what's new on startup: {e}")
        new_items = []
    if new_items:
        lines = []
        for item in new_items:
            # Name the new command the way this server can run it
            command = item['slash'] if slash_enabled and item['slash'] else None
            if not command and prefix_enabled and item['prefix']:
                command = prefix + item['prefix'][1:]
            icon = {'Added': '✨', 'Changed': '🔄', 'Fixed': '🐛'}[item['section']]
            lines.append(f"{icon} {item['title']}" + (f" · try `{command}`" if command else ""))
        more = "/system changelog" if slash_enabled else f"{prefix}changelog"
        embed.add_field(
            name=f"What's new in {__version__}",
            value=("\n".join(lines) + f"\nDetails: `{more}`")[:1024],
            inline=False,
        )
    if Config.KOFI_URL:
        # Clickable title plus a visible link field
        embed.url = Config.KOFI_URL
        embed.add_field(name="Support kutsaratinidor by supporting CtrlVee", value=f"☕ <{Config.KOFI_URL}>", inline=False)
    avatar_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'screenshots', 'avatar.png')
    has_avatar_file = os.path.exists(avatar_path)
    if has_avatar_file:
        embed.set_thumbnail(url='attachment://avatar.png')

    for channel in await _resolve_announce_channels():
        try:
            if has_avatar_file:
                # The avatar goes as an attachment so the embed thumbnail can reference it
                await channel.send(embed=embed, file=discord.File(avatar_path, filename='avatar.png'))
            else:
                await channel.send(embed=embed)
            logger.info(f"Sent startup message to channel {channel.id}")
        except Exception as e:
            logger.warning(f"Failed to send startup message to channel {channel.id}: {e}")
    _startup_announced = True


async def _announce_startup_after_initial_scan() -> None:
    """Hold the startup announcement until the watch folder's initial enqueue finishes
    (up to 2 minutes), so it lands before that scan's "New Media Added" posts."""
    try:
        done = await asyncio.to_thread(watch_service.wait_initial_scan_done, timeout=120)
        logger.info(f"Initial scan completion wait result: {done}")
    except Exception as e:
        logger.error(f"Error while waiting for initial scan: {e}")
    await _send_startup_announcement()


async def _send_watch_announcement(paths: list, is_initial: bool) -> None:
    # Let the startup announcement go first (up to 5s)
    await bot.wait_until_ready()
    for _ in range(20):
        if _startup_announced:
            break
        await asyncio.sleep(0.25)
    channels = await _resolve_announce_channels()
    logger.info(f"Announcing to channels: {[ch.id for ch in channels]}")
    if not channels:
        logger.warning("No announce channels resolved. Announcement skipped.")
        return
    max_items = max(1, Config.WATCH_ANNOUNCE_MAX_ITEMS)
    try:
        # Off the event loop: TMDB lookups and the VLC playlist fetch block
        embed = await asyncio.to_thread(_build_watch_announcement_embed, paths, is_initial, max_items)
    except Exception as e:
        logger.error(f"Error preparing announcement embed: {e}", exc_info=True)
        embed = discord.Embed(
            title="✨ New Media Added",
            description=f"**{os.path.basename(paths[0])}** has been added to the library.",
            color=discord.Color.purple()
        )
    if embed is None:
        return
    for ch in channels:
        try:
            logger.info(f"Sending announcement to channel {ch.id}")
            await ch.send(embed=embed)
        except discord.Forbidden:
            logger.warning(f"Missing permission to send announcements in channel {ch.id}.")
        except Exception as e:
            logger.error(f"Failed to send announcement to channel {ch.id}: {e}")


def _watch_notifier(paths, is_initial=False):
    """WatchFolderService callback (on its thread) for newly enqueued files."""
    logger.info(f"Notifier called with {len(paths)} new files: {paths}")
    _schedule_on_bot_loop(_send_watch_announcement(paths, is_initial), "Announcement")


async def _send_availability_announcement(record: dict) -> None:
    channel_id = Config.REQUEST_ANNOUNCE_CHANNEL_ID or Config.REQUEST_CHANNEL_ID
    if not channel_id:
        return
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception as e:
            logger.error(f"Failed to fetch movie request announce channel {channel_id}: {e}")
            return
    embed = discord.Embed(
        title="🎬 Now Available",
        description=f"**{record.get('title')}**" + (f" ({record.get('year')})" if record.get('year') else "") + " is now available to watch.",
        color=discord.Color.green(),
    )
    if record.get('overview'):
        embed.add_field(name="Overview", value=record['overview'][:1024], inline=False)
    if record.get('poster_path'):
        embed.set_thumbnail(url=f"https://image.tmdb.org/t/p/w500{record['poster_path']}")
    try:
        await channel.send(
            content=f"<@{record.get('requested_by_id')}> your requested {_request_noun(record.get('media_type', 'movie'))} is now available!",
            embed=embed,
        )
    except discord.Forbidden:
        logger.warning(f"Missing permission to send movie request announcement in channel {channel_id}.")
    except Exception as e:
        logger.error(f"Failed to send movie request announcement: {e}")


def _request_noun(media_type: str) -> str:
    return "TV series" if media_type == "tv" else "movie"


def _movie_request_notifier(record: dict) -> None:
    """MovieRequestTracker callback (on its thread) when a requested movie becomes available."""
    _schedule_on_bot_loop(_send_availability_announcement(record), "Movie request announcement")


def _resolve_autosave_path(filename: str) -> str:
    """Relative autosave paths are taken from bot.py's directory (the project root)."""
    if os.path.isabs(filename):
        return filename
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


def _autosave_playlist_once(path: str) -> None:
    """Save VLC's playlist to `path` (XSPF for .xspf, else JSON) if it has entries. Blocking."""
    playlist_xml = vlc.get_playlist()
    if playlist_xml is None:
        logger.debug("Playlist autosave skipped: VLC HTTP interface not reachable")
        return
    if not playlist_xml.findall('.//leaf'):
        logger.debug("Playlist autosave skipped: playlist is empty or has no entries")
        return
    if path.lower().endswith('.xspf'):
        fmt, content = 'XSPF', vlc.export_playlist_xspf()
    else:
        data = vlc.export_playlist()
        fmt, content = 'JSON', json.dumps({'saved_at': time.time(), 'items': data}, indent=2) if data else None
    if not content:
        logger.debug(f"Playlist autosave skipped (no {fmt} data returned)")
        return
    # Write then rename, so a crash mid-write can't leave a truncated playlist
    tmp_path = f"{path}.tmp"
    with open(tmp_path, 'w', encoding='utf-8') as f:
        f.write(content)
    os.replace(tmp_path, path)
    logger.info(f"Playlist autosaved ({fmt}) -> {path}")


def _autosave_worker(path: str, interval: int) -> None:
    logger.info(f"Playlist autosave enabled -> file='{path}', interval={interval}s")
    while not _autosave_stop.is_set():
        try:
            _autosave_playlist_once(path)
        except Exception as e:
            logger.error(f"Playlist autosave error: {e}")
        _autosave_stop.wait(interval)


def _check_vlc_connection() -> None:
    """Log whether VLC's HTTP interface is reachable, with setup steps if not. Blocking."""
    status = vlc.get_status()
    if status is not None:
        logger.info(f"Successfully connected to VLC's HTTP interface (Current state: {status.findtext('state') or 'unknown'})")
        return
    logger.warning("Could not connect to VLC. Please make sure VLC is running with the HTTP interface enabled")
    logger.info("\nTo enable VLC HTTP interface:")
    logger.info("1. Open VLC")
    logger.info("2. Go to Preferences (Cmd+,)")
    logger.info("3. Click 'Show All' at the bottom left")
    logger.info("4. Go to Interface → Main Interfaces")
    logger.info("5. Check 'Web'")
    logger.info("6. Go to Interface → Main Interfaces → Lua")
    logger.info("7. Set password as 'vlc'")
    logger.info("8. Restart VLC")
    logger.warning("Starting bot anyway - will retry connection when needed...")


def _log_startup_config() -> None:
    _log_slash_channel_policy()
    logger.info(
        "Voice join config: enabled=%s, auto_on_start=%s, channel_id=%s",
        getattr(Config, 'ENABLE_VOICE_JOIN', False),
        getattr(Config, 'VOICE_AUTO_JOIN_ON_START', True),
        getattr(Config, 'VOICE_JOIN_CHANNEL_ID', 0),
    )
    logger.info(
        "Voice reconnect config: max=%s, window=%ss, cooldown=%ss",
        _MAX_RECONNECTS, _RECONNECT_WINDOW, _RECONNECT_COOLDOWN,
    )
    logger.info(
        "Voice connect config: timeout=%ss, retry_delay=%ss, error_retry_delay=%ss, initial_retries=%s",
        _VOICE_CONNECT_TIMEOUT, _VOICE_CONNECT_RETRY_DELAY, _VOICE_ERROR_RETRY_DELAY,
        getattr(Config, 'VOICE_INITIAL_RETRIES', 2),
    )
    logger.info("Loaded commands:")
    for command in bot.commands:
        logger.info(f"Command: {command.name}")
        if command.checks:
            logger.info(f"  Checks: {[getattr(check, '__name__', str(check)) for check in command.checks]}")
        if hasattr(command, 'cog_name'):
            logger.info(f"  Cog: {command.cog_name}")


def _start_background_services() -> None:
    """Start the watch folder, movie request tracker and playlist autosave threads.
    Each is independent: one failing to start doesn't stop the others."""
    global _autosave_thread
    try:
        ids = Config.get_announce_channel_ids()
        logger.info(f"Configured announce channel IDs: {list(ids) if ids else 'None'}")
        if ids:
            watch_service.set_notifier(_watch_notifier)
        if watch_service.start():
            logger.info("WatchFolderService started")
        else:
            logger.info("WatchFolderService not started (disabled or already running)")
    except Exception as e:
        logger.error(f"Failed to start WatchFolderService: {e}")

    try:
        movie_request_tracker.set_notifier(_movie_request_notifier)
        if movie_request_tracker.start():
            logger.info("MovieRequestTracker started")
        else:
            logger.info("MovieRequestTracker not started (no REQUEST_STORE_FILE configured)")
    except Exception as e:
        logger.error(f"Failed to start MovieRequestTracker: {e}")

    if Config.PLAYLIST_AUTOSAVE_FILE and not (_autosave_thread and _autosave_thread.is_alive()):
        try:
            path = _resolve_autosave_path(Config.PLAYLIST_AUTOSAVE_FILE)
            interval = max(10, int(Config.PLAYLIST_AUTOSAVE_INTERVAL))
            _autosave_stop.clear()
            _autosave_thread = threading.Thread(target=_autosave_worker, args=(path, interval), name="PlaylistAutosave", daemon=True)
            _autosave_thread.start()
        except Exception as e:
            logger.error(f"Failed to start playlist autosave: {e}")


async def _start_voice() -> None:
    """Initial voice join, plus the retry and guard tasks (each started only if not already running)."""
    global _voice_guard_task, _voice_retry_task
    try:
        joined = await join_voice_channel()
        if not joined and getattr(Config, 'ENABLE_VOICE_JOIN', False):
            # Don't permanently give up if the initial join failed — see
            # _retry_initial_voice_join's docstring for why the event-driven
            # reconnect handler can't recover this on its own.
            if _voice_retry_task is None or _voice_retry_task.done():
                _voice_retry_task = bot.loop.create_task(_retry_initial_voice_join())
    except Exception as e:
        logger.error(f"Initial voice join failed: {e}")
    try:
        if getattr(Config, 'ENABLE_VOICE_GUARD', False):
            if _voice_guard_task is None or _voice_guard_task.done():
                _voice_guard_task = bot.loop.create_task(_voice_connection_guard())
        else:
            logger.info("Voice guard is disabled (ENABLE_VOICE_GUARD=false)")
    except Exception as e:
        logger.debug(f"Could not start voice connection guard: {e}")


_startup_done = False
_startup_announce_task = None


@bot.event
async def on_ready():
    """Called when the bot is ready, and again after each gateway reconnect.

    One-time startup (announcement, config logs, VLC check, background services)
    runs only on the first call; presence and voice join run every time.
    """
    global _startup_done, _startup_announce_task
    logger.info(f'{bot.user} has connected to Discord!')
    if not _startup_done:
        _startup_done = True
        _log_startup_config()
        if Config.WATCH_ENQUEUE_ON_START and watch_service:
            logger.info("Delaying startup announcement until watch folder initial scan completes...")
            _startup_announce_task = bot.loop.create_task(_announce_startup_after_initial_scan())
        else:
            await _send_startup_announcement()
        _warn_unknown_allowed_roles_on_startup()
        _warn_voice_room_rules_on_startup()
        logger.info("Testing VLC connection...")
        await asyncio.to_thread(_check_vlc_connection)
        _start_background_services()

    if not getattr(Config, 'ENABLE_PRESENCE', True):
        try:
            await bot.change_presence(activity=None)
            logger.info("Presence cleared at startup because ENABLE_PRESENCE=false")
        except Exception as e:
            logger.debug(f"Failed to clear presence at startup: {e}")

    # Join voice channel after all startup tasks are done
    await _start_voice()


class CommandChannelContext(commands.Context):
    """Custom context that redirects bot responses to a dedicated command channel when configured.

    Commands are still accepted from any channel. Replies stay put when typed in one of
    the command channels; otherwise they go to the first configured command channel.
    Falls back to the originating channel if the command channel cannot be resolved.
    """

    async def send(self, content=None, **kwargs):
        cmd_ids = Config.COMMAND_CHANNEL_IDS
        if cmd_ids and self.channel.id not in cmd_ids:
            cmd_channel_id = cmd_ids[0]
            channel = self.bot.get_channel(cmd_channel_id)
            if channel is None:
                try:
                    channel = await self.bot.fetch_channel(cmd_channel_id)
                except Exception:
                    channel = None
            if channel is not None:
                return await channel.send(content, **kwargs)
        return await super().send(content, **kwargs)


@bot.event
async def on_message(message):
    if not getattr(Config, 'ENABLE_PREFIX_COMMANDS', True):
        return

    if message.author == bot.user:
        return
    
    logger.debug(f'Received message: {message.content}')
    
    # Only log roles for guild messages where author is a Member (has roles)
    if hasattr(message, 'guild') and message.guild is not None and hasattr(message.author, 'roles'):
        logger.debug(f'User roles: {[role.name for role in message.author.roles if role.name != "@everyone"]}')
        logger.debug(f'Required roles: {Config.ALLOWED_ROLES}')
    else:
        if hasattr(message, 'guild') and message.guild is not None:
            logger.debug('Message received in guild but author has no roles (User object)')
        else:
            logger.debug('Message received outside of a guild (DM or system message)')

    ctx = await bot.get_context(message, cls=CommandChannelContext)
    await bot.invoke(ctx)

@bot.event
async def on_command(ctx):
    logger.info(f"Command !{ctx.command.qualified_name}: user={ctx.author} ({ctx.author.id}) channel={ctx.channel.id}")


@bot.event
async def on_command_error(ctx, error):
    prefix = Config.DISCORD_COMMAND_PREFIX
    cmd_name = getattr(getattr(ctx, 'command', None), 'name', None)

    if isinstance(error, commands.MissingAnyRole):
        allowed_roles = _format_allowed_roles_for_display(getattr(ctx, 'guild', None))
        logger.warning(f"Role check failed: required roles (any of): {allowed_roles}")
        await ctx.send(f"You need one of these roles to use this command: {allowed_roles}")
    elif isinstance(error, commands.CommandNotFound):
        await ctx.send(f"Command not found. Use `{prefix}controls` to see available commands.")
    elif isinstance(error, commands.MissingRequiredArgument):
        missing_examples = {
            'play_num': f"Missing playlist number. Example: `{prefix}play_num 42`",
            'queue_next': f"Missing playlist number. Example: `{prefix}queue_next 42`",
            'rewind': f"Example: `{prefix}rewind 15`",
            'forward': f"Example: `{prefix}forward 15`",
            'seek': f"Missing timestamp. Example: `{prefix}seek 1:23:45`",
            'schedule': f"Missing arguments. Example: `{prefix}schedule 42 2026-08-15 21:30`",
            'unschedule': f"Missing item number. Example: `{prefix}unschedule 42`",
            'remove_queue': f"Missing queue reference. Examples: `{prefix}remove_queue 1` or `{prefix}remove_queue #42`",
            'search': f"Missing search text. Example: `{prefix}search smoking supermarket`",
            'play_search': f"Missing search text. Example: `{prefix}play_search smoking supermarket`",
            'watch_add': f"Missing folder path. Example: `{prefix}watch_add /path/to/media`",
            'leave_server': f"In DMs, provide a guild ID. Example: `{prefix}leave_server 123456789012345678`",
        }
        msg = missing_examples.get(cmd_name)
        if msg:
            await ctx.send(msg)
        else:
            await ctx.send(f"Missing required argument. Use `{prefix}controls` to see command usage.")
    elif isinstance(error, (commands.BadArgument, commands.BadUnionArgument)):
        bad_arg_examples = {
            'play_num': f"Invalid playlist number. Please use a whole number, for example: `{prefix}play_num 42`",
            'queue_next': f"Invalid playlist number. Please use a whole number, for example: `{prefix}queue_next 42`",
            'rewind': f"Invalid seconds value. Example: `{prefix}rewind 15`",
            'forward': f"Invalid seconds value. Example: `{prefix}forward 15`",
            'schedule': f"Invalid item number. Example: `{prefix}schedule 42 2026-08-15 21:30`",
            'unschedule': f"Invalid item number. Example: `{prefix}unschedule 42`",
            'leave_server': f"Invalid guild ID. Example: `{prefix}leave_server 123456789012345678`",
        }
        msg = bad_arg_examples.get(cmd_name)
        if msg:
            await ctx.send(msg)
        else:
            # Keep this generic but user-friendly for other conversion errors.
            await ctx.send(
                f"Invalid command argument. Use `{prefix}controls` to check the correct command format."
            )
    else:
        logger.error(f"Command error: {str(error)}")
        logger.error(f"Error type: {type(error)}")
        await ctx.send(f"Error: {str(error)}")

@bot.command()
async def controls(ctx):
    """Show all available VLC controls"""
    try:
        prefix = Config.DISCORD_COMMAND_PREFIX
        embed = discord.Embed(
            title="VLC Bot Help",
            description=f"Control VLC media player through Discord!\n\n**Current command prefix:** `{prefix}`\nUse `{prefix}controls` to show this help.",
            color=discord.Color.blue()
        )

        # Basic Playback Controls
        playback_commands = f"""
`{prefix}play` - Start or resume playback
`{prefix}pause` - Pause playback
`{prefix}stop` - Stop playback
`{prefix}restart` - Restart current file from the beginning
`{prefix}next` - Play next track
`{prefix}previous` - Play previous track
`{prefix}rewind [seconds]` - Rewind by specified seconds (default: 10)
`{prefix}forward [seconds]` - Fast forward by specified seconds (default: 10)
`{prefix}seek <timestamp>` - Jump to a timestamp (h:mm:ss, mm:ss or seconds)
`{prefix}shuffle` - Toggle shuffle mode on/off
`{prefix}shuffle_on` - Enable shuffle mode
`{prefix}shuffle_off` - Disable shuffle mode
`{prefix}speed <rate|preset>` - Set playback speed (examples: `1.5`, `1.25`, or presets like `1.5x`); aliases: `spd`, `speed15`, `speednorm`
`{prefix}speedstatus` - Show current playback rate (alias: `spdstatus`)
    """
        embed.add_field(name="🎮 Playback Controls", value=playback_commands, inline=False)

        # Playlist Management
        playlist_commands = f"""
`{prefix}list` - Show playlist with interactive navigation
`{prefix}search <query>` - Search for items in playlist
`{prefix}play_search <query>` - Search and play a specific item
`{prefix}genre [genre]` - Movies in a genre, with pickers to play one or queue it next
`{prefix}roulette [genre]` - A random playlist movie (no TV), optionally from one genre
`{prefix}play_num <number>` - Play item by its number in playlist
        """
        embed.add_field(name="📋 Playlist Management", value=playlist_commands, inline=False)

        # Queue Management
        queue_commands = f"""
`{prefix}queue_next <number>` - Queue a playlist item to play next (shows item title & positions)
`{prefix}queue_status` - Show the queue as poster cards with estimated start times
`{prefix}clear_queue` - Clear all queue tracking
`{prefix}remove_queue <N|#N>` - Remove from queue by queue order (N) or playlist number (#N)
        """
        embed.add_field(name="📑 Queue Management", value=queue_commands, inline=False)

        # Status & Scheduling
        status_commands = f"""
`{prefix}status` - Show current VLC status (state, volume, playing item)
`{prefix}schedule <number> <YYYY-MM-DD> <HH:MM>` - Schedule a playlist item by number (Philippines time)
`{prefix}schedules` - List all upcoming schedules
`{prefix}unschedule <number>` - Remove all schedules for an item number
    `{prefix}privacy` - Show data use and privacy statement
    `{prefix}sysstatus` - Show bot health and host machine stats
`{prefix}stats` - Show the watch leaderboard
`{prefix}history [@user]` - List everything someone watched (default: you)
`{prefix}watched [@user]` - Show someone's latest titles as a poster grid
`{prefix}wrapped [@user] [period]` - Show someone's watch recap (default: you, all time; or `this month`, `2026`, `2026-12`)
`{prefix}server_wrapped [period]` - Show the whole server's watch recap
        """
        embed.add_field(name="ℹ️ Status & Scheduling", value=status_commands, inline=False)

        # Subtitles
        subtitles_commands = f"""
`{prefix}sub_list` - List available subtitle tracks and show which one is selected
`{prefix}sub_set <number|off>` - Select subtitles by position (e.g., `2` for 2nd subtitle), or disable with `off`
`{prefix}sub_next` / `{prefix}sub_prev` - Cycle to next/previous subtitle track (when supported by VLC)
    `{prefix}audio_list` - List available audio tracks (e.g., English, Japanese)
    `{prefix}audio_set <number>` - Select audio by position (e.g., `2` for 2nd audio track)

Tip: Use `{prefix}sub_list` first, then `{prefix}sub_set 2` to select the 2nd subtitle, or `{prefix}sub_set off` to disable.
    Tip: Use `{prefix}audio_list` first, then `{prefix}audio_set 2` to select the 2nd audio stream.
        """
        embed.add_field(name="💬 Subtitles", value=subtitles_commands, inline=False)

        # Radarr Integration
        radarr_commands = f"""
`{prefix}radarr_recent [instance|all] [days] [limit]` - Show recently downloaded movies from Radarr
Examples: `{prefix}radarr_recent` (all instances, 7 days), `{prefix}radarr_recent asian 14 15` (asian instance, 14 days, max 15)
        """
        if _radarr_services:
            embed.add_field(name="🎬 Radarr Integration", value=radarr_commands, inline=False)

        # Add footer note about permissions
        roles_str = _format_allowed_roles_for_display(getattr(ctx, 'guild', None))
        footer_text = f"⚠️ Most commands require one of these roles: {roles_str}"
        embed.set_footer(text=footer_text)

        # Make embed more visible: try to use local avatar image as attachment thumbnail; fall back to bot avatar
        sent_file = None
        avatar_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'screenshots', 'avatar.png')
        try:
            if os.path.exists(avatar_path):
                sent_file = discord.File(avatar_path, filename='avatar.png')
                embed.set_thumbnail(url='attachment://avatar.png')
            else:
                # Fallback to bot avatar if available
                if ctx.bot.user and getattr(ctx.bot.user, 'display_avatar', None):
                    embed.set_thumbnail(url=ctx.bot.user.display_avatar.url)
        except Exception:
            try:
                if ctx.bot.user and getattr(ctx.bot.user, 'display_avatar', None):
                    embed.set_thumbnail(url=ctx.bot.user.display_avatar.url)
            except Exception:
                pass

        # Add a clickable Ko-fi link as a field (angle brackets make it clickable in Discord)
        if Config.KOFI_URL:
            try:
                embed.add_field(name="Support kutsaratinidor by supporting CtrlVee", value=f"☕ {f'<{Config.KOFI_URL}>'}", inline=False)
            except Exception:
                # Non-fatal if link rendering fails
                pass

        # Send with attachment if available
        if sent_file:
            await ctx.send(embed=embed, file=sent_file)
        else:
            await ctx.send(embed=embed)
    except discord.Forbidden:
        await ctx.send("❌ I need the 'Embed Links' permission to show the help message.")
    except Exception as e:
        await ctx.send(f"An error occurred: {str(e)}")


@bot.command(name="version")
async def version(ctx):
    """Show the bot version and basic configuration info"""
    embed = discord.Embed(
        title="CtrlVee Version",
        color=discord.Color.blue()
    )
    embed.add_field(name="Version", value=__version__, inline=True)
    embed.add_field(name="Items Per Page", value=str(Config.ITEMS_PER_PAGE), inline=True)
    embed.add_field(name="TMDB", value=("Configured" if Config.TMDB_API_KEY else "Not Configured"), inline=True)
    if getattr(Config, 'PRIVACY_POLICY_URL', '').strip():
        embed.add_field(name="Privacy Policy", value=f"<{Config.PRIVACY_POLICY_URL}>", inline=False)
    embed.set_footer(text=f"Use {Config.DISCORD_COMMAND_PREFIX}privacy for data handling details")
    await ctx.send(embed=embed)


def _vlc_int(status, tag: str) -> int:
    """A whole number from VLC's status.xml. Some VLC builds send decimals (volume 302.0)."""
    try:
        return int(float(status.findtext(tag) or 0))
    except ValueError:
        return 0


async def _now_playing_details(item) -> dict:
    """TMDB details for the playing file, matched the way Now Playing announcements are.
    Looked up once per file, so polls every 30 s don't each call TMDB."""
    uri = item.get("uri")
    if _now_playing_tmdb[0] != uri:
        name = item.get("name") or ""
        playback = bot.get_cog("PlaybackCommands")
        raw = playback._choose_metadata_source_name(name, uri) if playback else unquote(uri or name)
        try:
            embed, _ = await asyncio.to_thread(tmdb_service.lookup_media_embed, raw, uri)
        except Exception:
            logger.exception(f"TMDB lookup failed for the status page: {raw}")
            embed = None
        # ponytail: a miss is kept until the file changes (TMDB errors look like misses); retry if that bites
        _now_playing_tmdb[:] = [uri, embed_info(embed)]
    return _now_playing_tmdb[1]


async def _collect_status(full: bool = True) -> dict:
    """Bot health and host numbers, and with `full` what the bot is doing: the data
    behind /system status and the status page. Names no hosts, paths or keys."""
    vlc_status = await asyncio.to_thread(vlc.get_status)
    voice = next((vc for vc in bot.voice_clients if vc.is_connected()), None)
    voice_health = "ok" if voice else ("down" if Config.VOICE_JOIN_CHANNEL_ID else "off")
    if not watch_service.folders:
        watch_health = "off"
    elif watch_service._thread and watch_service._thread.is_alive():
        watch_health = "ok"
    else:
        watch_health = "stopped"
    room = bot.get_channel(Config.VOICE_JOIN_CHANNEL_ID)
    room = room if isinstance(room, discord.VoiceChannel) else None
    guild = room.guild if room else (bot.guilds[0] if bot.guilds else None)
    status = {
        "bot": {
            "name": bot.user.name if bot.user else None,
            "label": Config.STATUS_LABEL or None,
            "version": __version__,
            "uptime_s": int(time.monotonic() - _STARTED),
            "guild": guild.name if guild else None,
            "discord_latency_ms": round(bot.latency * 1000) if bot.latency == bot.latency else None,  # NaN until the first heartbeat
        },
        "health": {
            "ok": vlc_status is not None and voice_health != "down" and watch_health != "stopped",
            "vlc": "ok" if vlc_status is not None else "down",
            "voice": voice_health,
            "voice_channel": voice.channel.name if voice else None,
            "watch_folders": watch_health,
            "watch_folder_count": len(watch_service.folders),
        },
        "host": await asyncio.to_thread(host_stats),
    }
    if not full:
        status["now_playing"] = {"state": vlc_status.findtext("state")} if vlc_status is not None else None
        return status

    playlist = await asyncio.to_thread(vlc.get_playlist)
    leaves = playlist.findall(".//leaf") if playlist is not None else []
    current = next((leaf for leaf in leaves if leaf.get("current")), None)
    now_playing = None
    if vlc_status is not None:
        _, title, episode = view_info(current) if current is not None else (None, None, None)
        now_playing = {
            "state": vlc_status.findtext("state"),
            "title": title,
            "episode": episode,
            "position_s": _vlc_int(vlc_status, "time"),
            "length_s": _vlc_int(vlc_status, "length"),
            "volume": _vlc_int(vlc_status, "volume"),
            "shuffle": vlc_status.findtext("random") == "true",
            "rate": float(vlc_status.findtext("rate") or 1),
        }
        details = await _now_playing_details(current) if current is not None and Config.TMDB_API_KEY else {}
        if details:
            now_playing["tmdb"] = details
    scheduler = bot.get_cog("Scheduler")
    schedules = sorted(
        ((s["dt"] if s["dt"].tzinfo else s["dt"].replace(tzinfo=PH_TZ), s) for s in (scheduler.scheduled if scheduler else [])),
        key=lambda pair: pair[0],
    )
    status.update({
        "now_playing": now_playing,
        "playlist_size": len(leaves) if playlist is not None else None,
        "queue": [
            {"order": q.get("queue_order"), "title": MediaUtils.clean_filename_for_display(q.get("item_name") or "")}
            for q in sorted(list(vlc._queued_items.values()), key=lambda q: q.get("queue_order", 0))
        ],
        "schedules": [
            {"title": (s.get("tmdb") or {}).get("title") or MediaUtils.clean_filename_for_display(s.get("title") or ""),
             "at": at.isoformat()}
            for at, s in schedules
        ],
        "voice_room": {
            "channel": room.name,
            # Like the watch stats: no bots, no STATS_EXCLUDED_USER_IDS (the streaming account)
            "watchers": [
                m.display_name for m in room.members
                if not m.bot and m.id not in Config.STATS_EXCLUDED_USER_IDS
            ],
        } if room else None,
        "recently_watched": [
            {"title": e.get("title") or e["name"], "episode": e.get("episode"), "last": e.get("last")}
            for e in stats_service.recently_viewed(5)
        ],
        "recent_errors": _recent_errors.latest(),
    })
    return status


async def _build_system_status_embed() -> discord.Embed:
    """/system status and !sysstatus: the health part of the status page as a card."""
    status = await _collect_status(full=False)
    health, info = status["health"], status["bot"]
    vlc_line = (
        f"✅ {(status['now_playing']['state'] or 'unknown').capitalize()}"
        if health["vlc"] == "ok" else "❌ Not responding"
    )
    voice_line = {
        "ok": f"✅ {health['voice_channel']}", "down": "❌ Not connected", "off": "Off (no voice channel set)",
    }[health["voice"]]
    watch_line = {
        "ok": f"✅ Watching {health['watch_folder_count']} folder(s)", "stopped": "❌ Stopped", "off": "Off (no folders set)",
    }[health["watch_folders"]]
    latency = info["discord_latency_ms"]
    embed = discord.Embed(
        title="🩺 System Status",
        color=discord.Color.green() if health["ok"] else discord.Color.orange(),
    )
    embed.add_field(name="Bot", value=f"v{info['version']} · up {format_duration(info['uptime_s'])}", inline=True)
    embed.add_field(name="Discord", value=f"✅ {latency} ms" if latency is not None else "⏳ Connecting", inline=True)
    embed.add_field(name="VLC", value=vlc_line, inline=True)
    embed.add_field(name="Voice", value=voice_line, inline=True)
    embed.add_field(name="Watch folders", value=watch_line, inline=True)
    embed.add_field(name="Host", value="\n".join(host_lines(status["host"])), inline=False)
    return embed


@bot.command(name="sysstatus", aliases=["health"])
async def sysstatus(ctx):
    """Show bot health and host machine stats."""
    await ctx.send(embed=await _build_system_status_embed())


@bot.command(name="privacy", aliases=["policy", "data_policy"])
async def privacy(ctx):
    """Show the bot's privacy statement and data handling details."""
    try:
        await ctx.send(embed=_build_privacy_embed())
    except discord.Forbidden:
        await ctx.send("I need the 'Embed Links' permission to show the privacy statement.")
    except Exception as e:
        logger.error(f"privacy command error: {e}")
        await ctx.send(f"Error showing privacy statement: {e}")

def _build_changelog_embeds(entries: list) -> list:
    """Build one embed per changelog version entry.

    Field values are clipped to Discord's 1024-char field cap via
    `_clip_field_lines` — changelog bullets (e.g. voice-room-rules entries)
    can individually run past 600 chars, so even 5 items can overflow.
    """
    embeds = []
    for entry in entries:
        embed = discord.Embed(
            title=f"v{entry['version']}",
            description=f"Released: {entry['date']}",
            color=discord.Color.blurple()
        )
        for section in ['Changed', 'Added', 'Fixed']:
            items = entry['sections'].get(section)
            if items:
                lines = [f"• {item}" for item in items]
                embed.add_field(name=section, value=_clip_field_lines(lines), inline=False)
        embeds.append(embed)
    return embeds


@bot.command(name="changelog", aliases=['changes', 'whatsnew'])
async def changelog(ctx):
    """Show recent changelog entries (latest 2 versions)."""
    try:
        entries = parse_changelog(max_versions=2)
        if not entries:
            await ctx.send("Changelog could not be loaded.")
            return

        for embed in _build_changelog_embeds(entries):
            await ctx.send(embed=embed)

    except Exception as e:
        logger.error(f"changelog command error: {e}")
        await ctx.send(f"Error loading changelog: {e}")


def _select_radarr_instances(instance) -> tuple[list, str | None]:
    """Configured Radarr instances matching `instance` (a name, display name, or 'all'), or an error message."""
    if not _radarr_services:
        return [], "Radarr is not configured. Please set RADARR_* environment variables."
    target = instance.strip().lower() if isinstance(instance, str) else 'all'
    if target == 'all':
        return _radarr_services, None
    selected = [i for i in _radarr_services if i['name'].lower() == target or i['display'].lower() == target]
    if not selected:
        names = ", ".join([i['name'] for i in _radarr_services])
        disp = ", ".join([i['display'] for i in _radarr_services])
        return [], f"Unknown Radarr instance '{instance}'. Try one of: {names} (display: {disp}) or 'all'."
    return selected, None


async def _radarr_recent_embed(selected: list, days: int, limit: int, title: str) -> discord.Embed | None:
    """Recent downloads from each selected instance, fetched concurrently; None if every instance failed."""
    async def fetch_one(item):
        name = item['display']
        svc: RadarrService = item['service']
        try:
            return name, await svc.get_recent_downloads(days=days, limit=limit)
        except Exception as e:
            return name, {"success": False, "error": str(e)}

    results = await asyncio.gather(*(fetch_one(i) for i in selected))

    embed = discord.Embed(
        title=title,
        description=f"Time window: last {days} day(s).",
        color=discord.Color.purple()
    )
    any_success = False
    for display_name, res in results:
        if res.get("success"):
            any_success = True
            movies = res.get("movies", [])
            if not movies:
                value = "No recent items found."
            else:
                lines = []
                for m in movies[:limit]:
                    title = m.get('title') or 'Untitled'
                    year = m.get('year') or '—'
                    lines.append(f"• {title} ({year})")
                value = "\n".join(lines)
            embed.add_field(name=display_name, value=value, inline=False)
        else:
            err = res.get("error", "Unknown error")
            embed.add_field(name=f"{display_name} (error)", value=f"❌ {err}", inline=False)
    return embed if any_success else None


@bot.command(name="radarr_recent", aliases=["recent_movies", "recent_radarr"])
async def radarr_recent(ctx, instance: str = 'all', days: int = 7, limit: int = 10):
    """Show recently downloaded movies from configured Radarr instance(s).

    Usage:
    - !radarr_recent -> show all instances, last 7 days, max 10 per instance
    - !radarr_recent asian 14 15 -> show 'asian' instance, last 14 days, max 15
    - !radarr_recent all 3 5 -> all instances, last 3 days, max 5 each
    """
    try:
        selected, error = _select_radarr_instances(instance)
        if error:
            await ctx.send(error)
            return

        # Clamp days/limit
        days = max(1, int(days))
        limit = max(1, min(25, int(limit)))

        embed = await _radarr_recent_embed(selected, days, limit, "🎬 Recently Added Movies")
        if embed is None:
            await ctx.send("Could not retrieve recent movies from any Radarr instance.")
            return
        embed.set_footer(text=f"Use {Config.DISCORD_COMMAND_PREFIX}radarr_recent [instance|all] [days] [limit]")
        await ctx.send(embed=embed)
    except Exception as e:
        logger.error(f"radarr_recent command error: {e}")
        await ctx.send(f"Error fetching recent Radarr items: {e}")


@bot.command(name="leave_server", aliases=["leave_guild", "leave"])
@commands.is_owner()
async def leave_server(ctx, guild_id: int | None = None):
    """Owner-only: make the bot leave the current guild or a specified guild by ID."""
    try:
        target_guild = None

        if guild_id is not None:
            target_guild = bot.get_guild(guild_id)
            if target_guild is None:
                await ctx.send(f"I am not in a server with ID `{guild_id}`.")
                return
        else:
            if ctx.guild is None:
                await ctx.send("When used in DMs, provide a guild ID: `leave_server <guild_id>`.")
                return
            target_guild = ctx.guild

        guild_name = target_guild.name
        guild_id_text = str(target_guild.id)

        # Notify target guild before leaving, if possible.
        try:
            if target_guild.system_channel and target_guild.system_channel.permissions_for(target_guild.me).send_messages:
                await target_guild.system_channel.send("Leaving this server by owner request.")
        except Exception:
            pass

        await ctx.send(f"Leaving server: **{guild_name}** (`{guild_id_text}`).")
        logger.warning(f"leave_server command invoked by {ctx.author} ({ctx.author.id}) for guild {guild_name} ({guild_id_text})")
        await target_guild.leave()

    except Exception as e:
        logger.error(f"leave_server command error: {e}")
        await ctx.send(f"Error leaving server: {e}")


@bot.command(name="list_guilds", aliases=["guilds", "servers"])
@commands.is_owner()
async def list_guilds(ctx):
    """Owner-only: list all guilds the bot has joined."""
    try:
        max_message_chars = 1900
        guilds = sorted(list(bot.guilds), key=lambda g: (g.name or "").lower())

        if not guilds:
            await ctx.send("I am not currently in any servers.")
            return

        lines = [f"{i}. {g.name} ({g.id})" for i, g in enumerate(guilds, start=1)]
        chunks = []
        current = ""
        for line in lines:
            candidate = f"{current}\n{line}" if current else line
            if len(candidate) > max_message_chars:
                chunks.append(current)
                current = line
            else:
                current = candidate
        if current:
            chunks.append(current)

        header = f"I am in **{len(guilds)}** server(s):"
        for idx, chunk in enumerate(chunks):
            prefix = f"{header}\n" if idx == 0 else "(continued)\n"
            await ctx.send(f"{prefix}{chunk}")

    except Exception as e:
        logger.error(f"list_guilds command error: {e}")
        await ctx.send(f"Error listing servers: {e}")


@bot.command(name="syncslash", aliases=["sync_slash", "slashsync"])
@commands.is_owner()
async def syncslash(ctx):
    """Owner-only: force resync slash commands and print registered top-level names."""
    if not getattr(Config, 'ENABLE_SLASH_COMMANDS', True):
        await ctx.send("Slash commands are disabled (`ENABLE_SLASH_COMMANDS=false`).")
        return

    try:
        synced_global, synced_guild = await _sync_app_commands_now()
        lines = []
        if synced_guild is not None:
            guild_id = int(getattr(Config, 'SLASH_COMMAND_GUILD_ID', 0) or 0)
            lines.insert(
                0,
                f"Guild sync ({guild_id}): {len(synced_guild)} command(s) -> {_format_synced_top_level_commands(synced_guild)}",
            )
        if synced_global is not None:
            lines.append(
                f"Global sync: {len(synced_global)} command(s) -> {_format_synced_top_level_commands(synced_global)}"
            )
        elif synced_guild is not None:
            lines.append("Global sync skipped (SYNC_GLOBAL_COMMANDS=false).")
        await ctx.send("\n".join(lines))
    except Exception as e:
        logger.error(f"syncslash command error: {e}")
        await ctx.send(f"Slash sync failed: {type(e).__name__}: {e}")


@bot.command(name="clearglobalslash", aliases=["clear_global_slash", "purgeglobalslash"])
@commands.is_owner()
async def clearglobalslash(ctx):
    """Owner-only: one-time purge of global slash registrations in dev-guild mode."""
    if not getattr(Config, 'ENABLE_SLASH_COMMANDS', True):
        await ctx.send("Slash commands are disabled (`ENABLE_SLASH_COMMANDS=false`).")
        return

    guild_id = int(getattr(Config, 'SLASH_COMMAND_GUILD_ID', 0) or 0)
    if guild_id <= 0:
        await ctx.send("Set `SLASH_COMMAND_GUILD_ID` to your dev server first (must be > 0).")
        return

    if bool(getattr(Config, 'SYNC_GLOBAL_COMMANDS', False)):
        await ctx.send("Set `SYNC_GLOBAL_COMMANDS=false` first, then rerun this command.")
        return

    try:
        before_count, after_count, guild_after_count = await _purge_global_commands_once()
        lines = [
            f"Global slash commands before purge: {before_count}",
            f"Global slash commands after purge: {after_count}",
        ]
        if guild_after_count is not None:
            lines.append(f"Guild slash commands resynced: {guild_after_count}")
        lines.append("If duplicates still appear, restart Discord once more to refresh local cache.")
        await ctx.send("\n".join(lines))
    except Exception as e:
        logger.error(f"clearglobalslash command error: {e}")
        await ctx.send(f"Global slash cleanup failed: {type(e).__name__}: {e}")


async def _upgrade(user) -> tuple[bool, str]:
    """Pull new code for the owner-only upgrade command. Restarting is left to the process
    manager (systemd, NSSM, pm2): the caller closes the bot and the manager starts it again."""
    logger.warning(f"upgrade invoked by {user} ({user.id})")
    restart, message = await pull_update(os.path.dirname(os.path.abspath(__file__)))
    if restart:
        message += "\nRestarting now. Back in a few seconds if a process manager is running me."
    return restart, message


@bot.command(name="upgrade", aliases=["update_bot"])
@commands.is_owner()
async def upgrade(ctx):
    """Owner-only: git pull the bot's checkout and restart on new code."""
    async with ctx.typing():
        restart, message = await _upgrade(ctx.author)
    await ctx.send(message)
    if restart:
        await bot.close()


system_group = app_commands.Group(name="system", description="CtrlVee system and information commands")
playback_group = app_commands.Group(name="playback", description="CtrlVee playback controls")
playlist_group = app_commands.Group(name="playlist", description="CtrlVee playlist browsing and search")
queue_group = app_commands.Group(name="queue", description="CtrlVee queue management")
subtitles_group = app_commands.Group(name="subtitles", description="CtrlVee subtitle track controls")
audio_group = app_commands.Group(name="audio", description="CtrlVee audio track controls")
schedule_group = app_commands.Group(name="schedule", description="CtrlVee scheduled playback")
watch_group = app_commands.Group(name="watch", description="CtrlVee watch folder management")
admin_group = app_commands.Group(name="admin", description="CtrlVee owner administration")
request_group = app_commands.Group(name="request", description="CtrlVee media requests")


async def _reply(interaction: discord.Interaction, *args, **kwargs):
    """Send an interaction reply via response or followup, whichever is still open. Returns the message.

    Needed because the schedule-proximity confirmation defers the response while
    it waits on Continue/Cancel, so the eventual result must go through followup.
    """
    if interaction.response.is_done():
        return await interaction.followup.send(*args, **kwargs)
    return (await interaction.response.send_message(*args, **kwargs)).resource


async def _reply_loading(interaction: discord.Interaction, item, text: str) -> None:
    """Reply for an item just played, suggesting shuffle off for an episode."""
    playback_cog = bot.get_cog("PlaybackCommands")
    if not playback_cog:
        await _reply(interaction, text)
        return
    await _defer_if_needed(interaction)  # It asks VLC about shuffle first
    await playback_cog.send_loading(functools.partial(_reply, interaction), interaction.user, item, text)


async def _reply_suggestions(interaction: discord.Interaction, playlist_cog, query: str):
    """Reply to a search that found nothing with likely titles, or an offer to request it.
    Returns the message, None without either."""
    suggestions = await playlist_cog.suggestion_reply(interaction.user.id, query)
    if not suggestions:
        return None
    suggestions["view"].message = await _reply(interaction, **suggestions)
    return suggestions["view"].message


async def _defer_if_needed(interaction: discord.Interaction) -> None:
    """Acknowledge the interaction before slow VLC work.

    Discord drops an interaction that isn't answered within 3 seconds (404 Unknown
    interaction), even if the action itself succeeded. Deferring extends that to
    15 minutes; replies after this must go through _reply.
    """
    if not interaction.response.is_done():
        await interaction.response.defer()


async def _check_room_for_interaction(interaction: discord.Interaction) -> bool:
    """Presence gate for slash commands, after the role check; replies with the reason when denied."""
    playback_cog = bot.get_cog("PlaybackCommands")
    if not playback_cog:
        await _reply(interaction, "Playback controls are unavailable right now.", ephemeral=True)
        return False
    ok, reason = playback_cog._playback_guard(interaction.user, presence_only=True)
    if not ok:
        await _reply(interaction, reason, ephemeral=True)
    return ok


async def _confirm_nearby_schedule_for_interaction(playback_cog, interaction: discord.Interaction, item=None, starts_in: float = 0) -> bool:
    """Defer the interaction, then gate on the schedule-proximity prompt.

    Defers first because building the notice can probe a file's runtime
    (MediaUtils.probe_duration), which may outlast Discord's 3-second deadline.
    """
    await _defer_if_needed(interaction)
    return await playback_cog._confirm_nearby_schedule(interaction.channel, interaction.user, item, starts_in)


async def _check_allowed_roles_for_interaction(interaction: discord.Interaction) -> bool:
    """Return True when the caller has one of ALLOWED_ROLES in guild context."""
    # Role-gated slash commands are guild-only in this migration slice.
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return False

    member: discord.Member = interaction.user
    allowed = Config.ALLOWED_ROLES
    if not allowed:
        await interaction.response.send_message("Command permissions are not configured.", ephemeral=True)
        return False

    member_role_ids = {r.id for r in member.roles}
    member_role_names = {r.name.lower() for r in member.roles}

    for role in allowed:
        if isinstance(role, int) and role in member_role_ids:
            return True
        if isinstance(role, str) and role.lower() in member_role_names:
            return True

    await interaction.response.send_message(
        f"You need one of these roles to use this command: {_format_allowed_roles_for_display(interaction.guild)}",
        ephemeral=True,
    )
    return False


async def _log_no_results_search(
    interaction: discord.Interaction, command_name: str, query: str, message: Optional[discord.Message] = None
) -> None:
    """Log a search that returned no results: the command, query, requester, and guild.

    Posts to SEARCH_LOG_CHANNEL_ID when configured (falling back to the terminal if
    that send fails), otherwise logs to the terminal directly.
    """
    guild_text = f"{interaction.guild.name} ({interaction.guild.id})" if interaction.guild else "DM"
    user_text = f"{interaction.user} ({interaction.user.id})"
    channel_text = f"#{interaction.channel}" if interaction.channel else str(interaction.channel_id)
    message_link = message.jump_url if message else None

    if Config.SEARCH_LOG_CHANNEL_ID:
        try:
            channel = bot.get_channel(Config.SEARCH_LOG_CHANNEL_ID) or await bot.fetch_channel(Config.SEARCH_LOG_CHANNEL_ID)
            embed = discord.Embed(
                title="Search returned no results",
                description=f"`{command_name}` — **{query}**",
                color=discord.Color.orange(),
            )
            embed.add_field(name="User", value=user_text, inline=True)
            embed.add_field(name="Guild", value=guild_text, inline=True)
            embed.add_field(name="Channel", value=channel_text, inline=True)
            if message_link:
                embed.add_field(name="Message", value=f"[Jump]({message_link})", inline=False)
            await channel.send(embed=embed)
            return
        except Exception as e:
            logger.warning(f"Failed to log no-results search to SEARCH_LOG_CHANNEL_ID={Config.SEARCH_LOG_CHANNEL_ID}: {e}")

    logger.info(
        f"No results: command={command_name} query={query!r} user={user_text} guild={guild_text} channel={channel_text}"
        + (f" message={message_link}" if message_link else "")
    )


async def _check_request_channel_for_interaction(interaction: discord.Interaction) -> bool:
    """Return True when movie requests are configured and used in the right channel."""
    if not Config.REQUEST_CHANNEL_ID or not overseerr_service.is_configured():
        await interaction.response.send_message(
            "Requests are not configured on this bot.", ephemeral=True
        )
        return False
    if interaction.channel_id != Config.REQUEST_CHANNEL_ID:
        await interaction.response.send_message(
            f"Please use this command in <#{Config.REQUEST_CHANNEL_ID}>.", ephemeral=True
        )
        return False
    return True


def _build_movie_request_embed(candidate: dict, *, title_prefix: str = "", description: Optional[str] = None) -> discord.Embed:
    year_text = f" ({candidate['year']})" if candidate.get('year') else ""
    embed = discord.Embed(
        title=f"{title_prefix}{candidate['title']}{year_text}",
        description=description if description is not None else (candidate.get('overview') or "No overview available."),
        color=discord.Color.purple(),
    )
    if candidate.get('poster_path'):
        embed.set_thumbnail(url=f"https://image.tmdb.org/t/p/w500{candidate['poster_path']}")
    return embed


class MovieRequestSelect(discord.ui.Select):
    def __init__(self, candidates: list[dict], requester: discord.abc.User, media_type: str = "movie"):
        self.candidates_by_value = {str(c['tmdb_id']): c for c in candidates}
        self.requester = requester
        self.media_type = media_type
        options = [
            discord.SelectOption(
                label=f"{c['title']} ({c['year']})" if c.get('year') else c['title'],
                value=str(c['tmdb_id']),
                description=(c.get('overview') or "")[:100] or None,
            )
            for c in candidates
        ]
        super().__init__(placeholder=f"Select the correct {_request_noun(media_type)}...", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.requester.id:
            await interaction.response.send_message("Only the person who ran this command can pick a result.", ephemeral=True)
            return

        candidate = self.candidates_by_value[self.values[0]]

        existing = movie_request_tracker.find_blocking_request(candidate['tmdb_id'], self.media_type)
        if existing:
            label = STATUS_LABELS[5] if existing.get("status") == "available" else existing.get("status", "pending").title()
            duplicate_embed = _build_movie_request_embed(
                candidate, title_prefix="ℹ️ Already requested: ",
                description=f"Requested by {existing.get('requested_by_name', 'someone')} — status: {label}. Use `/request status` for the latest.\n\n{candidate.get('overview') or ''}",
            )
            await interaction.response.edit_message(embed=duplicate_embed, view=None)
            self.view.stop()
            return

        submitting_embed = _build_movie_request_embed(candidate, title_prefix="Submitting request: ")
        await interaction.response.edit_message(embed=submitting_embed, view=None)

        result = await overseerr_service.request_media(candidate['tmdb_id'], self.media_type)
        if result.get("success"):
            movie_request_tracker.add_request({
                "tmdb_id": candidate['tmdb_id'],
                "media_type": self.media_type,
                "title": candidate['title'],
                "year": candidate.get('year'),
                "overview": candidate.get('overview') or "",
                "poster_path": candidate.get('poster_path'),
                "overseerr_request_id": result.get("request_id"),
                "overseerr_media_id": result.get("media_id"),
                "requested_by_id": self.requester.id,
                "requested_by_name": str(self.requester),
                "requested_at": datetime.now(timezone.utc).isoformat(),
                "status": "pending",
                "notified_at": None,
            })
            confirmed_embed = _build_movie_request_embed(
                candidate, title_prefix="✅ Requested: ",
                description=f"Requested by {self.requester.mention}. You'll be notified here once it's available.\n\n{candidate.get('overview') or ''}",
            )
            await interaction.edit_original_response(embed=confirmed_embed)
        else:
            failed_embed = _build_movie_request_embed(
                candidate,
                title_prefix="ℹ️ Nothing new to request: " if result.get("nothing_to_request") else "❌ Request failed: ",
                description=result.get("error", "Unknown error"),
            )
            await interaction.edit_original_response(embed=failed_embed)

        self.view.stop()


class MovieRequestSelectView(discord.ui.View):
    def __init__(self, candidates: list[dict], requester: discord.abc.User, media_type: str = "movie"):
        super().__init__(timeout=60)
        self.message: Optional[discord.Message] = None
        self.requester = requester
        self.add_item(MovieRequestSelect(candidates, requester, media_type))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.requester.id:
            await interaction.response.send_message("Only the person who ran this command can cancel it.", ephemeral=True)
            return
        # Discord can't turn a public message ephemeral after the fact, so instead of
        # leaving "Request cancelled." visible to everyone, remove the public message
        # entirely and privately ack only the person who cancelled.
        await interaction.response.send_message("Request cancelled.", ephemeral=True)
        try:
            await interaction.message.delete()
        except Exception:
            pass
        self.stop()

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        try:
            await self.message.delete()
        except Exception:
            pass


async def _request_picker(title: str, user: discord.abc.User, media_type: str) -> Optional[dict]:
    """send() arguments to pick which TMDB match of `title` to request; None when TMDB has none."""
    search = tmdb_service.search_tv if media_type == "tv" else tmdb_service.search_movies
    candidates = await asyncio.to_thread(search, title)
    without_year = re.sub(r"\s+\(?(19|20)\d{2}\)?\s*$", "", title)
    if not candidates and without_year != title:  # TMDB doesn't match "Inception 2010"
        candidates = await asyncio.to_thread(search, without_year)
    if not candidates:
        return None
    embed = discord.Embed(
        title=f"Which {_request_noun(media_type)} did you mean?",
        description="\n".join(
            f"**{c['title']}**" + (f" ({c['year']})" if c.get('year') else "") for c in candidates
        ),
        color=discord.Color.blue(),
    )
    return {"embed": embed, "view": MovieRequestSelectView(candidates, user, media_type)}


class RequestOfferView(discord.ui.View):
    """Request buttons under a playlist search that found nothing. The title is picked in the
    request channel, like with /request: here when this is it, else posted there and linked."""

    def __init__(self, requester_id: int, query: str):
        super().__init__(timeout=600)  # Discord lets the bot edit its reply for 15 minutes
        self.requester_id, self.query = requester_id, query
        self.message = None
        self.busy = False

    @discord.ui.button(label="Request movie", emoji="🎬", style=discord.ButtonStyle.primary)
    async def movie(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._request(interaction, "movie")

    @discord.ui.button(label="Request series", emoji="📺", style=discord.ButtonStyle.primary)
    async def series(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._request(interaction, "tv")

    async def _request(self, interaction: discord.Interaction, media_type: str) -> None:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("Only the person who searched can use this. You can request titles with `/request`.", ephemeral=True)
            return
        if not await _check_allowed_roles_for_interaction(interaction):
            return
        await interaction.response.defer()
        if self.busy:  # A second click while the first is looking it up
            return
        self.busy = True
        try:
            here = interaction.channel_id == Config.REQUEST_CHANNEL_ID
            channel = None
            if not here:
                channel = bot.get_channel(Config.REQUEST_CHANNEL_ID) or await bot.fetch_channel(Config.REQUEST_CHANNEL_ID)
                if not channel.permissions_for(interaction.user).view_channel:
                    await interaction.followup.send("Requests are made in a channel you can't see. Ask an admin for access.", ephemeral=True)
                    return
            picker = await _request_picker(self.query, interaction.user, media_type)
            if not picker:
                await interaction.followup.send(
                    f"TMDB has no {_request_noun(media_type)} by that name either. Check the spelling, then use "
                    f"`/request {media_type}` in <#{Config.REQUEST_CHANNEL_ID}>.", ephemeral=True)
                return
            if here:
                picker["view"].message = await interaction.edit_original_response(**picker)
            else:
                picker["view"].timeout = 300  # They have to get there first
                message = await channel.send(content=interaction.user.mention, **picker)
                picker["view"].message = message
                embed = discord.Embed(title="📨 Almost there", description=f"Pick the right title in {message.jump_url} to finish your request.", color=discord.Color.blurple())
                await interaction.edit_original_response(embed=embed, view=None)
            self.stop()
        except discord.HTTPException:
            logger.exception("Offering a request after a search failed")
            await interaction.followup.send(f"I couldn't start the request. Use `/request {media_type}` in <#{Config.REQUEST_CHANNEL_ID}>.", ephemeral=True)
        finally:
            self.busy = False

    async def on_timeout(self) -> None:
        if self.message is not None:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


def _request_offer(requester_id: int, query: str) -> Optional[dict]:
    """send() arguments offering to request a title the playlist doesn't have; None when requests are off."""
    if not Config.REQUEST_CHANNEL_ID or not overseerr_service.is_configured():
        return None
    embed = discord.Embed(
        title="🔍 Not in the playlist",
        description=f"Nothing matches *{discord.utils.escape_markdown(query[:100])}*. Want to request it?",
        color=discord.Color.blurple(),
    )
    return {"embed": embed, "view": RequestOfferView(requester_id, query)}


def _build_system_help_embed() -> discord.Embed:
    prefix = Config.DISCORD_COMMAND_PREFIX
    embed = discord.Embed(
        title="CtrlVee Slash Commands",
        description="V2 migration in progress. Use these slash commands now. Run `/help` to see this list anytime.",
        color=discord.Color.blue(),
    )
    embed.add_field(
        name="Available /system commands",
        value=(
            "• `/system help`\n"
            "• `/system version`\n"
            "• `/system status`\n"
            "• `/system privacy`\n"
            "• `/system changelog`\n"
            "• `/system sync` (owner only)\n"
            "• `/system clear-global-slash` (owner only)"
        ),
        inline=False,
    )
    embed.add_field(
        name="Available /playback commands",
        value=(
            "• `/playback play`\n"
            "• `/playback pause`\n"
            "• `/playback stop`\n"
            "• `/playback restart`\n"
            "• `/playback rewind`\n"
            "• `/playback forward`\n"
            "• `/playback seek`\n"
            "• `/playback next`\n"
            "• `/playback previous`\n"
            "• `/playback play-item`\n"
            "• `/playback status`\n"
            "• `/playback speed`\n"
            "• `/playback shuffle`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Available /playlist commands",
        value=(
            "• `/playlist list`\n"
            "• `/playlist search`\n"
            "• `/playlist play-search`\n"
            "• `/playlist genre`\n"
            "• `/playlist roulette`\n"
            "• `/playlist radarr-recent`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Available /queue commands",
        value=(
            "• `/queue add-next`\n"
            "• `/queue status`\n"
            "• `/queue clear`\n"
            "• `/queue remove`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Available /subtitles commands",
        value=(
            "• `/subtitles list`\n"
            "• `/subtitles set`\n"
            "• `/subtitles next`\n"
            "• `/subtitles previous`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Available /audio commands",
        value=(
            "• `/audio list`\n"
            "• `/audio set`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Available /schedule commands",
        value=(
            "• `/schedule add`\n"
            "• `/schedule list`\n"
            "• `/schedule remove`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Available /watch commands",
        value="• `/watch add`\n• `/watch remove`",
        inline=False,
    )
    embed.add_field(
        name="Available /request commands",
        value=(
            "• `/request movie`\n"
            "• `/request tv`\n"
            "• `/request status`\n"
            "• `/request clear`"
        ),
        inline=False,
    )
    embed.add_field(name="Watch leaderboard", value="• `/stats`\n• `/history [user]`\n• `/watched [user]`\n• `/wrapped [user] [period]`\n• `/server-wrapped [period]`", inline=False)
    if getattr(Config, 'ENABLE_PREFIX_COMMANDS', True):
        embed.add_field(
            name="Prefix mode",
            value=f"Prefix commands are still enabled during migration (prefix: `{prefix}`).",
            inline=False,
        )
    else:
        embed.add_field(
            name="Prefix mode",
            value="Prefix commands are disabled. Message Content Intent is not required.",
            inline=False,
        )
    return embed


@system_group.command(name="help", description="Show available CtrlVee slash system commands")
async def system_help(interaction: discord.Interaction):
    await interaction.response.send_message(embed=_build_system_help_embed())


@bot.tree.command(name="help", description="Show available CtrlVee commands")
async def root_help(interaction: discord.Interaction):
    await interaction.response.send_message(embed=_build_system_help_embed())


@bot.tree.command(name="stats", description="Show the watch leaderboard")
@app_commands.guild_only()
async def root_stats(interaction: discord.Interaction):
    # A fresh poster grid downloads posters, which can take longer than Discord's 3 s reply window
    await interaction.response.defer()
    await interaction.followup.send(**await build_stats_message(stats_service))


@bot.tree.command(name="history", description="List everything someone watched, newest first")
@app_commands.describe(user="Whose history (default: you)")
@app_commands.guild_only()
async def root_history(interaction: discord.Interaction, user: Optional[discord.Member] = None):
    await interaction.response.send_message(**build_history_message(stats_service, user or interaction.user))


@bot.tree.command(name="watched", description="Show someone's latest titles as a poster grid")
@app_commands.describe(user="Whose titles (default: you)")
@app_commands.guild_only()
async def root_watched(interaction: discord.Interaction, user: Optional[discord.Member] = None):
    # Poster lookups and downloads can outlast Discord's 3 s reply window
    await interaction.response.defer()
    await interaction.followup.send(**await build_watched_message(stats_service, user or interaction.user, tmdb_service))


async def _wrapped_period_autocomplete(interaction: discord.Interaction, current: str):
    # Suggestions only: a typed year or month (2026, 2026-12) works too
    return [app_commands.Choice(name=c, value=c) for c in PERIOD_CHOICES if current.lower() in c.lower()]


@bot.tree.command(name="wrapped", description="Show someone's watch recap: all time, a year or a month")
@app_commands.describe(user="Whose recap (default: you)", period="Pick one, or type a year (2026) or month (2026-12). Default: all time")
@app_commands.autocomplete(period=_wrapped_period_autocomplete)
@app_commands.guild_only()
async def root_wrapped(interaction: discord.Interaction, user: Optional[discord.Member] = None, period: Optional[str] = None):
    try:
        period = parse_period(period)
    except ValueError:
        await interaction.response.send_message(PERIOD_ERROR, ephemeral=True)
        return
    # Poster lookups and downloads can outlast Discord's 3 s reply window
    await interaction.response.defer()
    await interaction.followup.send(
        **await build_wrapped_message(stats_service, user or interaction.user, tmdb_service, genre_service, period)
    )


@bot.tree.command(name="server-wrapped", description="Show the whole server's watch recap: all time, a year or a month")
@app_commands.describe(period="Pick one, or type a year (2026) or month (2026-12). Default: all time")
@app_commands.autocomplete(period=_wrapped_period_autocomplete)
@app_commands.guild_only()
async def root_server_wrapped(interaction: discord.Interaction, period: Optional[str] = None):
    try:
        period = parse_period(period)
    except ValueError:
        await interaction.response.send_message(PERIOD_ERROR, ephemeral=True)
        return
    await interaction.response.defer()
    await interaction.followup.send(
        **await build_server_wrapped_message(stats_service, interaction.guild.name, tmdb_service, genre_service, period)
    )


@system_group.command(name="version", description="Show CtrlVee version and configuration summary")
async def system_version(interaction: discord.Interaction):
    embed = discord.Embed(
        title="CtrlVee Version",
        color=discord.Color.blue()
    )
    embed.add_field(name="Version", value=__version__, inline=True)
    embed.add_field(name="Items Per Page", value=str(Config.ITEMS_PER_PAGE), inline=True)
    embed.add_field(name="TMDB", value=("Configured" if Config.TMDB_API_KEY else "Not Configured"), inline=True)
    if getattr(Config, 'PRIVACY_POLICY_URL', '').strip():
        embed.add_field(name="Privacy Policy", value=f"<{Config.PRIVACY_POLICY_URL}>", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@system_group.command(name="status", description="Show bot health and host machine stats")
async def system_status(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)  # VLC can take a few seconds to answer
    await interaction.followup.send(embed=await _build_system_status_embed(), ephemeral=True)


@system_group.command(name="privacy", description="Show privacy and data handling statement")
async def system_privacy(interaction: discord.Interaction):
    await interaction.response.send_message(embed=_build_privacy_embed(), ephemeral=True)


@system_group.command(name="changelog", description="Show recent changelog entries")
async def system_changelog(interaction: discord.Interaction):
    entries = parse_changelog(max_versions=2)
    if not entries:
        await interaction.response.send_message("Changelog could not be loaded.", ephemeral=True)
        return

    first = True
    for embed in _build_changelog_embeds(entries):
        if first:
            await interaction.response.send_message(embed=embed, ephemeral=True)
            first = False
        else:
            await interaction.followup.send(embed=embed, ephemeral=True)


@playlist_group.command(name="radarr-recent", description="Show recently downloaded movies from Radarr")
@app_commands.describe(
    instance="Radarr instance name or 'all'",
    days="Lookback window in days",
    limit="Maximum items per instance",
)
async def playlist_radarr_recent(
    interaction: discord.Interaction,
    instance: str = 'all',
    days: app_commands.Range[int, 1, 365] = 7,
    limit: app_commands.Range[int, 1, 25] = 10,
):
    selected, error = _select_radarr_instances(instance)
    if error:
        await interaction.response.send_message(error)
        return

    await interaction.response.defer(thinking=True)
    embed = await _radarr_recent_embed(selected, days, limit, "Recently Added Movies")
    if embed is None:
        await interaction.followup.send("Could not retrieve recent movies from any Radarr instance.")
        return
    await interaction.followup.send(embed=embed)


@system_group.command(name="sync", description="Owner only: force resync slash commands")
async def system_sync(interaction: discord.Interaction):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    if not getattr(Config, 'ENABLE_SLASH_COMMANDS', True):
        await interaction.response.send_message(
            "Slash commands are disabled (`ENABLE_SLASH_COMMANDS=false`).",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        synced_global, synced_guild = await _sync_app_commands_now()
        lines = []
        if synced_guild is not None:
            guild_id = int(getattr(Config, 'SLASH_COMMAND_GUILD_ID', 0) or 0)
            lines.insert(
                0,
                f"Guild sync ({guild_id}): {len(synced_guild)} command(s) -> {_format_synced_top_level_commands(synced_guild)}",
            )
        if synced_global is not None:
            lines.append(
                f"Global sync: {len(synced_global)} command(s) -> {_format_synced_top_level_commands(synced_global)}"
            )
        elif synced_guild is not None:
            lines.append("Global sync skipped (SYNC_GLOBAL_COMMANDS=false).")
        await interaction.followup.send("\n".join(lines), ephemeral=True)
    except Exception as e:
        logger.error(f"/system sync command error: {e}")
        await interaction.followup.send(f"Slash sync failed: {type(e).__name__}: {e}", ephemeral=True)


@system_group.command(name="clear-global-slash", description="Owner only: one-time purge of global slash registrations")
async def system_clear_global_slash(interaction: discord.Interaction):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    if not getattr(Config, 'ENABLE_SLASH_COMMANDS', True):
        await interaction.response.send_message(
            "Slash commands are disabled (`ENABLE_SLASH_COMMANDS=false`).",
            ephemeral=True,
        )
        return

    guild_id = int(getattr(Config, 'SLASH_COMMAND_GUILD_ID', 0) or 0)
    if guild_id <= 0:
        await interaction.response.send_message(
            "Set `SLASH_COMMAND_GUILD_ID` to your dev server first (must be > 0).",
            ephemeral=True,
        )
        return

    if bool(getattr(Config, 'SYNC_GLOBAL_COMMANDS', False)):
        await interaction.response.send_message(
            "Set `SYNC_GLOBAL_COMMANDS=false` first, then rerun this command.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        before_count, after_count, guild_after_count = await _purge_global_commands_once()
        lines = [
            f"Global slash commands before purge: {before_count}",
            f"Global slash commands after purge: {after_count}",
        ]
        if guild_after_count is not None:
            lines.append(f"Guild slash commands resynced: {guild_after_count}")
        lines.append("If duplicates still appear, restart Discord once more to refresh local cache.")
        await interaction.followup.send("\n".join(lines), ephemeral=True)
    except Exception as e:
        logger.error(f"/system clear-global-slash command error: {e}")
        await interaction.followup.send(f"Global slash cleanup failed: {type(e).__name__}: {e}", ephemeral=True)


@playback_group.command(name="play", description="Start or resume playback")
async def playback_play(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    if vlc.play():
        await interaction.response.send_message("Playback resumed.")
    else:
        await interaction.response.send_message("Could not start playback.")


@playback_group.command(name="pause", description="Pause playback")
async def playback_pause(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    if vlc.pause():
        await interaction.response.send_message("Playback paused.")
    else:
        await interaction.response.send_message("Could not pause playback.")


@playback_group.command(name="stop", description="Stop playback")
async def playback_stop(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    if vlc.stop():
        await interaction.response.send_message("Playback stopped.")
    else:
        await interaction.response.send_message("Could not stop playback.")


@playback_group.command(name="restart", description="Restart current item from beginning")
async def playback_restart(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    if vlc.seek("0"):
        await interaction.response.send_message("Restarted current item.")
    else:
        await interaction.response.send_message("Could not restart current item.")


@playback_group.command(name="rewind", description="Rewind playback")
@app_commands.describe(seconds="Number of seconds to rewind")
async def playback_rewind(interaction: discord.Interaction, seconds: app_commands.Range[int, 1, 3600] = 10):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    if vlc.seek(f"-{seconds}"):
        await interaction.response.send_message(f"Rewound {seconds} seconds.")
    else:
        await interaction.response.send_message("Could not rewind playback.")


@playback_group.command(name="forward", description="Fast forward playback")
@app_commands.describe(seconds="Number of seconds to fast forward")
async def playback_forward(interaction: discord.Interaction, seconds: app_commands.Range[int, 1, 3600] = 10):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    if vlc.seek(f"+{seconds}"):
        await interaction.response.send_message(f"Fast forwarded {seconds} seconds.")
    else:
        await interaction.response.send_message("Could not fast forward playback.")


@playback_group.command(name="seek", description="Jump to a timestamp in the current item")
@app_commands.describe(timestamp="h:mm:ss, mm:ss or seconds, e.g. 1:23:45")
async def playback_seek(interaction: discord.Interaction, timestamp: str):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    ok, message = vlc.seek_to(timestamp)
    await interaction.response.send_message(message, ephemeral=not ok)


@playback_group.command(name="next", description="Play next track")
async def playback_next(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if playback_cog:
        ok, reason = playback_cog._playback_guard(interaction.user)
        if not ok:
            await interaction.response.send_message(reason, ephemeral=True)
            return
        if not await _confirm_nearby_schedule_for_interaction(playback_cog, interaction):
            return

    if vlc.next():
        await _reply(interaction, "Skipped to next track.")
    else:
        await _reply(interaction, "Could not skip to next track.")


@playback_group.command(name="previous", description="Play previous track")
async def playback_previous(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if playback_cog:
        ok, reason = playback_cog._playback_guard(interaction.user)
        if not ok:
            await interaction.response.send_message(reason, ephemeral=True)
            return
        if not await _confirm_nearby_schedule_for_interaction(playback_cog, interaction):
            return

    if vlc.previous():
        await _reply(interaction, "Jumped to previous track.")
    else:
        await _reply(interaction, "Could not jump to previous track.")


@playback_group.command(name="play-item", description="Play an item by playlist number")
@app_commands.describe(number="1-based playlist item number")
async def playback_play_num(interaction: discord.Interaction, number: app_commands.Range[int, 1, 99999]):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if playback_cog:
        ok, reason = playback_cog._playback_guard(interaction.user)
        if not ok:
            await interaction.response.send_message(reason)
            return
        if not await _confirm_nearby_schedule_for_interaction(playback_cog, interaction, playback_cog._playlist_leaf(number)):
            return

    playlist = vlc.get_playlist()
    if not playlist:
        await _reply(interaction, "Could not access VLC playlist.")
        return

    items = playlist.findall('.//leaf')
    if not items:
        await _reply(interaction, "Playlist is empty.")
        return

    if number > len(items):
        await _reply(interaction, f"Invalid playlist number. Playlist has {len(items)} item(s).")
        return

    item = items[number - 1]
    item_id = item.get('id')
    if not item_id or not vlc.play_item(item_id):
        await _reply(interaction, "Could not start playback for that item.")
        return
    if playback_cog:
        playback_cog._seat_playback_owner(interaction.user, item_id)

    pretty = MediaUtils.clean_filename_for_display(item.get('name', ''), max_length=120)
    await _reply_loading(interaction, item, f"Loading item #{number}: {pretty}")


@playback_group.command(name="status", description="Show current playback status")
async def playback_status(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    # This can make one or two blocking VLC HTTP calls (each up to a 5s timeout)
    # before it has anything to send back — defer so a slow/unresponsive VLC
    # doesn't blow past Discord's 3s interaction window ("Unknown interaction").
    await interaction.response.defer(thinking=True)

    playback_cog = bot.get_cog("PlaybackCommands")
    if playback_cog and hasattr(playback_cog, 'get_status_embed'):
        try:
            embed = await playback_cog.get_status_embed()
            if embed:
                await interaction.followup.send(embed=embed)
                return
        except Exception as e:
            logger.debug(f"Slash /playback status embed fallback: {e}")

    status = vlc.get_status()
    if status is None:
        await interaction.followup.send("Could not read VLC status.")
        return
    state = status.find('state').text if status.find('state') is not None else 'unknown'
    await interaction.followup.send(f"Current VLC state: {state}")


async def _run_playlist_cleanup(interaction: discord.Interaction, source: str) -> None:
    """Shared owner-only playlist cleanup handler for slash commands."""
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        result = await asyncio.to_thread(vlc.remove_missing_playlist_items)
        removed = int(result.get('removed', 0))
        items = result.get('items', []) or []
        if removed == 0:
            await interaction.followup.send("Playlist cleanup complete: no missing files detected.", ephemeral=True)
            return

        max_list = 10
        listed = items[:max_list]
        more = removed - len(listed)
        lines = []
        for it in listed:
            nm = it.get('name') or '<unknown>'
            lines.append(f"• {MediaUtils.clean_filename_for_display(nm)}")
        if more > 0:
            lines.append(f"… and {more} more")

        embed = discord.Embed(
            title="Playlist Cleanup",
            description=f"Removed {removed} missing file(s) from the playlist:\n\n" + "\n".join(lines),
            color=discord.Color.orange(),
        )
        embed.set_footer(text="Cleanup tool")
        await interaction.followup.send(embed=embed, ephemeral=True)
    except Exception as e:
        logger.error(f"{source} error: {e}")
        await interaction.followup.send(f"Cleanup failed: {e}", ephemeral=True)


def _parse_speed_target(target: str | None) -> float | None:
    if target is None:
        return None
    t = target.strip().lower()
    if t in ('status', 'show', 'current'):
        return None
    if t in ('1.5', '1.5x', '15', 'fast', 'up'):
        return 1.5
    if t in ('1', '1.0', 'normal', 'default', 'reset', 'norm'):
        return 1.0
    try:
        return float(t.rstrip('x'))
    except Exception:
        return None


@playback_group.command(name="speed", description="Show or set playback speed")
@app_commands.describe(target="Leave blank or use status to show speed; set to 1.5 or normal to change it")
async def playback_speed(interaction: discord.Interaction, target: str | None = None):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    # Every path below can make a blocking VLC HTTP call (up to a 5s timeout);
    # defer so a slow/unresponsive VLC doesn't blow past Discord's 3s window.
    await interaction.response.defer(thinking=True)

    target_text = target.strip().lower() if target is not None else None
    if target_text is None or target_text in {"status", "show", "current"}:
        status = vlc.get_status()
        if status is None:
            await interaction.followup.send("Could not access VLC status.")
            return

        rate_elem = status.find('rate')
        rate_val = None
        if rate_elem is not None and rate_elem.text:
            try:
                rate_val = float(rate_elem.text.strip())
            except Exception:
                rate_val = None

        if rate_val is not None:
            await interaction.followup.send(f"Current playback rate: {rate_val:.2f}x")
        else:
            await interaction.followup.send("Current playback rate is unknown.")
        return

    rate = _parse_speed_target(target)
    if rate is None:
        await interaction.followup.send(
            "Invalid speed. Leave it blank or use status to check, or provide a number like 1.5 or preset normal.",
        )
        return

    if not await _check_room_for_interaction(interaction):
        return

    ok = vlc.set_rate(rate)
    if ok:
        if rate == 1.0:
            await interaction.followup.send("Playback speed reset to normal (1.0x).")
        else:
            await interaction.followup.send(f"Playback speed set to {rate}x.")
    else:
        await interaction.followup.send(f"Failed to set playback speed to {rate}x.")


@playback_group.command(name="shuffle", description="Manage shuffle mode")
@app_commands.describe(action="Choose on, off, toggle, or status")
@app_commands.choices(action=[
    app_commands.Choice(name="status", value="status"),
    app_commands.Choice(name="toggle", value="toggle"),
    app_commands.Choice(name="on", value="on"),
    app_commands.Choice(name="off", value="off"),
])
async def playback_shuffle(interaction: discord.Interaction, action: str = "status"):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    current = vlc.get_shuffle_state()
    if action == "status":
        await interaction.response.send_message(f"Shuffle is currently {'enabled' if current else 'disabled'}.")
        return

    if not await _check_room_for_interaction(interaction):
        return

    if action == "on":
        if current:
            await interaction.response.send_message("Shuffle is already enabled.")
            return

        ok = vlc.toggle_shuffle() is not None
        if ok and vlc.get_shuffle_state():
            await interaction.response.send_message("Shuffle enabled.")
        else:
            await interaction.response.send_message("Could not enable shuffle.")
        return

    if action == "off":
        if not current:
            await interaction.response.send_message("Shuffle is already disabled.")
            return

        ok = vlc.toggle_shuffle() is not None
        if ok and not vlc.get_shuffle_state():
            await interaction.response.send_message("Shuffle disabled.")
        else:
            await interaction.response.send_message("Could not disable shuffle.")
        return

    if action != "toggle":
        await interaction.response.send_message("Invalid shuffle action. Use status, toggle, on, or off.")
        return

    ok = vlc.toggle_shuffle() is not None
    if not ok:
        await interaction.response.send_message("Could not toggle shuffle.")
        return

    new_state = vlc.get_shuffle_state()
    if new_state == current:
        await interaction.response.send_message("Shuffle toggle command sent, but state did not change.")
    else:
        await interaction.response.send_message(
            f"Shuffle {'enabled' if new_state else 'disabled'}.",
        )


def _human_size(num: int) -> str:
    size = float(max(0, int(num)))
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024.0:
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} PB"


@playlist_group.command(name="list", description="Show playlist with interactive pagination")
async def playlist_list(interaction: discord.Interaction):
    await _defer_if_needed(interaction)
    items = vlc.get_playlist()
    leaves = items.findall('.//leaf') if items is not None else []
    if not leaves:
        await _reply(interaction, "Playlist is empty.")
        return

    view = PlaylistView(leaves, items_per_page=Config.ITEMS_PER_PAGE)
    embed = view.build_embed()
    size_bytes = watch_service.get_total_media_size() if watch_service else 0
    footer = embed.footer.text or ""
    embed.set_footer(text=f"{footer} | Media Library Size: {_human_size(size_bytes)}")
    await _reply(interaction, embed=embed, view=view)


@playlist_group.command(name="search", description="Search for items in playlist")
@app_commands.describe(query="Search text")
async def playlist_search(interaction: discord.Interaction, query: str):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playlist_cog = bot.get_cog("PlaylistCommands")
    if not playlist_cog or not hasattr(playlist_cog, '_search_items'):
        await _reply(interaction, "Playlist search is unavailable right now.")
        return

    await _defer_if_needed(interaction)
    results = playlist_cog._search_items(query)
    embed = discord.Embed(
        title="Search Results",
        description=f"Search query: '{query}'",
        color=discord.Color.blue(),
    )

    if not results:
        embed.add_field(name="No Results", value="No matches found in the playlist", inline=False)
        reply = await _reply_suggestions(interaction, playlist_cog, query) or await _reply(interaction, embed=embed)
        await _log_no_results_search(interaction, "/playlist search", query, message=reply)
        return

    pages = playlist_cog._build_search_pages(results)
    first_page = pages[0] if pages else []
    embed.add_field(
        name=f"Found {len(results)} matches • Page 1/{max(1, len(pages))}",
        value="\n".join(first_page) if first_page else "No matches found in the playlist",
        inline=False,
    )
    shown = len(first_page)
    if shown:
        embed.set_footer(text=f"Use /playback play-item to play an item • Showing 1-{shown} of {len(results)}")
    else:
        embed.set_footer(text="Use /playback play-item to play an item")

    if len(pages) > 1:
        view = SearchResultsView(query=query, pages=pages, total_matches=len(results))
        await _reply(interaction, embed=embed, view=view)
    else:
        await _reply(interaction, embed=embed)


@playlist_group.command(name="play-search", description="Search and play an item from the playlist")
@app_commands.describe(query="Search text")
async def playlist_play_search(interaction: discord.Interaction, query: str):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if playback_cog:
        ok, reason = playback_cog._playback_guard(interaction.user)
        if not ok:
            await interaction.response.send_message(reason)
            return

    playlist_cog = bot.get_cog("PlaylistCommands")
    if not playlist_cog or not hasattr(playlist_cog, '_search_items'):
        await _reply(interaction, "Playlist search is unavailable right now.", ephemeral=True)
        return

    await _defer_if_needed(interaction)
    results = playlist_cog._search_items(query)
    if not results:
        reply = await _reply_suggestions(interaction, playlist_cog, query) or await _reply(interaction, "No matches found in playlist.", ephemeral=True)
        await _log_no_results_search(interaction, "/playlist play-search", query, message=reply)
        return

    # Single match: check against its runtime. Multiple: the pick isn't known yet,
    # so fall back to the fixed proximity window.
    # A single match is checked against its runtime here; with several, the picker
    # checks whichever one gets picked.
    if len(results) == 1 and playback_cog and not await _confirm_nearby_schedule_for_interaction(
        playback_cog, interaction, results[0][1]
    ):
        return

    if len(results) == 1:
        playlist_num, item = results[0]
        item_id = item.get('id')
        if not item_id or not vlc.play_item(item_id):
            await _reply(interaction, "Could not play the selected item.", ephemeral=True)
            return
        if playback_cog:
            playback_cog._seat_playback_owner(interaction.user, item_id)
        pretty = MediaUtils.clean_filename_for_display(item.get('name', ''), max_length=120)
        await _reply_loading(interaction, item, f"Loading item #{playlist_num}: {pretty}")
        if playback_cog and hasattr(playback_cog, '_announce_now_playing'):
            try:
                await playback_cog._announce_now_playing('command', item, playlist_num)
            except Exception as e:
                logger.debug(f"Slash /playlist play-search announcement fallback: {e}")
        return

    # Multiple results: show a dropdown picker via PlaySearchView
    view = playlist_cog.make_play_search_view(interaction.user.id, results)
    embed = discord.Embed(
        title="Play Search Results",
        description=f"**{len(results)} matches** for *{query}* — pick an item to play.",
        color=discord.Color.blurple(),
    )
    shown = results[:playlist_cog.SEARCH_PICKER_CAP]  # must match the dropdown's cap
    preview_lines = []
    for playlist_num, item in shown:
        name = MediaUtils.clean_filename_for_display(item.get('name', ''), max_length=60)
        preview_lines.append(f"`#{playlist_num}` {name}")
    # Names are capped at 60 chars, so a line is at most ~70: 12 lines fit a 1024-char field
    # and the 25-option cap needs 3 fields at most, well under the 6000-char embed total.
    for start in range(0, len(preview_lines), 12):
        embed.add_field(
            name=f"Top {len(shown)} results" if start == 0 else "\u200b",
            value="\n".join(preview_lines[start:start + 12]),
            inline=False,
        )
    if len(results) > len(shown):
        embed.set_footer(text=f"Showing top {len(shown)} of {len(results)} — refine your query for more")
    else:
        embed.set_footer(text="Select an item from the dropdown below")
    await _reply(interaction, embed=embed, view=view)
    view.message = await interaction.original_response()


@playlist_group.command(name="genre", description="List the playlist's movies in a genre to play or queue next")
@app_commands.describe(genre="A genre, e.g. Comedy. Leave empty to see every genre.")
async def playlist_genre(interaction: discord.Interaction, genre: str = ""):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    playlist_cog = bot.get_cog("PlaylistCommands")
    if not playlist_cog or not playlist_cog.genres:
        await _reply(interaction, "Genre browsing isn't available right now.", ephemeral=True)
        return
    await _defer_if_needed(interaction)
    reply = await playlist_cog.genre_reply(interaction.user.id, genre)
    await _reply(interaction, **reply)
    if "view" in reply:
        reply["view"].message = await interaction.original_response()


@playlist_genre.autocomplete("genre")
async def _playlist_genre_autocomplete(interaction: discord.Interaction, current: str):
    playlist_cog = bot.get_cog("PlaylistCommands")
    if not playlist_cog or not playlist_cog.genres:
        return []
    index = await playlist_cog.genre_index()
    typed = current.strip().lower()
    return [
        # Discord caps choice names and values at 100 characters
        app_commands.Choice(name=f"{genre[:85]} ({len(movies)})", value=genre[:100])
        for genre, movies in sorted(index.items()) if typed in genre.lower()
    ][:25]


@playlist_group.command(name="roulette", description="Pick a random movie from the playlist (no TV episodes)")
@app_commands.describe(genre="Only spin movies in this genre, e.g. Comedy. Leave empty for any movie.")
async def playlist_roulette(interaction: discord.Interaction, genre: str = ""):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    playlist_cog = bot.get_cog("PlaylistCommands")
    if not playlist_cog:
        await _reply(interaction, "Roulette isn't available right now.", ephemeral=True)
        return
    await _defer_if_needed(interaction)
    reply = await playlist_cog.roulette_reply(interaction.user.id, genre)
    await _reply(interaction, **reply)
    if "view" in reply:
        reply["view"].message = await interaction.original_response()


playlist_roulette.autocomplete("genre")(_playlist_genre_autocomplete)


@queue_group.command(name="add-next", description="Queue a playlist item to play next")
@app_commands.describe(number="1-based playlist item number")
async def queue_add_next(interaction: discord.Interaction, number: app_commands.Range[int, 1, 99999]):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if playback_cog:
        ok, reason = playback_cog._playback_guard(interaction.user)
        if not ok:
            await interaction.response.send_message(reason, ephemeral=True)
            return

    await _defer_if_needed(interaction)
    if playback_cog and not await _confirm_nearby_schedule_for_interaction(
        playback_cog, interaction, playback_cog._playlist_leaf(number), await asyncio.to_thread(playback_cog._queue_next_starts_in)
    ):
        return
    playlist = vlc.get_playlist()
    if not playlist:
        await _reply(interaction, "Could not access VLC playlist.")
        return

    items = playlist.findall('.//leaf')
    if not items:
        await _reply(interaction, "Playlist is empty.")
        return

    if number > len(items):
        await _reply(interaction, f"Invalid playlist number. Playlist has {len(items)} item(s).")
        return

    item = items[number - 1]
    item_id = item.get('id')
    item_name = item.get('name', 'Unknown')
    result = vlc.queue_item_next(item_id)
    if not result.get("success"):
        await _reply(interaction, f"Error queuing item: {result.get('error', 'Unknown error')}")
        return

    embed = discord.Embed(title="Item Queued", color=discord.Color.green())
    embed.add_field(
        name="Queued Item",
        value=f"**{item_name}**\nPlaylist position: #{number}",
        inline=False,
    )
    embed.add_field(
        name="Queue Position",
        value=f"#{result['queue_order']} of {result.get('total_queued', 1)} in queue",
        inline=True,
    )
    await _reply(interaction, embed=embed)


@queue_group.command(name="status", description="Show current queue status")
async def queue_status(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    await _defer_if_needed(interaction)
    playback_cog = bot.get_cog("PlaybackCommands")
    if not playback_cog:
        await _reply(interaction, "Queue status isn't available right now.", ephemeral=True)
        return
    await _reply(interaction, **await playback_cog.queue_status_message("`/queue add-next`"))


@queue_group.command(name="clear", description="Clear all queue tracking")
async def queue_clear(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    vlc.clear_queue_tracking()
    embed = discord.Embed(
        title="Queue Cleared",
        description="All queue tracking has been cleared.",
        color=discord.Color.orange(),
    )
    embed.add_field(
        name="Note",
        value="This clears tracking data only. Playlist item positions remain unchanged.",
        inline=False,
    )
    await interaction.response.send_message(embed=embed)


@queue_group.command(name="remove", description="Remove queued item by queue order or #playlist number")
@app_commands.describe(ref="Queue order (e.g. 1) or playlist reference (e.g. #10)")
async def queue_remove(interaction: discord.Interaction, ref: str):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    if not await _check_room_for_interaction(interaction):
        return

    await _defer_if_needed(interaction)
    try:
        if ref.startswith('#'):
            num = int(ref[1:])
            result = vlc.remove_from_queue_by_playlist_number(num)
        else:
            num = int(ref)
            result = vlc.remove_from_queue_by_order(num)
    except ValueError:
        await _reply(
            interaction,
            "Invalid reference. Use a number (queue order) or #<playlist number>.",
        )
        return

    if not result.get('success'):
        await _reply(
            interaction,
            result.get('error', 'Failed to remove from queue.'),
        )
        return

    name = result.get('item_name', 'Unknown')
    embed = discord.Embed(
        title="Removed from Queue",
        description=f"{name} has been removed from the queue.",
        color=discord.Color.red(),
    )
    await _reply(interaction, embed=embed)


@subtitles_group.command(name="list", description="List subtitle tracks")
async def subtitles_list(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    tracks = vlc.get_subtitle_tracks()
    if tracks is None:
        await interaction.response.send_message("Could not retrieve subtitle tracks from VLC.", ephemeral=True)
        return
    if len(tracks) == 0:
        await interaction.response.send_message("No subtitle tracks reported for current media.", ephemeral=True)
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    selected_stream_index = getattr(playback_cog, 'selected_subtitle_stream_index', None) if playback_cog else None
    if selected_stream_index is not None:
        for tr in tracks:
            if tr.get('stream_index') == selected_stream_index:
                tr['selected'] = True
                break

    lines = []
    for i, tr in enumerate(tracks, start=1):
        mark = "✅" if tr.get('selected') else "⚪"
        ui_idx = tr.get('index') or i
        name = tr.get('name') or f"Track {ui_idx}"
        lines.append(f"{mark} **{ui_idx}.** {name}")

    embed = discord.Embed(
        title="Subtitle Tracks",
        description="\n".join(lines[:20]) + ("\n..." if len(lines) > 20 else ""),
        color=discord.Color.blue(),
    )
    selected_track = next((tr for tr in tracks if tr.get('selected')), None)
    if selected_track:
        cur_idx = selected_track.get('index') or selected_track.get('id')
        cur_name = selected_track.get('name') or f"Track {cur_idx}"
        embed.add_field(name="Current", value=f"✅ {cur_name} ({cur_idx})", inline=True)
    else:
        embed.add_field(name="Current", value="⚪ Off", inline=True)
    embed.add_field(name="Usage", value="Use /subtitles set <number|off>", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@subtitles_group.command(name="set", description="Select subtitle track by position, or off")
@app_commands.describe(track="Subtitle position from /subtitles list, or 'off'")
async def subtitles_set(interaction: discord.Interaction, track: str):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    tracks = vlc.get_subtitle_tracks() or []
    playback_cog = bot.get_cog("PlaybackCommands")

    if track.lower() in {"off", "none", "disable", "disabled"}:
        ok = vlc.set_subtitle_track(-1) or vlc.set_subtitle_track(0)
        if not ok:
            await interaction.response.send_message("Failed to disable subtitles.", ephemeral=True)
            return
        if playback_cog:
            setattr(playback_cog, 'selected_subtitle_stream_index', None)
        kept = playback_cog.keep_track('subtitle', sticky_tracks.OFF, tracks) if playback_cog else ""
        await interaction.response.send_message(f"Subtitles disabled.{kept}", ephemeral=True)
        return

    try:
        pos_index = int(track)
    except Exception:
        await interaction.response.send_message("Please provide a number or 'off'.", ephemeral=True)
        return

    if pos_index < 1 or pos_index > len(tracks):
        await interaction.response.send_message(
            f"Position out of range. There are {len(tracks)} subtitle tracks.",
            ephemeral=True,
        )
        return

    tid = None
    stream_idx = None
    selected_track = None
    for tr in tracks:
        if tr.get('index') == pos_index:
            tid = tr.get('id')
            stream_idx = tr.get('stream_index')
            selected_track = tr
            break
    if tid is None:
        selected_track = tracks[pos_index - 1]
        tid = selected_track.get('id')
        stream_idx = selected_track.get('stream_index')

    ok = False
    if stream_idx is not None:
        ok = vlc.set_subtitle_track(stream_idx)
    if not ok and tid is not None:
        ok = vlc.set_subtitle_track(tid)
    if not ok:
        ok = vlc.set_subtitle_track(pos_index - 1) or vlc.set_subtitle_track(pos_index)

    if not ok:
        await interaction.response.send_message("Failed to set subtitle track.", ephemeral=True)
        return

    if playback_cog:
        setattr(
            playback_cog,
            'selected_subtitle_stream_index',
            stream_idx if stream_idx is not None else tid,
        )

    fallback_name = selected_track.get('name') if selected_track else 'Unknown'
    fallback_pos = selected_track.get('index') if selected_track else pos_index
    await interaction.response.send_message(
        f"Selected subtitle {fallback_pos}: {fallback_name}"
        + (playback_cog.keep_track('subtitle', selected_track, tracks) if playback_cog else ""),
        ephemeral=True,
    )


@subtitles_group.command(name="next", description="Switch to next subtitle track")
async def subtitles_next(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if not playback_cog:
        await interaction.response.send_message("Playback commands are not loaded.", ephemeral=True)
        return
    _, message = await playback_cog.cycle_subtitle(1)
    await interaction.response.send_message(message, ephemeral=True)


@subtitles_group.command(name="previous", description="Switch to previous subtitle track")
async def subtitles_previous(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if not playback_cog:
        await interaction.response.send_message("Playback commands are not loaded.", ephemeral=True)
        return
    _, message = await playback_cog.cycle_subtitle(-1)
    await interaction.response.send_message(message, ephemeral=True)


@audio_group.command(name="list", description="List audio tracks")
async def audio_list(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    tracks = vlc.get_audio_tracks()
    if tracks is None:
        await interaction.response.send_message("Could not retrieve audio tracks from VLC.", ephemeral=True)
        return
    if len(tracks) == 0:
        await interaction.response.send_message("No audio tracks reported for current media.", ephemeral=True)
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    selected_stream_index = getattr(playback_cog, 'selected_audio_stream_index', None) if playback_cog else None
    if selected_stream_index is not None:
        for tr in tracks:
            if tr.get('stream_index') == selected_stream_index:
                tr['selected'] = True
                break

    lines = []
    for i, tr in enumerate(tracks, start=1):
        mark = "✅" if tr.get('selected') else "⚪"
        ui_idx = tr.get('index') or i
        name = tr.get('name') or f"Track {ui_idx}"
        lines.append(f"{mark} **{ui_idx}.** {name}")

    embed = discord.Embed(
        title="Audio Tracks",
        description="\n".join(lines[:20]) + ("\n..." if len(lines) > 20 else ""),
        color=discord.Color.blue(),
    )
    selected_track = next((tr for tr in tracks if tr.get('selected')), None)
    if selected_track:
        cur_idx = selected_track.get('index') or selected_track.get('id')
        cur_name = selected_track.get('name') or f"Track {cur_idx}"
        embed.add_field(name="Current", value=f"✅ {cur_name} ({cur_idx})", inline=True)
    else:
        embed.add_field(name="Current", value="⚪ Unknown", inline=True)
    embed.add_field(name="Usage", value="Use /audio set <number>", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@audio_group.command(name="set", description="Select audio track by position")
@app_commands.describe(track="Audio position from /audio list")
async def audio_set(interaction: discord.Interaction, track: app_commands.Range[int, 1, 100]):
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    tracks = vlc.get_audio_tracks() or []
    if not tracks:
        await interaction.response.send_message("No audio tracks found.", ephemeral=True)
        return

    pos_index = int(track)
    if pos_index > len(tracks):
        await interaction.response.send_message(
            f"Position out of range. There are {len(tracks)} audio tracks.",
            ephemeral=True,
        )
        return

    tid = None
    stream_idx = None
    selected_track = None
    for tr in tracks:
        if tr.get('index') == pos_index:
            tid = tr.get('id')
            stream_idx = tr.get('stream_index')
            selected_track = tr
            break
    if tid is None:
        selected_track = tracks[pos_index - 1]
        tid = selected_track.get('id')
        stream_idx = selected_track.get('stream_index')

    ok = False
    if stream_idx is not None:
        ok = vlc.set_audio_track(stream_idx)
    if not ok and tid is not None:
        ok = vlc.set_audio_track(tid)
    if not ok:
        ok = vlc.set_audio_track(pos_index - 1) or vlc.set_audio_track(pos_index)

    if not ok:
        await interaction.response.send_message("Failed to set audio track.", ephemeral=True)
        return

    playback_cog = bot.get_cog("PlaybackCommands")
    if playback_cog:
        setattr(
            playback_cog,
            'selected_audio_stream_index',
            stream_idx if stream_idx is not None else tid,
        )

    fallback_name = selected_track.get('name') if selected_track else 'Unknown'
    fallback_pos = selected_track.get('index') if selected_track else pos_index
    await interaction.response.send_message(
        f"Selected audio {fallback_pos}: {fallback_name}"
        + (playback_cog.keep_track('audio', selected_track, tracks) if playback_cog else ""),
        ephemeral=True,
    )


@schedule_group.command(name="add", description="Schedule a movie or series: type its name, then pick the day and time")
@app_commands.describe(title="Start typing the movie or series name, then pick it from the list")
async def schedule_add(interaction: discord.Interaction, title: str):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    scheduler_cog = bot.get_cog("Scheduler")
    if not scheduler_cog:
        await interaction.response.send_message("Scheduler is unavailable.", ephemeral=True)
        return
    titles = await playlist_titles(scheduler_cog)
    if titles is None:
        await interaction.response.send_message("Could not access VLC playlist.", ephemeral=True)
        return
    found = search_titles(titles, title)
    if len(found) != 1:
        problem = f"{len(found)} titles match that." if found else "Nothing in the playlist matches that."
        await interaction.response.send_message(f"{problem} Pick one from the list that shows while you type.", ephemeral=True)
        return
    await interaction.response.send_modal(ScheduleForm(scheduler_cog, found[0]))


@schedule_add.autocomplete("title")
async def _schedule_title_autocomplete(interaction: discord.Interaction, current: str):
    scheduler_cog = bot.get_cog("Scheduler")
    titles = await playlist_titles(scheduler_cog) if scheduler_cog else None
    return [app_commands.Choice(name=t["label"], value=t["id"]) for t in search_titles(titles or [], current)[:25]]


@schedule_group.command(name="list", description="List upcoming schedules")
async def schedule_list(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    scheduler_cog = bot.get_cog("Scheduler")
    if not scheduler_cog:
        await interaction.response.send_message("Scheduler is unavailable.")
        return

    await _defer_if_needed(interaction)  # the first list after scheduling looks up posters
    await _reply(interaction, **await scheduler_cog.schedule_list_message())


@schedule_group.command(name="remove", description="Pick schedules to remove")
async def schedule_remove(interaction: discord.Interaction):
    if not await _check_allowed_roles_for_interaction(interaction):
        return
    scheduler_cog = bot.get_cog("Scheduler")
    if not scheduler_cog:
        await interaction.response.send_message("Scheduler is unavailable.", ephemeral=True)
        return
    if not scheduler_cog.scheduled:
        await interaction.response.send_message("Nothing scheduled.", ephemeral=True)
        return
    await interaction.response.send_message(view=RemoveView(scheduler_cog), ephemeral=True)


@watch_group.command(name="add", description="Add a watch folder")
@app_commands.describe(path="Absolute or relative directory path")
async def watch_add(interaction: discord.Interaction, path: str):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    raw = (path or '').strip()
    norm = os.path.normpath(os.path.abspath(os.path.expanduser(raw)))
    if not os.path.isdir(norm):
        await interaction.response.send_message(f"Path not found or not a directory: {raw}", ephemeral=True)
        return

    current_list = get_watch_folders_from_env()
    if norm in current_list:
        await interaction.response.send_message(f"Folder already in watch list: {norm}", ephemeral=True)
        return

    updated = current_list + [norm]
    if not _write_env_watch_folders(updated):
        await interaction.response.send_message("Failed to update watch folders configuration.", ephemeral=True)
        return

    embed = discord.Embed(
        title="Watch Folder Added",
        description=(
            f"Added: {norm}\n\n"
            f"Total folders: {len(updated)}\n"
            "Changes take effect immediately; new files are discovered on the next scan."
        ),
        color=discord.Color.green(),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@watch_group.command(name="remove", description="Pick a watch folder to remove")
@app_commands.describe(purge_playlist="Also remove the folder's files from the VLC playlist (default: yes)")
async def watch_remove(interaction: discord.Interaction, purge_playlist: bool = True):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    embed, view = build_watch_remove_picker(interaction.user.id, watch_service, vlc, purge_playlist)
    if view is None:
        await interaction.response.send_message(embed=embed, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


@admin_group.command(name="list-guilds", description="Owner only: list joined guilds")
async def admin_list_guilds(interaction: discord.Interaction):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    guilds = sorted(list(bot.guilds), key=lambda g: (g.name or "").lower())
    if not guilds:
        await interaction.response.send_message("I am not currently in any servers.", ephemeral=True)
        return

    lines = [f"{i}. {g.name} ({g.id})" for i, g in enumerate(guilds, start=1)]
    max_chars = 1900
    chunks = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > max_chars:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)

    first = True
    for chunk in chunks:
        if first:
            await interaction.response.send_message(
                f"I am in **{len(guilds)}** server(s):\n{chunk}",
                ephemeral=True,
            )
            first = False
        else:
            await interaction.followup.send(f"(continued)\n{chunk}", ephemeral=True)


@admin_group.command(name="leave-server", description="Owner only: leave current or specified guild")
@app_commands.describe(guild_id="Guild ID (omit to leave current guild)")
async def admin_leave_server(interaction: discord.Interaction, guild_id: str | None = None):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    target_guild = None
    if guild_id:
        if not guild_id.isdigit():
            await interaction.response.send_message("Invalid guild ID.", ephemeral=True)
            return
        target_guild = bot.get_guild(int(guild_id))
        if target_guild is None:
            await interaction.response.send_message(f"I am not in a server with ID {guild_id}.", ephemeral=True)
            return
    else:
        if interaction.guild is None:
            await interaction.response.send_message("When used in DMs, provide a guild ID.", ephemeral=True)
            return
        target_guild = interaction.guild

    guild_name = target_guild.name
    guild_id_text = str(target_guild.id)
    try:
        if target_guild.system_channel and target_guild.system_channel.permissions_for(target_guild.me).send_messages:
            await target_guild.system_channel.send("Leaving this server by owner request.")
    except Exception:
        pass

    await interaction.response.send_message(
        f"Leaving server: **{guild_name}** ({guild_id_text}).",
        ephemeral=True,
    )
    logger.warning(
        "admin leave-server invoked by %s (%s) for guild %s (%s)",
        interaction.user,
        interaction.user.id,
        guild_name,
        guild_id_text,
    )
    await target_guild.leave()


@admin_group.command(name="cleanup-playlist", description="Owner only: remove missing files from VLC playlist")
async def admin_cleanup_playlist(interaction: discord.Interaction):
    await _run_playlist_cleanup(interaction, "/admin cleanup-playlist")


@admin_group.command(name="upgrade", description="Owner only: pull the latest code and restart")
async def admin_upgrade(interaction: discord.Interaction):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    restart, message = await _upgrade(interaction.user)
    await interaction.followup.send(message, ephemeral=True)
    if restart:
        await bot.close()


@admin_group.command(name="reconnect-voice", description="Owner only: force a voice channel reconnect attempt")
async def admin_reconnect_voice(interaction: discord.Interaction):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return

    if not getattr(Config, 'ENABLE_VOICE_JOIN', False):
        await interaction.response.send_message("Voice join is disabled (`ENABLE_VOICE_JOIN=false`).", ephemeral=True)
        return

    ch = await _resolve_voice_channel()
    if not ch:
        await interaction.response.send_message(
            "Could not resolve the configured voice channel (check `VOICE_JOIN_CHANNEL_ID` and permissions).",
            ephemeral=True,
        )
        return

    if _is_connected_to_channel(ch.guild, ch.id):
        await interaction.response.send_message(f"Already connected to **{ch.name}** — nothing to do.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    logger.warning(
        "admin reconnect-voice invoked by %s (%s) for channel %s (%s)",
        interaction.user, interaction.user.id, ch.name, ch.id,
    )
    try:
        joined = await join_voice_channel()
    except Exception as e:
        logger.error(f"admin reconnect-voice error: {e}")
        await interaction.followup.send(f"Reconnect attempt failed: {type(e).__name__}: {e}", ephemeral=True)
        return

    if joined and _is_connected_to_channel(ch.guild, ch.id):
        # Let the background guard resume its normal cadence instead of
        # immediately re-flagging this manual join as a failure.
        global _reconnect_attempts
        _reconnect_attempts = 0
        await interaction.followup.send(f"Reconnected to **{ch.name}**.", ephemeral=True)
    else:
        await interaction.followup.send(f"Reconnect attempt did not succeed — still not in **{ch.name}**.", ephemeral=True)


def _resolve_guild_channel_name(guild: discord.Guild, channel_id: int) -> str:
    """Resolve a channel ID to its guild channel name, falling back to the raw ID."""
    if not channel_id:
        return "Not configured"
    channel = guild.get_channel(channel_id)
    return f"#{channel.name}" if channel else f"ID {channel_id}"


def _resolve_guild_role_name(guild: discord.Guild, role_id: int) -> str:
    """Resolve a role ID to its guild role name, falling back to the raw ID."""
    if not role_id:
        return "Not configured"
    role = guild.get_role(role_id)
    return role.name if role else f"ID {role_id}"


def _format_allowed_roles_resolved(guild: discord.Guild) -> str:
    """Format ALLOWED_ROLES for display, showing only roles that exist in this guild.

    Config entries may be role IDs or role names; both are resolved against the
    current guild so the owner sees readable @names. Any configured role that
    isn't present in this guild (deleted, renamed, or from another server) is
    omitted rather than shown as a raw ID.
    """
    names = []
    for role in Config.ALLOWED_ROLES:
        resolved = (
            guild.get_role(role)
            if isinstance(role, int)
            else next((r for r in guild.roles if r.name == role), None)
        )
        if resolved is not None:
            names.append(f"@{resolved.name}")
    return ", ".join(names) or "None in this server"


def _clip_field_lines(lines: list, limit: int = 1000) -> str:
    """Join display lines into an embed field value kept under Discord's 1024-char
    cap, preserving whole lines and noting how many were dropped."""
    full = "\n".join(lines)
    if len(full) <= limit:
        return full

    kept: list[str] = []
    used = 0
    for line in lines:
        sep = 1 if kept else 0  # '\n' separator
        if used + sep + len(line) > limit:
            break
        kept.append(line)
        used += sep + len(line)
    dropped = len(lines) - len(kept)

    if not kept:
        # Even the first line can't fit whole: show its head plus a drop note.
        remaining = len(lines) - 1
        suffix = f"\n… and {remaining} more" if remaining else "…"
        head = max(1, limit - len(suffix))
        return lines[0][: head - 1] + "…" + suffix

    text = "\n".join(kept)
    if dropped:
        suffix = f"\n… and {dropped} more"
        # Reclaim space from the last kept line if the suffix would overflow.
        if len(text) + len(suffix) > limit:
            text = text[: max(1, limit - len(suffix)) - 1] + "…"
        text += suffix
    return text


def _build_admin_config_overview_embed(guild: discord.Guild) -> discord.Embed:
    """Build a human-readable config overview embed for the given guild.

    Resolves channel/role IDs to names and deliberately omits secrets and
    voice-chat timing/number tuning knobs.
    """
    cfg = Config

    embed = discord.Embed(
        title="Configuration Overview",
        description=f"**Server:** {guild.name} (`{guild.id}`)",
        color=discord.Color.blue(),
    )
    embed.set_footer(text="Owner-only view · secrets excluded")

    mode_lines = [
        f"Prefix commands: **{'on' if cfg.ENABLE_PREFIX_COMMANDS else 'off'}** (prefix `{cfg.DISCORD_COMMAND_PREFIX}`)",
        f"Slash commands: **{'on' if cfg.ENABLE_SLASH_COMMANDS else 'off'}**",
    ]
    if cfg.SLASH_COMMAND_GUILD_ID:
        sync_guild = bot.get_guild(cfg.SLASH_COMMAND_GUILD_ID)
        mode_lines.append(
            f"Slash sync: **dev guild `{sync_guild.name if sync_guild else cfg.SLASH_COMMAND_GUILD_ID}`** only"
        )
    else:
        mode_lines.append("Slash sync: **global**")
    embed.add_field(name="Discord & Command Mode", value=_clip_field_lines(mode_lines), inline=False)

    role_lines = [f"Allowed roles: **{_format_allowed_roles_resolved(guild)}**"]
    if cfg.WATCH_ANNOUNCE_ROLE_ID:
        role_lines.append(f"Announce role: **{_resolve_guild_role_name(guild, cfg.WATCH_ANNOUNCE_ROLE_ID)}**")
    embed.add_field(name="Roles & Permissions", value=_clip_field_lines(role_lines), inline=False)

    announce_ids = cfg.get_announce_channel_ids()
    announce_display = (
        ", ".join(_resolve_guild_channel_name(guild, cid) for cid in announce_ids)
        if announce_ids
        else "Not configured"
    )
    channel_lines = [
        f"Command channel: **{', '.join(_resolve_guild_channel_name(guild, cid) for cid in cfg.COMMAND_CHANNEL_IDS) or 'Not configured'}**",
        f"Search log channel: **{_resolve_guild_channel_name(guild, cfg.SEARCH_LOG_CHANNEL_ID)}**",
        f"Voice channel: **{_resolve_guild_channel_name(guild, cfg.VOICE_JOIN_CHANNEL_ID)}**",
        f"Voice room rules (play presence/hijack guard): **{'on' if cfg.ENABLE_VOICE_ROOM_RULES else 'off'}**",
        f"Request channel: **{_resolve_guild_channel_name(guild, cfg.REQUEST_CHANNEL_ID)}**",
        f"Request announce: **{_resolve_guild_channel_name(guild, cfg.REQUEST_ANNOUNCE_CHANNEL_ID)}**",
        f"Watch announce: **{announce_display}**",
    ]
    embed.add_field(name="Channels", value=_clip_field_lines(channel_lines), inline=False)

    radarr_names = [inst["display_name"] for inst in cfg.get_radarr_instances()]
    overseerr = "Not configured"
    if cfg.OVERSEERR_URL and cfg.OVERSEERR_API_KEY:
        overseerr = cfg.OVERSEERR_URL
    service_lines = [
        f"VLC: **{cfg.VLC_HOST}:{cfg.VLC_PORT}**",
        f"TMDB: **{'Configured' if cfg.TMDB_API_KEY else 'Not configured'}**",
        f"Radarr: **{', '.join(radarr_names) if radarr_names else 'Not configured'}**",
        f"Overseerr: **{overseerr}**",
    ]
    embed.add_field(name="Media & Services", value=_clip_field_lines(service_lines), inline=False)

    lib_lines = [
        f"Watch folders: **{', '.join(cfg.WATCH_FOLDERS) if cfg.WATCH_FOLDERS else 'Disabled'}**",
        f"Queue backup: **{cfg.QUEUE_BACKUP_FILE}**",
        f"Playlist autosave: **{cfg.PLAYLIST_AUTOSAVE_FILE or 'Disabled'}**",
        f"Items per page: **{cfg.ITEMS_PER_PAGE}**",
    ]
    embed.add_field(name="Library & Watch", value=_clip_field_lines(lib_lines), inline=False)

    return embed


@app_commands.default_permissions(administrator=True)
@admin_group.command(name="show-config", description="Owner only: show a human-readable config overview for this server")
async def admin_show_config(interaction: discord.Interaction):
    if not await bot.is_owner(interaction.user):
        await interaction.response.send_message("This command is owner-only.", ephemeral=True)
        return
    if interaction.guild is None:
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    embed = _build_admin_config_overview_embed(interaction.guild)
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def _start_request(interaction: discord.Interaction, title: str, media_type: str) -> None:
    if not await _check_request_channel_for_interaction(interaction):
        return
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    await interaction.response.defer(thinking=True)

    picker = await _request_picker(title, interaction.user, media_type)
    if not picker:
        reply = await interaction.followup.send(f"No results found for '{title}'.")
        await _log_no_results_search(interaction, f"/request {media_type}", title, message=reply)
        return
    picker["view"].message = await interaction.followup.send(**picker)


@request_group.command(name="movie", description="Request a movie via Overseerr/Jellyseerr")
@app_commands.describe(title="Movie title to search for")
async def request_movie(interaction: discord.Interaction, title: str):
    await _start_request(interaction, title, "movie")


@request_group.command(name="tv", description="Request all seasons of a TV series via Overseerr/Jellyseerr")
@app_commands.describe(title="TV series title to search for")
async def request_tv(interaction: discord.Interaction, title: str):
    await _start_request(interaction, title, "tv")


@request_group.command(name="status", description="Check the status of your requests")
async def request_status(interaction: discord.Interaction):
    if not await _check_request_channel_for_interaction(interaction):
        return
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    await interaction.response.defer(thinking=True, ephemeral=True)

    records = movie_request_tracker.get_requests_for_user(interaction.user.id)
    if not records:
        await interaction.followup.send("You haven't requested anything yet.")
        return

    lines = []
    for record in records:
        status = record.get("status", "pending")
        if status in ("available", "declined", "failed", "removed"):
            label = STATUS_LABELS[5] if status == "available" else status.title()
        else:
            request_id = record.get("overseerr_request_id")
            result = await overseerr_service.get_request_status(request_id) if request_id is not None else {"success": False}
            if result.get("success") and result.get("found", True):
                request_status = result.get("request_status")
                if request_status == REQUEST_STATUS_DECLINED:
                    label = "Declined"
                elif request_status == REQUEST_STATUS_FAILED:
                    label = "Failed"
                else:
                    label = STATUS_LABELS.get(result.get("media_status"), "Unknown")
            elif result.get("success") and not result.get("found", True):
                label = "Removed"
            else:
                # Live check failed (e.g. Seerr temporarily unreachable) — fall back
                # to the last known local status rather than showing an error.
                label = status.title()
        year_text = f" ({record['year']})" if record.get('year') else ""
        tv_tag = "📺 " if record.get("media_type") == "tv" else ""
        lines.append(f"{tv_tag}**{record['title']}**{year_text} — {label}")

    embed = discord.Embed(
        title="Your Requests",
        description="\n".join(lines),
        color=discord.Color.blue(),
    )
    await interaction.followup.send(embed=embed)


@request_group.command(name="clear", description="Remove your declined/failed/removed requests from tracking")
async def request_clear(interaction: discord.Interaction):
    if not await _check_request_channel_for_interaction(interaction):
        return
    if not await _check_allowed_roles_for_interaction(interaction):
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    removed = movie_request_tracker.clear_terminal_for_user(interaction.user.id)
    if removed:
        await interaction.followup.send(f"Cleared {removed} declined/failed/removed request{'s' if removed != 1 else ''} from your history.")
    else:
        await interaction.followup.send("Nothing to clear — you have no declined/failed/removed requests.")


_register_app_command_groups()

def main():
    """Main entry point for the bot"""
    try:
        # Run the bot
        bot.run(Config.DISCORD_TOKEN)
    except Exception as e:
        logger.critical(f"Error starting bot: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
