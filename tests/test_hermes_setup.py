from __future__ import annotations

import json
import os
import re
import tempfile
import unittest

from app import INTAKE_OFFERS, INTAKE_OFFERS_ES, SETUP_HOUR_URL, app

# The prices Simon approved on 2026-12-08. A page that shows any other figure
# is quoting a price nobody agreed to.
PRICES = ("$175", "$499", "$2,500", "$149", "$1,500")
# English sentences that must not survive on the Spanish page.
ENGLISH_ONLY = (
    "Your own AI agent, set up properly.",
    "Four ways to get your agent running.",
    "Book the Setup Hour",
    "Start a setup",
    "Before you book.",
    "What stays yours",
    "Agent setup prices",
)


class HermesSetupPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = app.test_client()
        self._config = {
            key: app.config.get(key)
            for key in ("FORM_SUBMISSION_LOG_PATH", "SMTP_HOST", "SMTP_PORT", "CONTACT_TO")
        }
        self._tmp_paths: list[str] = []

    def tearDown(self) -> None:
        for key, value in self._config.items():
            app.config[key] = value
        for path in self._tmp_paths:
            if os.path.exists(path):
                os.remove(path)

    def page(self, path: str) -> str:
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return response.get_data(as_text=True)

    def test_setup_page_shows_every_approved_price_in_both_languages(self) -> None:
        for path in ("/hermes-setup", "/es/hermes-setup"):
            html = self.page(path)
            for price in PRICES:
                with self.subTest(path=path, price=price):
                    self.assertIn(price, html)

    def test_setup_hour_buttons_go_to_the_paid_booking_page(self) -> None:
        for path in ("/hermes-setup", "/es/hermes-setup", "/implementation", "/es/implementation"):
            with self.subTest(path=path):
                self.assertIn(f'href="{SETUP_HOUR_URL}"', self.page(path))

    def test_every_offer_link_names_an_offer_the_intake_knows(self) -> None:
        for path in ("/hermes-setup", "/es/hermes-setup"):
            slugs = re.findall(r'/implementation/intake\?offer=([a-z-]+)"', self.page(path))
            with self.subTest(path=path):
                self.assertEqual(set(slugs), set(INTAKE_OFFERS))

    def test_spanish_page_is_translated_and_keeps_visitors_in_spanish(self) -> None:
        html = self.page("/es/hermes-setup")
        self.assertIn('lang="es"', html)
        self.assertIn('<link rel="canonical" href="https://kyanitelabs.tech/es/hermes-setup">', html)
        self.assertIn('href="/es/implementation/intake?offer=agent-setup"', html)
        self.assertNotIn('href="/implementation/intake', html)
        for phrase in ENGLISH_ONLY:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, html)

    def test_structured_data_is_valid_json_with_the_same_prices(self) -> None:
        for path in ("/hermes-setup", "/es/hermes-setup"):
            blocks = re.findall(
                r'<script type="application/ld\+json">(.*?)</script>', self.page(path), flags=re.S
            )
            self.assertEqual(len(blocks), 1, path)
            service = json.loads(blocks[0])["@graph"][0]
            with self.subTest(path=path):
                self.assertEqual(
                    sorted(offer["price"] for offer in service["offers"]),
                    sorted(["175", "499", "2500", "149"]),
                )

    def test_no_claim_the_offer_sheet_forbids(self) -> None:
        # There are no customers yet and fine-tuning has no published proof,
        # so the page may not quote testimonials, uptime or a fine-tune price.
        html = self.page("/hermes-setup")
        for banned in ("48 hours", "uptime", "customers trust", "case stud", "Fit Check"):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, html)
        self.assertIn("within 5 business days", html)
        self.assertIn("no testimonials", html)

    def test_setup_page_is_discoverable(self) -> None:
        sitemap = self.page("/sitemap.xml")
        self.assertIn("https://kyanitelabs.tech/hermes-setup", sitemap)
        self.assertIn("https://kyanitelabs.tech/es/hermes-setup", sitemap)
        for path in ("/llms.txt", "/llms-full.txt"):
            with self.subTest(path=path):
                self.assertIn("https://kyanitelabs.tech/hermes-setup", self.page(path))
        self.assertIn("/hermes-setup", json.dumps(self.client.get("/ai-sitemap.json").get_json()))

    def test_homepage_and_implementation_page_lead_to_the_prices(self) -> None:
        for path, link in (
            ("/", 'href="/hermes-setup"'),
            ("/es/", 'href="/es/hermes-setup"'),
            ("/implementation", 'href="/hermes-setup"'),
            ("/es/implementation", 'href="/es/hermes-setup"'),
        ):
            html = self.page(path)
            with self.subTest(path=path):
                self.assertIn(link, html)
                self.assertIn("$175", html)
                self.assertIn("$499", html)

    def test_intake_form_carries_the_offer(self) -> None:
        html = self.page("/implementation/intake?offer=agent-setup")
        self.assertIn('<input type="hidden" id="offer" name="offer" value="">', html)
        self.assertIn(json.dumps(INTAKE_OFFERS["agent-setup"]), html)
        spanish = self.page("/es/implementation/intake?offer=agent-setup")
        self.assertIn(json.dumps(INTAKE_OFFERS_ES["agent-setup"]), spanish)
        self.assertEqual(set(INTAKE_OFFERS), set(INTAKE_OFFERS_ES))

    def submit(self, offer: str | None) -> dict:
        fd, path = tempfile.mkstemp(prefix="kyanite-setup-intake-", suffix=".jsonl")
        os.close(fd)
        self._tmp_paths.append(path)
        app.config["FORM_SUBMISSION_LOG_PATH"] = path
        app.config["SMTP_HOST"] = "smtp.invalid.local"
        app.config["SMTP_PORT"] = 25
        body = {"name": "Setup Buyer", "email": "buyer@example.com", "pain": "I want Hermes on my VPS."}
        if offer is not None:
            body["offer"] = offer
        response = self.client.post("/api/implementation-intake", json=body)
        self.assertEqual(response.status_code, 200)
        with open(path, encoding="utf-8") as f:
            records = [json.loads(line) for line in f if line.strip()]
        by_kind = {record["kind"]: record for record in records}
        self.assertEqual(set(by_kind), {"implementation_intake_payload", "implementation_intake"})
        return by_kind

    def test_intake_records_which_offer_was_requested(self) -> None:
        records = self.submit("agent-setup")
        self.assertIn('"requested_offer": "agent-setup"', json.dumps(records["implementation_intake"]))

    def test_intake_worker_payload_is_unchanged_by_the_offer(self) -> None:
        # The host-mounted intake worker reads this record's shape. A new
        # field or slug there could fail a paid request, so it must not move.
        with_offer = json.dumps(self.submit("agent-setup")["implementation_intake_payload"])
        self.assertIn('"offer_slug": "implementation-support"', with_offer)
        self.assertNotIn("agent-setup", with_offer)
        self.assertNotIn("requested_offer", with_offer)

    def test_intake_ignores_an_offer_it_does_not_sell(self) -> None:
        for offer in (None, "", "free-everything", "<script>"):
            with self.subTest(offer=offer):
                record = json.dumps(self.submit(offer))
                self.assertIn('"requested_offer": ""', record)
                self.assertNotIn("free-everything", record)
                self.assertNotIn("<script>", record)


if __name__ == "__main__":
    unittest.main()
