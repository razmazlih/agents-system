"""Exercise the supported app with old host settings present and disposable credentials."""

import secrets
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from backend.app import create_app


class SingleHostTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.env = {
            **self.keys,
            "DATA_DIR": str(self.data),
            "MODEL_PROVIDER": "mock",
            "RELAY_RUN_MODE": "configured",
            "RELAY_SINGLE_MACHINE": "0",
            "RELAY_CLUSTER_ENABLED": "1",
            "RELAY_SHARED_COORDINATOR_URL": "https://retired.invalid",
        }
        self.app = create_app(self.env)
        self.client = self.enterContext(TestClient(self.app))
        self.admin = {"Authorization": "Bearer " + self.keys["ADMIN_TOKEN"]}

    def test_legacy_configuration_cannot_register_or_dispatch(self):
        spec = self.client.get("/api/schema", headers=self.admin).json()
        self.assertFalse(any("cluster" in path or "/worker/" in path for path in spec["paths"]))
        session = self.client.get("/api/session", headers=self.admin).json()
        self.assertTrue(session["features"]["local_learning"])
        self.assertFalse({"cluster", "cluster_peer"} & session["features"].keys())
        for path in (
            "/api/cluster/worker/claim",
            "/api/cluster/join/exchange",
            "/api/cluster/workers",
            "/api/cluster-peer/connect",
        ):
            with self.subTest(path=path):
                self.assertIn(self.client.post(path, headers=self.admin).status_code, (404, 405))
                self.assertEqual(
                    self.client.post(
                        path,
                        headers={
                            "x-relay-worker": "old-node",
                            "Authorization": "Bearer " + secrets.token_urlsafe(32),
                        },
                    ).status_code,
                    401,
                )
        self.assertFalse((self.data / "shared-coordinator").exists())

    def test_case_review_is_project_scoped_and_never_promotes_itself(self):
        path = "/api/projects/default/learning/cases"
        body = {"descriptor": {"family": 2, "difficulty": "hard", "variation": "partial_correction"}}
        for role in ("VIEWER", "OPERATOR"):
            self.assertEqual(
                self.client.post(
                    path, json=body, headers={"Authorization": "Bearer " + self.keys[role + "_TOKEN"]}
                ).status_code,
                403,
            )
        self.assertEqual(self.client.get(path, headers=self.admin).json(), {"proposals": []})
        created = self.client.post(path, json=body, headers=self.admin)
        self.assertEqual(created.status_code, 200, created.text)
        key = created.json()["id"]
        target = path + "/" + key
        self.assertEqual(self.client.post(target + "/approve", headers=self.admin).status_code, 409)
        self.assertEqual(
            self.client.post(
                target.replace("/default/", "/other/") + "/validate", headers=self.admin
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(target + "/validate", headers=self.admin).json()["state"], "validated"
        )
        self.assertEqual(
            self.client.post(target + "/approve", headers=self.admin).json()["state"], "approved"
        )
        self.assertEqual(self.client.post(path, json=body, headers=self.admin).json()["id"], key)
        self.assertEqual(self.client.post(target + "/reject", headers=self.admin).json()["state"], "rejected")
        unsupported = {"descriptor": {"family": "new", "difficulty": "hard", "variation": "new_family"}}
        key = self.client.post(path, json=unsupported, headers=self.admin).json()["id"]
        target = path + "/" + key
        result = self.client.post(target + "/validate", headers=self.admin).json()
        self.assertEqual(result["reason"], "verifier_unavailable")
        self.assertEqual(self.client.post(target + "/approve", headers=self.admin).status_code, 409)
