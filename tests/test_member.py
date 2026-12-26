"""Account, balance and per-click spending limits with synthetic CLI replies only."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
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
        self.view = self.member.install(self.api.app, self.session, self.api.retrieval)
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
                 {"flag": "--ratio", "values": ["1:1", "16:9"], "defaultValue": "1:1"},
                 {"flag": "--resolution", "values": ["2K", "4K"], "defaultValue": "2K"}]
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
        self.assertEqual(status["models"][0]["resolutions"], ["2K", "4K"])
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

    def test_audio_gate_checks_previous_clip_and_rejects_silent_models(self):
        self.member.bind_current()
        gate = self.jobs.check_video_sound
        current = dict(kind="video", model="seedance_pro_fast", owner=self.owner, mode="first_last_frame",
                       size="720p", count=1, canvasKey="a")
        with self.assertRaises(self.cli.Problem) as stopped:
            gate(current)
        self.assertEqual(stopped.exception.error["code"], "audio_required")
        gate(dict(current, allowSilent=True))
        current["model"] = "sample_video"
        gate(current)
        with self.assertRaises(self.cli.Problem):
            gate(dict(current, count=2))
        job = dict(current, id=self.cli.uid(), status="queued", created=1)
        self.jobs.record(job)
        with self.assertRaises(self.cli.Problem) as pending:
            gate(current)
        self.assertEqual(pending.exception.error["code"], "audio_pending")
        gate(dict(current, canvasKey="other"))
        self.jobs.record(job, status="completed")
        for condition in ("quiet", "unknown", "missing", "track", "audible"):
            with self.subTest(condition=condition), patch.object(self.jobs.artifacts, "sound_check", return_value=condition):
                if condition == "audible":
                    gate(current)
                else:
                    with self.assertRaises(self.cli.Problem):
                        gate(current)

    def test_single_silent_override_cannot_authorize_a_second_video(self):
        canvas = self.session.canvas
        click = dict(self.image_intent(), kind="video", mode="t2v", model="seedance_pro_fast", seconds=5,
                     resolution="720p", ratio="16:9", allowSilent=True)
        job = dict(model=click["model"], kind="video", mode="t2v", size="720p", seconds=5,
                   media=[], count=1, ratio="16:9")
        canvas.register(click)
        first, second = dict(job), dict(job)
        self.assertEqual(canvas.consume(first, "云"), click["ceiling"])
        self.assertTrue(first["allowSilent"])
        self.assertIsNone(canvas.consume(second, "云"))
        self.assertNotIn("allowSilent", second)
        canvas.register(dict(click, count=2))
        canvas.consume(second, "云")
        self.assertNotIn("allowSilent", second)

    def test_ledger_only_uses_current_desktop(self):
        self.view.ledger = Mock()
        self.view.ledger.report.return_value = {"rows":[]}
        args = {"canvasId":"test", "force":True}
        self.assertEqual(self.client.post("/member/ledger", json=args).status_code, 403)
        self.view.ledger.report.assert_not_called()
        self.assertEqual(self.client.post("/member/ledger", json=args, headers=DESKTOP).json(), {"rows":[]})
        self.view.ledger.report.assert_called_once_with("test", True)

    def video_fixture(self):
        self.member.bind_current()
        job = {"id": self.cli.uid(), "owner": self.owner, "kind": "video", "model": "sample_video",
               "display_name": "示例视频", "status": "completed", "size": "480p", "seconds": 4, "count": 1,
               "project": "personal", "resources": ["movie"], "quoted": 8, "created": 1,
               "nodeKey": self.cli.digest(b"node"), "canvasKey": self.cli.digest(b"canvas")}
        self.jobs.record(job)
        self.view.find_video = Mock(return_value={"id": job["id"], "model": job["model"]})
        return job

    def get_video(self, **changes):
        body = {"canvasId": "canvas", "nodeId": "node", "assetId": "asset", "taskId": "task", **changes}
        result = self.client.post("/member/video", json=body, headers=DESKTOP)
        self.assertEqual(result.status_code, 200)
        return result.json()["video"]

    def test_video_reads_original_tier_and_caches_only_public_fields(self):
        job = self.video_fixture()
        resource = {"resourceId": "movie", "sourceProjectId": "personal", "type": "video", "status": "success",
                    "video": {"resolution": "480p", "width": 640, "height": 640, "durationSeconds": 4.064},
                    "source": "private"}
        with patch.object(self.member, "call", return_value=resource) as lookup:
            video = self.get_video()
            self.assertEqual(video, {"model":"sample_video", "name":"示例视频", "resolution":"480p", "seconds":4,
                                     "width":640, "height":640, "verified":True, "quoted":8, "requested":"480p"})
            self.assertEqual(self.get_video(), video)
            lookup.assert_called_once_with("resource","get","movie","--project-id","personal",
                                           profile="default",timeout=8)
        saved = self.jobs.read_job(job["id"])
        self.assertNotIn("private", str(saved["videoSpec"]))
        recent = self.view.read()["recent"][0]
        for field in ("verified", "resolution", "seconds", "width", "height", "requested"):
            self.assertEqual(recent[field], video[field])

    def test_video_tier_falls_back_to_request_without_verification(self):
        job = self.video_fixture()
        resource = {"resourceId":"movie", "sourceProjectId":"personal", "type":"video", "status":"success",
                    "video":{"resolution":"720p","width":1280,"height":720}}
        with patch.object(self.member,"call",side_effect=[
                self.cli.Problem("offline"), dict(resource, resourceId="fake"),
                dict(resource, sourceProjectId="other"), dict(resource, submitId="wrong"), resource]):
            for _ in range(4):
                video = self.get_video()
                self.assertFalse(video["verified"])
                self.assertEqual(video["resolution"], "480p")
                self.assertIsNone(video["width"])
                self.assertNotIn("videoSpec", self.jobs.read_job(job["id"]))
            video = self.get_video()
            self.assertEqual((video["resolution"],video["requested"],video["verified"]), ("720p","480p",True))

    def test_video_rejects_foreign_account_or_mismatched_source(self):
        job = self.video_fixture()
        self.assertIsNone(self.get_video(canvasId="other"))
        self.assertIsNone(self.get_video(nodeId="other"))
        for change in ({"kind":"image"}, {"status":"failed"}, {"owner":"other"}, {"model":"different"}):
            with self.subTest(change=change):
                self.jobs.record(dict(job, **change))
                self.assertIsNone(self.get_video())
        self.member.call.assert_not_called()
        self.view.find_video.return_value = None
        self.assertIsNone(self.get_video())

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

    def image_intent(self):
        status = self.client.get("/member/status", headers=DESKTOP).json()
        self.assertTrue(status["accountSession"])
        return {"accountSession": status["accountSession"], "nodeId": "a", "model": "sample",
                "kind": "image", "mode":"t2i", "prompt": "云", "resolution": "2K", "ratio": "1:1",
                "count": 1, "images": 0, "videos": 0, "audios": 0, "ceiling": 3}

    def register_click(self, **changes):
        intent = {**self.image_intent(), **changes}
        response = self.client.post("/member/intent", headers=DESKTOP, json=intent)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        return intent

    def simulate_generation(self, price):
        owner = self.member.bind_current()["owner"]
        self.jobs.save(self.cli.project_file(owner), {"id": "project", "owner": owner, "ready": True})
        self.enterContext(patch.object(self.jobs, "verify"))
        actions = []
        draft = {}
        self.draft = draft

        def upstream(*args, **kwargs):
            self.assertEqual(args[0], "node")
            action = args[1]
            actions.append(action)
            node = args[args.index("--node-id") + 1]
            subject = {"kind": "personal", "userId": self.account["userId"]}
            if action == "show":
                return {"projectId":"project", "nodes":[{"result":"FOUND","node":{
                    "nodeId":node,"projectId":"project", "type":draft["type"], "status":"empty",
                    "generation":draft["generation"],"resources":[]}}]}
            if action == "create":
                opts = dict(zip(args[3::2],args[4::2]))
                gen = dict(model=opts["--model"], mode=opts["--mode"], outputCount=opts["--count"],
                           ratio=opts["--ratio"], resolution=opts["--resolution"], references=[])
                if "--duration" in opts:
                    gen["durationSeconds"] = opts["--duration"]
                draft.update(type=args[2],generation=gen)
                return {"node": {"nodeId": node, "projectId": "project"}}
            if action == "quote":
                return {"totalMaxCredits": price, "items": [{"nodeId": node, "maxCredits": price}],
                        "consumptionSubject": subject}
            if action == "confirm":
                self.assertEqual(args[args.index("--credit-ceiling") + 1], price)
                return {"creditCeiling": price, "creditConfirmationToken": "synthetic-approval",
                        "consumptionSubject": subject}
            self.assertEqual(action, "run")
            submit_id = args[args.index("--submit-id") + 1]
            self.assertEqual(args[args.index("--credit-token") + 1], "synthetic-approval")
            self.assertEqual(self.jobs.read_job(submit_id)["status"], "unknown")
            return {"items": [{"nodeId": node, "submitId": submit_id, "state": "accepted"}]}

        self.enterContext(patch.object(self.jobs, "call", side_effect=upstream))
        return actions

    def submit_image(self, idem=None, **changes):
        headers = {"Authorization": "Bearer " + self.api.API_KEY}
        if idem:
            headers["Idempotency-Key"] = idem
        body = {"model": "sample", "prompt": "云", "quality": "2K", "size": "1:1", "n": 1, **changes}
        return self.client.post("/beeftv/v1/image/generations", json=body, headers=headers)

    def assert_over_budget(self, response, code="over_budget"):
        self.assertEqual(response.status_code, 403)
        error = response.json()["error"]
        self.assertEqual(error["code"], code)
        self.assertFalse({"id", "task_id", "taskId", "status_url"} & error.keys())

    def test_missing_selection_stops_before_creating_a_draft(self):
        actions = self.simulate_generation(3)
        self.assert_over_budget(self.submit_image(), "selection_mismatch")
        self.assertEqual(actions, [])

    def test_spec_changes_before_and_after_confirm_never_run(self):
        actions = self.simulate_generation(2)
        upstream = self.jobs.call.side_effect
        for phase in ("quote", "confirm"):
            for field, wrong in (("model","another"), ("ratio","16:9"), ("outputCount",2),
                                 ("mode","i2i"), ("resolution","4K")):
                with self.subTest(field=field, phase=phase):
                    def drift(*args, **kwargs):
                        result = upstream(*args, **kwargs)
                        if args[1] == phase:
                            self.draft["generation"][field] = wrong
                        return result

                    self.jobs.call.side_effect = drift
                    self.register_click()
                    self.assert_over_budget(self.submit_image(), "plan_mismatch")
                    self.assertNotIn("run", actions)

    def test_unselected_defaults_and_conflicting_fields_never_reach_dreamina(self):
        actions = self.simulate_generation(0)
        for bad in ({"quality":""}, {"model":""}, {"size":""}, {"resolution":"4K"},
                    {"count":4}, {"ratio":"16:9","aspect_ratio":"1:1"}):
            with self.subTest(bad=bad):
                self.register_click()
                self.assert_over_budget(self.submit_image(**bad), "selection_mismatch")
        self.assertEqual(actions,[])

    def test_unexpected_settings_blocked_even_when_free_or_under_session_budget(self):
        actions = self.simulate_generation(0)
        for budget in (None, 20):
            if budget:
                self.session.set_limit(budget)
            self.register_click(ceiling=0, mode="i2i")
            self.assert_over_budget(self.submit_image(), "selection_mismatch")
        self.assertEqual(actions,[])

    def test_draft_reference_order_and_identity_must_match(self):
        import specs
        expected = dict(model="example", mode="first_last_frame", outputCount=1, ratio="16:9",
                        durationSeconds=4, resolution="480p")
        job = dict(project="project",node="node",kind="video",uploads=["start","end"],media=["image","image"])
        refs = [{"kind":"resource", "type":"image", "id":r} for r in job["uploads"]]
        generation = dict(expected, references=refs, resolution="480P")
        node = dict(nodeId="node",projectId="project",type="video",generation=generation,status="empty",resources=[])
        read = Mock(return_value={"projectId":"project","nodes":[{"result":"FOUND","node":node}]})
        specs.check_draft(read,job,expected)
        for change in ({"references":refs[::-1]}, {"references":[]}, {"durationSeconds":5},
                       {"resolution":"720p"}, {"mode":"m2v"}):
            with patch.dict(generation,change), self.assertRaises(self.cli.Problem):
                specs.check_draft(read,job,expected)
        with patch.dict(node,status="running"), self.assertRaises(self.cli.Problem):
            specs.check_draft(read,job,expected)
        self.assertTrue(all(c.args[:2]==("node","show") for c in read.call_args_list))

    def test_first_and_last_frame_pixels_checked_locally_and_on_dreamina(self):
        from io import BytesIO
        from PIL import Image
        import specs
        def frame(width,height):
            data = BytesIO()
            Image.new("RGB",(width,height)).save(data,format="PNG")
            return self.cli.Reference(data.getvalue())

        wide, square = frame(854,480), frame(640,640)
        specs.validate_frames("first_last_frame","16:9",[wide,frame(1824,1024)])
        specs.validate_frames("m2v","16:9",[square])
        for values in ([square], [wide,square]):
            with self.assertRaises(self.cli.Problem) as failure:
                specs.validate_frames("first_last_frame","16:9",values)
            self.assertEqual(failure.exception.error["code"], "frame_ratio_mismatch")
        job = dict(project="project",mode="first_last_frame",ratio="16:9")
        read = Mock(return_value={"sourceProjectId":"project","resourceId":"ref","type":"image",
                                  "status":"success","image":{"width":640,"height":640}})
        with self.assertRaises(self.cli.Problem) as failure:
            specs.check_uploaded_frames(read,job,["ref"])
        self.assertEqual(failure.exception.error["code"], "frame_ratio_mismatch")
        self.assertEqual(read.call_args.args[:3],("resource","get","ref"))

    def test_video_changed_in_transit_stops_before_any_upload_or_quote(self):
        from test_jimeng import mode
        model = {"model":"sample_video", "type":"video", "modes":[mode("t2v"),mode("first_last_frame",1,1)]}
        for entry in model["modes"]:
            next(f for f in entry["flags"] if f["flag"]=="--resolution")["values"].append("480p")
        self.enterContext(patch.object(self.cli,"_catalog",{"sample_video": model}))
        self.enterContext(patch.object(self.cli,"_catalog_until",float("inf")))
        actions = self.simulate_generation(0)
        headers = {"Authorization":"Bearer "+self.api.API_KEY}
        body = dict(model="sample_video",ratio="16:9",resolution="480",duration=4,prompt="云")
        settings = dict(model="sample_video",kind="video",mode="t2v",ratio="16:9",
                        resolution="480p",seconds=4,ceiling=0)
        for change in ({"duration":5},{"resolution":"720p"},{"ratio":"1:1"},
                       {"resolution":""},{"duration":0},{"seconds":6},{"ratio":"auto"}):
            with self.subTest(change=change):
                self.register_click(**settings)
                response = self.client.post("/beeftv/v1/video/generations",json={**body,**change},headers=headers)
                self.assert_over_budget(response,"selection_mismatch")
        import base64
        from test_artifacts import PNG
        self.register_click(**{**settings,"mode":"first_last_frame","images":1})
        body.update(operation="image_to_video",images=["data:image/png;base64,"+base64.b64encode(PNG).decode()])
        with patch.object(self.cli.Reference,"upload") as upload:
            response = self.client.post("/beeftv/v1/video/generations",json=body,headers=headers)
            self.assert_over_budget(response,"frame_ratio_mismatch")
            upload.assert_not_called()
        self.assertEqual(actions,[])

    def test_click_covers_one_generation_and_replay_returns_the_same_job(self):
        actions = self.simulate_generation(2)
        intent = self.register_click()
        accepted = self.submit_image(idem="first")
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["status"], "pending")
        job_id = accepted.json()["id"]
        saved = self.jobs.read_job(job_id)
        self.assertEqual(saved["quoted"], 2)
        self.assertNotIn("synthetic-approval", json.dumps(saved))
        self.assertNotIn(intent["accountSession"], json.dumps(saved))
        self.assertEqual(self.submit_image(idem="first").json()["id"], job_id)
        self.assertEqual(actions, ["create", "quote", "show", "confirm", "show", "run"])
        self.assert_over_budget(self.submit_image(idem="next"), "selection_mismatch")
        self.assertEqual(actions.count("run"), 1)
        self.assertEqual(self.session.reserved, 0)

    def test_price_increase_above_displayed_ceiling_never_confirms(self):
        actions = self.simulate_generation(4)
        self.register_click()
        self.assert_over_budget(self.submit_image())
        self.assertEqual(actions, ["create", "quote"])

    def test_click_does_not_cover_another_prompt_or_output_configuration(self):
        actions = self.simulate_generation(3)
        for change in ({"prompt": "山"}, {"size": "16:9"}, {"quality": "4K"}, {"n": 2}):
            with self.subTest(change=change):
                self.register_click()
                self.assert_over_budget(self.submit_image(**change), "selection_mismatch")
        self.assertNotIn("confirm", actions)
        self.assertNotIn("run", actions)

    def test_only_the_desktop_may_register_a_click(self):
        intent = self.image_intent()
        for headers in ({}, {**DESKTOP, "Origin": "https://example.org"}, {"Origin": DESKTOP["Origin"]}):
            response = self.client.post("/member/intent", headers=headers, json=intent)
            self.assertEqual(response.status_code, 403)
        self.desktop.return_value = False
        self.assertEqual(self.client.post("/member/intent", headers=DESKTOP, json=intent).status_code, 403)
        actions = self.simulate_generation(3)
        self.assert_over_budget(self.submit_image(), "selection_mismatch")
        self.assertNotIn("run", actions)

    def test_switching_account_invalidates_a_click_and_its_session(self):
        old = self.register_click()
        self.account = space("sample-b", 9)
        self.pending_login({"status": "logged_in"})
        self.assertNotEqual(self.image_intent()["accountSession"], old["accountSession"])
        response = self.client.post("/member/intent", headers=DESKTOP, json=old)
        self.assertGreaterEqual(response.status_code, 400)
        actions = self.simulate_generation(3)
        self.assert_over_budget(self.submit_image(), "selection_mismatch")
        self.assertNotIn("run", actions)

    def test_zero_price_requires_matching_settings_and_keeps_zero_ceiling(self):
        actions = self.simulate_generation(0)
        self.assert_over_budget(self.submit_image(), "selection_mismatch")
        self.register_click(ceiling=0)
        self.assertEqual(self.submit_image().json()["status"], "pending")
        self.assertEqual(actions, ["create", "quote", "show", "confirm", "show", "run"])
        self.assertEqual(self.session.reserved, 0)

    def test_session_budget_reserves_the_quote_and_blocks_overspending(self):
        actions = self.simulate_generation(3)
        self.session.set_limit(5)
        first = self.submit_image().json()
        self.assertEqual(first["status"], "pending")
        self.assertEqual(self.submit_image().json()["id"], first["id"])
        self.assertEqual(self.session.reserved, 3)
        self.assert_over_budget(self.submit_image(prompt="山"))
        self.assertEqual(self.session.reserved, 3)
        self.assertEqual(actions.count("confirm"), 1)
        self.assertEqual(actions.count("run"), 1)

    def test_split_video_action_limits_expiry_and_mismatches(self):
        canvas = self.session.canvas
        click = self.image_intent()
        click.update(kind="video", mode="first_last_frame", model="sample_video", resolution="480p", ratio="16:9",
                     seconds=4, images=1, count=2, ceiling=16, canvasId="sample-canvas")
        job = {"model":"sample_video", "kind":"video", "mode":"first_last_frame", "size":"480P", "seconds":4, "count":1,
               "ratio":"16:9", "media":["image"]}
        canvas.register(click)
        for change in ({"size":"720p"}, {"seconds":5}, {"media":[]}, {"media":["audio"]}, {"mode":"m2v"}):
            self.assertIsNone(canvas.consume(dict(job, **change), "云"))
        first, second = dict(job), dict(job)
        self.assertEqual(canvas.consume(first, "云"), 8)
        self.assertEqual(canvas.consume(second, "云"), 8)
        self.assertEqual(first["action"], second["action"])
        self.assertEqual(first["canvasKey"], self.cli.digest(b"sample-canvas"))
        self.assertIsNone(canvas.consume(job, "云"))
        canvas.register(click)
        with patch.object(self.jobs.time, "monotonic", return_value=1e15):
            self.assertIsNone(canvas.consume(job, "云"))

    def test_accepted_timeout_restarts_recovers_and_delivers_same_job(self):
        import retrieval
        from test_artifacts import PNG
        actions = self.simulate_generation(3)
        original = self.jobs.call.side_effect

        def lost_reply(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[:2] == ("node", "run"):
                raise self.cli.Problem("lost reply", 502, "cli_interrupted")
            return result

        self.jobs.call.side_effect = lost_reply
        self.register_click()
        reply = self.submit_image().json()
        self.assertEqual(reply["status"], "pending")
        job_id = reply["id"]
        self.assertEqual(self.jobs.read_job(job_id)["status"], "unknown")
        self.register_click()
        self.assertEqual(self.submit_image().json()["id"], job_id)
        self.assertEqual(actions.count("run"), 1)
        # The restarted worker has no in-memory authorization or request data.
        restarted = retrieval.Retrieval()
        restarted.reconnect = Mock(return_value="bound")
        receipt = {"state":"succeeded", "resources":[{"resourceId":"image", "state":"succeeded",
                   "submitId":job_id, "sourceProjectId":"project"}]}

        def download(*args, **kwargs):
            self.assertEqual(args[:3], ("resource", "download", "image"))
            Path(args[args.index("--output") + 1]).write_bytes(PNG)
            return {"sizeBytes": len(PNG)}

        stop = threading.Event()
        with (patch.object(self.jobs, "call", side_effect=[
                  self.cli.Problem("offline", 502, "network_timeout"), receipt]) as status,
              patch.object(retrieval.artifacts, "call", side_effect=download) as files):
            restarted.scan(stop)
            self.assertEqual(self.jobs.read_job(job_id)["status"], "unknown")
            restarted.request(job_id)
            restarted.scan(stop)
            self.assertEqual([c.args[:3] for c in status.call_args_list], [("operation","status",job_id)]*2)
            ready = self.jobs.read_job(job_id)
            self.assertEqual((ready["status"],ready["saved"],ready["restored"]), ("completed",1,"bound"))
            self.assertEqual(restarted.reconnect.call_count,1)
            self.assertEqual(self.submit_image().json()["id"],job_id)
            url = self.api.beef_report(ready)["data"][0]["url"]
            self.assertEqual(self.client.get(url).content, PNG)
            self.assertEqual(self.jobs.read_job(job_id)["delivery"], [0])
            self.assertEqual(self.client.get(url).content, PNG)
            self.register_click(retry=True)
            self.assertEqual(self.submit_image().json()["id"],job_id)
            self.assertEqual(files.call_count,1)
            self.assertEqual(actions.count("run"),1)

    def test_partial_batch_preserves_only_successful_resources(self):
        import retrieval
        job = {"id":self.cli.uid(), "project":"project", "kind":"image", "count":2}
        self.jobs.update_results(job, "failed", [
            {"state":"succeeded","resourceId":"first"}, {"state":"failed","serviceCode":"20102"}])
        self.assertEqual(job["status"],"failed")
        ready = retrieval.outputs(job)
        self.assertEqual((ready["count"], ready["resources"]), (1,["first"]))
        self.assertEqual(job["count"],2)

    def test_original_video_is_cached_before_beeftv_gets_the_download_link(self):
        import retrieval
        from test_artifacts import VIDEO
        from test_jimeng import mode
        model = {"model":"sample_video", "type":"video", "modes":[mode("t2v")]}
        self.enterContext(patch.object(self.cli, "_catalog", {"sample_video":model}))
        self.enterContext(patch.object(self.cli, "_catalog_until", float("inf")))
        actions = self.simulate_generation(8)
        self.register_click(model="sample_video",kind="video",mode="t2v",ratio="16:9",seconds=4,
                            resolution="720P",ceiling=8)
        headers = {"Authorization":"Bearer " + self.api.API_KEY}
        route = "/beeftv/v1/video/generations"
        body = {"model":"sample_video","ratio":"16:9","resolution":"720","duration":4,"prompt":"云"}
        submitted = self.client.post(route,json=body,headers=headers).json()
        self.assertEqual(submitted["status"],"pending")
        task = submitted["id"]
        receipt = {"state":"succeeded","resources":[{"resourceId":"movie","state":"succeeded","submitId":task}]}
        worker = retrieval.Retrieval()
        stop = threading.Event()

        def download(*args, **kwargs):
            self.assertEqual(args[:3],("resource","download","movie"))
            Path(args[args.index("--output")+1]).write_bytes(VIDEO)
            return {"sizeBytes":len(VIDEO)}

        def status():
            return self.client.get(route+"/"+task,headers=headers).json()

        with (patch.object(self.jobs,"call",return_value=receipt) as poll,
              patch.object(self.api.retrieval.wake,"set"),
              patch.object(retrieval.artifacts,"call",side_effect=download) as fetch):
            self.assertEqual(status()["status"],"running")
            with patch.object(retrieval.artifacts,"fetch",side_effect=OSError("offline")):
                worker.scan(stop)
            self.assertTrue(self.jobs.read_job(task)["downloadPending"])
            self.assertEqual(status()["data"],[])
            worker.request(task)
            worker.scan(stop)
            self.assertFalse(self.jobs.read_job(task)["downloadPending"])
            response = status()
            self.assertEqual(response["status"],"succeeded")
            self.assertEqual(self.client.get(response["video_url"]).content,VIDEO)
            self.assertEqual(self.jobs.read_job(task)["delivery"],[0])
            self.assertEqual(poll.call_count,1)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(actions,["create","quote","show","confirm","show","run"])
