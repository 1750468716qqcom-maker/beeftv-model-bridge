"""Offline BeefTV installation checks against a disposable in-memory desktop."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from integration import beeftv


def channel(group):
    model = group + "-model"
    return {
        "id": group, "name": group, "apiFormat": "openai", "enabled": True,
        "baseUrl": f"http://127.0.0.1:17892/{group}/v1", "models": [model],
        "modelProfiles": [{"model": model, "displayName": group, "capability": "image"}],
    }


class InstallTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.package = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.package / "package.json").write_text("{}", encoding="utf8")
        (self.package / "client.js").write_text("export function activate() {}", encoding="utf8")
        self.protocol = {"id": "test-protocol", "name": "测试协议",
                         "contributes": {"providers": [{"id": "test-image"}]}}
        self.saved = {}
        self.channels = {}
        self.plugins = {}
        self.writes = []
        self.protocol_valid = True
        self.available = True

    async def call(self, operation, **args):
        if operation == "workspace_channel_list":
            return {"channels": deepcopy(list(self.channels.values())), "revision": len(self.writes)}
        if operation == "plugin_catalog":
            return {"plugins": deepcopy(list(self.plugins.values()))}
        if operation == "plugin_protocol_validate":
            spec = json.loads(args["manifest"])
            return {"valid": self.protocol_valid, "interfaces": spec["contributes"]["providers"]}
        if operation == "workspace_channel_probe":
            group = args["baseUrl"].split("/")[-2]
            return {"models": [{"id": group + "-model"}]}
        if operation == "model_catalog":
            return {"channels": [
                {"id": group, "models": [{"id": model, "available": self.available} for model in row["models"]]}
                for group, row in self.channels.items() if row["enabled"]
            ]}
        self.assertTrue(args.pop("operationId"))
        self.writes.append(operation)
        if operation == "workspace_channel_upsert":
            group = args["id"]
            previous = self.channels.get(group, {})
            args["hasApiKey"] = bool(args.pop("apiKey", None) or previous.get("hasApiKey"))
            self.channels[group] = deepcopy(args)
        elif operation in ("plugin_install", "plugin_protocol_install"):
            key = beeftv.PACKAGE if operation == "plugin_install" else json.loads(args["manifest"])["id"]
            self.plugins[key] = {"id": key, "enabled": True}
        else:
            self.fail("Unexpected operation " + operation)
        return {}

    async def install(self, *groups, prefix="sample-"):
        state = deepcopy(self.saved)

        def persist():
            self.saved = deepcopy(state)

        await beeftv.install(self.call, [channel(group) for group in groups],
                             {group: prefix + group for group in groups}, [self.protocol],
                             self.package, state, persist)
        persist()

    async def test_second_run_verifies_models_without_rewriting(self):
        await self.install("image")
        self.assertEqual(set(self.plugins), {beeftv.PACKAGE, self.protocol["id"]})
        self.assertTrue(self.channels["image"]["hasApiKey"])
        self.writes.clear()
        await self.install("image")
        self.assertEqual(self.writes, [])
        self.available = False
        with self.assertRaises(beeftv.SetupError):
            await self.install("image")

    async def test_existing_user_channel_is_protected_even_with_same_url(self):
        self.channels["image"] = channel("image")
        with self.assertRaises(beeftv.SetupError):
            await self.install("image")
        self.assertEqual(self.writes, [])

    async def test_changed_local_authorization_updates_channel_once(self):
        await self.install("image")
        self.writes.clear()
        await self.install("image", prefix="rotated-")
        await self.install("image", prefix="rotated-")
        self.assertEqual(self.writes, ["workspace_channel_upsert"])
        self.assertNotIn("rotated-image", json.dumps(self.saved))

    async def test_ignored_channel_write_fails_readback(self):
        desktop = self.call

        async def ignore_upsert(operation, **args):
            if operation == "workspace_channel_upsert":
                return {}
            return await desktop(operation, **args)

        self.call = ignore_upsert
        with self.assertRaises(beeftv.SetupError):
            await self.install("image")

    async def test_only_withdrawn_owned_groups_are_disabled(self):
        self.channels["personal"] = channel("personal")
        await self.install("image", "product", "upscale")
        self.channels["upscale"]["baseUrl"] = "https://example.org/v1"
        await self.install("image")
        self.assertFalse(self.channels["product"]["enabled"])
        self.assertTrue(self.channels["upscale"]["enabled"])
        self.assertTrue(self.channels["image"]["enabled"])
        self.assertEqual(self.channels["personal"], channel("personal"))

    async def test_protocol_failure_stops_before_any_write(self):
        self.protocol_valid = False
        with self.assertRaises(beeftv.SetupError):
            await self.install("image")
        self.assertEqual(self.writes, [])
