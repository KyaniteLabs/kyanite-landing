from __future__ import annotations

import json
import os
import tempfile
import unittest

from app import app

INTAKE = {"name": "Setup Buyer", "email": "buyer@example.com", "pain": "I want Hermes on my VPS."}
CONTACT = {"name": "A Visitor", "email": "visitor@example.com", "project": "A question about Kinocut."}
# What a script or a broken client can put where the form sends text.
NOT_TEXT = (123, 4.5, True, ["agent-setup"], {"slug": "agent-setup"})


class FormInputTypeTests(unittest.TestCase):
    """A form field that is not text is a bad request, never a server error."""

    def setUp(self) -> None:
        self.client = app.test_client()
        self._config = {
            key: app.config.get(key)
            for key in ("FORM_SUBMISSION_LOG_PATH", "SMTP_HOST", "SMTP_PORT", "CONTACT_TO")
        }
        fd, self.log_path = tempfile.mkstemp(prefix="kyanite-form-types-", suffix=".jsonl")
        os.close(fd)
        app.config["FORM_SUBMISSION_LOG_PATH"] = self.log_path
        app.config["SMTP_HOST"] = "smtp.invalid.local"
        app.config["SMTP_PORT"] = 25

    def tearDown(self) -> None:
        for key, value in self._config.items():
            app.config[key] = value
        if os.path.exists(self.log_path):
            os.remove(self.log_path)

    def records(self) -> list[dict]:
        with open(self.log_path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_intake_treats_a_non_text_optional_field_as_not_given(self) -> None:
        for field in ("offer", "company", "urls", "stack", "outcome"):
            for value in NOT_TEXT:
                with self.subTest(field=field, value=value):
                    open(self.log_path, "w").close()
                    response = self.client.post("/api/implementation-intake", json={**INTAKE, field: value})
                    self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
                    by_kind = {record["kind"]: record for record in self.records()}
                    payload = by_kind["implementation_intake_payload"]["payload"]
                    self.assertEqual(payload["name"], INTAKE["name"])
                    if field == "offer":
                        self.assertEqual(by_kind["implementation_intake"]["payload"]["requested_offer"], "")
                    else:
                        self.assertEqual(payload[field], "")

    def test_intake_rejects_a_non_text_required_field(self) -> None:
        for field in ("name", "email", "pain"):
            for value in NOT_TEXT:
                with self.subTest(field=field, value=value):
                    response = self.client.post("/api/implementation-intake", json={**INTAKE, field: value})
                    self.assertEqual(response.status_code, 400, response.get_data(as_text=True))
                    self.assertIn("required", response.get_json()["error"])
        self.assertEqual(self.records(), [])

    def test_contact_rejects_a_non_text_field(self) -> None:
        for field in ("name", "email", "project"):
            for value in NOT_TEXT:
                with self.subTest(field=field, value=value):
                    response = self.client.post("/api/contact", json={**CONTACT, field: value})
                    self.assertEqual(response.status_code, 400, response.get_data(as_text=True))
        self.assertEqual(self.records(), [])

    def test_a_json_body_that_is_not_an_object_is_a_bad_request(self) -> None:
        for path in ("/api/implementation-intake", "/api/audit-intake", "/api/contact"):
            for body in ([1, 2], ["name"], "name", 7, True):
                with self.subTest(path=path, body=body):
                    response = self.client.post(path, json=body)
                    self.assertEqual(response.status_code, 400, response.get_data(as_text=True))
        self.assertEqual(self.records(), [])

    def test_text_fields_still_arrive_trimmed(self) -> None:
        response = self.client.post(
            "/api/implementation-intake",
            json={**INTAKE, "name": "  Setup Buyer  ", "company": " Acme ", "offer": " Agent-Setup "},
        )
        self.assertEqual(response.status_code, 200)
        by_kind = {record["kind"]: record for record in self.records()}
        payload = by_kind["implementation_intake_payload"]["payload"]
        self.assertEqual((payload["name"], payload["company"]), ("Setup Buyer", "Acme"))
        self.assertEqual(by_kind["implementation_intake"]["payload"]["requested_offer"], "agent-setup")

    def test_a_posted_html_form_still_works(self) -> None:
        response = self.client.post("/api/contact", data=CONTACT)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
