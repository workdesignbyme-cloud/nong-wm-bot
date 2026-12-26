"""Execute exact production-draft read function using fake credentials/network only."""
import ast
import json
import pathlib
import re
import unittest
from urllib.parse import quote
from types import SimpleNamespace
from wm_tracking import HEADER, TrackingService
from wm_tracking_card import make_line_message
class ReaderBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.reads=[]; self.creds=[]; self.tree=ast.parse((pathlib.Path(__file__).parents[1]/"app.py").read_text())
        class Cred:
            token="synthetic"
            def refresh(inner,*args): pass
        def factory(info,scopes):
            self.creds.append(scopes)
            return Cred()
        def get(url,**kwargs):
            self.reads.append((url,kwargs))
            return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{"values":[list(HEADER)]})
        self.env=dict(re=re,json=json,url_quote=quote,MAX_ROWS=1000,
            WM_TRACKING_ENABLED=True,WM_TRACKING_SHEET_ID="T"*40,
            GOOGLE_SHEET_ID="G"*40,WM_JOBS_SHEET_ID="J"*40,WM_CRM_SHEET_ID="C"*40,
            WM_LEDGER_SHEET_ID="L"*40,WM_DOCS_SHEET_ID="D"*40,
            GOOGLE_SERVICE_ACCOUNT_JSON=json.dumps({"client_email":"intake@example.invalid"}),
            WM_TRACKING_GOOGLE_SERVICE_ACCOUNT_JSON=json.dumps({"client_email":"viewer@example.invalid"}),
            Credentials=SimpleNamespace(from_service_account_info=factory),
            GoogleAuthRequest=lambda:None,requests=SimpleNamespace(get=get))
        fns=[x for x in self.tree.body if isinstance(x,ast.FunctionDef) and x.name in {"_tracking_reader_info","_read_tracking_rows"}]
        exec(compile(ast.Module(body=fns,type_ignores=[]),"reader","exec"),self.env)
    def test_flag_and_source_approval_required(self):
        node=next(x for x in self.tree.body if isinstance(x,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="WM_TRACKING_ENABLED" for t in x.targets))
        self.assertIn("WM_TRACKING_SOURCE_APPROVED",ast.unparse(node))
        self.env["WM_TRACKING_ENABLED"]=False
        with self.assertRaises(RuntimeError): self.env["_read_tracking_rows"]()
        self.assertFalse(self.reads or self.creds)
    def test_no_raw_workbooks_or_reused_credentials(self):
        for k in ["GOOGLE_SHEET_ID","WM_JOBS_SHEET_ID","WM_CRM_SHEET_ID","WM_LEDGER_SHEET_ID","WM_DOCS_SHEET_ID"]:
            self.env["WM_TRACKING_SHEET_ID"]=self.env[k]
            with self.assertRaises(RuntimeError): self.env["_read_tracking_rows"]()
        self.env["WM_TRACKING_SHEET_ID"]="T"*40
        self.env["WM_TRACKING_GOOGLE_SERVICE_ACCOUNT_JSON"]=self.env["GOOGLE_SERVICE_ACCOUNT_JSON"]
        with self.assertRaises(RuntimeError): self.env["_read_tracking_rows"]()
        self.assertFalse(self.reads or self.creds)
    def test_only_bounded_exact_private_viewer_read(self):
        self.assertEqual(self.env["_read_tracking_rows"](),[list(HEADER)])
        self.assertEqual(self.creds,[["https://www.googleapis.com/auth/spreadsheets.readonly"]])
        url,params=self.reads[0]
        self.assertIn("/"+("T"*40)+"/values/",url)
        self.assertIn("WM_TRACKING_READ_MODEL",url)
        self.assertIn("A1%3AI1002",url)

    def test_bad_configuration_does_not_begin_lookup(self):
        for invalid in ("", "{", "[]", '{"client_email":""}'):
            self.env["WM_TRACKING_GOOGLE_SERVICE_ACCOUNT_JSON"]=invalid
            self.assertIsNone(self.env["_tracking_reader_info"]())
            with self.assertRaises(RuntimeError): self.env["_read_tracking_rows"]()
        self.assertFalse(self.creds or self.reads)
        node=next(x for x in self.tree.body if isinstance(x,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="tracking_service" for t in x.targets))
        self.assertIn("_tracking_reader_info() is not None",ast.unparse(node))

    def test_actual_dispatch_card_uses_disabled_state_and_generic_admin_alert(self):
        sent=[]; alerts=[]
        fn=next(x for x in self.tree.body if isinstance(x,ast.FunctionDef) and x.name=="_send_tracking_reply")
        svc=TrackingService(enabled=False)
        env=dict(tracking_service=svc,ADMIN_LINE_USER_ID="U"+"1"*32,LINE_ACCESS_TOKEN="synthetic",
                 make_line_message=make_line_message,
                 requests=SimpleNamespace(post=lambda *a,**kw: (sent.append(kw["json"]) or SimpleNamespace(raise_for_status=lambda:None))),
                 notify_admin_contact=lambda *a: alerts.append(a),LINE_OA_CHAT_URL="https://example.invalid")
        exec(compile(ast.Module(body=[fn],type_ignores=[]),"reply","exec"),env)
        src={"type":"user","userId":"U"+"0"*32}
        for message in ("ติดตามงาน","0890000001"):
            env["_send_tracking_reply"](src,svc.select(src,message),"synthetic","evt")
        out=json.dumps(sent,ensure_ascii=False)
        self.assertIn("ยังไม่เปิดค้นหาอัตโนมัติ",out)
        self.assertNotIn("0890000001",out)
        self.assertNotIn("รหัสให้แอดมินตรวจสอบ: T-",out)
        self.assertEqual(alerts,[("LINE Official Account","คำขอติดตามงานที่ต้องตรวจสอบ","evt",True,"https://example.invalid")])
