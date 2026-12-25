"""Run the real pre-existing reply pipeline with no external network calls."""
import ast
import pathlib
import re
import unittest
from types import SimpleNamespace

class ExistingAdminReviewTests(unittest.TestCase):
    def test_financial_message_still_requires_admin_before_intake_or_gemini(self):
        self.outbox=[]
        self.review=[]
        self.logged=[]
        class Lock:
            def __enter__(inner): return inner
            def __exit__(inner,*a): pass
        class Thread:
            def __init__(inner,target,args,daemon): inner.target,inner.args=target,args
            def start(inner): inner.target(*inner.args)
        def post(_url,**kw):
            self.outbox.append(kw["json"]["messages"][0]["text"])
            return SimpleNamespace(raise_for_status=lambda:None)
        def forbidden(*a,**kw): raise AssertionError("payment must not enter intake/Gemini")
        self.env=dict(
            re=re,state_lock=Lock(),
            pending_messages={"Utest":[{"text":"จ่ายครบแล้วหรือยัง","img":None}]},
            latest_reply_tokens={"Utest":"synthetic-reply"},
            timers={},handle_promo_subscription_command=lambda *a:None,
            _estimate_price_reply=lambda *a:None,_remember_admin_review=lambda u:self.review.append(u),
            is_intake_request=forbidden,handle_intake=forbidden,ask_wm_design_multimodal=forbidden,
            LINE_ACCESS_TOKEN="synthetic-token-not-real",
            requests=SimpleNamespace(post=post, RequestException=RuntimeError),
            threading=SimpleNamespace(Thread=Thread),_log_event_async=lambda *a:self.logged.append(a)
        )
        tree=ast.parse((pathlib.Path(__file__).parents[1]/"app.py").read_text())
        wanted=[]
        for node in tree.body:
            if isinstance(node,ast.Assign) and any(isinstance(x,ast.Name) and x.id in
                {"ADMIN_REVIEW_REPLY","_PAYMENT_OR_RECORD"} for x in node.targets):
                wanted.append(node)
            if isinstance(node,ast.FunctionDef) and node.name=="process_and_send_reply":
                wanted.append(node)
        exec(compile(ast.Module(body=wanted,type_ignores=[]),"actual-existing-pipeline","exec"),self.env)
        self.env["process_and_send_reply"]("Utest")
        self.assertEqual(self.outbox,[self.env["ADMIN_REVIEW_REPLY"]])
        self.assertEqual(self.review,["Utest"])
        self.assertEqual(len(self.logged),1)
