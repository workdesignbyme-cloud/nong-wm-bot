import ast
import base64
import hashlib
import hmac
import json
import pathlib
import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from wm_payment_preview import is_preview_command, payment_preview

from wm_tracking import (HEADER, HANDOFF, PRIVATE_ONLY, PROMPT, FALLBACK_PROMPT, CANCEL,
                         MAX_ROWS, TrackingService, identity_keys, normalize_phone,
                         find_approved_jobs, is_admin_command, ADMIN_DENIED, ADMIN_FORMAT)

SECRET = "synthetic-testing-only-tracking-secret"
LINE_SECRET = "synthetic-test-line-webhook"
A, B = "U" + "0" * 32, "U" + "1" * 32
PHONE = "0890000001"
NOW = datetime(2026, 12, 25, 10, tzinfo=timezone.utc)

def source(line_id=A, kind="user"): return {"type": kind, "userId": line_id}
def iso(date): return date.isoformat().replace("+00:00", "Z")
def row(line_id=A, phone=PHONE, name="ลูกค้าทดสอบ ก", status="กำลังผลิต",
        approval="APPROVED", job="WM-" + "A" * 20, business="WM",
        start=NOW - timedelta(days=1), until=NOW + timedelta(days=7)):
    lk, pk = identity_keys(SECRET, line_id, phone)
    return [business, job, lk, pk, name, status, approval, iso(start), iso(until)]

class TrackingTests(unittest.TestCase):
    def service(self, rows=None, enabled=True):
        self.reads = 0
        rows = rows if rows is not None else [list(HEADER), row()]
        def read():
            self.reads += 1
            return rows
        self.t = 10000
        return TrackingService(enabled, SECRET, read, monotonic=lambda: self.t, now=lambda: NOW)

    def answer(self, svc, message, line_id=A, kind="user"):
        src = source(line_id, kind)
        selection = svc.select(src, message)
        return svc.resolve(src, selection) if selection else None

    def test_phone_normalization(self):
        self.assertEqual(normalize_phone("๐๘๙-๐๐๐-๐๐๐๑"), "66890000001")
        self.assertEqual(normalize_phone("+66 89 000 0001"), "66890000001")
        self.assertEqual(normalize_phone("076000001"), "6676000001")
        for v in ["0890000001 or 0890000002", "123", "https://0890000001", "066668900000001", "08900abc001"]:
            self.assertIsNone(normalize_phone(v))

    def test_menu_exact_private_flow(self):
        svc = self.service()
        self.assertEqual(self.answer(svc, "ขอติดตามสถานะงาน").text, PROMPT)
        result = self.answer(svc, PHONE)
        self.assertEqual(result.text, "ชื่อ: ลูกค้าทดสอบ ก\nสถานะงาน:\n• กำลังผลิต")
        self.assertFalse(result.needs_admin)
        self.assertEqual(self.reads, 1)

    def test_other_line_with_same_phone_denied(self):
        svc = self.service()
        result = self.answer(svc, "ติดตามงาน " + PHONE, B)
        self.assertTrue(result.text.startswith(HANDOFF+"\nรหัสให้แอดมินตรวจสอบ: T-"))
        self.assertTrue(result.needs_admin)

    def test_other_phone_with_same_line_denied(self):
        svc = self.service()
        result = self.answer(svc, "ติดตามงาน 0890000002")
        self.assertTrue(result.text.startswith(HANDOFF))

    def test_group_private_only(self):
        svc = self.service()
        self.assertEqual(self.answer(svc, "ติดตามงาน " + PHONE, kind="group").text, PRIVATE_ONLY)
        self.assertEqual(self.reads, 0)

    def test_direct_bare_phone_without_session_not_consumed(self):
        svc = self.service()
        self.assertIsNone(self.answer(svc, PHONE))
        self.assertEqual(self.reads, 0)

    def test_expired_session_and_cancel(self):
        svc = self.service()
        self.answer(svc, "ติดตามงาน")
        self.t += 601
        self.assertIsNone(self.answer(svc, PHONE))
        self.answer(svc, "ติดตามงาน")
        self.assertEqual(self.answer(svc, "ยกเลิกติดตามงาน").text, CANCEL)
        self.assertIsNone(self.answer(svc, PHONE))

    def test_unrelated_intake_and_payment_not_consumed(self):
        svc = self.service()
        self.answer(svc, "ติดตามงาน")
        self.assertIsNone(self.answer(svc, "ขอใบเสนอราคา"))
        self.assertIsNone(self.answer(svc, "ขอราคา 2500 บาท"))
        self.assertIsNone(self.answer(svc, "สติกเกอร์ 1000 ชิ้น"))
        self.assertIsNone(self.answer(svc, "จ่ายครบแล้วไหม"))
        self.assertIsNone(self.answer(svc, "สวัสดีค่ะ"))

    def test_disabled_no_sheet_read(self):
        svc = self.service(enabled=False)
        self.assertEqual(self.answer(svc, "ติดตามงาน").text, FALLBACK_PROMPT)
        self.assertEqual(self.answer(svc, PHONE).text, HANDOFF)
        self.assertEqual(self.reads, 0)

    def test_no_phone_leak_or_prices(self):
        svc = self.service([list(HEADER), row(), row(B, name="ลูกค้าทดสอบ ข", job="WM-" + "B"*20)])
        result = self.answer(svc, "ติดตามงาน " + PHONE).text
        for val in [PHONE, "ลูกค้าทดสอบ ข", A, B, "WM-" + "A"*20, "ต้นทุน", "กำไร", "บาท"]:
            self.assertNotIn(val, result)

    def test_multiple_approved_jobs_same_identity(self):
        svc = self.service([list(HEADER), row(), row(status="พร้อมรับงาน", job="WM-" + "C"*20)])
        self.assertEqual(self.answer(svc, "ติดตามงาน " + PHONE).text,
                         "ชื่อ: ลูกค้าทดสอบ ก\nสถานะงาน:\n• กำลังผลิต\n• พร้อมรับงาน")

    def test_ambiguous_names_fail(self):
        svc = self.service([list(HEADER), row(), row(name="ลูกค้าทดสอบ ข", job="WM-"+"B"*20)])
        self.assertTrue(self.answer(svc, "ติดตามงาน " + PHONE).text.startswith(HANDOFF))

    def test_wrong_scope_duplicate_and_schema_fail(self):
        for rows in [[list(HEADER), row(business="MEMOIR")], [list(HEADER), row(), row()],
                     [list(HEADER)+["price"], row()+["1000"]], [list(HEADER), row()[:-1]]]:
            with self.subTest(rows=len(rows)):
                svc = self.service(rows)
                self.assertTrue(self.answer(svc, "ติดตามงาน " + PHONE).text.startswith(HANDOFF))

    def test_closed_is_not_production_status(self):
        svc = self.service([list(HEADER), row(status="CLOSED")])
        self.assertTrue(self.answer(svc, "ติดตามงาน " + PHONE).text.startswith(HANDOFF))

    def test_no_unapproved_or_expired_or_future_record(self):
        for r in (row(approval="PENDING"), row(until=NOW), row(start=NOW+timedelta(hours=1)),
                  row(until=NOW+timedelta(days=40)), row(name="ลูกค้า 5550000000")):
            svc = self.service([list(HEADER), r])
            self.assertTrue(self.answer(svc, "ติดตามงาน " + PHONE).text.startswith(HANDOFF))

    def test_provider_failure_same_as_unknown(self):
        svc = TrackingService(True, SECRET, lambda: (_ for _ in ()).throw(RuntimeError("sensitive")), now=lambda: NOW)
        self.assertTrue(self.answer(svc, "ติดตามงาน " + PHONE).text.startswith(HANDOFF))

    def test_rate_limit_prevents_6th_read(self):
        svc = self.service()
        for _ in range(5):
            self.answer(svc, "ติดตามงาน " + PHONE)
        result = self.answer(svc, "ติดตามงาน " + PHONE)
        self.assertEqual(result.text, HANDOFF)
        self.assertFalse(result.needs_admin)
        self.assertEqual(self.reads, 5)

    def test_tampered_bad_uid_never_reads(self):
        svc = self.service()
        self.assertEqual(self.answer(svc, "ติดตามงาน " + PHONE, "attacker").text, HANDOFF)
        self.assertEqual(self.reads, 0)

    def test_admin_prepared_record_from_signed_private_challenge(self):
        svc = self.service([list(HEADER)])
        unknown = self.answer(svc,"ติดตามงาน " + PHONE)
        code = unknown.text.rsplit(" ",1)[1]
        command = "WM TRACK APPROVE " + code + " | WM-TEST-0001 | ลูกค้าทดสอบ ก | กำลังผลิต"
        self.assertEqual(svc.approve(source(A),command,B).text,ADMIN_DENIED)
        self.assertEqual(svc.approve(source(B,"group"),command,B).text,ADMIN_DENIED)
        result = svc.approve(source(B), command, B)
        row = result.text.split("\n\n")[1].split("\t")
        self.assertEqual(row[0],"WM")
        self.assertEqual(row[2:4],list(identity_keys(SECRET,A,PHONE)))
        self.assertEqual(row[4:7],["ลูกค้าทดสอบ ก","กำลังผลิต","APPROVED"])
        self.assertNotIn(PHONE,result.text)
        self.assertNotIn(A,result.text)
        self.assertNotIn("WM-TEST-0001",result.text)
        self.assertEqual(svc.approve(source(B),command,B).text,ADMIN_DENIED)
        approved = self.service([list(HEADER),row])
        self.assertEqual(self.answer(approved,"ติดตามงาน "+PHONE).text,
                         "ชื่อ: ลูกค้าทดสอบ ก\nสถานะงาน:\n• กำลังผลิต")
        self.assertTrue(self.answer(approved,"ติดตามงาน "+PHONE,B).text.startswith(HANDOFF))

    def test_admin_requires_explicit_verified_wm_job_reference(self):
        svc = self.service([list(HEADER)])
        code = self.answer(svc,"ติดตามงาน " + PHONE).text.rsplit(" ",1)[1]
        for job in ["", "เลขแถว 3", "M9", "WM-MEMOIR-0001", "WM-TEST-M9", "123"]:
            command = "WM TRACK APPROVE " + code + " | " + job + " | ลูกค้าทดสอบ ก | กำลังผลิต"
            self.assertEqual(svc.approve(source(B), command, B).text, ADMIN_FORMAT)
        old_format = "WM TRACK APPROVE " + code + " | ลูกค้าทดสอบ ก | กำลังผลิต"
        self.assertEqual(svc.approve(source(B),old_format,B).text, ADMIN_FORMAT)
        valid = svc.approve(source(B), "WM TRACK APPROVE "+code+" | WM-TEST-0001 | ลูกค้าทดสอบ ก | กำลังผลิต",B)
        self.assertIn("ยังไม่ได้บันทึก", valid.text)

    def test_stable_id_prevents_duplicate_reenrollment(self):
        svc=self.service([list(HEADER)])
        rows=[]
        for job in ["WM-TEST-0001","wm-test-0001","WM-TEST-0002"]:
            code=self.answer(svc,"ผูกงานเพิ่ม "+PHONE).text.rsplit(" ",1)[1]
            prepared=svc.approve(source(B),"WM TRACK APPROVE "+code+" | "+job+" | ลูกค้าทดสอบ ก | กำลังผลิต",B)
            rows.append(prepared.text.split("\n\n")[1].split("\t"))
        self.assertEqual(rows[0][1], rows[1][1])
        self.assertNotEqual(rows[0][1], rows[2][1])
        self.assertIsNone(find_approved_jobs([list(HEADER),rows[0],rows[1]],*identity_keys(SECRET,A,PHONE),NOW))
        self.assertEqual(self.reads,0)

    def test_existing_customer_can_request_new_job_without_exposing_any_record(self):
        svc=self.service()
        prompt=self.answer(svc,"ผูกงานเพิ่ม")
        self.assertIn("ผูกงานเพิ่ม 08XXXXXXXX",prompt.text)
        self.assertTrue(self.answer(svc,"ผูกงานเพิ่ม "+PHONE).text.startswith(HANDOFF+"\nรหัสให้แอดมินตรวจสอบ: T-"))
        self.assertEqual(self.answer(svc,"ผูกงานเพิ่ม "+PHONE, B,kind="group").text,PRIVATE_ONLY)
        self.assertEqual(self.reads,0)

    def test_disabled_additional_enrollment_is_handoff_without_reader(self):
        svc=self.service(enabled=False)
        self.assertEqual(self.answer(svc,"ผูกงานเพิ่ม").text,FALLBACK_PROMPT)
        self.assertEqual(self.answer(svc,"ผูกงานเพิ่ม "+PHONE).text,HANDOFF)
        self.assertEqual(self.reads,0)

    def test_malformed_private_prefix_intercepted_without_customer_disclosure(self):
        svc=self.service()
        for msg in ("ติดตามงาน:"+PHONE, "ติดตามงาน"+PHONE, "\ufeff\u200b ติดตามงาน:"+PHONE, "ผูกงานเพิ่ม:"+PHONE):
            result=self.answer(svc,msg)
            self.assertEqual(result.text,HANDOFF)
            self.assertNotIn(PHONE,result.text)
        self.assertEqual(self.reads,0)

    def test_malformed_private_admin_command_never_consumes_challenge(self):
        svc=self.service([list(HEADER)])
        code=self.answer(svc,"ติดตามงาน "+PHONE).text.rsplit(" ",1)[1]
        raw="WM TRACK APPROVE"+code+" | WM-TEST-0001 | ลูกค้าทดสอบ ก | กำลังผลิต"
        self.assertTrue(is_admin_command(raw))
        self.assertEqual(svc.approve(source(B),raw,B).text,ADMIN_FORMAT)
        self.assertIn("ยังไม่ได้บันทึก",svc.approve(source(B),"WM TRACK APPROVE "+code+" | WM-TEST-0001 | ลูกค้าทดสอบ ก | กำลังผลิต",B).text)

    def test_admin_challenge_expires(self):
        svc = self.service([list(HEADER)])
        code = self.answer(svc,"ติดตามงาน "+PHONE).text.rsplit(" ",1)[1]
        self.t += 901
        self.assertEqual(svc.approve(source(B),"WM TRACK APPROVE "+code+" | WM-TEST-0001 | ลูกค้าทดสอบ ก | กำลังผลิต",B).text,ADMIN_DENIED)

    def test_malformed_attempts_rate_limited(self):
        svc = self.service()
        for _ in range(5):
            self.answer(svc, "ติดตามงาน 089XXX")
        reply = self.answer(svc, "ติดตามงาน "+PHONE)
        self.assertEqual(reply.text,HANDOFF)
        self.assertFalse(reply.needs_admin)
        self.assertEqual(self.reads,0)

    def test_oversized_sheet_fails(self):
        svc = self.service([list(HEADER)] + [row()] * (MAX_ROWS+1))
        self.assertTrue(self.answer(svc, "ติดตามงาน " + PHONE).text.startswith(HANDOFF))


class SignedWebhookTests(unittest.TestCase):
    """Execute the actual patched webhook, with no Flask/LINE/Google traffic.

    Extract only app.callback and verify_line_signature definitions; preserve
    their bodies exactly, replace external dependencies with in-memory stubs.
    This tests the signed dispatch and privacy boundary of the actual patch.
    """
    def setUp(self):
        self.sent, self.relay, self.alerts, self.normal, self.claimed = [], [], [], [], set()
        self.service = TrackingService(True, SECRET, lambda: [list(HEADER), row()], now=lambda: NOW)
        def claim(key):
            if key in self.claimed: return False
            self.claimed.add(key); return True
        class Thread:
            def __init__(inner, target, args, daemon): inner.fn, inner.args = target, args
            def start(inner): inner.fn(*inner.args)
        class Timer:
            def __init__(inner, interval, fn, args): inner.args = args
            def start(inner): self.normal.append(inner.args)
        class Lock:
            def __enter__(inner): return inner
            def __exit__(inner,*a): pass
        def tracking_reply(src, sel, token, key):
            result = self.service.approve(src,sel[1],B) if sel[0]=="admin" else self.service.resolve(src,sel)
            self.sent.append((token,result.text))
        def noop(*a, **k): pass
        self.env = dict(json=json, hmac=hmac, hashlib=hashlib, base64=base64,
                        LINE_CHANNEL_SECRET=LINE_SECRET, ADMIN_LINE_USER_ID="",
                        WM_DASHBOARD_RELAY_URL="https://example.invalid",
                        WM_DASHBOARD_RELAY_SECRET="x"*32, LINE_OA_CHAT_URL="https://manager.line.biz/",
                        tracking_service=self.service, _send_tracking_reply=tracking_reply, is_admin_command=is_admin_command,
                        is_preview_command=is_preview_command, payment_preview=payment_preview,
                        _claim_contact_event=claim, threading=SimpleNamespace(Thread=Thread, Timer=Timer),
                        send_wm_dashboard_notice=lambda *a: self.relay.append(a),
                        notify_admin_contact=lambda *a: self.alerts.append(a),
                        app=SimpleNamespace(logger=SimpleNamespace(warning=noop, exception=noop)),
                        state_lock=Lock(), pending_messages={}, latest_reply_tokens={}, timers={},
                        process_and_send_reply=noop)
        tree = ast.parse((pathlib.Path(__file__).parents[1]/"app.py").read_text())
        wanted = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name in
                  {"verify_line_signature", "callback"}]
        for x in wanted: x.decorator_list=[]
        exec(compile(ast.Module(body=wanted, type_ignores=[]), "actual-app-webhook", "exec"), self.env)
    def post(self, text, user=A, kind="user", signed=True, eventid="event1"):
        raw=json.dumps({"events":[{"type":"message", "source":source(user,kind),
            "message":{"type":"text","text":text,"id":"m1"}, "replyToken":"r1",
            "webhookEventId":eventid}]}).encode()
        sig=base64.b64encode(hmac.new(LINE_SECRET.encode(),raw,hashlib.sha256).digest()).decode()
        self.env["request"]=SimpleNamespace(get_data=lambda cache: raw, headers={"X-Line-Signature":sig if signed else "bad"})
        return self.env["callback"]()
    def test_signed_dispatch_bypasses_ai_relay_and_logs(self):
        self.assertEqual(self.post("ขอติดตามสถานะงาน"), ("OK", 200))
        self.assertEqual(self.post(PHONE,eventid="event2"), ("OK", 200))
        self.assertEqual(self.sent[-1][1], "ชื่อ: ลูกค้าทดสอบ ก\nสถานะงาน:\n• กำลังผลิต")
        self.assertFalse(self.relay or self.alerts or self.normal)
        self.assertEqual(self.env["pending_messages"], {})
    def test_menu_button_exact_text_and_phone(self):
        self.assertEqual(self.post("ติดตามงาน"),("OK",200))
        self.assertEqual(self.post(PHONE,eventid="event2"),("OK",200))
        self.assertEqual(self.sent[-1][1], "ชื่อ: ลูกค้าทดสอบ ก\nสถานะงาน:\n• กำลังผลิต")
    def test_unauthorized_admin_command_bypasses_ai(self):
        self.post("WM TRACK APPROVE T-AAAAAAAAAAAAAAAA | WM-TEST-0001 | ลูกค้าทดสอบ ก | กำลังผลิต")
        self.assertEqual(self.sent,[("r1",ADMIN_DENIED)])
        self.assertFalse(self.relay or self.normal)
    def test_signed_additional_enrollment_bypasses_ai_and_does_not_disclose_status(self):
        self.post("ผูกงานเพิ่ม "+PHONE)
        self.assertTrue(self.sent[-1][1].startswith(HANDOFF+"\nรหัสให้แอดมินตรวจสอบ: T-"))
        self.assertFalse(self.relay or self.alerts or self.normal)
        self.assertNotIn(PHONE,self.sent[-1][1])
        self.assertNotIn("กำลังผลิต",self.sent[-1][1])

    def test_signed_malformed_tracking_never_reaches_ai_relay(self):
        self.post("\ufeff\u200b ติดตามงาน:"+PHONE)
        self.assertEqual(self.sent[-1][1],HANDOFF)
        self.post("WM TRACK APPROVE:T-AAAAAAAAAAAAAAAA | WM-TEST-0001 | ลูกค้าทดสอบ ก | กำลังผลิต",eventid="event2")
        self.assertEqual(self.sent[-1][1],ADMIN_DENIED)
        self.assertFalse(self.relay or self.alerts or self.normal)

    def test_untrusted_webhook_rejected_before_any_lookup(self):
        self.assertEqual(self.post("ติดตามงาน "+PHONE,signed=False),("Unauthorized",401))
        self.assertFalse(self.sent or self.relay or self.normal)
    def test_group_never_discloses_data(self):
        self.post("ติดตามงาน "+PHONE,kind="group")
        self.assertEqual(self.sent, [("r1", PRIVATE_ONLY)])
    def test_duplicate_tracking_event_only_one_reply(self):
        self.post("ติดตามงาน "+PHONE)
        self.post("ติดตามงาน "+PHONE)
        self.assertEqual(len(self.sent), 1)
    def test_unrelated_flow_unchanged(self):
        self.post("ขอใบเสนอราคา")
        self.assertEqual(len(self.normal), 1)
        self.assertEqual(len(self.relay), 1)
        self.assertEqual(len(self.alerts), 1)
        self.assertFalse(self.sent)

if __name__ == "__main__": unittest.main()
