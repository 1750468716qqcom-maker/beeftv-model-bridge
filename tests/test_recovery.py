"""No real workspace, network, user login, or generation in these tests."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from integration import recovery


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.media = Path(temp.name) / "sample.mp4"
        self.media.write_bytes(b"fixture")
        self.job = dict(id=str(uuid4()), kind="video", model="sample", status="completed", count=1,
                        nodeKey=sha256(b"node").hexdigest(), canvasKey=sha256(b"canvas").hexdigest())
        self.task = dict(id="task", clientOperationId="action", providerRequestId=self.job["id"],
                         type="canvas_video", model="jimeng-local::sample", status="failed",
                         projectId="canvas", clientContext={"nodeId": "node"}, resultState="FAILED_RETRYABLE",
                         outcome=dict(phase="retrievable", reason="provider_result_pending"))
        self.meta = dict(taskId="task", model=self.task["model"], taskClientOperationId="action",
                         taskStatus="failed", status="error")
        self.wait = dict(taskIds=["task"], canvasId="canvas", nodeId="node", bound=False)
        self.revision = 1
        self.listing = [self.task]
        self.writes = []
        stub = patch.object(recovery, "_invoke", side_effect=self.invoke)
        stub.start()
        self.addCleanup(stub.stop)

    def invoke(self, cli, env, *args, params, operation=None):
        name = args[-1]
        if operation:
            self.writes.append((name, params, operation))
            if args[:2] == ("business", "upload"):
                return {"resource": {"id": "cached", "kind": "video"}}
            self.assertIn(name, ("business_post_tasks_id_recover", "canvas.task.bind", "canvas.node.bind_asset"))
            return {}
        if name == "business_get_tasks":
            return deepcopy(self.listing)
        if name == "business_get_tasks_id":
            return deepcopy(self.task)
        if name == "canvas.nodes.get":
            node = dict(id="node", type=self.job["kind"], metadata=deepcopy(self.meta))
            return dict(revision=self.revision, canvasId="canvas", nodes=[node])
        if name == "task.wait":
            return self.wait
        self.fail("Unexpected workspace command")

    def recover(self, manual=False):
        return recovery.recover("cli", {}, self.job, [self.media], manual=manual)

    def video_target(self):
        self.task.update(status="succeeded", resultState="READY", outputs=[
            dict(mediaType="video", targetBinding={"nodeId":"node"}, materializedAssetId="asset")])
        self.meta.update(status="success", taskStatus="succeeded", model="jimeng-local::next", assetId="asset",
                         vquality="720p")
        return {"taskId":"task", "nodeId":"node", "canvasId":"canvas", "assetId":"asset"}

    def test_find_video_matches_original_even_when_composer_changed_model(self):
        target = self.video_target()
        with patch.object(recovery, "_invoke", side_effect=self.invoke) as invoke:
            result = recovery.find_video("cli", {}, target)
            self.assertEqual(result, {"id":self.job["id"], "model":"sample"})
            self.assertEqual(invoke.call_args_list[0].kwargs["params"],
                             {"query":{"projectId":"canvas", "ids":"task"}})
            self.assertEqual(invoke.call_count, 2)
        self.assertFalse(self.writes)

    def test_find_video_requires_exact_successful_task_and_asset(self):
        target = self.video_target()
        for change in ({"nodeId":"other"}, {"assetId":"other"}, {"taskId":"other"}, {"canvasId":"other"},
                       {"taskId":"task,extra"}, {"taskId":""}):
            self.assertIsNone(recovery.find_video("cli", {}, dict(target, **change)))
        for change in ({"providerRequestId":"wrong"}, {"model":"other::sample"}, {"status":"failed"},
                       {"resultState":"FAILED_RETRYABLE"}, {"type":"canvas_image"}, {"clientContext":{}}):
            with patch.dict(self.task, change):
                self.assertIsNone(recovery.find_video("cli", {}, target))
        for change in ({"mediaType":"image"}, {"targetBinding":{"nodeId":"other"}}, {"materializedAssetId":"old"}):
            with patch.dict(self.task["outputs"][0], change):
                self.assertIsNone(recovery.find_video("cli", {}, target))
        with patch.dict(self.meta, {"assetId":"replaced"}):
            self.assertIsNone(recovery.find_video("cli", {}, target))
        self.listing = [self.task, self.task]
        self.assertIsNone(recovery.find_video("cli", {}, target))
        self.assertFalse(self.writes)

    def test_already_bound_or_running_is_read_only(self):
        self.wait["bound"] = True
        self.assertEqual(self.recover(manual=True), "bound")
        self.wait["bound"] = False
        self.task["status"] = "running"
        self.assertEqual(self.recover(), "running")
        self.assertFalse(self.writes)

    def test_missing_ambiguous_or_replaced_identity_is_read_only(self):
        self.listing = []
        self.assertEqual(self.recover(), "saved")
        self.listing = [self.task, self.task]
        self.assertEqual(self.recover(), "detached")
        self.listing = [deepcopy(self.task)]
        for field in ("taskId", "model", "taskClientOperationId"):
            with patch.dict(self.meta, {field: "another"}):
                self.assertEqual(self.recover(manual=True), "detached")
        for field in ("nodeKey", "canvasKey"):
            with patch.dict(self.job, {field: "another"}):
                self.assertEqual(self.recover(), "detached")
        self.task["providerRequestId"] = str(uuid4())
        self.assertEqual(self.recover(), "detached")
        self.assertFalse(self.writes)

    def test_next_model_keeps_previous_bound_asset_read_only(self):
        self.task.update(status="succeeded", resultState="READY", outputs=[
            dict(materializedAssetId="old-video", targetBinding={"nodeId":"node"})])
        self.meta.update(model="jimeng-local::next", status="success", assetId="old-video")
        self.wait["bound"] = True
        self.assertEqual(self.recover(manual=True), "bound")
        self.meta["assetId"] = "later-video"
        self.assertEqual(self.recover(manual=True), "detached")
        self.assertFalse(self.writes)

    def test_retryable_download_only_uses_original_task_and_stable_key(self):
        self.wait.update(pending=True, timedOut=True)
        self.assertEqual(self.recover(), "requested")
        self.job["restored"] = "requested"
        self.assertEqual(self.recover(), "saved")
        self.assertEqual(self.recover(manual=True), "requested")
        self.assertEqual(self.writes[0], self.writes[1])
        self.assertEqual(self.writes[0][:2], ("business_post_tasks_id_recover", {"path": {"id": "task"}}))
        del self.job["restored"]
        self.task.update(status="succeeded", outcome={"phase": "retrievable", "reason": "delivery_pending"})
        self.assertEqual(self.recover(), "requested")

    def test_retrievable_image_with_existing_media_stays_untouched(self):
        self.job["kind"] = "image"
        self.task["type"] = "canvas_image"
        self.task["outcome"]["reason"] = "image_recovery_pending"
        with patch.dict(self.meta, {"assetId": "previous"}):
            self.assertEqual(self.recover(manual=True), "detached")
        self.assertFalse(self.writes)
        self.assertEqual(self.recover(), "requested")
        self.assertEqual(self.writes[0][0], "business_post_tasks_id_recover")

    def test_ready_result_uses_verified_original_output(self):
        self.task.update(status="succeeded", resultState="READY", outputs=[
            dict(mediaType="video", outputIndex=0, targetBinding={"nodeId": "node"}, materializedAssetId="result")])
        self.assertEqual(self.recover(), "bound")
        self.assertEqual(self.writes[0][0], "canvas.task.bind")
        self.task["outputs"][0]["targetBinding"]["nodeId"] = "elsewhere"
        self.assertEqual(self.recover(), "detached")
        self.assertEqual(len(self.writes), 1)

    def test_unsafe_or_unknown_outcomes_never_trigger_a_write(self):
        for reason in ("task_failed", "input_rejected", "not_charged", "no_result", "evidence_unavailable"):
            self.task["outcome"]["reason"] = reason
            self.assertEqual(self.recover(manual=True), "saved")
        self.media.unlink()
        self.assertEqual(self.recover(manual=True), "failed")
        self.assertFalse(self.writes)

    def test_manual_cache_fallback_refuses_new_media_and_revision_changes(self):
        self.task.update(resultState="FAILED_PERMANENT", outcome={"phase": "failed", "reason": "result_unrecoverable"})
        self.assertEqual(self.recover(), "saved")
        with patch.dict(self.meta, {"storageKey": "existing"}):
            self.assertEqual(self.recover(manual=True), "detached")
        self.assertFalse(self.writes)
        with patch.object(recovery, "_node", side_effect=[(1, self.meta), (2, self.meta)]):
            self.assertEqual(self.recover(manual=True), "detached")
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.recover(manual=True), "bound")
        self.assertEqual(self.writes[-1][:2], ("canvas.node.bind_asset", {
            "canvasId": "canvas", "nodeId": "node", "expectedRevision": 1, "resourceId": "cached"}))
