import ast
import pathlib
import unittest
import test_wm_tracking as test_support
from test_wm_tracking import PHONE
from wm_tracking import TrackingService, HANDOFF, FALLBACK_PROMPT

class DisabledTracker(unittest.TestCase):
    setUp = test_support.SignedWebhookTests.setUp
    post = test_support.SignedWebhookTests.post
    def test_fallback_initializer_has_no_provider_or_read_route(self):
        tree=ast.parse((pathlib.Path(__file__).parents[1]/"app.py").read_text())
        node=next(n for n in tree.body if isinstance(n,ast.Assign) and
                  any(isinstance(t,ast.Name) and t.id=="tracking_service" for t in n.targets))
        self.assertEqual(ast.unparse(node.value),"TrackingService(enabled=False)")
        names=[x.name for x in tree.body if isinstance(x,ast.FunctionDef)]
        self.assertNotIn("_read_tracking_rows",names)
    def test_actual_disabled_dispatch_no_read_no_relay(self):
        def must_not_read(): raise AssertionError("fallback must never query any provider")
        self.service=TrackingService(enabled=False,secret="x"*32,read_rows=must_not_read)
        self.env["tracking_service"]=self.service
        self.assertEqual(self.post("ติดตามงาน"),("OK",200))
        self.assertEqual(self.sent[-1],("r1",FALLBACK_PROMPT))
        self.assertEqual(self.post(PHONE,eventid="event2"),("OK",200))
        self.assertEqual(self.sent[-1],("r1",HANDOFF))
        self.assertFalse(self.relay or self.normal)
