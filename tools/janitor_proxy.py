#!/usr/bin/env python3
"""OpenAI-compatible Gemini reverse proxy for Termux (Android) + JanitorAI.com.

Zero third-party dependencies (pure Python 3.10+ standard library).
"""

from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

# SECURITY: Keep this list EMPTY in source control. Never embed real API keys.
EMBEDDED_KEYS: list[str] = []

UPSTREAM_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
MAX_REQUEST_BODY_BYTES = 4 * 1024 * 1024
MAX_UPSTREAM_BODY_BYTES = 8 * 1024 * 1024
DEFAULT_MODEL = "gemini-helium"
DEFAULT_TIMEOUT_SEC = 120
DEFAULT_RETRY_AFTER_SEC = 60.0
TRANSIENT_COOLDOWN_SEC = 15.0
MAX_RETRY_ATTEMPTS = 8

DEFAULT_MODELS: list[str] = [
    "gemini-helium",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
]

SAFETY_OFF_CATEGORIES: tuple[str, ...] = (
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
    "HARM_CATEGORY_CIVIC_INTEGRITY",
)

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
AUTH_ERROR_STATUS_CODES = frozenset({401, 403})

CORS_HEADERS: dict[str, str] = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": (
        "Authorization, Content-Type, X-Requested-With, HTTP-Referer, X-Title"
    ),
}

_RETRY_DELAY_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*s?\s*$", re.IGNORECASE)


def _log(message: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {message}", flush=True)


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = item.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result


def load_keys(keys_file: str | os.PathLike[str] | None = None) -> list[str]:
    """Load API keys from EMBEDDED_KEYS, keys file, and GEMINI_KEYS env var.

    Deduplicates while preserving order. Never logs raw key values.
    """
    collected: list[str] = []

    # (a) Embedded keys (intentionally empty by default).
    for key in EMBEDDED_KEYS:
        if isinstance(key, str) and key.strip():
            collected.append(key.strip())

    # (b) keys_file or ./keys.txt next to this script.
    if keys_file is not None:
        path = Path(keys_file)
    else:
        path = Path(__file__).resolve().parent / "keys.txt"

    if path.is_file():
        try:
            content = path.read_text(encoding="utf-8")
            for raw_line in content.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                collected.append(line)
        except OSError as exc:
            _log(f"WARNING: could not read keys file {path}: {exc}")

    # (c) GEMINI_KEYS env var (newline and/or comma separated).
    env_keys = os.environ.get("GEMINI_KEYS", "")
    if env_keys:
        for token in re.split(r"[,\r\n]+", env_keys):
            line = token.strip()
            if not line or line.startswith("#"):
                continue
            collected.append(line)

    return _dedupe_preserve_order(collected)


def parse_retry_delay(
    body: bytes | str | None,
    headers: Any = None,
    default: float = DEFAULT_RETRY_AFTER_SEC,
) -> float:
    """Extract retry delay in seconds from Gemini 429 JSON or Retry-After header."""
    if body:
        try:
            text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
            payload = json.loads(text)
            if isinstance(payload, dict):
                delay = _find_retry_delay(payload)
                if delay is not None:
                    return max(1.0, delay)
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    if headers is not None:
        ra = headers.get("Retry-After") if hasattr(headers, "get") else None
        if isinstance(ra, str) and ra.strip():
            match = _RETRY_DELAY_RE.match(ra)
            if match:
                try:
                    return max(1.0, float(match.group(1)))
                except ValueError:
                    pass

    return float(default)


def _find_retry_delay(obj: Any) -> float | None:
    if isinstance(obj, dict):
        if "retryDelay" in obj and isinstance(obj["retryDelay"], str):
            match = _RETRY_DELAY_RE.match(obj["retryDelay"])
            if match:
                try:
                    return float(match.group(1))
                except ValueError:
                    pass
        for val in obj.values():
            found = _find_retry_delay(val)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_retry_delay(item)
            if found is not None:
                return found
    return None


def _is_invalid_key_error(status_code: int, body: bytes) -> bool:
    if status_code not in AUTH_ERROR_STATUS_CODES:
        return False
    text = body.decode("utf-8", errors="ignore").upper()
    if "API_KEY_INVALID" in text or "INVALID_ARGUMENT" in text and "API KEY" in text:
        return True
    if "API KEY NOT VALID" in text or "API_KEY_EXPIRED" in text:
        return True
    return status_code == 401


class _KeyEntry:
    __slots__ = ("key", "cooldown_until", "dead")

    def __init__(self, key: str) -> None:
        self.key = key
        self.cooldown_until = 0.0
        self.dead = False


class KeyPool:
    """Thread-safe round-robin API key pool with cooldown and dead-key tracking."""

    def __init__(self, keys: list[str]) -> None:
        self._lock = threading.Lock()
        self._entries = [_KeyEntry(k) for k in keys]
        self._cursor = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def acquire(self) -> tuple[int, str] | None:
        """Return (index, key) for the next ready key, or None if none available."""
        with self._lock:
            total = len(self._entries)
            if total == 0:
                return None
            now = time.monotonic()
            for offset in range(total):
                idx = (self._cursor + offset) % total
                entry = self._entries[idx]
                if entry.dead:
                    continue
                if entry.cooldown_until > now:
                    continue
                self._cursor = (idx + 1) % total
                return idx, entry.key
            return None

    def mark_rate_limited(self, idx: int, retry_after_sec: float = DEFAULT_RETRY_AFTER_SEC) -> None:
        delay = max(1.0, float(retry_after_sec))
        with self._lock:
            if 0 <= idx < len(self._entries):
                self._entries[idx].cooldown_until = time.monotonic() + delay

    def mark_transient_error(self, idx: int) -> None:
        with self._lock:
            if 0 <= idx < len(self._entries):
                self._entries[idx].cooldown_until = max(
                    self._entries[idx].cooldown_until,
                    time.monotonic() + TRANSIENT_COOLDOWN_SEC,
                )

    def mark_dead(self, idx: int) -> None:
        with self._lock:
            if 0 <= idx < len(self._entries):
                self._entries[idx].dead = True
                self._entries[idx].cooldown_until = 0.0

    def stats(self) -> dict[str, int]:
        with self._lock:
            now = time.monotonic()
            total = len(self._entries)
            dead = 0
            cooling = 0
            ready = 0
            for entry in self._entries:
                if entry.dead:
                    dead += 1
                elif entry.cooldown_until > now:
                    cooling += 1
                else:
                    ready += 1
            return {
                "total": total,
                "ready": ready,
                "cooling": cooling,
                "dead": dead,
            }


def _extract_text_parts(content: Any) -> list[dict[str, str]]:
    """Convert OpenAI message content (string or list of parts) into Gemini text parts."""
    if content is None:
        return []
    if isinstance(content, str):
        return [{"text": content}] if content else []
    if isinstance(content, list):
        parts: list[dict[str, str]] = []
        for item in content:
            if isinstance(item, str):
                if item:
                    parts.append({"text": item})
            elif isinstance(item, dict):
                if item.get("type") == "text":
                    text = item.get("text")
                    if isinstance(text, str) and text:
                        parts.append({"text": text})
        return parts
    return []


def openai_to_gemini_payload(body: dict[str, Any], *, safety_off: bool = True) -> dict[str, Any]:
    """Translate an OpenAI chat.completions request body to a Gemini generateContent payload."""
    system_texts: list[str] = []
    contents: list[dict[str, Any]] = []

    messages = body.get("messages")
    if not isinstance(messages, list):
        messages = []

    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role", "user")).strip().lower()
        parts = _extract_text_parts(msg.get("content"))
        if not parts:
            continue

        if role in ("system", "developer"):
            for part in parts:
                text = part.get("text", "")
                if text:
                    system_texts.append(text)
            continue

        gemini_role = "model" if role == "assistant" else "user"

        # Merge consecutive messages of the same Gemini role.
        if contents and contents[-1]["role"] == gemini_role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": gemini_role, "parts": list(parts)})

    if not contents:
        contents.append({"role": "user", "parts": [{"text": " "}]})

    payload: dict[str, Any] = {"contents": contents}

    if system_texts:
        payload["systemInstruction"] = {
            "parts": [{"text": "\n\n".join(system_texts)}]
        }

    gen_cfg: dict[str, Any] = {}
    if body.get("temperature") is not None:
        gen_cfg["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        gen_cfg["topP"] = body["top_p"]
    if body.get("max_tokens") is not None:
        gen_cfg["maxOutputTokens"] = body["max_tokens"]

    stop = body.get("stop")
    if isinstance(stop, str) and stop:
        gen_cfg["stopSequences"] = [stop]
    elif isinstance(stop, list):
        stops = [s for s in stop if isinstance(s, str) and s]
        if stops:
            gen_cfg["stopSequences"] = stops

    if gen_cfg:
        payload["generationConfig"] = gen_cfg

    if safety_off:
        payload["safetySettings"] = [
            {"category": category, "threshold": "BLOCK_NONE"}
            for category in SAFETY_OFF_CATEGORIES
        ]

    return payload


def map_finish_reason(reason: str | None) -> str:
    """Map a Gemini finishReason to an OpenAI finish_reason."""
    if not reason:
        return "stop"
    upper = reason.upper()
    if upper == "STOP":
        return "stop"
    if upper == "MAX_TOKENS":
        return "length"
    if upper in ("SAFETY", "RECITATION"):
        return "content_filter"
    return "stop"


def _extract_visible_text(candidate: dict[str, Any]) -> str:
    """Extract non-thought text parts from a Gemini candidate."""
    content = candidate.get("content")
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if not isinstance(parts, list):
        return ""
    chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought") is True:
            continue
        text = part.get("text")
        if isinstance(text, str) and text:
            chunks.append(text)
    return "".join(chunks)


def _extract_usage(data: dict[str, Any]) -> dict[str, int]:
    meta = data.get("usageMetadata")
    if not isinstance(meta, dict):
        return {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
    return {
        "prompt_tokens": int(meta.get("promptTokenCount") or 0),
        "completion_tokens": int(meta.get("candidatesTokenCount") or 0),
        "total_tokens": int(meta.get("totalTokenCount") or 0),
    }


def gemini_to_openai_response(data: dict[str, Any], model: str) -> dict[str, Any]:
    """Translate a non-streaming Gemini response to OpenAI chat.completion JSON."""
    text = ""
    finish_reason = "stop"
    candidates = data.get("candidates")
    if isinstance(candidates, list) and candidates:
        first = candidates[0]
        if isinstance(first, dict):
            text = _extract_visible_text(first)
            finish_reason = map_finish_reason(first.get("finishReason"))

    now_ns = time.time_ns()
    return {
        "id": f"chatcmpl-{now_ns}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": text,
                },
                "finish_reason": finish_reason,
            }
        ],
        "usage": _extract_usage(data),
    }


def stream_gemini_sse_to_openai(
    resp: Any,
    model: str,
    write_fn: Callable[[bytes], None],
) -> None:
    """Read Gemini SSE stream and emit OpenAI chat.completion.chunk SSE frames."""
    chunk_id = f"chatcmpl-{time.time_ns()}"
    created = int(time.time())
    sent_role = False
    sent_finish = False

    def emit_chunk(delta: dict[str, Any], finish_reason: str | None) -> None:
        payload = {
            "id": chunk_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": delta,
                    "finish_reason": finish_reason,
                }
            ],
        }
        frame = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
        write_fn(frame)

    for raw_line in resp:
        if isinstance(raw_line, bytes):
            line = raw_line.decode("utf-8", errors="replace").strip()
        else:
            line = str(raw_line).strip()

        if not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if not data_str or data_str == "[DONE]":
            continue

        try:
            gem_chunk = json.loads(data_str)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(gem_chunk, dict):
            continue

        candidates = gem_chunk.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            continue
        first = candidates[0]
        if not isinstance(first, dict):
            continue

        delta_text = _extract_visible_text(first)
        raw_finish = first.get("finishReason")
        finish_reason: str | None = None
        if raw_finish:
            finish_reason = map_finish_reason(raw_finish)
            sent_finish = True

        delta: dict[str, Any] = {}
        if not sent_role and (delta_text or finish_reason is not None):
            delta["role"] = "assistant"
            sent_role = True
        if delta_text:
            delta["content"] = delta_text

        if not delta and finish_reason is None:
            continue

        emit_chunk(delta, finish_reason)

    if not sent_finish:
        emit_chunk({} if sent_role else {"role": "assistant"}, "stop")

    write_fn(b"data: [DONE]\n\n")


def _normalize_model(raw_model: Any) -> str:
    if not isinstance(raw_model, str):
        return DEFAULT_MODEL
    model = raw_model.strip()
    if model.startswith("models/"):
        model = model[len("models/"):]
    return model or DEFAULT_MODEL


class ProxyConfig:
    def __init__(
        self,
        *,
        key_pool: KeyPool,
        proxy_token: str | None,
        safety_off: bool,
        timeout: float,
    ) -> None:
        self.key_pool = key_pool
        self.proxy_token = proxy_token
        self.safety_off = safety_off
        self.timeout = timeout


def _extract_request_token(headers: Any) -> str:
    auth = headers.get("Authorization", "")
    if isinstance(auth, str):
        stripped = auth.strip()
        if stripped.lower().startswith("bearer "):
            return stripped[7:].strip()
    x_api_key = headers.get("x-api-key", "")
    if isinstance(x_api_key, str):
        return x_api_key.strip()
    return ""


def _call_upstream_with_retry(
    config: ProxyConfig,
    model: str,
    gem_payload: dict[str, Any],
    *,
    stream: bool,
) -> tuple[Any | None, int, bytes, dict[str, str]]:
    """Execute Gemini upstream request with key rotation and retry.

    Returns (response_or_none, status_code, error_body_bytes, extra_headers).
    When response_or_none is not None, caller owns closing it.
    """
    pool = config.key_pool
    total_keys = len(pool)
    if total_keys == 0:
        err = json.dumps({"error": {"message": "No Gemini API keys configured", "type": "server_error"}})
        return None, 503, err.encode("utf-8"), {}

    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    safe_model = urllib.parse.quote(model, safe="-._")
    url = f"{UPSTREAM_BASE_URL}/models/{safe_model}:{action}"
    req_bytes = json.dumps(gem_payload, ensure_ascii=False).encode("utf-8")
    max_attempts = min(total_keys, MAX_RETRY_ATTEMPTS)

    last_status = 503
    last_body = b'{"error":{"message":"All API keys are unavailable or cooling down","type":"rate_limit_error"}}'
    last_headers: dict[str, str] = {}

    for attempt in range(max_attempts):
        acquired = pool.acquire()
        if acquired is None:
            break
        idx, api_key = acquired

        req = urllib.request.Request(
            url,
            data=req_bytes,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
        )
        try:
            resp = urllib.request.urlopen(req, timeout=config.timeout)
            return resp, getattr(resp, "status", 200), b"", {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read(MAX_UPSTREAM_BODY_BYTES)
            status = exc.code
            headers = exc.headers
            exc.close()

            last_status = status
            last_body = err_body
            last_headers = {}
            if headers is not None and headers.get("Retry-After"):
                last_headers["Retry-After"] = str(headers.get("Retry-After")).strip()

            if status == 429:
                delay = parse_retry_delay(err_body, headers=headers, default=DEFAULT_RETRY_AFTER_SEC)
                pool.mark_rate_limited(idx, delay)
                _log(f"key#{idx} rate-limited (429), cooldown {delay:.1f}s (attempt {attempt + 1}/{max_attempts})")
                continue
            if _is_invalid_key_error(status, err_body):
                pool.mark_dead(idx)
                _log(f"key#{idx} marked dead (HTTP {status} invalid key)")
                continue
            if status in RETRYABLE_STATUS_CODES:
                pool.mark_transient_error(idx)
                _log(f"key#{idx} transient HTTP {status}, cooldown {TRANSIENT_COOLDOWN_SEC:.0f}s (attempt {attempt + 1}/{max_attempts})")
                continue
            return None, status, err_body, last_headers
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            pool.mark_transient_error(idx)
            last_status = 502
            last_body = json.dumps(
                {"error": {"message": f"Upstream network error: {exc}", "type": "upstream_error"}}
            ).encode("utf-8")
            _log(f"key#{idx} network error, cooldown {TRANSIENT_COOLDOWN_SEC:.0f}s (attempt {attempt + 1}/{max_attempts})")
            continue

    return None, last_status, last_body, last_headers


def _make_handler(config: ProxyConfig) -> type[BaseHTTPRequestHandler]:
    class JanitorProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            _log(f"{self.address_string()} - {format % args}")

        def _send_cors_headers(self) -> None:
            origin = (self.headers.get("Origin") or "").strip()
            self.send_header("Access-Control-Allow-Origin", origin if origin else "*")
            if origin:
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            req_headers = (self.headers.get("Access-Control-Request-Headers") or "").strip()
            if req_headers:
                self.send_header("Access-Control-Allow-Headers", req_headers)
            else:
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Authorization, Content-Type, X-API-Key, X-Requested-With, HTTP-Referer, X-Title, *",
                )
            self.send_header("Access-Control-Expose-Headers", "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "86400")

        def _send_json(
            self,
            status: int,
            payload: Any,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._send_cors_headers()
            if extra_headers:
                for key, value in extra_headers.items():
                    self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(data)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _send_error_json(
            self,
            status: int,
            message: str,
            err_type: str = "proxy_error",
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self._send_json(
                status,
                {"error": {"message": message, "type": err_type, "code": status}},
                extra_headers=extra_headers,
            )

        def _read_request_body(self) -> tuple[bytes | None, int, str]:
            te = (self.headers.get("Transfer-Encoding") or "").lower()
            if "chunked" in te:
                chunks: list[bytes] = []
                total = 0
                while True:
                    size_line = self.rfile.readline(65536)
                    if not size_line:
                        break
                    size_str = size_line.split(b";", 1)[0].strip()
                    try:
                        chunk_size = int(size_str, 16)
                    except ValueError:
                        return None, 400, "Invalid chunked transfer encoding"
                    if chunk_size < 0:
                        return None, 400, "Negative chunk size"
                    if chunk_size == 0:
                        # Consume trailing CRLF / headers
                        while True:
                            trailer = self.rfile.readline(65536)
                            if not trailer or trailer in (b"\r\n", b"\n"):
                                break
                        break
                    total += chunk_size
                    if total > MAX_REQUEST_BODY_BYTES:
                        return None, 413, f"Request body exceeds {MAX_REQUEST_BODY_BYTES} byte limit"
                    chunk = self.rfile.read(chunk_size)
                    chunks.append(chunk)
                    self.rfile.readline(65536)  # trailing CRLF after chunk
                return b"".join(chunks), 200, ""

            content_len_raw = self.headers.get("Content-Length", "0")
            try:
                content_len = int(content_len_raw)
            except ValueError:
                return None, 400, "Invalid Content-Length header"
            if content_len < 0:
                return None, 400, "Negative Content-Length header"
            if content_len > MAX_REQUEST_BODY_BYTES:
                return None, 413, f"Request body exceeds {MAX_REQUEST_BODY_BYTES} byte limit"
            return self.rfile.read(content_len), 200, ""

        def _check_auth(self, path: str) -> bool:
            if config.proxy_token is None:
                return True
            protected = (
                path.startswith("/v1")
                or path.endswith("/chat/completions")
                or path == "/models"
            )
            if not protected:
                return True
            supplied = _extract_request_token(self.headers)
            if not supplied or not hmac.compare_digest(supplied, config.proxy_token):
                self._send_error_json(401, "Invalid or missing API key", err_type="authentication_error")
                return False
            return True

        def _route_path(self) -> str:
            return urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            path = self._route_path()
            if path in ("/", "/health"):
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "keys": config.key_pool.stats(),
                        "auth_enabled": config.proxy_token is not None,
                        "safety_off": config.safety_off,
                    },
                )
                return

            if not self._check_auth(path):
                return

            if path in ("/v1/models", "/models", "/v1/chat/completions/models"):
                data = [
                    {
                        "id": model_id,
                        "object": "model",
                        "created": 1700000000,
                        "owned_by": "google",
                    }
                    for model_id in DEFAULT_MODELS
                ]
                self._send_json(200, {"object": "list", "data": data})
                return

            self._send_error_json(404, f"Not found: {path}", err_type="not_found")

        def do_POST(self) -> None:  # noqa: N802
            path = self._route_path()
            if not self._check_auth(path):
                return

            if path not in (
                "/v1/chat/completions",
                "/chat/completions",
                "/v1/chat/completions/chat/completions",
                "/v1",
            ):
                self._send_error_json(404, f"Not found: {path}", err_type="not_found")
                return

            raw_body, read_status, read_err = self._read_request_body()
            if raw_body is None:
                self._send_error_json(read_status, read_err, err_type="invalid_request_error")
                return
            try:
                req_body = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_error_json(400, f"Invalid JSON payload: {exc}", err_type="invalid_request_error")
                return

            if not isinstance(req_body, dict):
                self._send_error_json(400, "Request body must be a JSON object", err_type="invalid_request_error")
                return

            model = _normalize_model(req_body.get("model"))
            stream = bool(req_body.get("stream", False))
            gem_payload = openai_to_gemini_payload(req_body, safety_off=config.safety_off)

            upstream_resp, status, err_body, extra_headers = _call_upstream_with_retry(
                config,
                model,
                gem_payload,
                stream=stream,
            )
            if upstream_resp is None:
                msg = err_body.decode("utf-8", errors="replace").strip() or f"Upstream HTTP {status}"
                try:
                    parsed_err = json.loads(msg)
                    if isinstance(parsed_err, dict) and "error" in parsed_err:
                        self._send_json(status, parsed_err, extra_headers=extra_headers)
                        return
                except (json.JSONDecodeError, ValueError):
                    pass
                self._send_error_json(status, msg, err_type="upstream_error", extra_headers=extra_headers)
                return

            try:
                if stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self._send_cors_headers()
                    self.end_headers()

                    def write_chunk(chunk: bytes) -> None:
                        self.wfile.write(chunk)
                        self.wfile.flush()

                    try:
                        stream_gemini_sse_to_openai(upstream_resp, model, write_chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    self.close_connection = True
                    return

                resp_bytes = upstream_resp.read(MAX_UPSTREAM_BODY_BYTES + 1)
                if len(resp_bytes) > MAX_UPSTREAM_BODY_BYTES:
                    self._send_error_json(502, "Upstream response exceeded 8 MiB limit", err_type="upstream_error")
                    return

                try:
                    gem_data = json.loads(resp_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._send_error_json(502, f"Failed to decode Gemini response: {exc}", err_type="upstream_error")
                    return

                if not isinstance(gem_data, dict):
                    self._send_error_json(502, "Unexpected Gemini response format", err_type="upstream_error")
                    return

                openai_resp = gemini_to_openai_response(gem_data, model)
                self._send_json(200, openai_resp)
            finally:
                try:
                    upstream_resp.close()
                except Exception:
                    pass

    return JanitorProxyHandler


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OpenAI-compatible Gemini reverse proxy for Termux + JanitorAI.com",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=4000, help="Bind port (default: 4000)")
    parser.add_argument("--keys-file", default="keys.txt", help="Path to API keys file (default: keys.txt)")
    parser.add_argument(
        "--token",
        default=None,
        help="Proxy auth token (default: PROXY_TOKEN env var or auto-generated jproxy-<24hex>)",
    )
    parser.add_argument("--no-auth", action="store_true", help="Disable proxy authentication")
    parser.add_argument("--no-safety-off", action="store_true", help="Do not send BLOCK_NONE safety settings")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC, help="Upstream timeout in seconds (default: 120)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    keys = load_keys(args.keys_file)
    if not keys:
        _log("WARNING: No Gemini API keys loaded. Add keys to keys.txt or set GEMINI_KEYS.")

    if args.no_auth:
        proxy_token: str | None = None
    elif args.token is not None and args.token.strip():
        proxy_token = args.token.strip()
    else:
        env_token = os.environ.get("PROXY_TOKEN", "").strip()
        proxy_token = env_token if env_token else f"jproxy-{secrets.token_hex(12)}"

    config = ProxyConfig(
        key_pool=KeyPool(keys),
        proxy_token=proxy_token,
        safety_off=not args.no_safety_off,
        timeout=args.timeout,
    )

    handler_cls = _make_handler(config)
    server = ThreadingHTTPServer((args.host, args.port), handler_cls)

    token_display = proxy_token if proxy_token is not None else "(disabled via --no-auth)"
    print("=" * 60)
    print(" JanitorAI Gemini Proxy (Termux / Pure Python)")
    print("=" * 60)
    print(f" Keys loaded     : {len(keys)}")
    print(f" Safety BLOCK_NONE: {'ON' if config.safety_off else 'OFF'}")
    print(f" Local Proxy URL : http://{args.host}:{args.port}/v1/chat/completions")
    print(f" API Key (token) : {token_display}")
    print(" Recommended Model: gemini-helium (or gemini-3.5-flash-lite)")
    print("-" * 60)
    print(" Termux Public Tunnel (paste the https:// URL into JanitorAI):")
    print(f"   cloudflared tunnel --url http://127.0.0.1:{args.port}")
    print("   -> Proxy URL: https://<tunnel>.trycloudflare.com/v1/chat/completions")
    print("=" * 60, flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _log("Shutting down proxy...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
