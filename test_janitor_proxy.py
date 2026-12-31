#!/usr/bin/env python3
"""Offline unit and end-to-end tests for tools/janitor_proxy.py."""

from __future__ import annotations

import http.client
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error

TOOLS_DIR = Path(__file__).resolve().parent / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import janitor_proxy  # noqa: E402


class _FakeHTTPResponse:
    """Minimal file-like HTTP response stand-in for mocked urlopen calls."""

    def __init__(self, body: bytes | list[bytes], status: int = 200) -> None:
        self.status = status
        self.closed = False
        if isinstance(body, list):
            self._lines = list(body)
            self._raw = b"".join(body)
        else:
            self._raw = body
            self._lines = body.splitlines(keepends=True)

    def read(self, amt: int = -1) -> bytes:
        if amt is None or amt < 0:
            return self._raw
        return self._raw[:amt]

    def __iter__(self):
        return iter(self._lines)

    def close(self) -> None:
        self.closed = True


def _make_http_error(
    url: str,
    code: int,
    body: bytes,
    headers: dict[str, str] | None = None,
) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url=url,
        code=code,
        msg=f"HTTP {code}",
        hdrs=headers or {},
        fp=io.BytesIO(body),
    )


class TestSecurityAndConfig(unittest.TestCase):
    def test_embedded_keys_is_empty(self) -> None:
        self.assertEqual(janitor_proxy.EMBEDDED_KEYS, [])

    def test_load_keys_from_file_ignores_blanks_and_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            keys_path = Path(tmpdir) / "keys.txt"
            keys_path.write_text(
                "\n".join(
                    [
                        "# Primary keys",
                        "   ",
                        "fake-key-alpha",
                        "  # indented comment",
                        "fake-key-beta  ",
                        "fake-key-alpha",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"GEMINI_KEYS": ""}, clear=False):
                with mock.patch.object(janitor_proxy, "EMBEDDED_KEYS", []):
                    keys = janitor_proxy.load_keys(keys_path)
        self.assertEqual(keys, ["fake-key-alpha", "fake-key-beta"])

    def test_load_keys_from_env_and_deduplicates_preserving_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_path = Path(tmpdir) / "does_not_exist.txt"
            env_val = "fake-env-1, fake-env-2\n# comment\nfake-env-1\n\nfake-env-3"
            with mock.patch.dict(os.environ, {"GEMINI_KEYS": env_val}, clear=False):
                with mock.patch.object(janitor_proxy, "EMBEDDED_KEYS", []):
                    keys = janitor_proxy.load_keys(missing_path)
        self.assertEqual(keys, ["fake-env-1", "fake-env-2", "fake-env-3"])

    def test_load_keys_combines_embedded_file_and_env_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            keys_path = Path(tmpdir) / "keys.txt"
            keys_path.write_text("fake-file-1\nfake-emb-1\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {"GEMINI_KEYS": "fake-env-1,fake-file-1"},
                clear=False,
            ):
                with mock.patch.object(janitor_proxy, "EMBEDDED_KEYS", ["fake-emb-1"]):
                    keys = janitor_proxy.load_keys(keys_path)
        self.assertEqual(keys, ["fake-emb-1", "fake-file-1", "fake-env-1"])


class TestRetryDelayAndKeyPool(unittest.TestCase):
    def test_parse_retry_delay_from_gemini_json(self) -> None:
        body = json.dumps(
            {
                "error": {
                    "code": 429,
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "23.5s",
                        }
                    ],
                }
            }
        ).encode("utf-8")
        self.assertAlmostEqual(janitor_proxy.parse_retry_delay(body), 23.5)

        tiny_body = json.dumps({"details": [{"retryDelay": "0.1s"}]}).encode("utf-8")
        self.assertEqual(janitor_proxy.parse_retry_delay(tiny_body), 1.0)

    def test_parse_retry_delay_from_retry_after_header_and_default(self) -> None:
        self.assertEqual(
            janitor_proxy.parse_retry_delay(b"not json", headers={"Retry-After": "42"}),
            42.0,
        )
        self.assertEqual(
            janitor_proxy.parse_retry_delay(b"{}", headers={}, default=17.0),
            17.0,
        )

    def test_key_pool_round_robin_rotation(self) -> None:
        pool = janitor_proxy.KeyPool(["k0", "k1", "k2"])
        acquired = [pool.acquire() for _ in range(5)]
        self.assertEqual(
            acquired,
            [(0, "k0"), (1, "k1"), (2, "k2"), (0, "k0"), (1, "k1")],
        )

    def test_key_pool_rate_limit_cooldown_and_stats(self) -> None:
        pool = janitor_proxy.KeyPool(["k0", "k1"])
        idx0, key0 = pool.acquire()  # type: ignore[misc]
        self.assertEqual((idx0, key0), (0, "k0"))

        pool.mark_rate_limited(idx0, retry_after_sec=60.0)
        self.assertEqual(
            pool.stats(),
            {"total": 2, "ready": 1, "cooling": 1, "dead": 0},
        )
        self.assertEqual(pool.acquire(), (1, "k1"))
        self.assertEqual(pool.acquire(), (1, "k1"))

    def test_key_pool_transient_error_cooldown(self) -> None:
        pool = janitor_proxy.KeyPool(["k0", "k1"])
        pool.mark_transient_error(0)
        self.assertEqual(
            pool.stats(),
            {"total": 2, "ready": 1, "cooling": 1, "dead": 0},
        )
        self.assertEqual(pool.acquire(), (1, "k1"))

    def test_key_pool_mark_dead_and_exhaustion(self) -> None:
        pool = janitor_proxy.KeyPool(["k0", "k1"])
        pool.mark_dead(0)
        self.assertEqual(
            pool.stats(),
            {"total": 2, "ready": 1, "cooling": 0, "dead": 1},
        )
        self.assertEqual(pool.acquire(), (1, "k1"))
        pool.mark_dead(1)
        self.assertEqual(
            pool.stats(),
            {"total": 2, "ready": 0, "cooling": 0, "dead": 2},
        )
        self.assertIsNone(pool.acquire())


class TestPayloadAndResponseTranslation(unittest.TestCase):
    def test_openai_to_gemini_system_and_developer_instruction(self) -> None:
        payload = janitor_proxy.openai_to_gemini_payload(
            {
                "messages": [
                    {"role": "system", "content": "Rule one."},
                    {"role": "developer", "content": "Rule two."},
                    {"role": "user", "content": "Hello!"},
                ]
            }
        )
        self.assertEqual(
            payload["systemInstruction"],
            {"parts": [{"text": "Rule one.\n\nRule two."}]},
        )
        self.assertEqual(
            payload["contents"],
            [{"role": "user", "parts": [{"text": "Hello!"}]}],
        )

    def test_openai_to_gemini_role_mapping_and_consecutive_merging(self) -> None:
        payload = janitor_proxy.openai_to_gemini_payload(
            {
                "messages": [
                    {"role": "user", "content": "Part A"},
                    {"role": "user", "content": "Part B"},
                    {"role": "assistant", "content": "Reply 1"},
                    {"role": "assistant", "content": "Reply 2"},
                    {"role": "user", "content": "Follow up"},
                ]
            }
        )
        self.assertEqual(
            payload["contents"],
            [
                {"role": "user", "parts": [{"text": "Part A"}, {"text": "Part B"}]},
                {"role": "model", "parts": [{"text": "Reply 1"}, {"text": "Reply 2"}]},
                {"role": "user", "parts": [{"text": "Follow up"}]},
            ],
        )

    def test_openai_to_gemini_multipart_content_flattening(self) -> None:
        payload = janitor_proxy.openai_to_gemini_payload(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Describe this:"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
                            {"type": "text", "text": "Please be brief."},
                        ],
                    }
                ]
            }
        )
        self.assertEqual(
            payload["contents"],
            [
                {
                    "role": "user",
                    "parts": [
                        {"text": "Describe this:"},
                        {"text": "Please be brief."},
                    ],
                }
            ],
        )

    def test_openai_to_gemini_generation_config_and_stop_sequences(self) -> None:
        payload = janitor_proxy.openai_to_gemini_payload(
            {
                "messages": [{"role": "user", "content": "Hi"}],
                "temperature": 0.8,
                "top_p": 0.92,
                "max_tokens": 256,
                "stop": ["END", "STOP"],
            }
        )
        self.assertEqual(
            payload["generationConfig"],
            {
                "temperature": 0.8,
                "topP": 0.92,
                "maxOutputTokens": 256,
                "stopSequences": ["END", "STOP"],
            },
        )

        payload_single_stop = janitor_proxy.openai_to_gemini_payload(
            {"messages": [{"role": "user", "content": "Hi"}], "stop": "DONE"}
        )
        self.assertEqual(
            payload_single_stop["generationConfig"],
            {"stopSequences": ["DONE"]},
        )

    def test_openai_to_gemini_safety_off_settings(self) -> None:
        on_payload = janitor_proxy.openai_to_gemini_payload(
            {"messages": [{"role": "user", "content": "Hi"}]},
            safety_off=True,
        )
        expected = [
            {"category": cat, "threshold": "BLOCK_NONE"}
            for cat in janitor_proxy.SAFETY_OFF_CATEGORIES
        ]
        self.assertEqual(on_payload["safetySettings"], expected)

        off_payload = janitor_proxy.openai_to_gemini_payload(
            {"messages": [{"role": "user", "content": "Hi"}]},
            safety_off=False,
        )
        self.assertNotIn("safetySettings", off_payload)

    def test_gemini_to_openai_response_strips_thought_parts(self) -> None:
        gemini_data = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "internal chain of thought", "thought": True},
                            {"text": "Hello "},
                            {"text": "more thinking", "thought": True},
                            {"text": "world!"},
                        ]
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 12,
                "candidatesTokenCount": 5,
                "totalTokenCount": 17,
            },
        }
        result = janitor_proxy.gemini_to_openai_response(gemini_data, "gemini-helium")
        self.assertEqual(result["object"], "chat.completion")
        self.assertEqual(result["model"], "gemini-helium")
        self.assertEqual(
            result["choices"][0]["message"],
            {"role": "assistant", "content": "Hello world!"},
        )
        self.assertEqual(result["choices"][0]["finish_reason"], "stop")
        self.assertEqual(
            result["usage"],
            {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
        )

    def test_map_finish_reason_variants(self) -> None:
        self.assertEqual(janitor_proxy.map_finish_reason("STOP"), "stop")
        self.assertEqual(janitor_proxy.map_finish_reason("MAX_TOKENS"), "length")
        self.assertEqual(janitor_proxy.map_finish_reason("SAFETY"), "content_filter")
        self.assertEqual(janitor_proxy.map_finish_reason("RECITATION"), "content_filter")
        self.assertEqual(janitor_proxy.map_finish_reason(None), "stop")
        self.assertEqual(janitor_proxy.map_finish_reason("OTHER"), "stop")


class TestStreamAndEdgeHelpers(unittest.TestCase):
    def test_stream_gemini_sse_to_openai_strips_thoughts_and_emits_done(self) -> None:
        sse_lines = [
            b'data: {"candidates":[{"content":{"parts":[{"text":"secret","thought":true},{"text":"Hi "}]}}]}\n',
            b"\n",
            b'data: {"candidates":[{"content":{"parts":[{"text":"there"}]},"finishReason":"STOP"}]}\n',
            b"\n",
        ]
        frames: list[bytes] = []
        janitor_proxy.stream_gemini_sse_to_openai(sse_lines, "gemini-helium", frames.append)

        self.assertEqual(frames[-1], b"data: [DONE]\n\n")
        parsed = [
            json.loads(frame.decode("utf-8")[len("data: "):].strip())
            for frame in frames[:-1]
        ]
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["choices"][0]["delta"], {"role": "assistant", "content": "Hi "})
        self.assertIsNone(parsed[0]["choices"][0]["finish_reason"])
        self.assertEqual(parsed[1]["choices"][0]["delta"], {"content": "there"})
        self.assertEqual(parsed[1]["choices"][0]["finish_reason"], "stop")

    def test_normalize_model_and_invalid_key_detection(self) -> None:
        self.assertEqual(janitor_proxy._normalize_model("models/gemini-3.8-flash"), "gemini-3.8-flash")
        self.assertEqual(janitor_proxy._normalize_model("  "), janitor_proxy.DEFAULT_MODEL)
        self.assertTrue(janitor_proxy._is_invalid_key_error(401, b"unauthorized"))
        self.assertTrue(
            janitor_proxy._is_invalid_key_error(403, b'{"error":{"status":"API_KEY_INVALID"}}')
        )
        self.assertFalse(janitor_proxy._is_invalid_key_error(403, b"permission denied for model"))
        self.assertFalse(janitor_proxy._is_invalid_key_error(500, b"API_KEY_INVALID"))


class TestProxyHTTPServerEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.token = "test-proxy-token"
        self.pool = janitor_proxy.KeyPool(["fake-key-1", "fake-key-2"])
        self.config = janitor_proxy.ProxyConfig(
            key_pool=self.pool,
            proxy_token=self.token,
            safety_off=True,
            timeout=10.0,
        )
        handler_cls = janitor_proxy._make_handler(self.config)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5.0)

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            req_headers = dict(headers or {})
            payload: bytes | None = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                req_headers.setdefault("Content-Type", "application/json")
                req_headers["Content-Length"] = str(len(payload))
            conn.request(method, path, body=payload, headers=req_headers)
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def test_options_chat_completions_returns_204_with_cors(self) -> None:
        status, headers, body = self._request("OPTIONS", "/v1/chat/completions")
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")
        self.assertEqual(headers.get("access-control-allow-origin"), "*")
        self.assertIn("POST", headers.get("access-control-allow-methods", ""))
        self.assertIn("Authorization", headers.get("access-control-allow-headers", ""))

    def test_health_returns_200_without_auth(self) -> None:
        status, _, body = self._request("GET", "/health")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["auth_enabled"])
        self.assertTrue(data["safety_off"])
        self.assertEqual(
            data["keys"],
            {"total": 2, "ready": 2, "cooling": 0, "dead": 0},
        )

    def test_models_requires_bearer_token(self) -> None:
        status_unauth, _, _ = self._request("GET", "/v1/models")
        self.assertEqual(status_unauth, 401)

        status_bad, _, _ = self._request(
            "GET",
            "/v1/models",
            headers={"Authorization": "Bearer wrong-token"},
        )
        self.assertEqual(status_bad, 401)

        status_ok, _, body = self._request(
            "GET",
            "/v1/models",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(status_ok, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["object"], "list")
        model_ids = [item["id"] for item in data["data"]]
        self.assertIn("gemini-helium", model_ids)

    def test_chat_completions_non_streaming_returns_openai_json(self) -> None:
        upstream_body = json.dumps(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "draft", "thought": True},
                                {"text": "Hello from proxy!"},
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 7,
                    "candidatesTokenCount": 4,
                    "totalTokenCount": 11,
                },
            }
        ).encode("utf-8")
        fake_resp = _FakeHTTPResponse(upstream_body)
        captured: dict[str, object] = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["api_key"] = req.get_header("X-goog-api-key")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return fake_resp

        with mock.patch.object(janitor_proxy.urllib.request, "urlopen", side_effect=fake_urlopen):
            status, _, body = self._request(
                "POST",
                "/v1/chat/completions",
                body={
                    "model": "gemini-helium",
                    "messages": [
                        {"role": "system", "content": "Be helpful."},
                        {"role": "user", "content": "Hi"},
                    ],
                },
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertEqual(status, 200)
        self.assertTrue(fake_resp.closed)
        self.assertEqual(captured["api_key"], "fake-key-1")
        self.assertIn("/models/gemini-helium:generateContent", str(captured["url"]))
        self.assertIn("safetySettings", captured["body"])  # type: ignore[operator]

        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["object"], "chat.completion")
        self.assertEqual(data["choices"][0]["message"]["content"], "Hello from proxy!")

    def test_chat_completions_retries_on_429_across_keys(self) -> None:
        rate_limit_body = json.dumps(
            {"error": {"details": [{"retryDelay": "30s"}]}}
        ).encode("utf-8")
        ok_body = json.dumps(
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "Succeeded on key 2"}]},
                        "finishReason": "STOP",
                    }
                ]
            }
        ).encode("utf-8")
        seen_keys: list[str] = []

        def fake_urlopen(req, timeout=0):
            key = req.get_header("X-goog-api-key")
            seen_keys.append(key)
            if len(seen_keys) == 1:
                raise _make_http_error(req.full_url, 429, rate_limit_body)
            return _FakeHTTPResponse(ok_body)

        with mock.patch.object(janitor_proxy.urllib.request, "urlopen", side_effect=fake_urlopen):
            status, _, body = self._request(
                "POST",
                "/v1/chat/completions",
                body={"model": "gemini-helium", "messages": [{"role": "user", "content": "Hi"}]},
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertEqual(status, 200)
        self.assertEqual(seen_keys, ["fake-key-1", "fake-key-2"])
        self.assertEqual(
            self.pool.stats(),
            {"total": 2, "ready": 1, "cooling": 1, "dead": 0},
        )
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["choices"][0]["message"]["content"], "Succeeded on key 2")

    def test_chat_completions_marks_401_key_dead_and_retries(self) -> None:
        ok_body = json.dumps(
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "Recovered"}]},
                        "finishReason": "STOP",
                    }
                ]
            }
        ).encode("utf-8")
        calls = 0

        def fake_urlopen(req, timeout=0):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise _make_http_error(req.full_url, 401, b'{"error":{"message":"bad key"}}')
            return _FakeHTTPResponse(ok_body)

        with mock.patch.object(janitor_proxy.urllib.request, "urlopen", side_effect=fake_urlopen):
            status, _, body = self._request(
                "POST",
                "/v1/chat/completions",
                body={"model": "gemini-helium", "messages": [{"role": "user", "content": "Hi"}]},
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertEqual(status, 200)
        self.assertEqual(calls, 2)
        self.assertEqual(
            self.pool.stats(),
            {"total": 2, "ready": 1, "cooling": 0, "dead": 1},
        )
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["choices"][0]["message"]["content"], "Recovered")

    def test_chat_completions_streaming_returns_openai_sse_and_done(self) -> None:
        sse_lines = [
            b'data: {"candidates":[{"content":{"parts":[{"text":"think","thought":true},{"text":"Chunk 1 "}]}}]}\n',
            b"\n",
            b'data: {"candidates":[{"content":{"parts":[{"text":"Chunk 2"}]},"finishReason":"STOP"}]}\n',
            b"\n",
        ]
        fake_resp = _FakeHTTPResponse(sse_lines)

        def fake_urlopen(req, timeout=0):
            self.assertIn("streamGenerateContent?alt=sse", req.full_url)
            return fake_resp

        with mock.patch.object(janitor_proxy.urllib.request, "urlopen", side_effect=fake_urlopen):
            status, headers, body = self._request(
                "POST",
                "/v1/chat/completions",
                body={
                    "model": "gemini-helium",
                    "stream": True,
                    "messages": [{"role": "user", "content": "Stream please"}],
                },
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertEqual(status, 200)
        self.assertTrue(fake_resp.closed)
        self.assertIn("text/event-stream", headers.get("content-type", ""))

        text = body.decode("utf-8")
        self.assertTrue(text.endswith("data: [DONE]\n\n"))
        data_lines = [
            line[len("data: "):]
            for line in text.splitlines()
            if line.startswith("data: ")
        ]
        self.assertEqual(data_lines[-1], "[DONE]")
        chunks = [json.loads(line) for line in data_lines[:-1]]
        combined = "".join(
            chunk["choices"][0]["delta"].get("content", "") for chunk in chunks
        )
        self.assertEqual(combined, "Chunk 1 Chunk 2")
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "stop")


if __name__ == "__main__":
    unittest.main()
