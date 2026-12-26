"""Verify the local cost report without provider accounts."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integration import ledger
from integration.assistant import install_assistant


class LedgerTests(unittest.TestCase):
    def test_receipts_deduplicate_and_estimates_do_not_replace_real_costs(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        task = dict(id="a", providerRequestId="request", type="canvas_image", model="apijd-image::model",
                    status="succeeded", outputs=[{"outputIndex":0}, {"outputIndex":1}])
        receipt = dict(key="payment", model="model", qty=2, refs={"request"}, amount=0.2, time=10)
        service = ledger.CanvasLedger("unused", {}, root, lambda: {})
        with (patch.object(ledger, "task_list", return_value=([task,dict(task,id="b")],False)),
              patch.object(ledger, "token_logs", side_effect=[([receipt],True),([],False)])):
            for force in (False, True):
                rows = service.report("canvas", force)["rows"]
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]["qty"],rows[0]["amount"],rows[0]["source"]), (2,0.2,"receipt"))
        with self.assertRaises(ValueError):
            service.report("../bad")

    def test_ambiguous_time_and_conflicting_fees(self):
        task = {"failureDiagnostics":{"requests":[dict(method="POST", httpStatus=200,
                startedAt="1970-01-01T00:00:10+00:00",durationMs=500)]}}
        row = dict(model="m",kind="image",qty=1,status="succeeded")
        one = dict(key="a",model="m",qty=1,time=10,amount=0.1,refs=set())
        two = dict(one,key="b",time=11,amount=0.2)
        used = set()
        ledger.reconcile_api(row,task,[one,two],used)
        self.assertNotIn("amount",row)
        ledger.reconcile_api(row,task,[one],used)
        self.assertEqual(row["source"],"correlated")
        self.assertEqual(used,{"a"})
        other = dict(model="m",kind="image",qty=1,status="succeeded")
        ledger.reconcile_api(other,task,[one],used)
        self.assertNotIn("amount",other)

    def test_assistant_preserves_user_text_and_existing_commands(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "assistant"
        (folder / "prompts").mkdir(parents=True)
        custom = folder / "prompts/replan.md"
        custom.write_bytes(b"existing")
        instructions = folder / "AGENTS.md"
        instructions.write_bytes(b"personal")
        self.assertFalse(install_assistant(root))
        first = instructions.read_bytes()
        self.assertTrue(first.startswith(b"personal"))
        self.assertFalse(install_assistant(root))
        self.assertEqual(first,instructions.read_bytes())
        self.assertEqual(custom.read_bytes(),b"existing")
