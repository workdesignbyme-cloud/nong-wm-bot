import unittest
from wm_payment_preview import payment_preview

class PreviewTests(unittest.TestCase):
    def preview(self,text,**overrides):
        event={'signature_verified':True,'source_type':'user','user_id':'test-admin','admin_id':'test-admin'}
        event.update(overrides)
        return payment_preview(text,**event)
    
    def test_unsigned_does_not_reply(self):
        self.assertIsNone(self.preview('ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 100',signature_verified=False))
    def test_other_user_does_not_reply(self):
        self.assertIsNone(self.preview('ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 100',user_id='other'))
    def test_group_never_shows_finances(self):
        self.assertIsNone(self.preview('ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 100',source_type='group'))
    def test_missing_admin_never_replies(self):
        self.assertIsNone(self.preview('ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 100',admin_id=''))
    def test_unrelated_message_unchanged(self):
        self.assertIsNone(self.preview('สวัสดี'))
    def test_partial_exact_minor_units(self):
        r=self.preview('ตรวจยอดตัวอย่าง TEST123 | 500.20 | 100.10 | 5.05 | 200.03')
        self.assertIn('395.05 บาท',r)
        self.assertIn('195.02 บาท',r)
        self.assertIn('ยังไม่บันทึก',r)
    def test_complete_after_withholding(self):
        r=self.preview('ตรวจยอดตัวอย่าง TEST123 | 1000 | 400 | 30 | 570')
        self.assertIn('ยอดคงเหลือ 0 บาท',r)
        self.assertIn('REF ซ้ำ',r)
        self.assertIn('ยังไม่ออกใบเสร็จ',r)
    def test_overpayment_refused(self):
        self.assertIn('เกินยอดค้าง',self.preview('ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 100.01'))
    def test_negative_or_fractional_cent_refused(self):
        for bad in ['-1','1e99','1.001','NaN','Infinity','+2','1,000']:
            self.assertIn('ทศนิยมไม่เกิน',self.preview(f'ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | {bad}'))
    def test_already_closed_refused(self):
        self.assertIn('เกินยอดค้าง',self.preview('ตรวจยอดตัวอย่าง TEST123 | 100 | 100 | 0 | 1'))
    def test_malformed_ref(self):
        self.assertIn('พิมพ์',self.preview('ตรวจยอดตัวอย่าง ! | 100 | 0 | 0 | 10'))
    def test_duplicate_preview_is_same_proposal_only(self):
        message='ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 50'
        self.assertEqual(self.preview(message),self.preview(message))
        self.assertIn('REF ซ้ำ',self.preview(message))

    def test_malformed_prefix_is_private_and_usage_only(self):
        for text in ("ตรวจยอดตัวอย่างTEST123 | 100 | 0 | 0 | 1", "ตรวจยอดตัวอย่าง: TEST123 | 100 | 0 | 0 | 1"):
            self.assertIn("พิมพ์", self.preview(text))
    def test_zero_width_lead_is_private(self):
        self.assertIn("90.00 บาท", self.preview("\ufeff\u200b ตรวจยอดตัวอย่าง TEST123 | 100 | 0 | 0 | 10"))
if __name__ == '__main__': unittest.main()
