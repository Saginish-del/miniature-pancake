"""HTTP/SSE server for Floor of Art — Netzach RP Web UI.

Pure Python 3.10+ stdlib (ThreadingHTTPServer). Supports both package import
(`python -m tools.rp_web.server`) and direct execution (`python server.py`).
"""

from __future__ import annotations

import argparse
import inspect
import json
import mimetypes
import posixpath
import sys
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

if __package__ in (None, ""):
    _THIS_DIR = Path(__file__).resolve().parent
    if str(_THIS_DIR) not in sys.path:
        sys.path.insert(0, str(_THIS_DIR))
    import contracts
    from prompt_builder import (
        build_character_generation_messages,
        build_request_messages,
        extract_active_text,
        parse_tagged_character,
    )
    from proxy_client import (
        ProxyError,
        check_proxy_health,
        complete_chat_once,
        ensure_proxy_running,
        stream_chat_completion,
    )
    from storage import RPStorage
else:
    from . import contracts
    from .prompt_builder import (
        build_character_generation_messages,
        build_request_messages,
        extract_active_text,
        parse_tagged_character,
    )
    from .proxy_client import (
        ProxyError,
        check_proxy_health,
        complete_chat_once,
        ensure_proxy_running,
        stream_chat_completion,
    )
    from .storage import RPStorage

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
ASSETS_DIR = BASE_DIR / "assets"

# Optional in-memory bundle map populated by single-file bundlers.
# Keys are POSIX relative paths such as "static/index.html" or "assets/netzach.jpg".
EMBEDDED_FILES: dict[str, bytes] = {}

MAX_JSON_BODY_BYTES = 4 * 1024 * 1024

mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("text/html; charset=utf-8", ".html")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/jpeg", ".jpeg")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/json; charset=utf-8", ".json")


def _guess_mime(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    if not mime:
        return "application/octet-stream"
    if mime.startswith("text/") and "charset=" not in mime:
        return f"{mime}; charset=utf-8"
    if mime == "application/javascript" and "charset=" not in mime:
        return f"{mime}; charset=utf-8"
    return mime


def _call_compat(fn: Callable[..., Any], **kwargs: Any) -> Any:
    """Call a sibling helper forwarding only keyword arguments it accepts."""
    sig = inspect.signature(fn)
    has_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if has_var_kw:
        return fn(**kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return fn(**filtered)


def _new_msg_id() -> str:
    return f"msg_{uuid.uuid4().hex[:12]}"


def _safe_rel_posix(raw_path: str) -> str | None:
    """Normalize a URL subpath and reject traversal attempts."""
    cleaned = unquote(raw_path).replace("\\", "/").lstrip("/")
    if "\x00" in cleaned:
        return None
    norm = posixpath.normpath(cleaned)
    if norm in ("", ".") or norm.startswith("../") or norm == "..":
        return None
    if "/../" in f"/{norm}/":
        return None
    return norm


def _safe_disk_file(root: Path, rel_posix: str) -> Path | None:
    try:
        root_resolved = root.resolve()
        candidate = (root_resolved / rel_posix).resolve()
        candidate.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    if not candidate.is_file():
        return None
    return candidate


def _format_export_txt(session: dict[str, Any], character: dict[str, Any] | None, user_name: str) -> str:
    char_name = (character or {}).get("name") or "Нетцах"
    title = session.get("title") or char_name
    lines = [f"=== {title} ===", f"Персонаж: {char_name}", f"Пользователь: {user_name}", ""]
    memories = session.get("memories") or []
    if memories:
        lines.append("--- Память ---")
        for mem in memories:
            lines.append(f"- {mem}")
        lines.append("")
    lines.append("--- Диалог ---")
    for msg in session.get("messages") or []:
        role = msg.get("role")
        speaker = char_name if role == "assistant" else user_name
        if msg.get("is_ooc"):
            speaker = f"{speaker} [OOC]"
        text = extract_active_text(msg)
        lines.append(f"{speaker}:")
        lines.append(text)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class RPAppServer(ThreadingHTTPServer):
    """Threading HTTP server holding shared RPStorage and runtime overrides."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        storage: RPStorage,
        proxy_url: str,
        proxy_token: str,
    ) -> None:
        self.storage = storage
        self.proxy_url_override = proxy_url
        self.proxy_token_override = proxy_token
        self.stream_lock = threading.Lock()
        super().__init__(server_address, RPRequestHandler)

    def get_proxy_config(self) -> tuple[str, str]:
        settings = self.storage.get_settings()
        url = (settings.get("proxy_url") or self.proxy_url_override or contracts.DEFAULT_PROXY_URL).strip()
        token = (settings.get("proxy_token") or self.proxy_token_override or contracts.DEFAULT_PROXY_TOKEN).strip()
        return url, token

    def get_proxy_health(self) -> dict[str, Any]:
        url, token = self.get_proxy_config()
        try:
            info = _call_compat(check_proxy_health, base_url=url, proxy_url=url, token=token, proxy_token=token)
        except Exception as exc:  # pragma: no cover - defensive
            return {"ok": False, "url": url, "error": str(exc)}
        if isinstance(info, dict):
            info.setdefault("url", url)
            info.setdefault("ok", False)
            return info
        return {"ok": bool(info), "url": url}


class RPRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler for static files, REST API, and SSE streaming."""

    protocol_version = "HTTP/1.1"
    server: RPAppServer

    def log_message(self, format: str, *args: Any) -> None:
        msg = format % args
        sys.stderr.write(f"[rp_web] {self.address_string()} - {msg}\n")

    # ------------------------------------------------------------------ helpers

    def _send_bytes(self, body: bytes, status: int, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for key, val in extra_headers.items():
                self.send_header(key, val)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(
            body,
            status,
            "application/json; charset=utf-8",
            {"Cache-Control": "no-store"},
        )

    def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._send_json({"ok": False, "error": message}, status=status)

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            raise ValueError("Request body too large")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid JSON body") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _serve_embedded_or_file(self, embed_key: str, disk_root: Path, rel_posix: str, cache_control: str) -> None:
        if embed_key in EMBEDDED_FILES:
            data = EMBEDDED_FILES[embed_key]
            self._send_bytes(
                data,
                HTTPStatus.OK,
                _guess_mime(embed_key),
                {"Cache-Control": cache_control},
            )
            return

        file_path = _safe_disk_file(disk_root, rel_posix)
        if file_path is None:
            self._send_error_json("File not found", HTTPStatus.NOT_FOUND)
            return
        try:
            data = file_path.read_bytes()
        except OSError:
            self._send_error_json("Failed to read file", HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self._send_bytes(
            data,
            HTTPStatus.OK,
            _guess_mime(file_path.name),
            {"Cache-Control": cache_control},
        )

    def _sse_write(self, event: dict[str, Any]) -> None:
        chunk = f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")
        self.wfile.write(chunk)
        self.wfile.flush()

    # ------------------------------------------------------------------ routing

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        try:
            if path == "/" or path == "/index.html":
                self._serve_embedded_or_file(
                    "static/index.html", STATIC_DIR, "index.html", "no-cache"
                )
                return

            if path.startswith("/static/"):
                rel = _safe_rel_posix(path[len("/static/") :])
                if not rel:
                    self._send_error_json("Invalid path", HTTPStatus.BAD_REQUEST)
                    return
                self._serve_embedded_or_file(
                    f"static/{rel}", STATIC_DIR, rel, "no-cache"
                )
                return

            if path.startswith("/assets/"):
                rel = _safe_rel_posix(path[len("/assets/") :])
                if not rel:
                    self._send_error_json("Invalid path", HTTPStatus.BAD_REQUEST)
                    return
                self._serve_embedded_or_file(
                    f"assets/{rel}", ASSETS_DIR, rel, "public, max-age=3600"
                )
                return

            if path == "/api/health":
                self._handle_health()
                return
            if path == "/api/bootstrap":
                self._handle_bootstrap()
                return
            if path == "/api/settings":
                self._send_json(self.server.storage.get_settings())
                return
            if path == "/api/characters":
                self._send_json({"characters": self.server.storage.list_characters()})
                return
            if path == "/api/sessions":
                char_id = (query.get("char_id") or [None])[0]
                self._send_json({"sessions": self.server.storage.list_sessions(char_id=char_id)})
                return
            if path.startswith("/api/sessions/"):
                rest = path[len("/api/sessions/") :]
                if rest.endswith("/export"):
                    sess_id = unquote(rest[: -len("/export")]).strip("/")
                    fmt = ((query.get("format") or ["txt"])[0] or "txt").lower()
                    self._handle_export_session(sess_id, fmt)
                    return
                sess_id = unquote(rest).strip("/")
                if sess_id and "/" not in sess_id:
                    session = self.server.storage.get_session(sess_id)
                    if not session:
                        self._send_error_json("Session not found", HTTPStatus.NOT_FOUND)
                        return
                    self._send_json(session)
                    return

            self._send_error_json("Not found", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error_json(f"Internal server error: {exc}", HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/chat/stream":
                self._handle_chat_stream()
                return

            if path == "/api/characters/generate":
                self._handle_generate_character()
                return

            if path == "/api/characters":
                body = self._read_json_body()
                if not (body.get("name") or "").strip():
                    self._send_error_json("Character name is required")
                    return
                char = self.server.storage.create_character(body)
                self._send_json(char, HTTPStatus.CREATED)
                return

            if path == "/api/sessions":
                body = self._read_json_body()
                char_id = (body.get("char_id") or contracts.NETZACH_CHARACTER["id"]).strip()
                title = body.get("title")
                session = self.server.storage.create_session(char_id=char_id, title=title)
                self._send_json(session, HTTPStatus.CREATED)
                return

            if path.startswith("/api/sessions/") and path.endswith("/reset"):
                sess_id = unquote(path[len("/api/sessions/") : -len("/reset")]).strip("/")
                session = self.server.storage.reset_session(sess_id)
                if not session:
                    self._send_error_json("Session not found", HTTPStatus.NOT_FOUND)
                    return
                self._send_json(session)
                return

            self._send_error_json("Not found", HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except KeyError as exc:
            self._send_error_json(str(exc), HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error_json(f"Internal server error: {exc}", HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/settings":
                body = self._read_json_body()
                updated = self.server.storage.update_settings(body)
                self._send_json(updated)
                return

            if path.startswith("/api/characters/"):
                char_id = unquote(path[len("/api/characters/") :]).strip("/")
                if not char_id or "/" in char_id:
                    self._send_error_json("Invalid character id", HTTPStatus.BAD_REQUEST)
                    return
                body = self._read_json_body()
                updated = self.server.storage.update_character(char_id, body)
                if not updated:
                    self._send_error_json("Character not found", HTTPStatus.NOT_FOUND)
                    return
                self._send_json(updated)
                return

            if path.startswith("/api/sessions/"):
                sess_id = unquote(path[len("/api/sessions/") :]).strip("/")
                if not sess_id or "/" in sess_id:
                    self._send_error_json("Invalid session id", HTTPStatus.BAD_REQUEST)
                    return
                body = self._read_json_body()
                updated = self.server.storage.update_session(sess_id, body)
                if not updated:
                    self._send_error_json("Session not found", HTTPStatus.NOT_FOUND)
                    return
                self._send_json(updated)
                return

            self._send_error_json("Not found", HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except KeyError as exc:
            self._send_error_json(str(exc), HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error_json(f"Internal server error: {exc}", HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path.startswith("/api/characters/"):
                char_id = unquote(path[len("/api/characters/") :]).strip("/")
                if not char_id or "/" in char_id:
                    self._send_error_json("Invalid character id", HTTPStatus.BAD_REQUEST)
                    return
                deleted = self.server.storage.delete_character(char_id)
                if not deleted:
                    self._send_error_json("Cannot delete character", HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "id": char_id})
                return

            if path.startswith("/api/sessions/"):
                sess_id = unquote(path[len("/api/sessions/") :]).strip("/")
                if not sess_id or "/" in sess_id:
                    self._send_error_json("Invalid session id", HTTPStatus.BAD_REQUEST)
                    return
                deleted = self.server.storage.delete_session(sess_id)
                if not deleted:
                    self._send_error_json("Session not found", HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"ok": True, "id": sess_id})
                return

            self._send_error_json("Not found", HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_error_json(f"Internal server error: {exc}", HTTPStatus.INTERNAL_SERVER_ERROR)

    # ----------------------------------------------------------------- handlers

    def _handle_health(self) -> None:
        proxy_info = self.server.get_proxy_health()
        self._send_json(
            {
                "ok": True,
                "proxy": proxy_info,
                "models": contracts.AVAILABLE_MODELS,
            }
        )

    def _handle_bootstrap(self) -> None:
        storage = self.server.storage
        settings = storage.get_settings()
        characters = storage.list_characters()
        active_char_id = contracts.NETZACH_CHARACTER["id"]
        if characters and not any(c.get("id") == active_char_id for c in characters):
            active_char_id = characters[0]["id"]

        sessions = storage.list_sessions(char_id=active_char_id)
        if not sessions:
            created = storage.create_session(char_id=active_char_id)
            sessions = [created]

        active_session = sessions[0]
        if "messages" not in active_session:
            loaded = storage.get_session(active_session["id"])
            if loaded:
                active_session = loaded

        self._send_json(
            {
                "settings": settings,
                "characters": characters,
                "active_char_id": active_char_id,
                "sessions": sessions,
                "active_session": active_session,
                "models": contracts.AVAILABLE_MODELS,
                "proxy": self.server.get_proxy_health(),
            }
        )

    def _handle_export_session(self, sess_id: str, fmt: str) -> None:
        session = self.server.storage.get_session(sess_id)
        if not session:
            self._send_error_json("Session not found", HTTPStatus.NOT_FOUND)
            return
        if fmt not in ("txt", "json"):
            fmt = "txt"

        if fmt == "json":
            body = json.dumps(session, ensure_ascii=False, indent=2).encode("utf-8")
            content_type = "application/json; charset=utf-8"
        else:
            char = self.server.storage.get_character(session.get("char_id", ""))
            user_name = self.server.storage.get_settings().get("user_name") or "Гость"
            text = _format_export_txt(session, char, user_name)
            body = text.encode("utf-8")
            content_type = "text/plain; charset=utf-8"

        filename = f"{sess_id}.{fmt}"
        self._send_bytes(
            body,
            HTTPStatus.OK,
            content_type,
            {
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    def _handle_generate_character(self) -> None:
        body = self._read_json_body()
        idea = (body.get("idea") or "").strip()
        if not idea:
            self._send_error_json("Field 'idea' is required")
            return

        settings = self.server.storage.get_settings()
        proxy_url, proxy_token = self.server.get_proxy_config()
        messages = _call_compat(build_character_generation_messages, idea=idea, settings=settings)
        try:
            raw = _call_compat(
                complete_chat_once,
                base_url=proxy_url,
                proxy_url=proxy_url,
                token=proxy_token,
                proxy_token=proxy_token,
                messages=messages,
                model=settings.get("model", contracts.DEFAULT_MODEL),
                temperature=min(float(settings.get("temperature", 0.9)), 1.1),
                max_tokens=min(int(settings.get("max_tokens", 2048)), 2048),
            )
        except ProxyError as exc:
            self._send_error_json(f"Proxy error: {exc}", HTTPStatus.BAD_GATEWAY)
            return
        except Exception as exc:
            self._send_error_json(f"Generation failed: {exc}", HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        card = _call_compat(parse_tagged_character, raw_text=raw, text=raw)
        self._send_json(card)

    def _handle_chat_stream(self) -> None:
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
            return

        sess_id = (body.get("session_id") or "").strip()
        mode = (body.get("mode") or "send").strip().lower()
        user_content = body.get("content") if body.get("content") is not None else ""
        if not isinstance(user_content, str):
            user_content = str(user_content)
        is_ooc = bool(body.get("is_ooc", False))

        if not sess_id:
            self._send_error_json("Field 'session_id' is required")
            return
        if mode not in ("send", "reroll", "continue"):
            self._send_error_json("Field 'mode' must be 'send', 'reroll', or 'continue'")
            return

        storage = self.server.storage
        session = storage.get_session(sess_id)
        if not session:
            self._send_error_json("Session not found", HTTPStatus.NOT_FOUND)
            return

        character = storage.get_character(session.get("char_id", ""))
        if not character:
            character = dict(contracts.NETZACH_CHARACTER)

        settings = storage.get_settings()
        proxy_url, proxy_token = self.server.get_proxy_config()
        now = int(time.time())

        messages: list[dict[str, Any]] = [dict(m) for m in (session.get("messages") or [])]
        memories: list[str] = list(session.get("memories") or [])

        created_assistant_placeholder = False
        target_msg_idx = -1
        swipe_index = 0
        base_text = ""
        context_messages: list[dict[str, Any]]

        if mode == "send":
            if not user_content.strip():
                self._send_error_json("Field 'content' is required for mode='send'")
                return
            user_msg = {
                "id": _new_msg_id(),
                "role": "user",
                "swipes": [user_content],
                "active_swipe": 0,
                "is_ooc": is_ooc,
                "created_at": now,
            }
            messages.append(user_msg)
            context_messages = list(messages)

            assistant_msg = {
                "id": _new_msg_id(),
                "role": "assistant",
                "swipes": [""],
                "active_swipe": 0,
                "is_ooc": False,
                "created_at": now,
            }
            messages.append(assistant_msg)
            target_msg_idx = len(messages) - 1
            swipe_index = 0
            created_assistant_placeholder = True
            session = storage.update_session(sess_id, {"messages": messages}) or session

        elif mode == "reroll":
            for idx in range(len(messages) - 1, -1, -1):
                if messages[idx].get("role") == "assistant":
                    target_msg_idx = idx
                    break
            if target_msg_idx == -1:
                self._send_error_json("No assistant message to reroll")
                return
            target_msg = dict(messages[target_msg_idx])
            swipes = list(target_msg.get("swipes") or [])
            swipes.append("")
            swipe_index = len(swipes) - 1
            target_msg["swipes"] = swipes
            target_msg["active_swipe"] = swipe_index
            messages[target_msg_idx] = target_msg
            context_messages = list(messages[:target_msg_idx])

        else:  # mode == "continue"
            for idx in range(len(messages) - 1, -1, -1):
                if messages[idx].get("role") == "assistant":
                    target_msg_idx = idx
                    break
            if target_msg_idx == -1:
                self._send_error_json("No assistant message to continue")
                return
            target_msg = dict(messages[target_msg_idx])
            swipes = list(target_msg.get("swipes") or [""])
            swipe_index = int(target_msg.get("active_swipe") or 0)
            if swipe_index < 0 or swipe_index >= len(swipes):
                swipe_index = len(swipes) - 1
            base_text = swipes[swipe_index] or ""
            target_msg["swipes"] = swipes
            target_msg["active_swipe"] = swipe_index
            messages[target_msg_idx] = target_msg
            context_messages = list(messages[: target_msg_idx + 1])

        prompt_messages = _call_compat(
            build_request_messages,
            char=character,
            character=character,
            session={"messages": context_messages, "memories": memories},
            settings=settings,
            session_messages=context_messages,
            messages=context_messages,
            memories=memories,
            mode=mode,
            is_continue=(mode == "continue"),
        )

        target_msg_id = messages[target_msg_idx]["id"]

        # Switch response into SSE mode
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        accumulated_parts: list[str] = []
        client_disconnected = False
        error_message: str | None = None

        def _persist_current(remove_if_empty: bool) -> dict[str, Any]:
            nonlocal session
            acc = "".join(accumulated_parts)
            current_text = base_text + acc if mode == "continue" else acc
            if mode in ("send", "reroll") and not acc.strip():
                if remove_if_empty:
                    if mode == "send" and created_assistant_placeholder:
                        updated_msgs = [m for m in messages if m.get("id") != target_msg_id]
                    elif mode == "reroll":
                        updated_msgs = [dict(m) for m in messages]
                        orig = dict(updated_msgs[target_msg_idx])
                        sw = list(orig.get("swipes") or [])
                        if len(sw) > 1 and swipe_index == len(sw) - 1 and not sw[-1].strip():
                            sw.pop()
                            orig["swipes"] = sw
                            orig["active_swipe"] = len(sw) - 1
                            updated_msgs[target_msg_idx] = orig
                    else:
                        updated_msgs = messages
                    session = storage.update_session(sess_id, {"messages": updated_msgs}) or session
                return session

            updated_msgs = [dict(m) for m in messages]
            msg_copy = dict(updated_msgs[target_msg_idx])
            sw = list(msg_copy.get("swipes") or [])
            while len(sw) <= swipe_index:
                sw.append("")
            sw[swipe_index] = current_text
            msg_copy["swipes"] = sw
            msg_copy["active_swipe"] = swipe_index
            updated_msgs[target_msg_idx] = msg_copy
            messages[target_msg_idx] = msg_copy
            session = storage.update_session(sess_id, {"messages": updated_msgs}) or session
            return session

        try:
            self._sse_write(
                {
                    "type": "start",
                    "message_id": target_msg_id,
                    "swipe_index": swipe_index,
                }
            )

            token_iter = _call_compat(
                stream_chat_completion,
                base_url=proxy_url,
                proxy_url=proxy_url,
                token=proxy_token,
                proxy_token=proxy_token,
                messages=prompt_messages,
                model=settings.get("model", contracts.DEFAULT_MODEL),
                temperature=float(settings.get("temperature", contracts.DEFAULT_TEMPERATURE)),
                max_tokens=int(settings.get("max_tokens", contracts.DEFAULT_MAX_TOKENS)),
            )

            for delta in token_iter:
                if not delta:
                    continue
                accumulated_parts.append(delta)
                self._sse_write({"type": "token", "text": delta})

        except (BrokenPipeError, ConnectionResetError):
            client_disconnected = True
        except OSError:
            client_disconnected = True
        except ProxyError as exc:
            error_message = str(exc)
        except Exception as exc:
            error_message = f"Stream error: {exc}"

        # Persist final or partial state cleanly
        has_new_text = bool("".join(accumulated_parts).strip())
        if error_message and not has_new_text:
            session = _persist_current(remove_if_empty=True)
        else:
            session = _persist_current(remove_if_empty=not has_new_text)

        if client_disconnected:
            return

        try:
            if error_message:
                self._sse_write({"type": "error", "message": error_message})
            else:
                final_msg = messages[target_msg_idx]
                self._sse_write(
                    {
                        "type": "done",
                        "message": final_msg,
                        "session": session,
                    }
                )
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


def _print_banner(host: str, port: int, proxy_url: str, proxy_info: dict[str, Any]) -> None:
    display_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{display_host}:{port}"
    proxy_ok = bool(proxy_info.get("ok"))
    proxy_status = "ONLINE" if proxy_ok else f"OFFLINE ({proxy_info.get('error', 'unreachable')})"
    border = "=" * 52
    print(border)
    print(f"  {contracts.APP_TITLE}")
    print(f"  Open in browser: {url}")
    if host == "0.0.0.0":
        print(f"  Listening on:    http://{host}:{port}")
    print(f"  Proxy ({proxy_url}): {proxy_status}")
    print(f"  Data dir:        {contracts.DATA_DIR / 'web'}")
    print(border)
    print("  Press Ctrl+C to stop.", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{contracts.APP_TITLE} web server")
    parser.add_argument("--host", default=contracts.DEFAULT_WEB_HOST, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=contracts.DEFAULT_WEB_PORT, help="Bind port (default: 5000)")
    parser.add_argument("--proxy-url", default=contracts.DEFAULT_PROXY_URL, help="Upstream proxy URL")
    parser.add_argument("--token", default=contracts.DEFAULT_PROXY_TOKEN, help="Upstream proxy token")
    parser.add_argument(
        "--no-autostart-proxy",
        action="store_true",
        help="Do not attempt to auto-start janitor_proxy.py",
    )
    args = parser.parse_args(argv)

    storage = RPStorage()

    # Apply CLI overrides to settings only if they differ from defaults or aren't set yet.
    current_settings = storage.get_settings()
    patch: dict[str, Any] = {}
    if args.proxy_url and args.proxy_url != current_settings.get("proxy_url"):
        if args.proxy_url != contracts.DEFAULT_PROXY_URL or not current_settings.get("proxy_url"):
            patch["proxy_url"] = args.proxy_url
    if args.token and args.token != current_settings.get("proxy_token"):
        if args.token != contracts.DEFAULT_PROXY_TOKEN or not current_settings.get("proxy_token"):
            patch["proxy_token"] = args.token
    if patch:
        storage.update_settings(patch)

    active_settings = storage.get_settings()
    effective_proxy_url = active_settings.get("proxy_url") or args.proxy_url
    effective_token = active_settings.get("proxy_token") or args.token

    if not args.no_autostart_proxy:
        try:
            _call_compat(
                ensure_proxy_running,
                base_url=effective_proxy_url,
                proxy_url=effective_proxy_url,
                token=effective_token,
                proxy_token=effective_token,
            )
        except Exception as exc:
            sys.stderr.write(f"[rp_web] proxy autostart skipped: {exc}\n")

    server = RPAppServer(
        (args.host, args.port),
        storage=storage,
        proxy_url=effective_proxy_url,
        proxy_token=effective_token,
    )
    proxy_info = server.get_proxy_health()
    _print_banner(args.host, args.port, effective_proxy_url, proxy_info)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[rp_web] Shutting down...", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
