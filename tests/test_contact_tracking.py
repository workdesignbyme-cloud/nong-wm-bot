import unittest
from wm_tracking import (TrackingService, CONTACT_PROMPT, CONTACT_RECEIVED,
                         ADMIN_NAME_MISMATCH, PRIVATE_ONLY, HEADER,
                         identity_keys, parse_contact_claim, plan_missing_phone_update)
import test_wm_tracking as existing
from test_wm_tracking import A, B, PHONE, SECRET, NOW, source

class ContactTests(unittest.TestCase):
    def setUp(self):
        self.reads=0
        def read():
            self.reads += 1
            return [list(HEADER)]
        self.svc=TrackingService(True,SECRET,read,now=lambda:NOW)
    def chat(self,text,uid=A,kind="user",svc=None):
        svc=svc or self.svc
        src=source(uid,kind)
        selected=svc.select(src,text)
        return svc.resolve(src,selected) if selected else None
    def test_missing_contact_request_does_not_lookup_or_disclose(self):
        self.assertEqual(self.chat("เพิ่มเบอร์ติดตามงาน").text,CONTACT_PROMPT)
        r=self.chat("ชื่อ: ลูกค้าทดสอบ ก\nเบอร์โทร: "+PHONE)
        self.assertTrue(r.text.startswith(CONTACT_RECEIVED))
        self.assertTrue(r.needs_admin)
        self.assertNotIn(PHONE,r.text)
        self.assertNotIn("ลูกค้าทดสอบ ก",r.text)
        self.assertEqual(self.reads,0)
    def test_disabled_still_requests_admin_without_reader(self):
        disabled=TrackingService(False)
        r=self.chat("เพิ่มเบอร์ติดตามงาน ลูกค้าทดสอบ ก | "+PHONE,svc=disabled)
        self.assertEqual(r.text,CONTACT_RECEIVED)
        self.assertTrue(r.needs_admin)
        self.assertEqual(self.reads,0)
    def test_different_admin_name_requires_review_and_does_not_consume(self):
        r=self.chat("เพิ่มเบอร์ติดตามงาน ลูกค้าทดสอบ ก | "+PHONE)
        code=r.text.rsplit(" ",1)[1]
        base="WM TRACK APPROVE "+code+" | WM-TEST-0001 | "
        self.assertEqual(self.svc.approve(source(B),base+"ลูกค้าทดสอบ ข | กำลังผลิต",B).text,ADMIN_NAME_MISMATCH)
        self.assertIn("ยังไม่ได้บันทึก",self.svc.approve(source(B),base+"ลูกค้าทดสอบ ก | กำลังผลิต",B).text)
    def test_group_and_invalid_mobile(self):
        self.assertEqual(self.chat("เพิ่มเบอร์ติดตามงาน ลูกค้าทดสอบ ก | "+PHONE,kind="group").text,PRIVATE_ONLY)
        for value in ("someone | 076000001","someone | 0890000001 0890000002","MEMOIR | "+PHONE,"ทดสอบ | 123"):
            self.assertIsNone(parse_contact_claim(value))
        self.assertEqual(self.reads,0)
    def test_match_plan_blank_and_verified_line_only(self):
        lk,_=identity_keys(SECRET,A,PHONE)
        row=["WM","WM-TEST-0001","ลูกค้าทดสอบ ก",lk,""]
        patch=plan_missing_phone_update([row],"ลูกค้าทดสอบ  ก",PHONE,lk)
        self.assertEqual(patch,{"index":0,"expected":tuple(row),"phone":PHONE})
        self.assertEqual(row[4],"")
        wrong,_=identity_keys(SECRET,B,PHONE)
        for rows,key in [([row],wrong),([row],""),([row,row[:1]+["WM-TEST-0002"]+row[2:]],lk),
                         ([row[:4]+["0890000002"]],lk),
                         ([row,["WM","WM-TEST-0002","อื่น",wrong,PHONE]],lk),
                         ([row,["MEMOIR","WM-TEST-0002","อื่น",wrong,""]],lk)]:
            self.assertIsNone(plan_missing_phone_update(rows,"ลูกค้าทดสอบ ก",PHONE,key))
    def test_webhook_route_signed_claim_never_relayed(self):
        fixture=existing.SignedWebhookTests()
        fixture.setUp()
        fixture.post("เพิ่มเบอร์ติดตามงาน ลูกค้าทดสอบ ก | "+PHONE)
        self.assertTrue(fixture.sent[-1][1].startswith(CONTACT_RECEIVED))
        self.assertFalse(fixture.relay or fixture.normal)
        self.assertNotIn(PHONE,fixture.sent[-1][1])
