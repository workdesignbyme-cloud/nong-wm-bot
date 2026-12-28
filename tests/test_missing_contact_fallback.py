import unittest
import test_wm_tracking as existing
from wm_tracking import TrackingService, CONTACT_RECEIVED, CONTACT_PROMPT, PRIVATE_ONLY, parse_contact_claim
from test_wm_tracking import source, PHONE

class MissingContactFallbackTests(unittest.TestCase):
    def setUp(self):
        def must_not_read():
            raise AssertionError("No reader allowed")
        self.svc=TrackingService(False,read_rows=must_not_read)
    def ask(self,msg,kind="user"):
        src=source(kind=kind)
        selected=self.svc.select(src,msg)
        return self.svc.resolve(src,selected)
    def test_menu_request_name_number(self):
        self.assertIn("เพิ่มเบอร์ติดตามงาน",self.ask("ติดตามงาน").text)
        reply=self.ask("ชื่อ: ลูกค้าทดสอบ ก\nเบอร์โทร: "+PHONE)
        self.assertEqual(reply.text, CONTACT_RECEIVED)
        self.assertTrue(reply.needs_admin)
        self.assertNotIn(PHONE,reply.text)
    def test_explicit_request(self):
        self.assertEqual(self.ask("เพิ่มเบอร์ติดตามงาน").text,CONTACT_PROMPT)
        self.assertEqual(self.ask("เพิ่มเบอร์ติดตามงาน ลูกค้าทดสอบ ก | "+PHONE).text,CONTACT_RECEIVED)
    def test_group_private_only(self):
        self.assertEqual(self.ask("เพิ่มเบอร์ติดตามงาน ลูกค้าทดสอบ ก | "+PHONE,"group").text,PRIVATE_ONLY)
    def test_malformed_does_not_relay(self):
        self.assertEqual(self.ask("เพิ่มเบอร์ติดตามงาน: ลูกค้า | "+PHONE).text,CONTACT_PROMPT)
        self.assertIsNone(parse_contact_claim("ลูกค้า | 076000001"))
    def test_actual_signed_dispatch(self):
        f=existing.SignedWebhookTests();f.setUp()
        f.service=self.svc;f.env["tracking_service"]=self.svc
        self.assertEqual(f.post("เพิ่มเบอร์ติดตามงาน ลูกค้าทดสอบ ก | "+PHONE),("OK",200))
        self.assertEqual(f.sent[-1][1],CONTACT_RECEIVED)
        self.assertFalse(f.relay or f.normal)
        self.assertNotIn(PHONE,f.sent[-1][1])
