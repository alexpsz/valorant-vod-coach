"""Offline adapter/denial tests. All media is generated in memory."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import patch
import zlib

from valorant_analysis.capabilities import Hold, profile_fingerprint, validate_profile
from valorant_analysis.providers import generate, http_transport, probe, _png

SCHEMA = {"type": "object", "properties": {"value": {"type": "integer"}},
          "required": ["value"], "additionalProperties": False}
MESSAGES = [{"role": "user", "content": [{"type": "text", "text": "Inspect these images."},
    {"type": "image", "mime_type": "image/png", "data": _png((255, 0, 0))},
    {"type": "image", "mime_type": "image/png", "data": _png((0, 0, 255))}]}]
CLOUD = {"local_only": False, "allow_cloud": True}
LOCAL_META = {"details": {"format": "gguf"}, "model_info": {"general.architecture": "test"}}


def profile(provider="ollama", **changes):
    p = {"provider": provider, "endpoint": "http://127.0.0.1:11434", "model": "test-model",
         "deployment": "local", "api_key_env": None,
         "capabilities": {"declared": {"text": True, "image": True, "multi_image": True, "json_schema": True}}}
    if provider != "ollama":
        p.update(endpoint="https://example.invalid/v1", deployment="cloud", api_key_env="TEST_MODEL_KEY")
    p.update(changes)
    return p


def response(provider, value=None):
    text = json.dumps({"value": 1} if value is None else value)
    if provider == "openai_chat":
        return {"model": "test-model", "choices": [{"finish_reason": "stop", "message": {"content": text}}], "usage": {"prompt_tokens": 10}}
    if provider == "openai_responses":
        return {"model": "test-model", "status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}
    if provider == "gemini":
        return {"modelVersion": "test-model", "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]}
    if provider == "anthropic":
        return {"model": "test-model", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
    return {"model": "test-model", "done": True, "done_reason": "stop", "message": {"content": text}}


class Fake:
    def __init__(self, provider="ollama", result=None, meta=None):
        self.provider, self.result = provider, result
        self.meta = LOCAL_META if meta is None else meta
        self.calls = []

    def __call__(self, method, url, headers, body, timeout, limit):
        payload = json.loads(body)
        self.calls.append((url, headers, payload))
        if url.endswith("/api/show"):
            return self.meta
        return response(self.provider) if self.result is None else self.result


class ProvidersTests(unittest.TestCase):
    def test_five_real_wire_shapes_and_headers(self):
        paths = {"openai_chat": "/chat/completions", "openai_responses": "/responses",
                 "gemini": "/models/test-model:generateContent", "anthropic": "/messages", "ollama": "/api/chat"}
        with patch.dict("os.environ", {"TEST_MODEL_KEY": "secret-test-only"}):
            for provider in paths:
                with self.subTest(provider=provider):
                    fake = Fake(provider)
                    result = generate(profile(provider), MESSAGES, SCHEMA, 123,
                                      None if provider == "ollama" else CLOUD, transport=fake)
                    self.assertEqual(result["status"], "OK", result)
                    url, headers, body = fake.calls[-1]
                    self.assertTrue(url.endswith(paths[provider]))
                    self.assertNotIn("secret-test-only", json.dumps(result))
                    if provider == "openai_responses":
                        self.assertFalse(body["store"])
                        self.assertEqual(len(body["input"][0]["content"]), 3)
                        self.assertEqual(body["text"]["format"]["schema"], SCHEMA)
                    elif provider == "openai_chat":
                        self.assertEqual(len(body["messages"][0]["content"]), 3)
                        self.assertEqual(body["max_completion_tokens"], 123)
                    elif provider == "gemini":
                        self.assertIn("x-goog-api-key", headers)
                        self.assertEqual(body["generationConfig"]["responseJsonSchema"], SCHEMA)
                        self.assertEqual(len(body["contents"][0]["parts"]), 3)
                    elif provider == "anthropic":
                        self.assertIn("x-api-key", headers)
                        self.assertEqual(body["output_config"]["format"]["schema"], SCHEMA)
                        self.assertEqual(body["messages"][0]["content"][1]["source"]["type"], "base64")
                    else:
                        self.assertEqual(len(fake.calls), 2)
                        self.assertEqual(len(body["messages"][0]["images"]), 2)
                        self.assertFalse(body["stream"])

    def test_denials_happen_before_any_network(self):
        cases = [
            (profile("openai_chat"), MESSAGES, SCHEMA, None, "HOLD_LOCAL_ONLY"),
            (profile("openai_chat"), MESSAGES, SCHEMA, {"local_only": False}, "HOLD_CLOUD_CONSENT_REQUIRED"),
            (profile(), [{"role": "user", "content": [{"type": "audio", "data": "x"}]}], SCHEMA, None, "HOLD_MODALITY_UNSUPPORTED"),
            (profile(), MESSAGES, {"type": "object", "$ref": "anything"}, None, "HOLD_SCHEMA_UNSUPPORTED"),
            (profile(model="test-cloud"), MESSAGES, SCHEMA, None, "HOLD_LOCAL_MODEL_REQUIRED"),
            (profile("openai_chat", endpoint="http://127.0.0.1:8888/v1", deployment="local"), MESSAGES, SCHEMA, None, "HOLD_LOCAL_PROCESSING_UNVERIFIED"),
        ]
        for p, msgs, schema, policy, code in cases:
            with self.subTest(code=code):
                fake = Fake()
                self.assertEqual(generate(p, msgs, schema, request_policy=policy, transport=fake)["status"], code)
                self.assertEqual(fake.calls, [])

    def test_local_ollama_remote_or_unproven_metadata_blocks_media(self):
        for meta in ({}, {**LOCAL_META, "remote_host": "https://cloud.example"},
                     {**LOCAL_META, "nested": {"remote_model": "model"}}):
            fake = Fake(meta=meta)
            self.assertTrue(generate(profile(), MESSAGES, SCHEMA, transport=fake)["status"].startswith("HOLD_LOCAL_MODEL"))
            self.assertEqual(len(fake.calls), 1)
            self.assertNotIn("messages", fake.calls[0][2])

    def test_exact_model_identity_and_finish_reason(self):
        for field, val, expected in (("model", "other-model", "HOLD_MODEL_IDENTITY_MISMATCH"),
                                    ("done_reason", "length", "HOLD_INCOMPLETE_RESPONSE")):
            r = response("ollama")
            r[field] = val
            result = generate(profile(), MESSAGES, SCHEMA, transport=Fake(result=r))
            self.assertEqual(result["status"], expected)
            self.assertIsNone(result["data"])

    def test_server_cannot_echo_credential_into_saved_data(self):
        schema = {"type": "object", "properties": {"value": {"type": "string"}},
                  "required": ["value"], "additionalProperties": False}
        with patch.dict("os.environ", {"TEST_MODEL_KEY": "private-test-key"}):
            result = generate(profile("openai_chat"), MESSAGES, schema, request_policy=CLOUD,
                              transport=Fake("openai_chat", response("openai_chat", {"value": "private-test-key"})))
        self.assertEqual(result["status"], "HOLD_RESPONSE_SECRET_ECHO")
        self.assertNotIn("private-test-key", json.dumps(result))

    def test_schema_enforced_and_nonfinite_duplicate_json_rejected(self):
        for text in ('{"value":true}', '{"value":1,"secret":"x"}', '{"value":NaN}', '{"value":1,"value":2}', '```json\n{"value":1}\n```'):
            r = response("ollama")
            r["message"]["content"] = text
            self.assertTrue(generate(profile(), MESSAGES, SCHEMA, transport=Fake(result=r))["status"].startswith("HOLD_"))

    def test_endpoint_and_profile_secrets_rejected(self):
        for endpoint in ("http://example.com", "https://u:secret@example.com", "https://example.com/?key=secret",
                         "https://example.com/#secret", "http://localhost:11434", "http://127.0.0.1/../v1",
                         "https://example.com/%2e%2e", "http://127.0.0.1\\@example.com"):
            with self.subTest(endpoint=endpoint), self.assertRaises(Hold):
                validate_profile(profile(endpoint=endpoint))
        with self.assertRaises(Hold):
            validate_profile(profile(api_key="secret"))

    def test_request_response_limits_and_no_retry(self):
        fake = Fake()
        big = [{"role": "user", "content": [{"type": "text", "text": "x" * 3000}]}]
        self.assertEqual(generate(profile(), big, SCHEMA, request_policy={"max_request_bytes": 1024}, transport=fake)["status"], "HOLD_REQUEST_LIMIT")
        self.assertEqual(fake.calls, [])
        r = response("ollama")
        r["extra"] = "x" * 5000
        self.assertEqual(generate(profile(), MESSAGES, SCHEMA, request_policy={"max_response_bytes": 1024}, transport=Fake(result=r))["status"], "HOLD_RESPONSE_LIMIT")
        calls = []
        def fail(*args):
            calls.append(args)
            raise Hold("HOLD_RATE_LIMIT")
        with patch.dict("os.environ", {"TEST_MODEL_KEY": "test"}):
            self.assertEqual(generate(profile("openai_chat"), MESSAGES, SCHEMA, request_policy=CLOUD, transport=fail)["status"], "HOLD_RATE_LIMIT")
        self.assertEqual(len(calls), 1)

    def test_declaration_does_not_make_probe_or_coaching_authority(self):
        p = profile()
        before = profile_fingerprint(p)
        p["capabilities"].update(protocol_probe=True, coaching_test=True)
        self.assertEqual(before, profile_fingerprint(p))
        self.assertEqual(set(validate_profile(p)["capabilities"]), {"declared"})
        p["capabilities"]["declared"]["multi_image"] = False
        fake = Fake()
        self.assertEqual(generate(p, MESSAGES, SCHEMA, transport=fake)["status"], "HOLD_CAPABILITY_UNDECLARED")
        self.assertEqual(fake.calls, [])

    def test_probe_reads_both_actual_images(self):
        colors = {(255, 0, 0): "red", (0, 255, 0): "green", (0, 0, 255): "blue",
                  (255, 255, 0): "yellow", (255, 0, 255): "magenta"}
        def see(method, url, headers, body, timeout, limit):
            if url.endswith("/api/show"):
                return LOCAL_META
            payload = json.loads(body)
            found = []
            for data in payload["messages"][0]["images"]:
                raw = base64.b64decode(data)
                at = raw.index(b"IDAT")
                length = int.from_bytes(raw[at-4:at], "big")
                pixel = tuple(zlib.decompress(raw[at+4:at+4+length])[1:4])
                found.append(colors[pixel])
            return response("ollama", {"colors": found})
        result = probe(profile(), transport=see)
        self.assertEqual(result["protocol_probe"], "PASS", result)
        self.assertEqual(result["coaching_test"], "NOT_RUN")
        self.assertEqual(result["qualification"], "EXPERIMENTAL")
        wrong = probe(profile(), transport=Fake(result=response("ollama", {"colors": ["red", "red"]})))
        self.assertEqual(wrong["status"], "HOLD_PROBE_VISUAL_MISMATCH")

    def test_loopback_http_redirect_never_forwards_auth(self):
        hits = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                hits.append(self.path)
                self.send_response(307)
                self.send_header("Location", "/sink")
                self.end_headers()
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaisesRegex(Hold, "HOLD_REDIRECT_BLOCKED"):
                http_transport("POST", f"http://127.0.0.1:{server.server_port}/start", {"Authorization": "Bearer synthetic"}, b"{}", 2, 1024)
            self.assertEqual(hits, ["/start"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_real_transport_success_limits_and_error_sanitization(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path == "/error":
                    self.send_response(429)
                    self.end_headers()
                    self.wfile.write(b"private-test-key should never escape")
                    return
                body = b'{"value":1}' if self.path == "/ok" else b"x" * 2048
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            self.assertEqual(http_transport("POST", base + "/ok", {}, b"{}", 2, 1024), {"value": 1})
            for path, expected in (("/large", "HOLD_RESPONSE_LIMIT"), ("/error", "HOLD_RATE_LIMIT")):
                with self.assertRaises(Hold) as caught:
                    http_transport("POST", base + path, {}, b"{}", 2, 1024)
                self.assertEqual(str(caught.exception), expected)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
