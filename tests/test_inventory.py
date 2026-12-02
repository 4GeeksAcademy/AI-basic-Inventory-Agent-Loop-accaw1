import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api import app as inventory


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.file = Path(self.directory.name) / "products.csv"
        self.path_patch = patch.object(inventory, "DATA_FILE", self.file)
        self.path_patch.start()
        self.client = TestClient(inventory.app)

    def tearDown(self):
        self.client.close()
        self.path_patch.stop()
        self.directory.cleanup()

    def test_create_update_alert_and_persistence(self):
        self.assertEqual(self.client.get("/inventory").json(), [])
        created = self.client.post("/inventory", json={
            "name": "Oat milk", "quantity": 30, "unit": "liters", "location": "Downtown"
        })
        self.assertEqual(created.status_code, 201)
        product_id = created.json()["id"]
        response = self.client.patch(f"/inventory/{product_id}", json={"delta": -22})
        self.assertEqual(response.json()["quantity"], 8)
        self.assertEqual(self.client.get("/inventory/alerts").json()[0]["id"], product_id)
        self.assertEqual(self.client.get("/inventory/alerts?threshold=8").json(), [])
        with TestClient(inventory.app) as new_client:
            self.assertEqual(new_client.get("/inventory").json()[0]["quantity"], 8)
        self.assertTrue(self.file.exists())

    def test_invalid_requests_and_locations(self):
        product = {"name": "Arabica", "quantity": 2, "unit": "bags", "location": "North"}
        self.assertEqual(self.client.post("/inventory", json=product).status_code, 201)
        self.assertEqual(self.client.post("/inventory", json=product).status_code, 409)
        self.assertEqual(self.client.post("/inventory", json={**product, "location": "South"}).status_code, 201)
        self.assertEqual(self.client.patch("/inventory/1", json={"delta": -3}).status_code, 400)
        self.assertEqual(self.client.patch("/inventory/999", json={"delta": 1}).status_code, 404)
        self.assertEqual(self.client.post("/inventory", json={**product, "quantity": -1}).status_code, 422)
        self.assertEqual(self.client.get("/inventory/alerts?threshold=-1").status_code, 422)
        self.assertEqual(self.client.get("/inventory").json()[0]["quantity"], 2)

    def test_invalid_storage_reports_error(self):
        self.file.write_text("invalid,header\n", encoding="utf-8")
        response = self.client.get("/inventory")
        self.assertEqual(response.status_code, 500)
        self.assertIn("storage", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
