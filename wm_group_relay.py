"""Signed LINE intake relay for the separate งานเข้า 2026 channel.
No data/credentials are logged; no spreadsheet access is granted to this service.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from urllib.parse import urlsplit
import requests
from flask import request

_MAX_BODY = 128 * 1024
_MAX_EVENTS = 10
_STAGE_STATUS = {"STAGED", "DUPLICATE", "CONFLICT", "INVALID", "NOT_BOUND", "PAIRED", "DENIED"}
_STRUCTURED = re.compile(r"^(?:📌\s*)?งานเข้า\s+WM\s+DESIGN(?:\s|$)", re.I)
_PAIR = re.compile(r"^ผูกงานเข้า WM-[A-Z0-9]{16}$")
_CACHE_LIMIT = 1000

def _sig(key, data):
    return base64.b64encode(hmac.new(key.encode("utf-8"), data, hashlib.sha256).digest()).decode("ascii")

def _valid_endpoint(url):
    if not isinstance(url, str):
        return False
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc == "script.google.com" and not parsed.query and not parsed.fragment and bool(re.fullmatch(r"/macros/s/[A-Za-z0-9_-]{30,180}/exec", parsed.path))

def _envelope(kind, key, payload, clock=time.time):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    stamp = int(clock() * 1000)
    nonce = str(uuid.uuid4())
    msg = f"{kind}\n{stamp}\n{nonce}\n{body}".encode("utf-8")
    return {"ts": stamp, "nonce": nonce, "body": body, "sig": _sig(key, msg)}

def _redirect_target(url):
    parsed = urlsplit(url or "")
    return parsed.scheme == "https" and parsed.netloc == "script.googleusercontent.com" and parsed.path == "/macros/echo" and bool(parsed.query) and not parsed.fragment

def _post_apps_script(url, key, kind, payload, http=requests):
    if not _valid_endpoint(url) or not key or len(key) < 32:
        raise ValueError("bridge not configured")
    envelope = _envelope(kind, key, payload)
    result = http.post(url, json=envelope, timeout=(4, 22), allow_redirects=False)
    # Apps Script ContentService returns a read-only 302 on a separate Google host.
    # Follow only that exact host/path with GET; do not forward the signed POST body.
    if result.status_code in (301, 302, 303):
        location = result.headers.get("Location")
        if not _redirect_target(location):
            raise ValueError("unexpected redirect")
        result = http.get(location, timeout=(4, 12), allow_redirects=False)
    if result.status_code != 200 or len(result.content) > 4000:
        raise ValueError("bridge response unavailable")
    try:
        return result.json()
    except (ValueError, json.JSONDecodeError):
        if result.text.strip() == "OK":
            return {"service": "wm-legacy-v1", "status": "OK"}
        raise ValueError("bridge invalid response")

def _binding(source):
    """Hash only the verified LINE user and conversation; never return raw IDs."""
    if not isinstance(source, dict):
        return None
    user = source.get("userId")
    if not isinstance(user, str) or not re.fullmatch(r"U[0-9a-fA-F]{32}", user):
        return None
    st = source.get("type")
    if st == "user":
        scope = "user|" + user
    elif st == "group":
        group = source.get("groupId")
        if not isinstance(group, str) or not re.fullmatch(r"C[0-9a-fA-F]{32}", group):
            return None
        scope = "group|" + group
    else:
        return None
    def digest(s):
        return base64.urlsafe_b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode("ascii").rstrip("=")
    return {"scopeHash": digest(scope), "ownerHash": digest("user|" + user)}

def _config(env):
    conf = {name: env.get(name, "") for name in (
        "WM_JOBS_GROUP_LINE_SECRET", "WM_JOBS_STAGE_URL", "WM_JOBS_STAGE_KEY",
        "WM_JOBS_LEGACY_URL", "WM_JOBS_LEGACY_KEY",
    )}
    if not conf["WM_JOBS_GROUP_LINE_SECRET"] or any(len(conf[k]) < 32 for k in ("WM_JOBS_STAGE_KEY", "WM_JOBS_LEGACY_KEY")):
        return None
    if conf["WM_JOBS_STAGE_KEY"] == conf["WM_JOBS_LEGACY_KEY"]:
        return None
    if not all(_valid_endpoint(conf[k]) for k in ("WM_JOBS_STAGE_URL", "WM_JOBS_LEGACY_URL")) or conf["WM_JOBS_STAGE_URL"] == conf["WM_JOBS_LEGACY_URL"]:
        return None
    return conf



def _stage_bridge_probe(app, conf, bridge):
    """No data or access changes: test live signing with a fixed invalid pair."""
    allowed = {"READY", "DENIED", "ERROR", "BUSY"}
    def check(payload):
        try:
            value = bridge(conf["WM_JOBS_STAGE_URL"], conf["WM_JOBS_STAGE_KEY"],
                           "wm-intake-v1", payload)
            status = (value.get("status") if isinstance(value, dict)
                      and value.get("service") == "wm-private-intake-v1" else None)
            return status if status in allowed else "UNEXPECTED"
        except Exception:
            return "TRANSPORT_ERROR"
    health = check({"kind":"health"})
    # Deliberately not a valid pairing command: cannot bind the synthetic actor.
    pair = check({"kind":"pair", "event":{"type":"message",
                  "source":{"type":"user", "userId":"U"+"0"*32},
                  "message":{"type":"text", "text":"TEST ONLY - not a pairing code"}}})
    app.logger.warning("WM bridge probe: health=%s invalid_pair=%s", health, pair)
    return health, pair

def register_wm_group_routes(app, env=os.environ, bridge=_post_apps_script, clock=time.time):
    """Separate channel endpoint; existing /callback remains untouched."""
    if env is os.environ and bridge is _post_apps_script:
        startup_conf = _config(env)
        if startup_conf is not None:
            threading.Thread(target=_stage_bridge_probe, args=(app, startup_conf, bridge), daemon=True).start()
    seen = {}
    inflight = set()
    lock = threading.Lock()

    @app.post("/wm-jobs-group/line")
    def wm_jobs_group_line():
        conf = _config(env)
        if conf is None:
            return "WM intake not configured", 503
        if request.mimetype != "application/json" or (request.content_length is not None and request.content_length > _MAX_BODY):
            return "Bad request", 400
        raw = request.stream.read(_MAX_BODY + 1)
        if len(raw) > _MAX_BODY:
            return "Payload too large", 413
        given = request.headers.get("X-Line-Signature", "")
        try:
            expected = _sig(conf["WM_JOBS_GROUP_LINE_SECRET"], raw)
            if not isinstance(given, str) or len(given) != len(expected) or not hmac.compare_digest(given.encode("ascii"), expected.encode("ascii")):
                return "Invalid signature", 401
        except (ValueError, UnicodeError):
            return "Invalid signature", 401
        try:
            data = json.loads(raw)
            events = data.get("events")
            if not isinstance(events, list) or len(events) > _MAX_EVENTS or any(not isinstance(x, dict) for x in events):
                return "Bad events", 400
        except (ValueError, AttributeError):
            return "Bad JSON", 400
        # LINE Developers Verify sends a signed empty event list. Never stage anything.
        if not events:
            return "OK", 200
        for event in events:
            event_id = event.get("webhookEventId") or ""
            if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,150}", event_id):
                # No reliable dedup key: fail closed; current LINE events supply webhookEventId.
                return "Missing event ID", 400
            now = clock()
            with lock:
                for k, t in list(seen.items()):
                    if now - t > 600:
                        del seen[k]
                if event_id in seen:
                    continue
                if event_id in inflight:
                    return "Retry", 503
                if len(inflight) >= 10:
                    return "Busy", 503
                inflight.add(event_id)
            complete = False
            try:
                message = event.get("message") or {}
                if not isinstance(message, dict):
                    return "Bad message", 400
                msg = message.get("text")
                structured = event.get("type") == "message" and message.get("type") == "text" and isinstance(msg, str) and bool(_STRUCTURED.match(msg.strip()))
                pairing = event.get("type") == "message" and message.get("type") == "text" and isinstance(msg, str) and bool(_PAIR.fullmatch(msg.strip()))
                if structured or pairing:
                    # Only LINE-verified source and text are sent to the private stage app.
                    payload = {"kind": "pair" if pairing else "stage", "event": event}
                    result = bridge(conf["WM_JOBS_STAGE_URL"], conf["WM_JOBS_STAGE_KEY"], "wm-intake-v1", payload)
                    status = result.get("status") if isinstance(result, dict) and result.get("service") == "wm-private-intake-v1" else None
                    if status not in _STAGE_STATUS:
                        return "Retry stage", 503
                    # Stage result is durable by REF; reply to the same LINE event using
                    # existing legacy token, passing only status and reply token, no job data.
                    complete = True
                    reply_token = event.get("replyToken")
                    if isinstance(reply_token, str) and reply_token:
                        try:
                            status_payload = {"kind": "status", "status": status, "eventId": event_id, "replyToken": reply_token}
                            if status == "PAIRED":
                                binding = _binding(event.get("source"))
                                if not pairing or not binding:
                                    raise ValueError("invalid binding")
                                status_payload.update(binding)
                            outcome = bridge(conf["WM_JOBS_LEGACY_URL"], conf["WM_JOBS_LEGACY_KEY"], "wm-legacy-v1", status_payload)
                            if outcome.get("service") != "wm-legacy-v1" or outcome.get("status") not in ("OK", "DUPLICATE"):
                                app.logger.warning("WM intake status reply not confirmed")
                        except Exception:
                            app.logger.warning("WM intake status reply not confirmed")
                else:
                    # Preserve the existing channel handler without broadening its scope.
                    result = bridge(conf["WM_JOBS_LEGACY_URL"], conf["WM_JOBS_LEGACY_KEY"], "wm-legacy-v1",
                                    {"kind": "legacy", "eventId": event_id, "data": {"events": [event]}})
                    if not isinstance(result, dict) or result.get("service") != "wm-legacy-v1" or result.get("status") not in ("OK", "DUPLICATE"):
                        return "Retry legacy", 503
                    complete = True
            except Exception:
                app.logger.warning("WM group relay failed (redacted)")
                return "Retry", 503
            finally:
                with lock:
                    inflight.discard(event_id)
                    if complete:
                        seen[event_id] = clock()
                        while len(seen) > _CACHE_LIMIT:
                            seen.pop(next(iter(seen)))
        return "OK", 200
