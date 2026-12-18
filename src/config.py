from typing import List, Optional, Union
import os
import logging
from dotenv import load_dotenv


def _dedupe_preserve_order(items: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


def parse_allowed_roles_value(val: str) -> List[Union[str, int]]:
    """Parse ALLOWED_ROLES from env as role names and/or role IDs.

    Supported token formats (comma-separated):
    - Role name (e.g. Theater Host)
    - Role ID (e.g. 123456789012345678)
    - Role mention (e.g. <@&123456789012345678>)
    """
    raw_parts = [part.strip() for part in (val or '').split(',') if part.strip()]
    parsed: List[Union[str, int]] = []
    seen = set()

    for token in raw_parts:
        role_value: Union[str, int] = token
        mention_match = token.startswith('<@&') and token.endswith('>') and token[3:-1].isdigit()
        if mention_match:
            role_value = int(token[3:-1])
        elif token.isdigit():
            role_value = int(token)

        dedupe_key = f"id:{role_value}" if isinstance(role_value, int) else f"name:{role_value.lower()}"
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        parsed.append(role_value)

    return parsed


def _normalize_path(val: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(val)))


def path_is_under(path: str, folder: str) -> bool:
    """True if path is folder itself or anything inside it (case-insensitive on Windows)."""
    p = os.path.normcase(os.path.normpath(path))
    f = os.path.normcase(os.path.normpath(folder))
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _split_watch_folders_value(val: str) -> List[str]:
    if not val:
        return []
    parts: List[str] = []
    buf: List[str] = []
    in_quotes = False
    for ch in val:
        if ch == '"':
            in_quotes = not in_quotes
            continue
        if (not in_quotes) and ch in {',', ';', '\n'}:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if buf:
        parts.append("".join(buf))
    cleaned: List[str] = []
    for p in parts:
        s = p.strip()
        if not s:
            continue
        if len(s) >= 2 and s[0] == s[-1] and s[0] in {"'", '"'}:
            s = s[1:-1].strip()
        if s:
            cleaned.append(s)
    return cleaned


def parse_watch_folders_value(val: str) -> List[str]:
    raw = _split_watch_folders_value(val)
    normalized = [_normalize_path(p) for p in raw if p]
    return _dedupe_preserve_order(normalized)


def _read_watch_folders_file(file_path: str) -> List[str]:
    if not file_path:
        return []
    if not os.path.isfile(file_path):
        return []
    entries: List[str] = []
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f.read().splitlines():
                if not line.strip():
                    continue
                if line.lstrip().startswith("#"):
                    continue
                s = line.strip()
                if len(s) >= 2 and s[0] == s[-1] and s[0] in {"'", '"'}:
                    s = s[1:-1].strip()
                if s:
                    entries.append(s)
    except Exception:
        return []
    normalized = [_normalize_path(p) for p in entries if p]
    return _dedupe_preserve_order(normalized)


def get_watch_folders_from_env() -> List[str]:
    file_path = os.getenv('WATCH_FOLDERS_FILE', '').strip()
    if file_path:
        return _read_watch_folders_file(file_path)
    return parse_watch_folders_value(os.getenv('WATCH_FOLDERS', ''))

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

class Config:
    # Optional: Role ID to mention in scheduled movie announcements (set to 0 or leave empty to disable)
    WATCH_ANNOUNCE_ROLE_ID: int = int(os.getenv('WATCH_ANNOUNCE_ROLE_ID', '0'))
    """Configuration settings loaded from environment variables"""
    
    # Discord Bot Settings
    DISCORD_TOKEN: str = os.getenv('DISCORD_TOKEN', '')
    ALLOWED_ROLES: List[Union[str, int]] = parse_allowed_roles_value(
        os.getenv('ALLOWED_ROLES', 'Theater 2,Theater Host')
    )
    
    # VLC Settings
    VLC_HOST: str = os.getenv('VLC_HOST', 'localhost')
    VLC_PORT: int = int(os.getenv('VLC_PORT', '8080'))
    VLC_PASSWORD: str = os.getenv('VLC_PASSWORD', 'vlc')

    # Discord Command Prefix
    DISCORD_COMMAND_PREFIX: str = os.getenv('DISCORD_COMMAND_PREFIX', '!')
    # Slash/prefix migration toggles.
    # Prefix-first default for backward compatibility with existing deployments.
    # Enable slash explicitly when desired.
    ENABLE_PREFIX_COMMANDS: bool = os.getenv('ENABLE_PREFIX_COMMANDS', 'true').strip().lower() in {'1','true','yes','y'}
    ENABLE_SLASH_COMMANDS: bool = os.getenv('ENABLE_SLASH_COMMANDS', 'false').strip().lower() in {'1','true','yes','y'}
    # Optional development guild ID for instant slash sync.
    # If set to a non-zero guild ID, slash commands sync to that guild on startup.
    SLASH_COMMAND_GUILD_ID: int = int(os.getenv('SLASH_COMMAND_GUILD_ID', '0'))
    # When SLASH_COMMAND_GUILD_ID is set, keep global sync disabled by default to avoid
    # duplicate guild+global command entries in Discord's command picker during development.
    SYNC_GLOBAL_COMMANDS: bool = os.getenv('SYNC_GLOBAL_COMMANDS', 'false').strip().lower() in {'1','true','yes','y'}

    # Optional dedicated command channel(s), comma-separated.
    # Slash commands are restricted to these channels. Prefix replies stay in the
    # channel they were typed in when it is listed, otherwise go to the first one.
    # Set to 0 or leave empty to disable.
    COMMAND_CHANNEL_IDS: list[int] = [
        int(c) for c in os.getenv('COMMAND_CHANNEL_ID', '0').split(',') if c.strip() and c.strip() != '0'
    ]

    # Discord user IDs left off the /stats leaderboard, comma-separated (e.g. the streaming account).
    STATS_EXCLUDED_USER_IDS: list[int] = [
        int(u) for u in os.getenv('STATS_EXCLUDED_USER_IDS', '').split(',') if u.strip()
    ]

    # Turn shuffle back on after the voice room has had nobody but bots and
    # STATS_EXCLUDED_USER_IDS (the streaming account) for this many minutes. 0 turns it off.
    IDLE_SHUFFLE_MINUTES: int = int(os.getenv('IDLE_SHUFFLE_MINUTES', '10') or 0)

    # Recently Watched poster grid on /stats is at most this many posters across and down
    # (3 → up to 9 titles). Clamped to 1-4.
    STATS_POSTER_GRID_MAX: int = min(4, max(1, int(os.getenv('STATS_POSTER_GRID_MAX', '3') or 3)))

    # Read-only JSON status page for a dashboard (GET /status). 0 keeps it off. Requests
    # must send "Authorization: Bearer <STATUS_TOKEN>"; without a token the page stays off.
    STATUS_PORT: int = int(os.getenv('STATUS_PORT', '0') or 0)
    STATUS_TOKEN: str = os.getenv('STATUS_TOKEN', '').strip()
    # Name for this bot on the dashboard, e.g. living-room
    STATUS_LABEL: str = os.getenv('STATUS_LABEL', '').strip()
    # Lets the dashboard run actions (POST /actions/cleanup-playlist, /actions/upgrade) on the
    # status page's port. Empty keeps actions off; it must differ from STATUS_TOKEN.
    CONTROL_TOKEN: str = os.getenv('CONTROL_TOKEN', '').strip()

    # Daily post of the /stats leaderboard to the watch announce channels, as HH:MM
    # Philippines time. Empty or "off" turns it off.
    STATS_ANNOUNCE_TIME: str = os.getenv('STATS_ANNOUNCE_TIME', '20:00').strip()

    # Optional channel to log searches that returned no results (movie requests,
    # playlist search/play-search). Set to 0 to log to the terminal instead.
    SEARCH_LOG_CHANNEL_ID: int = int(os.getenv('SEARCH_LOG_CHANNEL_ID', '0'))

    # TMDB Settings
    TMDB_API_KEY: str = os.getenv('TMDB_API_KEY', '')
    
    # Radarr (single-instance, backward-compatible)
    RADARR_HOST: str = os.getenv('RADARR_HOST', '').strip()
    RADARR_PORT: int = int(os.getenv('RADARR_PORT', '7878'))
    RADARR_API_KEY: str = os.getenv('RADARR_API_KEY', '').strip()
    RADARR_USE_SSL: bool = os.getenv('RADARR_USE_SSL', 'false').strip().lower() in {'1','true','yes','y'}
    # Radarr (multi-instance): RADARR_INSTANCES="main,asian,anime"
    # For each name N in RADARR_INSTANCES, configure:
    #   RADARR_<N>_HOST, RADARR_<N>_PORT, RADARR_<N>_API_KEY, RADARR_<N>_USE_SSL, RADARR_<N>_DISPLAY_NAME (optional)
    RADARR_INSTANCES: List[str] = [n.strip() for n in os.getenv('RADARR_INSTANCES', '').split(',') if n.strip()]

    # Movie Requests (Overseerr/Jellyseerr, optional)
    OVERSEERR_URL: str = os.getenv('OVERSEERR_URL', '').strip()
    OVERSEERR_API_KEY: str = os.getenv('OVERSEERR_API_KEY', '').strip()
    REQUEST_CHANNEL_ID: int = int(os.getenv('REQUEST_CHANNEL_ID', '0'))
    REQUEST_ANNOUNCE_CHANNEL_ID: int = int(os.getenv('REQUEST_ANNOUNCE_CHANNEL_ID', '0'))
    REQUEST_POLL_INTERVAL: int = int(os.getenv('REQUEST_POLL_INTERVAL', '900'))
    REQUEST_STORE_FILE: str = os.getenv('REQUEST_STORE_FILE', 'movie_requests.json').strip()
    # Which Overseerr-configured Radarr instance (its Overseerr server id, not RADARR_INSTANCES)
    # manages new requests. Blank lets Overseerr use its own default server.
    _overseerr_radarr_server_id_raw: str = os.getenv('OVERSEERR_RADARR_SERVER_ID', '').strip()
    try:
        OVERSEERR_RADARR_SERVER_ID: Optional[int] = (
            int(_overseerr_radarr_server_id_raw) if _overseerr_radarr_server_id_raw else None
        )
    except ValueError:
        OVERSEERR_RADARR_SERVER_ID = None

    # Same for TV requests: the Overseerr server id of the Sonarr instance (Sonarr has its own ids).
    _overseerr_sonarr_server_id_raw: str = os.getenv('OVERSEERR_SONARR_SERVER_ID', '').strip()
    try:
        OVERSEERR_SONARR_SERVER_ID: Optional[int] = (
            int(_overseerr_sonarr_server_id_raw) if _overseerr_sonarr_server_id_raw else None
        )
    except ValueError:
        OVERSEERR_SONARR_SERVER_ID = None

    # Queue Settings
    QUEUE_BACKUP_FILE: str = os.getenv('QUEUE_BACKUP_FILE', 'queue_backup.json')
    # Optional: periodically save current VLC playlist to a file (relative to bot dir if not absolute)
    PLAYLIST_AUTOSAVE_FILE: str = os.getenv('PLAYLIST_AUTOSAVE_FILE', '').strip()
    PLAYLIST_AUTOSAVE_INTERVAL: int = int(os.getenv('PLAYLIST_AUTOSAVE_INTERVAL', '300'))
    
    # Playlist Settings
    ITEMS_PER_PAGE: int = int(os.getenv('ITEMS_PER_PAGE', '20'))

    # Optional Ko-fi / support URL to show in embeds
    KOFI_URL: str = os.getenv('KOFI_URL', '').strip()

    # Optional privacy policy metadata for transparency commands/embeds
    PRIVACY_POLICY_URL: str = os.getenv('PRIVACY_POLICY_URL', '').strip()
    PRIVACY_CONTACT: str = os.getenv('PRIVACY_CONTACT', '').strip()

    # Presence / Rich presence toggles
    # Enable or disable the bot updating its Discord presence/activity (default: true)
    ENABLE_PRESENCE: bool = os.getenv('ENABLE_PRESENCE', 'true').strip().lower() in {'1','true','yes','y'}
    # Throttle (seconds) between presence updates to avoid rate limits
    PRESENCE_UPDATE_THROTTLE: int = int(os.getenv('PRESENCE_UPDATE_THROTTLE', '5'))
    # Include progress (time/length) in presence and update periodically
    ENABLE_PRESENCE_PROGRESS: bool = os.getenv('ENABLE_PRESENCE_PROGRESS', 'true').strip().lower() in {'1','true','yes','y'}
    # Interval (seconds) between presence progress updates
    PRESENCE_PROGRESS_UPDATE_INTERVAL: int = int(os.getenv('PRESENCE_PROGRESS_UPDATE_INTERVAL', '30'))

    # Periodic "Now Playing" Announcements
    PERIODIC_ANNOUNCE_ENABLED: bool = os.getenv('PERIODIC_ANNOUNCE_ENABLED', 'false').strip().lower() in {'1','true','yes','y'}
    PERIODIC_ANNOUNCE_INTERVAL: int = int(os.getenv('PERIODIC_ANNOUNCE_INTERVAL', '300'))

    # Voice Channel Settings
    # Enable or disable the bot automatically joining a voice channel (default: true)
    ENABLE_VOICE_JOIN: bool = os.getenv('ENABLE_VOICE_JOIN', 'true').strip().lower() in {'1','true','yes','y'}
    # Discord voice channel ID for the bot to join
    VOICE_JOIN_CHANNEL_ID: int = int(os.getenv('VOICE_JOIN_CHANNEL_ID', '0'))
    # Whether to join voice immediately on startup (default: true)
    VOICE_AUTO_JOIN_ON_START: bool = os.getenv('VOICE_AUTO_JOIN_ON_START', 'true').strip().lower() in {'1','true','yes','y'}
    # Voice reconnect and connection tuning
    VOICE_MAX_RECONNECTS: int = int(os.getenv('VOICE_MAX_RECONNECTS', '3'))
    VOICE_RECONNECT_WINDOW: int = int(os.getenv('VOICE_RECONNECT_WINDOW', '60'))  # seconds
    VOICE_RECONNECT_COOLDOWN: int = int(os.getenv('VOICE_RECONNECT_COOLDOWN', '30'))  # seconds
    VOICE_CONNECT_TIMEOUT: float = float(os.getenv('VOICE_CONNECT_TIMEOUT', '20.0'))
    VOICE_CONNECT_RETRY_DELAY: float = float(os.getenv('VOICE_CONNECT_RETRY_DELAY', '2.0'))
    VOICE_ERROR_RETRY_DELAY: float = float(os.getenv('VOICE_ERROR_RETRY_DELAY', '5.0'))
    VOICE_INITIAL_RETRIES: int = int(os.getenv('VOICE_INITIAL_RETRIES', '2'))  # extra retries after first attempt
    # Voice logging and debounce/settle controls
    DISCORD_VOICE_LOG_LEVEL: str = os.getenv('DISCORD_VOICE_LOG_LEVEL', 'CRITICAL').strip()
    VOICE_INITIAL_SETTLE_SECONDS: float = float(os.getenv('VOICE_INITIAL_SETTLE_SECONDS', '20.0'))
    VOICE_DEBOUNCE_SECONDS: float = float(os.getenv('VOICE_DEBOUNCE_SECONDS', '5.0'))
    # Voice guard/event toggles
    ENABLE_VOICE_GUARD: bool = os.getenv('ENABLE_VOICE_GUARD', 'false').strip().lower() in {'1','true','yes','y'}
    ENABLE_VOICE_EVENTS_RECONNECT: bool = os.getenv('ENABLE_VOICE_EVENTS_RECONNECT', 'true').strip().lower() in {'1','true','yes','y'}
    # Require users to be in the designated voice channel to start playback, and
    # prevent another user from hijacking the currently playing item while its
    # requester is still in the room. (default: true)
    ENABLE_VOICE_ROOM_RULES: bool = os.getenv('ENABLE_VOICE_ROOM_RULES', 'true').strip().lower() in {'1','true','yes','y'}
    # Prompt the issuer of a play-start command when an upcoming scheduled movie
    # would start before the target item finishes (its VLC runtime), so playing
    # something else doesn't quietly run into it. SCHEDULE_PROXIMITY_WINDOW_SECONDS
    # is the fallback when that runtime is unknown. A schedule that has
    # already started does not trigger this. (default: true)
    ENABLE_SCHEDULE_PROXIMITY_GUARD: bool = os.getenv('ENABLE_SCHEDULE_PROXIMITY_GUARD', 'true').strip().lower() in {'1','true','yes','y'}
    SCHEDULE_PROXIMITY_WINDOW_SECONDS: int = int(os.getenv('SCHEDULE_PROXIMITY_WINDOW_SECONDS', '1800'))
    # How long the Continue/Cancel confirmation stays open before it's treated as
    # cancelled. Default: 30 seconds.
    SCHEDULE_PROXIMITY_CONFIRM_TIMEOUT_SECONDS: int = int(os.getenv('SCHEDULE_PROXIMITY_CONFIRM_TIMEOUT_SECONDS', '30'))
    # Voice channel name status updates (currently playing title)
    ENABLE_VOICE_CHANNEL_STATUS: bool = os.getenv('ENABLE_VOICE_CHANNEL_STATUS', 'false').strip().lower() in {'1','true','yes','y'}
    # Optional explicit channel ID to rename for status. If 0, falls back to VOICE_JOIN_CHANNEL_ID.
    VOICE_STATUS_CHANNEL_ID: int = int(os.getenv('VOICE_STATUS_CHANNEL_ID', '0'))
    # Prefix used when composing the channel status (e.g. "▶ The Matrix").
    VOICE_STATUS_PREFIX: str = os.getenv('VOICE_STATUS_PREFIX', '▶').strip()
    # If true, swap the prefix for ⏸ when VLC is paused.
    VOICE_STATUS_SHOW_PAUSED: bool = os.getenv('VOICE_STATUS_SHOW_PAUSED', 'true').strip().lower() in {'1','true','yes','y'}
    # Optional idle name to use when playback is stopped. Leave empty to restore original channel name.
    VOICE_STATUS_IDLE_NAME: str = os.getenv('VOICE_STATUS_IDLE_NAME', '').strip()
    # Minimum seconds between channel rename attempts.
    VOICE_STATUS_UPDATE_THROTTLE: int = int(os.getenv('VOICE_STATUS_UPDATE_THROTTLE', '15'))

    # Watch Folders
    # WATCH_FOLDERS supports commas/semicolons; quote paths with commas using double quotes.
    # Or set WATCH_FOLDERS_FILE to a file with one path per line.
    WATCH_FOLDERS_FILE: str = os.getenv('WATCH_FOLDERS_FILE', '').strip()
    WATCH_FOLDERS = get_watch_folders_from_env()
    # Polling interval in seconds for watch service
    WATCH_SCAN_INTERVAL: int = int(os.getenv('WATCH_SCAN_INTERVAL', '10'))
    # Minimum age (seconds) a file must remain unchanged before it is considered stable
    WATCH_STABLE_AGE: float = float(os.getenv('WATCH_STABLE_AGE', '2'))
    # Whether to enqueue discovered files on the initial scan (default: true)
    WATCH_ENQUEUE_ON_START: bool = os.getenv('WATCH_ENQUEUE_ON_START', 'true').strip().lower() in {'1','true','yes','y'}
    # Always load announce channel IDs from the environment at runtime
    @staticmethod
    def get_announce_channel_ids() -> list[int]:
        val = os.getenv('WATCH_ANNOUNCE_CHANNEL_ID', '0')
        return [int(cid.strip()) for cid in val.split(',') if cid.strip() and cid.strip() != '0']
    # Max items to list per announcement message
    WATCH_ANNOUNCE_MAX_ITEMS: int = int(os.getenv('WATCH_ANNOUNCE_MAX_ITEMS', '10'))
    # Throttle in milliseconds between per-file announcements (when not initial scan)
    WATCH_ANNOUNCE_THROTTLE_MS: int = int(os.getenv('WATCH_ANNOUNCE_THROTTLE_MS', '500'))
    # Suppress single TV episode announcements (default: true). Set to false to announce single episodes immediately.
    SUPPRESS_SINGLE_TV: bool = os.getenv('SUPPRESS_SINGLE_TV', 'true').strip().lower() in {'1','true','yes','y'}
    
    @classmethod
    def validate(cls) -> List[str]:
        """Validate the configuration
        
        Returns:
            List of error messages, empty if configuration is valid
        """
        errors = []
        
        if not cls.DISCORD_TOKEN:
            errors.append("DISCORD_TOKEN is required")
            
        if not cls.ALLOWED_ROLES:
            errors.append("ALLOWED_ROLES must contain at least one role")

        if not cls.ENABLE_PREFIX_COMMANDS and not cls.ENABLE_SLASH_COMMANDS:
            errors.append("At least one command mode must be enabled (ENABLE_PREFIX_COMMANDS and/or ENABLE_SLASH_COMMANDS)")

        try:
            if cls.SLASH_COMMAND_GUILD_ID < 0:
                errors.append("SLASH_COMMAND_GUILD_ID must be 0 or a valid Discord guild ID")
        except ValueError:
            errors.append("SLASH_COMMAND_GUILD_ID must be a valid integer")
            
        try:
            if not (1 <= cls.VLC_PORT <= 65535):
                errors.append("VLC_PORT must be between 1 and 65535")
        except ValueError:
            errors.append("VLC_PORT must be a valid integer")
            
        if not cls.TMDB_API_KEY:
            errors.append("TMDB_API_KEY is required for movie metadata features")
            
        try:
            if cls.ITEMS_PER_PAGE < 1:
                errors.append("ITEMS_PER_PAGE must be greater than 0")
        except ValueError:
            errors.append("ITEMS_PER_PAGE must be a valid integer")
        # Validate autosave interval if feature enabled
        if cls.PLAYLIST_AUTOSAVE_FILE:
            try:
                if cls.PLAYLIST_AUTOSAVE_INTERVAL < 10:
                    errors.append("PLAYLIST_AUTOSAVE_INTERVAL should be at least 10 seconds if autosave is enabled")
            except ValueError:
                errors.append("PLAYLIST_AUTOSAVE_INTERVAL must be a valid integer (seconds)")

        # Validate watch folders if provided
        if cls.WATCH_FOLDERS_FILE and not os.path.isfile(cls.WATCH_FOLDERS_FILE):
            errors.append(f"WATCH_FOLDERS_FILE not found or not a file: {cls.WATCH_FOLDERS_FILE}")
        for folder in cls.WATCH_FOLDERS:
            if not os.path.isabs(folder):
                errors.append(f"WATCH_FOLDERS entry must be an absolute path: {folder}")
            elif not os.path.isdir(folder):
                errors.append(f"WATCH_FOLDERS entry is not a directory or not found: {folder}")
        try:
            if cls.WATCH_SCAN_INTERVAL < 1:
                errors.append("WATCH_SCAN_INTERVAL must be greater than 0")
        except ValueError:
            errors.append("WATCH_SCAN_INTERVAL must be a valid integer")
        try:
            if cls.WATCH_STABLE_AGE < 0:
                errors.append("WATCH_STABLE_AGE must be 0 or greater")
        except ValueError:
            errors.append("WATCH_STABLE_AGE must be a valid number (seconds)")
            
        # Voice join validation
        if cls.ENABLE_VOICE_JOIN and cls.VOICE_AUTO_JOIN_ON_START:
            try:
                if cls.VOICE_JOIN_CHANNEL_ID <= 0:
                    errors.append("VOICE_JOIN_CHANNEL_ID must be set to a valid Discord channel ID if voice join is enabled")
            except ValueError:
                errors.append("VOICE_JOIN_CHANNEL_ID must be a valid integer")

        # Periodic announcement validation
        if cls.PERIODIC_ANNOUNCE_ENABLED:
            try:
                if cls.PERIODIC_ANNOUNCE_INTERVAL < 30:
                    errors.append("PERIODIC_ANNOUNCE_INTERVAL must be at least 30 seconds")
            except ValueError:
                errors.append("PERIODIC_ANNOUNCE_INTERVAL must be a valid integer")
        
        # Radarr validation (optional feature)
        # If multi-instances are defined, validate each; else, if single is partially configured, warn via errors list.
        if cls.RADARR_INSTANCES:
            for name in cls.RADARR_INSTANCES:
                up = name.upper()
                host = os.getenv(f'RADARR_{up}_HOST', '').strip()
                api = os.getenv(f'RADARR_{up}_API_KEY', '').strip()
                if host and api:
                    continue
                # Do not hard-fail the whole app, but surface a helpful message
                errors.append(f"RADARR instance '{name}' is missing HOST and/or API_KEY")
        else:
            # Single-instance mode: if any of the fields are set, require host+api
            if any([cls.RADARR_HOST, cls.RADARR_API_KEY]):
                if not (cls.RADARR_HOST and cls.RADARR_API_KEY):
                    errors.append("RADARR single-instance is partially configured; set both RADARR_HOST and RADARR_API_KEY or clear both")

        # Movie request (Overseerr/Jellyseerr) validation (optional feature)
        if any([cls.OVERSEERR_URL, cls.OVERSEERR_API_KEY]):
            if not (cls.OVERSEERR_URL and cls.OVERSEERR_API_KEY):
                errors.append("Overseerr is partially configured; set both OVERSEERR_URL and OVERSEERR_API_KEY or clear both")
            elif cls.REQUEST_CHANNEL_ID <= 0:
                errors.append("REQUEST_CHANNEL_ID must be set to a valid Discord channel ID when Overseerr is configured")
        try:
            if cls.REQUEST_POLL_INTERVAL < 60:
                errors.append("REQUEST_POLL_INTERVAL must be at least 60 seconds")
        except ValueError:
            errors.append("REQUEST_POLL_INTERVAL must be a valid integer")
        if cls._overseerr_radarr_server_id_raw and cls.OVERSEERR_RADARR_SERVER_ID is None:
            errors.append("OVERSEERR_RADARR_SERVER_ID must be a valid integer")
        if cls._overseerr_sonarr_server_id_raw and cls.OVERSEERR_SONARR_SERVER_ID is None:
            errors.append("OVERSEERR_SONARR_SERVER_ID must be a valid integer")

        return errors
    
    @classmethod
    def print_config(cls) -> None:
        """Log the current configuration (excluding sensitive values)"""
        logger = logging.getLogger(__name__)
        announce_ids = cls.get_announce_channel_ids()
        allowed_roles_display = ", ".join(
            [f"'{r}'" if isinstance(r, str) else f"ID:{r}" for r in cls.ALLOWED_ROLES]
        )
        config_lines = [
            f"Discord Command Prefix: {cls.DISCORD_COMMAND_PREFIX}",
            f"Prefix Commands Enabled: {cls.ENABLE_PREFIX_COMMANDS}",
            f"Slash Commands Enabled: {cls.ENABLE_SLASH_COMMANDS}",
            f"Slash Command Guild ID: {cls.SLASH_COMMAND_GUILD_ID if cls.SLASH_COMMAND_GUILD_ID else 'Global sync'}",
            f"Slash Global Sync Enabled: {cls.SYNC_GLOBAL_COMMANDS}",
            f"Command Channel ID(s): {', '.join(map(str, cls.COMMAND_CHANNEL_IDS)) if cls.COMMAND_CHANNEL_IDS else 'Not Configured (replies in-channel)'}",
            f"Search Log Channel ID: {cls.SEARCH_LOG_CHANNEL_ID if cls.SEARCH_LOG_CHANNEL_ID else 'Not Configured (logs to terminal)'}",
            "Current Configuration:",
            "-" * 50,
            f"VLC Host: {cls.VLC_HOST}",
            f"VLC Port: {cls.VLC_PORT}",
            f"Allowed Roles: {allowed_roles_display}",
            f"Queue Backup File: {cls.QUEUE_BACKUP_FILE}",
            f"Items Per Page: {cls.ITEMS_PER_PAGE}",
            f"Watch Folders: {', '.join(cls.WATCH_FOLDERS) if cls.WATCH_FOLDERS else 'Disabled'}",
            f"Watch Scan Interval: {cls.WATCH_SCAN_INTERVAL}s",
            f"Watch Stable Age: {cls.WATCH_STABLE_AGE}s",
            f"Watch Enqueue On Start: {cls.WATCH_ENQUEUE_ON_START}",
            f"Watch Announce Channels: {announce_ids if announce_ids else 'Disabled'}",
            f"Watch Announce Max Items: {cls.WATCH_ANNOUNCE_MAX_ITEMS}",
            (
                f"Playlist Autosave: file='{cls.PLAYLIST_AUTOSAVE_FILE}', interval={cls.PLAYLIST_AUTOSAVE_INTERVAL}s"
                if cls.PLAYLIST_AUTOSAVE_FILE else "Playlist Autosave: Disabled"
            ),
            f"Voice Join Enabled: {cls.ENABLE_VOICE_JOIN}",
            f"Voice Channel ID: {cls.VOICE_JOIN_CHANNEL_ID if cls.VOICE_JOIN_CHANNEL_ID else 'Not Configured'}",
            f"Stats Excluded Users: {', '.join(map(str, cls.STATS_EXCLUDED_USER_IDS)) or 'None'}",
            f"Stats Poster Grid Max: {cls.STATS_POSTER_GRID_MAX}x{cls.STATS_POSTER_GRID_MAX}",
            f"Stats Daily Announcement: {cls.STATS_ANNOUNCE_TIME or 'off'} (PH time)",
            (
                f"Status Page: port {cls.STATUS_PORT}, token {'set' if cls.STATUS_TOKEN else 'MISSING (page off)'}"
                + (f", label '{cls.STATUS_LABEL}'" if cls.STATUS_LABEL else "")
                + f", actions {'on' if cls.CONTROL_TOKEN and cls.CONTROL_TOKEN != cls.STATUS_TOKEN else 'off'}"
                if cls.STATUS_PORT else "Status Page: Disabled"
            ),
            f"Auto Join On Start: {cls.VOICE_AUTO_JOIN_ON_START}",
            f"Voice Max Reconnects: {cls.VOICE_MAX_RECONNECTS}",
            f"Voice Reconnect Window: {cls.VOICE_RECONNECT_WINDOW}s",
            f"Voice Reconnect Cooldown: {cls.VOICE_RECONNECT_COOLDOWN}s",
            f"Voice Connect Timeout: {cls.VOICE_CONNECT_TIMEOUT}s",
            f"Voice Connect Retry Delay: {cls.VOICE_CONNECT_RETRY_DELAY}s",
            f"Voice Error Retry Delay: {cls.VOICE_ERROR_RETRY_DELAY}s",
            f"Voice Initial Retries: {cls.VOICE_INITIAL_RETRIES}",
            f"Voice Initial Settle: {cls.VOICE_INITIAL_SETTLE_SECONDS}s",
            f"Voice Debounce: {cls.VOICE_DEBOUNCE_SECONDS}s",
            f"Discord Voice Log Level: {cls.DISCORD_VOICE_LOG_LEVEL}",
            f"Voice Guard Enabled: {cls.ENABLE_VOICE_GUARD}",
            f"Voice Events Reconnect Enabled: {cls.ENABLE_VOICE_EVENTS_RECONNECT}",
            f"TMDB API Key: {'Configured' if cls.TMDB_API_KEY else 'Not Configured'}",
            # Radarr summary
            (
                f"Radarr Instances: {', '.join(cls.RADARR_INSTANCES)}" if cls.RADARR_INSTANCES else (
                    f"Radarr (single): {'Configured' if (cls.RADARR_HOST and cls.RADARR_API_KEY) else 'Not Configured'}"
                )
            ),
            f"Overseerr: {'Configured' if (cls.OVERSEERR_URL and cls.OVERSEERR_API_KEY) else 'Not Configured'}",
            f"Request Channel: {cls.REQUEST_CHANNEL_ID if cls.REQUEST_CHANNEL_ID else 'Not Configured'}",
            f"Request Announce Channel: {cls.REQUEST_ANNOUNCE_CHANNEL_ID if cls.REQUEST_ANNOUNCE_CHANNEL_ID else 'Falls back to Request Channel'}",
            f"Overseerr Radarr Server ID: {cls.OVERSEERR_RADARR_SERVER_ID if cls.OVERSEERR_RADARR_SERVER_ID is not None else 'Overseerr default'}",
            f"Overseerr Sonarr Server ID: {cls.OVERSEERR_SONARR_SERVER_ID if cls.OVERSEERR_SONARR_SERVER_ID is not None else 'Overseerr default'}",
            f"Discord Token: {'Configured' if cls.DISCORD_TOKEN else 'Not Configured'}",
            f"Ko-fi URL: {cls.KOFI_URL if cls.KOFI_URL else 'Not Configured'}",
            f"Privacy Policy URL: {cls.PRIVACY_POLICY_URL if cls.PRIVACY_POLICY_URL else 'Not Configured'}",
            f"Privacy Contact: {cls.PRIVACY_CONTACT if cls.PRIVACY_CONTACT else 'Not Configured'}",
            f"Presence Updates Enabled: {cls.ENABLE_PRESENCE}",
            f"Presence Update Throttle: {cls.PRESENCE_UPDATE_THROTTLE}s",
            f"Presence Progress Enabled: {cls.ENABLE_PRESENCE_PROGRESS}",
            f"Presence Progress Interval: {cls.PRESENCE_PROGRESS_UPDATE_INTERVAL}s",
            f"Periodic Announcements Enabled: {cls.PERIODIC_ANNOUNCE_ENABLED}",
            f"Periodic Announcement Interval: {cls.PERIODIC_ANNOUNCE_INTERVAL}s",
            "-" * 50
        ]
        # Log each line separately for better formatting
        for line in config_lines:
            logger.info(line)

    @classmethod
    def get_radarr_instances(cls) -> list[dict]:
        """Return configured Radarr instances.
        Each item: {'name','display_name','host','port','api_key','use_ssl'}
        Supports both multi-instance and single-instance fallback.
        """
        instances: list[dict] = []
        if cls.RADARR_INSTANCES:
            for name in cls.RADARR_INSTANCES:
                up = name.upper()
                host = os.getenv(f'RADARR_{up}_HOST', '').strip()
                api_key = os.getenv(f'RADARR_{up}_API_KEY', '').strip()
                if not (host and api_key):
                    continue
                port_str = os.getenv(f'RADARR_{up}_PORT', '7878').strip()
                try:
                    port = int(port_str)
                except ValueError:
                    port = 7878
                use_ssl = os.getenv(f'RADARR_{up}_USE_SSL', 'false').strip().lower() in {'1','true','yes','y'}
                display = os.getenv(f'RADARR_{up}_DISPLAY_NAME', '').strip() or name.title()
                instances.append({
                    'name': name,
                    'display_name': display,
                    'host': host,
                    'port': port,
                    'api_key': api_key,
                    'use_ssl': use_ssl,
                })
        else:
            # Single-instance fallback
            if cls.RADARR_HOST and cls.RADARR_API_KEY:
                instances.append({
                    'name': 'default',
                    'display_name': 'Radarr',
                    'host': cls.RADARR_HOST,
                    'port': cls.RADARR_PORT,
                    'api_key': cls.RADARR_API_KEY,
                    'use_ssl': cls.RADARR_USE_SSL,
                })
        return instances
