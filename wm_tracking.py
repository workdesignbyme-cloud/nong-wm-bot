"""Self-serve WM job status inside the signed, private LINE webhook only.

This module does not read accounting sheets or identify a customer by phone alone.
The source is a private, admin-approved WM tracking read model. No network access,
storage writes, raw identifiers, or customer-facing API endpoints here.
"""
import base64
import hashlib
import hmac
import re
import secrets
import threading
import unicodedata
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

HEADER = ("business", "tracking_id", "line_key", "phone_key", "display_name",
          "production_status", "approval", "approved_at_utc", "valid_until_utc")
APPROVED = "APPROVED"
MAX_ROWS = 1000
MAX_VALIDITY = timedelta(days=31)
# Production only; deliberately do not interpret CLOSED/WAITING/payment labels.
ALLOWED_STATUS = frozenset((
    "รอแอดมินตรวจสอบ", "รอออกแบบ", "กำลังออกแบบ", "รออนุมัติแบบ",
    "รอผลิต", "กำลังผลิต", "รอติดตั้ง", "กำลังติดตั้ง",
    "พร้อมรับงาน", "จัดส่งแล้ว", "ติดตั้งเสร็จแล้ว", "เสร็จแล้ว",
))
PROMPT = ("เช็คสถานะงาน WM Design ได้ค่ะ 🔎\n"
          "พิมพ์เบอร์โทรที่แจ้งไว้กับแอดมิน เช่น ติดตามงาน 08XXXXXXXX\n"
          "ครั้งแรกแอดมินจะตรวจสอบและผูกบัญชี LINE กับงานของคุณก่อนนะคะ\n"
          "หากยังไม่ได้แจ้งเบอร์ พิมพ์ เพิ่มเบอร์ติดตามงาน ชื่อของคุณ | เบอร์โทร")
FALLBACK_PROMPT = ("ติดตามงาน WM Design ได้ค่ะ 🔎\n"
                   "ส่งเบอร์โทรที่เคยแจ้งไว้กับ WM และเลขอ้างอิงงาน (ถ้ามี) ในแชตส่วนตัวนี้นะคะ\n"
                   "หากยังไม่ได้แจ้งเบอร์ พิมพ์ เพิ่มเบอร์ติดตามงาน ชื่อของคุณ | เบอร์โทร\n"
                   "แอดมินจะตรวจสอบเจ้าของงานและแจ้งสถานะให้ค่ะ ยังไม่เปิดค้นหาอัตโนมัติ")
HANDOFF = ("ยังไม่สามารถยืนยันข้อมูลติดตามงานได้ค่ะ "
           "แอดมินจะช่วยตรวจสอบผ่านแชตส่วนตัวนี้นะคะ\n"
           "หากยังไม่ได้แจ้งเบอร์ พิมพ์ เพิ่มเบอร์ติดตามงาน ชื่อที่ใช้สั่งงาน | เบอร์โทร")
CONTACT_PROMPT = ("หากยังไม่ได้แจ้งเบอร์โทร กรุณาพิมพ์ในแชตส่วนตัวนี้ค่ะ\n"
                  "เพิ่มเบอร์ติดตามงาน ชื่อที่ใช้สั่งงาน | เบอร์โทรมือถือ\n"
                  "แอดมินจะตรวจสอบว่าเป็นงานของคุณก่อนอัปเดตเบอร์นะคะ")
CONTACT_RECEIVED = ("รับคำขออัปเดตเบอร์แล้วค่ะ แอดมินจะตรวจสอบชื่อและเจ้าของงานก่อนบันทึก "
                    "ยังไม่ได้เปลี่ยนเบอร์หรือยืนยันสถานะงานนะคะ")
PRIVATE_ONLY = "เพื่อความเป็นส่วนตัว โปรดใช้เมนูติดตามงานในแชต LINE ส่วนตัวกับ WM Design นะคะ"
CANCEL = "ยกเลิกการตรวจสอบสถานะงานแล้วค่ะ"
ADMIN_NAME_MISMATCH = "ชื่อที่แจ้งไม่ตรงกับคำขอ กรุณาตรวจสอบกับลูกค้าอีกครั้งก่อนดำเนินการค่ะ"
ADMIN_DENIED = "ไม่สามารถใช้คำสั่งจัดเตรียมทะเบียนติดตามงานได้ค่ะ"
ADMIN_FORMAT = ("รูปแบบ: WM TRACK APPROVE รหัส T-... | เลขงาน WM-... ที่ตรวจแล้ว | ชื่อแสดงของลูกค้า | สถานะผลิตจริง\n"
                "ต้องตรวจเจ้าของงานและเลขอ้างอิง WM จากหลักฐานเดิมก่อนทุกครั้ง")
_ADMIN_PREFIX = re.compile(r"^WM\s+TRACK\s+APPROVE", re.I)
# A malformed/zero-width-prefixed private command may contain identity data:
# intercept before the normal AI/relay paths but never execute it as approval.
def _command_text(text):
    return text.strip().lstrip("\ufeff\u200b\u2060 \t\r\n").strip()
_ADMIN_CODE = re.compile(r"^T-[A-Z2-7]{16}$", re.ASCII)
# This is an owner-assigned permanent WM job ID, not a row number or phone.
_JOB_REF = re.compile(r"^WM-[A-Z0-9][A-Z0-9-]{3,39}$", re.ASCII)
def is_admin_command(text):
    return isinstance(text, str) and bool(_ADMIN_PREFIX.match(_command_text(text)))

_COMMAND = re.compile(r"^(?:ขอ)?(?:ติดตาม(?:สถานะ)?งาน|เช[็ค็ก]+สถานะงาน)(?:\s+(.*))?$", re.I)
_CONTACT_COMMAND = re.compile(r"^เพิ่มเบอร์ติดตามงาน(?:\s+(.*))?$", re.I | re.S)
_ENROLL_COMMAND = re.compile(r"^ผูกงานเพิ่ม(?:\s+(.*))?$", re.I)
_SENSITIVE_PREFIX = re.compile(r"^(?:(?:ขอ)?(?:ติดตาม(?:สถานะ)?งาน|เช[็ค็ก]+สถานะงาน)|ผูกงานเพิ่ม|เพิ่มเบอร์ติดตามงาน)", re.I)
_PHONE = re.compile(r"^(?:0[1-9]\d{7,8}|\+?66[1-9]\d{7,8})$", re.ASCII)
_UID = re.compile(r"^U[0-9a-f]{32}$", re.ASCII)
_DIGEST = re.compile(r"^[0-9a-f]{64}$", re.ASCII)
_TRACK = re.compile(r"^WM-[A-Z2-7]{20}$", re.ASCII)
_THAI_NUM = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")

@dataclass(frozen=True)
class Reply:
    text: str
    needs_admin: bool = False
    card_kind: str = ""
    display_name: str = ""
    statuses: tuple = ()

def normalize_phone(value):
    if not isinstance(value, str) or len(value) > 36:
        return None
    # Only remove ordinary phone formatting; never extract a number from prose.
    value = re.sub(r"[ ()-]", "", value.strip().translate(_THAI_NUM))
    if not _PHONE.fullmatch(value):
        return None
    return "66" + value[1:] if value.startswith("0") else value.lstrip("+")

def identity_keys(secret, line_user_id, phone):
    """Admin-side provisioning and customer lookup use identical normalization."""
    if not isinstance(secret, str) or len(secret) < 32 or not _UID.fullmatch(str(line_user_id)):
        raise ValueError("Invalid tracking configuration or identity")
    phone = normalize_phone(phone)
    if not phone:
        raise ValueError("Invalid phone")
    def digest(domain, value):
        return hmac.new(secret.encode(), (domain + ":" + value).encode(), hashlib.sha256).hexdigest()
    return digest("WM-tracking-line-v1", line_user_id), digest("WM-tracking-phone-v1", phone)

def _utc(value):
    if not isinstance(value, str) or not value.endswith("Z"): return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None

def _safe_name(value):
    # Admin enters display name only. No links, phone, amount, account, slash-coded
    # identifiers, control characters or free-text instructions are ever returned.
    if not isinstance(value, str) or not 1 <= len(value) <= 80 or value.strip() != value:
        return False
    if not all(c.isalpha() or c.isdigit() or c in " .'-()" or
               "\u0e30" <= c <= "\u0e4e" for c in value):
        return False
    if re.search(r"\d{4,}|บาท|ต้นทุน|กำไร|บัญชี|ยอดค้าง|MEMOIR|เมมวาร์", value, re.I):
        return False
    return any(c.isalpha() for c in value)

def find_approved_jobs(rows, line_key, phone_key, now):
    """Return only the display name + allowlisted statuses for bound, approved jobs.

    Fail closed on schema drift, over-capacity, duplicate IDs, ambiguity or stale
    approvals. The store must be private and WM-only; nothing else is read.
    """
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS + 1:
        return None
    if not isinstance(rows[0], (tuple, list)) or tuple(rows[0]) != HEADER:
        return None
    if not _DIGEST.fullmatch(line_key) or not _DIGEST.fullmatch(phone_key):
        return None
    seen_ids, matches = set(), []
    for row in rows[1:]:
        if not isinstance(row, (list, tuple)):
            return None
        if not any(str(v).strip() for v in row): continue
        if len(row) != len(HEADER) or not all(isinstance(v, str) for v in row):
            return None
        business, jobid, rowline, rowphone, name, status, approval, approved, expires = row
        if business != "WM" or not _TRACK.fullmatch(jobid) or jobid in seen_ids:
            return None
        seen_ids.add(jobid)
        if not _DIGEST.fullmatch(rowline) or not _DIGEST.fullmatch(rowphone):
            return None
        line_ok = hmac.compare_digest(line_key, rowline)
        phone_ok = hmac.compare_digest(phone_key, rowphone)
        if not (line_ok and phone_ok): continue
        start, end = _utc(approved), _utc(expires)
        if (approval != APPROVED or not start or not end or
            not start <= now < end or end - start > MAX_VALIDITY or
            status not in ALLOWED_STATUS or not _safe_name(name)):
            # If even one of this customer's rows is unverified, do not disclose it.
            # Approved siblings still aren't exposed to avoid ambiguous identity records.
            return None
        matches.append((name, status))
    if not matches or len({name for name, _ in matches}) != 1:
        return None
    if len(matches) > 10:
        return None
    return matches[0][0], [status for _, status in matches]

def normalize_contact_name(value):
    if not isinstance(value, str) or len(value) > 120:
        return None
    value = " ".join(unicodedata.normalize("NFC", value).split())
    return value.casefold() if _safe_name(value) else None

def normalize_mobile(value):
    phone = normalize_phone(value)
    return phone if phone and re.fullmatch(r"66[689][0-9]{8}", phone) else None

def parse_contact_claim(value):
    """Exact name | mobile. Never guess names or extract numbers from free text."""
    if not isinstance(value, str) or len(value) > 120:
        return None
    parts = [part.strip() for part in value.split("|")]
    if len(parts) != 2:
        match = re.fullmatch(r"(?:ชื่อ(?:ลูกค้า)?)[ :：]+([^\n]+)\n(?:เบอร์(?:โทร(?:ศัพท์)?)?|มือถือ)[ :：]+([^\n]+)", value.strip())
        if not match:
            return None
        parts = list(match.groups())
    name, phone = normalize_contact_name(parts[0]), normalize_mobile(parts[1])
    return (name, phone) if name and phone else None

def plan_missing_phone_update(rows, name, phone, verified_line_key):
    """Owner-only planner; no I/O. Require an independently verified LINE binding.

    Each row: business, permanent_job_id, customer_name, verified_line_key,
    phone. Caller must supply a verified private WM-only registry, never the
    public read model. Name-only hits deliberately require admin review.
    Return a narrow expected-blank patch; the owner-side writer must re-read and
    compare-and-set atomically to avoid overwriting a concurrent change.
    """
    name, phone = normalize_contact_name(name), normalize_mobile(phone)
    if not name or not phone or not isinstance(verified_line_key, str) or not _DIGEST.fullmatch(verified_line_key):
        return None
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        return None
    ids, candidates = set(), []
    for index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)) or len(row) != 5 or not all(isinstance(v,str) for v in row):
            return None
        business, job, stored_name, key, existing = row
        if (business != "WM" or not _JOB_REF.fullmatch(job) or job in ids or
            re.search(r"MEMOIR|M9$|M8$", job, re.I)):
            return None
        ids.add(job)
        if existing and normalize_phone(existing) == phone:
            return None
        if normalize_contact_name(stored_name) == name:
            candidates.append((index, row))
    if len(candidates) != 1:
        return None
    index, row = candidates[0]
    if row[4] or not hmac.compare_digest(row[3], verified_line_key):
        return None
    return {"index": index, "expected": tuple(row), "phone": "0" + phone[2:]}

class TrackingService:
    """Bounded in-process sessions and rate limiter; default-disabled read path."""
    def __init__(self, enabled=False, secret="", read_rows=None, *, monotonic=time.monotonic,
                 now=lambda: datetime.now(timezone.utc)):
        self.enabled = enabled is True and isinstance(secret, str) and len(secret) >= 32 and callable(read_rows)
        self.secret = secret if self.enabled else ""
        self.salt = secrets.token_bytes(32)  # ephemeral key, no raw IDs in state
        self.read_rows = read_rows
        self.clock, self.now = monotonic, now
        self.lock = threading.Lock()
        self.sessions, self.attempts, self.global_attempts = {}, {}, []
        self.enrollments = {}
        self.window, self.session_ttl, self.per_user, self.global_cap = 900, 600, 5, 120
        self.max_users = 5000
        self.enrollment_ttl = 900

    def _key(self, user):
        return hmac.new(self.salt, user.encode(), hashlib.sha256).digest()

    def _clean(self, now):
        self.sessions = {k: t for k, t in self.sessions.items() if t > now}
        self.attempts = {k: recent for k, v in self.attempts.items()
                         if (recent := [t for t in v if t > now - self.window])}
        self.global_attempts = [t for t in self.global_attempts if t > now - self.window]
        self.enrollments = {k: v for k, v in self.enrollments.items() if v[2] > now}

    def select(self, source, text):
        """Returns ('prompt'|'lookup'|'handoff'|'cancel'|'private', phone-or-None)
        or None for all unrelated messages. Call only after signed webhook auth.
        """
        if not isinstance(source, dict) or not isinstance(text, str):
            return None
        text = _command_text(text)
        if is_admin_command(text):
            return ("admin", text[:500])
        # A long tracking-prefixed input is still sensitive; do not relay it.
        # Avoid running an unrestricted regex against large webhook messages.
        long_input = len(text) > 120
        enroll = False
        contact = False
        command = None
        if not long_input:
            command = _CONTACT_COMMAND.fullmatch(text)
            contact = command is not None
            if not command:
                command = _ENROLL_COMMAND.fullmatch(text)
                enroll = command is not None
            if not command:
                command = _COMMAND.fullmatch(text)
        if not command and _SENSITIVE_PREFIX.match(text[:120]):
            # Malformed prefixes are a private handoff; never extract a phone
            # or fall through to a dashboard preview/AI with the raw message.
            command = _COMMAND.fullmatch("ติดตามงาน malformed")
        if source.get("type") != "user":
            return ("private", None) if command else None
        user = source.get("userId", "")
        if not isinstance(user, str) or not _UID.fullmatch(user):
            return ("handoff", None) if command else None
        key, now = self._key(user), self.clock()
        with self.lock:
            self._clean(now)
            pending = key in self.sessions
            if text == "ยกเลิกติดตามงาน" and pending:
                self.sessions.pop(key, None)
                return ("cancel", None)
            if command:
                arg = command.group(1)
                if not arg:
                    if contact:
                        if len(self.sessions) >= self.max_users and key not in self.sessions:
                            return ("handoff", None)
                        self.sessions[key] = now + self.session_ttl
                        return ("contact_prompt", None)
                    if enroll:
                        return ("enroll_prompt", None)
                    if len(self.sessions) >= self.max_users and key not in self.sessions:
                        return ("handoff", None)
                    self.sessions[key] = now + self.session_ttl
                    return ("prompt", None)
                phone = parse_contact_claim(arg) if contact else normalize_phone(arg)
            elif pending and (parse_contact_claim(text) or re.match(r"^ชื่อ(?:ลูกค้า)?[ :：]", text)):
                # The menu explicitly offers name + phone; never forward that
                # private response into general AI or the dashboard relay.
                contact = True
                phone = parse_contact_claim(text)
            elif pending:
                # A normal standalone phone, with optional natural เบอร์ label.
                # A non-tracking message is not consumed, preserving other bot work.
                has_phone_label = re.match(r"^(?:เบอร์โทรศัพท์|เบอร์โทร|เบอร์)\s*[:：]?\s*", text)
                candidate = re.sub(r"^(?:เบอร์โทรศัพท์|เบอร์โทร|เบอร์)\s*[:：]?\s*", "", text)
                phone = normalize_phone(candidate)
                # Preserve other work/quote/payment messages with ordinary
                # numbers. Only phone-shaped input, explicit phone labels or
                # order reference labels are tracking follow-ups.
                phone_like = re.search(r"(?:\+?66|0)[0-9๐-๙ ()-]{7,15}[0-9๐-๙]", candidate.translate(_THAI_NUM))
                if not phone and not (has_phone_label or phone_like or
                    re.match(r"^(?:เลข(?:ที่|อ้างอิง)?งาน|รหัสงาน|เลขอ้างอิง)", candidate)):
                    return None
            else:
                return None
            attempts = self.attempts.get(key, [])
            if (len(attempts) >= self.per_user or len(self.global_attempts) >= self.global_cap or
                len(self.attempts) >= self.max_users and key not in self.attempts):
                # Identical failure response, no phone-dependent rate differences.
                return ("limited", None)
            attempts.append(now)
            self.attempts[key] = attempts
            self.global_attempts.append(now)
            self.sessions[key] = now + self.session_ttl
            return ("contact_claim" if contact else ("enroll" if enroll else "lookup"), phone) if phone else (("contact_prompt", None) if contact else ("handoff", None))

    def _issue_enrollment(self, line_key, phone_key, claimed_name=None):
        """One-time proof of origin: a signed private LINE request and phone hash.
        Not itself evidence of order ownership; admin verifies separately.
        """
        now = self.clock()
        with self.lock:
            self._clean(now)
            if len(self.enrollments) >= self.max_users:
                return None
            code = "T-" + base64.b32encode(secrets.token_bytes(10)).decode("ascii")
            ck = hmac.new(self.salt, code.encode(), hashlib.sha256).digest()
            name_key = (hmac.new(self.salt, claimed_name.encode(), hashlib.sha256).digest()
                        if claimed_name else None)
            self.enrollments[ck] = (line_key, phone_key, now + self.enrollment_ttl, name_key)
        return code

    def approve(self, source, text, admin_line_id):
        """Prepare a TSV row, never write a sheet, strictly admin-private only.
        The administrator must independently verify WM order ownership before
        invoking this explicit approval command. The code is short-lived and
        can only bind the original authenticated requester, not a supplied UID.
        """
        user = source.get("userId", "") if isinstance(source, dict) else ""
        if (not self.enabled or not isinstance(admin_line_id, str) or
            not _UID.fullmatch(admin_line_id) or not isinstance(user, str) or
            source.get("type") != "user" or not hmac.compare_digest(user, admin_line_id)):
            return Reply(ADMIN_DENIED)
        command = _command_text(text) if isinstance(text,str) else ""
        match = _ADMIN_PREFIX.match(command)
        # Catch malformed commands for privacy, but only execute the exact
        # documented space-delimited syntax.
        parts = ([part.strip() for part in command[match.end():].split("|")]
                 if match and len(command)>match.end() and command[match.end()].isspace() else [])
        if (len(parts)!=4 or not _ADMIN_CODE.fullmatch(parts[0].upper()) or
            not _JOB_REF.fullmatch(parts[1].upper()) or
            re.search(r"(?:MEMOIR|M9$|M8$)", parts[1], re.I) or
            not _safe_name(parts[2]) or parts[3] not in ALLOWED_STATUS):
            return Reply(ADMIN_FORMAT)
        code, job_ref, name, status = parts[0].upper(), parts[1].upper(), parts[2], parts[3]
        ck = hmac.new(self.salt, code.encode(), hashlib.sha256).digest()
        now = self.clock()
        with self.lock:
            self._clean(now)
            record = self.enrollments.get(ck)
            if not record:
                return Reply(ADMIN_DENIED)
            line_key, phone_key, _expiry, name_key = record
            if name_key is not None:
                entered = normalize_contact_name(name)
                if not entered or not hmac.compare_digest(name_key, hmac.new(self.salt, entered.encode(), hashlib.sha256).digest()):
                    return Reply(ADMIN_NAME_MISMATCH)
            self.enrollments.pop(ck, None)
            # Remove sibling challenge codes for this exact identity, preventing
            # accidental double enrollment. A different owned order needs new proof.
            self.enrollments = {k:v for k,v in self.enrollments.items()
                                if (v[0],v[1]) != (line_key,phone_key)}
        approved_at = self.now()
        expire_at = approved_at + timedelta(days=14)
        def stamp(value): return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
        # Stable HMAC of the verified WM job reference: a repeated enrollment
        # for the same order yields the same tracking ID. The raw reference is
        # never emitted in the reader or customer message. Duplicating a row
        # fails the reader closed; the owner should update that row in place.
        job_key = hmac.new(self.secret.encode(), ("WM-tracking-job-v1:" + job_ref).encode(), hashlib.sha256).digest()
        jid = "WM-" + base64.b32encode(job_key).decode("ascii")[:20]
        values = ("WM", jid, line_key, phone_key, name, status, APPROVED, stamp(approved_at), stamp(expire_at))
        return Reply("เตรียมแถวสำหรับทะเบียน WM ส่วนตัวแล้ว (ยังไม่ได้บันทึก)\n"
                     "ตรวจรหัสติดตามในทะเบียนแอดมินก่อน หากมีแล้วให้แก้แถวเดิม ไม่เพิ่มซ้ำ; ถ้าใหม่ให้จับคู่เลขงาน WM ที่ตรวจไว้และวางแถวด้านล่างในชีตติดตามงาน\n\n"
                     + "\t".join(values))

    def resolve(self, source, selected):
        action, phone = selected
        if action == "prompt": return Reply(PROMPT if self.enabled else FALLBACK_PROMPT,card_kind="verification")
        if action == "enroll_prompt":
            return Reply("หากต้องการเพิ่มงานอีกหนึ่งรายการ พิมพ์ ผูกงานเพิ่ม ตามด้วยเบอร์ที่เคยแจ้งกับ WM เช่น ผูกงานเพิ่ม 08XXXXXXXX ในแชตส่วนตัวนี้ค่ะ" if self.enabled else FALLBACK_PROMPT)
        if action == "contact_prompt": return Reply(CONTACT_PROMPT)
        if action == "contact_claim":
            if source.get("type") != "user":
                return Reply(PRIVATE_ONLY)
            if not self.enabled:
                return Reply(CONTACT_RECEIVED, True)
            try:
                name, mobile = phone
                line, ph = identity_keys(self.secret, source.get("userId", ""), mobile)
                code = self._issue_enrollment(line, ph, name)
            except Exception:
                code = None
            # No raw name/phone, and no lookup or status disclosure by name alone.
            return Reply(CONTACT_RECEIVED + ("\nรหัสให้แอดมินตรวจสอบ: " + code if code else ""), True)
        if action == "private": return Reply(PRIVATE_ONLY)
        if action == "cancel": return Reply(CANCEL)
        if action == "limited": return Reply(HANDOFF, card_kind="admin_pending")
        if action not in {"lookup", "enroll"} or not self.enabled:
            return Reply(HANDOFF, True, "admin_pending")
        # Independent check because no request handler can supply arbitrary userId.
        if source.get("type") != "user":
            return Reply(PRIVATE_ONLY)
        try:
            line, ph = identity_keys(self.secret, source.get("userId", ""), phone)
        except Exception:
            return Reply(HANDOFF, True, "admin_pending")
        found = None
        if action == "lookup":
            try:
                rows = self.read_rows()
                found = find_approved_jobs(rows, line, ph, self.now())
            except Exception:
                # Never log credentials, IDs, worksheet contents, phone, or exceptions.
                pass
        if not found:
            code = self._issue_enrollment(line, ph)
            # Identical generic response for unknown, mis-matched, expired,
            # unapproved and unavailable read model; no existence oracle.
            return Reply(HANDOFF + ("\nรหัสให้แอดมินตรวจสอบ: " + code if code else ""), True, "admin_pending")
        name, statuses = found
        # Customer view contains only name and actual approved production status.
        return Reply("ชื่อ: " + name + "\nสถานะงาน:\n" + "\n".join("• " + s for s in statuses),card_kind="authorized_status",display_name=name,statuses=tuple(statuses))
