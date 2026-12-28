import json
import unittest
from flask import Flask
from wm_group_relay import register_wm_group_routes, _sig, _envelope, _post_apps_script, _valid_endpoint, _stage_bridge_probe, _PAIR

ENV = {"WM_JOBS_GROUP_LINE_SECRET": "synthetic-line-secret",
       "WM_JOBS_STAGE_URL": "https://script.google.com/macros/s/" + "a"*40 + "/exec",
       "WM_JOBS_STAGE_KEY": "a"*64,
       "WM_JOBS_LEGACY_URL": "https://script.google.com/macros/s/" + "b"*40 + "/exec",
       "WM_JOBS_LEGACY_KEY": "b"*64}

class TestRelay(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.stage_status = "STAGED"
        self.failure = False
        self.app = Flask(__name__)
        def bridge(url, key, kind, payload):
            self.calls.append((url,kind,payload))
            if self.failure:
                raise RuntimeError("synthetic")
            if kind == "wm-intake-v1":
                return {"service":"wm-private-intake-v1","status":self.stage_status}
            return {"service":"wm-legacy-v1","status":"OK"}
        register_wm_group_routes(self.app, dict(ENV), bridge=bridge)
        self.client = self.app.test_client()
    def post(self, events, valid=True):
        raw = json.dumps({"events":events}, ensure_ascii=False).encode()
        sig = _sig(ENV["WM_JOBS_GROUP_LINE_SECRET"], raw) if valid else "bad"
        return self.client.post("/wm-jobs-group/line", data=raw, content_type="application/json", headers={"X-Line-Signature":sig})
    def event(self, text, id="SYNTHETIC0001"):
        return {"type":"message","webhookEventId":id,"replyToken":"fake-reply",
                "source":{"type":"user","userId":"U"+"1"*32},"message":{"type":"text","text":text}}
    def test_unsigned(self):
        self.assertEqual(self.post([self.event("📌 งานเข้า WM DESIGN")],False).status_code,401)
        self.assertEqual(self.calls,[])
    def test_verify_empty(self):
        self.assertEqual(self.post([]).status_code,200)
        self.assertEqual(self.calls,[])
    def test_structured(self):
        self.assertEqual(self.post([self.event("📌 งานเข้า WM DESIGN\nTEST")]).status_code,200)
        self.assertEqual(self.calls[0][1],"wm-intake-v1")
        self.assertEqual(self.calls[0][2]["kind"],"stage")
        self.assertEqual(self.calls[1][2],{"kind":"status","status":"STAGED","eventId":"SYNTHETIC0001","replyToken":"fake-reply"})
        self.assertEqual(self.post([self.event("📌 งานเข้า WM DESIGN\nTEST")]).status_code,200)
        self.assertEqual(len(self.calls),2)
    def test_pair_only(self):
        self.stage_status="PAIRED"
        self.assertEqual(self.post([self.event("ผูกงานเข้า WM-TESTCODE12345678")]).status_code,200)
        self.assertEqual(self.calls[0][2]["kind"],"pair")
        self.assertNotIn("TESTCODE",json.dumps(self.calls[1][2]))
        self.assertRegex(self.calls[1][2]["scopeHash"], r"^[A-Za-z0-9_-]{43}$")
        self.assertEqual(self.calls[1][2]["scopeHash"], self.calls[1][2]["ownerHash"])
        self.assertNotIn("U" + "1"*32, json.dumps(self.calls[1][2]))
    def test_group_pair_hash(self):
        self.stage_status = "PAIRED"
        event = self.event("ผูกงานเข้า WM-TESTCODE12345678")
        event["source"]={"type":"group","groupId":"C"+"2"*32,"userId":"U"+"1"*32}
        self.assertEqual(self.post([event]).status_code,200)
        p=self.calls[1][2]
        self.assertNotEqual(p["scopeHash"],p["ownerHash"])
        self.assertNotIn("C"+"2"*32,json.dumps(p))
    def test_pair_with_bad_source_does_not_bind(self):
        self.stage_status = "PAIRED"
        event = self.event("ผูกงานเข้า WM-TESTCODE12345678")
        event["source"]={"type":"room","roomId":"R"+"2"*32,"userId":"U"+"1"*32}
        self.assertEqual(self.post([event]).status_code,200)
        self.assertEqual(len(self.calls),1)
    def test_legacy_passthrough(self):
        self.assertEqual(self.post([self.event("สรุป")]).status_code,200)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0][2]["kind"],"legacy")
    def test_denied_actor(self):
        self.stage_status="NOT_BOUND"
        self.assertEqual(self.post([self.event("📌 งานเข้า WM DESIGN\nTEST")]).status_code,200)
        self.assertEqual(self.calls[1][2]["status"],"NOT_BOUND")
    def test_busy_and_retry(self):
        self.stage_status="BUSY"
        self.assertEqual(self.post([self.event("📌 งานเข้า WM DESIGN\nTEST")]).status_code,503)
        self.stage_status="STAGED"
        self.assertEqual(self.post([self.event("📌 งานเข้า WM DESIGN\nTEST")]).status_code,200)
        self.assertEqual(len(self.calls),3)
    def test_invalid_event(self):
        self.assertEqual(self.post([{"type":"message"}]).status_code,400)
        self.assertEqual(self.calls,[])
    def test_endpoint_no_ssrf(self):
        self.assertTrue(_valid_endpoint(ENV["WM_JOBS_STAGE_URL"]))
        for u in ["http://script.google.com/macros/s/"+"a"*40+"/exec", "https://script.google.com.evil.test/macros/s/"+"a"*40+"/exec", ENV["WM_JOBS_STAGE_URL"]+"?other=1", "https://example.test/exec"]:
            self.assertFalse(_valid_endpoint(u))
    def test_distinct_bridge_keys_and_no_config(self):
        app=Flask("other")
        bad=dict(ENV);bad["WM_JOBS_LEGACY_KEY"]=bad["WM_JOBS_STAGE_KEY"]
        register_wm_group_routes(app,bad)
        self.assertEqual(app.test_client().post("/wm-jobs-group/line",data="{}").status_code,503)
    def test_envelope_matches_protocol(self):
        e=_envelope("wm-intake-v1",ENV["WM_JOBS_STAGE_KEY"],{"kind":"health"},clock=lambda:123)
        self.assertEqual(e["sig"],_sig(ENV["WM_JOBS_STAGE_KEY"],f"wm-intake-v1\n{e['ts']}\n{e['nonce']}\n{e['body']}".encode()))
    def test_rejects_external_redirect(self):
        class Response:
            status_code=302
            headers={"Location":"https://evil.test/macros/echo?code=abc"}
        class Fake:
            def post(self,*args,**kwargs): return Response()
            def get(self,*args,**kwargs): raise AssertionError("must not fetch")
        with self.assertRaises(ValueError):
            _post_apps_script(ENV["WM_JOBS_STAGE_URL"],ENV["WM_JOBS_STAGE_KEY"],"wm-intake-v1",{"kind":"health"},http=Fake())
    def test_startup_probe_has_no_real_data_or_valid_pair(self):
        calls=[]
        def mock(url,key,kind,payload):
            calls.append(payload)
            return {"service":"wm-private-intake-v1","status":"READY" if payload["kind"]=="health" else "DENIED"}
        self.assertEqual(_stage_bridge_probe(self.app, ENV, mock),("READY","DENIED"))
        self.assertEqual(calls[0],{"kind":"health"})
        self.assertFalse(_PAIR.fullmatch(calls[1]["event"]["message"]["text"]))
        self.assertEqual(calls[1]["event"]["source"]["userId"], "U"+"0"*32)
        self.assertNotIn("replyToken",calls[1]["event"])
if __name__ == "__main__": unittest.main()
