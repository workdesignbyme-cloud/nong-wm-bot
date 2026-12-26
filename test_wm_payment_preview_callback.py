"""Exercise the real callback and signature verification functions, without network.

AST extraction runs the actual two definitions from app.py, avoiding global
service setup and all provider credentials; every outbound effect is mocked
or prohibited. The source assertions also catch placement regressions.
"""
import ast
import base64
import hashlib
import hmac
import json
from pathlib import Path
import types
import unittest
from unittest.mock import Mock

from wm_payment_preview import is_preview_command, payment_preview

SOURCE=Path(__file__).with_name('app.py').read_text(encoding='utf-8')
SECRET='test-signature-secret'
ADMIN='test-admin'
EXAMPLE='ตรวจยอดตัวอย่าง TEST123 | 500.20 | 100.10 | 5.05 | 200.03'


class RequestException(Exception):
    pass


def prohibited(*args, **kwargs):
    raise AssertionError('Preview must not use existing business data, relay, lead or notification paths')


def callback_env():
    tree=ast.parse(SOURCE)
    functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {'verify_line_signature','callback'}]
    assert len(functions)==2
    for node in functions:
        node.decorator_list=[]
    mod=ast.fix_missing_locations(ast.Module(body=functions,type_ignores=[]))
    requests=types.SimpleNamespace(post=Mock(return_value=Mock()),RequestException=RequestException)
    ns={'base64':base64,'hashlib':hashlib,'hmac':hmac,'json':json,'requests':requests,
        'LINE_CHANNEL_SECRET':SECRET,'LINE_ACCESS_TOKEN':'synthetic-token','ADMIN_LINE_USER_ID':ADMIN,
        'is_preview_command':is_preview_command,'payment_preview':payment_preview,
        'is_admin_command':lambda text:False,'task_manager':Mock(),
        'app':types.SimpleNamespace(logger=Mock()),'_claim_contact_event':prohibited,
        'send_wm_dashboard_notice':prohibited,'notify_admin_contact':prohibited,
        'tracking_service':types.SimpleNamespace(select=prohibited),
        'ask_wm_design_multimodal':prohibited,'log_customer_event':prohibited,'_sheets_request':prohibited}
    ns['task_manager'].handle_command.side_effect=prohibited
    exec(compile(mod,'app.py','exec'),ns)
    return ns


def signed_event(ns, *, text=EXAMPLE, user=ADMIN, source_type='user', signed=True, token='test-reply-token'):
    event={'type':'message','source':{'userId':user,'type':source_type},
           'message':{'type':'text','text':text,'id':'test-event'},'replyToken':token}
    raw=json.dumps({'events':[event]},ensure_ascii=False).encode('utf-8')
    signature=base64.b64encode(hmac.new(SECRET.encode(),raw,hashlib.sha256).digest()).decode() if signed else 'bad'
    ns['request']=types.SimpleNamespace(get_data=lambda cache:raw,headers={'X-Line-Signature':signature})
    return ns['callback']()


class CallbackPreviewTests(unittest.TestCase):
    def setUp(self):
        self.ns=callback_env()

    def test_verified_admin_private_reply_only(self):
        self.assertEqual(signed_event(self.ns),('OK',200))
        post=self.ns['requests'].post
        post.assert_called_once()
        args=post.call_args
        self.assertEqual(args.args[0],'https://api.line.me/v2/bot/message/reply')
        payload=args.kwargs['json']
        self.assertEqual(payload['replyToken'],'test-reply-token')
        text=payload['messages'][0]['text']
        self.assertIn('195.02 บาท',text)
        self.assertIn('ยังไม่บันทึก',text)
        self.assertIn('REF ซ้ำ',text)
        self.assertIn('ยังไม่ออกใบเสร็จ',text)

    def test_invalid_signature_rejected_before_handler(self):
        self.assertEqual(signed_event(self.ns,signed=False),('Unauthorized',401))
        self.ns['requests'].post.assert_not_called()

    def test_other_user_consumed_without_relay_or_reply(self):
        self.assertEqual(signed_event(self.ns,user='other'),('OK',200))
        self.ns['requests'].post.assert_not_called()

    def test_admin_group_never_replies(self):
        self.assertEqual(signed_event(self.ns,source_type='group'),('OK',200))
        self.ns['requests'].post.assert_not_called()

    def test_admin_room_never_replies(self):
        self.assertEqual(signed_event(self.ns,source_type='room'),('OK',200))
        self.ns['requests'].post.assert_not_called()

    def test_missing_reply_token_consumed(self):
        self.assertEqual(signed_event(self.ns,token=''),('OK',200))
        self.ns['requests'].post.assert_not_called()

    def test_missing_token_configuration_never_replies(self):
        self.ns['LINE_ACCESS_TOKEN']=''
        self.assertEqual(signed_event(self.ns),('OK',200))
        self.ns['requests'].post.assert_not_called()

    def test_malformed_command_gets_usage_only_private(self):
        self.assertEqual(signed_event(self.ns,text='ตรวจยอดตัวอย่าง'),('OK',200))
        t=self.ns['requests'].post.call_args.kwargs['json']['messages'][0]['text']
        self.assertIn('พิมพ์',t)
        self.assertNotIn('ยอดค้างหลังรับ',t)

    def test_non_preview_admin_command_unchanged(self):
        self.ns['task_manager'].handle_command.side_effect=None
        self.ns['task_manager'].handle_command.return_value='คำสั่งเดิม'
        self.assertEqual(signed_event(self.ns,text='งานของวันนี้'),('OK',200))
        self.ns['task_manager'].handle_command.assert_called_once()
        self.assertEqual(self.ns['requests'].post.call_args.kwargs['json']['messages'][0]['text'],'คำสั่งเดิม')

    def test_reply_failure_does_not_log_financial_text(self):
        self.ns['requests'].post.side_effect=RequestException('sensitive error')
        self.assertEqual(signed_event(self.ns),('OK',200))
        self.ns['app'].logger.warning.assert_called_once_with('Private payment preview reply failed')
        self.ns['app'].logger.exception.assert_not_called()


    def test_no_space_or_punctuation_variants_never_relay(self):
        for text in ("ตรวจยอดตัวอย่างTEST123 | 100 | 0 | 0 | 1", "ตรวจยอดตัวอย่าง: TEST123 | 100 | 0 | 0 | 1"):
            self.ns["requests"].post.reset_mock()
            self.assertEqual(signed_event(self.ns, text=text, user="outside"), ("OK",200))
            self.ns["requests"].post.assert_not_called()

    def test_zero_width_group_variant_never_relay(self):
        self.assertEqual(signed_event(self.ns, text="\ufeff\u200b " + EXAMPLE, source_type="group"),("OK",200))
        self.ns["requests"].post.assert_not_called()

    def test_private_malformed_prefix_usage_only(self):
        self.assertEqual(signed_event(self.ns, text="ตรวจยอดตัวอย่าง: TEST123 | 100 | 0 | 0 | 1"),("OK",200))
        text=self.ns["requests"].post.call_args.kwargs["json"]["messages"][0]["text"]
        self.assertIn("พิมพ์",text)
        self.assertNotIn("ยอดค้างหลังรับ",text)

if __name__=='__main__': unittest.main()
