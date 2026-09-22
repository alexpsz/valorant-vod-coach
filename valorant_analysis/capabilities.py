"""Explicit model declarations and a deliberately bounded JSON schema contract.

Declarations are configuration, protocol probes are observations, and neither is
a coaching evaluation. No field in a provider profile authorizes publication or
a complete review.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit

ADAPTER_VERSION = "case-api.v1"
PROVIDERS = {"openai_responses", "openai_chat", "gemini", "anthropic", "ollama"}


class Hold(ValueError):
    """A fixed, safe code: never include payloads, credentials or server text."""


def is_loopback(host: str | None) -> bool:
    # Only numeric addresses: localhost/DNS aliases can resolve unexpectedly.
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def validate_profile(profile: dict) -> dict:
    if not isinstance(profile, dict):
        raise Hold("HOLD_PROFILE_INVALID")
    allowed = {"provider", "endpoint", "model", "deployment", "api_key_env",
               "capabilities", "allowed_response_models", "name", "id", "label"}
    if set(profile) - allowed:
        raise Hold("HOLD_PROFILE_UNKNOWN_FIELDS")
    p = dict(profile)
    if (not isinstance(p.get("provider"), str) or p["provider"] not in PROVIDERS or
            not isinstance(p.get("deployment"), str) or p["deployment"] not in {"local", "cloud"}):
        raise Hold("HOLD_PROFILE_INVALID")
    if not isinstance(p.get("model"), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", p["model"]):
        raise Hold("HOLD_MODEL_INVALID")
    endpoint = p.get("endpoint")
    if not isinstance(endpoint, str) or len(endpoint) > 2048 or any(c.isspace() for c in endpoint):
        raise Hold("HOLD_ENDPOINT_INVALID")
    try:
        u = urlsplit(endpoint)
        _ = u.port
        if (not u.hostname or u.username is not None or u.password is not None or
                u.query or u.fragment or "\\" in endpoint or "%" in u.netloc or
                any(segment in {".", ".."} for segment in u.path.split("/"))):
            raise ValueError
    except ValueError:
        raise Hold("HOLD_ENDPOINT_INVALID") from None
    loopback = is_loopback(u.hostname)
    if u.scheme not in {"http", "https"} or (u.scheme == "http" and not loopback):
        raise Hold("HOLD_ENDPOINT_REQUIRES_TLS")
    if p["deployment"] == "local" and not loopback:
        raise Hold("HOLD_LOCAL_ENDPOINT_REQUIRED")
    if p["deployment"] == "cloud" and u.scheme != "https":
        raise Hold("HOLD_ENDPOINT_REQUIRES_TLS")
    if not re.fullmatch(r"[A-Za-z0-9/_-]*", u.path):
        raise Hold("HOLD_ENDPOINT_INVALID")
    p["endpoint"] = urlunsplit((u.scheme, u.netloc, u.path.rstrip("/"), "", ""))
    key = p.get("api_key_env")
    if key is not None and (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key)):
        raise Hold("HOLD_KEY_ENV_INVALID")
    p["api_key_env"] = key
    caps = p.get("capabilities", {})
    if not isinstance(caps, dict) or set(caps) - {"declared", "protocol_probe", "coaching_test"}:
        raise Hold("HOLD_CAPABILITIES_INVALID")
    declared = caps.get("declared", {})
    if not isinstance(declared, dict) or set(declared) - {"text", "image", "multi_image", "json_schema", "audio", "video"}:
        raise Hold("HOLD_CAPABILITIES_INVALID")
    if any(type(v) is not bool for v in declared.values()):
        raise Hold("HOLD_CAPABILITIES_INVALID")
    p["capabilities"] = {"declared": dict(declared)}
    # Persisted probe/test claims are never copied into normalized authority.
    models = p.get("allowed_response_models", [p["model"]])
    if (not isinstance(models, list) or not models or len(models) > 10 or
            any(not isinstance(m, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", m) for m in models)):
        raise Hold("HOLD_MODEL_INVALID")
    p["allowed_response_models"] = list(models)
    for field in ("name", "id", "label"):
        if field in p and (not isinstance(p[field], str) or len(p[field]) > 120):
            raise Hold("HOLD_PROFILE_INVALID")
    return p


def profile_fingerprint(profile: dict) -> str:
    p = validate_profile(profile)
    try:
        code = {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
                for name in ("capabilities.py", "providers.py")}
    except OSError:
        raise Hold("HOLD_ADAPTER_IDENTITY_UNAVAILABLE") from None
    return hashlib.sha256(json.dumps({"adapter_version": ADAPTER_VERSION, "code_sha256": code, "profile": p},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


_SCHEMA_KEYS = {"type", "properties", "required", "additionalProperties", "items", "enum",
                "description", "title", "minItems", "maxItems", "minLength", "maxLength",
                "minimum", "maximum"}
_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def validate_schema(schema: dict, depth: int = 0) -> None:
    """Reject unsupported keywords rather than silently weakening validation."""
    if depth > 24 or not isinstance(schema, dict) or set(schema) - _SCHEMA_KEYS:
        raise Hold("HOLD_SCHEMA_UNSUPPORTED")
    types = schema.get("type")
    types = types if isinstance(types, list) else [types]
    if not types or any(not isinstance(t, str) or t not in _TYPES for t in types):
        raise Hold("HOLD_SCHEMA_UNSUPPORTED")
    if "object" in types:
        props = schema.get("properties", {})
        required = schema.get("required", [])
        if (not isinstance(props, dict) or len(props) > 200 or not isinstance(required, list) or
                any(not isinstance(k, str) or k not in props for k in required) or
                type(schema.get("additionalProperties", False)) is not bool):
            raise Hold("HOLD_SCHEMA_UNSUPPORTED")
        for subschema in props.values():
            validate_schema(subschema, depth + 1)
    if "array" in types:
        validate_schema(schema.get("items"), depth + 1)
    for key in ("minItems", "maxItems", "minLength", "maxLength"):
        if key in schema and (type(schema[key]) is not int or schema[key] < 0):
            raise Hold("HOLD_SCHEMA_UNSUPPORTED")
    for key in ("minimum", "maximum"):
        if key in schema and type(schema[key]) not in (int, float):
            raise Hold("HOLD_SCHEMA_UNSUPPORTED")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        raise Hold("HOLD_SCHEMA_UNSUPPORTED")


def validate_data(value, schema: dict, depth: int = 0) -> None:
    if depth > 32:
        raise Hold("HOLD_RESPONSE_SCHEMA")
    types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    matches = {"object": isinstance(value, dict), "array": isinstance(value, list),
               "string": isinstance(value, str), "integer": type(value) is int,
               "number": type(value) in (int, float), "boolean": type(value) is bool,
               "null": value is None}
    if not any(matches[t] for t in types):
        raise Hold("HOLD_RESPONSE_SCHEMA")
    if "enum" in schema and not any(type(value) is type(x) and value == x for x in schema["enum"]):
        raise Hold("HOLD_RESPONSE_SCHEMA")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if (any(k not in value for k in schema.get("required", [])) or
                (schema.get("additionalProperties") is False and set(value) - set(props))):
            raise Hold("HOLD_RESPONSE_SCHEMA")
        for key, item in value.items():
            if key in props:
                validate_data(item, props[key], depth + 1)
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 1000000):
            raise Hold("HOLD_RESPONSE_SCHEMA")
        for item in value:
            validate_data(item, schema["items"], depth + 1)
    if isinstance(value, str) and not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10000000):
        raise Hold("HOLD_RESPONSE_SCHEMA")
    if type(value) in (int, float) and not schema.get("minimum", float("-inf")) <= value <= schema.get("maximum", float("inf")):
        raise Hold("HOLD_RESPONSE_SCHEMA")
