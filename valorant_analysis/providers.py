"""Bounded text/image case inference; stdlib only, no uploads until authorized.

Endpoint is the API base (e.g. /v1, /v1beta or Ollama server root).
Transport injection is an in-process test boundary, never configurable in JSON.
No adapter executes tools, opens media URLs, retries, or substitutes models.

Official wire references checked 2026-09-12:
https://developers.openai.com/api/docs/guides/images-vision
https://developers.openai.com/api/docs/guides/structured-outputs
https://ai.google.dev/gemini-api/docs/structured-output
https://platform.claude.com/docs/en/build-with-claude/structured-outputs
https://docs.ollama.com/api/chat and https://docs.ollama.com/faq
https://docs.ollama.com/api-reference/show-model-details
https://ai.google.dev/api/generate-content (native generateContent wire contract)
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import secrets
import struct
import time
import urllib.error
import urllib.request
import zlib
from urllib.parse import quote, urlsplit

from .capabilities import (ADAPTER_VERSION, Hold, is_loopback, profile_fingerprint,
                           validate_data, validate_profile, validate_schema)


def _json_loads(value):
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise Hold("HOLD_RESPONSE_JSON")
            out[k] = v
        return out
    def reject(_):
        raise Hold("HOLD_RESPONSE_JSON")
    return json.loads(value, object_pairs_hook=pairs, parse_constant=reject)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise Hold("HOLD_REDIRECT_BLOCKED")


def http_transport(method, url, headers, body, timeout, max_response_bytes):
    """Return JSON without retaining raw responses. Environment proxies disabled."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    deadline = time.monotonic() + timeout
    try:
        with opener.open(req, timeout=timeout) as response:
            if not 200 <= response.status < 300:
                raise Hold("HOLD_HTTP_ERROR")
            length = response.headers.get("Content-Length")
            if length and int(length) > max_response_bytes:
                raise Hold("HOLD_RESPONSE_LIMIT")
            chunks, size = [], 0
            while True:
                if time.monotonic() > deadline:
                    raise Hold("HOLD_TIMEOUT")
                chunk = response.read1(min(65536, max_response_bytes + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > max_response_bytes:
                    raise Hold("HOLD_RESPONSE_LIMIT")
                chunks.append(chunk)
            return _json_loads(b"".join(chunks).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if 300 <= code < 400:
            raise Hold("HOLD_REDIRECT_BLOCKED") from None
        raise Hold({401: "HOLD_AUTHENTICATION", 403: "HOLD_ACCESS_DENIED",
                    429: "HOLD_RATE_LIMIT", 413: "HOLD_REQUEST_LIMIT"}.get(code, "HOLD_HTTP_ERROR")) from None
    except (TimeoutError,):
        raise Hold("HOLD_TIMEOUT") from None
    except (urllib.error.URLError, OSError):
        raise Hold("HOLD_NETWORK_ERROR") from None


def _policy(policy):
    p = {"local_only": True, "allow_cloud": False, "timeout_seconds": 60,
         "max_request_bytes": 16 * 1024 * 1024, "max_response_bytes": 4 * 1024 * 1024,
         "max_images": 32}
    if policy is not None:
        if not isinstance(policy, dict) or set(policy) - set(p):
            raise Hold("HOLD_POLICY_INVALID")
        p.update(policy)
    if type(p["local_only"]) is not bool or type(p["allow_cloud"]) is not bool:
        raise Hold("HOLD_POLICY_INVALID")
    for key, lo, hi in (("timeout_seconds", 1, 120), ("max_request_bytes", 1024, 64 * 1024 * 1024),
                        ("max_response_bytes", 1024, 16 * 1024 * 1024), ("max_images", 1, 128)):
        if type(p[key]) is not int or not lo <= p[key] <= hi:
            raise Hold("HOLD_POLICY_INVALID")
    return p


def _messages(messages, profile, policy):
    if not isinstance(messages, list) or not messages or len(messages) > 64:
        raise Hold("HOLD_MESSAGES_INVALID")
    caps = profile["capabilities"]["declared"]
    if not caps.get("text") or not caps.get("json_schema"):
        raise Hold("HOLD_CAPABILITY_UNDECLARED")
    count, input_chars = 0, 0
    for msg in messages:
        if not isinstance(msg, dict) or set(msg) != {"role", "content"} or msg["role"] not in {"system", "user", "assistant"}:
            raise Hold("HOLD_MESSAGES_INVALID")
        parts = msg["content"]
        if not isinstance(parts, list) or not parts or len(parts) > 256:
            raise Hold("HOLD_MESSAGES_INVALID")
        for part in parts:
            if not isinstance(part, dict):
                raise Hold("HOLD_MESSAGES_INVALID")
            if part.get("type") == "text":
                if set(part) != {"type", "text"} or not isinstance(part["text"], str):
                    raise Hold("HOLD_MESSAGES_INVALID")
                input_chars += len(part["text"])
            elif part.get("type") == "image":
                if msg["role"] != "user" or set(part) != {"type", "mime_type", "data"}:
                    raise Hold("HOLD_MESSAGES_INVALID")
                mime, data = part["mime_type"], part["data"]
                if mime not in {"image/png", "image/jpeg", "image/webp"} or not isinstance(data, str):
                    raise Hold("HOLD_IMAGE_INVALID")
                if len(data) > policy["max_request_bytes"]:
                    raise Hold("HOLD_REQUEST_LIMIT")
                input_chars += len(data)
                try:
                    raw = base64.b64decode(data, validate=True)
                except (ValueError, binascii.Error):
                    raise Hold("HOLD_IMAGE_INVALID") from None
                signatures = {"image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
                              "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
                              "image/webp": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"}
                if not signatures[mime]:
                    raise Hold("HOLD_IMAGE_INVALID")
                count += 1
            else:
                raise Hold("HOLD_MODALITY_UNSUPPORTED")
            if input_chars > policy["max_request_bytes"]:
                raise Hold("HOLD_REQUEST_LIMIT")
    if count > policy["max_images"]:
        raise Hold("HOLD_IMAGE_LIMIT")
    if count and not caps.get("image") or count > 1 and not caps.get("multi_image"):
        raise Hold("HOLD_CAPABILITY_UNDECLARED")


def _wire(profile, messages, schema, max_tokens):
    provider, model = profile["provider"], profile["model"]
    endpoint = profile["endpoint"]
    data_url = lambda p: "data:" + p["mime_type"] + ";base64," + p["data"]
    if provider in {"openai_chat", "openai_responses"}:
        def strict_objects(s):
            types = s["type"] if isinstance(s["type"], list) else [s["type"]]
            if "object" in types:
                if s.get("additionalProperties") is not False or set(s.get("required", [])) != set(s.get("properties", {})):
                    raise Hold("HOLD_PROVIDER_SCHEMA_UNSUPPORTED")
                for child in s.get("properties", {}).values():
                    strict_objects(child)
            if "array" in types:
                strict_objects(s["items"])
        if schema.get("type") != "object":
            raise Hold("HOLD_PROVIDER_SCHEMA_UNSUPPORTED")
        strict_objects(schema)
        converted = []
        for msg in messages:
            parts = []
            for p in msg["content"]:
                if provider == "openai_chat":
                    parts.append({"type": "text", "text": p["text"]} if p["type"] == "text" else
                                 {"type": "image_url", "image_url": {"url": data_url(p)}})
                else:
                    parts.append({"type": "output_text" if msg["role"] == "assistant" else "input_text", "text": p["text"]}
                                 if p["type"] == "text" else {"type": "input_image", "image_url": data_url(p)})
            converted.append({"role": msg["role"], "content": parts})
        fmt = {"name": "case_result", "strict": True, "schema": schema}
        if provider == "openai_chat":
            return endpoint + "/chat/completions", {"model": model, "messages": converted,
                "max_completion_tokens": max_tokens, "stream": False,
                "response_format": {"type": "json_schema", "json_schema": fmt}}
        return endpoint + "/responses", {"model": model, "input": converted, "store": False,
            "max_output_tokens": max_tokens, "text": {"format": {"type": "json_schema", **fmt}}}
    if provider == "ollama":
        converted = []
        for m in messages:
            text_parts, images = [], []
            for part in m["content"]:
                if part["type"] == "text":
                    text_parts.append(part["text"])
                else:
                    images.append(part["data"])
                    text_parts.append(f"[Attached image {len(images)} in this message's image order]")
            converted.append({"role": m["role"], "content": "\n".join(text_parts),
                              **({"images": images} if images else {})})
        return endpoint + "/api/chat", {"model": model, "messages": converted, "format": schema,
            "stream": False, "options": {"num_predict": max_tokens}}
    system, converted = [], []
    for m in messages:
        if m["role"] == "system":
            if converted:
                raise Hold("HOLD_SYSTEM_ORDER_UNSUPPORTED")
            system.extend(p["text"] for p in m["content"])
            continue
        if provider == "gemini":
            parts = [{"text": p["text"]} if p["type"] == "text" else
                     {"inline_data": {"mime_type": p["mime_type"], "data": p["data"]}} for p in m["content"]]
            converted.append({"role": "model" if m["role"] == "assistant" else "user", "parts": parts})
        else:
            parts = [{"type": "text", "text": p["text"]} if p["type"] == "text" else
                     {"type": "image", "source": {"type": "base64", "media_type": p["mime_type"], "data": p["data"]}}
                     for p in m["content"]]
            converted.append({"role": m["role"], "content": parts})
    if not converted:
        raise Hold("HOLD_MESSAGES_INVALID")
    if provider == "gemini":
        body = {"contents": converted, "store": False, "generationConfig": {"maxOutputTokens": max_tokens,
                "responseMimeType": "application/json", "responseJsonSchema": schema}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": "\n".join(system)}]}
        return endpoint + "/models/" + quote(model, safe="") + ":generateContent", body
    body = {"model": model, "messages": converted, "max_tokens": max_tokens,
            "output_config": {"format": {"type": "json_schema", "schema": schema}}}
    if system:
        body["system"] = "\n".join(system)
    return endpoint + "/messages", body


def _extract(profile, response):
    if not isinstance(response, dict) or response.get("error"):
        raise Hold("HOLD_PROVIDER_ERROR")
    provider = profile["provider"]
    if provider == "openai_responses":
        if response.get("status") != "completed":
            raise Hold("HOLD_INCOMPLETE_RESPONSE")
        parts = [p for item in response.get("output", []) if item.get("type") == "message" for p in item.get("content", [])]
        if any(p.get("type") == "refusal" for p in parts):
            raise Hold("HOLD_MODEL_REFUSAL")
        text = "".join(p["text"] for p in parts if p.get("type") == "output_text")
    elif provider == "openai_chat":
        choices = response.get("choices", [])
        if len(choices) != 1 or choices[0].get("finish_reason") != "stop":
            raise Hold("HOLD_INCOMPLETE_RESPONSE")
        if choices[0]["message"].get("refusal"):
            raise Hold("HOLD_MODEL_REFUSAL")
        text = choices[0]["message"]["content"]
    elif provider == "gemini":
        candidates = response.get("candidates", [])
        if len(candidates) != 1 or candidates[0].get("finishReason") != "STOP":
            raise Hold("HOLD_INCOMPLETE_RESPONSE")
        parts = candidates[0]["content"]["parts"]
        text = "".join(p["text"] for p in parts if "text" in p and not p.get("thought"))
    elif provider == "anthropic":
        if response.get("stop_reason") != "end_turn":
            raise Hold("HOLD_INCOMPLETE_RESPONSE")
        text = "".join(p["text"] for p in response["content"] if p.get("type") == "text")
    else:
        if response.get("done") is not True or response.get("done_reason") != "stop":
            raise Hold("HOLD_INCOMPLETE_RESPONSE")
        text = response["message"]["content"]
    model = response.get("modelVersion") if provider == "gemini" else response.get("model")
    if model not in profile["allowed_response_models"]:
        raise Hold("HOLD_MODEL_IDENTITY_MISMATCH")
    if not isinstance(text, str) or not text.strip():
        raise Hold("HOLD_RESPONSE_JSON")
    usage_raw = response.get("usageMetadata", {}) if provider == "gemini" else response.get("usage", {})
    if provider == "ollama":
        usage_raw = {k: response[k] for k in ("prompt_eval_count", "eval_count") if k in response}
    allowed_usage = {"input_tokens", "output_tokens", "total_tokens", "prompt_tokens", "completion_tokens",
                     "promptTokenCount", "candidatesTokenCount", "totalTokenCount", "thoughtsTokenCount",
                     "prompt_eval_count", "eval_count", "cache_creation_input_tokens", "cache_read_input_tokens"}
    usage = {k: v for k, v in usage_raw.items() if k in allowed_usage and type(v) is int and v >= 0} if isinstance(usage_raw, dict) else {}
    return _json_loads(text), model, usage


def _local_ollama(profile, policy, send, headers):
    model = profile["model"]
    if "cloud" in model.lower():
        raise Hold("HOLD_LOCAL_MODEL_REQUIRED")
    meta = send("POST", profile["endpoint"] + "/api/show", headers,
                json.dumps({"model": model}).encode(), policy["timeout_seconds"], policy["max_response_bytes"])
    if not isinstance(meta, dict):
        raise Hold("HOLD_LOCAL_MODEL_UNVERIFIED")
    def remote(value):
        if isinstance(value, dict):
            return any(("remote" in k.lower() and bool(v)) or remote(v) for k, v in value.items())
        if isinstance(value, list):
            return any(remote(v) for v in value)
        return False
    if remote(meta):
        raise Hold("HOLD_LOCAL_MODEL_REQUIRED")
    # A tag name or a loopback host alone is not local processing evidence.
    info = meta.get("model_info", {})
    if (meta.get("details", {}).get("format") != "gguf" or not isinstance(info, dict)
            or not info.get("general.architecture")):
        raise Hold("HOLD_LOCAL_MODEL_UNVERIFIED")


def generate(profile, messages, schema, max_output_tokens=4096, request_policy=None, *, transport=None):
    """Infer one bounded experimental case. The caller owns evidence consent.

    Return {status, data, model, usage, detail, qualification}. Failure detail is
    fixed text; no HTTP error body, key, endpoint or request is returned/logged.
    """
    result = {"status": "HOLD_REQUEST_INVALID", "data": None, "model": None,
              "usage": {}, "detail": "Request held; no result accepted.", "qualification": "EXPERIMENTAL"}
    try:
        p, policy = validate_profile(profile), _policy(request_policy)
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 32768:
            raise Hold("HOLD_TOKEN_LIMIT_INVALID")
        validate_schema(schema)
        _messages(messages, p, policy)
        url, payload = _wire(p, messages, schema, max_output_tokens)
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(body) > policy["max_request_bytes"]:
            raise Hold("HOLD_REQUEST_LIMIT")
        local = p["deployment"] == "local" and is_loopback(urlsplit(url).hostname)
        if policy["local_only"] and not local:
            raise Hold("HOLD_LOCAL_ONLY")
        if not policy["local_only"] and not policy["allow_cloud"]:
            raise Hold("HOLD_CLOUD_CONSENT_REQUIRED")
        if local and p["provider"] != "ollama" and policy["local_only"]:
            raise Hold("HOLD_LOCAL_PROCESSING_UNVERIFIED")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        key_name = p["api_key_env"]
        key = os.environ.get(key_name, "") if key_name else ""
        if (key_name and not key) or (not local and not key):
            raise Hold("HOLD_API_KEY_MISSING")
        if key and (len(key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key)):
            raise Hold("HOLD_API_KEY_INVALID")
        if key:
            if p["provider"] == "gemini":
                headers["x-goog-api-key"] = key
            elif p["provider"] == "anthropic":
                headers["x-api-key"] = key
            else:
                headers["Authorization"] = "Bearer " + key
        if p["provider"] == "anthropic":
            headers["anthropic-version"] = "2023-06-01"
        send = transport or http_transport
        if local and p["provider"] == "ollama" and policy["local_only"]:
            _local_ollama(p, policy, send, headers)
        response = send("POST", url, headers, body, policy["timeout_seconds"], policy["max_response_bytes"])
        if len(json.dumps(response, allow_nan=False).encode()) > policy["max_response_bytes"]:
            raise Hold("HOLD_RESPONSE_LIMIT")
        data, model, usage = _extract(p, response)
        validate_data(data, schema)
        if key and key in json.dumps({"data": data, "model": model}, ensure_ascii=False):
            raise Hold("HOLD_RESPONSE_SECRET_ECHO")
        result.update(status="OK", data=data, model=model, usage=usage,
                      detail="Structured response accepted for an experimental case only.")
    except Hold as exc:
        result["status"] = str(exc)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
        result["status"] = "HOLD_REQUEST_OR_RESPONSE_INVALID"
    except (OSError, TimeoutError):
        result["status"] = "HOLD_NETWORK_ERROR"
    return result


def _png(rgb):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    raw = b"".join(b"\x00" + bytes(rgb) * 96 for _ in range(96))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 96, 96, 8, 2, 0, 0, 0))
    return base64.b64encode(png + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")).decode()


def probe(profile, request_policy=None, *, transport=None):
    """Send two random solid-color synthetic images, never source recordings.

    A passing result proves only this request's declared multi-image + schema
    behavior and returned model identity, not VALORANT competence.
    """
    colors = {"red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
              "yellow": (255, 255, 0), "magenta": (255, 0, 255)}
    names = secrets.SystemRandom().sample(list(colors), 2)
    schema = {"type": "object", "properties": {"colors": {"type": "array", "items": {"type": "string", "enum": list(colors)},
               "minItems": 2, "maxItems": 2}}, "required": ["colors"], "additionalProperties": False}
    # The answer is not leaked by filename, metadata, enum order or prompt text.
    content = [{"type": "text", "text": "Identify the dominant color of each of these two images in input order. Return JSON with a colors array."}]
    content += [{"type": "image", "mime_type": "image/png", "data": _png(colors[n])} for n in names]
    result = generate(profile, [{"role": "user", "content": content}], schema, 256, request_policy, transport=transport)
    if result["status"] == "OK" and result["data"] != {"colors": names}:
        result.update(status="HOLD_PROBE_VISUAL_MISMATCH", data=None)
    try:
        fingerprint = profile_fingerprint(profile)
    except Hold:
        fingerprint = None
    result.update(probe_kind="synthetic_multi_image_json", profile_fingerprint=fingerprint,
                  adapter_version=ADAPTER_VERSION, coaching_test="NOT_RUN",
                  protocol_probe="PASS" if result["status"] == "OK" else "HOLD")
    return result
