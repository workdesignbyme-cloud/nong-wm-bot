import unittest
from unittest.mock import Mock, patch
from wm_payment import PaymentFlow, PaymentError
from flask import Flask

class Tests(unittest.TestCase):
    def setUp(self):
        self.flow = PaymentFlow('https://script.google.com/macros/s/test/exec','S'*32,'gemini','admin','line','https://test.example')
        self.flow.api = Mock()
        self.flow.push = Mock(return_value=True)
    def test_disabled_no_interaction(self):
        f=PaymentFlow()
        self.assertIsNone(f.handle('x','ยืนยันสลิป ABC123', 'image'))
    def test_customer_cannot_approve(self):
        self.assertIn('แอดมิน',self.flow.handle('customer','ยืนยันสลิป ABC123'))
        self.flow.api.assert_not_called()
    def test_customer_cannot_report(self):
        self.assertIn('แอดมิน',self.flow.handle('customer','สรุปงานค้าง'))
        self.flow.api.assert_not_called()
    def test_customer_details(self):
        self.flow.api.return_value={'ref':'ABC123'}
        self.assertIn('รอตรวจ',self.flow.handle('customer','ข้อมูลสลิป ABC123 | Anna | ป้าย'))
        self.flow.api.assert_called_once_with('details',ref='ABC123',owner='customer',admin=False,customer='Anna',detail='ป้าย')
    def test_slip_register_not_approve(self):
        self.flow.ocr=Mock(return_value={'is_slip':True,'recipient_matches':True,'amount':500,'ref':'ABC123','date':'23/12/2026','sender':'A'})
        self.flow.api.return_value={'amount':500,'ref':'ABC123'}
        self.assertIn('ยังไม่ใช่การยืนยัน',self.flow.handle('customer','', 'abc'))
        self.assertEqual(self.flow.api.call_args.args[0],'register')
    def test_uncertain_recipient(self):
        self.flow.ocr=Mock(return_value={'is_slip':True,'recipient_matches':False})
        self.assertIn('ยังไม่ชัดเจน',self.flow.handle('customer','', 'abc'))
        self.flow.api.assert_not_called()
    def test_regular_image_unchanged(self):
        self.flow.ocr=Mock(return_value={'is_slip':False})
        self.assertIsNone(self.flow.handle('customer','', 'abc'))
    def test_approve_and_delivery(self):
        self.flow.api.return_value={'ref':'ABC123','receipt':'RE2569-0099','amount':500,'source':'customer','owner':'customer','downloadToken':'a'*64}
        self.assertIn('ส่งใบเสร็จให้ลูกค้าแล้ว',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.assertEqual(self.flow.api.call_args.args[0],'approve')
        self.assertEqual(self.flow.push.call_args.args[0],'customer')
    def test_delivery_retry_no_reapproval(self):
        self.flow.api.return_value={'ref':'ABC123','receipt':'RE2569-0099','amount':500,'source':'customer','owner':'customer','state':'ISSUED','downloadToken':'a'*64}
        self.assertIn('ส่งใบเสร็จให้ลูกค้าแล้ว',self.flow.handle('admin','ส่งใบเสร็จซ้ำ ABC123'))
        self.assertEqual(self.flow.api.call_args.args[0],'get')
    def test_report_protected(self):
        app=Flask('test')
        self.flow.register_routes(app)
        client=app.test_client()
        self.assertEqual(client.post('/wm-payment/daily').status_code,401)
        self.flow.api.assert_not_called()
    def test_receipt_invalid_link(self):
        app=Flask('test')
        self.flow.register_routes(app)
        self.assertEqual(app.test_client().get('/receipt/ABC123/no').status_code,404)
        self.flow.api.assert_not_called()
    def test_receipt_returns_private_pdf(self):
        app=Flask('test')
        self.flow.register_routes(app)
        self.flow.api.return_value={'filename':'test.pdf','base64':'JVBERi0xLjQ='}
        res=app.test_client().get('/receipt/ABC123/'+'a'*64)
        self.assertEqual(res.status_code,200)
        self.assertEqual(res.headers['Cache-Control'],'private, no-store')
    def test_admin_import(self):
        self.flow.api.side_effect=[{}, {'ref':'ABC123','amount':500,'state':'PENDING','matches':[]}]
        self.assertIn('REF ABC123',self.flow.handle('admin','รับสลิป ABC123'))
        self.assertEqual(self.flow.api.call_args_list[0].args[0],'import')

if __name__=='__main__':
    unittest.main()
