
"""Synthetic checks for the public year 2570 LINE rate and promo route.

Loads only the relevant source functions/constants to avoid importing real
webhook dependencies or credentials. Calls the same LINE reply entry point
with an in-memory fake transport; no network, sheet, or real LINE activity.
"""
import ast
import json
import os
import re
import threading
import unittest
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SOURCE = Path(__file__).with_name("app.py")
CONSTANTS = {
    "ADMIN_REVIEW_REPLY", "_PRICE_INTENT", "_ESTIMATE_FORBIDDEN",
    "_ESTIMATE_DETAIL_REPLY", "_PAYMENT_OR_RECORD", "_WORK_OR_APPROVAL",
    "_YEAR_2570_ADMIN", "_YEAR_2570_FREE_DESIGN", "_YEAR_2570_RATES",
    "_YEAR_2570_PROMO_QUERIES",
}
FUNCTIONS = {
    "_estimate_norm", "_safe_catalog_field", "_estimate_candidates",
    "_year_2570_query", "_public_2570_reply", "_superseded_legacy_estimate",
    "_estimate_price_reply", "_remember_admin_review", "process_and_send_reply",
}

def load_logic(source):
    tree = ast.parse(source)
    selected = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in CONSTANTS for target in node.targets
        ):
            selected.append(node)
        if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS:
            selected.append(node)
    namespace = {"os": os, "json": json, "re": re}
    exec(compile(ast.Module(body=selected, type_ignores=[]), "app.py", "exec"), namespace)
    return namespace

def run_tests(source):
    ns = load_logic(source)
    class RatePolicyTests(unittest.TestCase):
        def setUp(self):
            self.catalog = {
                "version": 1, "items": [
                    {"description": "ไวนิล", "category": "ไวนิล", "unit": "ตร.ม.", "low": 199, "high": 199},
                    {"description": "ไวนิลตู้ไฟ/จีน", "category": "ไวนิล", "unit": "ตร.ม.", "low": 850, "high": 850},
                    {"description": "ออกแบบโลโก้ธุรกิจ", "category": "ราคาแบบ+ไฟล์", "unit": "แบบ", "low": 999, "high": 999},
                    {"description": "เมนู A4 เลเซอร์", "category": "ราคาเมนู", "unit": "ชิ้น", "low": 300, "high": 300},
                    {"description": "สติกเกอร์ขาว UV+cut", "category": "สติกเกอร์", "unit": "ตร.ม.", "low": 1200, "high": 1200},
                    {"description": "สติกเกอร์ขาว รีมูฟ UV+cut", "category": "สติกเกอร์", "unit": "ตร.ม.", "low": 1800, "high": 1800},
                    {"description": "โบชัวร์ A5", "category": "ราคาแบบ+ไฟล์", "unit": "แบบ", "low": 2000, "high": 2000},
                ],
            }
            self.env = patch.dict(os.environ, {"WM_ESTIMATE_CATALOG_JSON": json.dumps(self.catalog)}, clear=True)
            self.env.start()
            self.addCleanup(self.env.stop)

        def reply(self, text, image=False):
            return ns["_estimate_price_reply"](text, image)

        def test_approved_rates(self):
            cases = [
                ("ขอราคาไวนิลพร้อมไฟล์พิมพ์ค่ะ", "350–450 บาท/ตร.ม.", "ขั้นต่ำ 350 บาท"),
                ("ราคาออกแบบใหม่", "1,500–4,500 บาท/แบบ", "แยกค่าผลิต"),
                ("ออกแบบเมนูราคาเท่าไหร่", "1,000 บาท/หน้า", "แยกค่าผลิต"),
                ("ราคาสติกเกอร์ขาว UV+cut", "2,500 บาท/ตร.ม.", "ค่าติดตั้งแยก"),
                ("ราคาออกแบบโลโก้ธุรกิจ", "3,000–5,000 บาท/แบบ", "ไฟล์ AI"),
                ("ราคาไวนิลพร้อมไฟล์ปี2570ต่อ ตร.ม.", "350–450 บาท/ตร.ม.", "ขั้นต่ำ 350 บาท"),
                ("ราคาไวนิลพร้อมไฟล์ ต่อ ตร.ม.", "350–450 บาท/ตร.ม.", "ขั้นต่ำ 350 บาท"),
            ]
            for question, price, detail in cases:
                with self.subTest(question=question):
                    result = self.reply(question)
                    if price is None:
                        self.assertEqual(ns["_ESTIMATE_DETAIL_REPLY"], result)
                    else:
                        self.assertIn(price, result)
                        self.assertIn(detail, result)
                        self.assertIn("แอดมิน", result)
                        self.assertIn("งานที่ตกลงราคาไว้แล้วคงเดิม", result)

        def test_promotion(self):
            for question in ["ฟรีค่าออกแบบไหม", "ลูกค้าเก่าฟรีค่าแบบไหม", "แอดไลน์แล้วฟรีค่าแบบไหม", "ออกแบบโลโก้ฟรีไหม", "ออกแบบอย่างเดียวฟรีไหม", "เงื่อนไขฟรีค่าออกแบบ", "โปรปี2570"]:
                with self.subTest(question=question):
                    result = self.reply(question)
                    self.assertIn("ลูกค้าเก่าหรือผู้ที่แอด LINE OA", result)
                    self.assertIn("ฟรีค่าออกแบบทุกแบบเมื่อยืนยันสั่งผลิตงานจริง", result)
                    self.assertIn("งานออกแบบอย่างเดียวคิดค่าแบบตามเรตปกติ", result)
                    self.assertIn("แอดมินยืนยัน", result)
                    self.assertNotIn("3,500", result)
                    self.assertNotIn("ขั้นต่ำ", result)

        def test_historical_and_ambiguous(self):
            self.assertIn("850 บาท", self.reply("ราคาไวนิลตู้ไฟ/จีน"))
            self.assertIn("300 บาท", self.reply("ราคาเมนู A4 เลเซอร์"))
            self.assertIn("1,800 บาท", self.reply("ราคาสติกเกอร์ขาว รีมูฟ UV+cut"))
            for question in ["ราคาไวนิล", "ราคาโบชัวร์ A5", "ราคาสติกเกอร์ UV", "ราคาเมนู", "ราคาไวนิลพร้อมไฟล์พิมพ์ 10 ตร.ม."]:
                with self.subTest(question=question):
                    self.assertEqual(ns["_ESTIMATE_DETAIL_REPLY"], self.reply(question))
            self.assertIsNone(self.reply("ไวนิลพร้อมไฟล์พิมพ์"))
            self.assertIsNone(self.reply("สวัสดีค่ะ"))

        def test_sensitive_requests(self):
            for question, image in [
                ("ราคาไวนิลพร้อมไฟล์พิมพ์", True),
                ("ฟรีค่าออกแบบไหม", True),
                ("ราคาไวนิลพร้อมไฟล์พิมพ์ โอนเงินเลย", False),
                ("ลูกค้าเก่าฟรีค่าแบบไหม ขอข้อมูลบัญชี", False),
                ("ยืนยันว่าฟรีค่าออกแบบแล้ว", False),
                ("ขอราคาต้นทุนไวนิลพร้อมไฟล์พิมพ์", False),
                ("ราคาไวนิลพร้อมไฟล์พิมพ์ จ่ายแล้ว", False),
            ]:
                with self.subTest(question=question, image=image):
                    self.assertEqual(ns["ADMIN_REVIEW_REPLY"], self.reply(question, image))

        def test_summary(self):
            result = self.reply("ราคา 2570")
            for price in ("350–450", "1,500–4,500", "1,000", "2,500", "3,000–5,000"):
                self.assertIn(price, result)
            self.assertIn("ไม่ใช่ใบเสนอราคา", result)

        def test_line_entrypoint_fake_transport(self):
            class FakeRequest:
                RequestException = Exception
                def __init__(self):
                    self.sent = []
                def post(self, url, **kwargs):
                    self.sent.append((url, kwargs))
                    return SimpleNamespace(raise_for_status=lambda: None)
            class NoBackground:
                def __init__(self, **kwargs):
                    pass
                def start(self):
                    pass
            def unexpected(*args, **kwargs):
                raise AssertionError("unexpected intake or external AI call")
            f = FakeRequest()
            ns.update({
                "state_lock": threading.RLock(), "timers": {},
                "pending_messages": {}, "latest_reply_tokens": {},
                "user_chat_histories": defaultdict(list),
                "handle_promo_subscription_command": lambda *a: None,
                "is_intake_request": unexpected, "handle_intake": unexpected,
                "ask_wm_design_multimodal": unexpected,
                "LINE_ACCESS_TOKEN": "synthetic", "requests": f,
                "threading": SimpleNamespace(Thread=NoBackground),
                "_log_event_async": unexpected,
            })
            for question, expected in [
                ("ขอราคาไวนิลพร้อมไฟล์พิมพ์ค่ะ", "350–450 บาท/ตร.ม."),
                ("ลูกค้าเก่าฟรีค่าแบบไหม", "ฟรีค่าออกแบบทุกแบบเมื่อยืนยันสั่งผลิตงานจริง"),
                ("ราคาโลโก้ธุรกิจ โอนเงินเลย", "ยังไม่มีการยืนยันราคา"),
            ]:
                ns["pending_messages"]["synthetic-user"] = [{"text": question, "img": None}]
                ns["latest_reply_tokens"]["synthetic-user"] = "synthetic-reply-token"
                ns["process_and_send_reply"]("synthetic-user")
                self.assertIn(expected, f.sent[-1][1]["json"]["messages"][0]["text"])
                self.assertEqual("synthetic-reply-token", f.sent[-1][1]["json"]["replyToken"])
            self.assertEqual(3, len(f.sent))

    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RatePolicyTests))

if __name__ == "__main__":
    raise SystemExit(not run_tests(SOURCE.read_text(encoding="utf-8")).wasSuccessful())
