from typing import Optional, Dict, Any
import os
import json
import time
from datetime import timedelta
import xml.etree.ElementTree as ET
import requests
import logging

class VLCError(Exception):
    """Base exception for VLC controller errors"""
    pass

class VLCPlaylistError(VLCError):
    """Exception for VLC playlist-related errors"""
    pass

class VLCController:
    """Controller for VLC HTTP interface"""
    
    def __init__(self, host: Optional[str] = None, port: Optional[int] = None, 
                 password: Optional[str] = None, queue_backup_file: str = "queue_backup.json",
                 bot = None):
        """Initialize VLC controller
        
        Args:
            host: VLC HTTP interface host (defaults to config)
            port: VLC HTTP interface port (defaults to config)
            password: VLC HTTP interface password (defaults to config)
            queue_backup_file: Path to queue backup file for persistence
        """
        from ..config import Config
        self.host = host or Config.VLC_HOST
        self.port = port or Config.VLC_PORT
        self.password = password or Config.VLC_PASSWORD
        self.queue_backup_file = queue_backup_file
        self.logger = logging.getLogger(__name__)
        self.bot = bot
        
        # Queue management state
        self._queued_items = {}  # item_id -> queue_info
        self._shuffle_restore_queue = []  # List of items that need shuffle restored after playing
        self.queue_held = False  # Set by stop() so the monitor doesn't auto-start the queue; cleared once VLC plays again
        self.playback_commands = 0  # Play/stop/next commands sent so far; lets the monitor spot a status read they overtook
        self._expected_item_id = None  # Item we asked VLC to play; a track change to it is deliberate, not auto-advance
        
        # Load queue state from backup file
        self._load_queue_backup()

    def _load_queue_backup(self):
        """Load queue state from backup file"""
        try:
            if os.path.exists(self.queue_backup_file) and os.path.getsize(self.queue_backup_file) > 0:
                with open(self.queue_backup_file, 'r') as f:
                    backup_data = json.load(f)
                    
                # Convert old format to new format if needed
                if isinstance(backup_data, list) and backup_data and 'item_id' in backup_data[0]:
                    # Old format from previous queue system
                    self.logger.info("Found old queue format - clearing and starting fresh with new format")
                    self._queued_items = {}
                    self._shuffle_restore_queue = []
                    self._save_queue_backup()  # Save empty new format
                elif isinstance(backup_data, dict):
                    # New format
                    self._queued_items = backup_data.get('queued_items', {})
                    self._shuffle_restore_queue = backup_data.get('shuffle_restore_queue', [])
                    self.logger.info(f"Loaded queue backup: {len(self._queued_items)} queued items, {len(self._shuffle_restore_queue)} pending shuffle restores")
                else:
                    # Empty or invalid format
                    self._queued_items = {}
                    self._shuffle_restore_queue = []
        except Exception as e:
            self.logger.error(f"Error loading queue backup: {e}")
            self._queued_items = {}
            self._shuffle_restore_queue = []

    def _save_queue_backup(self):
        """Save current queue state to backup file"""
        try:
            backup_data = {
                'queued_items': dict(self._queued_items),
                'shuffle_restore_queue': list(self._shuffle_restore_queue),
                'backup_timestamp': __import__('time').time()
            }
            with open(self.queue_backup_file, 'w') as f:
                json.dump(backup_data, f, indent=2)
            self.logger.debug("Queue backup saved successfully")
        except Exception as e:
            self.logger.error(f"Error saving queue backup: {e}")

    def send_command(self, command: str, params: Optional[Dict[str, str]] = None) -> Optional[ET.Element]:
        """Send command to VLC HTTP interface
        
        Args:
            command: The VLC command to send
            params: Optional command parameters
            
        Returns:
            ElementTree root element of response XML or None on failure
        """
        if command.startswith("pl_") and command != "pl_delete":
            self.playback_commands += 1
        # Build parameters dict starting with the command
        all_params = {"command": command}
        if params:
            all_params.update(params)
        
        return self._make_request("status.xml", all_params)
    
    def _make_request(self, endpoint: str, params: Optional[Dict[str, str]] = None) -> Optional[ET.Element]:
        """Make a HTTP request to VLC interface with consistent error handling
        
        Args:
            endpoint: The endpoint path (e.g., 'status.xml', 'playlist.xml')
            params: Optional query parameters
            
        Returns:
            ElementTree root element of response XML or None on failure
        """
        try:
            url = f"http://{self.host}:{self.port}/requests/{endpoint}"
            
            response = requests.get(
                url,
                params=params,
                auth=('', self.password),
                timeout=5
            )
            
            self.logger.debug(f"VLC {endpoint} response code: {response.status_code}")
            
            if response.status_code == 200:
                return ET.fromstring(response.content)
            elif response.status_code == 401:
                self.logger.error(f"Authentication failed for {endpoint}. Check that VLC_PASSWORD matches VLC's Lua HTTP password")
                return None
            else:
                self.logger.warning(f"VLC {endpoint} request failed with status {response.status_code}")
                return None
        except requests.exceptions.ConnectionError:
            self.logger.debug(f"Could not connect to VLC HTTP interface for {endpoint}")
            return None
        except requests.exceptions.Timeout:
            self.logger.warning(f"VLC {endpoint} request timed out")
            return None
        except ET.ParseError as e:
            self.logger.error(f"Failed to parse VLC {endpoint} XML: {e}")
            return None
        except Exception as e:
            self.logger.error(f"Unexpected error getting VLC {endpoint}: {e}")
            return None

    def _parse_playlist_info(self, playlist=None):
        """Parse playlist XML to extract item information
        
        Args:
            playlist: Optional playlist XML element. If None, fetches current playlist.
            
        Returns:
            dict: Mapping of item_id -> {name, position, is_current}
        """
        if playlist is None:
            playlist = self.get_playlist()
        
        if playlist is None:
            return {}, None
        
        playlist_map = {}
        current_item_id = None
        
        for idx, item in enumerate(playlist.findall('.//leaf'), 1):
            item_id = item.get('id')
            item_name = item.get('name', 'Unknown')
            is_current = item.get('current') is not None
            
            if item_id:
                playlist_map[item_id] = {
                    'name': item_name,
                    'position': idx,
                    'is_current': is_current
                }
                
                if is_current:
                    current_item_id = item_id
        
        return playlist_map, current_item_id
        
    def get_playlist(self):
        """Get the current VLC playlist"""
        return self._make_request("playlist.xml")

    def export_playlist(self) -> Optional[list]:
        """Export current playlist to a list of dicts with basic fields.

        Returns a list like:
            [{ 'id': '123', 'name': 'Title', 'current': True/False }]

        Returns None if playlist cannot be fetched.
        """
        try:
            playlist = self.get_playlist()
            if not playlist:
                return None
            items = []
            for item in playlist.findall('.//leaf'):
                items.append({
                    'id': item.get('id'),
                    'name': item.get('name', ''),
                    'current': (item.get('current') is not None)
                })
            return items
        except Exception as e:
            self.logger.error(f"Failed to export playlist: {e}")
            return None

    def _uri_to_path(self, uri: str | None) -> Optional[str]:
        """Convert a VLC item URI to a local filesystem path when possible.

        Supports file:// URIs and plain absolute paths. Returns None if conversion
        is not possible.
        """
        try:
            if not uri:
                return None
            u = str(uri)
            # Handle file:// URIs
            if u.lower().startswith('file://'):
                import urllib.parse
                import pathlib
                # Strip the scheme
                path_part = u[7:]
                # URL-decode the path
                p = urllib.parse.unquote(path_part)
                
                # For Windows-style file URIs (file:///C:/path), remove extra leading slash
                if os.name == 'nt':
                    # Windows URIs have format: file:///C:/path/to/file
                    # After u[7:] we get: /C:/path/to/file
                    # After unquote: /C:/path/to/file
                    # We need to strip the leading / to get C:/path/to/file
                    # Check if this is a network path (file://IP/path or file://hostname/path)
                    # file:// URIs with double slashes mean network path (no leading /)
                    if not p.startswith('/'):
                        # This is a network path like: 192.168.1.100/share/path
                        # Convert to UNC path: \\192.168.1.100\share\path
                        unc_path = '\\\\' + p.replace('/', '\\')
                        self.logger.info(f"Network path conversion: {u} -> {unc_path}")
                        return unc_path
                    
                    # Windows local file: file:///C:/path
                    if len(p) > 2 and p[2] == ':':
                        # Remove the leading / to get C:/path/to/file
                        p = p[1:]
                        self.logger.debug(f"Windows local path conversion: {u} -> {p}")
                        return p
                    
                    # Fallback for other Windows paths
                    return p
                else:
                    # Unix/Linux URIs have format: file:///home/user/path
                    # After u[7:] we get: /home/user/path (correct)
                    # Check if this is a network path (file://IP/path)
                    if not p.startswith('/'):
                        # Network path on Unix - should be mounted
                        self.logger.debug(f"Unix network path: {u} -> {p}")
                        return p
                    
                    # Unix/Linux local file: file:///home/user/path
                    self.logger.debug(f"Unix local path conversion: {u} -> {p}")
                    return p
            # Fallback: if it looks like an absolute path, return as-is
            try:
                import pathlib
                pp = pathlib.Path(u)
                if pp.is_absolute():
                    return str(pp)
            except Exception:
                pass
            return None
        except Exception:
            return None

    def delete_playlist_item(self, item_id: str | int) -> bool:
        """Delete a playlist item by VLC item id using pl_delete.

        Returns True if VLC acknowledges the command.
        """
        try:
            res = self.send_command('pl_delete', {'id': str(item_id)})
            ok = res is not None
            if ok:
                self.logger.info(f"Deleted playlist item id={item_id}")
            else:
                self.logger.warning(f"VLC did not acknowledge delete for id={item_id}")
            return ok
        except Exception as e:
            self.logger.error(f"Error deleting playlist item {item_id}: {e}")
            return False

    def remove_missing_playlist_items(self) -> dict:
        """Scan the playlist and remove items whose underlying files are missing.
        
        Uses robust file existence checking that works with network shares on all platforms:
        - First tries os.path.exists() (fast, works for local files)
        - Falls back to os.stat() for network shares (more reliable on Windows)
        - Only skips deletion if file access is absolutely impossible

        Returns a dict: { 'removed': int, 'items': [ { 'id': str, 'name': str } ... ] }
        """
        result = {'removed': 0, 'items': []}
        try:
            playlist = self.get_playlist()
            if not playlist:
                return result
            removed_any = False
            for leaf in playlist.findall('.//leaf'):
                try:
                    item_id = leaf.get('id')
                    name = leaf.get('name', '')
                    uri = leaf.get('uri')
                    path = self._uri_to_path(uri) or name
                    
                    # Debug logging
                    self.logger.debug(f"Checking playlist item: name='{name}', uri='{uri}', resolved_path='{path}'")
                    
                    # Check if this is a network path (UNC path on Windows or network mount on Unix)
                    is_network_path = self._is_network_path(uri, path)
                    
                    exists = False
                    try:
                        # Ensure path is properly normalized for the OS
                        if path:
                            import pathlib
                            normalized_path = str(pathlib.Path(path))
                            
                            # Use robust file existence check that works with network shares
                            exists = self._file_exists_robust(normalized_path)
                            self.logger.debug(f"  Normalized path: '{normalized_path}', exists={exists}, is_network={is_network_path}")
                        else:
                            exists = False
                    except Exception as e:
                        self.logger.debug(f"  Error checking existence: {e}")
                        exists = False
                    
                    if not exists:

                        if item_id:
                            self.logger.warning(f"Missing file detected: '{name}' at '{path}', removing from playlist")
                            ok = self.delete_playlist_item(item_id)
                            if ok:
                                result['removed'] += 1
                                result['items'].append({'id': item_id, 'name': name})
                                removed_any = True
                        else:
                            self.logger.debug(f"Skipping deletion (no id) for missing item '{name}'")
                except Exception as e:
                    self.logger.debug(f"Error checking/removing playlist item: {e}")
            if removed_any:
                # Optionally refresh playlist to reflect changes
                try:
                    self.get_playlist()
                except Exception:
                    pass
            return result
        except Exception as e:
            self.logger.error(f"remove_missing_playlist_items error: {e}")
            return result
            return result
        except Exception as e:
            self.logger.error(f"remove_missing_playlist_items error: {e}")
            return result

    def remove_playlist_items_under(self, folder: str) -> dict:
        """Remove playlist items whose file lives under folder. The currently playing
        item is left alone so playback isn't cut off.

        Returns { 'removed': int, 'items': [ { 'id', 'name' } ], 'skipped_current': bool }
        """
        from ..config import path_is_under
        result = {'removed': 0, 'items': [], 'skipped_current': False}
        playlist = self.get_playlist()
        if not playlist:
            return result
        for leaf in playlist.findall('.//leaf'):
            path = self._uri_to_path(leaf.get('uri'))
            item_id = leaf.get('id')
            if not path or not item_id or not path_is_under(path, folder):
                continue
            if leaf.get('current') is not None:
                result['skipped_current'] = True
                continue
            if self.delete_playlist_item(item_id):
                result['removed'] += 1
                result['items'].append({'id': item_id, 'name': leaf.get('name', '')})
        return result

    def export_playlist_xspf(self) -> Optional[str]:
        """Export current playlist in XSPF format (as a UTF-8 XML string).

        VLC can load this .xspf file directly.
        """
        try:
            playlist = self.get_playlist()
            if not playlist:
                return None

            ns = "http://xspf.org/ns/0/"
            ET.register_namespace('', ns)
            pl_el = ET.Element(ET.QName(ns, 'playlist'), version="1")
            title_el = ET.SubElement(pl_el, ET.QName(ns, 'title'))
            title_el.text = "CtrlVee Playlist Export"
            tl_el = ET.SubElement(pl_el, ET.QName(ns, 'trackList'))

            count = 0
            for leaf in playlist.findall('.//leaf'):
                uri = leaf.get('uri')
                name = leaf.get('name', '')

                # Fallback: if no uri but name looks like an absolute existing path, convert to file URI
                if not uri and name:
                    try:
                        import pathlib
                        p = pathlib.Path(name)
                        if p.is_absolute() and p.exists():
                            uri = p.resolve().as_uri()
                    except Exception:
                        pass

                if not uri:
                    # Skip items without a resolvable URI
                    continue

                tr_el = ET.SubElement(tl_el, ET.QName(ns, 'track'))
                loc_el = ET.SubElement(tr_el, ET.QName(ns, 'location'))
                loc_el.text = uri
                if name:
                    t_el = ET.SubElement(tr_el, ET.QName(ns, 'title'))
                    t_el.text = name
                count += 1

            # Always return a valid XSPF document, even if empty
            return ET.tostring(pl_el, encoding='utf-8', xml_declaration=True).decode('utf-8')
        except Exception as e:
            self.logger.error(f"Failed to export playlist as XSPF: {e}")
            return None
            
    def play(self):
        """Start or resume playback"""
        return self.send_command("pl_play")
        
    def pause(self):
        """Pause playback. pl_pause is a toggle that also resumes or starts it, so never use that here."""
        return self.send_command("pl_forcepause")
        
    def stop(self):
        """Stop playback. Holds the soft queue so a user stop isn't undone by queue auto-play."""
        self.queue_held = True
        return self.send_command("pl_stop")
        
    def next(self):
        """Play next track: the soft queue's head if anything is queued, else VLC's next playlist item."""
        if self._queued_items:
            result = self.play_next_queued_item()
            if result.get("success"):
                return result
        return self.send_command("pl_next")
        
    def previous(self):
        """Play previous track"""
        return self.send_command("pl_previous")
        
    def seek(self, seconds):
        """Seek to a specific position"""
        return self.send_command("seek", {"val": str(seconds)})

    def seek_to(self, timestamp):
        """Seek to an absolute timestamp ('1:23:45', '83:10' or plain seconds) within the current item.

        Returns (ok, message) for the caller to show the user.
        """
        try:
            parts = [int(p) for p in str(timestamp).strip().split(":")]
            if not 1 <= len(parts) <= 3 or any(p < 0 for p in parts):
                raise ValueError
        except ValueError:
            return False, "Invalid timestamp. Use `h:mm:ss`, `mm:ss` or seconds, e.g. `1:23:45`."
        target = 0
        for p in parts:
            target = target * 60 + p

        status = self.get_status()
        try:
            length = int(status.findtext("length")) if status is not None else 0
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            return False, "Nothing with a known length is playing."
        fmt = lambda s: str(timedelta(seconds=s))
        # Seeking to the very end makes VLC auto-advance, so the last second is out of bounds too.
        if target >= length:
            return False, f"`{timestamp}` is past the end of this item ({fmt(length)})."
        if self.seek(target) is None:
            return False, "Could not seek."
        return True, f"Jumped to {fmt(target)} / {fmt(length)}."

    def get_status(self, enhanced: bool = False):
        """Get current VLC status
        
        Args:
            enhanced: If True, includes playlist position metadata
            
        Returns:
            ElementTree root element of status XML or None on failure
        """
        if enhanced:
            return self._get_enhanced_status()
        return self._make_request("status.xml")
    
    def _get_enhanced_status(self):
        """Get current VLC status with enhanced metadata"""
        status_xml = self.send_command("status")
        if not status_xml:
            return None
            
        # Get playlist information
        playlist_map, current_item_id = self._parse_playlist_info()
        
        if current_item_id and current_item_id in playlist_map:
            current_info = playlist_map[current_item_id]
            total_items = len(playlist_map)
            
            # Add playlist position info to the status XML
            pos_elem = ET.Element('playlist_position')
            pos_elem.text = f"{current_info['position']}/{total_items}"
            status_xml.append(pos_elem)
                
        return status_xml
        
    def play_item(self, item_id):
        """Play a specific item from the playlist"""
        self._expected_item_id = str(item_id)
        return self.send_command("pl_play", {"id": str(item_id)})
    
    def get_shuffle_state(self):
        """Check if shuffle is currently enabled"""
        status = self.get_status()
        if status:
            random_elem = status.find('random')
            return random_elem is not None and random_elem.text == 'true'
        return False
    
    def toggle_shuffle(self):
        """Toggle shuffle mode on/off"""
        return self.send_command("pl_random")
    
    def turn_off_shuffle(self) -> bool:
        """Shuffle off for good: a soft queue that paused it won't bring it back either."""
        status = self.get_status()
        if status is None:
            return False
        if any(q.get("restore_shuffle") for q in self._queued_items.values()):
            for q in self._queued_items.values():
                q["restore_shuffle"] = False
            self._save_queue_backup()
        if status.findtext("random") != "true":
            return True
        return self.toggle_shuffle() is not None and not self.get_shuffle_state()

    def get_repeat_state(self):
        """Check current repeat mode"""
        status = self.get_status()
        if status:
            repeat_elem = status.find('repeat')
            loop_elem = status.find('loop')
            if repeat_elem is not None and repeat_elem.text == 'true':
                return 'one'  # Repeat current item
            elif loop_elem is not None and loop_elem.text == 'true':
                return 'all'  # Repeat playlist
        return 'none'
    
    def move_item_to_position(self, item_id, position):
        """Move a playlist item to a specific position (0-based)
        
        Note: VLC 3.x has limited playlist modification support via HTTP interface.
        This method attempts to move items but may not work on all VLC versions.
        The soft queue system provides a fallback for reliable queueing.
        """
        result = self.send_command("pl_move", {"id": str(item_id), "psn": str(position)})
        if result is not None:
            self.logger.debug(f"Move command sent for item {item_id} to position {position}")
            return True
        return False
    
    def play_item_by_id(self, item_id):
        """Play a specific playlist item by its ID"""
        self._expected_item_id = str(item_id)
        result = self.send_command("pl_play", {"id": str(item_id)})
        if result is not None:
            self.logger.debug(f"Play command sent for item {item_id}")
            return True
        return False

    def set_rate(self, rate: float) -> bool:
        """Set VLC playback rate/speed.

        Args:
            rate: Playback rate (e.g., 1.0, 1.5, 0.5)

        Returns:
            True if the command was successfully sent (response not None), False otherwise.
        """
        try:
            # VLC HTTP interface accepts a 'rate' command with 'val' parameter
            res = self.send_command('rate', {'val': str(float(rate))})
            if res is not None:
                self.logger.info(f"Set VLC playback rate to {rate}")
                return True
            else:
                self.logger.debug(f"VLC did not return a response when setting rate to {rate}")
                return False
        except Exception as e:
            self.logger.error(f"Error setting VLC rate to {rate}: {e}")
            return False

    # ==========================
    # Subtitle track management
    # ==========================
    def set_subtitle_track(self, value: int | str) -> bool:
        """Set VLC subtitle track by absolute id (e.g., 0, 1, 2, ...); -1 turns subtitles off.

        Returns True if the command was acknowledged by VLC.
        """
        try:
            self.logger.info(f"Attempting to set subtitle track to value={value}")
            res = self.send_command('subtitle_track', {'val': str(value)})
            ok = res is not None
            if ok:
                self.logger.info(f"Set VLC subtitle track val={value} - SUCCESS")
            else:
                self.logger.warning(f"VLC did not acknowledge subtitle_track val={value}")
            return ok
        except Exception as e:
            self.logger.error(f"Error setting VLC subtitle track to {value}: {e}")
            return False

    # =======================
    # Audio track management
    # =======================
    def set_audio_track(self, value: int | str) -> bool:
        """Set VLC audio track by absolute id/index or relative step.

        Accepts an integer track value (e.g., 0, 1, 2, ...), or a relative
        step string like "+1" or "-1" when supported by VLC.

        Returns True if the command was acknowledged by VLC.
        """
        try:
            self.logger.info(f"Attempting to set audio track to value={value}")
            res = self.send_command('audio_track', {'val': str(value)})
            ok = res is not None
            if ok:
                self.logger.info(f"Set VLC audio track val={value} - SUCCESS")
            else:
                self.logger.warning(f"VLC did not acknowledge audio_track val={value}")
            return ok
        except Exception as e:
            self.logger.error(f"Error setting VLC audio track to {value}: {e}")
            return False

    def get_audio_tracks(self, status=None) -> Optional[list[dict]]:
        """Return available audio tracks with selection and display info.

        Parses VLC status.xml (`status`, or fetched now) for stream information to build an audio track list.
        Each track dict has: { 'id': int, 'name': str, 'selected': bool, 'index': int, 'stream_index': int }

        Returns None if status cannot be fetched.
        """
        try:
            if status is None:
                status = self.get_status()
            if status is None:
                return None

            node = status.find('audio')
            tracks: list[dict] = []
            if node is not None:
                for t in node.findall('track'):
                    raw_id = t.get('id')
                    tid = None
                    if raw_id is not None:
                        try:
                            tid = int(str(raw_id).strip())
                        except Exception:
                            tid = None
                    name_attr = t.get('name')
                    text_val = (t.text or '').strip()
                    name = name_attr if name_attr else (text_val if text_val else f"Track {raw_id if raw_id is not None else ''}")
                    selected = (str(t.get('selected', '')).strip().lower() in {'true', '1', 'yes'})
                    tracks.append({'id': tid, 'name': name, 'selected': selected})
                    self.logger.debug(f"Track from <audio>: id={tid}, name={name}, selected={selected}")

            streams: list[Dict[str, Any]] = []
            try:
                info_root = status.find('information')
                if info_root is not None:
                    for category in info_root.findall('category'):
                        cname = (category.get('name') or '')
                        lcname = cname.lower()
                        stream_index = None
                        try:
                            import re
                            m = re.search(r'stream\s*(\d+)', lcname)
                            if m:
                                stream_index = int(m.group(1))
                        except Exception:
                            stream_index = None

                        imap: Dict[str, str] = {}
                        for info in category.findall('info'):
                            k = (info.get('name') or '')
                            v = (info.text or '')
                            imap[k] = v

                        type_val = (imap.get('Type') or imap.get('type') or '').strip().lower()
                        if 'stream' in lcname and type_val in {'audio'}:
                            raw_id = (
                                imap.get('Track id') or imap.get('Track ID') or imap.get('track id') or
                                imap.get('TrackID') or imap.get('trackid') or imap.get('ID') or imap.get('id')
                            )
                            tid = None
                            if raw_id:
                                try:
                                    tid = int(str(raw_id).strip())
                                except Exception:
                                    tid = None

                            lang = (imap.get('Language') or imap.get('language') or '').strip()
                            desc = (imap.get('Description') or imap.get('description') or '').strip()
                            codec = (imap.get('Codec') or imap.get('codec') or '').strip()
                            channels = (
                                imap.get('Channels') or imap.get('channels') or
                                imap.get('Channel(s)') or imap.get('channel(s)') or ''
                            ).strip()

                            parts = [p for p in [lang, desc or None, codec or None, (f"{channels}ch" if channels else None)] if p]
                            name = ' / '.join(parts) if parts else (cname or 'Audio Stream')
                            streams.append({'id': tid, 'name': name, 'stream_index': stream_index, 'language': lang, 'description': desc})
            except Exception as e:
                self.logger.debug(f"Audio streams parse failed: {e}")

            filtered_tracks = []
            for tr in tracks:
                tid = tr.get('id')
                if tid is not None and tid < 0:
                    continue
                filtered_tracks.append(tr)
            tracks = filtered_tracks

            if streams:
                try:
                    streams.sort(key=lambda s: (s.get('stream_index') is None, s.get('stream_index')))
                except Exception:
                    pass

                id_to_idx: Dict[int, int] = {}
                name_to_idx: Dict[str, int] = {}
                id_to_stream_idx: Dict[int, int] = {}
                ui_counter = 1
                for s in streams:
                    sid = s.get('id')
                    sindex = s.get('stream_index')
                    if sid is not None and sid < 0:
                        continue
                    if sid is not None:
                        id_to_idx[sid] = ui_counter
                        if sindex is not None:
                            id_to_stream_idx[sid] = sindex
                    nm = (s.get('name') or '').strip().lower()
                    if nm:
                        name_to_idx[nm] = ui_counter
                    ui_counter += 1

                for tr in tracks:
                    ui_idx = None
                    stream_idx = None
                    tid = tr.get('id')
                    if tid is not None and tid in id_to_idx:
                        ui_idx = id_to_idx[tid]
                        stream_idx = id_to_stream_idx.get(tid)
                    else:
                        nm = (tr.get('name') or '').strip().lower()
                        if nm and nm in name_to_idx:
                            ui_idx = name_to_idx[nm]
                    tr['index'] = ui_idx
                    tr['stream_index'] = stream_idx

                if not tracks:
                    idx = 1
                    for s in streams:
                        if s.get('id') is not None and s.get('id') < 0:
                            continue
                        tracks.append({
                            'id': s.get('id'),
                            'name': s.get('name'),
                            'selected': False,
                            'index': idx,
                            'stream_index': s.get('stream_index'),
                            'language': s.get('language'),
                            'description': s.get('description')
                        })
                        idx += 1
            else:
                for idx, tr in enumerate(tracks, start=1):
                    tr['index'] = idx

            self.logger.debug(f"get_audio_tracks returning {len(tracks)} tracks")
            return tracks
        except Exception as e:
            self.logger.error(f"get_audio_tracks error: {e}")
            return None

    def get_subtitle_tracks(self, status=None) -> Optional[list[dict]]:
        """Return available subtitle tracks with selection info.

        Parses VLC status.xml (`status`, or fetched now) for stream information to build subtitle track list.
        Each track dict has: { 'id': int, 'name': str, 'selected': bool, 'index': int, 'stream_index': int }
        
        Note: VLC's HTTP API doesn't reliably expose which subtitle is currently selected,
        so 'selected' will always be False unless set externally by the caller.
        
        Returns None if status cannot be fetched.
        """
        try:
            if status is None:
                status = self.get_status()
            if status is None:
                return None
            
            # VLC uses <subtitle><track id=".." selected="true">Name</track></subtitle>
            node = status.find('subtitle')
            if node is None:
                # Some versions might use 'subtitles'
                node = status.find('subtitles')
            # Build initial track list from <subtitle>/<subtitles>
            tracks: list[dict] = []
            if node is not None:
                for t in node.findall('track'):
                    raw_id = t.get('id')
                    tid = None
                    if raw_id is not None:
                        try:
                            tid = int(str(raw_id).strip())
                        except Exception:
                            tid = None
                    name_attr = t.get('name')
                    text_val = (t.text or '').strip()
                    name = name_attr if name_attr else (text_val if text_val else f"Track {raw_id if raw_id is not None else ''}")
                    # Note: VLC HTTP API doesn't reliably report selected status
                    selected = False
                    tracks.append({'id': tid, 'name': name, 'selected': selected})
                    self.logger.debug(f"Track from <subtitle>: id={tid}, name={name}")

            # Parse stream categories to derive UI order (Stream 0, Stream 1, ...)
            streams: list[Dict[str, Any]] = []
            try:
                info_root = status.find('information')
                if info_root is not None:
                    for category in info_root.findall('category'):
                        cname = (category.get('name') or '')
                        lcname = cname.lower()
                        # Extract numeric stream index from name like "Stream 2"
                        stream_index = None
                        try:
                            import re
                            m = re.search(r'stream\s*(\d+)', lcname)
                            if m:
                                stream_index = int(m.group(1))
                        except Exception:
                            stream_index = None
                        # Collect key/values
                        imap: Dict[str, str] = {}
                        for info in category.findall('info'):
                            k = (info.get('name') or '')
                            v = (info.text or '')
                            imap[k] = v
                        type_val = (imap.get('Type') or imap.get('type') or '').strip().lower()
                        if 'stream' in lcname and type_val in {'subtitle', 'text', 'subtitles'}:
                            # Potential ID keys in different builds
                            raw_id = (imap.get('Track id') or imap.get('Track ID') or imap.get('track id') or
                                      imap.get('TrackID') or imap.get('trackid') or imap.get('ID') or imap.get('id'))
                            tid = None
                            if raw_id:
                                try:
                                    tid = int(str(raw_id).strip())
                                except Exception:
                                    tid = None
                            lang = (imap.get('Language') or imap.get('language') or '').strip()
                            desc = (imap.get('Description') or imap.get('description') or '').strip()
                            codec = (imap.get('Codec') or imap.get('codec') or '').strip()
                            parts = [p for p in [lang, desc or None, (codec if not desc else None)] if p]
                            name = ' / '.join(parts) if parts else (cname or 'Subtitle Stream')
                            streams.append({'id': tid, 'name': name, 'stream_index': stream_index, 'language': lang, 'description': desc})
            except Exception as e:
                self.logger.debug(f"Subtitle streams parse failed: {e}")

            # Filter out disable/off tracks (usually id=-1 or id=0 with name like "Disable" or "Off")
            # These shouldn't be in the user-facing list
            filtered_tracks = []
            for tr in tracks:
                tid = tr.get('id')
                name_lower = (tr.get('name') or '').strip().lower()
                # Skip tracks that are clearly "disable" options
                if tid is not None and tid < 0:
                    self.logger.debug(f"Filtering out disable track: id={tid}, name={tr.get('name')}")
                    continue
                if name_lower in {'disable', 'disabled', 'off', 'none'}:
                    self.logger.debug(f"Filtering out disable track by name: id={tid}, name={tr.get('name')}")
                    continue
                filtered_tracks.append(tr)
            tracks = filtered_tracks

            # If we have stream info, map tracks to UI order by id or name
            if streams:
                # Sort streams by numeric index if available, else keep order
                try:
                    streams.sort(key=lambda s: (s.get('stream_index') is None, s.get('stream_index')))
                except Exception:
                    pass
                # Build id->ui_index map (1-based, no gaps)
                id_to_idx: Dict[int, int] = {}
                name_to_idx: Dict[str, int] = {}
                # Also store stream_index for VLC API calls
                id_to_stream_idx: Dict[int, int] = {}
                ui_counter = 1
                for s in streams:
                    sid = s.get('id')
                    sindex = s.get('stream_index')
                    # Skip negative IDs in stream mapping too
                    if sid is not None and sid < 0:
                        continue
                    if sid is not None:
                        id_to_idx[sid] = ui_counter
                        if sindex is not None:
                            id_to_stream_idx[sid] = sindex
                    nm = (s.get('name') or '').strip().lower()
                    if nm:
                        name_to_idx[nm] = ui_counter
                    ui_counter += 1
                
                # Attach index to tracks for display and selection
                for tr in tracks:
                    ui_idx = None
                    stream_idx = None
                    tid = tr.get('id')
                    if tid is not None and tid in id_to_idx:
                        ui_idx = id_to_idx[tid]
                        stream_idx = id_to_stream_idx.get(tid)
                    else:
                        nm = (tr.get('name') or '').strip().lower()
                        if nm and nm in name_to_idx:
                            ui_idx = name_to_idx[nm]
                    tr['index'] = ui_idx
                    tr['stream_index'] = stream_idx


                # If tracks list was empty, create tracks purely from streams (excluding negative IDs)
                if not tracks:
                    idx = 1
                    for s in streams:
                        if s.get('id') is not None and s.get('id') < 0:
                            continue
                        tracks.append({
                            'id': s.get('id'), 
                            'name': s.get('name'), 
                            'selected': False,  # Caller must set this based on external tracking
                            'index': idx,
                            'stream_index': s.get('stream_index'),
                            'language': s.get('language'),
                            'description': s.get('description')
                        })
                        idx += 1
            else:
                # No stream info available, use simple enumeration for tracks
                for idx, tr in enumerate(tracks, start=1):
                    tr['index'] = idx
                    # Without stream info, we don't have stream_index, so it stays None

            self.logger.debug(f"get_subtitle_tracks returning {len(tracks)} tracks (after filtering)")
            return tracks
        except Exception as e:
            self.logger.error(f"get_subtitle_tracks error: {e}")
            return None

    def get_selected_subtitle_track_id(self) -> Optional[int]:
        """Return the currently selected subtitle track id/index, or None.
        
        Note: VLC's HTTP API doesn't reliably expose the selected subtitle track.
        This method is kept for compatibility but may not return accurate results.
        Consider tracking subtitle selection externally in your application.
        """
        tracks = self.get_subtitle_tracks()
        if not tracks:
            return None
        for tr in tracks:
            if tr.get('selected'):
                return tr.get('id') or tr.get('stream_index')
        return None
    
    def get_current_position(self):
        """Get the current item's position in the playlist"""
        playlist_map, current_item_id = self._parse_playlist_info()
        
        if current_item_id and current_item_id in playlist_map:
            return playlist_map[current_item_id]['position'] - 1  # Return 0-based position
        
        return None
    
    def queue_item_next(self, item_id, restore_shuffle=True):
        """
        Queue an item to play next using soft queue system (VLC 3.x compatible)
        
        This method doesn't physically move items in the playlist but tracks
        what should play next and handles it when tracks finish playing.
        
        Args:
            item_id: The playlist item ID to queue
            restore_shuffle: Whether to restore shuffle after the queued item plays
            
        Returns:
            dict: Status information about the queuing operation
        """
        try:
            # Get current state
            shuffle_was_on = self.get_shuffle_state()
            current_pos = self.get_current_position()
            
            if current_pos is None:
                return {"success": False, "error": "Could not determine current position"}
            
            self.logger.info(f"Soft-queuing item {item_id} to play next (shuffle was {'on' if shuffle_was_on else 'off'})")
            
            # If shuffle is on and this is the first queued item, temporarily disable it
            if shuffle_was_on and len(self._queued_items) == 0:
                self.toggle_shuffle()
            
            # For soft queue, we don't move items physically
            # Instead, we track the queue order in memory
            existing_queue_count = len(self._queued_items)
            queue_order = existing_queue_count + 1
            
            # Get item info for display
            playlist_map, _ = self._parse_playlist_info()
            item_name = "Unknown"
            
            if str(item_id) in playlist_map:
                item_name = playlist_map[str(item_id)]['name']
            
            # Track this queued item for soft queue management
            # For shuffle restoration: if shuffle was on when we started queuing,
            # the LAST item in the queue should restore it (not just the first)
            should_restore_shuffle = False
            if shuffle_was_on and len(self._queued_items) == 0:
                # This is the first item and shuffle was on - mark for restoration
                should_restore_shuffle = True
            elif len(self._queued_items) > 0:
                # Check if any existing item in the queue is marked for shuffle restoration
                for existing_item in self._queued_items.values():
                    if existing_item.get("restore_shuffle", False):
                        should_restore_shuffle = True
                        break
            
            queue_info = {
                "item_id": item_id,
                "item_name": item_name,
                "queue_order": queue_order,
                "shuffle_was_on": shuffle_was_on,
                "restore_shuffle": should_restore_shuffle,
                "queued_at_time": __import__('time').time(),
                "queue_type": "soft"  # Indicates this is a soft queue item
            }
            
            self._queued_items[item_id] = queue_info
            
            # Update all existing items to NOT restore shuffle (only the last one should)
            if should_restore_shuffle and len(self._queued_items) > 1:
                for existing_id, existing_item in self._queued_items.items():
                    if existing_id != item_id:  # Don't update the item we just added
                        existing_item["restore_shuffle"] = False
            
            # Add to shuffle restore queue if needed
            if shuffle_was_on and restore_shuffle:
                self._shuffle_restore_queue.append(item_id)
            
            # Save queue state to backup file
            self._save_queue_backup()
            
            result = {
                "success": True,
                "item_id": item_id,
                "item_name": item_name,
                "queue_order": queue_order,
                "total_queued": len(self._queued_items)
            }
            
            return result
            
        except Exception as e:
            self.logger.error(f"Error soft-queuing item: {e}")
            return {"success": False, "error": str(e)}
    
    def queue_after_current(self, items: list) -> None:
        """Put playlist items ((id, name), in order) at the front of the soft queue, turning shuffle
        off until the queue's last item like queue_item_next does."""
        shuffle_on = self.get_shuffle_state()
        if shuffle_on and not self._queued_items:
            self.toggle_shuffle()
        waiting = sorted(self._queued_items.values(), key=lambda q: q.get("queue_order", 0))
        restore = shuffle_on if not waiting else any(q.get("restore_shuffle") for q in waiting)
        new_ids = {item_id for item_id, _ in items}
        queue = [
            {"item_id": item_id, "item_name": name, "shuffle_was_on": shuffle_on,
             "queued_at_time": time.time(), "queue_type": "soft"} for item_id, name in items
        ] + [q for q in waiting if q["item_id"] not in new_ids]
        self._queued_items = {
            q["item_id"]: {**q, "queue_order": n, "restore_shuffle": restore and n == len(queue)}
            for n, q in enumerate(queue, 1)
        }
        self._save_queue_backup()

    def restore_shuffle_if_needed(self, was_shuffle_on):
        """
        Restore shuffle mode if it was previously enabled
        This should be called after a queued item finishes playing
        """
        if was_shuffle_on and not self.get_shuffle_state():
            self.logger.info("Restoring shuffle mode after queued item finished")
            return self.toggle_shuffle()
        return True
    
    def get_next_queued_item(self):
        """Get the next item that should play from the soft queue
        
        Returns:
            dict: Next queue item info or None if no items queued
        """
        if not self._queued_items:
            return None
        
        # Sort queued items by queue order to get the next one
        sorted_items = sorted(
            self._queued_items.items(), 
            key=lambda x: x[1].get('queue_order', 0)
        )
        
        if sorted_items:
            next_item_id, next_item_info = sorted_items[0]
            return {
                "item_id": next_item_id,
                "item_name": next_item_info.get("item_name", "Unknown"),
                "queue_order": next_item_info.get("queue_order", 0),
                "restore_shuffle": next_item_info.get("restore_shuffle", False)
            }
        
        return None
    
    def play_next_queued_item(self):
        """Play the next item from the soft queue
        
        Returns:
            dict: Result of playing the next queued item
        """
        playlist_map, _ = self._parse_playlist_info()
        while True:
            next_item = self.get_next_queued_item()
            if not next_item:
                return {"success": False, "error": "No items in queue"}
            item_id = next_item["item_id"]
            item_name = next_item["item_name"]
            live = playlist_map.get(str(item_id))
            if live and live["name"] == item_name:
                break
            # VLC ignores pl_play for an unknown id, so playing it would silently do nothing
            self.logger.warning(f"Dropping stale queued item {item_name} (ID: {item_id}): no longer in the VLC playlist")
            self._remove_from_queue(item_id)
        
        # Check if this is the last item in the queue before playing it
        remaining_queue_items = len(self._queued_items)
        should_restore_shuffle = next_item.get("restore_shuffle", False)
        
        # Play the item
        success = self.play_item_by_id(item_id)
        
        if success:
            # If this was the last item in the queue and it needs shuffle restored,
            # restore shuffle immediately when it starts playing (not when it ends)
            if remaining_queue_items == 1 and should_restore_shuffle:
                current_shuffle = self.get_shuffle_state()
                if not current_shuffle:
                    self.logger.info(f"Restoring shuffle mode - last queued item ({item_name}) is now playing")
                    self.toggle_shuffle()
            
            # Remove the item from the queue since we triggered it to play
            # (This will also clear shuffle restore queue if queue becomes empty)
            self._remove_from_queue(item_id)
            
            self.logger.info(f"Playing next queued item: {item_name} (ID: {item_id}) - removed from queue")
            return {
                "success": True,
                "item_id": item_id,
                "item_name": item_name,
                "queue_order": next_item["queue_order"]
            }
        else:
            self.logger.error(f"Failed to play queued item: {item_name} (ID: {item_id})")
            return {"success": False, "error": f"Failed to play item {item_id}"}

    def check_and_handle_queue_transition(self, current_item_id):
        """
        Check if we need to handle soft queue transitions and shuffle restoration
        This should be called from the monitoring system when track changes
        
        For soft queue: When a track ends naturally, we need to check if there's
        a queued item that should play next and trigger it.
        
        Args:
            current_item_id: The ID of the item that just started playing
            
        Returns:
            dict: Information about any queue transitions that occurred
        """
        transitions = []
        current_item_id = str(current_item_id)
        deliberate = current_item_id == self._expected_item_id
        self._expected_item_id = None

        head = self.get_next_queued_item()
        if current_item_id in self._queued_items and (deliberate or str(head["item_id"]) == current_item_id):
            # A queued item is now playing (its turn, or picked directly): it's no longer pending.
            # VLC advancing by itself to one further down the queue doesn't count, or it would skip the line
            item_name = self._queued_items[current_item_id].get("item_name", "Unknown")
            self.logger.info(f"Soft-queued item now playing: {item_name} (ID: {current_item_id})")
            self._remove_from_queue(current_item_id)
            transitions.append({"action": "queued_item_started", "item_id": current_item_id,
                                "item_name": item_name, "success": True})
        elif not deliberate and self._queued_items:
            # VLC auto-advanced (or pl_next) to some other item: the queue takes priority
            play_result = self.play_next_queued_item()
            if play_result.get("success"):
                transitions.append({"action": "auto_play_next_queued", "item_id": play_result["item_id"],
                                    "item_name": play_result["item_name"], "success": True})
                self.logger.info(f"Automatically playing next queued item: {play_result['item_name']}")

        # Save backup after any queue state changes (if any transitions occurred)
        if transitions:
            self._save_queue_backup()
        
        return {
            "transitions": transitions,
            "active_queue_items": len(self._queued_items),
            "pending_shuffle_restores": len(self._shuffle_restore_queue)
        }
    
    def get_queue_status(self):
        """Get current queue status information"""
        return {
            "queued_items": dict(self._queued_items),
            "shuffle_restore_queue": list(self._shuffle_restore_queue),
            "shuffle_currently_on": self.get_shuffle_state()
        }
    
    def clear_queue_tracking(self):
        """Clear all queue tracking state (useful for reset/cleanup)"""
        self._queued_items.clear()
        self._shuffle_restore_queue.clear()  # Also clear shuffle restore queue
        self._save_queue_backup()
        self.logger.info("Cleared all queue tracking state including shuffle restore queue")

    def remove_from_queue_by_order(self, queue_order: int):
        """Remove a queued item by its queue order number.

        Returns dict with success and optional details.
        """
        try:
            target_id = None
            for item_id, info in self._queued_items.items():
                if info.get('queue_order') == int(queue_order):
                    target_id = item_id
                    break
            if not target_id:
                return {"success": False, "error": f"Queue order {queue_order} not found"}
            name = self._queued_items[target_id].get('item_name', 'Unknown')
            self._remove_from_queue(target_id)
            return {"success": True, "removed_item_id": target_id, "item_name": name}
        except Exception as e:
            self.logger.error(f"remove_from_queue_by_order error: {e}")
            return {"success": False, "error": str(e)}

    def remove_from_queue_by_playlist_number(self, number: int):
        """Remove a queued item by its playlist number (1-based)."""
        try:
            playlist_map, _ = self._parse_playlist_info()
            # Find item_id with matching position
            target_id = None
            for item_id, info in playlist_map.items():
                if info.get('position') == int(number):
                    target_id = item_id
                    break
            if not target_id:
                return {"success": False, "error": f"Playlist number {number} not found"}
            if target_id not in self._queued_items:
                return {"success": False, "error": f"Playlist #{number} is not queued"}
            name = self._queued_items[target_id].get('item_name', playlist_map[target_id]['name'])
            self._remove_from_queue(target_id)
            return {"success": True, "removed_item_id": target_id, "item_name": name}
        except Exception as e:
            self.logger.error(f"remove_from_queue_by_playlist_number error: {e}")
            return {"success": False, "error": str(e)}
    
    def enqueue_item(self, item_id):
        """Add an item to the end of the playlist"""
        # VLC's enqueue command - adds to end of playlist
        return self.send_command("in_enqueue", {"id": str(item_id)})

    def enqueue_path(self, file_path: str) -> bool:
        """Add a local file path to the end of the playlist.

        Uses VLC HTTP command 'in_enqueue' with 'input' parameter.
        Escapes path as a file URI.
        """
        try:
            # Convert to file URI using pathlib for correctness
            import pathlib
            p = pathlib.Path(file_path).resolve()
            uri = p.as_uri()
            result = self.send_command("in_enqueue", {"input": uri})
            return result is not None
        except Exception as e:
            self.logger.error(f"enqueue_path failed for {file_path}: {e}")
            return False
    
    def smart_queue(self, item_id, behavior="auto"):
        """
        Intelligently queue an item based on current state and user preference
        
        Args:
            item_id: The playlist item ID to queue
            behavior: Queuing behavior
                - "auto": Smart default behavior
                - "play_now": Play immediately
                - "queue_next": Queue to play next (disable shuffle temporarily)
                - "add_to_end": Add to end of playlist
        
        Returns:
            dict: Result of the queuing operation
        """
        shuffle_on = self.get_shuffle_state()
        
        if behavior == "play_now":
            return {
                "success": bool(self.play_item(item_id)),
                "action": "played_immediately",
                "shuffle_affected": False
            }
        elif behavior == "add_to_end":
            return {
                "success": bool(self.enqueue_item(item_id)),
                "action": "added_to_end",
                "shuffle_affected": False
            }
        elif behavior == "queue_next":
            return self.queue_item_next(item_id)
        else:  # "auto"
            return self.queue_item_next(item_id)

    def _remove_from_queue(self, item_id):
        """
        Remove an item from the queue and handle shuffle restoration if needed
        
        Args:
            item_id: The item ID to remove from the queue
        """
        if item_id not in self._queued_items:
            self.logger.debug(f"Item {item_id} not in queue - nothing to remove")
            return
        
        # Get the item info before removing it
        queue_info = self._queued_items[item_id]
        should_restore_shuffle = queue_info.get("restore_shuffle", False)
        
        # Remove from the main queue
        del self._queued_items[item_id]
        self.logger.debug(f"Removed item {item_id} from queue")
        
        # If the queue is now empty, clear the shuffle restore queue too
        if len(self._queued_items) == 0:
            self._shuffle_restore_queue.clear()
            self.logger.debug("Queue is empty - cleared shuffle restore queue")
        
        # Save the updated queue state
        self._save_queue_backup()
        self.logger.debug(f"Queue state saved after removing item {item_id}")

    def _handle_queued_item_finished(self, item_id):
        """
        Handle when a queued item finishes playing (track ends naturally)
        
        Note: Shuffle restoration now happens when the LAST item STARTS playing,
        not when it finishes. This method mainly handles cleanup.
        
        Args:
            item_id: The item ID that just finished playing
        """
        if item_id not in self._shuffle_restore_queue:
            self.logger.debug(f"Item {item_id} finished but was not in shuffle restore queue")
            return
        
        # Remove from shuffle restore queue since this item finished
        # (shuffle should have already been restored when the last item started playing)
        self._shuffle_restore_queue.remove(item_id)
        self.logger.debug(f"Removed finished item {item_id} from shuffle restore queue")
        
        # Note: We no longer restore shuffle here - it happens when the last item starts playing
        # This prevents the delay between queue finishing and shuffle being restored
        
        # Save the updated state
        self._save_queue_backup()
    
    def _file_exists_robust(self, path: str) -> bool:
        """Check if a file exists using multiple methods for reliability.
        
        Works with both local files and network shares:
        1. First tries os.path.exists() (fast, works for local)
        2. Falls back to os.stat() (works better with network shares)
        
        Returns True only if the file definitely exists.
        """
        try:
            # First, try the fast method
            if os.path.exists(path):
                return True
            
            # If that fails, try os.stat() which works better with network shares
            # os.stat() will raise FileNotFoundError if file doesn't exist
            try:
                os.stat(path)
                self.logger.debug(f"File exists (detected via os.stat): {path}")
                return True
            except (FileNotFoundError, OSError) as e:
                self.logger.debug(f"File does not exist (os.stat failed): {path} - {type(e).__name__}")
                return False
        except Exception as e:
            self.logger.debug(f"Unexpected error checking file: {path} - {e}")
            return False
    
    def _is_network_path(self, uri: str | None, path: str | None) -> bool:
        """Check if a path is a network path that should be protected from deletion.
        
        Detects:
        - file://IP_ADDRESS/... (SMB shares via IP, e.g., file://192.168.1.100/share/file)
        - file://HOSTNAME/... (SMB shares via hostname)
        - UNC paths (\\server\share, //server/share)
        - Linux network mounts (/mnt/, /media/)
        """
        import re
        
        # Check the raw URI first
        if uri:
            uri_lower = str(uri).lower()
            # file://192.168.x.x/... pattern
            if re.search(r'file://\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/', uri_lower):
                self.logger.debug(f"Detected network path (SMB via IP): {uri}")
                return True
            # file://hostname/... pattern (non-IP domain/hostname)
            # file:// URLs with network hosts don't have triple slashes after file://
            if uri_lower.startswith('file://') and not uri_lower.startswith('file:///'):
                # file://hostname/path (only two slashes) indicates network path
                self.logger.debug(f"Detected network path (SMB via hostname): {uri}")
                return True
        
        # Check the resolved path
        if path:
            path_str = str(path)
            # UNC paths: \\server\share or //server/share
            if path_str.startswith('\\\\') or path_str.startswith('//'):
                self.logger.debug(f"Detected network path (UNC): {path}")
                return True
            # Linux network mounts
            if path_str.startswith('/mnt/') or path_str.startswith('/media/'):
                self.logger.debug(f"Detected network mount: {path}")
                return True
        
        return False


# Error classes for VLC operations
class VLCConnectionError(VLCError):
    """Raised when there's an error connecting to VLC"""
    pass

class VLCCommandError(VLCError):
    """Raised when a VLC command fails"""
    pass
