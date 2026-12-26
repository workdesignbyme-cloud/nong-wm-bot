"""Offline-only admin payment arithmetic preview.

Integrate only after the existing LINE callback has verified the raw webhook
signature. The caller must pass the actual signed event source type and user
ID, never values parsed from message text. This module has no Sheets, LINE,
database, network, receipt or other side-effect interfaces.
"""
from decimal import Decimal, InvalidOperation
import hmac
import re

COMMAND = "ตรวจยอดตัวอย่าง"
REF = re.compile(r"^[A-Za-z0-9_-]{6,120}$")
MONEY = re.compile(r"^(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,2})?$")
USAGE = ("พิมพ์ ตรวจยอดตัวอย่าง REF | ยอดงาน | รับชำระแล้ว | "
         "หัก ณ ที่จ่ายสะสม | ยอดโอนครั้งนี้")


def cents(value):
    value = value.strip()
    if not MONEY.fullmatch(value):
        return None
    try:
        amount = Decimal(value)
        return int(amount * 100)
    except (InvalidOperation, ValueError, OverflowError):
        return None


def baht(value):
    return f"{Decimal(value)/Decimal(100):,.2f}"


def is_preview_command(text):
    """Recognize the explicit command, including a missing or malformed argument."""
    if not isinstance(text, str):
        return False
    # Treat an unmistakable command prefix as private even if spacing is wrong.
    # It must not fall through to ordinary customer relays, logs, tasks or AI.
    return re.sub(r"^[\s\ufeff\u200b\u200c\u200d]+", "", text).startswith(COMMAND)


def payment_preview(text, *, signature_verified, source_type, user_id, admin_id):
    """Return a private arithmetic proposal to the verified admin, or None.

    All financial figures are entered by the admin from the already authorized
    manual accounting screen. The function cannot verify bank receipt, job
    identity, duplicate REF, or change any record or issue a receipt.
    """
    if (signature_verified is not True or source_type != "user" or
            not isinstance(admin_id, str) or not admin_id or
            not isinstance(user_id, str) or
            not hmac.compare_digest(user_id.encode("utf-8"), admin_id.encode("utf-8"))):
        return None
    if not is_preview_command(text):
        return None
    message=re.sub(r"^[\s\ufeff\u200b\u200c\u200d]+", "", text).rstrip()
    if len(message) <= len(COMMAND) or not message[len(COMMAND)].isspace():
        return USAGE
    parts=[p.strip() for p in message[len(COMMAND):].strip().split("|")]
    if len(parts)!=5 or not REF.fullmatch(parts[0]):
        return USAGE
    amounts=[cents(p) for p in parts[1:]]
    if any(v is None for v in amounts):
        return "กรุณาใส่จำนวนเงินไม่ติดลบและทศนิยมไม่เกิน 2 ตำแหน่งค่ะ"
    total, paid, withheld, new=amounts
    remaining=total-paid-withheld
    if total<=0 or new<=0 or remaining<=0 or new>remaining:
        return "ยอดไม่สอดคล้องกับงานหรือเกินยอดค้าง กรุณาตรวจยอดในชีตเดิมอีกครั้งค่ะ"
    after=remaining-new
    return ("🧾 ตัวอย่างตรวจยอด (ยังไม่บันทึก)\n"
            f"REF: {parts[0]}\n"
            f"ยอดค้างก่อนรับ: {baht(remaining)} บาท\n"
            f"ยอดโอนที่เสนอ: {baht(new)} บาท\n"
            f"ยอดค้างหลังรับ: {baht(after)} บาท\n"
            f"ผลคำนวณ: {'ยอดคงเหลือ 0 บาท' if after==0 else 'รับบางส่วน'}\n\n"
            "ยังไม่ได้ตรวจเงินเข้าจริง งานที่ตรงกัน หรือ REF ซ้ำ และยังไม่ออกใบเสร็จ "
            "กรุณาตรวจทั้งหมดและบันทึกด้วยตนเองในระบบบัญชีเดิมเมื่อยืนยันแล้วค่ะ")
