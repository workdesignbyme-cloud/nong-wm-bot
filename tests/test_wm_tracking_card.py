import json
import unittest
from wm_tracking import Reply, TrackingService, HANDOFF
from wm_tracking_card import make_line_message
from test_wm_tracking import source, PHONE

class FlexCardTests(unittest.TestCase):
    def test_card_shape_and_fallback_steps(self):
        svc=TrackingService(enabled=False)
        usr=source()
        first=svc.resolve(usr,svc.select(usr,"ติดตามงาน"))
        second=svc.resolve(usr,svc.select(usr,PHONE))
        for reply,stage in [(first,"รอข้อมูลสำหรับตรวจสอบ"),(second,"รอแอดมินตรวจสอบ")]:
            message=make_line_message(reply)
            self.assertEqual(message["type"],"flex")
            self.assertEqual(message["contents"]["type"],"bubble")
            self.assertEqual(message["contents"]["body"]["backgroundColor"],"#FCF8F0")
            self.assertEqual(message["contents"]["header"]["backgroundColor"],"#2E2117")
            out=json.dumps(message,ensure_ascii=False)
            self.assertIn(stage,out)
            for item in [PHONE,"ลูกค้าทดสอบ","กำลังผลิต","เสร็จแล้ว","ต้นทุน"]:
                self.assertNotIn(item,out)
            self.assertEqual(out.count("●"),1)
    def test_fallback_does_not_render_status_object_even_if_accidental(self):
        reply=Reply("secret name",card_kind="authorized_status",display_name="ชื่อทดสอบ",statuses=("กำลังผลิต",))
        self.assertEqual(make_line_message(reply),{"type":"text","text":HANDOFF})
    def test_verified_status_only_name_and_current_status(self):
        reply=Reply("",card_kind="authorized_status",display_name="ชื่อทดสอบ",statuses=("กำลังผลิต",))
        message=make_line_message(reply,allow_status=True)
        out=json.dumps(message,ensure_ascii=False)
        self.assertIn("ชื่อทดสอบ",out)
        self.assertIn("กำลังผลิต",out)
        self.assertNotIn("ชื่อทดสอบ",message["altText"])
        for unexpected in ["รอออกแบบ","รออนุมัติแบบ","รอติดตั้ง","เสร็จแล้ว","ขั้นตอนตัวอย่าง","ต้นทุน","กำไร",PHONE]:
            self.assertNotIn(unexpected,out)
    def test_multiple_verified_jobs_show_only_their_actual_statuses(self):
        reply=Reply("",card_kind="authorized_status",display_name="ชื่อทดสอบ",statuses=("กำลังผลิต","จัดส่งแล้ว"))
        out=json.dumps(make_line_message(reply,allow_status=True),ensure_ascii=False)
        self.assertIn("กำลังผลิต",out)
        self.assertIn("จัดส่งแล้ว",out)
        self.assertNotIn("นัดติดตั้ง",out)
        self.assertNotIn("เสร็จแล้ว",out)
    def test_invalid_status_or_name_fails_closed(self):
        for n,s in [("ชื่อทดสอบ","CLOSED"),("ราคา 5000","กำลังผลิต")]:
            self.assertEqual(make_line_message(Reply("",card_kind="authorized_status",
                            display_name=n,statuses=(s,)),allow_status=True),{"type":"text","text":HANDOFF})
    def test_group_remains_text_and_no_personal_data(self):
        svc=TrackingService(enabled=False)
        usr=source(kind="group")
        message=make_line_message(svc.resolve(usr,svc.select(usr,"ติดตามงาน "+PHONE)))
        self.assertEqual(message["type"],"text")
        self.assertNotIn(PHONE,message["text"])
