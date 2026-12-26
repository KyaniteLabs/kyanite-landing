"""Offline portfolio catalog, drift-detector, font, localization, and packaging tests."""

from __future__ import annotations

import copy
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import check_portfolio  # noqa: E402
from app import PUBLIC_PAGE_CACHE, PUBLIC_PROJECTS, PUBLIC_PROJECTS_ES, app  # noqa: E402


_VOID_HTML_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _DomNode:
    def __init__(self, tag: str, attrs: dict[str, str], parent: _DomNode | None) -> None:
        self.tag = tag
        self.attrs = attrs
        self.id = attrs.get("id", "")
        self.classes = set((attrs.get("class") or "").split())
        self.parent = parent
        self.children: list[_DomNode] = []

    def has_ancestor(self, *, tag: str | None = None, cls: str | None = None, id_: str | None = None) -> bool:
        cur = self.parent
        while cur is not None:
            if (tag is None or cur.tag == tag) and (cls is None or cls in cur.classes) and (id_ is None or cur.id == id_):
                return True
            cur = cur.parent
        return False


class _SimpleDomParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DomNode("document", {}, None)
        self._stack = [self.root]
        self.nodes: list[_DomNode] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _DomNode(tag.lower(), {k.lower(): (v or "") for k, v in attrs}, self._stack[-1])
        self._stack[-1].children.append(node)
        self.nodes.append(node)
        if node.tag not in _VOID_HTML_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break


def _parse_dom(html: str) -> list[_DomNode]:
    parser = _SimpleDomParser()
    parser.feed(html)
    return parser.nodes


class PortfolioCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        PUBLIC_PAGE_CACHE.clear()
        self.client = app.test_client()
        self.catalog = check_portfolio.load_catalog()

    def _base_pages(self) -> list[list[dict]]:
        rows = []
        for name, repo_id in self.catalog["repository_ids"].items():
            rows.append(
                {
                    "id": repo_id,
                    "name": name,
                    "visibility": "public",
                    "private": False,
                    "archived": False,
                    "fork": name in {"kyanite.sh", "hermes-agent-1"},
                }
            )
        return [rows]

    def _fake_graphql(self, overrides: dict | None = None):
        overrides = overrides or {}

        def fake_api(*args):
            self.assertEqual(args[0], "graphql")
            query = args[2].removeprefix("query=query { ").removesuffix(" }")
            data = {}
            for alias, name in re.findall(r'(r\d+): repository\(owner: "KyaniteLabs", name: "([^"]+)"\)', query):
                repo = f"KyaniteLabs/{name}"
                # Find matching block for this alias
                match = re.search(rf'{alias}: repository\([^)]+\) \{{ (.*?) \}}(?= r\d+:|$)', query)
                block = match.group(1) if match else ""
                row = {"visibility": "PUBLIC", "nameWithOwner": repo}
                if "latestRelease" in block:
                    tag = None
                    for p in self.catalog["projects"]:
                        if p["repository"] == repo:
                            tag = p.get("release") or p.get("ignored_release")
                            break
                    row["latestRelease"] = {"tagName": tag} if tag else None
                for field in ("artwork", "design"):
                    if f"{field}: object(" in block:
                        oid = None
                        for p in self.catalog["projects"]:
                            src = p.get(field)
                            if src and "path" in src and src.get("repository", p["repository"]) == repo:
                                oid = src["blob"]
                                break
                        row[field] = {"oid": oid}
                if repo in overrides:
                    row.update(overrides[repo])
                data[alias] = row
            return {"data": data}

        return fake_api

    def test_validate_passes_on_committed_catalog(self) -> None:
        self.assertEqual(check_portfolio.validate(self.catalog), [])

    def test_inventory_changes_detects_rename_new_removed_and_archive(self) -> None:
        base = self._base_pages()
        self.assertEqual(check_portfolio.inventory_changes(self.catalog, base), [])

        renamed = copy.deepcopy(base)
        for repo in renamed[0]:
            if repo["name"] == "SandRunes":
                repo["name"] = "SandRunes-v2"
        self.assertTrue(any("Renamed SandRunes to SandRunes-v2" in e for e in check_portfolio.inventory_changes(self.catalog, renamed)))

        added = copy.deepcopy(base)
        added[0].append({"id": 9999999999, "name": "brand-new-tool", "visibility": "public", "private": False, "archived": False, "fork": False})
        self.assertTrue(any("Unclassified public repository: brand-new-tool" in e for e in check_portfolio.inventory_changes(self.catalog, added)))

        removed = copy.deepcopy(base)
        removed[0] = [repo for repo in removed[0] if repo["name"] != "Epoch"]
        self.assertTrue(any("No longer in public inventory: Epoch" in e for e in check_portfolio.inventory_changes(self.catalog, removed)))

        archived = copy.deepcopy(base)
        for repo in archived[0]:
            if repo["name"] == "Epoch":
                repo["archived"] = True
        self.assertTrue(any("Review archived repository or fork: Epoch" in e for e in check_portfolio.inventory_changes(self.catalog, archived)))

    def test_source_changes_detects_release_design_artwork_and_visibility(self) -> None:
        self.assertEqual(check_portfolio.source_changes(self.catalog, api=self._fake_graphql()), [])

        release_drift = self._fake_graphql({"KyaniteLabs/SandRunes": {"latestRelease": {"tagName": "v9.9.9"}}})
        self.assertTrue(any("Release changed for KyaniteLabs/SandRunes" in e for e in check_portfolio.source_changes(self.catalog, api=release_drift)))

        design_drift = self._fake_graphql({"KyaniteLabs/SandRunes": {"design": {"oid": "0" * 40}}})
        self.assertTrue(any("Review changed design for KyaniteLabs/SandRunes" in e for e in check_portfolio.source_changes(self.catalog, api=design_drift)))

        artwork_drift = self._fake_graphql({"KyaniteLabs/SandRunes": {"artwork": {"oid": "0" * 40}}})
        self.assertTrue(any("Review changed artwork for KyaniteLabs/SandRunes" in e for e in check_portfolio.source_changes(self.catalog, api=artwork_drift)))

        private_drift = self._fake_graphql({"KyaniteLabs/SandRunes": {"visibility": "PRIVATE"}})
        self.assertTrue(any("Cannot confirm public source KyaniteLabs/SandRunes" in e for e in check_portfolio.source_changes(self.catalog, api=private_drift)))

    def test_all_projects_render_with_jsonld_og_image_and_matching_design_theme(self) -> None:
        from app import SHOP_TOOLS

        css = (ROOT / "static/css/product-design.css").read_text(encoding="utf-8")
        self.assertEqual(len(PUBLIC_PROJECTS), 26)
        self.assertEqual(len(PUBLIC_PROJECTS_ES), 26)
        self.assertEqual(len(SHOP_TOOLS), 10)
        visual = [p for p in PUBLIC_PROJECTS if p.get("image")]
        research = [p for p in PUBLIC_PROJECTS if not p.get("image")]
        self.assertEqual(len(visual), 19)
        self.assertEqual(len(research), 7)
        self.assertIn("ledgerhand", {p["slug"] for p in research})
        self.assertIn("grocery-flywheel", {p["slug"] for p in visual})
        for p in visual:
            with self.subTest(visual=p["slug"]):
                self.assertEqual(p["art"], "panel")
                self.assertTrue(p["icon"].endswith(f"/{p['slug']}-512.png"))
                self.assertEqual(self.client.get(p["image"]).status_code, 200)
                self.assertEqual(self.client.get(p["icon"]).status_code, 200)

        dir_nodes = _parse_dom(self.client.get("/projects").get_data(as_text=True))
        product_cards = [
            n for n in dir_nodes if n.tag == "a" and "work" in n.classes and n.parent is not None and n.parent.id == "product-grid"
        ]
        research_rows = [
            n for n in dir_nodes if n.tag == "a" and {"work", "research-row"} <= n.classes and n.has_ancestor(id_="research-section")
        ]
        self.assertEqual(len(product_cards), 19)
        self.assertEqual(len(research_rows), 7)

        for catalog in (PUBLIC_PROJECTS, PUBLIC_PROJECTS_ES):
            for project in catalog:
                with self.subTest(path=project["path"]):
                    response = self.client.get(project["path"])
                    self.assertEqual(response.status_code, 200)
                    html = response.get_data(as_text=True)
                    self.assertIn('property="og:image"', html)
                    self.assertIn('name="twitter:card"', html)
                    blocks = re.findall(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', html, re.S)
                    self.assertEqual(len(blocks), 1)
                    data = json.loads(blocks[0])
                    self.assertEqual(data["name"], project["name"])
                    if project["has_design"]:
                        self.assertIn('class="project-page themed"', html)
                        self.assertIn(f'[data-product="{project["slug"]}"]', css)
                    else:
                        self.assertIn('class="project-page"', html)
                        self.assertNotIn(f'[data-product="{project["slug"]}"]', css)

    def test_alias_and_legacy_tip_redirects(self) -> None:
        cases = [
            ("/projects/sandrune", "/projects/sandrunes"),
            ("/projects/devarch-framework", "/projects/ag4te"),
            ("/projects/dev-learning-archaeologist", "/projects/ag4te"),
            ("/es/projects/dev-learning-archaeologist", "/es/projects/ag4te"),
            ("/shop/tip/dev-learning-archaeologist", "/shop/tip/ag4te"),
            ("/es/shop/tip/dev-learning-archaeologist", "/es/shop/tip/ag4te"),
            ("/projects/unstuck-coach", "/projects/innerscape"),
            ("/projects/unstuck-coach-live", "/projects/innerscape"),
            ("/projects/unstuck-coach-protocol", "/projects/innerscape"),
            ("/es/projects/unstuck-coach", "/es/projects/innerscape"),
            ("/shop/tip/unstuck-coach", "/shop/tip/innerscape"),
            ("/es/shop/tip/unstuck-coach", "/es/shop/tip/innerscape"),
            ("/projects/mcp-video", "/projects/kinocut"),
            ("/projects/llm-3d-viz", "/projects/iolite"),
            ("/es/projects/sandrune", "/es/projects/sandrunes"),
            ("/shop/tip/achiote-food-memory-researcher", "/projects/achiote"),
            ("/shop/tip/tradesflow", "/projects/tradesflow"),
            ("/es/shop/tip/tradesflow", "/es/projects/tradesflow"),
            ("/shop/tip/healthadvocate", "/projects/healthadvocate"),
            ("/es/shop/tip/healthadvocate", "/es/projects/healthadvocate"),
            ("/shop/tip/grocery-flywheel", "/projects/grocery-flywheel"),
        ]
        for source, target in cases:
            with self.subTest(source=source):
                response = self.client.get(source, follow_redirects=False)
                self.assertEqual(response.status_code, 301)
                self.assertTrue(response.headers["Location"].endswith(target), response.headers["Location"])

    def test_self_hosted_fonts_exist_and_serve_200(self) -> None:
        font_urls = set()
        for css_name in ("kyanite-system.css", "product-design.css"):
            css = (ROOT / "static/css" / css_name).read_text(encoding="utf-8")
            font_urls.update(re.findall(r'url\(["\']?(/static/fonts/[^"\')]+)["\']?\)', css))
        self.assertGreaterEqual(len(font_urls), 20)
        for url in sorted(font_urls):
            with self.subTest(url=url):
                disk = ROOT / url.lstrip("/")
                self.assertTrue(disk.is_file(), f"Missing font file {disk}")
                self.assertIn(disk.read_bytes()[:4], {b"wOF2", b"wOFF"})
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                response.close()

    def test_spanish_blog_heading_and_untranslated_fallback_notice(self) -> None:
        blog_es = self.client.get("/es/blog").get_data(as_text=True)
        self.assertIn("<h1>Notas de laboratorio</h1>", blog_es)
        self.assertNotIn("<h1>Lab notes</h1>", blog_es)

        fallback_html = self.client.get("/es/blog/the-delegation-card").get_data(as_text=True)
        self.assertIn('Esta nota está publicada originalmente en inglés.', fallback_html)
        self.assertIn('class="en-original-link" href="/blog/the-delegation-card"', fallback_html)
        self.assertIn('<article class="article fade-up" lang="en">', fallback_html)

        translated_html = self.client.get("/es/blog/sandrune-apple-silicon-linux").get_data(as_text=True)
        self.assertNotIn('Esta nota está publicada originalmente en inglés.', translated_html)

    def test_posthog_bounds_retries_and_handles_script_error(self) -> None:
        js = (ROOT / "static/posthog.js").read_text(encoding="utf-8")
        self.assertIn("p.onerror", js)
        self.assertIn("phFailed", js)
        self.assertIn("phReadyAttempts", js)
        self.assertRegex(js, r"phReadyAttempts\s*<=\s*25")

    def test_standalone_dockerfile_copy_set_boots_cleanly(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        copy_sources: list[str] = []
        for line in dockerfile.splitlines():
            line = line.strip()
            if not line.startswith("COPY "):
                continue
            tokens = line.split()[1:]
            copy_sources.extend(tokens[:-1])
        self.assertIn("agent_discovery.py", copy_sources)
        with tempfile.TemporaryDirectory(prefix="kyanite-docker-copy-") as tmpdir:
            dest = Path(tmpdir)
            for src_name in copy_sources:
                src = ROOT / src_name
                if src.is_dir():
                    shutil.copytree(src, dest / src.name)
                elif src.is_file():
                    shutil.copy2(src, dest / src.name)
                else:
                    self.fail(f"Dockerfile COPY source does not exist: {src_name}")
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "PYTHONPATH": str(dest),
                "PYTHONDONTWRITEBYTECODE": "1",
                "ENABLE_SHOP_DB": "0",
                "ENABLE_CERAFICA_DB": "0",
                "NEWSLETTER_DB_PATH": str(dest / "newsletter.sqlite3"),
                "FORM_SUBMISSION_LOG_PATH": str(dest / "forms.jsonl"),
            }
            code = (
                "import app; c = app.app.test_client(); "
                "assert c.get('/').status_code == 200; "
                "assert c.get('/projects').status_code == 200; "
                "assert c.get('/.well-known/agent-card.json').status_code == 200"
            )
            result = subprocess.run(
                [sys.executable, "-c", code],
                cwd=dest,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_unified_nav_meta_and_shop_buttons_across_site(self) -> None:
        routes = [
            "/", "/es/", "/projects", "/es/projects", "/about", "/es/about",
            "/blog", "/es/blog", "/shop", "/es/shop", "/shop/tip/sandrunes",
            "/es/shop/tip/sandrunes", "/implementation", "/es/implementation",
            "/implementation/intake", "/es/implementation/intake",
            "/hermes-setup", "/es/hermes-setup", "/magnets",
            "/magnets/settings-card", "/privacy", "/terms",
        ]
        for route in routes:
            with self.subTest(route=route):
                html = self.client.get(route).get_data(as_text=True)
                self.assertIn("kyanite-nav.js", html)
                self.assertIn('property="og:image"', html)
                self.assertIn('name="twitter:card"', html)
                nodes = _parse_dom(html)
                nav_links = [
                    n for n in nodes if n.tag == "a" and n.has_ancestor(cls="nav-links") and n.has_ancestor(cls="topbar")
                ]
                self.assertGreaterEqual(len(nav_links), 5)
                self.assertLessEqual(len(nav_links), 6)

        for shop_route in ("/shop", "/shop/tip/sandrunes"):
            nodes = _parse_dom(self.client.get(shop_route).get_data(as_text=True))
            for btn in (n for n in nodes if "btn" in n.classes):
                self.assertTrue(btn.classes & {"btn-primary", "btn-secondary"}, f"Bare .btn on {shop_route}: {btn.attrs}")
        tip_nodes = _parse_dom(self.client.get("/shop/tip/sandrunes").get_data(as_text=True))
        self.assertTrue(any(n.tag == "footer" and "lab-footer" in n.classes for n in tip_nodes))

    def test_forms_return_refs_and_500_errors_never_leak_exceptions(self) -> None:
        from unittest.mock import patch

        with (
            tempfile.TemporaryDirectory(prefix="kyanite-form-refs-") as tmpdir,
            patch.dict(os.environ, {"FORM_SUBMISSION_LOG_PATH": os.path.join(tmpdir, "forms.jsonl")}),
            patch("app.deliver_form_email", return_value="local_log"),
        ):
            contact_res = self.client.post("/api/contact", json={
                "name": "Test User", "email": "test@example.com", "project": "Help with Kinocut",
            })
            self.assertEqual(contact_res.status_code, 200)
            self.assertRegex(contact_res.get_json()["ref"], r"^KYA-[0-9A-F]{8}$")

            intake_res = self.client.post("/api/implementation-intake", json={
                "name": "Test User", "email": "test@example.com", "pain": "Need setup",
            })
            self.assertEqual(intake_res.status_code, 200)
            self.assertRegex(intake_res.get_json()["ref"], r"^KYA-[0-9A-F]{8}$")

        secret = "SUPER_INTERNAL_DB_PASSWORD_LEAK"
        with patch("app.deliver_form_email", side_effect=RuntimeError(secret)):
            err_contact = self.client.post("/api/contact", json={
                "name": "Test User", "email": "test@example.com", "project": "Crash test",
            })
            self.assertEqual(err_contact.status_code, 500)
            body = err_contact.get_json()
            self.assertRegex(body["ref"], r"^ERR-[0-9A-F]{8}$")
            self.assertNotIn(secret, json.dumps(body))

            err_intake = self.client.post("/api/implementation-intake", json={
                "name": "Test User", "email": "test@example.com", "pain": "Crash test",
            })
            self.assertEqual(err_intake.status_code, 500)
            body2 = err_intake.get_json()
            self.assertRegex(body2["ref"], r"^ERR-[0-9A-F]{8}$")
            self.assertNotIn(secret, json.dumps(body2))

    def test_agent_discovery_includes_project_directory(self) -> None:
        self.assertIn("/projects", self.client.get("/docs/api").get_data(as_text=True))
        self.assertIn("/projects", self.client.get("/openapi.json").get_json()["paths"])
        self.assertIn("/es/projects", self.client.get("/openapi.json").get_json()["paths"])
        skill = self.client.get("/.well-known/agent-skills/kyanite-public-product-discovery/SKILL.md").get_data(as_text=True)
        self.assertIn("https://kyanitelabs.tech/projects", skill)
        mcp = self.client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "list_public_resources", "arguments": {}},
        }).get_json()
        self.assertIn("https://kyanitelabs.tech/projects", mcp["result"]["content"][0]["text"])

    def test_spanish_chrome_accents_and_table_scroll_and_no_lazy_cards(self) -> None:
        for route in ("/es/about", "/es/implementation", "/es/blog", "/es/shop"):
            html = self.client.get(route).get_data(as_text=True)
            for bad in ("Implementacion", "Sobre mi", "configuracion"):
                self.assertNotIn(bad, html, f"Found unaccented {bad!r} on {route}")
        self.assertIn("Implementación", self.client.get("/es/implementation").get_data(as_text=True))
        self.assertIn("El laboratorio", self.client.get("/es/about").get_data(as_text=True))
        self.assertIn("Sobre mí", self.client.get("/es/blog").get_data(as_text=True))

        home = self.client.get("/").get_data(as_text=True)
        self.assertNotIn('loading="lazy"', home)
        directory = self.client.get("/projects").get_data(as_text=True)
        self.assertNotIn('loading="lazy"', directory)

        for slug in ("sandrune-apple-silicon-linux", "lab-notes-the-kv-verdict", "claude-code-productivity-pack"):
            nodes = _parse_dom(self.client.get(f"/blog/{slug}").get_data(as_text=True))
            for table in (n for n in nodes if n.tag == "table"):
                self.assertTrue(table.has_ancestor(cls="table-scroll"), f"Unwrapped table in /blog/{slug}")

        sandrunes = self.client.get("/projects/sandrunes").get_data(as_text=True)
        self.assertIn("product-btn product-btn-primary", sandrunes)
        kinocut = self.client.get("/projects/kinocut").get_data(as_text=True)
        self.assertIn('class="install-cmd"', kinocut)

    def test_chakra_petch_is_main_display_font_and_self_hosted_in_system_css(self) -> None:
        css = (ROOT / "static/css/kyanite-system.css").read_text(encoding="utf-8")
        self.assertIn('--display-font: "Chakra Petch", system-ui, sans-serif;', css)
        for weight in ("500", "600", "700"):
            self.assertIn(f"/static/fonts/ChakraPetch-{weight}.woff", css)
        self.assertIn('font-family: "Chakra Petch";', css)

        portfolio_css = (ROOT / "static/css/portfolio.css").read_text(encoding="utf-8")
        self.assertNotIn("letter-spacing: -.065em", portfolio_css)
        self.assertNotIn("letter-spacing: -.035em", portfolio_css)

        app_py = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("--display-font: 'Space Grotesk'", app_py)

    def test_dark_mode_meta_and_source_pinned_dark_product_themes(self) -> None:
        routes = [
            "/", "/es/", "/projects", "/about", "/blog", "/shop",
            "/projects/openglaze", "/projects/selenite",
            "/projects/ag4te", "/projects/innerscape", "/projects/persistent-1",
            "/projects/tradesflow", "/projects/healthadvocate", "/projects/grocery-flywheel",
            "/privacy", "/terms",
        ]
        for route in routes:
            with self.subTest(route=route):
                html = self.client.get(route).get_data(as_text=True)
                self.assertIn('<meta name="color-scheme" content="dark">', html)

        product_css = (ROOT / "static/css/product-design.css").read_text(encoding="utf-8")
        self.assertNotIn("#1f1a14", product_css)
        self.assertIn('--ground: #0f1218;', product_css)
        self.assertIn('--cyan: #c4b5f0;', product_css)

        dark_idx = product_css.index("@media (prefers-color-scheme: dark)")
        dark_block = product_css[dark_idx:]
        for slug, ground in (
            ("openglaze", "#0f0d0a"),
            ("selenite", "#3b342e"),
            ("persistent-1", "#171b25"),
            ("tradesflow", "#0c0f14"),
            ("grocery-flywheel", "#111612"),
        ):
            with self.subTest(product=slug):
                self.assertIn(f'[data-product="{slug}"]', dark_block)
                self.assertIn(f"--ground: {ground};", dark_block)

        for slug, card_bg in (
            ("openglaze", "#0f0d0a"),
            ("selenite", "#181411"),
        ):
            with self.subTest(card=slug):
                self.assertIn(f'.product-art[data-product="{slug}"]', product_css)
                self.assertIn(f'.portfolio-shop-art[data-product="{slug}"] {{ background: {card_bg}; }}', product_css)
        self.assertIn('.product-art[data-product="tradesflow"] { background: #08090c; }', product_css)
        self.assertIn('.product-art[data-product="grocery-flywheel"] { background: #0a0e0b; }', product_css)


if __name__ == "__main__":
    unittest.main()
