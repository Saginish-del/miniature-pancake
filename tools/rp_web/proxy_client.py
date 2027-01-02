"""HTTP and SSE streaming client for local/remote janitor_proxy.

Zero third-party dependencies (pure Python 3.10+ stdlib).
"""

from __future__ import annotations

import atexit
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Generator


class ProxyError(RuntimeError):
    """Exception raised when an error occurs while communicating with the proxy."""

    def __init__(self, message: str, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


_spawned_processes: list[subprocess.Popen] = []


def _cleanup_processes() -> None:
    for proc in _spawned_processes:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


atexit.register(_cleanup_processes)


def check_proxy_health(proxy_url: str, token: str = "", timeout: float = 2.0) -> dict[str, Any]:
    """Check proxy status.

    First attempts GET {proxy_url}/health.
    On failure, falls back to GET {proxy_url}/v1/models with Bearer token.

    Always returns dict:
    {"ok": bool, "url": proxy_url, "keys": dict | None, "error": str | None}
    """
    base_url = proxy_url.rstrip("/")
    headers = {"User-Agent": "RPWeb-ProxyClient/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    # Attempt 1: /health
    health_url = f"{base_url}/health"
    req_health = urllib.request.Request(health_url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req_health, timeout=timeout) as resp:
            if resp.status == 200:
                body = resp.read().decode("utf-8", errors="replace")
                data = json.loads(body) if body.strip() else {}
                keys_info = data.get("keys") if isinstance(data, dict) else None
                return {
                    "ok": True,
                    "url": proxy_url,
                    "keys": keys_info,
                    "error": None,
                }
    except Exception as err_health:
        # Attempt 2: Fallback to /v1/models
        models_url = f"{base_url}/v1/models"
        req_models = urllib.request.Request(models_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req_models, timeout=timeout) as resp_m:
                if resp_m.status == 200:
                    return {
                        "ok": True,
                        "url": proxy_url,
                        "keys": None,
                        "error": None,
                    }
        except Exception as err_models:
            return {
                "ok": False,
                "url": proxy_url,
                "keys": None,
                "error": f"/health: {err_health}; /v1/models: {err_models}",
            }

    return {
        "ok": False,
        "url": proxy_url,
        "keys": None,
        "error": "Proxy health endpoint returned non-200 status",
    }


def find_local_proxy_script() -> Path | None:
    """Search for janitor_proxy.py script in known standard locations."""
    script_dir = Path(__file__).resolve().parent
    candidates = [
        Path.cwd() / "janitor_proxy.py",
        script_dir / "janitor_proxy.py",
        script_dir.parent / "janitor_proxy.py",
        script_dir.parent.parent / "janitor_proxy.py",
        Path.home() / "janitor_proxy.py",
        Path.home() / "janitor-gemini-proxy" / "janitor_proxy.py",
        Path.home() / "tg-scout" / "janitor_proxy.py",
    ]

    for path in candidates:
        if path.is_file():
            return path.resolve()
    return None


def ensure_proxy_running(proxy_url: str, token: str) -> tuple[dict[str, Any], subprocess.Popen | None]:
    """Ensure proxy is available. Spawns janitor_proxy.py locally if offline and present."""
    health = check_proxy_health(proxy_url, token=token, timeout=1.5)
    if health["ok"]:
        return health, None

    parsed = urllib.parse.urlsplit(proxy_url)
    hostname = parsed.hostname or "127.0.0.1"
    is_local = hostname in ("127.0.0.1", "localhost", "::1", "0.0.0.0")

    if not is_local:
        return health, None

    script_path = find_local_proxy_script()
    if not script_path:
        return health, None

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    cmd = [sys.executable, str(script_path), "--port", str(port)]
    if token:
        cmd.extend(["--token", token])
    else:
        cmd.append("--no-auth")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        _spawned_processes.append(proc)
    except Exception as spawn_err:
        health["error"] = f"Failed to launch local proxy process: {spawn_err}"
        return health, None

    deadline = time.time() + 6.0
    while time.time() < deadline:
        time.sleep(0.3)
        health = check_proxy_health(proxy_url, token=token, timeout=1.0)
        if health["ok"]:
            return health, proc

    return health, proc


def stream_chat_completion(
    proxy_url: str,
    token: str,
    model: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.95,
    max_tokens: int = 2048,
    timeout: float = 120.0,
) -> Generator[str, None, None]:
    """Stream SSE chat completions from the upstream proxy.

    Yields content text strings as chunks arrive.
    Raises ProxyError on HTTP/network errors.
    """
    base_url = proxy_url.rstrip("/")
    endpoint = f"{base_url}/v1/chat/completions"

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "RPWeb-ProxyClient/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }

    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(endpoint, data=data_bytes, headers=headers, method="POST")

    resp = None
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
            break
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            err_msg = f"HTTP {e.code}: {err_body}"
            try:
                parsed_err = json.loads(err_body)
                if isinstance(parsed_err, dict) and "error" in parsed_err:
                    err = parsed_err["error"]
                    err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            except Exception:
                pass
            last_exc = ProxyError(err_msg, status_code=e.code)
            if e.code in (401, 429, 502, 503, 504) and attempt < 2:
                time.sleep(0.25)
                continue
            raise last_exc from e
        except urllib.error.URLError as e:
            last_exc = ProxyError(f"Connection failed: {e.reason}", status_code=0)
            if attempt < 2:
                time.sleep(0.25)
                continue
            raise last_exc from e
        except Exception as e:
            raise ProxyError(f"Streaming request failed: {e}", status_code=0) from e

    if resp is None:
        raise last_exc or ProxyError("Streaming request failed", status_code=0)

    try:
        with resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        if data_str == "[DONE]":
                            return
                        continue
                    try:
                        payload_json = json.loads(data_str)
                        choices = payload_json.get("choices", [])
                        if choices:
                            delta = choices[0].get("delta", {})
                            content = delta.get("content")
                            if content:
                                yield content
                    except json.JSONDecodeError:
                        continue
    except ProxyError:
        raise
    except Exception as e:
        raise ProxyError(f"Error reading proxy stream: {e}", status_code=0) from e


def complete_chat_once(
    proxy_url: str,
    token: str,
    model: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.9,
    max_tokens: int = 2400,
    timeout: float = 60.0,
) -> str:
    """Non-streaming chat completion (used e.g. for AI character generator)."""
    base_url = proxy_url.rstrip("/")
    endpoint = f"{base_url}/v1/chat/completions"

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "RPWeb-ProxyClient/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }

    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(endpoint, data=data_bytes, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            res = json.loads(body)
            choices = res.get("choices", [])
            if not choices:
                raise ProxyError("No choices returned in response from proxy", status_code=resp.status)
            msg = choices[0].get("message", {})
            content = msg.get("content", "")
            return content
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        err_msg = f"HTTP {e.code}: {err_body}"
        try:
            parsed_err = json.loads(err_body)
            if isinstance(parsed_err, dict) and "error" in parsed_err:
                err = parsed_err["error"]
                err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        except Exception:
            pass
        raise ProxyError(err_msg, status_code=e.code) from e
    except urllib.error.URLError as e:
        raise ProxyError(f"Connection to proxy failed: {e.reason}", status_code=0) from e
    except ProxyError:
        raise
    except Exception as e:
        raise ProxyError(f"Proxy completion failed: {e}", status_code=0) from e