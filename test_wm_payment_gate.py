import ast, base64, hashlib, hmac, json, pathlib, unittest
from types import SimpleNamespace
from unittest.mock import Mock
from wm_payment_gate import DisabledPaymentPilot, dispatch_payment

class GateTests(unittest.TestCase):
    def setUp(self):
        self.flow=Mock(enabled=True)
        self.flow.handle.return_value="SYNTHETIC ADMIN RESULT"
        self.admin="A"
    def gate(self,text="ยืนยันสลิป WMTEST0001 | job | Test | sign",type="user",user="A",signed=True):
        return dispatch_payment(text,signature_verified=signed,source={"type":type,"userId":user},admin_id=self.admin,flow=self.flow)
    def test_admin_private(self):
        self.assertEqual(self.gate().reply,"SYNTHETIC ADMIN RESULT")
        self.flow.handle.assert_called_once()
    def test_group_admin_blocked(self):
        d=self.gate(type="group");self.assertTrue(d.consumed);self.assertIsNone(d.reply);self.flow.handle.assert_not_called()
    def test_room_admin_blocked(self):
        self.assertIsNone(self.gate(type="room").reply);self.flow.handle.assert_not_called()
    def test_missing_source_type_blocked(self):
        self.assertTrue(self.gate(type=None).consumed);self.flow.handle.assert_not_called()
    def test_unsigned_blocked(self):
        self.assertTrue(self.gate(signed=False).consumed);self.flow.handle.assert_not_called()
    def test_customer_admin_command_blocked(self):
        self.assertIn("แอดมิน",self.gate(user="B").reply);self.flow.handle.assert_not_called()
    def test_missing_admin_blocked(self):
        self.admin="";self.assertIn("แอดมิน",self.gate().reply);self.flow.handle.assert_not_called()
    def test_customer_details_direct_only(self):
        self.assertEqual(self.gate("ข้อมูลสลิป WMTEST0001 | Test | sign",user="B").reply,"SYNTHETIC ADMIN RESULT")
        self.flow.handle.assert_called_once_with("B","ข้อมูลสลิป WMTEST0001 | Test | sign")
    def test_customer_details_group_blocked(self):
        self.assertIsNone(self.gate("ข้อมูลสลิป WMTEST0001 | Test | sign",type="group",user="B").reply);self.flow.handle.assert_not_called()
    def test_reports_group_blocked(self):
        for x in ("งานค้างทั้งหมด","สรุปงานค้าง","เงินค้าง","สลิปรอตรวจ"):
            self.assertTrue(self.gate(x,type="group").consumed)
        self.flow.handle.assert_not_called()
    def test_reports_existing_admin_private_preserved_when_disabled(self):
        self.flow.enabled=False;self.assertFalse(self.gate("เงินค้าง").consumed);self.flow.handle.assert_not_called()
    def test_disabled_payment_never_dispatched(self):
        self.flow.enabled=False;self.assertIn("ยังไม่เปิด",self.gate().reply);self.flow.handle.assert_not_called()
    def test_safe_non_payment_passes(self):
        for x in ("สวัสดี","ขอใบเสนอราคา","ติดตามงาน","ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 100"):
            self.assertFalse(self.gate(x).consumed)
        self.flow.handle.assert_not_called()
    def test_whitespace_and_missing_arguments(self):
        for x in ("ยืนยันสลิป","ยืนยันสลิป\u00a0ABC123","ตรวจสลิป\nABC123"):
            self.assertTrue(self.gate(x,type="group").consumed)
        self.flow.handle.assert_not_called()
    def test_exception_consumed_no_fallthrough(self):
        self.flow.handle.side_effect=RuntimeError("synthetic secret")
        d=self.gate();self.assertTrue(d.consumed);self.assertNotIn("synthetic secret",d.reply)
    def test_unicode_user_not_admin(self):
        self.assertIn("แอดมิน",self.gate(user="ผู้ใช้").reply);self.flow.handle.assert_not_called()

class WebhookTests(unittest.TestCase):
    def setUp(self):
        self.ns={"base64":base64,"hashlib":hashlib,"hmac":hmac,"json":json,
                 "LINE_CHANNEL_SECRET":"synthetic-secret","LINE_ACCESS_TOKEN":"not-real",
                 "ADMIN_LINE_USER_ID":"A","dispatch_payment":dispatch_payment,
                 "_payment_pilot":DisabledPaymentPilot(),
                 "app":Mock(),"requests":Mock(),"request":Mock()}
        # Execute the unchanged real signature verifier + edited callback, not a copy.
        tree=ast.parse(pathlib.Path(__file__).with_name("app.py").read_text())
        for name in ("verify_line_signature","callback"):
            node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name)
            node.decorator_list=[]
            exec(compile(ast.Module(body=[node],type_ignores=[]),"app.py","exec"),self.ns)
        self.ns["requests"].RequestException=RuntimeError
        # If the guard fails to consume, unavailable downstream task/relay dependencies
        # cause the test to fail, rather than silently accepting a leak.
    def event(self,source,signature=True,text="ยืนยันสลิป ABC123"):
        body=json.dumps({"events":[{"type":"message","source":source,"message":{"type":"text","text":text},"replyToken":"synthetic"}]}).encode()
        sig=base64.b64encode(hmac.new(b"synthetic-secret",body,hashlib.sha256).digest()).decode()
        self.ns["request"].get_data.return_value=body
        self.ns["request"].headers={"X-Line-Signature":sig if signature else "invalid"}
        return self.ns["callback"]()
    def test_signed_private_admin_only_safe_reply(self):
        self.assertEqual(self.event({"type":"user","userId":"A"}),("OK",200))
        p=self.ns["requests"].post
        p.assert_called_once()
        self.assertEqual(p.call_args.args[0],"https://api.line.me/v2/bot/message/reply")
        self.assertIn("ยังไม่เปิด",p.call_args.kwargs["json"]["messages"][0]["text"])
    def test_group_signed_no_reply_or_relay(self):
        self.assertEqual(self.event({"type":"group","userId":"A"}),("OK",200))
        self.ns["requests"].post.assert_not_called()
    def test_room_signed_no_reply(self):
        self.assertEqual(self.event({"type":"room","userId":"A"}),("OK",200))
        self.ns["requests"].post.assert_not_called()
    def test_unsigned_no_reply(self):
        self.assertEqual(self.event({"type":"user","userId":"A"},False),("Unauthorized",401))
        self.ns["requests"].post.assert_not_called()
    def test_no_new_routes(self):
        current=ast.parse(pathlib.Path(__file__).with_name("app.py").read_text())
        route_calls=[n for n in ast.walk(current) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=="register_routes"]
        self.assertEqual(route_calls,[])
        self.assertFalse(self.ns["_payment_pilot"].enabled)

if __name__=="__main__":unittest.main(verbosity=2)
