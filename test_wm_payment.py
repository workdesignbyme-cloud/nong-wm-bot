import unittest
from unittest.mock import Mock, patch
from wm_payment import PaymentFlow, PaymentError, money_cents
from flask import Flask

class Tests(unittest.TestCase):
    def setUp(self):
        self.flow = PaymentFlow('https://script.google.com/macros/s/test/exec','S'*32,'gemini','admin','line','https://test.example',feature_enabled=True,approval_enabled=True,delivery_enabled=True,routes_enabled=True,expected_recipient='TEST PAYEE')
        self.flow.api = Mock()
        self.flow.push = Mock(return_value=True)
    def pending(self, amount=500, due=50000, detail='ป้าย', matches=None):
        return {'ref':'ABC123','amount':amount,'state':'PENDING','detail':detail,'source':'customer','owner':'customer',
                'matches':matches if matches is not None else [{'key':'key','customer':'Anna','detail':detail,'due':due}]}
    def issued(self, amount=500):
        return {'ref':'ABC123','receipt':'RETEST-0099','amount':amount,'source':'customer','owner':'customer','state':'ISSUED','downloadToken':'a'*64}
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
        self.flow.api.side_effect=[self.pending(), self.issued()]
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

    def test_defaults_disabled_with_credentials(self):
        f=PaymentFlow('https://script.google.com/macros/s/test/exec','S'*32,'gemini','admin','line')
        self.assertFalse(f.enabled)
        self.assertFalse(f.approval_enabled)
        self.assertFalse(f.delivery_enabled)
        self.assertFalse(f.routes_enabled)
        self.assertIsNone(f.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
    def test_routes_absent_by_default(self):
        f=PaymentFlow()
        app=Mock()
        f.register_routes(app)
        app.get.assert_not_called()
        app.post.assert_not_called()
    def test_read_only_dry_run_no_approve(self):
        self.flow.approval_enabled=False
        self.flow.api.return_value=self.pending()
        self.assertIn('โหมดทดลอง',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.flow.api.assert_called_once_with('get',ref='ABC123',owner='admin',admin=True)
        self.flow.push.assert_not_called()
    def test_no_job_key_cannot_commit(self):
        self.assertIn('พิมพ์',self.flow.handle('admin','ยืนยันสลิป ABC123'))
        self.flow.api.assert_not_called()
    def test_mismatched_customer_no_approval(self):
        self.flow.api.return_value=self.pending()
        self.assertIn('ไม่ตรง',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Other | ป้าย'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get'])
    def test_mismatched_detail_no_approval(self):
        self.flow.api.return_value=self.pending()
        self.assertIn('ไม่ตรง',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | อื่น'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get'])
    def test_unknown_job_no_approval(self):
        self.flow.api.return_value=self.pending()
        self.assertIn('ไม่ชัดเจน',self.flow.handle('admin','ยืนยันสลิป ABC123 | wrong | Anna | ป้าย'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get'])
    def test_ambiguous_job_no_approval(self):
        self.flow.api.return_value=self.pending(matches=[{'key':'key','customer':'Anna','due':50000}]*2)
        self.assertIn('ไม่ชัดเจน',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get'])
    def test_overpayment_no_approval(self):
        self.flow.api.return_value=self.pending(amount=501,due=50000)
        self.assertIn('ไม่ตรง',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get'])
    def test_partial_payment_preserves_remaining(self):
        self.flow.api.side_effect=[self.pending(amount=100,due=50000),dict(self.issued(100),remaining=400)]
        self.assertIn('400.00 บาท',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get','approve'])
    def test_repeat_issued_no_approval_or_push(self):
        self.flow.api.return_value=self.issued()
        self.assertIn('ไม่บันทึกยอดซ้ำ',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get'])
        self.flow.push.assert_not_called()
    def test_unknown_backend_approval_result_no_receipt(self):
        self.flow.api.side_effect=[self.pending(),{'ref':'ABC123','state':'PENDING','receipt':'bad','amount':500}]
        self.assertIn('ยังไม่ชัดเจน',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.flow.push.assert_not_called()
    def test_delivery_disabled_even_when_issued(self):
        self.flow.delivery_enabled=False
        self.flow.api.side_effect=[self.pending(), self.issued()]
        self.assertIn('ปิดการส่ง',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.flow.push.assert_not_called()
    def test_wrong_backend_ref_no_commit(self):
        self.flow.api.return_value=dict(self.pending(),ref='OTHER123')
        self.assertIn('ตรวจรายการไม่ได้',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get'])
    def test_invalid_amounts_fail_closed(self):
        for bad in [None,False,True,0,-1,'NaN','Infinity','1.001','1e999999999','abc']:
            self.assertIsNone(money_cents(bad),repr(bad))
        self.assertEqual(money_cents('5.20'),520)
    def test_ocr_invalid_amount_cannot_register(self):
        self.flow.ocr=Mock(return_value={'is_slip':True,'recipient_matches':True,'amount':'NaN','ref':'ABC123','date':'TEST'})
        self.assertIn('ยังไม่ชัดเจน',self.flow.handle('customer','', 'abc'))
        self.flow.api.assert_not_called()
    def test_changed_recipient_never_delivers(self):
        self.flow.api.side_effect=[self.pending(),dict(self.issued(),owner='other')]
        self.assertIn('ผู้รับยังไม่ตรง',self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย'))
        self.flow.push.assert_not_called()
    def test_receipt_retry_uses_same_delivery_key(self):
        self.flow.api.side_effect=[self.pending(), self.issued(), self.issued()]
        self.flow.handle('admin','ยืนยันสลิป ABC123 | key | Anna | ป้าย')
        self.flow.handle('admin','ส่งใบเสร็จซ้ำ ABC123')
        keys=[x.args[2] for x in self.flow.push.call_args_list]
        self.assertEqual(len(keys),2)
        self.assertEqual(keys[0],keys[1])
        self.assertEqual([x.args[0] for x in self.flow.api.call_args_list],['get','approve','get'])
    def test_direct_api_approval_gate(self):
        f=PaymentFlow('https://script.google.com/macros/s/test/exec','S'*32,'gemini','admin','line',feature_enabled=True,http=Mock())
        with self.assertRaises(PaymentError):
            f.api('approve',ref='ABC123',admin=True,owner='admin',jobKey='key',customer='Anna',detail='ป้าย')
        f.http.post.assert_not_called()
    def test_direct_api_even_ready_requires_admin(self):
        f=PaymentFlow('https://script.google.com/macros/s/test/exec','S'*32,'gemini','admin','line',feature_enabled=True,approval_enabled=True,http=Mock())
        for action in ('get','import','approve','report','pending'):
            with self.assertRaises(PaymentError):
                f.api(action,ref='ABC123',admin=True,owner='not-admin')
        f.http.post.assert_not_called()
    def test_direct_pdf_gate(self):
        f=PaymentFlow('https://script.google.com/macros/s/test/exec','S'*32,'gemini','admin','line',feature_enabled=True,http=Mock())
        with self.assertRaises(PaymentError): f.api('pdf',ref='ABC123')
        f.http.post.assert_not_called()

if __name__=='__main__':
    unittest.main()
