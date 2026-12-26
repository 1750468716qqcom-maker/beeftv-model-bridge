"""Exercise catalog sync and local request translation with synthetic HTTP responses."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient


MODULE_DIR = Path(__file__).resolve().parents[1] / "apijd"
IMAGE = "seedream-5.5-高速"
VIDEO = "Vidu-Q4-线路八"
VOICE = "gemini-3.8-flash-tts"
MODELS = {"image": IMAGE, "video": VIDEO, "audio": VOICE}
CHANNELS = {"image": "product", "video": "seconds", "audio": "voice"}
EXPRESSIONS = {
    "image": 'tier("image",fixed(0.05))*image_count',
    "video": 'tier("720p",u("seconds")*0.1)+tier("1080p",u("seconds")*0.2)',
    "audio": 'tier("base",u("character_blocks")*0.3)',
}


class ApiJDTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.object(sys, "path", [str(MODULE_DIR), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        cls.sync = importlib.import_module("sync")
        cls.station = importlib.import_module("station")

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, BTV_BRIDGE_HOME=str(self.folder)))
        self.keys = {kind: "synthetic-" + kind for kind in MODELS}
        self.tokens = {group: "local-" + group for group in CHANNELS.values()}
        transport = httpx.MockTransport(self.lookup)
        self.enterContext(patch.object(self.sync, "httpx", wraps=httpx))
        self.sync.httpx.Client.side_effect = lambda **kwargs: httpx.Client(transport=transport, **kwargs)

    def lookup(self, request):
        url = str(request.url)
        self.assertEqual(request.method, "GET")
        if url.endswith("/v1/models"):
            kind = next(k for k, v in self.keys.items() if request.headers["Authorization"] == "Bearer " + v)
            host = "ima" if kind == "image" else "ai"
            self.assertEqual(url, f"https://{host}.njdcn.com/v1/models")
            return httpx.Response(200, json={"data": [{"id": MODELS[kind]}, {"id": "unrecognized"}]})
        self.assertNotIn("Authorization", request.headers)
        if url == "https://ai.njdcn.com/api/model-catalog":
            return httpx.Response(200, json={"models": []})
        self.assertEqual(url, "https://ai.njdcn.com/api/pricing")
        groups = self.sync.config.GROUPS
        rows = [{"model_name": model, "enable_groups": [groups[kind]], "billing_mode": "tiered_expr",
                 "description": "500字符/次", "billing_expr": EXPRESSIONS[kind]}
                for kind, model in MODELS.items()]
        return httpx.Response(200, json={"data": rows, "group_ratio": dict.fromkeys(groups.values(), 2)})

    def test_single_key_limits_models_and_local_cache(self):
        for kind, model in MODELS.items():
            with self.subTest(kind=kind):
                info = self.sync.sync({kind: self.keys[kind]}, self.tokens)
                self.assertEqual(info["skipped"], ["unrecognized"])
                self.assertEqual(list(info["rates"]), [model])
                self.assertEqual(list(self.station.read_catalog()), [CHANNELS[kind]])
                providers = info["manifest"]["contributes"]["providers"]
                self.assertEqual([p["parameters"][0]["values"] for p in providers], [[model]])
                for path in self.folder.rglob("*.json"):
                    self.assertNotIn(self.keys[kind], path.read_text(encoding="utf8"))
                    self.assertNotIn(self.tokens[CHANNELS[kind]], path.read_text(encoding="utf8"))

    def client(self, handler):
        accounts = {"keys": self.keys, "tokens": self.tokens}
        app = self.station.create_app(accounts, self.station.read_catalog(), httpx.MockTransport(handler))
        return self.enterContext(TestClient(app, base_url="http://127.0.0.1:17892"))

    def test_group_boundaries_and_resolution_prices(self):
        info = self.sync.sync(self.keys, self.tokens)
        self.assertEqual(set(info["rates"]), set(MODELS.values()))
        tiers = info["rates"][VIDEO]["tiers"]
        self.assertEqual({t["resolution"]: t["price"] for t in tiers}, {"720p": 0.2, "1080p": 0.4})
        self.assertEqual(info["rates"][VOICE]["block"], 500)
        client = self.client(lambda request: self.fail("Unexpected upstream call"))
        client.headers["Authorization"] = "Bearer " + self.tokens["product"]
        self.assertEqual(client.get("/seconds/v1/models").status_code, 401)
        self.assertEqual(client.get("/music/v1/models").status_code, 404)
        self.assertEqual([m["id"] for m in client.get("/product/v1/models").json()["data"]], [IMAGE])
        reply = client.post("/product/v1/images/generations", json={"model": VIDEO})
        self.assertEqual(reply.status_code, 400)

    def test_routes_use_corresponding_account_and_translate_parameters(self):
        self.sync.sync(self.keys, self.tokens)
        sent = []

        def respond(request):
            sent.append((str(request.url), request.headers["Authorization"], json.loads(request.content)))
            if request.url.path == "/v1/videos":
                return httpx.Response(200, json={"id": "job-1", "status": "queued"})
            if request.url.path == "/v1/images/generations":
                return httpx.Response(200, json={"data": [{"url": "https://example.org/image.png"}]})
            return httpx.Response(200, json={"audio": [{"url": "https://example.org/voice.wav"}]})

        client = self.client(respond)
        paths = {"image": "/images/generations", "video": "/videos", "audio": "/prompt-hubs-audio/v1/generate"}
        for kind, model in MODELS.items():
            group = CHANNELS[kind]
            client.headers["Authorization"] = "Bearer " + self.tokens[group]
            payload = {"model": model, "prompt": "山间清晨"}
            if kind == "video":
                payload.update(duration=6, ratio="16:9", resolution="1080p")
            reply = client.post(f"/{group}/v1" + paths[kind], json=payload)
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertEqual(sent[-1][1], "Bearer " + self.keys[kind])
        self.assertEqual([row[0] for row in sent], ["https://ima.njdcn.com/v1/images/generations",
                                                    "https://ai.njdcn.com/v1/videos",
                                                    "https://ai.njdcn.com/prompt-hubs-audio/v1/generate"])
        video = sent[1][2]
        self.assertEqual((video["duration_seconds"], video["resolution"], video["aspect_ratio"]), (6, "1080p", "16:9"))

    def test_uncertain_submission_is_not_retried(self):
        self.sync.sync(self.keys, self.tokens)
        calls = []

        def disconnect(request):
            calls.append(request.method)
            raise httpx.ReadTimeout("connection interrupted after sending")

        client = self.client(disconnect)
        client.headers["Authorization"] = "Bearer " + self.tokens["product"]
        result = client.post("/product/v1/images/generations", json={"model": IMAGE, "prompt": "白云"})
        self.assertEqual(result.status_code, 502)
        self.assertEqual(calls, ["POST"])
