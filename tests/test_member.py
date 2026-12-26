"""Account, balance and confirmation boundaries with synthetic CLI replies only."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from fastapi.testclient import TestClient


MODULE_DIR = Path(__file__).resolve().parents[1] / "jimeng"
DESKTOP = {"Origin": "http://wails.localhost", "X-BeefTV-Member": "1"}


def space(user, balance):
    return {"kind": "personal", "userId": user, "isVip": True, "displayName": "示例会员",
            "credits": {"available": str(balance)}}


class MemberTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, BTV_BRIDGE_HOME=root,
                                     DREAMINA_CLI=str(Path(root) / "missing-cli.exe")))
        self.enterContext(patch.object(sys, "path", [str(MODULE_DIR), *sys.path]))
        self.enterContext(patch.dict(sys.modules))
        for name in ("dreamina", "api", "catalog", "jobs", "member", "bridge"):
            sys.modules.pop(name, None)
        self.cli = importlib.import_module("dreamina")
        self.jobs = importlib.import_module("jobs")
        self.api = importlib.import_module("api")
        self.member = importlib.import_module("member")
        self.session = self.api.session
        self.view = self.member.install(self.api.app, self.session)
        self.view.sync_models = Mock(return_value=False)
        self.owner = self.cli.digest(b"sample-a")
        self.account = space("sample-a", 72)
        self.lookup = self.enterContext(patch.object(self.cli, "call", side_effect=self.lookup_cli))
        self.enterContext(patch.object(self.member, "call", side_effect=AssertionError("Unexpected login")))
        self.enterContext(patch.object(self.jobs, "call", side_effect=AssertionError("Unexpected generation")))
        self.desktop = self.enterContext(patch.object(self.member, "desktop_client", return_value=True))
        self.client = self.enterContext(TestClient(self.api.app, base_url=self.api.BASE,
                                                   client=("127.0.0.1", 34567)))

    def lookup_cli(self, *args, profile=None):
        if args == ("space", "current"):
            return self.account
        if args == ("model", "ls", "--type", "video"):
            return {"items": []}
        self.assertEqual(args, ("model", "ls", "--type", "image"))
        flags = [{"flag": "--prompt"}, {"flag": "--count", "min": 1, "max": 4},
                 {"flag": "--ratio", "values": ["1:1"], "defaultValue": "1:1"},
                 {"flag": "--resolution", "values": ["2K"], "defaultValue": "2K"}]
        mode = {"name": "t2i", "flags": flags, "references": {"min": 0, "max": 0, "types": []}}
        return {"items": [{"model": "sample", "type": "image", "displayName": "图片示例", "modes": [mode]}]}

    def test_status_pins_owner_and_refresh_rejects_a_different_account(self):
        reply = self.client.get("/member/status", headers=DESKTOP)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], "no-store")
        self.assertEqual(reply.headers["access-control-allow-origin"], DESKTOP["Origin"])
        status = reply.json()
        self.assertEqual((status["state"], status["credits"], status["vip"]), ("ready", 72, True))
        self.assertEqual(status["models"][0]["id"], "sample")
        self.assertNotIn("sample-a", reply.text)
        self.assertNotIn(self.owner, reply.text)
        pinned = {"profile": "default", "owner": self.owner}
        self.assertEqual(self.cli.binding(), pinned)
        self.account = space("sample-a", 59)
        self.assertEqual(self.client.get("/member/status?refresh=true", headers=DESKTOP).json()["credits"], 59)
        self.account = space("sample-b", 9)
        mismatch = self.client.post("/member/sync", headers=DESKTOP).json()
        self.assertEqual(mismatch["state"], "mismatch")
        self.assertNotIn("credits", mismatch)
        self.assertEqual(self.cli.binding(), pinned)
        self.view.sync_models.assert_not_called()

    def test_member_routes_require_desktop_origin_header_and_process(self):
        for headers in ({}, {**DESKTOP, "Origin": "https://example.org"}, {"Origin": DESKTOP["Origin"]}):
            self.assertEqual(self.client.get("/member/status", headers=headers).status_code, 403)
        self.desktop.return_value = False
        for path, method in self.member.ROUTES.items():
            result = self.client.request(method, path, headers=DESKTOP)
            self.assertEqual(result.status_code, 403)
            self.assertNotIn("credits", result.text)
        self.lookup.assert_not_called()
        self.assertFalse(self.session.switching)

    def pending_login(self, outcome):
        # Run the background target ourselves after the view and session locks release.
        with patch.object(self.member, "threading") as threads:
            self.assertEqual(self.view.login()["state"], "pending")
            self.assertEqual(self.view.read(), {"state": "pending"})
            self.assertEqual(self.view.login()["state"], "pending")
            threads.Thread.assert_called_once()
            target = threads.Thread.call_args.kwargs["target"]
        challenge = {"status": "authorization_required", "challenge": {"deviceCode": "synthetic"}}
        with patch.object(self.member, "call", side_effect=[challenge, outcome]) as auth:
            target()
        profile = auth.call_args_list[0].kwargs["profile"]
        self.assertNotEqual(profile, "default")
        self.assertEqual(auth.call_args_list, [call("auth", "login", profile=profile),
                         call("auth", "wait", "--device-code", "synthetic", "--timeout", "5m",
                              timeout=310, profile=profile)])
        self.assertFalse(self.session.switching)
        return profile

    def test_successful_switch_pins_new_profile_and_resets_previous_budget(self):
        self.member.bind_current()
        self.session.set_limit(20)
        self.session.reserved = 7
        self.account = space("sample-b", 9)
        profile = self.pending_login({"status": "logged_in"})
        owner = self.cli.digest(b"sample-b")
        self.assertEqual(self.cli.binding(), {"profile": profile, "owner": owner})
        self.lookup.assert_any_call("space", "current", profile=profile)
        self.assertEqual(self.session.owner, owner)
        self.assertTrue(self.session.ask_each)
        self.assertEqual((self.session.limit, self.session.reserved), (0, 0))
        self.assertEqual(self.view.read()["credits"], 9)
        self.view.sync_models.assert_called_once()

    def test_failed_authorization_keeps_original_profile(self):
        self.member.bind_current()
        pinned = self.cli.binding()
        self.pending_login(self.cli.Problem("private authorization details"))
        self.assertEqual(self.cli.binding(), pinned)
        status = self.view.read()
        self.assertEqual(status["credits"], 72)
        self.assertNotIn("private", status["message"])
        self.view.sync_models.assert_not_called()

    def test_recent_tasks_filter_owner_and_mask_private_fields(self):
        self.member.bind_current()
        legacy = {"id": "private-project", "owner": self.owner}
        self.jobs.save(self.cli.DATA / "canvas.json", legacy)
        for i, fields in enumerate([{"owner": self.owner}, {"owner": "other"}, {}, {"project": "elsewhere"}]):
            job = {"id": self.cli.uid(), "model": "sample", "project": legacy["id"], "created": i,
                   "status": "failed", "quoted": 3, "prompt": "private prompt",
                   "error": {"serviceCode": 20102, "message": "private raw upstream response"}, **fields}
            self.jobs.record(job)
        rows = self.view.read()["recent"]
        self.assertEqual([row["created"] for row in rows], [2, 0])
        self.assertEqual(rows[0]["model"], "sample")
        self.assertIn("20102", rows[0]["reason"])
        self.assertNotIn("private", json.dumps(rows))
        self.assertNotIn(self.owner, json.dumps(rows))
        with self.assertRaises(self.cli.Problem):
            self.jobs.read_job(job["id"])

    def test_declined_quote_returns_403_without_accepted_job_or_credit_confirmation(self):
        self.member.bind_current()
        self.jobs.save(self.cli.project_file(self.owner), {"id": "project", "owner": self.owner, "ready": True})

        def draft(*args):
            node = args[args.index("--node-id") + 1]
            if args[:3] == ("node", "create", "image"):
                return {"node": {"nodeId": node, "projectId": "project"}}
            self.assertEqual(args[:2], ("node", "quote"))
            return {"totalMaxCredits": 3, "items": [{"nodeId": node, "maxCredits": 3}],
                    "consumptionSubject": {"kind": "personal", "userId": "sample-a"}}

        with (patch.object(self.jobs, "verify"), patch.object(self.jobs, "call", side_effect=draft) as cli,
              patch.object(self.jobs, "confirm_one", return_value=False) as question):
            response = self.client.post("/beeftv/v1/images/generations", json={"model": "sample", "prompt": "云"},
                                        headers={"Authorization": "Bearer " + self.api.API_KEY})
        self.assertEqual(response.status_code, 403)
        error = response.json()["error"]
        self.assertEqual(error["code"], "request_cancelled")
        self.assertFalse({"id", "task_id", "taskId", "status_url"} & error.keys())
        self.assertEqual([c.args[:2] for c in cli.call_args_list], [("node", "create"), ("node", "quote")])
        question.assert_called_once()
        text = self.jobs.confirmation_text(*question.call_args.args)
        self.assertIn("72 积分", text)
        self.assertIn("69 积分", text)
        self.assertEqual(self.session.reserved, 0)
        self.assertEqual(self.view.read()["recent"][0]["status"], "blocked")
