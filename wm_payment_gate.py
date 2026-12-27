"""Private-only gate for the payment pilot; no network or data access here."""
from dataclasses import dataclass
import hmac

ADMIN_PREFIXES = ("รับสลิป", "ตรวจสลิป", "ยืนยันสลิป", "ส่งใบเสร็จซ้ำ")
CUSTOMER_PREFIXES = ("ข้อมูลสลิป",)
ADMIN_EXACT = frozenset(("สลิปรอตรวจ", "งานค้างทั้งหมด", "สรุปงานค้าง", "เงินค้าง"))

@dataclass(frozen=True)
class Decision:
    consumed: bool
    reply: str | None = None

class DisabledPaymentPilot:
    enabled = False
    def handle(self, *_args, **_kwargs):
        raise RuntimeError("Financial write pilot is disabled")

def _prefix(text, prefixes):
    return any(text == p or (text.startswith(p) and len(text)>len(p) and text[len(p)].isspace()) for p in prefixes)

def dispatch_payment(text, *, signature_verified, source, admin_id, flow):
    """Consume private financial commands before relays; fail closed on invalid context.

    No image upload or network route is registered here. Actual finance access is
    solely delegated to an explicitly supplied PaymentFlow; the app pilot passes
    a disabled instance. Other business commands are preserved until a separate
    approved rollout. Never send an admin result to a group or room.
    """
    body = text.strip() if isinstance(text,str) else ""
    admin_command = _prefix(body, ADMIN_PREFIXES)
    customer_command = _prefix(body, CUSTOMER_PREFIXES)
    # Existing general reporting remains untouched in disabled mode, except
    # group attempts, which must never enter an admin/reporting flow.
    report_command = body in ADMIN_EXACT
    if not (admin_command or customer_command or report_command):
        return Decision(False)
    if signature_verified is not True or not isinstance(source,dict) or source.get("type") != "user":
        return Decision(True)
    user = source.get("userId")
    if not isinstance(user,str) or not user:
        return Decision(True)
    admin = isinstance(admin_id,str) and bool(admin_id) and hmac.compare_digest(user.encode("utf-8"),admin_id.encode("utf-8"))
    if report_command and not flow.enabled:
        # Do not shadow existing non-payment task/tracking reports in private chat.
        return Decision(False) if admin else Decision(True)
    if (admin_command or report_command) and not admin:
        return Decision(True, "คำสั่งนี้สำหรับแอดมินของ WM Design เท่านั้นค่ะ")
    if not flow.enabled:
        return Decision(True, "ระบบยืนยันสลิปยังไม่เปิดบันทึกเงินจริงค่ะ กรุณาตรวจสอบและยืนยันกับแอดมินก่อน")
    try:
        reply = flow.handle(user,body)
    except Exception:
        # Never log financial command contents or send a failure to other systems.
        return Decision(True, "ยังไม่สามารถยืนยันรายการได้ กรุณาตรวจสอบอีกครั้งค่ะ")
    return Decision(True, reply or "กรุณาตรวจสอบรายการกับแอดมินก่อนค่ะ")
