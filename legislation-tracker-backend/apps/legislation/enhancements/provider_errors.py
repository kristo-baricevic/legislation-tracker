"""Minimal operator evidence; separate from both reader copy and full transport capture."""

import re
from collections.abc import Mapping


def _field(value, name):
    return value.get(name) if isinstance(value, Mapping) else getattr(value, name, None)


def _scrub(value, key):
    if not isinstance(value, str):
        return ""
    if key:
        value = value.replace(key, "[redacted]")
    # Providers sometimes append an echo of the submitted request to the reason.
    value = re.split(
        r'(?i)\b(?:request (?:body|payload)|input payload|submitted prompt)\s*[:=]|["\'](?:messages|instructions|input|contents)["\']\s*:',
        value,
        maxsplit=1,
    )[0]
    value = re.sub(r"(?i)\b(Bearer|Basic)\s+[^\s,;\"']+", r"\1 [redacted]", value)
    value = re.sub(
        r"(?i)\b(?:sk-[\w-]+|AIza[\w-]{20,}|eyJ[\w-]+\.[\w-]+\.[\w-]+)",
        "[redacted]",
        value,
    )
    value = re.sub(
        r"""(?ix)(\b(?:api[-_ ]?key|(?:access_|refresh_)?token|password|secret|authorization)\b["']?\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s,;&]+)""",
        r"\1[redacted]",
        value,
    )
    return " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())[
        :2048
    ]


def attach_error(mapped, error, *, key, stage, error_fields=None):
    # Never serialize an SDK exception, response body, headers or request envelope.
    # SDKs expose either error.message, body.error.message, or a flat error object.
    body = getattr(error, "body", None) or getattr(error, "details", None)
    fields = error_fields or _field(body, "error") or body
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    detail = {"stage": stage}
    message = _field(fields, "message") or getattr(error, "message", None)
    # Some SDKs put a dump of the entire HTTP response in exception.message.
    # Prefer structured body fields; do not fall back to such dumps.
    if isinstance(message, str) and (not body or _field(fields, "message")):
        if safe := _scrub(message, key):
            detail["message"] = safe
    for name, raw in (
        ("parameter", _field(fields, "param") or getattr(error, "param", None)),
        (
            "request_id",
            getattr(error, "request_id", None)
            or _field(error, "_request_id")
            or headers.get("x-request-id")
            or headers.get("request-id"),
        ),
        (
            "code",
            _field(fields, "status")
            or _field(fields, "code")
            or _field(fields, "type"),
        ),
    ):
        if (
            isinstance(raw, str)
            and re.fullmatch(r"[\w.\[\]-]{1,180}", raw)
            and _scrub(raw, key) == raw
        ):
            detail[name] = raw
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    if type(status) is int and 400 <= status <= 599:
        detail["http_status"] = status
    mapped.operator_error = detail
    return mapped
