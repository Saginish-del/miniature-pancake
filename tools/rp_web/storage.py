from __future__ import annotations

import json
import os
import time
import uuid
import threading
from pathlib import Path
from typing import Any, Optional, Tuple

try:
    from . import contracts
except ImportError:
    import contracts


class RPStorage:
    def __init__(self, data_dir: Optional[Path | str] = None):
        self._lock = threading.RLock()
        self.data_dir = Path(data_dir) if data_dir else contracts.DATA_DIR / "web"
        self.char_dir = self.data_dir / "characters"
        self.sess_dir = self.data_dir / "sessions"
        self.settings_file = self.data_dir / "settings.json"

        self._init_dirs()

    def _init_dirs(self) -> None:
        with self._lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.char_dir.mkdir(parents=True, exist_ok=True)
            self.sess_dir.mkdir(parents=True, exist_ok=True)

    def _atomic_write(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        temp_path = path.with_suffix(path.suffix + ".tmp")
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)

    # --- Settings ---

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            settings = dict(contracts.DEFAULT_SETTINGS)
            if self.settings_file.exists():
                try:
                    with open(self.settings_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict):
                            settings.update(data)
                except Exception:
                    pass
            return settings

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            settings = self.get_settings()
            settings.update(patch)
            self._atomic_write(self.settings_file, settings)
            return settings

    # --- Characters ---

    def list_characters(self) -> list[dict[str, Any]]:
        with self._lock:
            chars_map: dict[str, dict[str, Any]] = {}
            
            # Load builtins first
            for bc in contracts.BUILTIN_CHARACTERS:
                cid = bc["id"]
                chars_map[cid] = dict(bc)

            # Load custom or override character files
            if self.char_dir.exists():
                for p in self.char_dir.glob("*.json"):
                    try:
                        with open(p, "r", encoding="utf-8") as f:
                            cdata = json.load(f)
                            if isinstance(cdata, dict) and "id" in cdata:
                                cid = cdata["id"]
                                chars_map[cid] = cdata
                    except Exception:
                        pass

            return list(chars_map.values())

    def get_character(self, char_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            char_file = self.char_dir / f"{char_id}.json"
            if char_file.exists():
                try:
                    with open(char_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict):
                            return data
                except Exception:
                    pass

            # Fallback to builtins
            for bc in contracts.BUILTIN_CHARACTERS:
                if bc["id"] == char_id:
                    return dict(bc)

            return None

    def save_character(self, char: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "id" not in char or not char["id"]:
                char["id"] = f"char_{uuid.uuid4().hex[:10]}"
            
            char_id = char["id"]
            char_file = self.char_dir / f"{char_id}.json"
            self._atomic_write(char_file, char)
            return char

    def delete_character(self, char_id: str) -> bool:
        with self._lock:
            char_file = self.char_dir / f"{char_id}.json"
            if char_file.exists():
                try:
                    char_file.unlink()
                    return True
                except Exception:
                    return False

            # Check if builtin
            is_builtin = any(bc["id"] == char_id for bc in contracts.BUILTIN_CHARACTERS)
            if is_builtin:
                # Builtin without custom file can't be deleted, return False
                return False

            return False

    # --- Sessions ---

    def list_sessions(self, char_id: Optional[str] = None) -> list[dict[str, Any]]:
        with self._lock:
            sessions = []
            if self.sess_dir.exists():
                for p in self.sess_dir.glob("*.json"):
                    try:
                        with open(p, "r", encoding="utf-8") as f:
                            sdata = json.load(f)
                            if isinstance(sdata, dict):
                                if char_id and sdata.get("char_id") != char_id:
                                    continue
                                
                                msgs = sdata.get("messages", [])
                                message_count = len(msgs)
                                preview = ""
                                if message_count > 0:
                                    last_msg = msgs[-1]
                                    swipes = last_msg.get("swipes", [])
                                    active = last_msg.get("active_swipe", 0)
                                    if swipes and len(swipes) > active:
                                        preview = swipes[active]
                                    elif swipes:
                                        preview = swipes[0]

                                summary = {
                                    "id": sdata.get("id"),
                                    "char_id": sdata.get("char_id"),
                                    "title": sdata.get("title", "Chat"),
                                    "message_count": message_count,
                                    "preview": preview[:100],
                                    "created_at": sdata.get("created_at", 0),
                                    "updated_at": sdata.get("updated_at", 0),
                                }
                                sessions.append(summary)
                    except Exception:
                        pass

            sessions.sort(key=lambda x: x.get("updated_at", 0), reverse=True)
            return sessions

    def get_session(self, sess_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            sess_file = self.sess_dir / f"{sess_id}.json"
            if sess_file.exists():
                try:
                    with open(sess_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict):
                            return data
                except Exception:
                    pass
            return None

    def ensure_default_session(self, char_id: str) -> dict[str, Any]:
        with self._lock:
            sessions = self.list_sessions(char_id=char_id)
            if sessions:
                full = self.get_session(sessions[0]["id"])
                if full:
                    return full
            return self.create_session(char_id)

    def create_session(self, char_id: str, title: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            sess_id = f"sess_{uuid.uuid4().hex[:12]}"
            char = self.get_character(char_id)
            char_name = char.get("name", "Character") if char else "Character"
            greeting = char.get("greeting", "...") if char else "..."

            if not title:
                existing_count = len(self.list_sessions(char_id))
                title = f"{char_name} — #{existing_count + 1}"

            now = int(time.time())
            initial_msg = {
                "id": f"msg_{uuid.uuid4().hex[:12]}",
                "role": "assistant",
                "swipes": [greeting],
                "active_swipe": 0,
                "is_ooc": False,
                "created_at": now,
            }

            session = {
                "id": sess_id,
                "char_id": char_id,
                "title": title,
                "messages": [initial_msg],
                "memories": [],
                "created_at": now,
                "updated_at": now,
            }

            self._atomic_write(self.sess_dir / f"{sess_id}.json", session)
            return session

    def update_session(self, sess_id: str, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
        with self._lock:
            session = self.get_session(sess_id)
            if not session:
                return None
            session.update(patch)
            session["updated_at"] = int(time.time())
            self._atomic_write(self.sess_dir / f"{sess_id}.json", session)
            return session

    def delete_session(self, sess_id: str) -> bool:
        with self._lock:
            sess_file = self.sess_dir / f"{sess_id}.json"
            if sess_file.exists():
                try:
                    sess_file.unlink()
                    return True
                except Exception:
                    return False
            return False

    def reset_session(self, sess_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            session = self.get_session(sess_id)
            if not session:
                return None

            char_id = session.get("char_id")
            char = self.get_character(char_id) if char_id else None
            greeting = char.get("greeting", "...") if char else "..."

            now = int(time.time())
            initial_msg = {
                "id": f"msg_{uuid.uuid4().hex[:12]}",
                "role": "assistant",
                "swipes": [greeting],
                "active_swipe": 0,
                "is_ooc": False,
                "created_at": now,
            }

            session["messages"] = [initial_msg]
            session["updated_at"] = now
            self._atomic_write(self.sess_dir / f"{sess_id}.json", session)
            return session

    # --- Message & Swipe Helpers ---

    def append_message(
        self, sess_id: str, role: str, content: str, is_ooc: bool = False
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            session = self.get_session(sess_id)
            if not session:
                return None

            msg_id = f"msg_{uuid.uuid4().hex[:12]}"
            now = int(time.time())
            msg = {
                "id": msg_id,
                "role": role,
                "swipes": [content],
                "active_swipe": 0,
                "is_ooc": is_ooc,
                "created_at": now,
            }

            session.setdefault("messages", []).append(msg)
            session["updated_at"] = now
            self._atomic_write(self.sess_dir / f"{sess_id}.json", session)
            return session

    def add_swipe(self, sess_id: str, message_id: str, text: str) -> Optional[dict[str, Any]]:
        with self._lock:
            session = self.get_session(sess_id)
            if not session:
                return None

            found = False
            for msg in session.get("messages", []):
                if msg.get("id") == message_id:
                    msg.setdefault("swipes", []).append(text)
                    msg["active_swipe"] = len(msg["swipes"]) - 1
                    found = True
                    break

            if not found:
                return None

            session["updated_at"] = int(time.time())
            self._atomic_write(self.sess_dir / f"{sess_id}.json", session)
            return session

    def update_message_swipe(
        self, sess_id: str, message_id: str, swipe_index: int, text: str
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            session = self.get_session(sess_id)
            if not session:
                return None

            found = False
            for msg in session.get("messages", []):
                if msg.get("id") == message_id:
                    swipes = msg.get("swipes", [])
                    if 0 <= swipe_index < len(swipes):
                        swipes[swipe_index] = text
                        found = True
                    break

            if not found:
                return None

            session["updated_at"] = int(time.time())
            self._atomic_write(self.sess_dir / f"{sess_id}.json", session)
            return session

    def export_session(self, sess_id: str, fmt: str = "txt") -> Tuple[str, str, str]:
        with self._lock:
            session = self.get_session(sess_id)
            if not session:
                return ("not_found.txt", "text/plain; charset=utf-8", "Session not found.")

            title = session.get("title", "chat")
            safe_title = "".join(c if c.isalnum() or c in (' ', '_', '-') else '_' for c in title).strip()
            safe_title = safe_title.replace(' ', '_') or "chat"

            if fmt.lower() == "json":
                content_type = "application/json; charset=utf-8"
                filename = f"{safe_title}.json"
                body = json.dumps(session, ensure_ascii=False, indent=2)
                return (filename, content_type, body)
            else:
                content_type = "text/plain; charset=utf-8"
                filename = f"{safe_title}.txt"
                lines = [f"=== Transcript: {title} ===\n"]
                
                char = self.get_character(session.get("char_id", ""))
                char_name = char.get("name", "Character") if char else "Character"
                
                for msg in session.get("messages", []):
                    role = msg.get("role", "user")
                    is_ooc = msg.get("is_ooc", False)
                    swipes = msg.get("swipes", [])
                    active = msg.get("active_swipe", 0)
                    text = swipes[active] if swipes and len(swipes) > active else (swipes[0] if swipes else "")
                    
                    prefix = "[OOC] " if is_ooc else ""
                    if role == "assistant":
                        speaker = f"{prefix}{char_name}"
                    else:
                        speaker = f"{prefix}User"
                    
                    lines.append(f"{speaker}:\n{text}\n\n")

                body = "\n".join(lines)
                return (filename, content_type, body)
