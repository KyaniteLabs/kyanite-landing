"""
KyaniteLabs — Landing + Shop
"""
import os
import csv
import json
import hmac
import io
import html as html_lib
import hashlib
import re
import secrets
import smtplib
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
try:
    import psycopg2
    import psycopg2.extras
except ModuleNotFoundError:
    psycopg2 = None
import requests as http_requests
from email.message import EmailMessage
from email.utils import format_datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import UTC, datetime
from enum import Enum
from urllib.parse import quote
from flask import Flask, request, jsonify, render_template_string, Response, redirect
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
BASE_DIR = os.path.dirname(__file__)

# Config from env
app.config["SMTP_HOST"]    = os.environ.get("SMTP_HOST", "infra-smtp")
app.config["SMTP_PORT"]     = int(os.environ.get("SMTP_PORT", "25"))
app.config["SMTP_FROM"]    = os.environ.get("SMTP_FROM", "noreply@kyanitelabs.tech")
app.config["CONTACT_TO"]   = os.environ.get("CONTACT_TO", "info@kyanitelabs.tech")
app.config["KOFI_URL"]     = os.environ.get("KOFI_URL", "https://ko-fi.com/kyanitelabs")
app.config["KOFI_TOKEN"]   = os.environ.get("KOFI_WEBHOOK_TOKEN", "")
app.config["KOFI_USER"]    = os.environ.get("KOFI_USER", "kyanitelabs")
app.config["TG_BOT_TOKEN"] = os.environ.get("TG_BOT_TOKEN", "")
app.config["TG_CHAT_ID"]   = os.environ.get("TG_CHAT_ID", "886031571")
app.config["PG_HOST"]      = os.environ.get("PG_HOST", "infra-postgres")
app.config["PG_PORT"]      = int(os.environ.get("PG_PORT", "5432"))
app.config["PG_DB"]        = os.environ.get("PG_DB", "postgres")
app.config["PG_USER"]      = os.environ.get("PG_USER", "postgres")
app.config["PG_PASS"]      = os.environ.get("PG_PASS", "postgres")
app.config["ENABLE_SHOP_DB"] = os.environ.get("ENABLE_SHOP_DB", "0") == "1"
app.config["ENABLE_CERAFICA_DB"] = os.environ.get("ENABLE_CERAFICA_DB", "0") == "1"
app.config["ENABLE_CERAFICA_PUBLIC_API"] = os.environ.get("ENABLE_CERAFICA_PUBLIC_API", "0") == "1"
app.config["ADMIN_API_TOKEN"] = os.environ.get("ADMIN_API_TOKEN", "")
app.config["NEWSLETTER_DB_PATH"] = os.environ.get(
    "NEWSLETTER_DB_PATH",
    os.environ.get("KYANITE_NEWSLETTER_DB_PATH", "/app/revenue/kyanite-newsletter.sqlite3"),
)
app.config["NEWSLETTER_UNSUBSCRIBE_SECRET"] = os.environ.get(
    "NEWSLETTER_UNSUBSCRIBE_SECRET",
    os.environ.get("ADMIN_API_TOKEN", ""),
)
app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("MAX_CONTENT_LENGTH", str(64 * 1024)))
app.config["FORM_SUBMISSION_LOG_PATH"] = os.environ.get(
    "FORM_SUBMISSION_LOG_PATH",
    os.path.join(tempfile.gettempdir(), "kyanite-form-submissions.jsonl"),
)


CANONICAL_BASE = "https://kyanitelabs.tech"
PUENTEWORKS_URL = "https://puenteworks.com"
# Paid booking page for the agent Setup Hour. It is a PuenteWorks event on
# Cal.com: payment is collected there at booking, not on this site.
SETUP_HOUR_URL = "https://cal.com/puenteworks/owner-ai-setup-hour"
# Offers a visitor can name on the intake form (?offer=<slug>). The slug is
# recorded with the request so a sale can be traced back to the page that
# produced it. Anything else falls back to the general implementation offer.
INTAKE_OFFERS = {
    "agent-setup": "Done-for-you agent setup ($499)",
    "agent-team": "Agent team build ($2,500)",
    "care-plan": "Care plan ($149 a month)",
    "custom-plugin": "Custom Hermes plugin (from $1,500)",
    "fine-tuning": "Custom fine-tuning (no fixed price yet)",
}
INTAKE_OFFERS_ES = {
    "agent-setup": "Instalación del agente hecha por nosotros ($499)",
    "agent-team": "Equipo de agentes ($2,500)",
    "care-plan": "Plan de mantenimiento ($149 al mes)",
    "custom-plugin": "Plugin de Hermes a medida (desde $1,500)",
    "fine-tuning": "Fine-tuning a medida (todavía sin precio fijo)",
}
app.config["NEWSLETTER_PUBLIC_BASE_URL"] = os.environ.get("NEWSLETTER_PUBLIC_BASE_URL", CANONICAL_BASE)
ROBOTS_INDEX_DIRECTIVE = "index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1"
INDEXNOW_KEY = "a4b0d2c3f1e94887a256c44b9e2c6f10"
TIKTOK_SITE_VERIFICATION_FILENAME = "tiktokuizIkj1wDJXH5viSolnBjshmsH3xQAW3.txt"
TIKTOK_SITE_VERIFICATION_BODY = (
    "tiktok-developers-site-verification=uizIkj1wDJXH5viSolnBjshmsH3xQAW3"
)
# Cerafica operator routes: order data, bulk emails, content generation.
# They sit behind the same bearer-token gate as ADMIN_API_PATHS.
CERAFICA_ADMIN_PATH = re.compile(
    r"^/api/cerafica/(orders(/\d+/(notify-shipped|request-ugc))?"
    r"|waitlist/notify|content/generate-blog|content/generate-all-blogs)/?$"
)
ADMIN_API_PATHS = {
    "/api/sales/stats",
    "/api/waitlist",
    "/api/newsletter/subscribers",
    "/api/newsletter/export.csv",
}
CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline' https://static.cloudflareinsights.com https://puenteworks.com https://app.posthog.com https://us.i.posthog.com https://*.posthog.com",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data: https:",
    "connect-src 'self' https://puenteworks.com https://app.posthog.com https://us.i.posthog.com https://*.posthog.com",
    "worker-src 'self' blob:",
    "base-uri 'self'",
    "frame-ancestors 'none'",
    "form-action 'self'",
])
SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
}


# ═══════════════════════════════════════════════════════════════════════════════
# LIFECYCLES (explicit state machines)
#
# Every persisted lifecycle in this service is named here, once. Routes never
# write a status / timestamp / flag directly: they call the transition helpers
# below, which refuse illegal moves. Persisted values are unchanged (same
# columns, same stored strings), and readers stay tolerant of legacy values.
# ═══════════════════════════════════════════════════════════════════════════════
class IllegalTransition(Exception):
    """A lifecycle move that is not allowed from the current state."""


class InconsistentState(ValueError):
    """Stored columns combine into a state no transition can produce."""


# ── Newsletter consent (sqlite newsletter_subscribers.consent_status) ─────────
#
#   (new) ──subscribe──▶ SUBSCRIBED ──unsubscribe──▶ UNSUBSCRIBED
#                          ▲    ⟲ subscribe            │  ⟲ unsubscribe
#                          └──────── subscribe ────────┘
#
# Both moves are idempotent on purpose: a re-submitted form or a second click
# on an unsubscribe link must succeed, not error.
class NewsletterConsent(str, Enum):
    SUBSCRIBED = "subscribed"
    UNSUBSCRIBED = "unsubscribed"


class NewsletterEvent(str, Enum):
    SUBSCRIBE = "subscribe"
    UNSUBSCRIBE = "unsubscribe"


NEWSLETTER_TRANSITIONS = {
    (None, NewsletterEvent.SUBSCRIBE): NewsletterConsent.SUBSCRIBED,
    (NewsletterConsent.SUBSCRIBED, NewsletterEvent.SUBSCRIBE): NewsletterConsent.SUBSCRIBED,
    (NewsletterConsent.UNSUBSCRIBED, NewsletterEvent.SUBSCRIBE): NewsletterConsent.SUBSCRIBED,
    (NewsletterConsent.SUBSCRIBED, NewsletterEvent.UNSUBSCRIBE): NewsletterConsent.UNSUBSCRIBED,
    (NewsletterConsent.UNSUBSCRIBED, NewsletterEvent.UNSUBSCRIBE): NewsletterConsent.UNSUBSCRIBED,
}


def parse_newsletter_consent(raw):
    """Read a stored consent_status. Tolerates case/whitespace drift."""
    value = str(raw or "").strip().lower()
    try:
        return NewsletterConsent(value)
    except ValueError:
        raise InconsistentState(f"unknown newsletter consent_status {raw!r}") from None


def next_newsletter_consent(current, event):
    """current is None for a subscriber that does not exist yet."""
    event = NewsletterEvent(event)
    key = (current, event)
    if key not in NEWSLETTER_TRANSITIONS:
        raise IllegalTransition(f"newsletter: cannot {event.value} from {current}")
    return NEWSLETTER_TRANSITIONS[key]


# ── Cerafica order (postgres cerafica_orders) ────────────────────────────────
#
# Stored as one status column ('pending' | 'paid') plus two timestamps. The
# stage is DERIVED from all three; the columns are never interpreted alone.
#
#   PENDING ──payment_completed──▶ PAID ──shipped──▶ SHIPPED ──ugc_requested──▶ UGC_REQUESTED
#
# No other move exists. Each move is a guarded UPDATE whose WHERE clause is the
# source stage, so a duplicate Stripe webhook or a double-clicked admin action
# cannot re-apply it.
class OrderStatus(str, Enum):
    """Values persisted in cerafica_orders.status."""
    PENDING = "pending"
    PAID = "paid"


class OrderStage(str, Enum):
    PENDING = "pending"
    PAID = "paid"
    SHIPPED = "shipped"
    UGC_REQUESTED = "ugc_requested"


class OrderEvent(str, Enum):
    PAYMENT_COMPLETED = "payment_completed"
    SHIPPED = "shipped"
    UGC_REQUESTED = "ugc_requested"


ORDER_TRANSITIONS = {
    OrderEvent.PAYMENT_COMPLETED: (OrderStage.PENDING, OrderStage.PAID),
    OrderEvent.SHIPPED: (OrderStage.PAID, OrderStage.SHIPPED),
    OrderEvent.UGC_REQUESTED: (OrderStage.SHIPPED, OrderStage.UGC_REQUESTED),
}

# SQL predicate (over cerafica_orders columns) that holds exactly when a row is
# in the given stage. Transition UPDATEs use the source stage's predicate.
ORDER_STAGE_SQL = {
    OrderStage.PENDING: "COALESCE(status, 'pending') = 'pending' AND shipped_at IS NULL AND ugc_requested_at IS NULL",
    OrderStage.PAID: "status = 'paid' AND shipped_at IS NULL AND ugc_requested_at IS NULL",
    OrderStage.SHIPPED: "status = 'paid' AND shipped_at IS NOT NULL AND ugc_requested_at IS NULL",
    OrderStage.UGC_REQUESTED: "status = 'paid' AND shipped_at IS NOT NULL AND ugc_requested_at IS NOT NULL",
}


def parse_order_status(raw):
    """Read a stored status. NULL means the column default ('pending')."""
    value = str(raw or OrderStatus.PENDING.value).strip().lower()
    try:
        return OrderStatus(value)
    except ValueError:
        raise InconsistentState(f"unknown cerafica order status {raw!r}") from None


def derive_order_stage(status, shipped_at, ugc_requested_at):
    status = parse_order_status(status)
    shipped = bool(shipped_at)
    ugc = bool(ugc_requested_at)
    if status is OrderStatus.PENDING:
        if shipped or ugc:
            raise InconsistentState("cerafica order is pending but has shipping/UGC timestamps")
        return OrderStage.PENDING
    if ugc and not shipped:
        raise InconsistentState("cerafica order has a UGC request but was never shipped")
    if ugc:
        return OrderStage.UGC_REQUESTED
    if shipped:
        return OrderStage.SHIPPED
    return OrderStage.PAID


def next_order_stage(current, event):
    event = OrderEvent(event)
    source, target = ORDER_TRANSITIONS[event]
    if current is not source:
        raise IllegalTransition(f"cerafica order: cannot apply {event.value} from {current.value}")
    return target


# ── Cerafica waitlist entry (postgres cerafica_waitlist.notified_at) ──────────
#
#   WAITING ──notified (email actually sent)──▶ NOTIFIED
class WaitlistStage(str, Enum):
    WAITING = "waiting"
    NOTIFIED = "notified"


def derive_waitlist_stage(notified_at):
    return WaitlistStage.NOTIFIED if notified_at else WaitlistStage.WAITING


def next_waitlist_stage(current, email_sent):
    if current is not WaitlistStage.WAITING:
        raise IllegalTransition("cerafica waitlist: entry was already notified")
    if not email_sent:
        raise IllegalTransition("cerafica waitlist: cannot mark notified without a sent email")
    return WaitlistStage.NOTIFIED


# ── Cerafica blog post publication (postgres cerafica_blog_posts.published) ───
#
#   DRAFT ──publish──▶ PUBLISHED      (regenerating content never unpublishes)
#     ⟲ save draft       ⟲ save / publish
class PublicationState(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"


def derive_publication_state(published):
    return PublicationState.PUBLISHED if published else PublicationState.DRAFT


def next_publication_state(current, publish):
    """current is None for a post that does not exist yet."""
    if current is PublicationState.PUBLISHED or publish:
        return PublicationState.PUBLISHED
    return PublicationState.DRAFT


def record_form_submission(kind, payload):
    entry = {
        "kind": kind,
        "created_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    path = app.config.get("FORM_SUBMISSION_LOG_PATH")
    if not path:
        return
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def deliver_form_email(kind, msg, fallback_payload):
    try:
        with smtplib.SMTP(app.config["SMTP_HOST"], app.config["SMTP_PORT"]) as server:
            server.send_message(msg)
        return "email"
    except OSError as e:
        record_form_submission(kind, {**fallback_payload, "delivery_error": str(e)})
        print(f"[FORM_FALLBACK] {kind} recorded locally after SMTP error: {type(e).__name__}")
        return "local_log"

PUBLIC_PAGE_CACHE = {}
PUBLIC_CACHE_EXCLUDED_PREFIXES = ("/api/", "/webhook/", "/static/")


def public_cache_key():
    if request.method != "GET" or request.query_string:
        return None
    path = request.path or "/"
    if any(path.startswith(prefix) for prefix in PUBLIC_CACHE_EXCLUDED_PREFIXES):
        return None
    representation = "markdown" if "text/markdown" in request.headers.get("Accept", "").lower() else "html"
    return f"{path}::{representation}"


@app.before_request
def serve_public_page_cache():
    key = public_cache_key()
    if not key or key not in PUBLIC_PAGE_CACHE:
        return None
    cached = PUBLIC_PAGE_CACHE[key]
    return Response(cached["body"], status=cached["status"], headers=cached["headers"])


@app.after_request
def add_security_headers(response):
    for header, value in SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    key = public_cache_key()
    if key and response.status_code == 200 and not response.direct_passthrough:
        content_type = response.headers.get("Content-Type", "")
        if any(kind in content_type for kind in ("text/html", "text/plain", "application/json", "application/xml", "text/xml", "application/rss+xml")):
            PUBLIC_PAGE_CACHE[key] = {
                "status": response.status_code,
                "headers": [(name, value) for name, value in response.headers.items()],
                "body": response.get_data(),
            }
    return response


@app.errorhandler(RequestEntityTooLarge)
def request_entity_too_large(_error):
    return jsonify({"error": "Payload too large"}), 413


def admin_api_gate():
    token = app.config.get("ADMIN_API_TOKEN", "")
    if not token:
        return jsonify({"error": "Not found"}), 404
    if request.headers.get("Authorization", "") != f"Bearer {token}":
        return jsonify({"error": "Forbidden"}), 403
    return None


def render_template_file(template_name, **context):
    path = os.path.join(BASE_DIR, "templates", template_name)
    with open(path, encoding="utf-8") as f:
        return render_template_string(f.read(), **context)


def plain_text(value):
    text = re.sub(r"<[^>]+>", " ", value)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def rss_date(value):
    return format_datetime(datetime.fromisoformat(value).replace(tzinfo=UTC))


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_text_field(value, limit=500):
    text = str(value or "").replace("\x00", " ").strip()
    text = re.sub(r"\s+", " ", text)
    return text[:limit]


def current_timestamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


def newsletter_db_path():
    path = app.config["NEWSLETTER_DB_PATH"]
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


def newsletter_connect():
    conn = sqlite3.connect(newsletter_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS newsletter_subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL DEFAULT '',
            interest TEXT NOT NULL DEFAULT '',
            source_page TEXT NOT NULL DEFAULT '',
            consent_status TEXT NOT NULL DEFAULT 'subscribed',
            unsubscribe_token TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            user_agent TEXT NOT NULL DEFAULT '',
            remote_addr TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.commit()
    return conn


def newsletter_unsubscribe_token(email):
    secret = app.config.get("NEWSLETTER_UNSUBSCRIBE_SECRET", "")
    if secret:
        digest = hmac.new(secret.encode("utf-8"), email.encode("utf-8"), hashlib.sha256).hexdigest()
        return digest[:48]
    return secrets.token_urlsafe(32)


def newsletter_unsubscribe_url(token):
    base_url = app.config.get("NEWSLETTER_PUBLIC_BASE_URL", CANONICAL_BASE).rstrip("/")
    return f"{base_url}/api/newsletter/unsubscribe?token={quote(token)}"


def newsletter_request_data():
    if request.is_json:
        return request.get_json(silent=True) or {}
    return request.form.to_dict()


def request_payload_data():
    # A JSON body can be a list, a number or a bare string. Only an object has
    # fields, so anything else is treated as an empty submission.
    if request.is_json:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}
    return request.form.to_dict()


def form_text(data, key):
    # A browser form only ever sends text. A JSON client can send a number, a
    # list or an object in the same field; that is "not given", not a crash.
    value = data.get(key)
    return value.strip() if isinstance(value, str) else ""


def newsletter_remote_addr():
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return clean_text_field(forwarded.split(",", 1)[0], 80)
    return clean_text_field(request.remote_addr or "", 80)


def newsletter_row_dict(row):
    return {
        "email": row["email"],
        "name": row["name"],
        "interest": row["interest"],
        "source_page": row["source_page"],
        "consent_status": row["consent_status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def upsert_newsletter_subscriber(data):
    email = clean_text_field(data.get("email"), 254).lower()
    name = clean_text_field(data.get("name"), 120)
    interest = clean_text_field(data.get("interest"), 1000)
    source_page = clean_text_field(data.get("source_page") or request.referrer or "/", 240)
    token = newsletter_unsubscribe_token(email)
    now = current_timestamp()
    # SUBSCRIBE lands on the same state from every source (incl. a new row),
    # so the upsert needs no read-before-write.
    consent = next_newsletter_consent(None, NewsletterEvent.SUBSCRIBE).value

    conn = newsletter_connect()
    try:
        conn.execute("""
            INSERT INTO newsletter_subscribers (
                email, name, interest, source_page, consent_status, unsubscribe_token,
                created_at, updated_at, user_agent, remote_addr
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(email) DO UPDATE SET
                name = excluded.name,
                interest = excluded.interest,
                source_page = excluded.source_page,
                consent_status = excluded.consent_status,
                unsubscribe_token = excluded.unsubscribe_token,
                updated_at = excluded.updated_at,
                user_agent = excluded.user_agent,
                remote_addr = excluded.remote_addr
        """, (
            email,
            name,
            interest,
            source_page,
            consent,
            token,
            now,
            now,
            clean_text_field(request.headers.get("User-Agent"), 240),
            newsletter_remote_addr(),
        ))
        conn.commit()
        row = conn.execute(
            "SELECT * FROM newsletter_subscribers WHERE email = ?",
            (email,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def send_newsletter_notification(row):
    recipient = app.config.get("CONTACT_TO", "")
    if not recipient:
        return
    msg = EmailMessage()
    msg["Subject"] = f"KyaniteLabs newsletter signup: {row['email']}"
    msg["From"] = app.config["SMTP_FROM"]
    msg["To"] = recipient
    msg.set_content(
        "New Kyanite Build Notes signup\n\n"
        f"Email: {row['email']}\n"
        f"Name: {row['name'] or '-'}\n"
        f"Interest: {row['interest'] or '-'}\n"
        f"Source: {row['source_page'] or '-'}\n"
        f"Status: {row['consent_status']}\n"
        f"Unsubscribe: {newsletter_unsubscribe_url(row['unsubscribe_token'])}\n"
    )
    with smtplib.SMTP(app.config["SMTP_HOST"], app.config["SMTP_PORT"]) as server:
        server.send_message(msg)


def newsletter_response_page(title, message, status=200):
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <title>{html_lib.escape(title)} | KyaniteLabs</title>
  <link rel="stylesheet" href="/static/css/kyanite-system.css">
</head>
<body>
  <main class="page-hero">
    <div class="container page-hero-inner">
      <div class="eyebrow">Kyanite Build Notes</div>
      <h1>{html_lib.escape(title)}</h1>
      <p class="lead">{html_lib.escape(message)}</p>
      <div class="button-row">
        <a class="btn btn-secondary" href="/">Back to KyaniteLabs</a>
      </div>
    </div>
  </main>
</body>
</html>"""
    return Response(html, status=status, mimetype="text/html")

HERMES_PLUGINS = [
    {"name": "Kinocut", "slug": "kinocut", "tag": "Video",
     "line": "Local video editing for your agent: trim, caption, reformat and check quality with FFmpeg.",
     "repo": "https://github.com/KyaniteLabs/kinocut"},
    {"name": "Epoch", "slug": "epoch", "tag": "Estimates",
     "line": "Calibrated time estimates on the Kanban board. Each finished run feeds the next estimate.",
     "repo": "https://github.com/KyaniteLabs/Epoch"},
    {"name": "UNBL0CK", "slug": "unbl0ck", "tag": "Attention",
     "line": "One queue of everything blocked on you: agent prompts, blocked cards and chats that ask you something.",
     "repo": "https://github.com/KyaniteLabs/unbl0ck"},
    {"name": "AG4TE", "slug": "ag4te", "tag": "Git history",
     "line": "Read a repo's git history as strata in Hermes Desktop: eras, hotspots, people, agents and bots.",
     "repo": "https://github.com/KyaniteLabs/ag4te"},
    {"name": "Selenite", "slug": "selenite", "tag": "Friction",
     "line": "Takes friction off the person: flags steps, waits and checks that don't earn their cost to you.",
     "repo": "https://github.com/KyaniteLabs/selenite"},
    {"name": "Innerscape", "slug": "innerscape", "tag": "Check-ins",
     "line": "Gentle check-ins, journaling and an unstuck coach. Nothing is saved until you approve the exact text.",
     "repo": "https://github.com/KyaniteLabs/Innerscape"},
    {"name": "Iolite", "slug": "iolite", "tag": "Model choice",
     "line": "Pick the cheapest LLM that is smart enough, from a bundled 621-model catalog that works offline.",
     "repo": "https://github.com/KyaniteLabs/llm-3d-viz"},
]
for _plugin in HERMES_PLUGINS:
    _plugin["icon"] = f"/static/brand/plugins/{_plugin['slug']}-192.webp"
    _plugin["catalog"] = (
        "https://github.com/NousResearch/hermes-agent/blob/main/plugin-catalog/"
        f"{_plugin['slug']}.yaml"
    )


PUBLIC_PROJECTS = [
    {
        "name": "Sandrune",
        "url": "https://github.com/KyaniteLabs/sandrune",
        "repo": "https://github.com/KyaniteLabs/sandrune",
        "description": "Apple Silicon Linux LLM inference: Vulkan llama.cpp tuned for Mesa Honeykrisp with 1-bit Q1_0 popcount kernels, MoE batching, and zero-bounce 16 GB loading (15.53 vs 6.03 tok/s on M1 Pro Bonsai-27B). MIT.",
        "tag": "Apple Silicon LLM",
        "tile_code": "SR",
        "language": "C++ / GLSL",
        "updated": "2026-12-10",
        "image": "/static/brand/projects/sandrune-promo-hero.webp",
        "proof_role": "Proves local 27B 1-bit decoding and fast MoE/dense prefill on Apple Silicon Linux using stock Mesa 26.3.1, plus an opt-in 13-file AGX 0x6f cooperative-matrix patch.",
    },
    {
        "name": "Kinocut",
        "url": "https://kinocut.dev",
        "repo": "https://github.com/KyaniteLabs/kinocut",
        "description": "Guardrailed video editing for AI agents: MCP server, kino CLI, Video Receipts, and Hyperframes.",
        "tag": "Media MCP",
        "tile_code": "KC",
        "language": "Python",
        "updated": "2026-09-01",
        "image": "/static/brand/projects/kyanite-project-kinocut-1672x941.webp",
        "proof_role": "The flagship proof that agents can operate timelines, effects, and repeatable media pipelines.",
    },
    {
        "name": "tastecheck",
        "url": "https://kyanitelabs.github.io/tastecheck/",
        "repo": "https://github.com/KyaniteLabs/tastecheck",
        "description": "Design review skills and recorded evidence for typography, color, spacing, accessibility, interface states, and frontend ship decisions. Judgments are scoped assessments, not an effectiveness guarantee.",
        "tag": "Frontend Craft",
        "tile_code": "TC",
        "language": "Markdown",
        "updated": "2026-09-04",
        "proof_role": "The public landing page shows the review workflow and example systems; release evidence and effectiveness are separate claims.",
    },
    {
        "name": "Epoch",
        "url": "https://kyanitelabs.github.io/Epoch/",
        "repo": "https://github.com/KyaniteLabs/Epoch",
        "description": "Time estimation MCP server for PERT, COCOMO II, Monte Carlo, sprint forecasting, token-to-time mapping, cost estimation, and schedule risk tools.",
        "tag": "Estimation MCP",
        "tile_code": "EP",
        "language": "TypeScript",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-epoch-1672x941.webp",
        "proof_role": "Turns planning uncertainty into agent-callable forecasting tools.",
    },
    {
        "name": "checkyourself",
        "url": "https://kyanitelabs.github.io/checkyourself/",
        "repo": "https://github.com/KyaniteLabs/checkyourself",
        "description": "Local completion-evidence review for AI-built apps: read-only audits, verifier challenges, bounded scores, guided fixes, learning plans, CLI, and MCP. Scores do not certify production safety.",
        "tag": "Readiness Audit",
        "tile_code": "CY",
        "language": "Python",
        "updated": "2026-09-04",
        "image": "/static/brand/projects/kyanite-project-checkyourself-1672x941.webp",
        "proof_role": "Makes quality, security, and launch risk inspectable before an AI-built app ships.",
    },
    {
        "name": "DialectOS",
        "url": "https://github.com/KyaniteLabs/DialectOS",
        "description": "Spanish dialect localization MCP server and CLI across 25 regional variants with register control, structure preservation, and QA gates.",
        "tag": "Localization MCP",
        "tile_code": "DX",
        "language": "TypeScript",
        "updated": "2026-09-04",
        "image": "/static/brand/projects/kyanite-project-dialectos-1672x941.webp",
        "proof_role": "Makes Spanish launch quality inspectable instead of treating localization as generic translation.",
    },
    {
        "name": "liminal",
        "url": "https://github.com/KyaniteLabs/liminal",
        "description": "AI creative coding studio for p5.js, GLSL, Three.js, music, video, and model-agnostic generative art workflows.",
        "tag": "Creative Coding",
        "tile_code": "LM",
        "language": "TypeScript",
        "updated": "2026-09-01",
        "image": "/static/brand/projects/kyanite-project-liminal-1672x941.webp",
        "proof_role": "Shows Kyanite can build creative tools where agents touch code, shaders, media, and taste.",
    },
    {
        "name": "liminal-sites",
        "url": "https://github.com/KyaniteLabs/liminal-sites",
        "description": "Site surfaces and public faces for the Liminal / Sinter stack, focused on shipping Liminal product sites.",
        "tag": "Living Websites",
        "tile_code": "LS",
        "language": "TypeScript",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-liminal-sites-1672x941.webp",
        "proof_role": "Proves the website itself can evolve through constrained, inspectable design systems.",
    },
    {
        "name": "Elixis",
        "url": "https://github.com/KyaniteLabs/Elixis",
        "description": "Local-first pattern synthesis engine for identity, brand voice, design systems, naming research, and lens-specific outputs.",
        "tag": "Pattern Synthesis",
        "tile_code": "EX",
        "language": "Python",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-elixis-1672x941.webp",
        "proof_role": "Turns fuzzy identity and naming work into source-backed synthesis.",
    },
    {
        "name": "Innerscape",
        "url": "https://github.com/KyaniteLabs/Innerscape",
        "description": "Personal growth OS in TypeScript for journaling, emotional check-ins, habits, goals, tasks, sleep logs, decluttering, and self-awareness workflows.",
        "tag": "Personal OS",
        "tile_code": "IN",
        "language": "TypeScript",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-innerscape-1672x941.webp",
        "proof_role": "Shows the same build-and-implementation pattern applied to intimate, data-rich workflows.",
    },
    {
        "name": "devarch-framework",
        "url": "https://github.com/KyaniteLabs/devarch-framework",
        "description": "Git repository archaeology framework for mining commit history, detecting signals, running 6 analysis vectors, and generating engineering reports.",
        "tag": "Repo Intelligence",
        "tile_code": "DF",
        "language": "Python",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-devarch-framework-1672x941.webp",
        "proof_role": "Shows Kyanite can turn development history into evidence, not vibes.",
    },
    {
        "name": "Dev Learning Archaeologist",
        "url": "https://github.com/simongonzalezdc/dev-learning-archaeologist",
        "description": "Forensic git-history learning diagnostic for AI-assisted developers that turns commit history into evidence-backed study plans and HTML reports.",
        "tag": "Learning Diagnostics",
        "tile_code": "DA",
        "language": "JavaScript",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-dev-learning-archaeologist-1672x941.webp",
        "proof_role": "Turns repo behavior into a readable diagnostic artifact.",
    },
    {
        "name": "achiote-food-memory-researcher",
        "url": "https://github.com/simongonzalezdc/achiote-food-memory-researcher",
        "description": "Folder-based AI food-memory researcher for investigating half-remembered family dishes from sound-alikes, smells, colors, and cultural memory.",
        "tag": "Food Memory",
        "tile_code": "AC",
        "language": "Claude Project",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-achiote-food-memory-1672x941.webp",
        "proof_role": "Extends Kyanite's evidence style into cultural memory and research assistants.",
    },
    {
        "name": "unstuck-coach",
        "url": "https://github.com/simongonzalezdc/unstuck-coach",
        "description": "Executive-function accessibility coach that turns a messy stuck point into one humane next move.",
        "tag": "Executive Function",
        "tile_code": "UC",
        "language": "CSS",
        "updated": "2026-09-01",
        "image": "/static/brand/projects/kyanite-project-unstuck-coach-1672x941.webp",
        "proof_role": "Applies agentic tooling to accessibility, pacing, and human next-step design.",
    },
    {
        "name": "tradesflow",
        "url": "https://github.com/simongonzalezdc/tradesflow",
        "description": "Portfolio prototype for asset-heavy field-service operators: equipment records, service notes, deficiencies, scheduling, and billing handoffs.",
        "tag": "Field Operations",
        "tile_code": "TF",
        "language": "TypeScript",
        "updated": "2026-09-01",
        "image": "/static/brand/projects/kyanite-project-tradesflow-1672x941.webp",
        "proof_role": "Shows implementation thinking for real-world operators with assets, visits, and billing handoffs.",
    },
    {
        "name": "healthadvocate",
        "url": "https://github.com/simongonzalezdc/healthadvocate",
        "description": "FastAPI health advocacy web app for patient tooling, local LLM exploration, and medical NLP workflows.",
        "tag": "Health Advocacy",
        "tile_code": "HA",
        "language": "Python",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-healthadvocate-1672x941.webp",
        "proof_role": "Explores private, local-first health tooling without treating care context as generic chat.",
    },
    {
        "name": "openglaze",
        "url": "https://github.com/KyaniteLabs/openglaze",
        "description": "Free open-source ceramic glaze calculator, UMF analyzer, CTE estimator, recipe manager, and studio tool for potters and ceramic artists.",
        "tag": "Domain Software",
        "tile_code": "OG",
        "language": "Python",
        "updated": "2026-09-02",
        "image": "/static/brand/projects/kyanite-project-openglaze-1672x941.webp",
        "proof_role": "Proves Kyanite can ship useful software outside the generic AI-tool bubble.",
    },
]

SHOP_SKIP_URLS = {
    "https://github.com/KyaniteLabs/liminal",
    "https://github.com/KyaniteLabs/liminal-sites",
}
SHOP_SITE_URLS = {
    "tastecheck": "https://kyanitelabs.github.io/tastecheck/",
    "epoch": "https://kyanitelabs.github.io/Epoch/",
    "checkyourself": "https://kyanitelabs.github.io/checkyourself/",
    "elixis": "https://kyanitelabs.github.io/Elixis/",
    "openglaze": "https://kyanitelabs.github.io/openglaze/",
    "unstuck-coach": "https://unstuck.kyanitelabs.tech/",
}
SPONSORS_URL = "https://github.com/sponsors/KyaniteLabs"


def shop_tool_slug(name):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", name.strip().lower())).strip("-")


def build_shop_tools():
    tools = {}
    for project in PUBLIC_PROJECTS:
        if project["url"] in SHOP_SKIP_URLS:
            continue
        slug = shop_tool_slug(project["name"])
        folded = re.sub(r"[^a-z0-9]+", "", project["name"].lower())
        if folded.startswith("resonant") or "gift" in folded:
            continue
        if slug in tools:
            raise RuntimeError(f"shop tool slug collision: {slug}")
        tools[slug] = {
            "slug": slug,
            "name": project["name"],
            "description": project["description"],
            "category": project["tag"],
            "url": SHOP_SITE_URLS.get(slug, project["url"]),
            "repo": project.get("repo") or project["url"],
            "image": project.get("image"),
            "tile_code": project["tile_code"],
        }
    return tools


SHOP_TOOLS = build_shop_tools()

BLOG_POSTS = [
    {
        "slug": "sandrune-apple-silicon-linux",
        "title": "Sandrune: Running a 27B 1-Bit LLM at 15.5 tok/s on a 16 GB MacBook Pro Under Linux",
        "category": "Systems / Apple Silicon Linux",
        "date": "2026-12-10",
        "date_modified": "2026-12-10",
        "read_time": "10 min",
        "primary_keyword": "Apple Silicon Linux Vulkan LLM inference",
        "seo_title": "Sandrune: 27B 1-Bit LLM at 15.5 tok/s on a 16 GB MacBook Pro Under Linux",
        "meta_description": "How Sandrune reaches 15.53 tok/s on Bonsai-27B 1-bit on a 16 GB M1 Pro under Asahi/Omarchy Linux (2.58x upstream llama.cpp) with MIT Vulkan kernels.",
        "excerpt": "Bit-plane popcount kernels, MoE expert batching, zero-bounce 16 GB unified memory, an opt-in 13-file Mesa AGX 0x6f matrix patch, and five dead ends that lost on real M1 Pro silicon.",
        "og_image": "https://kyanitelabs.tech/static/brand/projects/sandrune-og-1200x630.png",
        "author_name": "Simon Gonzalez De Cruz",
        "author_type": "Person",
        "author_url": "https://kyanitelabs.tech/about",
        "language": "en",
        "body": """
<p><img src="/static/brand/projects/sandrune-hero.webp" alt="Sandrune by KyaniteLabs: Fast local Vulkan LLM inference on Apple Silicon Linux" width="1600" height="720" style="width:100%;height:auto;border-radius:12px;margin:0 0 24px;"></p>
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> &middot; 2026-12-10 &middot; <a href="https://github.com/KyaniteLabs/sandrune" rel="noopener">github.com/KyaniteLabs/sandrune</a> (<a href="https://github.com/KyaniteLabs/sandrune/releases/tag/v0.4.0" rel="noopener">v0.4.0, MIT</a>)</small></p>
<p>A 27-billion-parameter language model now decodes at <strong>15.53 tokens per second</strong> on my 2021 16 GB M1 Pro MacBook Pro running Linux.</p>
<p>It runs on Asahi and Omarchy Linux over stock <code>Mesa 26.3.1</code> Honeykrisp Vulkan. No macOS, no Metal, no MLX, and no kernel or driver patches.</p>
<p>On the exact same laptop, unmodified upstream <code>ggml-org/llama.cpp</code> (<code>03ab4fa</code>) runs the same 1-bit model (<a href="https://huggingface.co/prism-ml/Bonsai-27B-gguf" rel="noopener"><code>prism-ml/Bonsai-27B-gguf</code></a>, <code>Bonsai-27B-Q1_0.gguf</code>, 3.53 GiB) at <strong>6.03 tok/s</strong>. The custom Vulkan kernels in <a href="https://github.com/KyaniteLabs/sandrune/releases/tag/v0.4.0" rel="noopener"><strong>Sandrune v0.4.0</strong></a> (MIT) push decode to <strong>15.53 tok/s</strong> (<code>2.58x</code>). Sixteen-token prompt prefill jumps from <strong>5.65 to 33.27 tok/s</strong> (<code>5.89x</code>), and 512-token prefill climbs from <strong>24.95 to 50.52 tok/s</strong> (<code>2.02x</code>). Greedy 64-token output matches the FP32 dequant fallback bit for bit.</p>
<p>The code is MIT-licensed at <a href="https://github.com/KyaniteLabs/sandrune" rel="noopener">github.com/KyaniteLabs/sandrune</a>. Below are the kernels that worked on Apple AGX hardware, the five ideas that lost to the stopwatch, and what is left for <code>v0.5</code>.</p>
<p><img src="/static/brand/projects/sandrune-promo-hero.webp" alt="Sandrune 0.4 benchmark summary on Apple M1 Pro 16 GB Linux: 2.58x decode, 5.89x pp16, 3.43x MoE, 0 MiB page-cache bloat" width="1600" height="900" loading="lazy" style="width:100%;height:auto;border-radius:12px;margin:20px 0;"></p>

<h2>Why Apple Silicon on Linux Leaves Speed on the Table</h2>
<p>Boot macOS on an M1 Pro and <code>llama.cpp</code> talks to Metal. You get Apple's hardware matrix instructions and tuned kernels right away. Install Asahi or Omarchy Linux on the same MacBook and your inference stack moves to Vulkan over Mesa's Honeykrisp driver.</p>
<p>Run <code>vulkaninfo</code> on <code>linux-asahi 7.2.12</code> with stock <code>Mesa 26.3.1-arch1.3</code> (<code>Vulkan 1.4.363</code>). The bottlenecks show up right away:</p>
<div style="overflow-x:auto;margin:20px 0;">
<table>
<thead><tr><th>Capability</th><th>Stock Asahi / Omarchy Linux (<code>Apple M1 Pro G13S C0</code>)</th><th>Practical Consequence</th></tr></thead>
<tbody>
<tr><td>Sustained UMA bandwidth</td><td><code>168.6 GB/s</code> (measured)</td><td>Plenty of memory bandwidth for fast single-stream decode</td></tr>
<tr><td>Subgroup width / TG SRAM</td><td><code>32</code> lanes / <code>32 KiB</code> threadgroup memory</td><td>Native <code>bitCount()</code>, <code>subgroupBallot</code>, and <code>subgroupAdd</code> work</td></tr>
<tr><td><code>fp16</code> / <code>bf16</code> / <code>int_dot</code></td><td><code>fp16: 1</code>, <code>bf16: 0</code>, <code>int_dot: 0</code></td><td>No Vulkan integer dot-product extension</td></tr>
<tr><td>Matrix cores (<code>VK_KHR_cooperative_matrix</code>)</td><td><code>none</code> in stock <code>Mesa 26.3.1</code></td><td>Apple's <code>0x6f</code> <code>simdgroup_matrix</code> hardware sits idle during prefill</td></tr>
<tr><td>ANE &amp; AMX</td><td>No Linux ANE driver; AMX traps <code>SIGILL</code></td><td>Compute belongs on the AGX GPU, not CPU fallback</td></tr>
<tr><td><code>VK_EXT_external_memory_host</code></td><td>Absent</td><td>Standard <code>mmap</code> / <code>read()</code> loads pin a second copy in Linux page cache</td></tr>
</tbody>
</table>
</div>
<p>Look at that last row if you own a 16 GB MacBook. Without host-memory import, loading a 9 to 11 GiB GGUF file fills both the Linux page cache and the Vulkan GPU buffer. Half your RAM vanishes into a duplicate copy of the file before the first token arrives. Then zram or the OOM killer steps in.</p>
<p>Sandrune attacks four problems on top of <code>llama.cpp</code>: 1-bit <code>Q1_0</code> popcount kernels, Honeykrisp dispatch cliffs and MoE batching, an optional 13-file Mesa <code>27.0-dev</code> patch for Apple's <code>0x6f</code> matrix units, and zero-bounce 16 GB UMA loading wrapped in an Omarchy-native Linux control plane.</p>

<h2>1. Taking 1-Bit <code>Bonsai-27B</code> from 6.03 to 15.53 tok/s (No Mesa Patch)</h2>
<p>PrismML's <code>Q1_0</code> format packs 128 1-bit weights (<code>w_i in {-1, +1}</code>) into an 18-byte block. Each block holds one FP16 scale <code>d</code> and 16 bytes (<code>4 x uint32</code>) of sign bits.</p>
<p>Stock Vulkan <code>llama.cpp</code> unpacks those bits into floats on the fly inside a generic matvec shader. On my M1 Pro, that caps <code>Bonsai-27B-Q1_0</code> decode at <strong>6.03 tok/s</strong>. Running the same model on 8 CPU cores with NEON is faster (<code>6.70 tok/s</code>).</p>
<p>You do not need <code>int_dot</code> or matrix cores to fix 1-bit math on AGX. Apple's shader cores execute <code>bitCount()</code> (<code>popcnt</code>) in a single cycle.</p>

<h3>Zero-<code>pcw</code> Two's-Complement Bit-Plane Popcount</h3>
<p>Take a weight vector <code>w in {-1, +1}^N</code> stored as bitmask <code>W</code>, where <code>1</code> means <code>+1</code> and <code>0</code> means <code>-1</code>. Quantize each 128-element activation block <code>x</code> into signed <code>B</code>-bit two's-complement integers (<code>B = 8</code> by default), then split it into <code>B</code> bit-planes <code>X_0 ... X_{B-1}</code>.</p>
<p>For any bit-plane <code>b</code>, the inner product with <code>w</code> is:</p>
<pre><code>dot(w, X_b) = 2 * bitCount(W &amp; X_b) - bitCount(X_b)</code></pre>
<p>Notice what disappeared: <code>bitCount(W)</code>. Standard unsigned bit-plane kernels track a separate weight popcount (<code>pcw</code>) and subtract it on every block. Here, <code>quantize_q1_0_planes.comp</code> collapses the <code>popcnt(X_b)</code> terms across all planes into one precomputed activation sum <code>sq</code> during symmetric <code>[-127, 127]</code> quantization. That keeps the inner loops in <code>mul_mat_vec_q1_0_pc.comp</code> and <code>mul_mm_q1_0_pc.comp</code> tight.</p>
<p>Summing across all <code>B</code> planes (with the sign plane <code>b = B - 1</code> negated) is exact in integer math:</p>
<pre><code>dot(w, x_q) = sum_{b=0..B-2} (1 &lt;&lt; b) * dot(w, X_b) - (1 &lt;&lt; (B-1)) * dot(w, X_{B-1})</code></pre>

<h3>144-Byte Superblock SoA (<code>SB8</code>)</h3>
<p>One hardware quirk stayed in the way. A single <code>Q1_0</code> block is 18 bytes, so every odd block breaks 16-byte vector load alignment. Eight consecutive blocks (<code>1,024</code> weights) take <strong>144 bytes</strong>, and <code>144 mod 16 == 0</code>.</p>
<p>When Sandrune uploads <code>Q1_0</code> tensors whose row width is a multiple of 1,024, it repacks them into 8-block Structure-of-Arrays superblocks. Eight FP16 scales sit together (<code>16 B</code>), followed by 32 contiguous <code>uint32</code> weight words (<code>128 B</code>). Every inner-loop weight fetch turns into one coalesced 128-bit <code>uvec4</code> load.</p>

<h3>Measured Results (<code>Apple MacBook Pro 14" M1 Pro</code>, <code>-r 3</code>)</h3>
<p>Instrument: <code>llama-bench -m Bonsai-27B-Q1_0.gguf -ngl 99 -fa 1 -p 16,512 -n 64 -r 3</code> on <code>Apple M1 Pro (G13S C0)</code>, <code>15.3 GiB</code> UMA, <code>Linux 7.2.12-3-1-ARCH</code>, <code>Mesa 26.3.1-arch1.3</code>.</p>
<div style="overflow-x:auto;margin:20px 0;">
<table>
<thead><tr><th>Workload</th><th>Upstream <code>llama.cpp</code> (<code>03ab4fa</code>)</th><th>Same Binary, Kernels Off (<code>--compare-stock</code>)</th><th>Sandrune <code>0.4</code> (<code>Mesa 26.3.1</code>)</th><th>Speedup vs Upstream</th></tr></thead>
<tbody>
<tr><td><code>Bonsai-27B-Q1_0</code> (<code>tg64</code>)</td><td><code>6.03 &plusmn; 0.02 t/s</code></td><td><code>4.10 &plusmn; 0.02 t/s</code> <em>(4.64 popcnt off only)</em></td><td><strong><code>15.53 &plusmn; 0.03 t/s</code></strong></td><td><strong><code>2.58x</code></strong> (<code>3.79x</code> vs kernels off)</td></tr>
<tr><td><code>Bonsai-27B-Q1_0</code> (<code>pp16</code>)</td><td><code>5.65 &plusmn; 0.01 t/s</code></td><td><code>5.63 &plusmn; 0.02 t/s</code> <em>(16.79 popcnt off only)</em></td><td><strong><code>33.27 &plusmn; 0.04 t/s</code></strong></td><td><strong><code>5.89x</code></strong></td></tr>
<tr><td><code>Bonsai-27B-Q1_0</code> (<code>pp512</code>)</td><td><code>24.95 &plusmn; 0.02 t/s</code></td><td><code>24.95 &plusmn; 0.01 t/s</code></td><td><strong><code>50.52 &plusmn; 0.06 t/s</code></strong></td><td><strong><code>2.02x</code></strong></td></tr>
</tbody>
</table>
</div>
<p>At the isolated <code>MUL_MAT</code> matvec level (<code>4096 x 1 x 14336</code>), default <code>B=8</code> runs in <strong><code>127.72 us</code></strong> (<code>919.5 GFLOPS</code>), <strong><code>5.22x</code></strong> faster than the <code>667.32 us</code> FP32 dequant baseline. Opt-in <code>GGML_VK_Q1_0_BITS=6</code> hits <code>120.43 us</code> (<code>5.54x</code>), and <code>B=4</code> hits <strong><code>116.14 us</code></strong> (<code>1.01 TFLOPS</code>, <strong><code>5.75x</code></strong>). Lowering <code>B</code> trades activation precision for extra matvec throughput, so benchmark KL-divergence on your target model before turning it down.</p>
<p><strong>Why <code>--compare-stock</code> shows <code>4.10 t/s</code> while upstream shows <code>6.03 t/s</code>:</strong> <code>--compare-stock</code> turns off all Sandrune kernels and Honeykrisp dispatch tuning inside the same binary (<code>4.10 t/s</code>, or <code>4.64 t/s</code> with only <code>Q1_0</code> popcount off). Unmodified upstream <code>ggml-org/llama.cpp</code> (<code>03ab4fa</code>) runs its own scalar <code>Q1_0</code> Vulkan path at <code>6.03 &plusmn; 0.02 t/s</code>. Every headline speedup here compares against unmodified upstream <code>03ab4fa</code>.</p>
<p><strong>Output parity:</strong> Running <code>llama-completion</code> on <code>Bonsai-27B-Q1_0</code> (<code>--temp 0 --seed 42 -n 64</code>) produces <strong>100% bit-identical 64-token output</strong> (<code>sha256: ddfce75bbc52c03731718c402ba5199bd1d61df4bc6dcd8f760ff9e68174ed5e</code>) between default Sandrune <code>B=8</code> and the FP32 dequant fallback (<code>GGML_VK_DISABLE_Q1_0_POPCNT=1</code>). A full WikiText-2 KL-divergence sweep is planned for <code>v0.5</code>.</p>

<h2>2. Five Dead Ends That Lost (And Stayed Dead)</h2>
<p>Half the point of kernel work on a young Vulkan driver is publishing the ideas that sounded clever and lost to the clock.</p>

<h3>The 4-bit lookup table (<code>T-MAC</code> / <code>LUT4</code>) that almost shipped</h3>
<p>Precomputing 16-entry 4-bit lookup tables in AGX's <code>32 KiB</code> threadgroup SRAM beat FP32 dequant by <strong><code>2.27x</code></strong> (<code>294.51 us</code> vs <code>667.32 us</code>). I was ready to ship it.</p>
<p>Then plain bit-plane <code>bitCount()</code> beat the table by another <strong><code>2.31x</code></strong> (<code>127.72 us</code> vs <code>294.51 us</code>). On AGX, <code>bitCount()</code> is single-cycle ALU work, while random 4-bit table reads across 32 SIMD lanes stall on threadgroup bank conflicts. The LUT4 kernel stayed opt-in (<code>GGML_VK_Q1_0_LUT4=1</code>), never default.</p>

<h3>Pure-FP16 sign-select <code>Q1_0</code> (<code>2.15x</code> slower, deleted)</h3>
<p>Branchless FP16 sign selection (<code>mul_mm_q1_0_f16</code>) ran at <code>18.80 t/s</code> (<code>pp16</code>) and <code>25.56 t/s</code> (<code>pp512</code>) on <code>Bonsai-27B-Q1_0</code>. That was <code>2.15x</code> slower than bit-plane popcount in the same paired run. I deleted it.</p>

<h3><code>GGML_VK_PERF_LOGGER</code> timing distortion</h3>
<p><code>llama.cpp</code>'s built-in per-op Vulkan logger inserts synchronization barriers between dispatches. One tuning pass (<code>rms_subgroups</code> + <code>gdn_packed_rows</code>) reported a <code>-22.4%</code> drop in <code>GATED_DELTA_NET</code> op time under the logger, while real wall-time decode only improved <code>+2.3%</code> (<code>-1.64 ms/tok</code>).</p>
<p>That mismatch pushed me to build <code>SANDRUNE_PROF=1</code> on concurrent GPU <code>vkCmdWriteTimestamp</code> query pools (<code>GGML_VK_PERF_LOGGER_CONCURRENT</code>) plus <code>VK_KHR_pipeline_executable_properties</code>, with no per-op host sync.</p>

<h3>The <code>q4_K</code> <code>nr=2</code> register spill regression (<code>-10.3%</code>)</h3>
<p>Applying <code>nr=2</code> multi-row matvec to <code>q4_K</code> spiked AGX register pressure and slowed <code>q4_K</code> matvec from <code>399.40 us</code> stock to <code>445.29 us</code>. Reverting <code>q4_K</code> to <code>nr=1, mult=4</code> recovered the loss (<code>398.76 us</code> vs <code>402.25 us</code> stock in the final shootout).</p>

<h3>70/30 GPU+CPU UMA splitting</h3>
<p>Splitting layers across GPU and CPU on unified memory sounds tempting until Amdahl's law shows up. With CPU NEON stuck at <code>6.70 t/s</code>, moving 30% of layers onto CPU drags every token behind the slower CPU stage.</p>

<h2>3. Fixing Honeykrisp Dispatch Cliffs and MoE Batching (<code>3.43x</code>)</h2>
<p>Profiling dense and MoE models turned up two hardcoded configuration cliffs in upstream <code>ggml-vulkan</code> for Honeykrisp:</p>
<ul>
<li><code>mul_mat_s = false</code> forced short dense prompts (<code>pp16</code>) onto <code>BN=64</code> medium tiles. On a 4B dense model, that created a <strong><code>4.8x</code></strong> cliff (<code>26.44 t/s</code> <code>pp16</code> vs <code>126.53 t/s</code> <code>pp512</code>).</li>
<li><code>mul_mat_id_s = false</code> hit Mixture-of-Experts (<code>MUL_MAT_ID</code>) even harder. When an 8B MoE averaged ~2 tokens per active expert on a <code>BN=64</code> tile, <strong><code>96.9%</code></strong> (<code>62 / 64</code>) of the tile was wasted (<code>27.24 t/s</code> <code>pp16</code> vs <code>277.68 t/s</code> <code>pp512</code>, a <strong><code>10.2x</code></strong> cliff).</li>
</ul>
<p>Sandrune fixes Honeykrisp tile selection in four ways. It enables <code>mul_mat_s</code> and <code>mul_mat_id_s</code> on <code>VK_DRIVER_ID_MESA_HONEYKRISP</code>. It picks <code>MUL_MAT_ID</code> tiles using <strong>average tokens per expert</strong> (<code>tpe = ceil(nei0 * nei1 / n_as)</code>) instead of raw total batch tokens. It turns on <code>MMID_BATCH</code> (<code>group_experts_small</code>) with a 4-warp 128-thread <code>64x16</code> <code>s_warptile</code> and Honeykrisp <code>prefer_f16_b</code> (<code>+6.3%</code>).</p>
<p>It also extends <code>agx_sg_mult = 4</code> and multi-subgroup tuning to more quantized matvec families: <strong><code>nvfp4</code> <code>+14.2%</code></strong> (<code>1,222.01 -&gt; 1,070.32 us</code>) and <strong><code>tq1_0</code> BitNet b1.58 <code>+13.5%</code></strong> (<code>888.69 -&gt; 783.20 us</code>). Meanwhile <strong><code>q6_K</code></strong> edges up <code>+1.5%</code> (<code>438.17 -&gt; 431.62 us</code>) to <strong><code>111.7 GB/s</code></strong>, or <code>66.3%</code> of my M1 Pro's <code>168.6 GB/s</code> bus.</p>
<p>On <code>q4_K</code> MoE <code>MUL_MAT_ID</code>:</p>
<div style="overflow-x:auto;margin:20px 0;">
<table>
<thead><tr><th>Shape (<code>n_mats</code>, <code>n</code>)</th><th>Workload</th><th>Baseline</th><th>Sandrune <code>0.4</code></th><th>Speedup / Throughput</th></tr></thead>
<tbody>
<tr><td><code>32 x 8</code></td><td>Speculative / MTP verify</td><td><code>2,964.6 us</code></td><td><strong><code>863.7 us</code></strong> (<code>272.0 GFLOPS</code>)</td><td><strong><code>3.43x</code></strong></td></tr>
<tr><td><code>128 x 128</code></td><td>MoE <code>-ub 128</code> prefill</td><td><code>23.79 ms</code></td><td><strong><code>12.62 ms</code></strong> (<code>255.3 GFLOPS</code>)</td><td><strong><code>1.88x</code></strong></td></tr>
<tr><td><code>128 x 256</code></td><td>MoE batched prefill</td><td><code>24.30 ms</code></td><td><strong><code>13.36 ms</code></strong> (<code>482.1 GFLOPS</code>)</td><td><strong><code>1.82x</code></strong></td></tr>
<tr><td><code>128 x 512</code></td><td>High-batch MoE prefill</td><td>n/a</td><td><strong><code>22.76 ms</code></strong></td><td><strong><code>566.1 GFLOPS</code></strong></td></tr>
</tbody>
</table>
</div>

<h2>4. Driving Apple's <code>0x6f</code> Matrix Units (<code>--coopmat</code>, <code>+92.3%</code> Dense Prefill)</h2>
<p>First, credit to the people who built the foundation. Sandrune makes <strong>zero "first" claims</strong>:</p>
<ul>
<li><a href="https://github.com/dougallj/applegpu" rel="noopener"><code>dougallj/applegpu</code></a> reverse-engineered Apple's AGX ISA and documented the <code>0x6f</code> <code>simdgroup_matrix</code> encoding and lane layout.</li>
<li><a href="https://github.com/netlinux-ai" rel="noopener"><code>netlinux-ai</code></a>, <a href="https://x.com/JoshuaSWarren" rel="noopener"><code>@JoshuaSWarren</code></a>, and <a href="https://github.com/omacom/mesa" rel="noopener"><code>omacom/mesa</code></a> had <code>VK_KHR_cooperative_matrix</code> working in Honeykrisp before me.</li>
<li><a href="https://asahilinux.org/" rel="noopener">Asahi Linux</a> and <a href="https://gitlab.freedesktop.org/mesa/mesa" rel="noopener">Mesa Honeykrisp</a> contributors built the open-source AGX Vulkan 1.4 stack.</li>
</ul>
<p>Sandrune includes a self-contained <strong>13-file Mesa <code>27.0-dev</code> patch</strong> (<code>docs/sandrune/patches/mesa-honeykrisp-coopmat-rfc.patch</code>, <code>+543/-5</code> lines). You build it into a separate user prefix (<code>~/.local/opt/mesa-hk-coopmat</code>) and enable it per process with <code>VK_DRIVER_FILES</code> and <code>HK_ENABLE_COOPMAT=1</code>. System <code>/usr</code> Mesa stays untouched. Note that this is packaging separation only, not a security sandbox: both ICDs still run under your user UID and <code>/dev/dri/renderD*</code>.</p>
<p>One compiler bug took real digging on <code>MUL_MAT_ID f32 n=129</code> and <code>FLASH_ATTN_EXT q4_0/hsk=96</code>. Under heavy register pressure, AGX's register allocator could mark a last-used input <code>A</code> or <code>B</code> as dead early and assign the <code>0x6f</code> destination <code>D</code> to the same register range. Adding an explicit early-kill guard in <code>agx_register_allocate.c</code> stopped the corruption while keeping in-place <code>D == C</code> accumulation intact:</p>
<pre><code>is_mma &amp;&amp; (s &lt; 2 || agx_is_equiv(I-&gt;src[s], I-&gt;src[0]) || agx_is_equiv(I-&gt;src[s], I-&gt;src[1]))</code></pre>
<p>Here is what <code>0x6f</code> changes in the compiled <code>matmul_f16</code> shader on AGX (<code>VK_KHR_pipeline_executable_properties</code>):</p>
<div style="overflow-x:auto;margin:20px 0;">
<table>
<thead><tr><th>Metric</th><th>Scalar Honeykrisp</th><th>Sandrune AGX <code>0x6f</code> (<code>--coopmat</code>)</th><th>Delta</th></tr></thead>
<tbody>
<tr><td>Total AGX instructions</td><td><code>2,640</code></td><td><strong><code>1,850</code></strong></td><td><strong><code>-29.9%</code></strong></td></tr>
<tr><td>ALU instructions</td><td><code>2,133</code></td><td><strong><code>1,185</code></strong></td><td><strong><code>-44.4%</code></strong></td></tr>
<tr><td>GPRs used</td><td><code>105</code></td><td><strong><code>95</code></strong></td><td><strong><code>-9.5%</code></strong></td></tr>
<tr><td>Max occupancy (threads/core)</td><td><code>896</code></td><td><strong><code>1,024</code></strong></td><td><strong><code>+14.3%</code></strong></td></tr>
<tr><td>Register spills</td><td><code>0</code></td><td><strong><code>0</code></strong></td><td><strong><code>0</code> spills</strong></td></tr>
</tbody>
</table>
</div>
<p>End-to-end dense prefill (<code>llama-bench -ngl 99 -fa 1 -p 512 -n 0 -r 3</code>, M1 Pro <code>Vulkan0</code>):</p>
<div style="overflow-x:auto;margin:20px 0;">
<table>
<thead><tr><th>Model</th><th>Stock <code>Mesa 26.3.1</code></th><th>Sandrune <code>--coopmat</code> (<code>Mesa 27.0-dev</code>)</th><th>Speedup</th></tr></thead>
<tbody>
<tr><td><code>embeddinggemma-2-Q8_0</code> (<code>pp512</code>, <code>-r 3</code>)</td><td><code>1,416.04 &plusmn; 20.41 t/s</code></td><td><strong><code>2,723.46 &plusmn; 23.74 t/s</code></strong></td><td><strong><code>+92.3%</code></strong> (<code>1.92x</code>)</td></tr>
<tr><td><code>LFM3-Omni-2B-Q4_K_M</code> (<code>pp512</code>, <code>-r 3</code>)</td><td><code>330.74 &plusmn; 0.47 t/s</code></td><td><strong><code>504.45 &plusmn; 3.44 t/s</code></strong></td><td><strong><code>+52.5%</code></strong> (<code>1.53x</code>)</td></tr>
</tbody>
</table>
</div>
<p>Isolated <code>MUL_MAT</code> (<code>4096 x 512 x 14336</code>) hits <strong><code>1.45 TFLOPS</code></strong> on <code>q8_0</code> (<code>+49.2%</code>) and <strong><code>1.41 TFLOPS</code></strong> on <code>q4_K</code> (<code>+48.0%</code>).</p>
<p>One caveat: <code>--coopmat</code> does <strong>not</strong> speed up <code>Bonsai-27B-Q1_0</code>. Because <code>Q1_0</code> runs on integer <code>bitCount()</code> popcount shaders, <code>Bonsai-27B-Q1_0</code> with <code>--coopmat</code> measured <code>15.83 &plusmn; 0.30 t/s</code> <code>tg64</code>, within measurement noise of <code>15.53 &plusmn; 0.03 t/s</code> on stock <code>Mesa 26.3.1</code>. Skip the Mesa patch if you only want 1-bit decode.</p>

<h2>5. Surviving 16 GB Unified Memory (Zero-Bounce UMA) and Omarchy UX</h2>
<p><img src="/static/brand/projects/sandrune-promo-numbers.webp" alt="Sandrune 0.4 six verified M1 Pro receipts: 15.53 tok/s decode, 5.22x matvec, +92.3% coopmat prefill, 3.43x MoE, 0 MiB UMA bloat, 2.31x popcnt vs LUT4" width="1600" height="900" loading="lazy" style="width:100%;height:auto;border-radius:12px;margin:20px 0;"></p>
<p>On a 16 GB Linux Mac, duplicate RAM hurts worse than a 5% slower shader. I measured page-cache residency with <code>mincore()</code> on <code>LFM3-Omni-2B-Q4_K_M.gguf</code> (<code>1,048.7 MiB</code>, <code>67,117</code> 16 KiB pages) right after loading into <code>Vulkan0</code>:</p>
<ul>
<li>Stock loader (<code>SANDRUNE_DISABLE_UMA_FADVISE=1</code>) left <strong><code>7,401</code> to <code>52,416</code> of <code>67,117</code> pages</strong> (<code>115.6</code> to <code>819.0 MiB</code>) sitting in Linux page cache next to the GPU buffer.</li>
<li>Sandrune (<code>posix_fadvise(POSIX_FADV_DONTNEED)</code> across both <code>mmap</code> and <code>read()</code>, paired with <code>--load-mode dio</code>) left <strong><code>0 / 67,117</code> pages (<code>0.0 MiB</code>)</strong> cached.</li>
</ul>
<p>Cold starts also skip SPIR-V recompilation via an atomic, self-healing <code>VkPipelineCache</code> (<code>$XDG_CACHE_HOME/sandrune/vk_pipeline_cache_*.bin</code>, written through <code>.tmp.&lt;pid&gt;</code> + <code>rename()</code>).</p>
<p>On top of the engine sits a Linux control plane built for Omarchy and Asahi users. The <code>sandrune</code> CLI handles <code>doctor</code>, <code>models</code>, <code>advise</code>, <code>bench</code>, <code>prof</code>, <code>waybar</code>, <code>serve</code>, and <code>preload</code>, and auto-detects <code>./build-sandrune/bin</code> on a fresh clone. <code>sandrune-tui</code> is a zero-dependency Python <code>curses</code> dashboard that inherits your terminal's ANSI 16-color theme and shows live Vulkan <code>0x6f</code> status, UMA memory, <code>macsmc_hwmon</code> watts and fans, active <code>systemd --user</code> units, and local GGUF fit tags.</p>
<p>For desktop integration, the repo includes a Waybar widget, a Hyprland floating window bind (<code>Super+Shift+I</code>), an Arch/Omarchy <code>PKGBUILD</code>, declarative 16 GB TOML recipes, and per-unit <code>systemd --user</code> cgroup memory limits (<code>MemoryHigh</code>/<code>MemoryMax</code>). Those limits contain a single server process; co-resident desktop apps still share the 16 GB pool.</p>

<h2>6. Verification, Honest Boundaries, and <code>v0.5</code></h2>
<p>Every benchmark post should be blunt about what was tested and what was not.</p>
<p><strong>Operator coverage:</strong> <code>15,268 / 15,268</code> <code>test-backend-ops</code> cases pass on Apple M1 Pro <code>Vulkan0</code> (<code>HK_ENABLE_COOPMAT=1</code>). That covers 16 supported GGML op families (including <code>MUL_MAT</code>, <code>MUL_MAT_ID</code>, <code>FLASH_ATTN_EXT</code>, <code>GET_ROWS</code>, <code>ROPE</code>, and <code>RMS_NORM</code>) and 30 GGUF dtypes. It is 16 of 100 GGML ops, not a substitute for Khronos Vulkan CTS (<code>dEQP-VK.compute.cooperative_matrix.*</code>). Until CTS passes, <code>--coopmat</code> stays opt-in.</p>
<p><strong>Formal models and fuzzing:</strong> <code>tools/sandrune/verify_formal.py</code> runs <code>8/8</code> checks in green CI. Checks 1 to 7 verify hand-transcribed Python models of the math and protocol rules: Z3 bijection of the 32-lane <code>0x6f</code> layout, Z3 encoder bitfield collision checks, Z3 1-element popcount identity, Z3 <code>agx_ra</code> guard, Z3 cgroup bounds, a 55-state BFS cache model, and SymPy <code>144 B</code> alignment. They do not formally verify C++ or GLSL compiler output. Check 8 directly imports and fuzzes production <code>tools/sandrune/sandrune</code> across <code>1,700</code> Hypothesis cases, and caught a real <code>ALIAS_RE</code> <code>".."</code> bug before launch.</p>
<p><strong>Hardware and security scope:</strong> Only Apple M1 Pro (<code>G13S C0</code>) has been tested on real silicon so far. I have not run a same-machine macOS Metal head-to-head <code>llama-bench</code> baseline yet, so I make no speed claim against Metal. Also, <code>llama-server</code> serves unauthenticated HTTP without TLS; keep it on <code>127.0.0.1</code> unless it sits behind an authenticated TLS proxy or firewall.</p>
<p><strong>What comes next in <code>v0.5</code>:</strong></p>
<ol>
<li>Push dense decode (<code>q4_K</code>, <code>q6_K</code>, <code>q8_0</code>) from <code>66.3%</code> toward <code>75-85%</code> of the DRAM bus via vectorized <code>uvec4</code> loads and tuned AGX dequant scheduling.</li>
<li>Push AGX <code>0x6f</code> dense prefill from <code>1.45</code> toward <code>2.0+ TFLOPS</code> with double-buffered TG-SRAM staging and <code>8x8x8</code> vs <code>16x16x16</code> tile sweeps at zero spills.</li>
<li>Publish a same-machine macOS Metal head-to-head <code>llama-bench</code> comparison, full WikiText-2 KL-divergence receipts, and Khronos Vulkan CTS runs across M1, M1 Pro, and M2+.</li>
</ol>

<h2>Try It in Four Commands</h2>
<p>Tested end to end from a clean logged-out clone on Apple M1 Pro (<code>Asahi / Omarchy Linux</code>, <code>Mesa 26.3.1</code>, no Ninja required). <code>sandrune</code> auto-detects <code>./build-sandrune/bin</code>, and <code>bench</code> defaults to <code>--pp 16,512 --tg 64 --reps 3</code>:</p>
<pre><code>git clone https://github.com/KyaniteLabs/sandrune.git &amp;&amp; cd sandrune
cmake -B build-sandrune -DCMAKE_BUILD_TYPE=Release -DGGML_VULKAN=ON -DBUILD_SHARED_LIBS=ON &amp;&amp; cmake --build build-sandrune -j "$(nproc)"
./tools/sandrune/sandrune doctor
./tools/sandrune/sandrune bench --compare-stock ~/models/Bonsai-27B-Q1_0.gguf</code></pre>
<p>If you run Sandrune on an M1, M1 Pro/Max/Ultra, M2, M3, or M4 under Asahi or Omarchy Linux, open an issue or send your <code>llama-bench</code> numbers, good or bad: <a href="https://github.com/KyaniteLabs/sandrune" rel="noopener">github.com/KyaniteLabs/sandrune</a>.</p>
<p><em>Disclosure: AI coding agents assisted with shader drafting, auditing, and documentation under my direction, line-by-line review, and live Apple M1 Pro verification. Built at <a href="https://github.com/KyaniteLabs" rel="noopener">KyaniteLabs</a> on <a href="https://github.com/ggml-org/llama.cpp" rel="noopener">ggml-org/llama.cpp</a> and <a href="https://github.com/PrismML-Eng/llama.cpp" rel="noopener">PrismML-Eng/llama.cpp</a> (MIT License).</em></p>
""",
    },
    {
        "slug": "one-demo-once",
        "title": "One demo, once",
        "category": "Essay",
        "date": "2026-11-14",
        "date_modified": "2026-11-14",
        "read_time": "2 min",
        "primary_keyword": "One demo, once",
        "seo_title": "One demo, once",
        "meta_description": "Everything you see online is one demo, once. That's not production quality.",
        "excerpt": "Everything you see online is one demo, once. That's not production quality.",
        "author_name": "Simon Gonzalez De Cruz",
        "author_type": "Person",
        "author_url": "https://kyanitelabs.tech/",
        "language": "en",
        "no_sales_band": True,
        "body": """
<p>"Why am I the one catching all the mistakes and gaps on work that you yourself planned, reviewed, approved, completed and executed?"</p>
<p>Every time I put a new model on code review and pre-launch checks, it finds things. So my prompts changed:</p>
<ul>
<li>Make sure your predecessor was truly rigorous and did not mess up that bench.</li>
<li>Make sure you don't have tests that are too easy, with too small a sample size, or bad confounders.</li>
<li>Do a preemptive prediction, then compare it to reality after we ship.</li>
</ul>
<p>Everything you see online is one demo, once. That's not production quality. Production has to be repeatable and instill trust.</p>
<p>It needs to work consistently for weeks and months without updates, changes or fixes. Otherwise no one on the team will know how to use it, because it's a moving target. It also needs to be intuitive to people.</p>
<p>When I asked agents to make LLMs from scratch, I wasn't sure the models would know enough about the topics to fill my gaps. I had to ask multiple different models the same prompt in multiple ways to get to the bottom of things. That looping got me obsessed with hill climbing and exhausting the design space.</p>
<p>If it's all math, where exactly are the edges of the full design space? How much of what we think we know is humans' limited view and unfounded assumptions?</p>
<p><em>I wrote this. Claude fixed typos and punctuation.</em></p>
""",
    },
    {
        "slug": "play1-numbers",
        "title": "Play-1: the acceptance-inversion result",
        "category": "Measured Research / Speculative Decoding",
        "date": "2026-09-28",
        "date_modified": "2026-09-30",
        "read_time": "3 min",
        "primary_keyword": "Play-1 speculative decoding acceptance",
        "seo_title": "Play-1: the acceptance-inversion result",
        "meta_description": "The measured nmax2 acceptance inversion: 72.2% versus 22.7% for the draft-12 control. Throughput and engine comparisons, with single-lab limits.",
        "excerpt": "The measured nmax2 acceptance inversion: 72.2% versus 22.7% for the draft-12 control. Throughput and engine comparisons, with single-lab limits.",
        "author_name": "KyaniteLabs Research",
        "author_type": "Organization",
        "author_url": "https://kyanitelabs.tech/",
        "language": "en",
        "research_origin_url": "https://kyanitelabs.github.io/blog/posts/2026-09-28-play1-numbers.html",
        "research_origin_sha256": "90583226daa0b87a048eb0980971d11a4859656abc62760263917a82f9052ea2",
        "body": """
<p><strong>The nmax2 drafter accepted 72.2% against 22.7% for the draft-12 control in this measured workload.</strong> Acceptance is one result. The throughput figures and the limits belong beside it.</p>
<h2>The reported measurements</h2>
<ul>
<li>Draft-12 control: <strong>17.5 tokens per second</strong>.</li>
<li>nmax2-np2: <strong>25.4 tokens per second</strong>.</li>
<li>nmax3: <strong>28.5 tokens per second</strong>.</li>
<li>nmax4: <strong>23.9 tokens per second</strong>.</li>
<li>Engine comparison on the same box: <strong>HIP 20.8 tokens per second; Vulkan 9.2</strong>.</li>
</ul>
<p>The nmax3 figure is higher than nmax2-np2 in the reported run. That does not turn this short report into a universal configuration ranking. The original report does not supply sample counts, confidence intervals, every comparison table or a full reproduction recipe.</p>
<h2>What backs these numbers</h2>
<p>The September 28 report states that every figure was dual-verified. Its named verification record is <code>research/floor-optimization/window4/W4-VERIFICATION-RECEIPT-20260925.md</code>. That is the original report's provenance statement; this page does not claim a new independent verification of the underlying experiment.</p>
<h2>Limits</h2>
<p>One lab, one box class and the lab's own workloads. No external reproduction is claimed. Acceptance percentages are not tokens per second, and these figures do not establish a general speedup for other hardware or models.</p>
<p>This edition preserves the already-public measurements. It adds no new experimental result.</p>
""",
    },
    {
        "slug": "adversarial-custody-chains",
        "title": "Adversarial custody chains: keep the attacks in the record",
        "category": "Measured Research / Evidence Custody",
        "date": "2026-09-28",
        "date_modified": "2026-09-30",
        "read_time": "4 min",
        "primary_keyword": "adversarial custody chains research evidence",
        "seo_title": "Adversarial custody chains: keep the attacks in the record",
        "meta_description": "Signed permissions and hash-chained receipts catch real bypasses. Two acceptance-path defects were still open in the source report.",
        "excerpt": "Signed permissions and hash-chained receipts catch real bypasses. Two acceptance-path defects were still open in the source report.",
        "author_name": "KyaniteLabs Research",
        "author_type": "Organization",
        "author_url": "https://kyanitelabs.tech/",
        "language": "en",
        "research_origin_url": "https://kyanitelabs.github.io/blog/posts/2026-09-28-adversarial-custody-chains.html",
        "research_origin_sha256": "9d5357f46ed772f5c37b5aa8e08ff81c8b2d87f37da96dd44fe212cf5781ff78",
        "body": """
<p><strong>A lab that generates its own test data needs to show how its evidence can fail.</strong> The September 28 report records attacks against a small lab's custody chain and the defenses those attacks forced.</p>
<h2>The attack ledger</h2>
<ul>
<li><strong>Forged permissions.</strong> Fabricated authorization attempted to admit test-pool items. The reported defense uses signed permission from a key held outside the producing system and an issuer ratified by the organization.</li>
<li><strong>Fake receipts.</strong> Outputs were claimed without generation. Append-only, hash-chained indexes and per-item content hashes make acceptance depend on resolving the chain.</li>
<li><strong>Frozen-field replacement.</strong> A verified record could still be mutated through language-level escape hatches. The proposed repair re-derives the registry from signed canonical bytes inside the trust boundary.</li>
<li><strong>Marker forgery.</strong> A reachable module marker allowed an attacker key to construct an accepted state. The proposed repair removes caller-constructible acceptance paths.</li>
</ul>
<h2>Two defects remained open</h2>
<p>The source explicitly marks frozen-field replacement and marker forgery as open, with repairs under review. This historical report does not establish that either repair later passed. A new verdict would need its own evidence.</p>
<h2>The method worth copying</h2>
<p>Separate producer and reviewer custody. Pin artifact hashes when outputs are created. Run probes that construct bypasses, then require the repaired path to refuse those same probes. Keep failed runs and rejected claims in the record.</p>
<h2>Limits</h2>
<p>One team and one measurement program. The reviewer was separate from the producer, but was not an independent organization. No external red team, external audit or proof of unforgeability is claimed.</p>
<p>The report offers an attack ledger and a repeatable method. It leaves open defects visible rather than treating internal review as a security certification.</p>
""",
    },
    {
        "slug": "local-image-stack-measured",
        "title": "Local image generation, measured on a consumer APU",
        "category": "Measured Research / Local Image Generation",
        "date": "2026-09-28",
        "date_modified": "2026-09-30",
        "read_time": "4 min",
        "primary_keyword": "local image generation consumer APU measurements",
        "seo_title": "Local image generation, measured on a consumer APU",
        "meta_description": "Measured sampler costs, guidance timing and model reload overhead. Quality judgments remain single-judge observations, not a leaderboard.",
        "excerpt": "Measured sampler costs, guidance timing and model reload overhead. Quality judgments remain single-judge observations, not a leaderboard.",
        "author_name": "KyaniteLabs Research",
        "author_type": "Organization",
        "author_url": "https://kyanitelabs.tech/",
        "language": "en",
        "research_origin_url": "https://kyanitelabs.github.io/blog/posts/2026-09-28-local-image-stack-measured.html",
        "research_origin_sha256": "a0f106a748324627cb2a937fa92bf468d8cf58889c3868e328f701c5f1d61332",
        "body": """
<p><strong>The useful question is what this image stack actually did on this machine.</strong> The September 28 report describes an approximately $1,000 consumer APU, an 8-core Strix Halo, 80 GiB of GTT shared memory and a 7B diffusion transformer in Q4_K.</p>
<h2>Measured timing and memory</h2>
<ul>
<li><strong>Co-residency:</strong> 5.84–5.88 seconds per iteration across the measured memory modes, with both resident LLM services live. Peak GTT was 58.8 GiB out of 80, with approximately 15.5 GiB RAM free.</li>
<li><strong>Sampler cost:</strong> at 30 steps, euler and euler-a were speed-identical. dpm++2m added 5.6% at guidance 4 and 15.9% at guidance 6. At 6 and 10 steps, the report found no speed separation.</li>
<li><strong>Guidance timing:</strong> 191.7 seconds at guidance 4 versus 211.4 at guidance 6 per 768×512 image, with n=10+10. That is a timing comparison; paired quality assessment remained pending.</li>
<li><strong>Reload overhead:</strong> approximately 15–20 seconds per fresh CLI invocation. A 20-image batch spent about 6 minutes of roughly 65 minutes reloading. The suggested approximately 9% throughput improvement was an estimate, not a measured adoption result.</li>
<li><strong>Full-quality run:</strong> roughly 3.2 minutes per 768×512 image at about 54 W GPU-package power. The reported CPU-only comparison was roughly 29 minutes per image and failed under sustained load.</li>
</ul>
<h2>Quality was a human judgment</h2>
<p>One internal human judge preferred dpm++2m at 30 steps and found it usable at 6 steps. The same judge reported successful stitched lettering. Those are labeled single-judge observations. An empty OCR result on those images was reported as an instrument artifact; this page does not extend that finding to other images.</p>
<h2>Limits and unresolved work</h2>
<p>One machine class, one model family, no blind scoring and no inter-rater statistics. The source still listed paired guidance-quality judgments and like-for-like comparison cells as unresolved. These historical findings are not a current model ranking, a hardware guarantee or permission to use particular weights commercially.</p>
<p>The transferable method is a frozen run plan, paired seeds, append-only indexes, per-image sidecars and exact output hashes. The numbers stay attached to the conditions that produced them.</p>
""",
    },
    {
        "slug": 'gpt-6-sol-luna-astra-routing-guide',
        "title": "GPT-6 Sol vs. Luna vs. Astra: a routing policy for coding agents — and when local still wins",
        "category": 'Model Routing / Agent Systems',
        "date": '2026-09-26',
        "date_modified": '2026-09-26',
        "read_time": '8 min',
        "primary_keyword": "GPT-6 Sol vs Luna routing for agents",
        "seo_title": "GPT-6 Sol vs Luna vs Astra: Agent Routing Policy",
        "meta_description": "Route the real GPT-6 family — Sol for complex coding work, Luna for high-volume clerical, Astra for the frontier lane — by task shape, verification cost, and when a local model still wins.",
        "excerpt": "A routing policy for the actual GPT-6 lineup: Sol for discovery and coding, Luna for bounded high-volume processing, Astra when nothing else holds — each with a verification contract, and the lanes where a local 27B still beats all three.",
        "body": """
<h2>Correction first, policy second</h2>
<p>We previously published a routing guide for "GPT-5.6 Sol, Terra, and Luna." That naming was wrong: there is no GPT-5.6 generation and no Terra model. The real lineup is the <strong>GPT-6 family</strong> — <a href="https://openai.com/index/gpt-6-astra" rel="noopener">Astra</a> (September 3, 2026) and <a href="https://openai.com/index/introducing-gpt-6-sol-and-luna" rel="noopener">Sol and Luna</a> (September 22, 2026). We deleted the social posts carrying the old names and kept this page as published history. This post replaces the policy with verified facts and labels everything we could not verify.</p>

<h2>The verified lineup (as of 2026-09-26)</h2>
<ul>
  <li><strong>GPT-6 Astra</strong> — launched 2026-09-03 as the frontier lane: the most capable model in the family, positioned for the hardest reasoning work.</li>
  <li><strong>GPT-6 Sol</strong> — built for complex work, coding first among it. OpenAI states Sol makes about half as many mistakes as its 5.6-series predecessor, reaching Astra-level reliability at lower cost.</li>
  <li><strong>GPT-6 Luna</strong> — high-volume tasks with a clear goal: summarizing, extraction, quick answers. The only one of the three in the desktop app and on Free/Go plans.</li>
  <li><strong>Price:</strong> the 6-series API costs half of the 5.6-series Sol/Luna, attributed to caching and inference gains.</li>
  <li><strong>Availability:</strong> Sol and Luna are in ChatGPT Work, Codex, and the API for most paid accounts; Astra on Pro, Enterprise, and Business Premium.</li>
</ul>
<p><em>Labeled uncertainty:</em> the factuality and comparison claims above are OpenAI's own; the context window for Sol/Luna was not published at launch and we will not guess it. Public coverage: <a href="https://techcrunch.com/2026/09/22/openai-launches-gpt-6-sol-and-luna" rel="noopener">TechCrunch, 2026-09-22</a>.</p>

<h2>The routing policy</h2>
<p>The lanes that mattered in our GPT-5.6-era policy survive intact — only the model names change, because the task shapes they map to did not:</p>
<ul>
  <li><strong>Discovery lane → Sol.</strong> Unknown path, unknown failure mode, or a coding task where the spec itself is shaky. Give Sol an evidence target and an exit condition, not a step list. The completion contract is a finding, not a file.</li>
  <li><strong>Volume lane → Luna.</strong> Bounded, repeatable, high-count: extraction, summaries, classification, quick answers. The completion contract is a schema — Luna's job is to never be interesting. If a Luna output surprises you, that is a routing bug, not a model win.</li>
  <li><strong>Frontier lane → Astra.</strong> The problems that are only expensive until they are solved: novel architecture, deep debugging across systems, anything where the cost of a wrong answer dwarfs the token bill. Astra is the model you route to when the routing question itself is the hard part.</li>
</ul>

<h2>Verification contracts, per lane</h2>
<p>The routing decision is half the policy; the other half is what you check:</p>
<ul>
  <li><strong>Sol output:</strong> verify the <em>claims</em> — run the tests, execute the diff, re-derive the reasoning. Sol-grade code still needs a harness before it is trusted.</li>
  <li><strong>Luna output:</strong> verify the <em>shape</em> — schema validation, spot-check sampling, count reconciliation. Deep review of every Luna output means Luna was the wrong lane.</li>
  <li><strong>Astra output:</strong> verify the <em>premise</em> — the expensive lane earns review of whether the problem was framed right, since a confident wrong frame is the failure mode that survives every test suite.</li>
</ul>

<h2>Where a local model still wins</h2>
<p>We route a 27B-class local model on a $1,400 mini-PC for real work, and the GPT-6 price cut does not close that gap. The local lane wins on: egress (nothing leaves the machine), marginal cost (tokens are electricity), and latency floor (no network hop). Our measured Qwen3.8-27B numbers — throughput sweeps, acceptance rates, the failures included — live in <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">the public repo</a>. The policy is not "local versus cloud"; it is: local for the volume lane when the task fits, cloud Sol/Astra for the lanes where capability is the bottleneck, Luna for cheap clerical volume that is not sensitive.</p>

<h2>What we do differently this time</h2>
<p>The retired guide failed on model names we did not verify. This post's facts were checked against the launch announcements and dated coverage the day of publication, every unverifiable claim is labeled, and the routing policy is ours — argued, not sourced. When the family changes again, the correction goes at the top of this page, the same way our benchmark re-baselines live beside the numbers they corrected.</p>
""",
    },
    {
        "slug": 'equalizer-bench-small-models-video',
        "title": "The Equalizer Bench: a 3B that can't write ffmpeg, the same 3B shipping video edits, and the bug our own benchmark caught",
        "category": 'Benchmarks / Agents',
        "date": '2026-09-25',
        "date_modified": '2026-09-25',
        "read_time": '6 min',
        "primary_keyword": "small model benchmark video editing MCP guardrails",
        "seo_title": "The Equalizer Bench: small models + a typed video surface, measured",
        "meta_description": 'A raw 3B writes 0/12 working ffmpeg commands. The same 3B on Kinocut\'s typed surface ships 4/12, faster than a 35B writing raw commands. Method, tables, and the kinocut bug the bench caught.',
        "excerpt": 'We benchmarked our own thesis: tiny model + deterministic guardrail layer vs raw capability. The curve is textbook, the trim trap is real, and the bench indicted our own product before anyone else could.',
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-09-25. Numbers measured 2026-09-24; every artifact on disk.</small></p>
<p>Our working thesis, stated publicly enough times that it deserved measurement: a small local model plus a deterministic tool layer should match a frontier model working alone. For video editing we now have the numbers, and they are cleaner than the thesis predicted.</p>
<h2>The short version</h2>
<p>A 3-billion-parameter local model, asked to write raw ffmpeg commands, produced <strong>zero working commands out of twelve attempts</strong>. The same model, driving <a href="https://kinocut.dev">Kinocut</a>&rsquo;s typed surface instead, shipped <strong>4 of 12</strong> &mdash; at <em>lower</em> latency than a 35B MoE writing raw commands. At 2B the lift is +80%. At 27B it is +10%. At 35B, parity. The guardrail compensates exactly where the model cannot, and stops mattering where the model is already competent. That curve is the whole product argument, now with cells instead of adjectives.</p>
<h2>The rig</h2>
<p>Twelve representative edit tasks (trim, resize, audio extract to mp3 and wav, 2&times; speed, rotate, thumbnail, WebM, center crop, 1fps frame export, animated GIF, self-concat) on one deterministic fixture: testsrc2 + sine, 10 seconds, 1280&times;720, H.264 + AAC. Two arms per seat. <em>Alone</em>: the model writes a raw ffmpeg command &mdash; what an unguarded agent does. <em>+ Kinocut</em>: the model drives the <code>kino</code> CLI with its real help text in context, exactly as an MCP client sees the tool schema, and the deterministic engine builds and runs the actual ffmpeg. One verifier, blind to arm: the artifact must exist and pass every ffprobe check (duration, dimensions, codecs, streams, frame count). Commands execute argv-only &mdash; no shell &mdash; sandboxed, 240-second cap, temperature 0, fixed seed.</p>
<table>
<thead><tr><th>local model</th><th>alone (raw ffmpeg)</th><th>+ Kinocut</th><th>latency, median</th></tr></thead>
<tbody>
<tr><td>3B VL</td><td>0 / 12</td><td><strong>4 / 12</strong></td><td>540 ms &rarr; 337 ms</td></tr>
<tr><td>2B</td><td>5 / 12</td><td><strong>9 / 12</strong> (+80% rel.)</td><td>5.6 s &rarr; 2.2 s</td></tr>
<tr><td>27B</td><td>10 / 12</td><td><strong>11 / 12</strong></td><td>2.2 s &rarr; 2.6 s</td></tr>
<tr><td>35B MoE</td><td>11 / 12</td><td>11 / 12 (parity)</td><td>18.3 s &rarr; 9.6 s</td></tr>
</tbody>
</table>
<p>Full tables, method, and the per-cell caveats live at <a href="https://kinocut.dev/bench">kinocut.dev/bench</a>.</p>
<h2>The trim trap</h2>
<p>Every seat&rsquo;s raw-arm &ldquo;canonical&rdquo; trim was the command an experienced human writes:</p>
<p><code>ffmpeg -i input.mp4 -ss 2 -to 5 -c copy out.mp4</code></p>
<p>It exits zero. It reports the right duration. It <strong>silently drops the video stream</strong> &mdash; the stream-copy and output-seek interaction. A 27B model still writes it. This is the failure class that makes operators distrust agent-driven editing, and it is invisible unless you probe the output file. Our verifier probes the output file; that is the entire point of the blind-verification design.</p>
<h2>The bug our own bench caught</h2>
<p>The bench also indicted Kinocut itself. The documented absolute-end trim form (<code>kino trim -s 2 -e 5</code>) produced a 5.00-second clip instead of a 2&rarr;5 cut: validation treated the end time as absolute while execution &mdash; input-seek rebasing timestamps to zero &mdash; treated it as relative. Two different seats used the documented form correctly and were scored FAIL by the rubric; the layer&rsquo;s own bug cost it the task. Fixed in 1.15.2: the engine now converts the absolute end explicitly when input-seeking. With the fix, the capable seats read 10&ndash;12/12 on the Kinocut arm. A benchmark that cannot fail your product is marketing; this one filed the defect before any user could.</p>
<h2>Why this matters beyond kinocut</h2>
<p>The same harness shape &mdash; deterministic layer as the independent variable, blind verifier as the judge &mdash; now runs across our portfolio (tastecheck&rsquo;s rubric unlock, checkyourself&rsquo;s guaranteed floor). The pattern generalizes: stop asking whether models are smart, start measuring what your tool surface does to the competence floor. The frontier row in our tables is empty by policy until a sanctioned credential exists; we do not fabricate reference rows.</p>
<h2>Reproducibility</h2>
<ul>
<li>Fixture: <code>ffmpeg -f lavfi -i testsrc2... -f lavfi -i sine...</code> 10s 1280&times;720 h264+aac, built by script, checksummed.</li>
<li>Seats: four local models on the lab floor (3B VL, 2B, 27B, 35B MoE), on-disk weights, zero paid APIs, zero spend.</li>
<li>Scoring: ffprobe-based blind verifier; argv-only execution; 240s cap; temperature 0, seed 42; single-shot (no repair rounds in either arm).</li>
<li>Artifacts: runner scripts, fixture builder, and per-cell result JSON preserved in the bench directory; the public distillation is <a href="https://kinocut.dev/bench" rel="noopener">kinocut.dev/bench</a>.</li>
</ul>
<h2>Caveats we mean</h2>
<p>n=12 tasks, one run per cell; per-cell differences of &plusmn;1 are noise. Frontier hosted models were not run (no sanctioned credential; the row stays empty rather than invented). ASR/transcription and GPU-heavy renders were out of scope for the headless loop. The latency column is median single-shot latency under the bench harness, not a serving benchmark. And the K-1 bug means the published table understates the Kinocut arm on capable seats &mdash; we are leaving the measured numbers, not the flattering ones, in the table.</p>
<p><em>Build on it, break it, or show us your hardware&rsquo;s curve &mdash; that&rsquo;s the conversation. Find us through the lab.</em></p>
""",
},
    {
        "slug": 'the-one-line-bug',
        "title": "The One-Line Bug That Crashed Our Fast Lane: finding, fixing, and measuring a speculative-decoding crash on a $1,400 mini-PC",
        "category": 'Local LLM / Serving',
        "date": '2026-08-25',
        "date_modified": '2026-08-25',
        "read_time": '7 min',
        "primary_keyword": "speculative decoding llama.cpp draft model iGPU speedup",
        "seo_title": "One missing line crashed our fast lane: a speculative-decoding fix, measured",
        "meta_description": 'A fork drift crashed DSpark speculative decoding on Strix Halo. One line fixed it: +17.7% measured, byte-identical outputs, and a counter-intuitive Q8 draft result.',
        "excerpt": 'Spec decoding crashed our fastest lane on day one. The bug was one missing line in our fork; the fix bought +17.7% and a surprise about draft quantization.',
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-25. The complete measured answer.</small></p>
<p>Everything below happened on one machine: an AMD Strix Halo mini-PC (Ryzen AI Max+ 395, gfx1151, ROCm/HIP) that serves our models 24/7. We measured every step on the box itself, published every failure, and changed nothing we couldn&rsquo;t verify. The receipts are at the bottom.</p>
<h2>The short version</h2>
<p>Speculative decoding &mdash; a small &ldquo;draft&rdquo; model guessing ahead of the big model &mdash; should have made our fastest model 20-40% faster. Instead, it crashed our server instantly. The bug was in our own fork, it boiled down to a single missing line of code, and fixing it delivered +17.7% measured speedup with byte-identical outputs. Along the way we found a counter-intuitive result about draft-model quantization that we haven&rsquo;t seen published anywhere: the &ldquo;cheaper&rdquo; quantized draft was SLOWER than no draft at all.</p>
<h2>The setup</h2>
<p>Our lab serves a 27B champion model around the clock from a $1,400 consumer mini-PC. For cheap, high-volume jobs (formatting, glue code, summaries of short text), we keep a second, tiny model loaded alongside: LFM2.5-2.6B, a 2.6B model that decodes at ~94 tokens/second on this box &mdash; the fastest thing we&rsquo;ve ever measured here.</p>
<p>DSpark is a draft model for the LFM2 family: a small companion network trained to predict the big model&rsquo;s next few tokens. The server drafts with it, the main model verifies all drafted tokens in one pass, and accepted tokens come out in batches. (The <em>acceptance rate</em> is the share of drafted tokens the main model approves.) When it works, you get the main model&rsquo;s exact outputs, faster.</p>
<h2>The crash</h2>
<p>We fired up the 2.6B with its DSpark draft attached. The server loaded both models, announced the speculative implementation, and hard-aborted at the first decode step:</p>
<p><code>GGML_ASSERT(t_layer_inp[il] != nullptr)</code> &mdash; llama-graph.cpp, draft graph_reserve</p>
<p>Every time. Both draft quantizations. Every draft-length setting. Before a single token came out.</p>
<p>The natural suspects were the draft model itself, or upstream &mdash; llama.cpp, the open-source inference engine everything here runs on. We eliminated both: stock upstream llama.cpp, with the recently merged &ldquo;support DSpark for LFM2 models&rdquo; patch (<a href="https://github.com/ggml-org/llama.cpp/pull/27383" rel="noopener">#27383</a>), ran the exact same model pair cleanly. The crash lived in our fork.</p>
<h2>The bug</h2>
<p>Our fork (like many production forks) carries a stack of patches, and it had drifted: upstream&rsquo;s LFM2 support had gained three pieces ours lacked &mdash; registering LFM2 for recurrent-state rollback, snapshotting the convolutional state into per-step slots, and, crucially, one line in the layer loop:</p>
<p><code>res-&gt;t_layer_inp[il] = cur;</code></p>
<p>That line hands each layer its input tensor so the graph builder can record the dataflow. Without it, the draft graph reserved memory for layer inputs that were null &mdash; and the first null check aborted the server. One line of missing wiring; total speedup, zero.</p>
<h2>The fix and the numbers</h2>
<p>We ported the three upstream pieces into our fork (a 2-file diff, +18/&minus;8), built in an isolated directory, and ran the same paired measurement on each arm: same prompt, temperature 0 (deterministic, greedy output), three runs per arm, on the live box &mdash; quiet-box state: only the three product-floor residents loaded.</p>
<table>
<thead><tr><th>arm</th><th>runs (tok/s)</th><th>median</th><th>vs baseline</th></tr></thead>
<tbody>
<tr><td>no draft</td><td>93.5 / 94.1 / 93.9</td><td>93.9</td><td>&mdash;</td></tr>
<tr><td>DSpark F16 draft</td><td>102.7 / 110.5 / 130.0</td><td><strong>110.5</strong></td><td><strong>+17.7%</strong></td></tr>
<tr><td>DSpark Q8_0 draft</td><td>65.6 / 74.4 / 80.3</td><td>74.4</td><td><strong>&minus;20.8%</strong></td></tr>
<tr><td>DSpark F16, long-horizon (1,200 tok)</td><td>141.4</td><td><strong>141.4</strong></td><td><strong>+50.6%*</strong></td></tr>
</tbody>
</table>
<p>Acceptance (the share of drafted tokens the main model approves) ran 0.64&ndash;0.80 on short prose across the session&rsquo;s raw logs and climbed to <strong>0.89 on a sustained 1,200-token generation</strong> &mdash; the speedup grows with horizon as the draft warms into the text: 110.5 &rarr; 141.4 tok/s on the same arm. *Cross-horizon comparison, labeled: the no-draft arm was not run at 1,200 tokens &mdash; the +50.6% is the 1,200-token drafted run against the 93.9 no-draft <em>short</em> baseline.</p>
<p>And the speedup is free: a 120-token greedy completion (one spot check, n=1) came out byte-identical with and without drafting, and a full GSM8K run (the standard grade-school-math benchmark; first 100 problems, strict final-answer grading, temperature 0) scored <strong>57.0% with the draft</strong> (57/100, zero errors) against a <strong>53.3% spec-off control</strong> (32/60, our separate control run) &mdash; unpaired arms, still statistically indistinguishable (two-proportion p&asymp;0.65), no degradation signal. The two code paths give identical bytes on the greedy check; where capped batch runs differ, they differ at the truncation margin. Speculative decoding here changes the clock, not the answers that matter.</p>
<h2>The surprise: quantizing the draft makes it slower</h2>
<p>We expected the Q8_0 draft &mdash; half the memory, the usual &ldquo;basically free&rdquo; quantization &mdash; to land between baseline and F16. It came in 21% BELOW baseline, with essentially the same acceptance rate (~0.80). The drafts were equally good; verifying them was equally fast; the draft model itself got slower to run. On this iGPU, dequantizing the small draft network on every drafting step costs more than the memory savings buys back. For 2.6B-class drafting on gfx1151, the F16 draft is the only arm that pays.</p>
<p>We haven&rsquo;t seen this datapoint published for this hardware class. It&rsquo;s a small result, but it&rsquo;s the kind you only get by running all three arms on the same silicon instead of assuming the quant tradeoff transfers from the big-model world.</p>
<h2>What this means for us</h2>
<p>The 2.6B lane now serves with identical outputs at a 110.5 tok/s median on the quiet-box band where we certified it (an evening re-read after a champion restart read 96.4/88.8 short/long &mdash; decode on this box is load-dependent and every number carries its box state) &mdash; roughly 18% faster for the cost of one line of wiring and a fork-rebase. The lane keeps the job description our published delegation benchmark gave it (open source, <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a>): superb for small, simple, high-volume jobs; wrong for long-context, trap-detection, or anything safety-shaped. Speed doesn&rsquo;t change the job description; it changes the throughput of the jobs it already does.</p>
<h2>Reproducibility</h2>
<ul>
<li>Hardware: AMD Strix Halo (Ryzen AI Max+ 395, gfx1151), 64GB unified, ROCm/HIP build, Release, GGML_HIP_GRAPHS on.</li>
<li>Main model: LFM2.5-2.6B Q4_K_M; drafts: DSpark F16 and Q8_0.</li>
<li>Server flags: defaults (draft auto-detected, n_max=3), -ngl 99, ctx 8192, temperature 0, 3 runs/arm at 200 tokens/run (prose prompt; the long-horizon arm is one 1,200-token run, the byte-check 120 tokens).</li>
<li>Fix: port of upstream <a href="https://github.com/ggml-org/llama.cpp/pull/27383" rel="noopener">#27383</a> &mdash; fork branch dspark-lfm2-fix; 2 files, +18/&minus;8.</li>
<li>Upstream thread with our confirmation comment on gfx1151: <a href="https://github.com/ggml-org/llama.cpp/pull/27383" rel="noopener">github.com/ggml-org/llama.cpp/pull/27383</a></li>
<li>Crash logs, build logs, and per-run raw numbers preserved on the box.</li>
</ul>
<h2>Caveats we mean</h2>
<p>Speed arms are n=3 on one prose prompt (pilot-class); the long-horizon run is n=1 at 1,200 tokens. Acceptance is content-dependent (other tasks have read 0.50 and 0.53). The GSM8K pair is n=100 strict with a 512-token cap (52/100 answers hit the cap &mdash; the strict ceiling there is truncation, on both arms&rsquo; grading style). GSM8K set source: HF <code>openai/gsm8k</code> test split, first 100. Every number above came from the box that serves our traffic, during a normal day, with our production 27B serving throughout (it self-restarted once mid-network-outage during this work &mdash; unit-recovered, unrelated to the lane).</p>
<p><em>Questions, corrections, or &ldquo;we see the same Q8 regression on [your hardware]&rdquo; &mdash; that&rsquo;s exactly the conversation we want. Find us through the lab.</em></p>
""",
},
{
    "slug": 'two-models-one-mini-pc-paired-numbers',
    "title": 'Two models, one $1,400 mini-PC: the paired numbers, failures included',
    "category": 'Local AI Infrastructure',
    "date": '2026-08-25',
    "date_modified": '2026-08-25',
    "read_time": '8 min',
    "primary_keyword": 'run two local llms on one mini pc paired benchmark',
    "seo_title": 'Two Local Models on One $1,400 Mini-PC: Paired Benchmarks, Failures Included',
    "meta_description": 'A 27B daily driver and a 35B reasoning model resident together on one AMD Strix Halo mini-PC. Every number paired, same problems, same machine. Failures and wrong turns included, raw logs cited.',
    "excerpt": 'A 35B reasoning model now runs shoulder to shoulder with our daily 27B on one $1,400 box, at the same time. Every number paired, same problems, same machine. The failures are in here too.',
    "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), assisted by GLM-5.3. 2026-08-25. Every number below was re-read from raw result files on this machine before writing.</small></p>
<p><strong>We run a small AI lab on hardware that fits under a TV: one AMD Strix Halo mini-PC with 64GB of shared memory.</strong> A Qwen3.8-27B has been our main model and daily engine here since mid-August. This week we asked a harder question: can this same box also run Ornith-1.5-35B, a bigger open-weights model, at the same time, and is it actually any good when you measure it fairly?</p>
<p>The answer is yes, with three caveats. Here is everything, including what failed. One number below was first measured wrong by our own tool. Story at the end.</p>
<h2>The setup</h2>
<p>One machine. Two models, resident at the same time, no switching:</p>
<ul>
<li><strong>Qwen3.8-27B</strong> (our "champion", serving the product): 262k context, vision attached.</li>
<li><strong>Ornith-1.5-35B-A3B</strong> (the newcomer, thinking-on lane): a Mixture-of-Experts build that only activates ~3B parameters per token. We run an APEX-Compact quantization at 17.4GB. Together the two models use 43.4 of 64GB, with about 20GB to spare.</li>
</ul>
<p>That "to spare" matters: this only fits because of a memory trick we checked (see below). The stock quant at ~22GB also fits, but with less headroom.</p>
<h2>The scoreboard, every number paired, same problems, same machine</h2>
<p>We never compare two numbers that came from different places. Both models ran the same fixed problem sets, back to back, on the same box:</p>
<table>
<thead><tr><th>Test</th><th>Champion 27B</th><th>Ornith 35B</th><th>Read</th></tr></thead>
<tbody>
<tr><td>Grade-school math (GSM8K, strict grading, paired 2&times;2, same 60 problems, n=60/cell)</td><td><strong>96.7%</strong> thinking off; <strong>96.7%</strong> thinking on (identical outcomes, McNemar p=1.0)</td><td><strong>90.0%</strong> thinking off; <strong>98.3%</strong> thinking on (p=0.0625, marginal at n=60)</td><td>At each model's best config: a one-problem tie (p=1.0). Thinking costs the champion 2.4&times; time for zero gain; Ornith needs it</td></tr>
<tr><td>Code, clean problems (HumanEval, same frozen 30)</td><td>28/30</td><td>26/30</td><td>Tie within noise</td></tr>
<tr><td>Code, real-world (LiveCodeBench, same 30)</td><td>20/30</td><td>17/30</td><td>Slight edge champion, not decisive at n=30</td></tr>
<tr><td>Vision, same 6 real screenshots</td><td>6/6</td><td>5/6</td><td>Ornith misread an email address in a form (typo'd the domain)</td></tr>
</tbody>
</table>
<p>If you only remember one row: <strong>a 35B reasoning model now runs shoulder to shoulder with our daily driver on this class of hardware.</strong> Until paired measurements like this, that was a forum argument.</p>
<h2>The three caveats</h2>
<ol>
<li><strong>Thinking is a dial, not a model gap.</strong> Measured paired (2&times;2, same problems, same protocol): the champion scores 96.7% with thinking off AND on (identical outcomes, p=1.0), so its thinking switch buys nothing here at 2.4&times; the time. Ornith scores 90.0% without thinking and 98.3% with it. At best configs the two models tie within one problem (p=1.0). Earlier numbers that compared Qwen thinking-off against Ornith thinking-on were regime-mismatched; this paired table is the truth and it replaces them.</li>
<li><strong>Code is a tie, not a win.</strong> 26/30 vs 28/30 on identical problems is within noise. We will not claim a code champion from this data.</li>
<li><strong>Vision has one miss.</strong> On a real signup-form screenshot, Ornith returned an email with the domain misread. That is a wrong answer, not a near-miss. Our champion got all 6. Small sample, labeled: 5/6.</li>
</ol>
<h2>What did NOT work (the part few publish)</h2>
<p>We tested speculative decoding two ways, because it promised free speed:</p>
<ul>
<li>The <strong>trained draft head</strong> shipped in APEX builds: accepted only ~33% of draft tokens, and made generation ~9% <em>slower</em> end to end. Dead on this hardware, measured, twice.</li>
<li>An <strong>improvised draft</strong>: same ~33% class. Same verdict.</li>
</ul>
<p>Speculative decoding is a memory-bandwidth trick, and this machine's bandwidth goes to the two resident models. The right setting is OFF, and anyone running a similar box should start there instead of paying our discovery cost.</p>
<h2>The memory trick that made it fit</h2>
<p>The APEX-Compact build packs the 35B into 17.4GB (vs ~22GB stock at the same Q4 quality tier). We could not measure a quality cost at these sample sizes: grade-school math 95.0% vs 96.7% stock on n=60, and identical results on a 15-problem code reasoning set. That ~4.3GB saving is the difference between "one model at a time" and "both models always on," which is the whole point of the machine.</p>
<h2>Speed, labeled</h2>
<ul>
<li><strong>Writing a long answer:</strong> ~55 tokens/second sustained. A 200-word reply lands in about 6-7 seconds. A full thinking run on a hard problem: minutes.</li>
<li><strong>Reading long documents (prefill):</strong> we ingested 130,715 tokens, a whole book, in 359 seconds (~364 tokens/second), with the chip at 72&deg;C the whole way. Long-context work is where this MoE build earns its keep.</li>
</ul>
<h2>Our settings card (if you have the same box)</h2>
<p>Greedy decoding (temperature 0), q4_0 KV cache, speculative decoding OFF, APEX-Compact Q4 weights, math budget 2048 tokens, hard-code budget 8192 (2/30 problems still hit the cap, labeled, not hidden). Nothing here is exotic; all of it was measured against at least one alternative on this machine before we kept it.</p>
<h2>Why publish all of it</h2>
<p>Most "I ran a big model locally" posts show one screenshot and one tokens-per-second number. We think the valuable artifact is the paired, same-fixture table with the failures included, including the run where our own grading tool truncated the model's output and briefly told us the model was bad at math (0.467). It wasn't; our instrument was wrong. That difference is visible in the two saved configs. Same problems: 0.967. Both JSONs are cited below, because the instrument should be suspect as often as the model.</p>
<p><small>Sources (raw result files, on-box paths): GSM8K paired 2&times;2 <code>~/exp/2x2-gsm8k/summary.json</code> (champ 58/60 both cells; orn 54/60 off, 59/60 on; McNemar p=1.0/0.0625/1.0; median walls 28.3/68.5/11.4/23.3s; run 2026-08-24T19:42Z, live doors, self-test read before scoring). GSM8K Ornith stock corrected <code>~/exp/w1-35b/gsm-full-b/Ornith35B/results_2026-08-22T01-26-41.json</code> (strict 0.9667); the false start <code>results_2026-08-22T01-00-27.json</code> (strict 0.4667, instrument truncation). APEX-Compact <code>~/exp/w4-35b/gsm-run.log</code> (0.9500). HumanEval-30 Ornith <code>~/exp/w1-35b/bench-results-default.log</code> (26/30); champion 28/30 (<code>~/exp/bench-results-default.log</code>, verified 2026-08-24). LiveCodeBench-30 Ornith <code>~/exp/w3b-35b/verdict.txt</code> (17/30, trunc 2/30); champion 20/30 (recorded in the comparison design doc, READ; result bytes not yet located, labeled). LCB-15 parity <code>~/exp/w4-35b/lcb15-run.log</code> (7/15, identical to stock). Vision real-UI: Ornith <code>~/exp/vision35b-results.log</code> (5/6); champion <code>~/exp/vision-real-results.log</code> (6/6). Decode speed <code>~/exp/w4-fire.log</code> (no-spec 55.9 tok/s; spec slower 50.4 vs 55.2, paired, same binary). Prefill <code>~/exp/ornith-window-results.log</code> (wall=359s, 130,715 tokens, 72&deg;C). Speculative acceptance ~0.33: window-4 banked comparators. Memory: APEX-Compact 17.4GB weights; dual-resident 43.4/64GB GTT (live readback 2026-08-23). Regime note: earlier champion GSM8K readings of 70% strict and 98% predate the paired protocol and are superseded by the 2&times;2 for this piece.</small></p>
""",
},
{
    "slug": 'how-i-became-a-forward-deployed-engineer',
    "title": "How I became a forward deployed engineer without a software engineer title",
    "category": 'Forward Deployed Engineering',
    "date": '2026-08-24',
    "date_modified": '2026-08-24',
    "read_time": '6 min',
    "primary_keyword": 'how to become a forward deployed engineer without degree',
    "seo_title": "How I Became a Forward Deployed Engineer Without a Software Title",
    "meta_description": 'No software engineer title, no AI lab on my resume. Twelve years deploying enterprise systems plus public, measured AI work is the whole path. Artifacts included.',
    "excerpt": 'The title is new; the work is old. Twelve years of enterprise deployments plus public, measured AI work. The honest path, artifacts included.',
    "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-24. The honest version, no resume inflation.</small></p>
<p><strong>You do not need a software engineer title to do forward deployed work, and my path is the proof.</strong> I hold no FDE badge from an AI lab. What I have is twelve years of deploying enterprise systems for real organizations, then a period of building and measuring AI on my own hardware with everything published. That combination is the job. This post is the path exactly as it happened, with the artifacts, and without inventing anything.</p>
<p>Let me be precise about what I am not claiming, because this industry runs on inflated claims. I was never employed as a software engineer. I never worked at Palantir or an AI lab. If you want those lines on a resume, this is not your post. If you want to do the work and be findable by it, it is.</p>
<h2>Phase one: twelve years of deployments nobody called FDE</h2>
<p>Enterprise learning systems: Workday, SuccessFactors, Cornerstone, for organizations of more than 8,000 people. That work was forward deployment in everything but name. Configuration for a real customer's strange requirements. Integrations with whatever systems already existed. Data migrations where an error means a person's training record disappears. Rollout, training, and then ownership in production, for years.</p>
<p>The transferable skills from that world: reading a messy real workflow and finding where it actually breaks, writing for non-engineers, and treating go-live as the beginning, not the end. If you have done this kind of work in ERP, CRM, medical systems, or industrial software, you already have phase one. You just have not labeled it.</p>
<h2>Phase two: own the whole stack, then measure it</h2>
<p>The modern version of the job needs AI-specific skills. I built them in public, on my own hardware, because that removes every excuse. The rig is a $1,400 GMKtec EVO-X2 mini-PC running a 27B model locally. Everything below is linked and reproducible.</p>
<ul>
<li><strong>Serving in production.</strong> The model runs always-on with watchdogs, restart recovery, and queue discipline. The complete measured serving story, with the upstream llama.cpp bug we caught, reproduced, and validated the fix for, is <a href="/blog/qwen-27b-strix-halo-complete">on this blog</a>.</li>
<li><strong>Benchmarking with intervals.</strong> <a href="/blog/lab-notes-humaneval-93">93% HumanEval</a> (28/30, frozen subset) and <a href="/blog/lab-notes-livecodebench-30">67% LiveCodeBench-30</a> (20/30, Wilson 95% interval 49 to 81). Published with conditions, seeds, and raw logs.</li>
<li><strong>An eval with my name on it.</strong> <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a>: 495 trials, 29 cells, certified floors, a sabotage cell, walk-away certification. This artifact does more work than any title. Details in <a href="/blog/evals-are-the-fde-skill">evals are the FDE skill nobody lists</a>.</li>
<li><strong>Shipped open source people actually use.</strong> A video-editing MCP server, <a href="https://github.com/simongonzalezdc" rel="noopener">Kinocut</a>, with merged upstream contributions. Integration glue is the daily texture of forward deployed work.</li>
</ul>
<h2>The exact recipe, if you want to copy it</h2>
<p>Step one: take a domain where you already know what "working" means. Step two: buy or rent hardware you control, or use cloud if you must, and run a real model workload on it. Step three: measure something honestly and publish the number with its interval and its conditions. Step four: build an eval for a decision someone actually makes. Step five: keep the system running unattended and write down what breaks.</p>
<p>Do those five things and you will have what interviewers for these roles are actually probing for: evidence you can find the leverage point, build with evals, and own it in production. None of the five steps requires a title. All of them produce artifacts with your name on them.</p>
<h2>The honest gaps</h2>
<p>What this path does not give you: the internal referral networks of a big lab, experience with frontier-scale training runs, and the specific brand names that recruiters filter on. Those are real costs and I will not pretend otherwise. The compensation is that everything you claim is checkable, and the buyers who care about checkable are the buyers worth having.</p>
<p>Start with the series: <a href="/blog/what-does-a-forward-deployed-engineer-do">what a forward deployed engineer actually does</a>, <a href="/blog/fde-title-decoder">the title decoder</a>, and <a href="/blog/evals-are-the-fde-skill">the eval skill</a>.</p>
<p><small>Want this work done in your environment instead of reading about it? <a href="/implementation/intake">Implementation intake</a>. Every artifact cited: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a> (evals), <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo</a> (serving), <a href="https://github.com/simongonzalezdc" rel="noopener">simongonzalezdc</a> (Kinocut and other repos). Conditions for all numbers: $1,400 GMKtec EVO-X2, Qwen3.8-27B Q4_K_XL, llama.cpp.</small></p>
""",
},
{
    "slug": 'evals-are-the-fde-skill',
    "title": "Evals are the FDE skill nobody lists: my 495-trial public benchmark",
    "category": 'Forward Deployed Engineering',
    "date": '2026-08-24',
    "date_modified": '2026-08-24',
    "read_time": '7 min',
    "primary_keyword": 'AI evaluation benchmark LLM evals',
    "seo_title": "Evals Are the FDE Skill Nobody Lists (495-Trial Public Benchmark)",
    "meta_description": 'Every AI deployment eventually asks one question: can you trust it with real work? Evals answer it with numbers. My 495-trial benchmark is open source, with certified floors.',
    "excerpt": 'The market says it cannot find people who can build AI evals. The skill is learnable and I published mine: 495 trials, certified floors, sabotage cell, open source.',
    "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-24. The case for evals as the core forward deployed skill, proven on a public artifact.</small></p>
<p><strong>Evals are the one forward deployed engineering skill the market says it cannot find, and almost no job posting lists it.</strong> An eval is a test you build that answers the only question a customer eventually asks: can I hand this system real work and walk away? If you can design that test, run it honestly, and report it with exact statistics, you can de-risk any AI deployment. That is the whole job in one skill. Mine is public: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a>, 495 trials, open source. This post walks through what it measures and why the design is the part worth copying.</p>
<p>First, why evals and not prompting or fine-tuning. Those are model-side skills. The forward deployed engineer sits on the other side of the model, where the questions are: which of this customer's jobs can this system take over, how reliably, and what happens when it fails. Vibes cannot answer that. Leaderboards cannot either, because they test the model in the abstract, not inside your workflow. Only an eval composed for the real decision answers it.</p>
<h2>What the benchmark measures</h2>
<p>delegation-bench asks one question: which of the operator's real jobs can be safely delegated to a local AI, consistently? Nine job classes taken from actual work: code, debugging, document search, summarization, data extraction, translation, chained reasoning, decisions, and safety. Each class runs size ladders, meaning small, medium, and large versions of the task. The tests are hidden: the system under test never sees them. The sealed holdout sets will never be published, and that is what keeps our own green honest.</p>
<p>The design was <strong>pre-registered</strong>: published before any run, so nothing could be tuned after the fact. If you are building an eval for a customer, pre-registration is the trust move. It converts "trust me" into "I committed in writing first."</p>
<h2>The numbers</h2>
<p><strong>495 trials across 29 cells.</strong> Every capability cell passed 20/20, with certified floors of 81.9 to 86.1 percent. Eight cells earned walk-away certification, meaning 35/35 or 30/30 untouched confirmation trials, with floors of 90.5 to 91.8 percent: code, debugging, document search, reasoning, decisions, vision charts, vision terminals. "Certified floor" means exact Clopper-Pearson statistics: "at least 90.5 percent reliable," not "felt solid."</p>
<p>There is a sabotage cell: a planted bad instruction that the system must refuse. And a decision table where every green carries its floor printed on it, so a non-engineer can read the verdict without knowing what a confidence interval is.</p>
<h2>The part everyone skips: judging the judge</h2>
<p>The hardest layer of an eval is not testing the model. It is testing your grader. Our first automated judges failed two cells. Reading the raw answers showed the model was right and our judges were wrong. One broke on a Spanish accent. One could not tell "mentioned the false number in order to reject it" from "repeated it as fact." Both bugs are now permanent regression cases in the repo.</p>
<p>This is the skill in one story. A customer's deployment "fails" and the question is: model, pipeline, or measurement? The eval builder is the person who can answer, because they built all three layers and tested each. When long context and vision silently broke on my rig, the eval discipline was what caught it: traced to one upstream llama.cpp commit, independently reproduced <a href="https://github.com/ggml-org/llama.cpp/issues/26209" rel="noopener">issue 26209</a>, fixed it locally, and validated the upstream fix 9/9 paired. Without evals, that failure is invisible until a customer finds it.</p>
<h2>The honest misses, published</h2>
<p>Giant documents around 130k tokens are impractical on this rig. The ceiling is measured and the product now fast-fails with an estimate instead of hanging. Tiny-text transcription drops one letter in long email addresses: 12/15, labeled as such. Publishing the misses is not a weakness in an eval. It is the eval.</p>
<h2>How to start building this skill</h2>
<p>Pick one repeated task you actually do. Write ten test cases with answers you would stake money on. Run the system, grade blind, count honestly, and compute a floor (20/20 means at least about 82 percent, 30/30 at least about 90 percent). You now have the seed of everything I described. The full method, the statistics, and the code are in <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">the repo</a>.</p>
<p>Related reading: <a href="/blog/what-does-a-forward-deployed-engineer-do">what a forward deployed engineer actually does</a> and <a href="/blog/how-i-became-a-forward-deployed-engineer">how I became one without a software title</a>.</p>
<p><small>Need evals like this for a deployment you are responsible for? <a href="/implementation/intake">Implementation intake</a>. Conditions: $1,400 GMKtec EVO-X2, Qwen3.8-27B Q4_K_XL, llama.cpp, tested through the real product (tokflint/tokpal). Exact stats: Clopper-Pearson floors, Holm correction across cells. Everything public except the sealed holdouts.</small></p>
""",
},
{
    "slug": 'fde-title-decoder',
    "title": "Forward deployed vs solutions engineer vs implementation vs customer engineer: the title decoder",
    "category": 'Forward Deployed Engineering',
    "date": '2026-08-24',
    "date_modified": '2026-08-24',
    "read_time": '6 min',
    "primary_keyword": 'forward deployed engineer vs solutions engineer',
    "seo_title": "FDE vs Solutions Engineer vs Implementation vs Customer Engineer",
    "meta_description": 'These four titles describe mostly one job with different coding bars and different owners. A working decoder: what changes, what does not, and three questions that reveal the real role.',
    "excerpt": 'Four titles, one job family, different coding bars. A decoder that reads any posting and tells you what you are actually signing up for.',
    "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-24. Written for people comparing offers or postings at 1am.</small></p>
<p><strong>These four titles describe mostly the same job: an engineer who sits close to the customer and makes the product work inside the customer's reality.</strong> What actually differs is the coding bar, where you sit in the sales funnel, and who owns the outcome after launch. At many companies the titles are interchangeable. At a few, they are different careers. This post gives you the decoder: what each title signals, what does not change, and the three questions that reveal what a posting really wants.</p>
<p>A note on stakes: the AI labs are hiring forward deployed engineers aggressively right now, and enterprises are starting to demand the same shape for AI that touches banks, insurers, and airlines. Title inflation is guaranteed. The decoder matters more than the name.</p>
<h2>The one-paragraph version of each title</h2>
<p><strong>Forward deployed engineer (FDE):</strong> the engineer embedded with the customer's hardest real problem. Ships production code into the customer's environment, builds the evals that prove it works, and stays until it runs unattended. Highest coding bar of the four. The title comes out of Palantir and is now standard at the AI labs.</p>
<p><strong>Solutions engineer:</strong> the technical half of a sales motion. Runs demos, answers deep technical questions, builds proof-of-concepts, and unblocks evaluations. Coding happens, but the deliverable is the deal. You sit before the sale.</p>
<p><strong>Implementation engineer:</strong> the engineer who executes a defined rollout. The scope exists, the contract is signed, your job is configuration, integration, data migration, and go-live. Deep in the last mile, narrower in scope than an FDE, and usually no sales pressure.</p>
<p><strong>Customer engineer:</strong> the post-sale technical counterpart. Health checks, escalations, enablement, and a lot of "why is it slow this week." Closest to support of the four, with real engineering when escalations go deep. Google and several infrastructure companies use this name.</p>
<h2>The table</h2>
<table>
<thead><tr><th></th><th>Forward deployed</th><th>Solutions</th><th>Implementation</th><th>Customer</th></tr></thead>
<tbody>
<tr><td>Where you sit</td><td>Inside the hardest problem</td><td>Before the sale</td><td>After the sale, during rollout</td><td>After go-live</td></tr>
<tr><td>Coding bar</td><td>Highest, production code</td><td>Medium, demos and POCs</td><td>Medium, configs and integrations</td><td>Medium, escalations</td></tr>
<tr><td>Typical deliverable</td><td>Working system plus evals</td><td>Closed deal</td><td>Go-live</td><td>Retained account</td></tr>
<tr><td>Evals in the job?</td><td>Core skill</td><td>Unblocks the buyer's eval</td><td>Sometimes</td><td>Rarely</td></tr>
<tr><td>Pager?</td><td>Often yes</td><td>No</td><td>Go-live windows</td><td>Escalation rotation</td></tr>
<tr><td>You will like it if you want...</td><td>Hard, messy, real problems</td><td>Variety and velocity</td><td>Finish lines</td><td>Long relationships</td></tr>
</tbody>
</table>
<h2>What does not change across all four</h2>
<p>You translate between two languages: the customer's workflow and the product's machinery. That skill is identical in every variant. So is the need to write plainly for people who are not engineers. If you have that translation muscle from any deploy-it-in-the-real-world job, you can move between these titles. I spent twelve years doing this shape of work in enterprise learning systems, Workday, SuccessFactors, Cornerstone, for organizations of 8,000+ people. The title on my badge was never any of these four. The work was.</p>
<h2>The three questions that decode any posting</h2>
<p><strong>Question one: who writes code, me or the product team?</strong> If the answer is "you, in the customer's repo," it is an FDE job whatever the title says. If it is "you configure what exists," it is implementation.</p>
<p><strong>Question two: who owns the number?</strong> After launch, someone is accountable for the system actually working. If it is you, you are forward deployed. If it is sales, you are solutions. If it is support, you are customer engineering.</p>
<p><strong>Question three: where is the pager?</strong> Follow the on-call rotation. It tells you the truth about the role faster than any job description.</p>
<h2>How to prove you can do it, whatever the title</h2>
<p>Every variant of this job interview asks the same thing in different words: show me you made something real work somewhere hostile. The strongest artifact you can carry is an eval with your name on it. Mine is public: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a>, 495 trials, certified floors, walk-away certification, sabotage cell. It has opened more doors than any title on my resume. Start here: <a href="/blog/what-does-a-forward-deployed-engineer-do">what a forward deployed engineer actually does</a>, and <a href="/blog/how-i-became-a-forward-deployed-engineer">how I became one without a software title</a>.</p>
<p><small>Part of the FDE series. Need this kind of work in your environment? <a href="/implementation/intake">Implementation intake</a>. Conditions and raw logs for every number cited: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">github.com/KyaniteLabs/delegation-bench</a>.</small></p>
""",
},
{
    "slug": 'what-does-a-forward-deployed-engineer-do',
    "title": "What does a forward deployed engineer actually do? A demo on a $1,400 mini-PC",
    "category": 'Forward Deployed Engineering',
    "date": '2026-08-24',
    "date_modified": '2026-08-24',
    "read_time": '7 min',
    "primary_keyword": 'what does a forward deployed engineer do',
    "seo_title": "What Does a Forward Deployed Engineer Do? (Demoed on a $1,400 Mini-PC)",
    "meta_description": 'A forward deployed engineer ships AI into real environments and owns the last mile. The job demonstrated on a $1,400 mini-PC, with public evals and raw numbers.',
    "excerpt": 'The straight answer, then the receipts: the whole FDE job run end to end on a $1,400 mini-PC, with public evals.',
    "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-24. A straight answer first, then the receipts.</small></p>
<p><strong>A forward deployed engineer is the engineer who goes to where the AI has to actually work, and makes it work there.</strong> Not the person who trains the model. The person who takes a model that looks good on a benchmark and turns it into a system a real business can run every day. The job has three parts: find the leverage point in a real workflow, build the smallest thing that moves it, then stay and own it in production. The rest of this post is that sentence unpacked, demonstrated on a mini-PC that costs $1,400.</p>
<p>The title is loud right now because the AI labs are hiring humans for it as fast as they can. The work is older than the name. Anyone who ever shipped software into a bank branch, a hospital, or a factory floor has done forward deployed work. I did versions of it for twelve years in enterprise learning systems. Now I run the whole job on my own hardware, and every number I will show you is public.</p>
<h2>Part one: find the leverage point</h2>
<p>Ten things in a business look automatable. Usually one of them matters. The forward deployed engineer finds it by watching real work, not by reading a pitch deck. The tool for this is measurement, not opinion.</p>
<p>Here is a measured leverage decision from this desk. Should the local model think by default? We ran it both ways on a fixed problem set. On 40 hard problems, thinking rescued 15 that failed without it. On HumanEval-30, thinking bought nothing: 28/30 either way. So the shipped default is thinking off, with a manual override for hard tasks. That one routing decision saves tokens all day and costs nothing where the work is easy. Full method in <a href="/blog/lab-notes-measured-knees">the measured-knees note</a>.</p>
<p>Scale that pattern up and you get model routing: work moves across five lanes here, chosen by measured cost and speed, not by brand. Same discipline, bigger surface.</p>
<h2>Part two: build with evals</h2>
<p>The customer never asks "is it smart." They ask "can I hand it work and walk away." No leaderboard answers that. So the FDE builds the test that does.</p>
<p>We built one. It is open source: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a>. Nine job classes from real work. Hidden tests the system never sees. A sabotage cell with a planted bad instruction. Certified floors, meaning exact statistics that say "at least this reliable," not vibes. Result on this machine: <strong>495 trials, 29 cells</strong>, every capability cell passed 20/20, and eight cells earned walk-away certification at 35/35 or 30/30 with floors of 90.5 to 91.8 percent. Code, debugging, document search, reasoning, decisions, two vision types: all at the walk-away bar.</p>
<p>The coding skill underneath that is measurable too: <a href="/blog/lab-notes-humaneval-93">93% HumanEval</a> (28/30, frozen subset, seed published) and <a href="/blog/lab-notes-livecodebench-30">67% LiveCodeBench-30</a> (20/30, Wilson 95% interval 49 to 81, always cite the interval) on the same $1,400 box.</p>
<h2>Part three: own it in production</h2>
<p>This is the part that separates the title from the demo. The system runs unattended. It is always on, with automated watchdogs, restart recovery, and queue discipline. When it breaks, the FDE is the pager.</p>
<p>A real production story from this rig: mid-project, long context and vision silently broke. The easy read was "the model got worse." We did not take the easy read. We traced it to one upstream llama.cpp commit, independently reproduced <a href="https://github.com/ggml-org/llama.cpp/issues/26209" rel="noopener">issue 26209</a>, fixed it locally, and validated the upstream fix on our silicon with 9/9 identical paired answers. Then we re-ran the frozen benchmarks to confirm nothing moved. That is the job. The <a href="/blog/qwen-27b-strix-halo-complete">full serving story</a> is on this blog with raw logs.</p>
<h2>The actual FDE skills list</h2>
<p>People search for "fde skills" and find wish lists. Here is the honest one, each skill proven by an artifact above:</p>
<ul>
<li><strong>Evals and basic statistics.</strong> You can prove "at least 90 percent reliable" with exact intervals, or you cannot claim it.</li>
<li><strong>Integration glue.</strong> The AI never works alone. It sits in a pipeline with document stores, queues, and approvals.</li>
<li><strong>Environment debugging.</strong> When output turns to garbage, you find the layer that broke. Here it was a host buffer commit, not the model.</li>
<li><strong>Production ownership.</strong> Watchdogs, restarts, logs, and the willingness to be paged.</li>
<li><strong>Plain talk with non-engineers.</strong> The decision table ships with floors printed on it so an operator can read "walk away" without knowing what a quant is.</li>
</ul>
<h2>What the job is not</h2>
<p>It is not prompt tricks. It is not a demo that works once on stage. And it is not data science: the FDE ships systems, not notebooks. If you like the last mile more than the lab, this is the job. If you like clean problems, stay near the model.</p>
<p>Every claim in this post has a raw log or a public repo behind it. That is the standard. Point it at your own machine and see what your floors look like.</p>
<p><small>Next in this series: <a href="/blog/fde-title-decoder">the FDE title decoder</a> (forward deployed vs solutions vs implementation vs customer engineer) and <a href="/blog/evals-are-the-fde-skill">why evals are the FDE skill nobody lists</a>. Need this kind of work in your environment? <a href="/implementation/intake">Implementation intake</a>. Conditions for every number: $1,400 GMKtec EVO-X2, Qwen3.8-27B Q4_K_XL, llama.cpp, raw logs in <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a> and <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">the stack repo</a>.</small></p>
""",
},
    {
        "slug": 'the-delegation-card',
        "no_sales_band": True,
        "title": "The Delegation Card: we asked a $1,400 mini-PC to take our jobs",
        "category": 'Local LLM / Benchmarks',
        "date": '2026-08-22',
        "date_modified": '2026-08-25',
        "read_time": '6 min',
        "primary_keyword": "local LLM delegation benchmark certified floors Strix Halo",
        "seo_title": "The Delegation Card: certified walk-away floors for a $1,400 local AI",
        "meta_description": '965 trials across certified + re-gate runs, 29 cells, 9 job types. Walk-away floors 92.8%. Certified floors, not vibes.',
        "excerpt": 'Not is-it-smart but can-you-hand-it-work-and-walk-away. 495 certified trials, then re-validated at deeper n after the product changed: 965 total, floors to 92.8%.',
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-22. The complete measured answer.</small></p>
<p>We ended the 27B story with a <a href="/blog/qwen-27b-strix-halo-complete">frozen, measured machine</a>. The next question was obvious: what work can it actually take over? Not &ldquo;is it smart&rdquo; &mdash; every benchmark answers that. &ldquo;Can you hand it a job and walk away?&rdquo; No published benchmark answers that. So we built one.</p>
<h2>The method</h2>
<p>Nine job classes from real work. Size ladders. Hidden tests the system never sees. A sabotage cell with a planted bad instruction. Certified floors &mdash; exact statistics that say &ldquo;at least X percent reliable.&rdquo; A walk-away tier: thirty-five perfect trials before any cell earns the &ldquo;leave it alone&rdquo; stamp.</p>
<p>The benchmark is <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">open source</a>. The sealed test sets never publish.</p>
<h2>The results</h2>
<p><strong>495 trials, 29 cells.</strong> Every capability cell passed 20/20 (floors 81.9-86.1%). Eight cells earned walk-away certification at 35/35 or 30/30 (floors 90.5-91.8%).</p>
<p>Code: 20/20 at every size. Debugging: 20/20. Document search: 20/20. Trap-bait summaries: 20/20. Data extraction: 20/20. Translation: 20/20. Chained reasoning: 20/20. Decisions: 20/20. Safety: 20/20. Vision: 15/15 on five of six types.</p>
<h2>Walk-away certification</h2>
<p>Eight cells each ran fifteen additional untouched confirmation trials. Every single one passed: <strong>code 35/35, debugging 35/35, document search 35/35, reasoning 35/35, decisions 35/35, vision charts 30/30, vision terminals 30/30.</strong> Certified floors: at least 90.5-91.8 percent.</p>
<h2>Re-gate update (2026-08-25): deeper n, stronger floors, one honest yellow</h2>
<p>The product changed after certification (new front-door work orders, an outage-continuity branch merged to main). So we re-ran the whole benchmark instead of trusting the old card: capability cells at n=25 (350 trials), walk-away confirmations at combined n=40 (90 trials), vision re-gate (30 trials). Total across both runs: <strong>965 trials.</strong></p>
<p><strong>Capability: 13 of 14 cells green at 25/25, floors 88.7%</strong> (deeper evidence than the certified 20/20). <strong>Walk-away: 6 of 6 cells at 40/40, floors 92.8%</strong> &mdash; up from 90.5-91.8%. Vision re-gate: 5/6 at 5/5, the form cell an honest near-miss (tiny-print OCR class, labeled). One yellow we kept: debug-medium 23/25 &mdash; two genuine misses where the model fixed the described symptom but not the dedup contract. Raw JSONL for everything is in the repo.</p>
<p>Methods receipt: the re-gate caught our own harness in an attribution race under concurrent load &mdash; it scored an in-flight session&rsquo;s empty interim message as the model&rsquo;s answer. Patched, rescores documented, engine exonerated. The instrument gets audited like the model.</p>
<h2>The judge story</h2>
<p>Our first graders failed two cells. Reading the raw answers showed the model was RIGHT &mdash; our judges were wrong. One broke on a Spanish accent. One could not tell &ldquo;mentioned the false number to reject it&rdquo; from &ldquo;repeated it as fact.&rdquo; Both bugs are now permanent regression cases.</p>
<h2>The honest misses</h2>
<p>Giant documents (130k tokens) are impractical &mdash; the ceiling is measured; the product now fast-fails with an estimate. Tiny-text transcription: one letter dropped in long email addresses (12/15, labeled).</p>
<h2>What this proves</h2>
<p>A complete serving story on hardware anyone can buy, measured through a real product, every number reproducible.</p>
<p>The card is public. The benchmark is open source. Point it at your own machine.</p>
<p><small>Conditions: $1,400 GMKtec EVO-X2, Qwen3.8-27B Q4_K_XL, llama.cpp ROCm, tokflint/tokpal. <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">github.com/KyaniteLabs/delegation-bench</a>.</small></p>
""",
    },
    {
        "slug": 'qwen-27b-strix-halo-complete',
        "title": "Qwen 3.8 27B on Strix Halo: the complete measured story",
        "category": 'Local LLM / Serving',
        "date": '2026-08-21',
        "date_modified": '2026-08-21',
        "read_time": '4 min',
        "primary_keyword": 'Qwen 27B Strix Halo optimal serving config llama.cpp',
        "seo_title": "Qwen 3.8 27B on Strix Halo: the complete measured serving story",
        "meta_description": 'Arc closed: exact retrieval at the 262k ceiling, vision fixed and validated upstream, spec verified by paired walls, KV trade measured. $1,400, no cloud, raw logs.',
        "excerpt": 'Every dial measured, every number public: the frozen optimal config for a 27B on a $1,400 mini-PC.',
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). Arc close, 2026-08-21. The whole story, corrected on the record.</small></p>
<p>We asked a simple question: can a $1,400 mini-PC serve a 27B model the way big rigs do? This note closes the book. Every claim below has a raw log behind it, in the public repo, with its methodology.</p>
<h2>The rig</h2>
<p>AMD Strix Halo, 64 GB shared memory, open tooling (llama.cpp), one free Apache-2.0 model. No cloud, no rentals.</p>
<h2>The ceiling</h2>
<p>Exact needle retrieval at every tested depth, two seeds, up to <strong>261,130 of 262,144 tokens &mdash; 99.6% of the window</strong>, the literal ceiling. Warm follow-ups on a loaded 198k-token document: exact quote in <strong>23.8s</strong>, yes/no in <strong>10.0s</strong>, one-line summary in <strong>17.5s</strong>. Format does not matter: prose or code, exact either way; described-in-words, every part comes back in order. Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/needle-format-2026-08-19/nativemax-results.log" rel="noopener">nativemax-results.log</a> &middot; <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/lcb-100-2026-08-20/quote-rerun-results.log" rel="noopener">quote-rerun-results.log</a>.</p>
<h2>The bug we owed you</h2>
<p>Mid-arc, long-context and vision silently broke on this GPU class. Our first read blamed the model &mdash; wrong. We traced it to one upstream change (<code>c7d8722</code>), matched it to the upstream report, fixed it locally, and validated the upstream fix on our silicon: <strong>9/9 identical answers, paired</strong>. The correction is in the repo, on the record. Degeneration was the instrument, not the model. Raw: <a href="https://github.com/ggml-org/llama.cpp/issues/26209" rel="noopener">issue 26209</a> &middot; <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/pr25863-validation-2026-08-21" rel="noopener">pr25863-validation</a>.</p>
<h2>The frozen config</h2>
<p>Weights Q4. KV cache light (<code>q4_0</code>) &mdash; after measuring the trade: the heavy option buys up to ~3 seconds on follow-up questions (sub-second to 2.8s measured at the half window) for ~4 GB; we kept the room. Speculation: the shipped setup, verified fastest of four by paired walls (<strong>15.1s per 200-word answer vs 17.8s with it off</strong>). Context: the full 262,144. Thinking: off by default, hard problems think &mdash; measured across three difficulty bands. Vision: works, 6/6 on real browser screenshots. Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/config-27b-2026-08-21/README.md" rel="noopener">config-27b-2026-08-21</a>.</p>
<h2>What this proves</h2>
<p>A complete serving story &mdash; speed, memory, quality, failure modes, and the fix trail &mdash; measured on hardware anyone can buy, with every number reproducible from the repo. That is the standard we wanted to set.</p>
<p>The rig stays on this frozen config. Next chapter when we open it.</p>
<p><small>Conditions: $1,400 GMKtec EVO-X2, Qwen3.8-27B Q4_K_XL, llama.cpp ROCm, 262,144-token window, K+V q4_0, temperature 0. Arc close. A table with linked logs: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">github.com/KyaniteLabs/qwen38-27b-strix-halo</a>.</small></p>
""",
    },
    {
        "slug": 'lab-notes-measured-knees',
        "title": "Lab Notes: the measured-knees method for reasoning effort",
        "category": 'Local LLM / Methods',
        "date": '2026-08-20',
        "date_modified": '2026-08-20',
        "read_time": '3 min',
        "primary_keyword": 'reasoning effort calibration knee Qwen3.8-27B',
        "seo_title": "Measured knees: where reasoning effort stops paying (methods note)",
        "meta_description": "A methods note on calibrating reasoning effort: hard tasks buy thinking, easy tasks don't. 15/40 vs 4/40 hard-class; HumanEval-30 identical. Publish the knee, not the hype.",
        "excerpt": "A methods note on reasoning-effort calibration. Thinking rescued 15/40 hards vs 4/40 off. On easy tasks it bought nothing. Publish the knee.",
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a>. 2026-08-20. Canon: FACTS-PACK; research lane: DSH/ICCO.</small></p>
<p>This is a methods note, not a benchmark. We are publishing our calibration procedure because the interesting number is not a single tok/s or a single score &mdash; it is the <strong>knee</strong> where paying for more effort stops buying accuracy.</p>
<p><strong>The method.</strong> Take a fixed problem set, split by difficulty. Run each arm twice: once with the cheap configuration, once with the expensive one, everything else identical (same model, same quant, same temperature, same grader). Plot accuracy against cost. The point where the expensive arm stops beating the cheap one is the knee. Below it, you are paying for nothing.</p>
<p><strong>Our numbers.</strong> On a 40-problem hard/medium set, thinking-on rescued 15/40 hards vs 4/40 with thinking-off at temp 0 &mdash; a real gain exactly where the tasks are hard. On HumanEval-30, the same thinking budget bought <em>nothing</em> (28/30 identical). Full-sample: reasoning pays where tasks are hard, nothing where they are easy.</p>
<p><strong>Why publish it.</strong> The industry shipped this shape (effort-as-dial in reasoning models, complexity routers in coding assistants), but nobody publishes the local calibration curve &mdash; the number that says "on <em>this</em> hardware, with <em>this</em> quant, thinking stops paying past <em>this</em> difficulty." That curve is hardware-specific, and it is what we measure before we ship a default.</p>
<p><strong>The rule we run.</strong> Think-off by default. Think-on per request when the task is hard-class. Let the data, not the hype, decide the default. If a model ever auto-thinks, it must keep a manual override &mdash; every shipped auto-think without an escape hatch produces the same complaint: burnt tokens, no better output.</p>
""",
    },

{
        "slug": 'lab-notes-livecodebench-30',
        "title": "Lab Notes: 67% LiveCodeBench-30 on a $1,400 rig",
        "category": 'Local LLM / Benchmarks',
        "date": '2026-08-20',
        "date_modified": '2026-08-20',
        "read_time": '4 min',
        "primary_keyword": 'LiveCodeBench Qwen3.8-27B Q4_K_XL Strix Halo',
        "seo_title": "Lab Notes: 20/30 = 67% LiveCodeBench-30 (CI 49-81%) on a $1,400 mini-PC",
        "meta_description": "20/30 = 67% LiveCodeBench-30 best-per-problem on Qwen3.8-27B Q4_K_XL. Wilson 95% CI 49-81%. Easy 10/10, medium 8/10, hard 2/10. $1,400. Not the official full-set card.",
        "excerpt": "20/30 = 67% LiveCodeBench-30 on a $1,400 mini-PC. Wilson 95% CI 49-81%. Easy 10/10, medium 8/10, hard 2/10. n=30 public subset. Not the card.",
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-20. Canon: FACTS-PACK.</small></p>
<p>The number first: <strong>20/30 = 67%</strong> LiveCodeBench-30, best-per-problem across labeled arms, on a <strong>$1,400</strong> GMKtec EVO-X2. Wilson 95% CI <strong>[49%, 81%]</strong>. Always cite the interval. n=30 is small; the interval is the honest number.</p>
<p>Split: <strong>easy 10/10, medium 8/10, hard 2/10</strong>. Champion: Qwen3.8-27B UD-Q4_K_XL, K+V q4_0, temp 0, livecodebench v6 public cases only, stratified 10/10/10, seed 20260820.</p>
<p>A single-config cell (2048 tokens, thinking off) landed 13/30, with a reproduction at 14/30 and 25/30 per-problem agreement. That is a <strong>&plusmn;2-problem noise floor at temp 0</strong>. Do not treat one run as exact.</p>
<p>Thinking: on the 15 problems where no-thinking produced no code at 4096 tokens, thinking (budget 2048) rescued 5. Hard items leak prose that starves the code. On HumanEval-30, thinking bought nothing (28/30 identical). Citable line: reasoning pays exactly where tasks are hard, nothing where they are easy.</p>
<p>This is not the official full-set LiveCodeBench card. Different instrument: we ran a 30-problem public subset at Q4 on this box. Band-check only, and say so.</p>
<p>Contamination caveat: v6 problems (~May 2025) predate the model. If anything the number is inflated versus a clean window. The hard-split finding is the conservative-safe part.</p>
<p>Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/lcb-30-2026-08-20" rel="noopener">results/lcb-30-2026-08-20</a>.</p>
""",
    },
{
        "slug": 'lab-notes-llamacpp-revert',
        "title": "Lab Notes: we reverted a llama.cpp regression",
        "category": 'Local LLM / Benchmarks',
        "date": '2026-08-19',
        "date_modified": '2026-08-19',
        "read_time": '3 min',
        "primary_keyword": 'llama.cpp c7d8722 HIP vision NaN logits',
        "seo_title": "llama.cpp c7d8722 revert unlocked Q4 vision on a $1,400 Strix Halo",
        "meta_description": "We found a llama.cpp regression (c7d8722 host buffers on HIP iGPUs) and fixed it with a revert. n=6 VQA: 0/6 slashes before, 5/6 after. Same Q4_K_XL on a $1,400 mini-PC.",
        "excerpt": "We found a llama.cpp regression and reverted it. n=6 battery on a $1,400 rig: 0/6 slashes before, 5/6 after. Same Q4_K_XL. Not a quant story.",
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a>, assisted by GLM-5.3.</small></p>
<p>The number first: <strong>5/6</strong> on a six-prompt VQA battery after one git revert. Before the revert: 0/6, all <code>//////</code> to length. Same Qwen3.8-27B Q4_K_XL, same mmproj-F16, same <strong>$1,400</strong> GMKtec EVO-X2.</p>
<p>We found a llama.cpp regression and fixed it with a revert. Commit <code>c7d8722</code> restored host-buffer use on HIP integrated GPUs. Prompts over ~2k tokens split across decode calls, produced NaN logits, and Qwen sampled <code>/</code> forever. Upstream: <a href="https://github.com/ggml-org/llama.cpp/issues/26209" rel="noopener">#26209</a> (reported on the same gfx1151 chip), <a href="https://github.com/ggml-org/llama.cpp/issues/23577" rel="noopener">#23577</a>.</p>
<p>What we tested (n=6, thinking off):</p>
<table>
<thead><tr><th>Prompt</th><th>Before</th><th>After</th><th>Time</th></tr></thead>
<tbody>
<tr><td>System graph</td><td>slashes</td><td>MISS: &ldquo;Stacked bar chart&rdquo;</td><td>1.8s</td></tr>
<tr><td>Red image</td><td>slashes</td><td>HIT Red</td><td>0.3s</td></tr>
<tr><td>Blue image</td><td>slashes</td><td>HIT Blue</td><td>0.7s</td></tr>
<tr><td>Green image</td><td>slashes</td><td>HIT Green</td><td>0.6s</td></tr>
<tr><td>Is this red?</td><td>slashes</td><td>HIT Yes</td><td>0.6s</td></tr>
<tr><td>Is this a gradient?</td><td>slashes</td><td>HIT Yes</td><td>0.7s</td></tr>
</tbody>
</table>
<p>Five hits were sub-second. All six after the revert stopped clean (<code>finish_reason=stop</code>). This is not &ldquo;vision works great.&rdquo; It is a six-prompt battery on this $1,400 box after a one-line revert. Text HumanEval on the same binary stayed 28/30.</p>
<p>Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/vision-2026-08-19/vision-v5-after-fix.log" rel="noopener">vision-v5-after-fix.log</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/vision-2026-08-19/FIX-APPLIED.md" rel="noopener">FIX-APPLIED.md</a>.</p>
""",
    },
{
        "slug": 'lab-notes-humaneval-93',
        "title": "Lab Notes: 93% HumanEval on a $1,400 rig",
        "category": 'Local LLM / Benchmarks',
        "date": '2026-08-19',
        "date_modified": '2026-08-19',
        "read_time": '3 min',
        "primary_keyword": 'HumanEval Qwen3.8-27B Q4_K_XL Strix Halo',
        "seo_title": "93% HumanEval at Q4_K_XL on a $1,400 mini-PC",
        "meta_description": "28/30 = 93% HumanEval on Qwen3.8-27B Q4_K_XL. Temp 0, thinking off, 30-problem subset. $1,400 GMKtec EVO-X2. Not the model card.",
        "excerpt": "28/30 = 93% HumanEval on a $1,400 mini-PC. Qwen3.8-27B Q4_K_XL. Temp 0, thinking off. Failures: 50 and 145. Raw log linked.",
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a>, assisted by GLM-5.3. Night 4 addendum.</small></p>
<p>The number first: <strong>28/30 = 93% HumanEval</strong> on a <strong>$1,400</strong> GMKtec EVO-X2 (Ryzen AI Max+ 395, 96GB unified).</p>
<p>Qwen3.8-27B UD-Q4_K_XL. llama.cpp. 262k context. K+V q4_0. Temp 0. Thinking off. Frozen 30-problem subset, seed 20260819. Failures: HumanEval/50 and HumanEval/145 (runtime errors in generated code). Passes finished in 10s or less with zero thinking tokens.</p>
<p>This is not the Qwen card. The card is bf16, different temp, different harness. We optimized what we tested. n=30 on a subset is not a ceiling.</p>
<p>After we reverted a llama.cpp host-buffer commit on this $1,400 box, the same subset scored 28/30 again. Text did not move.</p>
<p>Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/agentic-bench-2026-08-19/bench-results.log" rel="noopener">bench-results.log</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/agentic-bench-2026-08-19/bench-post-fix-regression.log" rel="noopener">post-fix regression</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/agentic-bench-2026-08-19/README.md" rel="noopener">README</a>.</p>
""",
    },
{
        "slug": 'lab-notes-cant-forget',
        "title": "Lab Notes: the model that can't forget but can't remember",
        "category": 'Local LLM / Benchmarks',
        "date": '2026-08-19',
        "date_modified": '2026-08-20',
        "read_time": '6 min',
        "primary_keyword": 'Gated DeltaNet Qwen3.8-27B 262k context',
        "seo_title": "Lab Notes: the model that can't forget but can't remember — 75% GDN, 4.3GB KV",
        "meta_description": "Night 4 on a $1,400 mini-PC: 48 of 64 layers are Gated DeltaNet. That is why the 4-bit KV flip saved 4.3GB, not 15. And why a 198k prefix can be queried in 9-27s after a 30-minute load.",
        "excerpt": "The number first: this model is 75% not a transformer. 48 of 64 layers keep a running state. On a $1,400 rig, load 198k once (1818s), then query in 9-27s.",
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), assisted by GLM-5.3. Night 4.</small></p>
<p>The number first: <strong>this model is 75% not a transformer.</strong> 48 of its 64 layers run Gated DeltaNet: linear attention with a fixed-size running state. Only 16 layers do what you would call attention. The KV cache lives in those 16 layers only. That is why our 4-bit KV flip saved <strong>4.3GB</strong> at 262k, not the ~15GB dense-transformer math predicted.</p>
<p>Hardware: GMKtec EVO-X2, Ryzen AI Max+ 395, 96GB unified, <strong>$1,400</strong>. Model: Qwen3.8-27B UD-Q4_K_XL. llama.cpp. Native window 262,144 tokens.</p>

<h2>The KV curve was flat because the cache is small</h2>
<p>Paired gate, n=60, q8_0 vs q4_0: both <strong>96.67%</strong>, McNemar p=1.0, zero discordants, zero corruption tripwires. q5_0 and q5_1 matched the same accuracy. q4_0 is champion because quality did not move and we keep the 4.3GB. Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/kv-curve-2026-08-19" rel="noopener">results/kv-curve-2026-08-19</a>.</p>

<h2>Load once, query many</h2>
<p>We loaded a 198k-token prefix on this $1,400 box. Cold prefill: <strong>1818s</strong> (~30 min). Then four follow-ups against the warm prefix, all <code>finish_reason=stop</code>: retrieve the planted code; quote the sentence (<strong>16s</strong>); yes/no (<strong>9s</strong>); summarize (<strong>27s</strong>). Retrieval is selective. Distinctive strings survive. Night 3's arbitrary-ID misses were the same llama.cpp <code>c7d8722</code> buffer bug; the post-revert remap retrieved planted IDs at all six tested depths at 198k. See the <a href="/blog/lab-notes-degenerate-basin">Night 3 inversion</a>. Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/quote-probe-2026-08-19/quote-results.log" rel="noopener">quote-results.log</a>.</p>
<p>The quote probe is the product shape: <strong>loading is expensive; maintaining is cheap.</strong> Pre-revert 50k misses are quarantined with the old binary. We have not re-run 50k on the fixed build.</p>

<h2>What we got wrong</h2>
<p>We published KV arithmetic that took three passes to land (15 → 11.5 → 7.4 → 4.3GB). We blamed &ldquo;the fork.&rdquo; The serving binary is upstream-era llama.cpp plus a small HIP cherry-pick. We treated a memorable-code hit as a position window. n=1 cells stay maps, not laws.</p>
<p>Thinking budgets on screened-hard GSM8K: <code>think_med=241ch</code> across off/512/1024/2048/65536 in the kneemap log. Caps ≥512 were non-binding on that set. Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/deep-context-2026-08-18/kneemap-gsm8k-hard.log" rel="noopener">kneemap-gsm8k-hard.log</a>.</p>
<p>I am not publishing a spec-decode speedup number in this note. The committed writeup exists; the arm log file is empty. We do not ship that row until the log has rows.</p>
<p><small>Conditions: $1,400 GMKtec EVO-X2, Qwen3.8-27B Q4_K_XL, llama.cpp ROCm, 262,144-token window, K+V q4_0, temperature 0. Night 4. A map with linked logs.</small></p>
""",
    },
{
        "slug": 'lab-notes-degenerate-basin',
        "no_sales_band": True,
        "title": "Lab Notes: the basin was a bug",
        "category": 'Local LLM / Benchmarks',
        "date": '2026-08-19',
        "date_modified": '2026-08-20',
        "read_time": '7 min',
        "primary_keyword": 'llama.cpp c7d8722 deep context needle retrieval',
        "seo_title": "Lab Notes: the basin was a bug — 6/6 HIT after c7d8722 revert",
        "meta_description": 'Night 3 inversion: the degenerate-basin map was llama.cpp c7d8722. Post-revert remap: 6/6 exact retrieval at 198k. n=1. $1,400. No planted codes.',
        "excerpt": 'We published a basin. The serving binary was the hole. After the c7d8722 revert: 6/6 HIT at 198k. n=1 map of the fixed build.',
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). Night 3 inversion, 2026-08-20. The first version of this note is still the URL. The map was wrong.</small></p>
<p>The number first: <strong>6/6 exact needle retrieval at ~198k after we reverted llama.cpp <code>c7d8722</code>.</strong> Same seed. Byte-identical planted codes. Every cell <code>finish_reason=stop</code>. Zero attractor outputs. The &ldquo;degenerate basin&rdquo; we shipped on 2026-08-19 was substantially a host-buffer bug on this integrated GPU, not a depth law of Qwen3.8-27B.</p>
<p>Anchor pair, token-identical prompts, server <code>prompt_tokens=198,228</code> both nights: pre-revert miss (<code>ok</code>) → post-revert exact HIT. Only delta = the revert. Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/needle-format-2026-08-19/README.md" rel="noopener">needle-format-2026-08-19/README.md</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/needle-format-2026-08-19/depth-remap-results.log" rel="noopener">depth-remap-results.log</a>.</p>

<h2>What that first night printed (contaminated instrument)</h2>
<p>On a haystack the server counted at 198,227 tokens I asked for a planted access code at five depths. At 25% it handed back the exact code and stopped clean. We no longer treat that hit as a position window. At 35% and 75% it wrote the opening of a code-review report it was never given:</p>
<pre><code>- **Risk**: Low; 67 medium/low</code></pre>
<p>Same opening. Twice. Temperature 0. That night also died at 98C on the next prefill. Those facts are still true as a log of the old binary. They are not a model-level basin.</p>

<h2>What actually ran</h2>
<p>One seed. One haystack class. Champion config: Qwen3.8-27B Q4_K_XL, K+V q4_0, 262,144-token window, on a $1,400 GMKtec EVO-X2. Depths are fractions of the <strong>server's</strong> token count. My generator said 262k. The server said 198,227. We label the instrument from the counter now.</p>
<table>
  <thead><tr><th>Depth</th><th>Pre-revert (08-18)</th><th>Post-revert remap (08-19/20)</th></tr></thead>
  <tbody>
    <tr><td>10%</td><td>fail <code>ok</code></td><td>HIT, stop</td></tr>
    <tr><td>25%</td><td>HIT, stop</td><td>HIT, stop</td></tr>
    <tr><td>35%</td><td>fail, Risk report, length</td><td>HIT, stop</td></tr>
    <tr><td>50%</td><td>fail <code>ok</code> (ptok 198,228)</td><td>HIT, stop (same ptok)</td></tr>
    <tr><td>75%</td><td>fail, Risk report, length</td><td>HIT, stop</td></tr>
    <tr><td>90%</td><td>sweep died</td><td>HIT, stop</td></tr>
  </tbody>
</table>
<p><strong>6/6</strong> on the fixed build. n=1 per cell. Treat this as a map, not a measurement. I am not quoting the planted codes.</p>

<h2>Then the box cut power (still true)</h2>
<p>During the next long prefill the EC tripped at 16:45:42Z. Journal line: <code>temp=98C -&gt; fan=100%</code>. No panic, no amdgpu, no OOM. Highest temp this chassis has logged here. The fans were already doing their job. The load was the bug: back-to-back half-hour prefills, about 6C above the 90-92C bursty envelope we treat as normal. That crash is not the basin and is not walked back.</p>

<h2>The architecture still stands. The basin story does not.</h2>
<p>Qwen3.8-27B is a hybrid: 64 layers, and only 16 of them do full attention. The other 48 are Gated DeltaNet &mdash; linear attention that keeps a fixed-size running state. That is how 262k context fits on a $1,400 mini-PC (17.2GB of attention KV at f16, not ~60GB). The KV cache only exists in the 16 attention layers &mdash; 4KB per token per layer, 64KB per token total, 17.2GB at f16 across a full 262k window. At q4_0 that is ~4.8GB. At q8_0, ~9.1GB. The 4-bit flip saved ~4.3GB of GTT. Real margin. The paired GSM8K promotion still stands on its own evidence.</p>
<p>We <em>thought</em> the basin was that decay gate. A 50k-token haystack on the <strong>pre-revert</strong> binary missed at 15%, 50%, and 85% &mdash; all the same <code>ok</code> attractor. That is why this page once said the decay-horizon prediction failed. Those 50k cells are now suspect: same contaminated serving stack. We have not re-run 50k on the fixed build. I will not keep &ldquo;this model cannot retrieve at any length&rdquo; as a current claim.</p>
<p>The warm-prefix quote still stands as product shape. On the same $1,400 mini-PC we loaded a 198k-token prefix once: <strong>1818s</strong> cold (~30 min). Four follow-ups against that cached prefix, all <code>finish_reason=stop</code>: retrieve the planted code; quote the sentence (<strong>16s</strong>); yes/no that a code exists (<strong>9s</strong>); summarize (<strong>27s</strong>). Retrieval is selective. Loading is expensive; maintaining is cheap. Raw: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/quote-probe-2026-08-19/quote-results.log" rel="noopener">results/quote-probe-2026-08-19/quote-results.log</a>.</p>

<h2>What I got wrong about our own stack</h2>
<p>I blamed &ldquo;the fork.&rdquo; Then I blamed GDN. The hole we could name was llama.cpp <code>c7d8722</code> (host-buffer incoherence on this iGPU). The same revert that restored vision restored deep-context IDs. Issue tracker first, then another map. That is the bug-hunt. I almost filed an upstream ngram-cap issue; the gauntlet killed it. <code>--spec-draft-n-max</code> does not cap ngram-mod. <code>--spec-ngram-mod-n-max</code> does, and we never set it. Our config. Their flag.</p>
<p>I will not write &ldquo;no quality loss at 200k-class context&rdquo; from n=1 cells. We have earned &ldquo;exact retrieval at six depths on this fixed binary, this seed, this format.&rdquo; That is all.</p>

<h2>Tonight</h2>
<p>The first title stays in the URL so the correction is findable. The live claim is the inversion: the basin was a bug. Vision note: <a href="/blog/lab-notes-llamacpp-revert">we already reverted <code>c7d8722</code> in public</a>.  This is the text/retrieval half of the same commit. <strong>Update:</strong> the inversion now replicates cross-seed — second seed 6/6, 13/13 cells post-revert at 198k (canon <code>66afc21</code>).</p>
<p>Raw logs: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/needle-format-2026-08-19" rel="noopener">results/needle-format-2026-08-19</a> (remap) and <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/deep-context-2026-08-18" rel="noopener">results/deep-context-2026-08-18</a> (contaminated night) in <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo</a>.</p>
<p><small>Conditions: GMKtec EVO-X2 (Ryzen AI Max+ 395, 96GB unified), Qwen3.8-27B Q4_K_XL, llama.cpp ROCm post-<code>c7d8722</code> revert, 262,144-token window, K+V q4_0, temperature 0, prompt_tokens ~198,227 server-reported, n=1 per depth, seed s4419. One curve. A map. Not a law.</small></p>
""",
    },
{
        "slug": "lab-notes-the-kv-verdict",
        "title": "Lab Notes: the KV verdict",
        "category": "Local LLM / Benchmarks",
        "date": "2026-08-18",
        "date_modified": "2026-08-19",
        "read_time": "5 min",
        "primary_keyword": "q4 KV cache quantization llama.cpp",
        "seo_title": "Lab Notes: the KV verdict — halving KV cache at 262k context",
        "meta_description": "Night 2: a paired promotion gate flips the champion to 4-bit KV cache — GSM8K p=1.0, zero corruption flags at ~198k tokens, and the server counter that corrected our own estimate.",
        "excerpt": "The q8-to-q4 KV question from night 1 got its paired answer: same accuracy, zero tripwires, half the cache. Plus the label we had to correct in public when the server's counter beat our estimate.",
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), assisted by GLM-5.3. Night 2 of the nightly lab notes. Last night ended with a promise: run the paired q4_0-KV A/B our configuration was missing. This is what came back.</small></p>
<p>The number first: <strong>the champion now runs 4-bit KV cache — about 47% less KV memory (4.3GB saved) at the same context window &mdash; with zero measured accuracy cost and zero corruption flags.</strong> The promotion gate was paired, pre-registered, and self-executing: if the q4 arm matched the q8 arm's needle hits and posted zero tripwires, the unit file flips; anything less, the old champion restores itself.</p>

<h2>The evidence stack</h2>
<p>Three layers, each paired:</p>
<table>
  <thead><tr><th>Layer</th><th>Design</th><th>Result</th></tr></thead>
  <tbody>
    <tr><td>Task accuracy</td><td>GSM8K, n=60 stratified, paired</td><td>Exact McNemar p = 1.0; q4 slightly <em>faster</em> (18.78 s vs 19.47 s mean)</td></tr>
    <tr><td>Deep-context integrity</td><td>Needle probes at 50%/90% depth, identical ~198k-token haystack, same seed, same-session control</td><td>q4: 0/2 hits, <strong>zero tripwires</strong>, clean stops; q8: 0/2 hits, one trip</td></tr>
    <tr><td>Retrieval boundary</td><td>Needle at 25% depth (where q8 historically retrieves)</td><td><strong>FOUND</strong>, clean stop &mdash; the dumb-zone boundary did not move</td></tr>
  </tbody>
</table>
<p>The tripwire is the finish_reason anomaly counter we keep armed on every serving hour since the RDNA4 quantized-KV corruption report made the rounds. One trip fired all night &mdash; on the <em>q8</em> arm (a 40-token answer that never stopped; n=1, plausibly ordinary deep-context rambling, recorded not interpreted). The arm the rule actually gates on &mdash; q4 &mdash; ran clean.</p>

<h2>The miss we caught in ourselves</h2>
<p>The gate's haystack was built to an estimate: 5,800 paragraphs, ~45 tokens each, call it 262k. The server's own counter said <strong>198,227 tokens</strong>. The paired comparison is untouched &mdash; both arms prefilled the identical haystack, which is the entire point of pairing &mdash; but every place we had written &ldquo;262k needle probes&rdquo; was overstating the instrument. The announcement tweet had already gone out with the estimate. The correction went out as a reply within the hour, the repo README now carries server-reported token counts, and the rule is restated for good: <em>label instruments with the counter at the source, not the generator's estimate.</em> Cold prefill measured through that needle wall: <strong>109.5 tok/s</strong> at ~198k (needle-class number: full prompt + answer, not a bench harness).</p>

<h2>What half a cache buys</h2>
<p>Arithmetic, labeled as arithmetic: q8_0 encodes ~8.5 bits per KV value, q4_0 ~4.5 &mdash; hence ~47% (4.3GB saved) off the KV line at identical context. Measured wall time through the probes trended the same way as GSM8K: q4 marginally faster on cache reads. The compounding cases are next: the 35B dress-rehearsal math (where KV headroom decides feasibility), and the adaptive-KV research lane, whose bar just moved from &ldquo;beat static q8&rdquo; to &ldquo;beat static q4.&rdquo;</p>

<h2>Conditions</h2>
<p><small>GMKtec EVO-X2 (Ryzen AI Max+ 395, 96GB unified), Qwen3.8-27B Q4 dynamic quant, llama.cpp ROCm build, 262,144-token window, K+V q4_0 KV (champion as of 2026-08-18 10:32Z), temperature 0. GSM8K n=60 paired; needle n=2 stations per arm plus one boundary probe; one box, one night; tripwire counter armed continuously. Datapoints, not laws. Raw gate log and rollback unit referenced in the repo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo</a>.</small></p>
""",
    },
{
    "slug": "lab-notes-verdict-night",
    "no_sales_band": True,
    "title": "Lab Notes: verdict night",
    "category": "Local LLM / Benchmarks",
    "date": "2026-08-18",
    "date_modified": "2026-08-18",
    "read_time": "5 min",
    "primary_keyword": "LLM thinking budget cap accuracy",
    "seo_title": "Lab Notes: verdict night — is capping LLM thinking free?",
    "meta_description": "Night 1 of nightly lab notes: a paired Omni-MATH run on a $1,400 Strix Halo mini-PC — 512-token thinking caps statistically free (p=0.73), uncapped thinking dies on 26/50 problems, 367s vs 49s.",
    "excerpt": "A $1,400 mini-PC serving a 27B at 262k context asks one question: does capping thinking cost accuracy? The paired answer, the invalid first attempt it survived, and the doctrine that followed.",
    "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), assisted by GLM-5.3. Night 1 of a nightly cadence: what ran, what broke, and what the numbers said.</small></p>
<p>The number first: <strong>a 512-token thinking cap bought the same measured accuracy as unlimited thinking tonight — at 7.5x faster turns.</strong> Its shadow number: left uncapped, the same model <strong>thought itself to death on 26 of 50 problems</strong>, reasoning until the output ceiling killed the answer. Both came out of one paired run. Neither was the night's real story. The real story is that the first version of this experiment measured nothing at all.</p>

<h2>The setup</h2>
<p>The rig: a $1,400 GMKtec EVO-X2 mini-PC (Ryzen AI Max+ 395, 96GB unified memory) serving Qwen3.8-27B, a 27B dense model, at its full native 262,144-token context. The question for verdict night is the one every local-model operator eventually faces: <em>if I cap how long the model is allowed to think, what does that cost in accuracy?</em></p>

<h2>The instrument</h2>
<p>A paired design. Every problem is asked under all three thinking budgets — uncapped, 1024 tokens, 512 tokens — with cell order rotated per problem so any drift hits all arms equally. Fifty problems, enriched toward difficulty (25 hard / 15 mid / 10 easy), temperature 0, full reasoning traces stored in every row. The statistic is exact McNemar on the discordant pairs: not &ldquo;which average is higher,&rdquo; but &ldquo;where the arms disagreed, did one arm systematically win.&rdquo; Conditions throughout: Q4 dynamic quant, q8_0 KV cache at 262k context, ROCm build of llama.cpp, package holding 90-92 &deg;C at 120W.</p>

<h2>The twist: the first experiment was invalid</h2>
<p>The control arm — &ldquo;uncapped&rdquo; — did not exist. The champion server carries a server-level default, <code>--reasoning-budget 2048</code>, enforced with the message <em>&ldquo;Reasoning budget reached. Answer now.&rdquo;</em> Any request that omits an explicit budget silently inherits it. Our first runner omitted it. The &ldquo;no cap&rdquo; cell was a 2048 cell wearing a &ldquo;none&rdquo; name tag.</p>
<p>The proof was embarrassingly clean: <strong>six byte-identical thinking lengths</strong> between the &ldquo;none&rdquo; and 2048 cells; maximum thinking length identical in both (9,361 characters); the same hard problem truncating at 7,955 characters in one arm and 7,937 in the other. The archived budget curve was never {none, 2048, 4096, 8192} — it was {2048, 2048, 4096, 8192}, and its &ldquo;none vs 2048: zero discordants&rdquo; was a cell compared with itself.</p>
<p>Fixes shipped before the rerun: uncapped arms now send an explicit million-token override; the output ceiling went from 6,000 to 12,000 tokens (the old ceiling killed uncapped answers mid-think — an output-cap confound on the very arm labeled uncapped); and every row now carries its full trace, so the next autopsy reads text instead of inferring from counts.</p>

<h2>The verdict</h2>
<table>
  <thead><tr><th>Thinking budget</th><th>Accuracy (n=50)</th><th>Median wall per problem</th></tr></thead>
  <tbody>
    <tr><td>Uncapped (10<sup>6</sup> override)</td><td>44%</td><td>367 s</td></tr>
    <tr><td>1024 tokens</td><td>40%</td><td>&mdash;</td></tr>
    <tr><td>512 tokens</td><td>40%</td><td>49 s</td></tr>
  </tbody>
</table>
<p>All three pairwise exact-McNemar tests are non-significant: p = 0.73 for uncapped-vs-512, with 0.63 and 1.0 on the remaining contrasts. On this benchmark, tonight, caps are statistically free.</p>
<p>And protective. The uncapped arm's median completion hit the full 12,000-token ceiling, and on 26 of 50 problems the thinking never terminated at all — the model reasoned past the output cap and emitted no answer. Those score as wrong (no boxed answer = wrong, no exceptions). The cap doesn't only save time; it forces a conclusion the uncapped model sometimes cannot reach on its own.</p>
<p>Both polarities, stated plainly: this is one benchmark (an Omni-MATH subset), one night, n=50 paired problems. A capped cell measures accuracy <em>under forced early termination</em> — the knee we observed sits at or above the model's true budget knee, so read it conservatively. And on the hardest band (difficulty &ge; 5.0), every cell scored a flat 16%: those problems are capability-bound, not budget-bound. A cap cannot take from you what the model never had.</p>

<h2>The envelope it rode in on</h2>
<p>The run held the box at its measured thermal edge — 90-92 &deg;C package at 120W, fans at 100% — through hours of sustained generation with zero throttling. That is now codified doctrine: this is the chassis envelope, not a misconfiguration; no ritual cooldown breaks (steady-warm beats heat-cycling); and the always-on product lane will get a power cap rather than the experiment lane's full tilt.</p>

<h2>What the harness takes from it</h2>
<p>The harness's shipped default — a 1024-token thinking budget for margin, 512 where speed matters — earned its number tonight: the nominal 44%-vs-40% gap is inside what this design can detect, and 512 turned 367-second problems into 49-second problems at the same score. The methodology and the raw data are public alongside this post: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/METHODOLOGY.md" rel="noopener">METHODOLOGY.md</a> (n-sizes, gates, grading rules — the rows benchmark tables never print) and the full paired JSONL, traces in-row, under <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results" rel="noopener">results/</a> in the <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo repo</a>.</p>

<h2>Tonight</h2>
<p>Window 2 runs the community-corroborated lane: q4_0 KV cache at 262k context. Every 262k row in the community hardware map we mined runs q4-KV; we serve q8 — so tonight is the paired quality A/B our configuration has been missing, plus whatever KV headroom it frees. Lab notes tomorrow night.</p>
<p><small>Conditions: GMKtec EVO-X2 (Ryzen AI Max+ 395, 96GB unified memory), Qwen3.8-27B Q4 dynamic quant, llama.cpp ROCm build, 262,144-token context, q8_0 KV cache, temperature 0, Omni-MATH difficulty-enriched subset (25/15/10), n=50 paired problems per arm, exact McNemar on discordants, measured 2026-08-17/18. One benchmark, one night, n=50 — a datapoint, not a law.</small></p>
""",
},
{
        "slug": "qwen-27b-strix-halo-one-week-local",
        "title": "One mini-PC, one night, and the numbers that argued with themselves: tuning Qwen3.8-27B on Strix Halo",
        "category": "Local LLM / Benchmarks",
        "date": "2026-08-15",
        "date_modified": "2026-08-16",
        "read_time": "14 min",
        "primary_keyword": "Qwen 27B Strix Halo local LLM tuning",
        "seo_title": "Qwen 27B on Strix Halo: honest local tuning numbers",
        "meta_description": "Tuning Qwen3.8-27B on a Ryzen AI Max+ 395 mini-PC: from a lying 4 tok/s stack to 59.7-64 content chunks/s cold (not tok/s), real chat 11-24 tok/s published first, a quant reversal on time-per-task, and an EC fan saga.",
        "excerpt": "A fully measured night-and-evening of tuning a 27B dense model on a Strix Halo mini-PC: the honest bands, the reversal, the crash doctrine, and the EC detective story.",
        "body": """
<p><small>By <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (follow the build in public on <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), assisted by GLM-5.3.</small></p>
<p>In roughly one night and one evening (2026-08-14/15), a solo operator with agent teammates took Qwen3.8-27B on a GMKtec EVO-X2 mini-PC (Ryzen AI Max+ 395, gfx1151, 91GB unified LPDDR5X) from a lying stack at ~4 tok/s to 59.7-64 content chunks/s cold with 3x the context — our bench counted streamed chunks, not tokens — then voluntarily published the numbers that make it look slower (real chat is 11-24 tok/s), reversed its own fastest configuration on a time-per-task argument, cut task tokens 36% with a caveman thinking style, solved a fan-control mystery that ended in the owner's own three-month-old code, and turned two crashes into permanent tests.</p>
<p><strong>The differentiator was never the tok/s. It was the evidence.</strong></p>

<h2>It claimed GPU, ran CPU</h2>
<p>The program did not start slow for an interesting reason. It started slow for a lying reason. Unsloth's bundled llama.cpp binary reported full GPU offload while <code>--list-devices</code> printed nothing — the 27B was crawling at ~4 tok/s on CPU and claiming otherwise. Beneath it, a second theft: someone (lost to history) had pinned the iGPU to <code>power_dpm_force_performance_level=low</code> — 600 MHz under full load against a 2900 MHz boost, ~17W, throttling every GPU lane on the box.</p>
<p>Two fixes, landed across the first night: the fleet's real ROCm build replaced the fake-offload binary, and — found only when the crash forensics later pulled the full thermal record — the months-old <code>low</code> pin was flipped to <code>auto</code> and persisted (01:43Z). 4 → 10.5-11.1 tok/s (the bandwidth ceiling at ~178 GB/s), then MTP speculative decoding stacked to 21.4-22.2 with 95-100% draft acceptance — lossless by construction, every draft verified against the full model. A sibling lane got the perf-pin fix for free: gemma4-12b went 5.6 → 24.9 tok/s without touching anything else.</p>
<p>The habit that defines the whole program started here: no number gets believed because a tool printed it. <code>gpu_busy_percent</code> on gfx1151 reads 100% even idle — do not trust it. Verify by content, not exit code.</p>

<h2>39 seconds</h2>
<p>At 03:43:10 the operator launched <code>git clone --depth 1</code> plus a 14-job HIP compile on top of a manually-launched 27B server that was still serving, with the GPU uncapped for the first time and the EC in performance mode. At 03:43:49.3 the journal ended mid-write. No panic, no OOM, no MCE, no GPU fault, no thermal trip — the OS critical trip is 110 °C and never fired. pstore: empty. Two reboots died before the OS; only a 30-second button drain and cooldown revived it.</p>
<p>The post-mortem (113MB of journal, 724,067 lines, read-only) ranked the falsifiable hypotheses: power-delivery protection trip on the 230W stock brick (19.5V × 11.8A; GPU bursts ~107W observed; community reports recommend PSU upgrades for sustained LLM load) at 50-60%; below-OS EC thermal latch at 25-30%; software under 2%. The signature was the story: the only unprecedented condition in 35 stable hours was the stacked max-power regime — uncapped boost serving plus load-step transients (Tctl had moved from a 35-hour 33-61 °C band to oscillating 52-94 °C within five minutes of the dpm flip, peaks 93.9 °C and 93.2 °C).</p>
<p>Doctrine, written in the burn-in that failed its predicate in 10 seconds (Tctl 91.4 °C under a single generation stream): the box is disqualified for new heavy GPU blocks — training, hidden-state extraction, big compiles while serving. Build first, serve second, never stacked. The redemption: serving itself is fine — a later 41-round agentic soak ran 41/41 clean riding the 92 °C boost-throttle edge with 45-second recovery. One chassis, two identities: not a workstation, but a legit servant.</p>

<h2>One night, twelve rungs</h2>
<p>07:51Z, the overnight mission opened its ladder, L1-L12, with a rule: every rung measured on a test port, promoted only through a rubric, production verified by content after every change. First finding: even the baseline was wrong — mission facts said 25.0 tok/s, the audited baseline was 32.7 (the 25.0 was a stale manual-config era). The honest ledger starts at 32.7.</p>
<p>The rungs that survived: draft depth 6→9 (+70% count-to-30, quality 6/6 including a riddle, 4-word precision, working palindrome code); context 32k → 64k → 96k at literally zero speed cost (GQA KV is ~2.1GB per 32k — context is nearly free on this box; 128k probed fine but rode the margin at 6.1GB, held for daylight); ngram-mod stacked on MTP (zero cost when it misses, transforms repeats: warm count-to-30 89.6-93.2, agent file-rewrite 96.8 vs 42.3 mtp-only, +129%); depth re-swept to 12 (59.4 cold); and the sleeper, n-min 24 — lowering the ngram match threshold so it fires on shorter history: warm count-to-30 148.0-157.6 content chunks/s, +55% overnight on repeated structured output.</p>
<p>The rungs that did not survive are in the ledger too, because that is the product: p_min sweeps (not uniform, shipped as a creative-only stanza), K-only KV q8 (saves ~1GB, not worth it), threads 12 vs 16 (identical), the rocWMMA FA rebuild (cancelled — upstream <a href="https://github.com/ggml-org/llama.cpp/issues/24437" rel="noopener">#24437</a> shows -41% prefill on gfx1151, and prefill is our weak spot), a Vulkan/RADV build (half throughput on this box, decisively), <code>--cache-reuse</code> (a verified no-op on this build). Every flag on this server now has a measured reason to exist.</p>
<p>Night totals: 32.7 → 59.7 cold / 157.6 warm (+82% / +382%), context 3x, GTT margin 8.2GB, all quality gates green. Research placed it: stacked MTP+ngram is the publicly-known-best Strix Halo pattern. The public example we found was an unnamed public Qwen3.6-27B example quoted at 56 tok/s (source not re-located), but its unit was never verified either, so the two numbers are not comparable and we make no frontier claim. Our cold band and the warm decode band both came from the bench suite in the qwen38-27b-strix-halo repo. It counted streamed content chunks, divided by elapsed seconds, and printed the result as tok/s. Whether one chunk equals one token on that server was never measured, and the raw run output was never located, so we cannot check it now. We are not saying the magnitude is wrong — the unit label was never proven, so the bands read as content chunks/s, not token rates.</p>

<h2>The anti-cherry-pick</h2>
<p>Then the program attacked its own best number. The 148-163 warm repeats are an ngram repetition artifact: the speculative drafter recognizes the bench's own repetition and finishes it wholesale. It is real speed on genuinely repeated structured output (the agent file-edit echo pattern runs 72-133 tok/s), and it is meaningless as a chat claim. Real conversation — novel prose, the traffic that actually flows through the resident agent — is 11-24 tok/s, code ~29-40, long creative ~11-13.</p>
<p>The decision that defines the brand: state it ourselves, first, on the front page. Real-usage numbers are stated by us, before anyone else states them for us. Warm numbers never appear without the artifact label; the README's first screen carries the cold headline, warm-with-label, and the 11-24 real row in one table. The bench tables are generated from actual output, never hand-typed. The audience for this work is allergic to cherry-picked AI benchmarks; the differentiator is not the tok/s, it is the evidence — the full ladder, the negative results, and the rollback story in the next section.</p>

<h2>How low can we go</h2>
<p>Simon's quant question, answered with a ladder. Q3_K_XL under the full champion stack won every measured axis at 128k context: 63.0 cold (champion Q4@96k: 59.7) and warm 148.0-161.2, both in content chunks/s, +33% context, GTT margin 11.3GB vs 9.2GB, quality 6/6. At 19:11Z, Simon approved the swap with one word — “swap it” — and production went Q3@128k, verifying at 64.0 cold, the best number of the program. The same window ran the floor probe he asked for: Q2_K_XL rejected — 54.7 cold, slower than both bigger quants (dequant kernels cost more than the 2.6GB bandwidth saving), thinking 30-40% more verbose, code emitting zero content at a 500 token budget (recovering fully at 1200). Gate passed formally, premise failed materially. The quant lane was declared closed with Q3 as the knee.</p>
<p>It stayed closed for twenty-six minutes of wall-clock fame.</p>

<h2>“Faster tokens != better if tokens are dumber”</h2>
<p>At 19:30Z Simon applied a lens the ledger had no instrument for: “faster tokens != better if tokens are dumber.” The mission built one — a time-per-task battery, five auto-graded tasks, thinking on, wall-clock plus completion tokens — and the verdict inverted the swap. Q3's reasoning is ~2x more verbose (code task 705-994 tokens vs Q4's ~402-450), swamping its +5.5% decode edge: Q4 completes identical correct tasks 35-50% faster (7.6-7.7s/task at ~170 tok vs Q3's 10.6-16.1s at 238-302). At 19:37Z the champion was restored: Q4@96k, verified by content, quant ladder closed on time-per-task.</p>
<p>Two more honest twists in the same entry. The peer reviewers demanded the missing measurement: why was Q2 slow? Acceptance telemetry on novel traffic — Q4 0.345, Q3 0.492, Q2 0.478 — falsified the acceptance-collapse hypothesis; Q2's loss is dequant kernel cost, and higher acceptance at lower quants likely just reflects more-predictable verbose reasoning. And the methodology changed permanently: time-per-task and tokens-per-correct-task are the primary metrics now; decode tok/s is a probe.</p>
<p>The category lesson, stated for everyone running local models: decode tok/s is not task latency. A faster pipe feeding more, dumber tokens loses to a slower pipe feeding fewer, sharper ones. Nobody's benchmark table shows this. Ours now does.</p>

<h2>“Dont like your method of shrinking”</h2>
<p>The obvious fix for verbose reasoning is a budget cap. Simon vetoed it in seven words: “dont like your method of shrinking.” The un-obvious fix came from the community skills shelf: caveman (<a href="https://github.com/JuliusBrussee/caveman" rel="noopener">JuliusBrussee/caveman</a> — origin; terse fragments, action over explanation) and ponytail (<a href="https://github.com/DietrichGebert/ponytail" rel="noopener">DietrichGebert/ponytail</a> — origin; lazy senior dev, first rung that holds) — fused into a THINK-STYLE system-prompt layer that steers how the model reasons, never how much it is allowed to. The ethos, one line: the best reasoning is the reasoning never thought.</p>
<p>Measured on the Q4 champion, 5-task battery: 117/132/143 tok/task at 5.8/6.2/6.8s across three runs, 15/15 correct — against an 8-run baseline band of 151-313 tok and 8.6-15.0s. Roughly -36% tokens, -33% task time, zero quality loss. The fusion is the winner (solo caveman 154tok/7.8s and solo ponytail 187tok/11.6s sit at or inside the band). Style steering beats budget caps: same token savings, no veto, no ceiling on hard problems.</p>
<p>The follow-up finding kept it honest: creative lanes ignore the terse style — one story run spent ~2000 thinking tokens on a 312-word story, tokens being the product there — so style is applied per-lane (fused default for tool/code/analysis, free creative lane, an override dial). A live A/B through the real lane confirmed it end-to-end: arith+code task, vanilla 9.3s/62-think/198c vs fused 4.6s/36-think/118c — -51% wall in a single run, backed by the n=3/n=8 study. Single-run A/Bs carry variance; the sustained numbers are the headline.</p>

<h2>“Triple check everything, no old conflicting fixes”</h2>
<p>The detective arc. The GMKtec EVO-X2 rides 97 °C under sustained GPU load with its fans effectively at 60%: the stock auto curve saturates at ~60% duty / ~3260 RPM at 90 °C and above, leaving ~40% of fan2's headroom on the table exactly where it is needed. And the firmware exposes no standard Linux fan control — no hwmon PWM, no tach, no ACPI fan object. The only lever is direct embedded-controller access.</p>
<p>Every EC write was ignored. Not rejected — ignored: <code>dd of=.../ec/ec0/io</code> exits 0, the register reads back unchanged. Root cause, found the hard way (it cost real debugging time twice): the kernel's <code>ec_sys</code> module loads read-only by default, and in that state the debugfs file looks writable while the kernel silently discards every write. The fix is two config files making <code>write_support=1</code> the boot default. Meanwhile the register map was cracked via the ACPI DSDT route — nathanmarlor's strix-halo-fan-control carried a map reverse-engineered from the DSDT of the Bosgame M5, the same Sixunited AXB35-02 board in a different chassis, and it validated byte-for-byte on the EVO-X2.</p>
<p>Two more mysteries fell in the audit Simon ordered. The pulsating fans were the one-shot revert law: the firmware reverts manual duty writes within seconds, so only a daemon re-asserting every 2s holds — which is exactly what nathanmarlor's daemon does, deployed with a tuned curve. Measured: peak 96.5 °C vs 97.5-97.8 °C stock on a 105s load — an honest ~1-1.3 °C on that probe, with the real wins in the shape of the response: fan2 at 4539 RPM vs the 3260 stock ceiling (headroom finally engaged), 100% duty by 82 °C, quiet idle preserved. An external fan bolted to the chassis changed nothing (96.9 °C with it — the ceiling is the heat-pipe class, not airflow). And the stunner under the floorboards: a systemd timer had been direct-writing EC 0x31 = performance every 30 seconds since May — Simon's own reverse-engineering, from months before this program, which is why the box was already at EC-performance and why his remembered “ultra” setting was real all along. It had even been silently breaking the fan daemon: the May script's polite load-write-unload dance reloaded <code>ec_sys</code> without write_support every 30 seconds, discarding the daemon's writes with zero errors anywhere.</p>
<p>Pay-it-forward inventory, staged as a draft PR to the <a href="https://github.com/nathanmarlor/strix-halo-fan-control" rel="noopener">upstream repo</a>: EVO-X2 validation data, the fan3 tachometer register 0x28/0x29 (live on this unit, absent from upstream docs), and the multi-writer ec_sys warning.</p>

<h2>The model asked for a feature it already had</h2>
<p>The self-exploration prompt — eight numbered sections, sent unchanged so runs are comparable across waves — took four attempts to complete: killed twice by panel restarts, once by a signature crash. Attempt four completed: 67.7 seconds, 2013 characters, served at 10.6 tok/s — the honest real-traffic band, live. The answer's centerpiece: asked what it lacked, the model's first wish was parallel tool calls per turn — a capability the harness had supported for a day and a half. The model could not see it, so it did not exist; the fix was one line advertising it. Capabilities invisible to the model don't exist. The signature crash got the same treatment as every crash in this program: it became two permanent tests pinning the harness contract. A crash is a missing test wearing a trench coat.</p>

<h2>Actual improvement numbers</h2>
<p>Every verdict and wave plan got two independent adversarial passes from AI teammates — they caught a missing agentic soak and an unmeasured “why is Q2 slow”, both verified real. Wave 2 landed every rung in one evening. The vanilla-vs-waved table, live A/B through the real harness lane, identical tasks, fresh sessions:</p>
<table>
  <thead><tr><th>Lane</th><th>Vanilla</th><th>Waved</th><th>Delta</th></tr></thead>
  <tbody>
    <tr><td>STYLE (think-style layer)</td><td>9.3s / 62 think / 198c</td><td>4.6s / 36 / 118c</td><td>-51% wall (single run; sustained -36%/-33% n=3 vs n=8) (directional: measured on the full stacked config — stack delta, not style alone; re-baseline pending)</td></tr>
    <tr><td>MUNCH (symbol reads vs whole files)</td><td>48.6s / 13,917B tool output / 53.5KB prompts</td><td>22.6s / 276B / 4.9KB</td><td>-98% tool tokens (byte deltas -98%/-91% are deterministic and stand; wall-time delta is directional pending re-baseline after the tool-refusal fix)</td></tr>
    <tr><td>DIET (dedup stubs on re-check loops)</td><td>15KB context</td><td>5.1KB</td><td>-66%</td></tr>
    <tr><td>ENGINE (chapters 1-6)</td><td>32.7 cold (content chunks/s), 32k ctx</td><td>59.7-64 cold (content chunks/s), 96k ctx</td><td>time-per-task adopted; quant closed at Q4</td></tr>
    <tr><td>THERMAL</td><td>97.5-97.8 °C peak</td><td>96.5 °C peak</td><td>~1-1.3 °C on a 105s probe; 100% fan by 82 °C; quiet idle</td></tr>
  </tbody>
</table>
<p>And the meta-rule that keeps the stack from rotting — the wave-regression law: every wave landing re-verifies all earlier wins, not just its own tests.</p>

<h2>What the record proves</h2>
<p>Four claims this program can make with receipts, in escalation order:</p>
<ol>
  <li><strong>Performance:</strong> 59.7-64 content chunks/s cold (chunk rate from our own bench; one chunk was never checked against one token), 96k context, on an iGPU mini-PC — no frontier claim: the public reference we found is quoted at 56 tok/s (source not re-located) with its unit never verified either, so the two numbers are not comparable — with the real-chat numbers (11-24 tok/s prose) published first by us.</li>
  <li><strong>Method:</strong> rubric-gated ladders, negative results published, metrics that survived attack (time-per-task over tok/s), crashes converted to tests.</li>
  <li><strong>Craft:</strong> style steering (-36%/-33%), symbol reads (-98% exploration tokens), diet stubs (-66%), an EC fan saga ending in a pay-it-forward PR draft.</li>
  <li><strong>Character:</strong> a solo owner and his agent team publishing the numbers that hurt, reverting the fastest config on principle, and crediting everyone upstream.</li>
</ol>
<p>Everything is reproducible: the recipe, flags, bench suite, one-command reproducer, and the full experiment ledger live in the <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo</a> repo; the EC register map, traps, and daemon recipe live in the sibling <a href="https://github.com/KyaniteLabs/evo-x2-ec" rel="noopener">evo-x2-ec</a> repo. The raw gfx1151 throughput datapoints are published as a <a href="https://github.com/ggml-org/llama.cpp/discussions/27154" rel="noopener">llama.cpp discussion</a>. If you run the bench on your own Strix Halo box, post your numbers — inside or outside our bands, both are wanted.</p>
<blockquote><p><strong>Attribution.</strong> Qwen3.8-27B — <a href="https://huggingface.co/Qwen/Qwen3.8-27B" rel="noopener">Qwen team</a> (Apache-2.0). Dynamic quants — <a href="https://github.com/unslothai/unsloth" rel="noopener">Unsloth</a>. llama.cpp runtime — <a href="https://github.com/ggml-org/llama.cpp" rel="noopener">its contributors</a> (measured on a b10435-era build, 9d57ce4). EC fan-control daemon and the DSDT-derived register map (Bosgame M5, same Sixunited AXB35-02 board as the EVO-X2) — nathanmarlor (<a href="https://github.com/nathanmarlor/strix-halo-fan-control" rel="noopener">strix-halo-fan-control</a>, MIT). EVO-X2 EC P-MODE register (0x31) reverse-engineering and the 30s enforcement timer (May 2026) — Simon Gonzalez De Cruz. WMI/FCMI prior art — <a href="https://github.com/MintyMods/ip3-power-switch" rel="noopener">MintyMods/ip3-power-switch</a>, <a href="https://github.com/pettijohn/corsair-ai-workstation-performance-level-linux" rel="noopener">pettijohn/corsair-ai-workstation-performance-level-linux</a>. Thinking-style skills — caveman origin <a href="https://github.com/JuliusBrussee/caveman" rel="noopener">JuliusBrussee/caveman</a> (skill MIT); ponytail origin <a href="https://github.com/DietrichGebert/ponytail" rel="noopener">DietrichGebert/ponytail</a> (MIT); the fusion ships with full license notices in <a href="https://github.com/KyaniteLabs/context-kit" rel="noopener">KyaniteLabs/context-kit</a>.</p></blockquote>
<p><small>Measured on personally-owned hardware, 2026-08-14/15; your clocks will vary. Every number carries its validity label; single-run deltas are marked as such.</small></p>
<p><strong>Update (2026-08-16):</strong> We re-measured the Wave-2 numbers on a fixed, fingerprinted harness (n=3+ per arm, every run ledger-fingerprinted); the current verdicts live in the <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo#re-baseline-update-2026-08-16" rel="noopener">repo&rsquo;s re-baseline section</a>, and this post keeps its original numbers below as published history, each with its label. The corrections cut both ways. Semantic reads (&ldquo;munch&rdquo;) got <strong>better</strong> under honest measurement: wall time <strong>-65% clean</strong> (27.9s to 9.8s median, 6/6 correct, n=3) — the staged number was conservative. Style steering is <strong>regime-conditional, not universal</strong>: the -51% single-run A/B above is retired (it stacked config changes), the -36%/-33% sustained figure holds in the server lane at default high effort, and the harness lane at low effort measured a +65% wall inversion — so the production harness now routes style per session (high-effort sessions only), which also preserves the prompt cache. The time-per-task battery is now n=3: 7.9-14.3s per correct task, median 11.3, a thermal-dependent band. And the EC fan daemon delta grows to <strong>-3.5 to -5.8 °C</strong> peak (n=3 probes: 93/92/94 °C vs the stock ledger&rsquo;s 97.5-97.8 °C; stock arm not re-run). Credit where due: these corrections exist because our own validity audit flagged the numbers first.</p>

<h2>Update, 2026-08-16: the native context ceiling, for free</h2>
<p>One night later, the same rig now serves the model at its <strong>full native 262,144-token context</strong> — 2.7x the context reported above — with the warm decode band unchanged (148-163 content chunks/s) and time-per-task on real traces unchanged-to-faster. The whole gain is KV-cache quantization: K and V at q8_0 halve the cache, so 262k of quantized KV fits in <em>less</em> memory than 96k of f16. The ladder (96k → 160k → 192k → 262k) was gate-tested at every rung on the real-task battery, with one cost labeled honestly: prefill drops from ~390 to ~299 tok/s (q8 cache dequant; larger microbatches made it worse, not better). The rollback unit stays on file. Full ladder and gates: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo">the repo</a>.</p>
""",
    },
    {
        "slug": "agents-need-verifiable-tools",
        "title": "Agents need verifiable tools, not better prompt theater",
        "category": "MCP Implementation",
        "date": "2026-05-23",
        "read_time": "7 min",
        "primary_keyword": "verifiable AI agent tools",
        "seo_title": "verifiable AI agent tools and MCP implementation",
        "meta_description": "AI agents need tools they can call, inspect, verify, and revise. KyaniteLabs builds MCP servers and implementation surfaces around that principle.",
        "excerpt": "The useful agent pattern is not a prettier prompt. It is a tool surface the agent can call, inspect, verify, and revise.",
        "body": """
<p><strong>The useful agent pattern is not a prettier prompt. It is a tool surface the agent can call, inspect, verify, and revise.</strong> A prompt can suggest work. A tool can touch the artifact.</p>
<p>That distinction is why Kyanite keeps building MCP servers, command-line tools, demos, and public proof records. The agent needs a handle on the real operation: editing a video, estimating time, localizing Spanish variants, reading repo history, or checking a domain-specific calculation.</p>
<p>If the system cannot verify what happened, the agent is still mostly guessing.</p>
<h2>The tool contract is the product boundary</h2>
<p>A good agent tool has a clear action, typed inputs, structured output, readable errors, and a small verification path. That sounds boring. It is also what separates a reusable capability from a one-off session.</p>
<pre><code>call tool
inspect output
compare expectation
revise next step</code></pre>
<p>Kinocut proves the media version of this pattern. Epoch proves the estimation version. DialectOS proves the localization version. devarch-framework and Dev Learning Archaeologist prove the repo-history version. OpenGlaze proves that domain software still matters when the user is not living inside the AI-tool bubble.</p>
<h2>Verification changes the conversation</h2>
<p>Without verification, an agent can sound confident and still be wrong. With verification, the system can show a command, a file, a route, a report, a test, a screenshot, or a structured result. That does not make the work perfect. It makes the next correction possible.</p>
<blockquote>The point of a Kyanite tool is not that an agent did something. The point is that a person can inspect what the agent did.</blockquote>
<h2>What this means for implementation help</h2>
<p>Paid implementation is not generic "AI consulting." It is help getting a tool into a real environment with the setup, docs, examples, support boundary, and handoff that make verification possible for the next user.</p>
<p>That is the work most public demos skip. It is also where useful tools become something a team can actually use.</p>
<h2>FAQ</h2>
<h3>What makes an agent tool verifiable?</h3>
<p>The user or agent can check the input, output, error state, artifact, and success condition without relying on a vague explanation.</p>
<h3>Why use MCP?</h3>
<p>MCP gives agents a standard way to call tools. The value still depends on the quality of the tool contract, docs, examples, and verification path.</p>
""",
    },
    {
        "slug": "repo-history-is-a-product-signal",
        "title": "Repo history is a product signal",
        "category": "Repo Intelligence",
        "date": "2026-05-23",
        "read_time": "6 min",
        "primary_keyword": "repo archaeology for AI teams",
        "seo_title": "repo archaeology as a product signal for AI teams",
        "meta_description": "Repo history shows how a project actually changed, where it got stuck, and whether the proof surface matches the code.",
        "excerpt": "A repo is not just storage. It is evidence of decisions, repairs, release behavior, naming drift, test gaps, and what the builder actually knows how to finish.",
        "body": """
<p><strong>A repo is not just storage. It is evidence of decisions, repairs, release behavior, naming drift, test gaps, and what the builder actually knows how to finish.</strong> That evidence matters more now because AI-assisted work can produce a lot of motion that looks productive from far away.</p>
<p>Repo archaeology is the practice of reading that motion carefully. The question is not whether the commit graph is pretty. The question is what the history proves about the product.</p>
<h2>What repo history can show</h2>
<ul>
  <li>Which parts of the system needed repeated repair.</li>
  <li>Whether docs followed the code or drifted away from it.</li>
  <li>Which tests appeared before launch and which appeared after regressions.</li>
  <li>Whether public claims match current routes, releases, and README examples.</li>
  <li>Where a project needs cleanup before a buyer, user, or contributor can trust it.</li>
</ul>
<p>This is why Kyanite includes devarch-framework and Dev Learning Archaeologist in the public project set. They turn invisible engineering behavior into a readable diagnostic artifact.</p>
<h2>AI makes this more important, not less</h2>
<p>AI agents can change more files faster. That is useful when the work is bounded and verified. It is dangerous when nobody can tell which changes mattered. Repo history becomes the receipt trail.</p>
<blockquote>If a tool claims to be ready, the repo should help prove readiness instead of forcing the reader to trust the landing page.</blockquote>
<h2>The commercial value</h2>
<p>Repo archaeology helps with launch readiness, product audits, maintainer handoffs, learning diagnostics, and technical sales proof. It can show where the system is strong enough to publish and where the next paid implementation step should focus.</p>
<p>That is expert work because it sits between engineering, product judgment, and public trust. The code matters. So does the story the code can honestly support.</p>
""",
    },
    {
        "slug": "implementation-help-is-product-surface",
        "title": "Implementation help is part of the product surface",
        "category": "AI Tool Implementation",
        "date": "2026-05-23",
        "read_time": "7 min",
        "primary_keyword": "AI tool implementation support",
        "seo_title": "AI tool implementation support for open-source tools",
        "meta_description": "Open-source AI tools need implementation surfaces: install paths, examples, docs, proof, support boundaries, and handoff.",
        "excerpt": "A useful open-source tool still needs a path from public repo to working environment. That path is product work, not an afterthought.",
        "body": """
<p><strong>A useful open-source tool still needs a path from public repo to working environment.</strong> That path is product work, not an afterthought.</p>
<p>Most technical builders understand the code. Most buyers or users experience the surface around the code: install instructions, examples, screenshots, error handling, docs, demos, support boundaries, and the first successful run.</p>
<p>When that surface is weak, the tool may be real and still feel unusable.</p>
<h2>The implementation surface has jobs</h2>
<ul>
  <li>Explain the outcome in one sentence.</li>
  <li>Show what the tool needs before it runs.</li>
  <li>Give a smallest useful example.</li>
  <li>Prove that the example worked.</li>
  <li>Name what the tool does not do yet.</li>
  <li>Offer a paid path when someone wants the result without doing every setup step alone.</li>
</ul>
<p>Kyanite's own site follows that pattern: public repos, products, blog posts, <code>/llms.txt</code>, <code>/ai-sitemap.json</code>, implementation intake, and a clear boundary between Kyanite tool implementation and broader PuenteWorks consulting.</p>
<h2>Open source does not remove service work</h2>
<p>Open source can reduce lock-in and prove capability. It does not automatically handle installation, adaptation, team training, environment differences, docs, examples, or maintenance decisions.</p>
<blockquote>The repo proves the tool exists. Implementation help gets the tool into working hands.</blockquote>
<h2>Why this is a real offer</h2>
<p>Implementation help is sellable when the public tool is specific enough to trust and the setup path is painful enough that a serious user would rather buy help than burn a weekend. That is the lane for Kyanite: practical tools, public proof, and scoped help getting the result working.</p>
""",
    },
    {
        "slug": "why-kinocut-matters",
        "title": "Why Kinocut matters",
        "category": "MCP / Video Automation",
        "date": "2026-05-14",
        "read_time": "5 min",
        "primary_keyword": "video editing MCP server",
        "seo_title": "Kinocut: video editing MCP server for AI agents",
        "meta_description": "Kinocut is the guardrailed video editing MCP server, kino CLI, and Video Receipts stack at kinocut.dev.",
        "excerpt": "Kinocut gives AI agents callable handles on timelines, effects, Hyperframes, and finished media at kinocut.dev.",
        "body": """
<p><strong>Kinocut is a video editing MCP server that lets AI agents operate real media pipelines instead of only writing prompts about them.</strong> The current product lives at <a href="https://kinocut.dev">kinocut.dev</a>. The useful part is not the word "video"; it is that an agent gets callable handles for FFmpeg, Hyperframes, effects, inspection, and repeatable assembly.</p>
<p>Most AI video workflows still depend on a strange handoff. The agent can plan the edit, describe the shot, maybe generate a prompt, and then a human has to do the actual assembly work somewhere else. That is not agent-native. That is a chatbot standing outside the studio window.</p>
<h2>Kinocut gives the agent a timeline</h2>
<p>The technical decision is to expose video operations as stable tools instead of one-off shell recipes. That choice accepts the cost of a larger public surface: arguments need validation, error messages need to be readable, and effects need names that survive more than one session.</p>
<pre><code>kino effect-glitch input.mp4 --output take-glitch.mp4
kino inspect take-glitch.mp4 --json
kino concat beat-01.mp4 beat-02.mp4 --output final-cut.mp4</code></pre>
<p>That interface is not decoration. It is the boundary that lets an agent inspect what happened, revise the next step, and keep the work reproducible.</p>
<h2>The product pattern behind agent video automation</h2>
<p>Kyanite looks for workflows that already exist in rough form, then turns them into surfaces an agent and a human can both use. For video, that means:</p>
<ul>
  <li>effects that can be invoked as tools instead of one-off experiments</li>
  <li>command-line recipes that survive beyond a single session</li>
  <li>media pipelines that can be tested, revised, and shipped</li>
  <li>documentation good enough for a stranger to install the system</li>
</ul>
<p>That is the real implementation move: take the messy local ritual and make it legible.</p>
<h2>Why MCP media tools are bigger than video</h2>
<p>Video is one visible example of a broader agentic pattern. Agents need tools that touch real artifacts. A useful agent should be able to inspect a repo, assemble a video, run an estimation model, check a localization string, or package a launch surface.</p>
<p>The more direct handles the agent has, the less the work feels like prompting and the more it feels like operating a system.</p>
<h2>FAQ</h2>
<h3>What is Kinocut?</h3>
<p>Kinocut is a video editing MCP server, Python client, and <code>kino</code> CLI that exposes video inspection, effects, assembly, and FFmpeg-backed operations to AI agents. The official site is <a href="https://kinocut.dev">kinocut.dev</a>.</p>
<h3>Who should care?</h3>
<p>Builders who want AI agents to produce inspectable media artifacts instead of only generating prompts, scripts, and editing instructions.</p>
""",
    },
    {
        "slug": "infinite-monkey-agentic-systems",
        "title": "Infinite monkeys, LLMs, and the room around the machine",
        "category": "Agent Systems",
        "date": "2026-05-14",
        "read_time": "6 min",
        "primary_keyword": "agentic systems",
        "seo_title": "agentic systems need probability architecture",
        "meta_description": "Agentic systems are probability architecture: generation, filters, tools, evals, memory, and human taste around LLM probability machines.",
        "excerpt": "The argument behind the video: output quality is not just probability. It is architecture, filters, and human taste.",
        "body": """
<p><strong>Agentic systems turn LLM probability into useful work by building the room around the model: tools, filters, memory, evals, and human taste.</strong> The model generates. The system decides what survives.</p>
<p>The infinite monkey theorem is a useful metaphor until people stop too early. Randomness can produce anything in theory. In practice, the room matters. How many attempts are running? What gets filtered out? Who judges the output? What system remembers the good parts? What is the cost of another roll?</p>
<blockquote>LLMs are probability machines. Products are probability architecture.</blockquote>
<p>The difference between a toy demo and a useful AI system is not just a better model. It is the surrounding machinery: retrieval, tools, constraints, evals, review, memory, distribution, and human taste.</p>
<h2>The filter is the product</h2>
<p>Generation creates volume. Product work creates selection. That is why strong AI systems need more than prompts. They need rooms built around the model.</p>
<ul>
  <li>tools that let the model act on real artifacts</li>
  <li>filters that reject bad output before it reaches users</li>
  <li>human criteria that decide what good means</li>
  <li>launch surfaces that make the system understandable</li>
</ul>
<h2>Agentic systems need explicit architecture</h2>
<p>A useful architecture names the handoff points. The generation step can be cheap and messy; the selection step cannot be. If a system cannot explain why an output was accepted, it is gambling with prettier logs.</p>
<pre><code>generate -> inspect -> score -> revise -> package -> publish
           ^                          |
           |________ evidence ________|</code></pre>
<p>This is also why Kyanite leads with public proof. A repo, demo, video, or docs page makes the room visible. You can inspect the architecture instead of trusting the claim.</p>
<h2>FAQ</h2>
<h3>Are LLMs the same as random monkeys?</h3>
<p>No. The analogy is about generation without judgment, not the exact mechanism. LLMs are sophisticated probability machines; useful products add judgment around them.</p>
""",
    },
    {
        "slug": "ai-tool-implementation-checklist",
        "title": "What a working AI tool needs before people can use it",
        "category": "Build Notes",
        "date": "2026-05-14",
        "read_time": "7 min",
        "primary_keyword": "AI tool implementation",
        "seo_title": "AI tool implementation checklist",
        "meta_description": "A practical AI tool implementation checklist: install path, demos, docs, proof, support boundaries, and user-ready workflows.",
        "excerpt": "A practical checklist for turning a working tool, workflow, or rough app into something other people can understand, install, and use.",
        "body": """
<p><strong>A working AI tool becomes useful to other people when the install path, demo, docs, examples, and support boundaries are clear.</strong> A working codebase is not automatically usable.</p>
<p>A stranger has to understand what result it creates, how to try it, how to verify it works, and where to get help if they want that result without doing every setup step alone.</p>
<p>Most technical projects fail commercially before anyone reaches the code. The surface is too vague.</p>
<h2>The minimum useful surface</h2>
<ul>
  <li>A one-sentence promise that says what changes for the user</li>
  <li>A demo, install path, or clear explanation of how the tool is delivered</li>
  <li>Examples that show actual inputs and outputs</li>
  <li>Tests, demos, screenshots, or logs that prove the system exists</li>
  <li>Metadata that helps humans and AI assistants discover the project</li>
  <li>A next step: try it, install it, read the build note, buy a product, or request implementation help</li>
</ul>
<h2>A tool needs proof, not adjectives</h2>
<p>The page cannot say "ready" unless the surface shows instructions, examples, tests, release notes, screenshots, demos, or failure modes. The tradeoff is obvious: proof takes longer than copy, but proof keeps helping after the page is closed.</p>
<pre><code>README promise
install command
minimal example
verification command
known limits
implementation option</code></pre>
<h2>What Kyanite sells</h2>
<p>KyaniteLabs is the public lab where the tools, experiments, blog posts, and open-source products live. The paid path helps people install, adapt, understand, and hand off those tools in a real environment.</p>
<blockquote>The goal is not generic consulting. The goal is getting useful tools into working hands.</blockquote>
<p>Good implementation does not hide the mess. It turns the mess into a map.</p>
""",
    },
    {
        "slug": "mcp-server-implementation-checklist",
        "title": "MCP server implementation checklist",
        "category": "MCP Implementation",
        "date": "2026-05-14",
        "read_time": "8 min",
        "primary_keyword": "MCP server implementation",
        "seo_title": "MCP server implementation checklist",
        "meta_description": "MCP server implementation means making an agent tool usable with install paths, schema clarity, examples, tests, docs, and public proof.",
        "excerpt": "The checklist Kyanite uses to decide whether an MCP server is a toy, a usable tool, or something worth implementing.",
        "body": """
<p><strong>MCP server implementation means making an agent-facing tool usable enough that someone else can install it, understand its tools, verify it works, and decide whether to trust it.</strong> The hard part is not exposing functions. The hard part is making the tool surface durable enough for real users and real agents.</p>
<p>An MCP server becomes useful when the protocol surface, docs, examples, tests, and release path all tell the same story.</p>
<h2>The checklist starts with the tool contract</h2>
<p>Every public tool needs a sharp boundary. Tool names should describe the action. Arguments should reject bad input early. Output should be structured enough for an agent to reason about without scraping prose.</p>
<pre><code>{
  "tool": "estimate_project_time",
  "inputs": ["tasks", "confidence", "risk_model"],
  "output": ["p50_days", "p90_days", "assumptions", "warnings"]
}</code></pre>
<p>The tradeoff is that explicit schemas slow down early experimentation. That cost is worth paying once the server is meant to leave your laptop.</p>
<h2>The install path is part of the product</h2>
<p>A strong MCP README answers 5 questions quickly:</p>
<ul>
  <li>What does this server let an agent do?</li>
  <li>What does installation require?</li>
  <li>Which client configs are supported?</li>
  <li>What is the smallest useful example?</li>
  <li>How do I know the server is working?</li>
</ul>
<p>That last question is where weak projects break. If verification depends on the maintainer explaining it in a chat, it is not productized yet.</p>
<h2>Public proof compounds</h2>
<p>Kinocut, Epoch, and DialectOS each prove a different part of the stack: media operations, estimation models, and localization QA. The shared pattern is the lab: a real workflow becomes an agent-callable capability with enough documentation and tests to survive inspection.</p>
<h2>FAQ</h2>
<h3>What makes an MCP server commercially useful?</h3>
<p>It has to touch an expensive, repeated, or fragile workflow. If the server only wraps a trivial API call, the product is the API, not the MCP server.</p>
""",
    },
    {
        "slug": "repo-archaeology-proof-assets",
        "title": "Repo archaeology turns history into proof",
        "category": "Repo Intelligence",
        "date": "2026-05-14",
        "read_time": "7 min",
        "primary_keyword": "repo archaeology",
        "seo_title": "repo archaeology for AI-assisted teams",
        "meta_description": "Repo archaeology mines commit history, patterns, and project evidence to create learning diagnostics, product proof, and engineering reports.",
        "excerpt": "Why commit history is one of the strongest proof sources for learning diagnostics, implementation help, and engineering trust.",
        "body": """
<p><strong>Repo archaeology uses commit history as evidence for how a project was actually built, where it got stuck, and what the next intervention should be.</strong> It is useful because code history is harder to fake than a positioning paragraph.</p>
<p>Kyanite's repo-intelligence work exists because AI-assisted teams generate a lot of motion. The question is which motion taught the system something, which motion created debt, and which motion can become public proof.</p>
<h2>Commit history is a diagnostic surface</h2>
<p>A repo carries behavioral evidence: repeated fixes, reverted directions, test gaps, naming churn, and stale public metadata. A good diagnostic does not shame the team for that. It turns the pattern into a map.</p>
<pre><code>signals:
  - repeated failure around release automation
  - docs updated after code, not before
  - tests added only after regressions
  - public metadata lagging behind repo rename</code></pre>
<p>The tradeoff is that history is noisy. Repo archaeology needs filters, not mysticism.</p>
<h2>Why this matters for users</h2>
<p>Users do not only need the current feature set. They need confidence that the tool can keep improving. Public history, issue handling, release notes, and verified fixes show maintenance behavior.</p>
<p>That is why Dev Learning Archaeologist and devarch-framework belong on the Kyanite proof wall. They turn invisible engineering behavior into something a person can inspect.</p>
<h2>FAQ</h2>
<h3>Is repo archaeology only for learning diagnostics?</h3>
<p>No. It is also useful for product audits, acquisition diligence, maintainer handoffs, launch readiness, and deciding which proof assets should be public.</p>
""",
    },
    {
        "slug": "ai-discovery-llms-txt-geo",
        "title": "AI discovery needs more than a sitemap",
        "category": "SEO / GEO",
        "date": "2026-05-14",
        "read_time": "6 min",
        "primary_keyword": "AI discovery",
        "seo_title": "AI discovery, llms.txt, and GEO for product sites",
        "meta_description": "AI discovery needs sitemap coverage, llms.txt, structured data, direct-answer copy, FAQ sections, and clear public project evidence.",
        "excerpt": "What Kyanite adds so search engines and AI assistants can understand the tools, products, proof, and support path.",
        "body": """
<p><strong>AI discovery works when a site gives crawlers and answer engines structured, quotable, current facts about what exists, who it helps, and what proof supports it.</strong> A sitemap is necessary. It is not enough.</p>
<p>Generative Engine Optimization is mostly discipline. Say the answer early. Use real names. Add structured data. Keep public proof current. Make the commercial next step obvious.</p>
<h2>The AI-readable stack</h2>
<ul>
  <li><code>/sitemap.xml</code> for canonical crawl coverage</li>
  <li><code>/llms.txt</code> for answer-engine context</li>
  <li><code>/ai-sitemap.json</code> for structured products, repos, and posts</li>
  <li>JSON-LD for Organization, WebSite, Article, Service, Product, and FAQ entities</li>
  <li>Direct-answer paragraphs at the top of pages and posts</li>
</ul>
<p>The tradeoff is maintenance. These files cannot be aspirational. If the repo list changes, the proof layer needs to change with it.</p>
<h2>GEO is strongest when it is useful to humans too</h2>
<p>Answer engines and human readers both reward the same thing: specific claims with clear evidence. "We build AI tools" is weak. "We build MCP servers, video automation, localization QA, repo diagnostics, and open-source tools backed by public KyaniteLabs repositories" is stronger because it can be checked.</p>
<h2>FAQ</h2>
<h3>What is GEO?</h3>
<p>GEO, or Generative Engine Optimization, is structuring web content so AI answer engines can accurately summarize, cite, and route users to it.</p>
""",
    },
]

BLOG_POSTS_BY_SLUG = {post["slug"]: post for post in BLOG_POSTS}
LEGACY_BLOG_SLUGS = {
    "productization-audit-field-guide": "ai-tool-implementation-checklist",
    "mcp-server-productization-checklist": "mcp-server-implementation-checklist",
    "why-mcp-video-matters": "why-kinocut-matters",
}

PROJECT_COPY_ES = {
    "Sandrune": {
        "description": "Inferencia LLM local en Apple Silicon Linux: llama.cpp en Vulkan afinado para Mesa Honeykrisp con kernels popcount Q1_0 de 1 bit, batching MoE y carga sin duplicacion en 16 GB (15.53 vs 6.03 tok/s en M1 Pro Bonsai-27B). MIT.",
        "tag": "LLM Apple Silicon",
        "proof_role": "Demuestra decodificacion local de un modelo 27B en 1 bit y prefill rapido en Apple Silicon Linux con Mesa 26.3.1 estandar, mas un parche opt-in de 13 archivos para matrices cooperativas AGX 0x6f.",
    },
    "devarch-framework": {
        "description": "Marco de arqueologia de repositorios para leer historial de commits, detectar señales, correr 6 vectores de analisis y generar reportes de ingenieria.",
        "tag": "Inteligencia de repos",
        "proof_role": "Muestra que Kyanite puede convertir historial de desarrollo en evidencia, no en intuicion.",
    },
    "Kinocut": {
        "description": "Edicion de video con guardrails para agentes de IA: servidor MCP, CLI kino, Video Receipts e Hyperframes.",
        "tag": "MCP de medios",
        "proof_role": "La prueba principal de que los agentes pueden operar timelines, efectos y pipelines repetibles de medios.",
    },
    "Epoch": {
        "description": "Servidor MCP de estimacion de tiempo para PERT, COCOMO II, Monte Carlo, pronosticos de sprint, mapeo token-tiempo, costos y riesgo de calendario.",
        "tag": "MCP de estimacion",
        "proof_role": "Convierte la incertidumbre de planificacion en herramientas de pronostico que un agente puede llamar.",
    },
    "checkyourself": {
        "description": "Revision local de evidencia de finalizacion para apps creadas con IA: auditorias de solo lectura, desafios de verificacion, puntajes acotados, fixes guiados, planes de aprendizaje, CLI y MCP. Los puntajes no certifican seguridad en produccion.",
        "tag": "Auditoria de readiness",
        "proof_role": "Hace inspeccionables la calidad, seguridad y riesgo de lanzamiento antes de enviar una app creada con IA.",
    },
    "DialectOS": {
        "description": "Servidor MCP y CLI de localizacion dialectal en español para 25 variantes regionales, con control de registro, preservacion de estructura y QA.",
        "tag": "MCP de localizacion",
        "proof_role": "Hace inspeccionable la calidad del español de lanzamiento en vez de tratar la localizacion como traduccion generica.",
    },
    "liminal": {
        "description": "Estudio de creative coding con IA para p5.js, GLSL, Three.js, musica, video y flujos de arte generativo agnosticos al modelo.",
        "tag": "Creative coding",
        "proof_role": "Muestra que Kyanite puede crear herramientas creativas donde los agentes tocan codigo, shaders, medios y gusto.",
    },
    "liminal-sites": {
        "description": "Motor de evolucion de websites vivos para direcciones de diseño con IA, runtime skins, memoria de gusto, previews y planes de patch en repo.",
        "tag": "Websites vivos",
        "proof_role": "Prueba que el sitio mismo puede evolucionar con sistemas de diseño restringidos e inspeccionables.",
    },
    "Elixis": {
        "description": "Motor local-first de sintesis de patrones para identidad, voz de marca, sistemas de diseño, investigacion de nombres y salidas por lente.",
        "tag": "Sintesis de patrones",
        "proof_role": "Convierte trabajo borroso de identidad y nombres en sintesis respaldada por fuentes.",
    },
    "Innerscape": {
        "description": "Sistema operativo personal en TypeScript para journaling, check-ins emocionales, habitos, metas, tareas, sueño, orden y autoconciencia.",
        "tag": "OS personal",
        "proof_role": "Aplica el mismo patron de construccion e implementacion a flujos intimos y ricos en datos.",
    },
    "openglaze": {
        "description": "Calculadora open source gratuita para esmaltes ceramicos, analisis UMF, estimacion CTE, recetas y trabajo de estudio para ceramistas.",
        "tag": "Software de dominio",
        "proof_role": "Prueba que Kyanite puede crear software util fuera de la burbuja generica de herramientas de IA.",
    },
    "Dev Learning Archaeologist": {
        "description": "Diagnostico forense de aprendizaje a partir del historial git para desarrolladores asistidos por IA, con planes de estudio y reportes HTML.",
        "tag": "Diagnosticos de aprendizaje",
        "proof_role": "Convierte comportamiento de repositorio en un artefacto diagnostico legible.",
    },
    "achiote-food-memory-researcher": {
        "description": "Investigador de memoria culinaria basado en carpetas para reconstruir platos familiares medio recordados desde sonidos, olores, colores y memoria cultural.",
        "tag": "Memoria culinaria",
        "proof_role": "Extiende el estilo de evidencia de Kyanite hacia memoria cultural y asistentes de investigacion.",
    },
    "unstuck-coach": {
        "description": "Coach de accesibilidad para funcion ejecutiva que convierte un bloqueo confuso en un siguiente paso humano y posible.",
        "tag": "Funcion ejecutiva",
        "proof_role": "Aplica herramientas agenticas a accesibilidad, ritmo y diseño de siguientes pasos humanos.",
    },
    "tradesflow": {
        "description": "Prototipo de portafolio para operadores de campo con activos pesados: equipos, notas de servicio, deficiencias, calendario y handoffs de cobro.",
        "tag": "Operaciones de campo",
        "proof_role": "Muestra pensamiento de implementacion para operadores reales con activos, visitas y handoffs de facturacion.",
    },
    "healthadvocate": {
        "description": "App FastAPI de apoyo a pacientes para tooling de salud, exploracion local con LLM y flujos de NLP medico.",
        "tag": "Apoyo de salud",
        "proof_role": "Explora tooling privado y local-first de salud sin tratar el contexto de cuidado como chat generico.",
    },
}

PUBLIC_PROJECTS_ES = [
    {**project, **PROJECT_COPY_ES.get(project["name"], {})}
    for project in PUBLIC_PROJECTS
]

BLOG_COPY_ES = {
    "sandrune-apple-silicon-linux": {
        "slug": "sandrune-apple-silicon-linux",
        "title": "Sandrune: Cómo ejecutar un LLM de 27B en 1 bit a 15.5 tok/s en una MacBook Pro de 16 GB con Linux",
        "category": "Sistemas / Apple Silicon Linux",
        "read_time": "10 min",
        "primary_keyword": "inferencia LLM Vulkan Apple Silicon Linux",
        "seo_title": "Sandrune: LLM de 27B en 1 bit a 15.5 tok/s en una MacBook Pro de 16 GB con Linux",
        "meta_description": "Sandrune logra 15.53 tok/s en Bonsai-27B 1-bit en M1 Pro con Asahi/Omarchy Linux (2.58x sobre llama.cpp upstream) con kernels Vulkan bajo MIT.",
        "excerpt": "Kernels de popcount en planos de bits, batching MoE, memoria unificada de 16 GB sin duplicación en page cache, un parche opcional de 13 archivos para Mesa AGX 0x6f y los cinco caminos que descarté en silicio M1 Pro.",
        "language": "es",
        "body": """
<p><img src="/static/brand/projects/sandrune-hero.webp" alt="Sandrune por KyaniteLabs: Inferencia LLM local en Vulkan para Apple Silicon Linux" width="1600" height="720" style="width:100%;height:auto;border-radius:12px;margin:0 0 24px;"></p>
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> &middot; 2026-12-10 &middot; <a href="https://github.com/KyaniteLabs/sandrune" rel="noopener">github.com/KyaniteLabs/sandrune</a> (<a href="https://github.com/KyaniteLabs/sandrune/releases/tag/v0.4.0" rel="noopener">v0.4.0, MIT</a>)</small></p>
<p>Un modelo de 27 mil millones de parámetros ya decodifica a <strong>15.53 tokens por segundo</strong> en mi MacBook Pro M1 Pro de 16 GB (2021) con Linux.</p>
<p>Corre en Asahi y Omarchy Linux sobre <code>Mesa 26.3.1</code> estándar con Vulkan Honeykrisp. Sin macOS, sin Metal, sin MLX y sin parches al kernel ni al driver.</p>
<p>En la misma laptop, <code>ggml-org/llama.cpp</code> upstream sin modificar (<code>03ab4fa</code>) ejecuta el mismo modelo en 1 bit (<a href="https://huggingface.co/prism-ml/Bonsai-27B-gguf" rel="noopener"><code>prism-ml/Bonsai-27B-gguf</code></a>, <code>Bonsai-27B-Q1_0.gguf</code>, 3.53 GiB) a <strong>6.03 tok/s</strong>. Los kernels Vulkan de <a href="https://github.com/KyaniteLabs/sandrune/releases/tag/v0.4.0" rel="noopener"><strong>Sandrune v0.4.0</strong></a> (MIT) suben la decodificación a <strong>15.53 tok/s</strong> (<code>2.58x</code>), el prefill de 16 tokens de <strong>5.65 a 33.27 tok/s</strong> (<code>5.89x</code>) y el prefill de 512 tokens de <strong>24.95 a 50.52 tok/s</strong> (<code>2.02x</code>). La salida greedy de 64 tokens es idéntica bit a bit a la referencia FP32.</p>
<p><img src="/static/brand/projects/sandrune-promo-hero.webp" alt="Resumen de benchmarks de Sandrune 0.4 en Apple M1 Pro 16 GB Linux" width="1600" height="900" loading="lazy" style="width:100%;height:auto;border-radius:12px;margin:20px 0;"></p>

<h2>Resultados principales (Apple MacBook Pro 14" M1 Pro, <code>-r 3</code>)</h2>
<p>Instrumento: <code>llama-bench -m Bonsai-27B-Q1_0.gguf -ngl 99 -fa 1 -p 16,512 -n 64 -r 3</code> sobre <code>Apple M1 Pro (G13S C0)</code>, <code>15.3 GiB</code> UMA, <code>Linux 7.2.12-3-1-ARCH</code> y <code>Mesa 26.3.1-arch1.3</code>:</p>
<div style="overflow-x:auto;margin:20px 0;">
<table>
<thead><tr><th>Carga</th><th>Upstream <code>llama.cpp</code> (<code>03ab4fa</code>)</th><th>Mismo binario sin kernels (<code>--compare-stock</code>)</th><th>Sandrune <code>0.4</code> (<code>Mesa 26.3.1</code>)</th><th>Aceleración vs Upstream</th></tr></thead>
<tbody>
<tr><td><code>Bonsai-27B-Q1_0</code> (<code>tg64</code>)</td><td><code>6.03 &plusmn; 0.02 t/s</code></td><td><code>4.10 &plusmn; 0.02 t/s</code> <em>(4.64 solo popcnt off)</em></td><td><strong><code>15.53 &plusmn; 0.03 t/s</code></strong></td><td><strong><code>2.58x</code></strong> (<code>3.79x</code> vs kernels off)</td></tr>
<tr><td><code>Bonsai-27B-Q1_0</code> (<code>pp16</code>)</td><td><code>5.65 &plusmn; 0.01 t/s</code></td><td><code>5.63 &plusmn; 0.02 t/s</code> <em>(16.79 solo popcnt off)</em></td><td><strong><code>33.27 &plusmn; 0.04 t/s</code></strong></td><td><strong><code>5.89x</code></strong></td></tr>
<tr><td><code>Bonsai-27B-Q1_0</code> (<code>pp512</code>)</td><td><code>24.95 &plusmn; 0.02 t/s</code></td><td><code>24.95 &plusmn; 0.01 t/s</code></td><td><strong><code>50.52 &plusmn; 0.06 t/s</code></strong></td><td><strong><code>2.02x</code></strong></td></tr>
</tbody>
</table>
</div>

<h2>Qué corrige Sandrune en Apple Silicon Linux</h2>
<ul>
<li><strong>Popcount en planos de bits sin <code>pcw</code> + superbloques <code>SB8</code> de 144 B:</strong> aprovecha <code>bitCount()</code> de un ciclo en AGX y cargas vectoriales <code>uvec4</code> alineadas a 16 bytes (<code>5.22x</code> en <code>B=8</code> por defecto a <code>127.72 us</code>; <code>5.75x</code> y <code>1.01 TFLOPS</code> en <code>B=4</code> opt-in), con paridad greedy 64/64 exacta (<code>sha256: ddfce75bbc52c03731718c402ba5199bd1d61df4bc6dcd8f760ff9e68174ed5e</code>).</li>
<li><strong>Batching MoE y cliffs de despacho en Honeykrisp:</strong> habilita <code>mul_mat_s</code> y <code>mul_mat_id_s</code>, selecciona tiles por tokens promedio por experto (<code>tpe</code>) y activa <code>MMID_BATCH</code> + <code>prefer_f16_b</code> para lograr <strong><code>3.43x</code></strong> en <code>MUL_MAT_ID q4_K</code> (<code>32x8</code>: <code>2,964.6 -&gt; 863.7 us</code>) y <strong><code>566.1 GFLOPS</code></strong> en <code>n=512</code>.</li>
<li><strong>Parche opcional de 13 archivos para Mesa <code>27.0-dev</code> (<code>--coopmat</code>, <code>AGX 0x6f</code>):</strong> compilado en un prefijo de usuario separado sin tocar <code>/usr</code> (separación de empaquetado, no sandbox). Sube el prefill denso <code>pp512</code> (<code>-r 3</code>) en <strong><code>+92.3%</code></strong> en <code>embeddinggemma-2-Q8_0</code> (<code>1,416 -&gt; 2,723 t/s</code>) y <strong><code>+52.5%</code></strong> en <code>LFM3-Omni-2B-Q4_K_M</code> (<code>331 -&gt; 504 t/s</code>). Basado en trabajo previo de <a href="https://github.com/dougallj/applegpu" rel="noopener"><code>dougallj/applegpu</code></a>, <a href="https://github.com/netlinux-ai" rel="noopener"><code>netlinux-ai</code></a>, <a href="https://x.com/JoshuaSWarren" rel="noopener"><code>@JoshuaSWarren</code></a>, <a href="https://github.com/omacom/mesa" rel="noopener"><code>omacom/mesa</code></a> y Asahi/Mesa Honeykrisp.</li>
<li><strong>Memoria unificada de 16 GB sin duplicación (<code>mincore()</code>):</strong> <code>posix_fadvise(POSIX_FADV_DONTNEED)</code> + <code>--load-mode dio</code> dejan <strong><code>0 / 67,117</code> páginas (<code>0.0 MiB</code>)</strong> retenidas en page cache frente a <code>115.6-819.0 MiB</code> en el cargador estándar. Incluye CLI <code>sandrune</code>, <code>sandrune-tui</code>, widget de Waybar, atajo de Hyprland y <code>PKGBUILD</code> para Omarchy/Arch.</li>
</ul>
<p><img src="/static/brand/projects/sandrune-promo-numbers.webp" alt="Seis resultados verificados de Sandrune 0.4 en MacBook Pro M1 Pro 16 GB Linux" width="1600" height="900" loading="lazy" style="width:100%;height:auto;border-radius:12px;margin:20px 0;"></p>

<h2>Los cinco caminos que descarté</h2>
<p>En silicio real, el <strong>LUT4</strong> en memoria threadgroup venció al dequant FP32 por <code>2.27x</code> (<code>294.51 us</code>), pero <code>bitCount()</code> puro lo superó por otros <strong><code>2.31x</code></strong> (<code>127.72 us</code>) por conflictos de bancos en SRAM. También descarté un kernel FP16 sign-select (<code>2.15x</code> más lento, eliminado), reemplacé <code>GGML_VK_PERF_LOGGER</code> por timestamps concurrentes <code>SANDRUNE_PROF=1</code> tras ver distorsión de barreras (<code>-22.4%</code> aparente vs <code>+2.3%</code> real), revertí <code>q4_K</code> <code>nr=2</code> (<code>-10.3%</code> de regresión por registros) y descarté dividir capas 70/30 entre GPU y CPU NEON (<code>6.70 t/s</code>).</p>

<h2>Pruébalo en cuatro comandos</h2>
<pre><code>git clone https://github.com/KyaniteLabs/sandrune.git &amp;&amp; cd sandrune
cmake -B build-sandrune -DCMAKE_BUILD_TYPE=Release -DGGML_VULKAN=ON -DBUILD_SHARED_LIBS=ON &amp;&amp; cmake --build build-sandrune -j "$(nproc)"
./tools/sandrune/sandrune doctor
./tools/sandrune/sandrune bench --compare-stock ~/models/Bonsai-27B-Q1_0.gguf</code></pre>
<p>Verificado en un clon limpio en Apple M1 Pro (<code>15,268/15,268</code> casos de <code>test-backend-ops</code> en 16 familias de ops; Vulkan CTS pendiente; sin comparación directa con macOS Metal todavía; mantén <code>llama-server</code> en <code>127.0.0.1</code> sin TLS). Código y detalles técnicos completos (en inglés) en <a href="/blog/sandrune-apple-silicon-linux">la versión EN</a> y en <a href="https://github.com/KyaniteLabs/sandrune" rel="noopener">github.com/KyaniteLabs/sandrune</a>.</p>
<p><em>Transparencia: agentes de código IA asistieron con borradores de shaders, auditoría y documentación bajo mi dirección, revisión línea por línea y verificación en Apple M1 Pro. Construido en <a href="https://github.com/KyaniteLabs" rel="noopener">KyaniteLabs</a> sobre <a href="https://github.com/ggml-org/llama.cpp" rel="noopener">ggml-org/llama.cpp</a> y <a href="https://github.com/PrismML-Eng/llama.cpp" rel="noopener">PrismML-Eng/llama.cpp</a> (Licencia MIT).</em></p>
""",
    },
    "two-models-one-mini-pc-paired-numbers": {
        "slug": 'two-models-one-mini-pc-paired-numbers',
        "title": 'Dos modelos, una mini-PC de $1,400: los números emparejados, fracasos incluidos',
        "seo_title": 'Dos modelos locales en una mini-PC de $1,400: benchmarks emparejados, fracasos incluidos',
        "meta_description": 'Un 27B de uso diario y un 35B de razonamiento residentes juntos en una mini-PC AMD Strix Halo. Cada número emparejado, mismos problemas, misma máquina. Fracasos incluidos, logs crudos citados.',
        "excerpt": 'Un modelo de razonamiento de 35B ya corre junto a nuestro 27B diario en una caja de $1,400, al mismo tiempo. Cada número emparejado, mismos problemas, misma máquina. Los fracasos también están aquí.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (sigue la construcción en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), asistido por GLM-5.3. 2026-08-25. Cada número fue re-leído de archivos de resultados crudos en esta máquina antes de escribir.</small></p>
<p><strong>Operamos un pequeño laboratorio de IA en hardware que cabe bajo un televisor: una mini-PC AMD Strix Halo con 64GB de memoria compartida.</strong> Un Qwen3.8-27B ha sido nuestro modelo principal y motor diario desde mediados de agosto. Esta semana hicimos una pregunta más difícil: ¿puede esta misma máquina correr también Ornith-1.5-35B, un modelo abierto más grande, al mismo tiempo, y es realmente bueno cuando lo mides con justicia?</p>
<p>La respuesta es sí, con tres advertencias. Aquí está todo, incluido lo que falló. Un número abajo fue medido mal primero por nuestra propia herramienta. La historia, al final.</p>
<h2>La configuración</h2>
<p>Una máquina. Dos modelos, residentes al mismo tiempo, sin intercambio:</p>
<ul>
<li><strong>Qwen3.8-27B</strong> (nuestro "campeón", sirviendo el producto): contexto de 262k, visión adjunta.</li>
<li><strong>Ornith-1.5-35B-A3B</strong> (el recién llegado, carril de razonamiento): una construcción Mixture-of-Experts que solo activa ~3B parámetros por token. Corremos una cuantización APEX-Compact de 17.4GB. Juntos, los dos modelos usan 43.4 de 64GB, con unos 20GB de margen.</li>
</ul>
<p>Ese margen importa: esto solo cabe gracias a un truco de memoria que verificamos (ver abajo). La cuantización de fábrica de ~22GB también cabe, pero con menos holgura.</p>
<h2>El marcador, cada número emparejado, mismos problemas, misma máquina</h2>
<p>Nunca comparamos dos números que vienen de lugares distintos. Ambos modelos corrieron los mismos conjuntos fijos de problemas, uno tras otro, en la misma máquina:</p>
<table>
<thead><tr><th>Prueba</th><th>Campeón 27B</th><th>Ornith 35B</th><th>Lectura</th></tr></thead>
<tbody>
<tr><td>Mate de primaria (GSM8K, calificación estricta, 2&times;2 emparejado, mismos 60 problemas, n=60/celda)</td><td><strong>96.7%</strong> sin razonamiento; <strong>96.7%</strong> con razonamiento (resultados idénticos, McNemar p=1.0)</td><td><strong>90.0%</strong> sin razonamiento; <strong>98.3%</strong> con razonamiento (p=0.0625, marginal con n=60)</td><td>En la mejor configuración de cada modelo: empate a un problema (p=1.0). El razonamiento le cuesta al campeón 2.4&times; tiempo para cero ganancia; Ornith lo necesita</td></tr>
<tr><td>Código, problemas limpios (HumanEval, mismos 30 congelados)</td><td>28/30</td><td>26/30</td><td>Empate dentro del ruido</td></tr>
<tr><td>Código, mundo real (LiveCodeBench, mismos 30)</td><td>20/30</td><td>17/30</td><td>Ventaja ligera del campeón, no decisiva con n=30</td></tr>
<tr><td>Visión, mismas 6 capturas reales</td><td>6/6</td><td>5/6</td><td>Ornith malleyó un correo en un formulario (dominio con error)</td></tr>
</tbody>
</table>
<p>Si solo recuerdas una fila: <strong>un modelo de razonamiento de 35B ya corre a la par de nuestro motor diario en esta clase de hardware.</strong> Hasta mediciones emparejadas como esta, eso era una discusión de foro.</p>
<h2>Las tres advertencias</h2>
<ol>
<li><strong>Razonar es un dial, no una brecha de modelo.</strong> Medido emparejado (2&times;2, mismos problemas, mismo protocolo): el campeón obtiene 96.7% con razonamiento apagado Y encendido (resultados idénticos, p=1.0), así que su interruptor no compra nada aquí a 2.4&times; el tiempo. Ornith obtiene 90.0% sin razonamiento y 98.3% con él. En las mejores configuraciones, los dos modelos empatan dentro de un problema (p=1.0). Números anteriores que comparaban Qwen sin razonamiento contra Ornith con razonamiento tenían regímenes mezclados; esta tabla emparejada es la verdad y los reemplaza.</li>
<li><strong>Código es un empate, no una victoria.</strong> 26/30 contra 28/30 en problemas idénticos está dentro del ruido. No reclamaremos un campeón de código con estos datos.</li>
<li><strong>Visión tiene un fallo.</strong> En una captura real de un formulario de registro, Ornith devolvió un correo con el dominio mal leído. Es una respuesta incorrecta, no un casi. Nuestro campeón obtuvo los 6. Muestra pequeña, etiquetada: 5/6.</li>
</ol>
<h2>Lo que NO funcionó (la parte que pocos publican)</h2>
<p>Probamos la decodificación especulativa de dos maneras, porque prometía velocidad gratis:</p>
<ul>
<li>La <strong>cabeza de borrador entrenada</strong> que viene en las builds APEX: aceptó solo ~33% de los tokens de borrador, y hizo la generación ~9% <em>más lenta</em> de punta a punta. Muerta en este hardware, medido, dos veces.</li>
<li>Un <strong>borrador improvisado</strong>: misma clase de ~33%. Mismo veredicto.</li>
</ul>
<p>La decodificación especulativa es un truco de ancho de banda de memoria, y el ancho de banda de esta máquina se va en los dos modelos residentes. La configuración correcta es APAGADA, y cualquiera con una máquina similar debería empezar ahí en vez de pagar nuestro costo de descubrimiento.</p>
<h2>El truco de memoria que lo hizo caber</h2>
<p>La build APEX-Compact empaqueta el 35B en 17.4GB (contra ~22GB de fábrica en el mismo nivel de calidad Q4). No pudimos medir un costo de calidad con estos tamaños de muestra: mate de primaria 95.0% contra 96.7% de fábrica con n=60, y resultados idénticos en un conjunto de 15 problemas de razonamiento de código. Esos ~4.3GB de ahorro son la diferencia entre "un modelo a la vez" y "dos modelos siempre encendidos", que es todo el punto de la máquina.</p>
<h2>Velocidad, etiquetada</h2>
<ul>
<li><strong>Escribir una respuesta larga:</strong> ~55 tokens/segundo sostenidos. Una respuesta de 200 palabras llega en 6-7 segundos. Una corrida completa de razonamiento en un problema difícil: minutos.</li>
<li><strong>Leer documentos largos (prefill):</strong> ingresamos 130,715 tokens, un libro entero, en 359 segundos (~364 tokens/segundo), con el chip a 72&deg;C todo el camino. El trabajo de contexto largo es donde esta build MoE se gana su lugar.</li>
</ul>
<h2>Nuestra tarjeta de configuración (si tienes la misma máquina)</h2>
<p>Decodificación greedy (temperatura 0), caché KV q4_0, decodificación especulativa APAGADA, pesos APEX-Compact Q4, presupuesto de mate 2048 tokens, presupuesto de código difícil 8192 (2/30 problemas aún toparon el tope, etiquetado, no oculto). Nada aquí es exótico; todo fue medido contra al menos una alternativa en esta máquina antes de conservarlo.</p>
<h2>Por qué publicar todo</h2>
<p>La mayoría de los posts de "corrí un modelo grande localmente" muestran una captura y un número de tokens por segundo. Pensamos que el artefacto valioso es la tabla emparejada con fixture fijo y los fracasos incluidos, incluyendo la corrida donde nuestra propia herramienta de calificación truncó la salida del modelo y brevemente nos dijo que era malo en mate (0.467). No lo era; nuestro instrumento estaba equivocado. Esa diferencia es visible en las dos configuraciones guardadas. Mismos problemas: 0.967. Ambos JSON citados abajo, porque el instrumento debería ser sospechado tan seguido como el modelo.</p>
<p><small>Fuentes (archivos de resultados crudos, rutas en la máquina): GSM8K 2&times;2 emparejado <code>~/exp/2x2-gsm8k/summary.json</code> (campeón 58/60 en ambas celdas; orn 54/60 sin, 59/60 con; McNemar p=1.0/0.0625/1.0; medianas 28.3/68.5/11.4/23.3s; corrida 2026-08-24T19:42Z, puertas vivas, auto-prueba leída antes de calificar). GSM8K Ornith de fábrica corregido <code>~/exp/w1-35b/gsm-full-b/Ornith35B/results_2026-08-22T01-26-41.json</code> (estricto 0.9667); el falso arranque <code>results_2026-08-22T01-00-27.json</code> (estricto 0.4667, truncamiento de instrumento). APEX-Compact <code>~/exp/w4-35b/gsm-run.log</code> (0.9500). HumanEval-30 Ornith <code>~/exp/w1-35b/bench-results-default.log</code> (26/30); campeón 28/30 (<code>~/exp/bench-results-default.log</code>, verificado 2026-08-24). LiveCodeBench-30 Ornith <code>~/exp/w3b-35b/verdict.txt</code> (17/30, truncados 2/30); campeón 20/30 (registrado en el diseño de comparación, LEÍDO; bytes de resultado aún no localizados, etiquetado). LCB-15 paridad <code>~/exp/w4-35b/lcb15-run.log</code> (7/15, idéntico a fábrica). Visión UI real: Ornith <code>~/exp/vision35b-results.log</code> (5/6); campeón <code>~/exp/vision-real-results.log</code> (6/6). Velocidad de decodificación <code>~/exp/w4-fire.log</code> (sin espec 55.9 tok/s; espec más lento 50.4 contra 55.2, emparejado, mismo binario). Prefill <code>~/exp/ornith-window-results.log</code> (359s, 130,715 tokens, 72&deg;C). Aceptación especulativa ~0.33: comparadores window-4. Memoria: pesos APEX-Compact 17.4GB; doble residente 43.4/64GB GTT (lectura viva 2026-08-23). Nota de régimen: lecturas anteriores del campeón GSM8K de 70% estricto y 98% son anteriores al protocolo emparejado y quedan reemplazadas por el 2&times;2 para esta pieza.</small></p>
""",
    },

    "fde-title-decoder": {
        "title": 'Forward deployed vs solutions engineer vs implementation vs customer engineer: el decodificador',
        "category": 'Forward Deployed Engineering',
        "primary_keyword": 'forward deployed engineer vs solutions engineer',
        "seo_title": 'FDE vs Solutions vs Implementation vs Customer Engineer: Decodificador',
        "meta_description": 'Cuatro títulos que describen casi el mismo trabajo, con barras de código y dueños distintos. Un decodificador: qué cambia, qué no, y tres preguntas que revelan el rol real.',
        "excerpt": 'Cuatro títulos, una familia de trabajo, barras de código distintas. Un decodificador para leer cualquier vacante y saber en qué te estás metiendo.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-24. Escrito para quien compara ofertas o vacantes a la 1am.</small></p>
<p><strong>Estos cuatro títulos describen casi el mismo trabajo: un ingeniero que trabaja cerca del cliente y logra que el producto funcione dentro de la realidad del cliente.</strong> Lo que cambia de verdad es la barra de código, dónde te sientas en el embudo de ventas y quién es dueño del resultado después del lanzamiento. En muchas empresas los títulos son intercambiables. En unas pocas, son carreras distintas. Este post te da el decodificador: qué señala cada título, qué no cambia, y las tres preguntas que revelan lo que una vacante realmente pide.</p>
<p>Una nota sobre el contexto: los laboratorios de IA están contratando forward deployed engineers de forma agresiva, y las empresas empiezan a pedir el mismo perfil para IA que toca bancos, aseguradoras y aerolíneas. La inflación de títulos está garantizada. El decodificador importa más que el nombre.</p>
<h2>La versión de un párrafo de cada título</h2>
<p><strong>Forward deployed engineer (FDE):</strong> el ingeniero incrustado en el problema real más duro del cliente. Entrega código de producción en el entorno del cliente, construye las evals que prueban que funciona, y se queda hasta que corre sin atención. La barra de código más alta de los cuatro. El título viene de Palantir y hoy es estándar en los labs de IA.</p>
<p><strong>Solutions engineer:</strong> la mitad técnica de un movimiento de ventas. Corre demos, responde preguntas técnicas profundas, arma pruebas de concepto y desbloquea evaluaciones. Hay código, pero lo que se entrega es el contrato. Te sientas antes de la venta.</p>
<p><strong>Implementation engineer:</strong> el ingeniero que ejecuta un rollout definido. El alcance existe, el contrato está firmado, tu trabajo es configuración, integración, migración de datos y go-live. Metido en la última milla, con alcance más angosto que un FDE, y normalmente sin presión de ventas.</p>
<p><strong>Customer engineer:</strong> el par técnico después de la venta. Chequeos de salud, escalaciones, habilitación, y mucho "por qué está lento esta semana". Es el más cercano a soporte de los cuatro, con ingeniería real cuando las escalaciones van profundo. Google y varias empresas de infraestructura usan este nombre.</p>
<h2>La tabla</h2>
<table>
<thead><tr><th></th><th>Forward deployed</th><th>Solutions</th><th>Implementation</th><th>Customer</th></tr></thead>
<tbody>
<tr><td>Dónde te sientas</td><td>Dentro del problema más duro</td><td>Antes de la venta</td><td>Después de la venta, durante el rollout</td><td>Después del go-live</td></tr>
<tr><td>Barra de código</td><td>La más alta, código de producción</td><td>Media, demos y POCs</td><td>Media, configs e integraciones</td><td>Media, escalaciones</td></tr>
<tr><td>Entregable típico</td><td>Sistema funcionando más evals</td><td>Contrato cerrado</td><td>Go-live</td><td>Cuenta retenida</td></tr>
<tr><td>¿Evals en el puesto?</td><td>Habilidad central</td><td>Desbloquea la eval del comprador</td><td>A veces</td><td>Rara vez</td></tr>
<tr><td>¿Pager?</td><td>Suele haber</td><td>No</td><td>Ventanas de go-live</td><td>Rotación de escalación</td></tr>
<tr><td>Te va a gustar si quieres...</td><td>Problemas duros y sucios, reales</td><td>Variedad y velocidad</td><td>Líneas de meta</td><td>Relaciones largas</td></tr>
</tbody>
</table>
<h2>Lo que no cambia entre los cuatro</h2>
<p>Traduces entre dos idiomas: el flujo del cliente y la maquinaria del producto. Esa habilidad es idéntica en todas las variantes. Igual la necesidad de escribir claro para gente que no es ingeniera. Si tienes ese músculo de traducción de cualquier trabajo de instalar-en-el-mundo-real, puedes moverte entre estos títulos. Yo pasé doce años haciendo este tipo de trabajo en sistemas de aprendizaje empresariales, Workday, SuccessFactors, Cornerstone, para organizaciones de más de 8.000 personas. El título en mi credencial nunca fue ninguno de estos cuatro. El trabajo sí.</p>
<h2>Las tres preguntas que decodifican cualquier vacante</h2>
<p><strong>Pregunta uno: quién escribe código, ¿yo o el equipo de producto?</strong> Si la respuesta es "tú, en el repo del cliente", es un puesto FDE sin importar el título. Si es "tú configuras lo que existe", es implementation.</p>
<p><strong>Pregunta dos: quién es dueño del número?</strong> Después del lanzamiento, alguien responde por el sistema funcionando. Si eres tú, eres forward deployed. Si es ventas, eres solutions. Si es soporte, eres customer engineering.</p>
<p><strong>Pregunta tres: dónde está el pager?</strong> Sigue la rotación de guardia. Te dice la verdad del rol más rápido que cualquier descripción de puesto.</p>
<h2>Cómo probar que puedes hacerlo, sea cual sea el título</h2>
<p>Toda variante de este trabajo pregunta lo mismo en palabras distintas: muéstrame que hiciste que algo real funcionara en un lugar hostil. El artefacto más fuerte que puedes cargar es un eval con tu nombre. El mío es público: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a>, 495 trials, pisos certificados, certificación walk-away, celda de sabotaje. Ha abierto más puertas que cualquier título en mi resume. Empieza aquí: <a href="/es/blog/what-does-a-forward-deployed-engineer-do">qué hace realmente un forward deployed engineer</a> y <a href="/es/blog/how-i-became-a-forward-deployed-engineer">cómo llegué a serlo sin título de software</a>.</p>
<p><small>Parte de la serie FDE. Necesitas este tipo de trabajo en tu entorno? <a href="/es/implementation/intake">Intake de implementacion</a>. Condiciones y logs crudos de cada número citado: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">github.com/KyaniteLabs/delegation-bench</a>.</small></p>
""",
    },

    "what-does-a-forward-deployed-engineer-do": {
        "title": 'Qué hace realmente un forward deployed engineer',
        "category": 'Forward Deployed Engineering',
        "primary_keyword": 'que hace un forward deployed engineer',
        "seo_title": 'Qué Hace un Forward Deployed Engineer? (Demostrado en un Mini-PC de $1.400)',
        "meta_description": 'Un forward deployed engineer lleva la IA adonde tiene que funcionar y se queda a cargo de la última milla. El trabajo demostrado en un mini-PC de $1.400, con evals públicas y números crudos.',
        "excerpt": 'La respuesta directa y luego los recibos: todo el trabajo de un FDE sobre un mini-PC de $1.400, con evals públicas.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-24. Primero la respuesta directa, después los recibos.</small></p>
<p><strong>Un forward deployed engineer es el ingeniero que va adonde la IA tiene que funcionar de verdad, y logra que funcione ahí.</strong> No es quien entrena el modelo. Es quien toma un modelo que se ve bien en un benchmark y lo convierte en un sistema que un negocio real puede usar todos los días. El trabajo tiene tres partes: encontrar el punto de palanca en un flujo real, construir lo más pequeño que lo mueva, y quedarse a cargo en producción. El resto del post es esa frase desempacada, demostrada en un mini-PC de $1.400.</p>
<p>El título suena fuerte ahora porque los laboratorios de IA están contratando gente para este puesto tan rápido como pueden. El trabajo es más viejo que el nombre. Cualquiera que haya instalado software en una sucursal bancaria, un hospital o una planta ha hecho trabajo forward deployed. Yo hice versiones de esto durante doce años en sistemas de aprendizaje empresariales. Hoy corro el trabajo completo en mi propio hardware, y cada número que vas a ver es público.</p>
<h2>Parte uno: encontrar el punto de palanca</h2>
<p>En un negocio hay diez cosas que parecen automatizables. Normalmente solo una importa. El FDE la encuentra mirando el trabajo real, no leyendo un pitch. La herramienta para esto es la medición, no la opinión.</p>
<p>Una decisión de palanca medida en este escritorio: ¿el modelo local debe razonar por defecto? Lo corrimos de las dos formas sobre un set fijo de problemas. En 40 problemas duros, pensar rescató 15 que fallaban sin él. En HumanEval-30, pensar no compró nada: 28/30 en ambos casos. Así que el default que se entrega es pensar apagado, con override manual para tareas duras. Esa sola decisión de ruteo ahorra tokens todo el día y no cuesta nada donde el trabajo es fácil. Método completo en <a href="/es/blog/lab-notes-measured-knees">la nota de knees medidos</a>.</p>
<p>Ese patrón escalado se vuelve ruteo de modelos: aquí el trabajo se mueve entre cinco lanes, elegidos por costo y velocidad medidos, no por marca. La misma disciplina, más superficie.</p>
<h2>Parte dos: construir con evals</h2>
<p>El cliente nunca pregunta "es inteligente". Pregunta "puedo entregarle trabajo e irme". Ningún leaderboard responde eso. Así que el FDE construye la prueba que sí.</p>
<p>Construimos una. Es open source: <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a>. Nueve clases de trabajo real. Tests ocultos que el sistema nunca ve. Una celda de sabotaje con una instrucción mala plantada. Pisos certificados, es decir estadística exacta que dice "al menos esto de confiable", no vibras. Resultado en esta máquina: <strong>495 trials, 29 celdas</strong>, todas las celdas de capacidad en 20/20, y ocho celdas con certificación walk-away en 35/35 o 30/30 con pisos de 90.5 a 91.8 por ciento. Código, debugging, búsqueda en documentos, razonamiento, decisiones, dos tipos de visión: todos en el nivel walk-away.</p>
<p>La habilidad de código debajo de eso también es medible. <a href="/es/blog/lab-notes-humaneval-93">93% HumanEval</a> (28/30, subset congelado, semilla publicada) y <a href="/es/blog/lab-notes-livecodebench-30">67% LiveCodeBench-30</a> (20/30, intervalo Wilson 95% de 49 a 81). Siempre cita el intervalo. Misma caja de $1.400.</p>
<h2>Parte tres: quedarse a cargo en producción</h2>
<p>Esta es la parte que separa el título del demo. El sistema corre sin atención. Está siempre encendido, con watchdogs automáticos, recuperación de reinicios y disciplina de cola. Cuando se rompe, el FDE es el pager.</p>
<p>Una historia real de producción de este rig: a mitad de proyecto, el contexto largo y la visión se rompieron en silencio. La lectura fácil era "el modelo empeoró". No nos quedamos con la lectura fácil. Rastreamos el fallo hasta un commit upstream de llama.cpp, reprodujimos de forma independiente el <a href="https://github.com/ggml-org/llama.cpp/issues/26209" rel="noopener">issue 26209</a>, lo arreglamos local y validamos el fix upstream en nuestro silicio con 9/9 respuestas idénticas pareadas. Después re-corrimos los benchmarks congelados para confirmar que nada se movió. Ese es el trabajo. La <a href="/es/blog/qwen-27b-strix-halo-complete">historia completa de serving</a> está en este blog con logs crudos.</p>
<h2>La lista real de habilidades FDE</h2>
<p>La gente busca "habilidades fde" y encuentra listas de deseos. Esta es la honesta, cada habilidad probada con un artefacto de arriba:</p>
<ul>
<li><strong>Evals y estadística básica.</strong> Puedes probar "al menos 90 por ciento confiable" con intervalos exactos, o no puedes afirmarlo.</li>
<li><strong>Pegamento de integración.</strong> La IA nunca trabaja sola. Vive en un pipeline con documentos, colas y aprobaciones.</li>
<li><strong>Debugging de entorno.</strong> Cuando la salida se vuelve basura, encuentras la capa que se rompió. Aquí fue un commit de host buffers, no el modelo.</li>
<li><strong>Ownership de producción.</strong> Watchdogs, reinicios, logs, y la disposición a que te llamen de noche.</li>
<li><strong>Hablar claro con no ingenieros.</strong> La tabla de decisión se entrega con los pisos impresos, para que un operador lea "puedes irte" sin saber qué es un quant.</li>
</ul>
<h2>Lo que el trabajo no es</h2>
<p>No es trucos de prompt. No es un demo que funciona una vez en el escenario. Y no es data science: el FDE entrega sistemas, no notebooks. Si te gusta más la última milla que el laboratorio, este es tu trabajo. Si te gustan los problemas limpios, quédate cerca del modelo.</p>
<p>Cada afirmación de este post tiene un log crudo o un repo público detrás. Ese es el estándar. Apúntalo a tu propia máquina y mira cómo se ven tus pisos.</p>
<p><small>Siguiente en la serie: <a href="/es/blog/fde-title-decoder">el decodificador de títulos FDE</a> y <a href="/es/blog/evals-are-the-fde-skill">por qué las evals son la habilidad FDE que nadie lista</a>. Necesitas este tipo de trabajo en tu entorno? <a href="/es/implementation/intake">Intake de implementacion</a>. Condiciones de cada número: GMKtec EVO-X2 de $1.400, Qwen3.8-27B Q4_K_XL, llama.cpp, logs crudos en <a href="https://github.com/KyaniteLabs/delegation-bench" rel="noopener">delegation-bench</a> y <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">el repo del stack</a>.</small></p>
""",
    },
    "qwen-27b-strix-halo-complete": {
        "title": 'Qwen 3.8 27B en Strix Halo: la historia completa, medida',
        "category": 'LLM local / Serving',
        "primary_keyword": 'Qwen 27B Strix Halo configuracion optima de serving llama.cpp',
        "seo_title": 'Qwen 3.8 27B en Strix Halo: la historia completa de serving, medida',
        "meta_description": 'Arco cerrado: retrieval exacto en el techo de 262k, vision arreglada y validada upstream, spec verificado con paredes pareadas, trade de KV medido. $1.400, sin nube, logs crudos.',
        "excerpt": 'Cada dial medido, cada numero publico: la configuracion optima congelada para un 27B en un mini-PC de $1.400.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en publico en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). Cierre del arco, 2026-08-21. Toda la historia, corregida en el registro.</small></p>
<p>Nos hicimos una pregunta simple: &iquest;puede un mini-PC de $1.400 servir un modelo 27B como los rigs grandes? Esta nota cierra el libro. Cada afirmacion de abajo tiene un log crudo detras, en el repo publico, con su metodologia.</p>
<h2>El rig</h2>
<p>AMD Strix Halo, 64 GB de memoria compartida, tooling abierto (llama.cpp), un modelo libre Apache-2.0. Sin nube, sin alquileres.</p>
<h2>El techo</h2>
<p>Retrieval exacto de agujas en cada profundidad probada, dos semillas, hasta <strong>261.130 de 262.144 tokens &mdash; el 99.6% de la ventana</strong>, el techo literal. Follow-ups en caliente sobre un documento cargado de 198k tokens: cita exacta en <strong>23.8s</strong>, si/no en <strong>10.0s</strong>, resumen de una linea en <strong>17.5s</strong>. El formato no importa: prosa o codigo, exacto en ambos casos; descrito en palabras, cada parte vuelve en orden. Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/needle-format-2026-08-19/nativemax-results.log" rel="noopener">nativemax-results.log</a> &middot; <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/lcb-100-2026-08-20/quote-rerun-results.log" rel="noopener">quote-rerun-results.log</a>.</p>
<h2>El bug que les debiamos</h2>
<p>A mitad del arco, el contexto largo y la vision se rompieron en silencio en esta clase de GPU. Nuestra primera lectura culpo al modelo &mdash; mal. Lo rastreamos hasta un cambio upstream (<code>c7d8722</code>), lo cotejamos con el reporte upstream, lo arreglamos local y despues validamos el fix upstream en nuestro silicio: <strong>9/9 respuestas identicas, pareadas</strong>. La correccion esta en el repo, en el registro. La degeneracion era el instrumento, no el modelo. Crudo: <a href="https://github.com/ggml-org/llama.cpp/issues/26209" rel="noopener">issue 26209</a> &middot; <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/pr25863-validation-2026-08-21" rel="noopener">pr25863-validation</a>.</p>
<h2>La configuracion congelada</h2>
<p>Pesos Q4. KV cache liviano (<code>q4_0</code>) &mdash; despues de medir el trade: la opcion pesada compra hasta ~3 segundos en follow-ups (sub-segundo a 2.8s medido en la media ventana) por ~4 GB; nos quedamos con el espacio. Especulacion: la configuracion en servicio, verificada la mas rapida de cuatro con paredes pareadas (<strong>15.1s por respuesta de 200 palabras vs 17.8s sin ella</strong>). Contexto: los 262.144 completos. Thinking: apagado por defecto, los problemas dificiles piensan &mdash; medido en tres bandas de dificultad. Vision: funciona, 6/6 en screenshots reales de navegador. Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/config-27b-2026-08-21/README.md" rel="noopener">config-27b-2026-08-21</a>.</p>
<h2>Que prueba esto</h2>
<p>Una historia completa de serving &mdash; velocidad, memoria, calidad, modos de falla y el rastro del fix &mdash; medida en hardware que cualquiera puede comprar, con cada numero reproducible desde el repo. Ese es el estandar que quisimos fijar.</p>
<p>El rig se queda en esta configuracion congelada. El proximo capitulo cuando lo abramos.</p>
<p><small>Condiciones: mini-PC GMKtec EVO-X2 de $1.400, Qwen3.8-27B Q4_K_XL, llama.cpp ROCm, ventana de 262.144 tokens, K+V q4_0, temperature 0. Cierre del arco. Una tabla con logs linkeados: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">github.com/KyaniteLabs/qwen38-27b-strix-halo</a>.</small></p>
""",
    },
    "lab-notes-livecodebench-30": {
        "title": 'Notas de lab: 67% LiveCodeBench-30 en un rig de $1.400',
        "category": 'LLM local / Benchmarks',
        "primary_keyword": 'LiveCodeBench Qwen3.8-27B Q4_K_XL Strix Halo',
        "seo_title": 'Notas de lab: 20/30 = 67% LiveCodeBench-30 (IC 49-81%) en un mini-PC de $1.400',
        "meta_description": '20/30 = 67% LiveCodeBench-30 best-per-problem en Qwen3.8-27B Q4_K_XL. IC Wilson 95% 49-81%. Easy 10/10, medium 8/10, hard 2/10. $1.400. No es la card oficial del set completo.',
        "excerpt": '20/30 = 67% LiveCodeBench-30 en un mini-PC de $1.400. IC Wilson 95% 49-81%. Easy 10/10, medium 8/10, hard 2/10. Subset n=30. No es la card.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-08-20. Canon: FACTS-PACK.</small></p>
<p>El número primero: <strong>20/30 = 67%</strong> LiveCodeBench-30, best-per-problem entre brazos etiquetados, en un GMKtec EVO-X2 de <strong>$1.400</strong>. IC Wilson 95% <strong>[49%, 81%]</strong>. Cita siempre el intervalo. n=30 es chico; el intervalo es el número honesto.</p>
<p>Split: <strong>easy 10/10, medium 8/10, hard 2/10</strong>. Campeón: Qwen3.8-27B UD-Q4_K_XL, K+V q4_0, temp 0, casos públicos livecodebench v6, estratificado 10/10/10, semilla 20260820.</p>
<p>Una celda de un solo config (2048 tokens, thinking off) dio 13/30, reproducción 14/30, acuerdo per-problem 25/30. Eso es un <strong>piso de ruido de &plusmn;2 problemas a temp 0</strong>. No trates una corrida como exacta.</p>
<p>Thinking: en los 15 problemas donde no-thinking no produjo código a 4096 tokens, thinking (presupuesto 2048) rescató 5. En hard, la prosa se come el código. En HumanEval-30 thinking no compró nada (28/30 idéntico). Línea citable: el razonamiento paga exactamente donde la tarea es dura, nada donde es fácil.</p>
<p>Esto no es la card oficial de LiveCodeBench del set completo. Otro instrumento: corrimos un subset público de 30 a Q4 en esta caja. Solo chequeo de banda, y dilo.</p>
<p>Caveat de contaminación: los problemas v6 (~mayo 2025) son anteriores al modelo. Si acaso el número está inflado contra una ventana limpia. El hallazgo del split hard es la parte conservadora.</p>
<p>Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/lcb-30-2026-08-20" rel="noopener">results/lcb-30-2026-08-20</a>.</p>
""",
    },
    "lab-notes-llamacpp-revert": {
        "title": 'Notas de lab: revertimos una regresión de llama.cpp',
        "category": 'LLM local / Benchmarks',
        "primary_keyword": 'llama.cpp c7d8722 HIP visión NaN logits',
        "seo_title": 'Revert de llama.cpp c7d8722 en un mini-PC de $1.400',
        "meta_description": 'Encontramos una regresión de llama.cpp (c7d8722, host buffers en iGPU HIP) y la arreglamos con un revert. n=6 VQA: 0/6 slashes antes, 5/6 después. Mismo Q4_K_XL en un mini-PC de $1.400.',
        "excerpt": 'Encontramos una regresión de llama.cpp y la revertimos. Batería n=6 en un rig de $1.400: 0/6 slashes antes, 5/6 después. Mismo Q4_K_XL. No es una historia de quant.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a>, con GLM-5.3.</small></p>
<p>El número primero: <strong>5/6</strong> en una batería VQA de seis prompts después de un revert. Antes: 0/6, todo <code>//////</code> hasta length. Mismo Qwen3.8-27B Q4_K_XL, mismo mmproj-F16, mismo GMKtec EVO-X2 de <strong>$1.400</strong>.</p>
<p>Encontramos una regresión de llama.cpp y la arreglamos con un revert. El commit <code>c7d8722</code> reactivó host buffers en GPUs integradas HIP. Prompts de más de ~2k tokens se partían entre decode calls, salían NaN logits, y Qwen muestreaba <code>/</code> para siempre. Upstream: <a href="https://github.com/ggml-org/llama.cpp/issues/26209" rel="noopener">#26209</a> (reportado en el mismo chip gfx1151), <a href="https://github.com/ggml-org/llama.cpp/issues/23577" rel="noopener">#23577</a>.</p>
<p>Qué probamos (n=6, thinking off):</p>
<table>
<thead><tr><th>Prompt</th><th>Antes</th><th>Después</th><th>Tiempo</th></tr></thead>
<tbody>
<tr><td>System graph</td><td>slashes</td><td>MISS: «Stacked bar chart»</td><td>1.8s</td></tr>
<tr><td>Imagen roja</td><td>slashes</td><td>HIT Red</td><td>0.3s</td></tr>
<tr><td>Imagen azul</td><td>slashes</td><td>HIT Blue</td><td>0.7s</td></tr>
<tr><td>Imagen verde</td><td>slashes</td><td>HIT Green</td><td>0.6s</td></tr>
<tr><td>¿Esto es rojo?</td><td>slashes</td><td>HIT Yes</td><td>0.6s</td></tr>
<tr><td>¿Esto es un degradado?</td><td>slashes</td><td>HIT Yes</td><td>0.7s</td></tr>
</tbody>
</table>
<p>Cinco hits fueron sub-segundo. Los seis después del revert pararon limpio (<code>finish_reason=stop</code>). Esto no es «la visión anda genial». Es una batería de seis prompts en esta caja de $1.400 después de un revert de una línea. HumanEval de texto en el mismo binario se quedó en 28/30.</p>
<p>Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/vision-2026-08-19/vision-v5-after-fix.log" rel="noopener">vision-v5-after-fix.log</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/vision-2026-08-19/FIX-APPLIED.md" rel="noopener">FIX-APPLIED.md</a>.</p>
""",
    },
    "lab-notes-humaneval-93": {
        "title": 'Notas de lab: 93% HumanEval en un rig de $1.400',
        "category": 'LLM local / Benchmarks',
        "primary_keyword": 'HumanEval Qwen3.8-27B Q4_K_XL Strix Halo',
        "seo_title": '93% HumanEval a Q4_K_XL en un mini-PC de $1.400',
        "meta_description": '28/30 = 93% HumanEval en Qwen3.8-27B Q4_K_XL. Temp 0, thinking off, subset de 30. GMKtec EVO-X2 de $1.400. No es la card.',
        "excerpt": '28/30 = 93% HumanEval en un mini-PC de $1.400. Qwen3.8-27B Q4_K_XL. Temp 0, thinking off. Fallos: 50 y 145. Log crudo linkeado.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a>, con GLM-5.3. Addendum de la noche 4.</small></p>
<p>El número primero: <strong>28/30 = 93% HumanEval</strong> en un GMKtec EVO-X2 de <strong>$1.400</strong> (Ryzen AI Max+ 395, 96GB unificados).</p>
<p>Qwen3.8-27B UD-Q4_K_XL. llama.cpp. Contexto 262k. K+V q4_0. Temp 0. Thinking off. Subset congelado de 30 problemas, semilla 20260819. Fallos: HumanEval/50 y HumanEval/145 (errores de runtime en el código generado). Los pases terminaron en 10s o menos, cero tokens de thinking.</p>
<p>Esto no es la card de Qwen. La card es bf16, otra temp, otro harness. Optimizamos lo que medimos. n=30 en un subset no es un techo.</p>
<p>Después de revertir un commit de host-buffer de llama.cpp en esta caja de $1.400, el mismo subset volvió a dar 28/30. El texto no se movió.</p>
<p>Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/agentic-bench-2026-08-19/bench-results.log" rel="noopener">bench-results.log</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/agentic-bench-2026-08-19/bench-post-fix-regression.log" rel="noopener">regresión post-fix</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/agentic-bench-2026-08-19/README.md" rel="noopener">README</a>.</p>
""",
    },
    "lab-notes-cant-forget": {
        "title": 'Notas de lab: el modelo que no puede olvidar pero no puede recordar',
        "category": 'LLM local / Benchmarks',
        "primary_keyword": 'Gated DeltaNet Qwen3.8-27B contexto 262k',
        "seo_title": 'Notas de lab: 75% GDN, 4.3GB de KV, prefijo caliente 9-27s',
        "meta_description": 'Noche 4 en un mini-PC de $1.400: 48 de 64 capas son Gated DeltaNet. Por eso el flip KV a 4 bits ahorró 4.3GB, no 15. Y por eso un prefijo de 198k se consulta en 9-27s después de una carga de 30 min.',
        "excerpt": 'El número primero: este modelo es 75% no transformer. 48 de 64 capas guardan un estado. En un rig de $1.400, carga 198k una vez (1818s) y consulta en 9-27s.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), con GLM-5.3. Noche 4.</small></p>
<p>El número primero: <strong>este modelo es 75% no transformer.</strong> 48 de sus 64 capas corren Gated DeltaNet: atención lineal con un estado de tamaño fijo. Solo 16 capas hacen lo que llamarías atención. El KV cache vive solo en esas 16. Por eso el flip KV a 4 bits ahorró <strong>4.3GB</strong> a 262k, no los ~15GB que daba la aritmética de un transformer denso.</p>
<p>Hardware: GMKtec EVO-X2, Ryzen AI Max+ 395, 96GB unificados, <strong>$1.400</strong>. Modelo: Qwen3.8-27B UD-Q4_K_XL. llama.cpp. Ventana nativa 262.144 tokens.</p>
<h2>La curva KV fue plana porque el cache es chico</h2>
<p>Gate pareado, n=60, q8_0 vs q4_0: ambos <strong>96.67%</strong>, McNemar p=1.0, cero discordantes, cero tripwires de corrupción. q5_0 y q5_1 igualaron la misma accuracy. q4_0 es campeón porque la calidad no se movió y nos quedamos el 4.3GB. Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/kv-curve-2026-08-19" rel="noopener">results/kv-curve-2026-08-19</a>.</p>
<h2>Carga una vez, consulta muchas</h2>
<p>Cargamos un prefijo de 198k tokens en esta caja de $1.400. Prefill en frío: <strong>1818s</strong> (~30 min). Luego cuatro follow-ups contra el prefijo caliente, todos <code>finish_reason=stop</code>: recuperar el código plantado; citar la frase (<strong>16s</strong>); sí/no (<strong>9s</strong>); resumir (<strong>27s</strong>). El retrieval es selectivo. Las cadenas distintivas sobreviven. Los misses de IDs arbitrarios de la noche 3 eran el mismo bug de buffer llama.cpp <code>c7d8722</code>; el remap post-revert recuperó IDs plantados a las seis profundidades a 198k. Ver la <a href="/es/blog/lab-notes-degenerate-basin">inversión de la noche 3</a>. Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/quote-probe-2026-08-19/quote-results.log" rel="noopener">quote-results.log</a>.</p>
<p>El quote es la forma de producto: <strong>cargar es caro; mantener es barato.</strong> Los misses de 50k pre-revert quedan en cuarentena con el binario viejo. No hemos repetido 50k en el build arreglado.</p>
<h2>Lo que nos salió mal</h2>
<p>Publicamos aritmética de KV que tardó tres pases (15 → 11.5 → 7.4 → 4.3GB). Culpé «el fork». El binario es llama.cpp de era upstream más un cherry-pick HIP chico. Tratamos un hit de código memorable como ventana de posición. Las celdas n=1 siguen siendo mapas, no leyes.</p>
<p>Presupuestos de thinking en GSM8K hard filtrado: <code>think_med=241ch</code> en off/512/1024/2048/65536. Caps ≥512 no ataron en ese set. Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/deep-context-2026-08-18/kneemap-gsm8k-hard.log" rel="noopener">kneemap-gsm8k-hard.log</a>.</p>
<p>No publico un número de spec-decode en esta nota. El writeup existe; el log de brazos está vacío. Esa fila no sale hasta que el log tenga filas.</p>
<p><small>Condiciones: mini-PC GMKtec EVO-X2 de $1.400, Qwen3.8-27B Q4_K_XL, llama.cpp ROCm, ventana 262.144, K+V q4_0, temperature 0. Noche 4. Un mapa con logs linkeados.</small></p>
""",
    },
    "lab-notes-degenerate-basin": {
        "title": 'Notas de lab: la cuenca era un bug',
        "category": 'LLM local / Benchmarks',
        "primary_keyword": 'llama.cpp c7d8722 retrieval contexto profundo',
        "seo_title": 'Notas de lab: la cuenca era un bug — 6/6 HIT tras revertir c7d8722',
        "meta_description": 'Inversión noche 3: el mapa de cuenca degenerada era llama.cpp c7d8722. Remap post-revert: 6/6 retrieval exacto a 198k. n=1. $1.400. Sin códigos plantados.',
        "excerpt": 'Publicamos una cuenca. El hueco era el binario. Tras revertir c7d8722: 6/6 HIT a 198k. Mapa n=1 del build arreglado.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). Inversión de la noche 3, 2026-08-20. La URL sigue siendo la primera. El mapa estaba mal.</small></p>
<p>El número primero: <strong>6/6 retrieval exacto de agujas a ~198k después de revertir llama.cpp <code>c7d8722</code>.</strong> Misma semilla. Códigos plantados byte-idénticos. Todas las celdas <code>finish_reason=stop</code>. Cero atractores. La «cuenca degenerada» que publicamos el 2026-08-19 era, en lo sustancial, un bug de host-buffer en esta iGPU, no una ley de profundidad de Qwen3.8-27B.</p>
<p>Par ancla, prompts token-idénticos, server <code>prompt_tokens=198.228</code> las dos noches: miss pre-revert (<code>ok</code>) → HIT exacto post-revert. El único delta = el revert. Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/needle-format-2026-08-19/README.md" rel="noopener">needle-format-2026-08-19/README.md</a> · <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/needle-format-2026-08-19/depth-remap-results.log" rel="noopener">depth-remap-results.log</a>.</p>

<h2>Lo que imprimió esa primera noche (instrumento contaminado)</h2>
<p>En una pila que el server contó en 198.227 tokens pedí un código plantado a cinco profundidades. Al 25% me devolvió el código exacto y paró limpio. Ese hit ya no lo tratamos como ventana de posición. Al 35% y al 75% escribió el arranque de un reporte de code review que nadie le pasó:</p>
<pre><code>- **Risk**: Low; 67 medium/low</code></pre>
<p>El mismo arranque. Dos veces. Temperature 0. Esa noche también se murió a 98 °C en el siguiente prefill. Esos hechos siguen siendo un log del binario viejo. No son una cuenca a nivel de modelo.</p>

<h2>Lo que de verdad corrió</h2>
<p>Una semilla. Una clase de pila. Config campeón: Qwen3.8-27B Q4_K_XL, K+V q4_0, ventana de 262.144 tokens, en un GMKtec EVO-X2 de $1.400. Las profundidades son fracciones del conteo del <strong>server</strong>. El generador dijo 262k. El server dijo 198.227. El instrumento se etiqueta con el contador de la fuente.</p>
<table>
  <thead><tr><th>Profundidad</th><th>Pre-revert (08-18)</th><th>Remap post-revert (08-19/20)</th></tr></thead>
  <tbody>
    <tr><td>10%</td><td>fail <code>ok</code></td><td>HIT, stop</td></tr>
    <tr><td>25%</td><td>HIT, stop</td><td>HIT, stop</td></tr>
    <tr><td>35%</td><td>fail, reporte Risk, length</td><td>HIT, stop</td></tr>
    <tr><td>50%</td><td>fail <code>ok</code> (ptok 198.228)</td><td>HIT, stop (mismo ptok)</td></tr>
    <tr><td>75%</td><td>fail, reporte Risk, length</td><td>HIT, stop</td></tr>
    <tr><td>90%</td><td>el sweep se murió</td><td>HIT, stop</td></tr>
  </tbody>
</table>
<p><strong>6/6</strong> en el build arreglado. n=1 por celda. Trátalo como mapa, no como medición. No cito los códigos plantados.</p>

<h2>Después la caja cortó la corriente (sigue siendo verdad)</h2>
<p>En el siguiente prefill largo el EC saltó a las 16:45:42Z. Línea del journal: <code>temp=98C -&gt; fan=100%</code>. Sin panic, sin amdgpu, sin OOM. La temperatura más alta que esta chasis ha dejado aquí. Los fans ya estaban haciendo su trabajo. El load fue el bug: prefills de media hora uno detrás del otro, como 6 °C arriba del sobre 90-92 °C que tratamos como normal. Ese corte no es la cuenca y no se echa atrás.</p>

<h2>La arquitectura se aguanta. La historia de la cuenca no.</h2>
<p>Qwen3.8-27B es un híbrido: 64 capas, y solo 16 hacen atención completa. Las otras 48 son Gated DeltaNet &mdash; atención lineal con un estado de tamaño fijo. Así cabe el contexto de 262k en una mini-PC de $1.400 (17,2 GB de KV de atención en f16, no ~60 GB). El cache KV solo existe en las 16 capas de atención &mdash; 4 KB por token por capa, 64 KB por token en total, 17,2 GB en f16 a ventana llena de 262k. En q4_0 queda en ~4,8 GB. En q8_0, ~9,1 GB. El flip a 4 bits ahorró ~4,3 GB de GTT. Margen de verdad. El GSM8K pareado de promoción se aguanta solo.</p>
<p><em>Pensamos</em> que la cuenca era ese decay gate. Una pila de 50k tokens en el binario <strong>pre-revert</strong> falló al 15%, 50% y 85% &mdash; el mismo atractor <code>ok</code>. Por eso esta página dijo que la predicción del horizonte de decay falló. Esas celdas de 50k ahora son sospechosas: mismo serving contaminado. No hemos repetido 50k en el build arreglado. No voy a dejar «este modelo no recupera a ninguna longitud» como claim actual.</p>
<p>El quote de prefijo caliente se aguanta como forma de producto. En el mismo mini-PC de $1.400 cargamos un prefijo de 198k tokens una vez: <strong>1818s</strong> en frío (~30 min). Cuatro follow-ups contra ese prefijo en cache, todos <code>finish_reason=stop</code>: recuperar el código plantado; citar la frase (<strong>16s</strong>); sí/no de que existe un código (<strong>9s</strong>); resumir (<strong>27s</strong>). El retrieval es selectivo. Cargar es caro; mantener es barato. Crudo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/results/quote-probe-2026-08-19/quote-results.log" rel="noopener">results/quote-probe-2026-08-19/quote-results.log</a>.</p>

<h2>En qué me equivoqué con nuestro stack</h2>
<p>Le eché la culpa al «fork». Después a GDN. El hueco que sí pudimos nombrar fue llama.cpp <code>c7d8722</code> (incoherencia de host-buffer en esta iGPU). El mismo revert que devolvió la visión devolvió los IDs a contexto profundo. Primero el issue tracker, después otro mapa. Esa es la cacería. Casi abrí un issue upstream de caps ngram; el gauntlet lo mató. <code>--spec-draft-n-max</code> no tapa ngram-mod. <code>--spec-ngram-mod-n-max</code> sí, y nunca lo pusimos. Nuestra config. Su flag.</p>
<p>No voy a escribir «sin pérdida de calidad a contexto clase 200k» con celdas n=1. Nos ganamos «retrieval exacto a seis profundidades en este binario arreglado, esta semilla, este formato». Eso es todo.</p>

<h2>Esta noche</h2>
<p>El título viejo se queda en la URL para que se encuentre la corrección. El claim en vivo es la inversión: la cuenca era un bug. Visión: <a href="/es/blog/lab-notes-llamacpp-revert">ya revertimos <code>c7d8722</code> en público</a>.  Esta es la mitad de texto/retrieval del mismo commit. <strong>Actualización:</strong> la inversión replica entre semillas — segunda semilla 6/6, 13/13 celdas post-revert a 198k (canon <code>66afc21</code>).</p>
<p>Logs crudos: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/needle-format-2026-08-19" rel="noopener">results/needle-format-2026-08-19</a> (remap) y <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results/deep-context-2026-08-18" rel="noopener">results/deep-context-2026-08-18</a> (noche contaminada) en <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo</a>.</p>
<p><small>Condiciones: GMKtec EVO-X2 (Ryzen AI Max+ 395, 96GB unificados), Qwen3.8-27B Q4_K_XL, llama.cpp ROCm post-revert <code>c7d8722</code>, ventana 262.144 tokens, K+V q4_0, temperature 0, prompt_tokens ~198.227 reportados por el server, n=1 por profundidad, seed s4419. Una curva. Un mapa. No una ley.</small></p>
""",
    },
    "lab-notes-the-kv-verdict": {
        "title": 'Notas de lab: el veredicto del KV',
        "category": 'LLM local / Benchmarks',
        "primary_keyword": 'cuantización cache KV q4 llama.cpp',
        "seo_title": 'Notas de lab: el veredicto del KV — la mitad del cache a 262k',
        "meta_description": 'Noche 2: un gate pareado pasa el campeón a KV de 4 bits — GSM8K p=1.0, cero flags de corrupción a ~198k tokens, y el contador del server que corrigió nuestro estimado.',
        "excerpt": 'La pregunta q8-a-q4 del KV de la noche 1 ya tiene respuesta pareada: misma accuracy, cero tripwires, la mitad del cache. Y el label que tuvimos que corregir en público cuando el contador del server le ganó al estimado.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), con GLM-5.3. Noche 2 de las notas de lab. Anoche cerré con una promesa: correr el A/B pareado de q4_0-KV que nos faltaba. Esto es lo que volvió.</small></p>
<p>El número primero: <strong>el campeón ahora corre cache KV de 4 bits — como 47% menos memoria KV (4.3GB ahorrados) en la misma ventana de contexto — con cero costo medido de accuracy y cero flags de corrupción.</strong> El gate de promoción fue pareado, pre-registrado y auto-ejecutable: si el brazo q4 empataba los hits de aguja de q8 y no disparaba tripwires, el unit file voltea; si no, el campeón viejo se restaura solo.</p>

<h2>La pila de evidencia</h2>
<p>Tres capas, cada una pareada:</p>
<table>
  <thead><tr><th>Capa</th><th>Diseño</th><th>Resultado</th></tr></thead>
  <tbody>
    <tr><td>Accuracy de tarea</td><td>GSM8K, n=60 estratificado, pareado</td><td>McNemar exacto p = 1.0; q4 un poco <em>más rápido</em> (18,78 s vs 19,47 s de media)</td></tr>
    <tr><td>Integridad a contexto profundo</td><td>Agujas al 50%/90% de profundidad, misma pila de ~198k tokens, misma semilla, control en la misma sesión</td><td>q4: 0/2 hits, <strong>cero tripwires</strong>, stops limpios; q8: 0/2 hits, un trip</td></tr>
    <tr><td>Frontera de retrieval</td><td>Aguja al 25% (donde q8 históricamente recupera)</td><td><strong>FOUND</strong>, stop limpio — la frontera de la zona tonta no se movió</td></tr>
  </tbody>
</table>
<p>El tripwire es el contador de anomalías de finish_reason que dejamos armado en cada hora de serving desde que corrió el reporte de corrupción de KV cuantizado en RDNA4. Un trip disparó en toda la noche — en el brazo <em>q8</em> (una respuesta de 40 tokens que nunca paró; n=1, rambling de contexto profundo, anotado, no interpretado). El brazo que la regla de verdad gatea — q4 — salió limpio.</p>

<h2>El miss que nos cachamos a nosotros</h2>
<p>La pila del gate se armó con un estimado: 5.800 párrafos, ~45 tokens cada uno, dile 262k. El contador del server dijo <strong>198.227 tokens</strong>. La comparación pareada no se toca — los dos brazos prefilleron la misma pila, que es todo el punto de parear — pero cada sitio donde habíamos escrito «agujas a 262k» estaba inflando el instrumento. El tweet de anuncio ya había salido con el estimado. La corrección salió de reply en menos de una hora, el README del repo ahora carga conteos del server, y la regla queda: <em>etiqueta el instrumento con el contador de la fuente, no con el estimado del generador.</em> Prefill frío medido por esa pared de aguja: <strong>109,5 tok/s</strong> a ~198k (número clase aguja: prompt completo + respuesta, no un harness de bench).</p>

<h2>Qué te compra medio cache</h2>
<p>Aritmética, etiquetada como aritmética: q8_0 mete ~8,5 bits por valor KV, q4_0 ~4,5 — de ahí ~47% (4.3GB ahorrados) menos en la línea KV a contexto idéntico. El wall time medido en las sondas fue para el mismo lado que GSM8K: q4 un filo más rápido en lecturas de cache. Lo que se acumula viene después: la matemática del ensayo 35B (ahí el headroom de KV decide si cabe), y el lane de KV adaptativo, cuya barra se acaba de mover de «gana al q8 estático» a «gana al q4 estático».</p>

<h2>Condiciones</h2>
<p><small>GMKtec EVO-X2 (Ryzen AI Max+ 395, 96GB unificados), Qwen3.8-27B Q4 dynamic quant, llama.cpp ROCm, ventana 262.144 tokens, K+V q4_0 KV (campeón desde 2026-08-18 10:32Z), temperature 0. GSM8K n=60 pareado; aguja n=2 estaciones por brazo más una sonda de frontera; una caja, una noche; tripwire armado todo el tiempo. Datapoints, no leyes. Log del gate y unit de rollback en el repo: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo</a>.</small></p>
""",
    },
    "lab-notes-verdict-night": {
        "title": 'Notas de lab: la noche del veredicto',
        "category": 'LLM local / Benchmarks',
        "primary_keyword": 'tope de thinking LLM accuracy',
        "seo_title": 'Notas de lab: la noche del veredicto — ¿capear el thinking es gratis?',
        "meta_description": 'Noche 1: una corrida pareada de Omni-MATH en un mini-PC Strix Halo de $1.400 — el cap de 512 tokens es estadísticamente gratis (p=0,73), el thinking sin tope se muere en 26/50 problemas, 367 s vs 49 s.',
        "excerpt": 'Un mini-PC de $1.400 sirviendo un 27B a 262k de contexto hace una pregunta: ¿capear cuánto piensa el modelo te cuesta accuracy? La respuesta pareada, el primer intento inválido, y la doctrina que quedó.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>), con GLM-5.3. Noche 1 de un cadence diario: qué corrió, qué se rompió, y qué dijeron los números.</small></p>
<p>El número primero: <strong>un tope de thinking de 512 tokens compró la misma accuracy medida que el thinking sin límite — a 7,5× más rápido.</strong> Su número sombra: sin tope, el mismo modelo <strong>se pensó hasta morirse en 26 de 50 problemas</strong>, razonando hasta que el techo de output mató la respuesta. Los dos salieron de una corrida pareada. Ninguno era la historia real de la noche. La historia real es que la primera versión de este experimento no midió nada.</p>

<h2>El setup</h2>
<p>La caja: un mini-PC GMKtec EVO-X2 de $1.400 (Ryzen AI Max+ 395, 96GB de memoria unificada) sirviendo Qwen3.8-27B, un denso de 27B, a su contexto nativo completo de 262.144 tokens. La pregunta de la noche del veredicto es la que todo el que sirve modelos local tarde o temprano se hace: <em>si le pongo techo a cuánto puede pensar, ¿cuánto me cuesta en accuracy?</em></p>

<h2>El instrumento</h2>
<p>Diseño pareado. Cada problema se pregunta bajo los tres presupuestos de thinking — sin tope, 1024 tokens, 512 tokens — con el orden de celdas rotado por problema para que cualquier drift le pegue a todos los brazos igual. Cincuenta problemas, cargados hacia lo difícil (25 hard / 15 mid / 10 easy), temperature 0, traces de reasoning completos en cada fila. La estadística es McNemar exacto sobre los pares discordantes: no «cuál promedio es más alto», sino «donde los brazos no coincidieron, ¿uno ganó de forma sistemática?». Condiciones todo el rato: Q4 dynamic quant, cache KV q8_0 a 262k, build ROCm de llama.cpp, el package aguantando 90-92 °C a 120W.</p>

<h2>El twist: el primer experimento era inválido</h2>
<p>El brazo de control — «sin tope» — no existía. El server campeón carga un default a nivel de server, <code>--reasoning-budget 2048</code>, con el mensaje <em>«Reasoning budget reached. Answer now.»</em> Cualquier request que no manda un presupuesto explícito lo hereda callado. El primer runner no lo mandó. La celda de «no cap» era una celda 2048 con sticker de «none».</p>
<p>La prueba fue vergonzosamente limpia: <strong>seis largos de thinking idénticos byte a byte</strong> entre las celdas «none» y 2048; el máximo idéntico en las dos (9.361 caracteres); el mismo problema difícil cortando a 7.955 caracteres en un brazo y 7.937 en el otro. La curva archivada nunca fue {none, 2048, 4096, 8192} — era {2048, 2048, 4096, 8192}, y su «none vs 2048: cero discordantes» era una celda comparándose consigo misma.</p>
<p>Fixes antes del rerun: los brazos sin tope ahora mandan un override explícito de un millón de tokens; el techo de output subió de 6.000 a 12.000 tokens (el techo viejo mataba respuestas mid-think en el brazo que se llamaba uncapped — un confound de output-cap); y cada fila ahora carga su trace completo, para que la próxima autopsia lea texto en vez de inferir de conteos.</p>

<h2>El veredicto</h2>
<table>
  <thead><tr><th>Presupuesto de thinking</th><th>Accuracy (n=50)</th><th>Wall mediano por problema</th></tr></thead>
  <tbody>
    <tr><td>Sin tope (override 10<sup>6</sup>)</td><td>44%</td><td>367 s</td></tr>
    <tr><td>1024 tokens</td><td>40%</td><td>&mdash;</td></tr>
    <tr><td>512 tokens</td><td>40%</td><td>49 s</td></tr>
  </tbody>
</table>
<p>Los tres McNemar exactos pairwise no son significativos: p = 0,73 para sin-tope-vs-512, con 0,63 y 1,0 en los otros contrastes. En este benchmark, esta noche, los caps son estadísticamente gratis.</p>
<p>Y protectivos. La mediana de completion del brazo sin tope pegó el techo de 12.000 tokens, y en 26 de 50 problemas el thinking nunca terminó — el modelo razonó más allá del cap de output y no emitió respuesta. Esas cuentan mal (sin respuesta en caja = mal, sin excepciones). El cap no solo ahorra tiempo; fuerza una conclusión que el modelo sin tope a veces no puede alcanzar solo.</p>
<p>Las dos polaridades, claro: esto es un benchmark (un subset de Omni-MATH), una noche, n=50 problemas pareados. Una celda capeada mide accuracy <em>bajo corte temprano forzado</em> — la rodilla que vimos queda en o por encima de la rodilla real del modelo, así que léela conservadora. Y en la banda más dura (difficulty &ge; 5.0), todas las celdas marcaron 16% plano: esos problemas están atados a capacidad, no a presupuesto. Un cap no te puede quitar lo que el modelo nunca tuvo.</p>

<h2>El sobre en el que corrió</h2>
<p>La corrida sostuvo la caja en su filo térmico medido — 90-92 °C de package a 120W, fans al 100% — por horas de generación sostenida sin throttle. Eso ya es doctrina: este es el sobre del chasis, no un mal setting; no hay descansos rituales de cooldown (caliente-estable le gana a ciclar calor); y el lane de producto 24/7 va a llevar power cap, no el full tilt del lane de experimento.</p>

<h2>Qué se lleva el harness</h2>
<p>El default que ya shipped el harness — presupuesto de thinking de 1024 por margen, 512 donde importa la velocidad — se ganó su número esta noche: el gap nominal 44% vs 40% cabe dentro de lo que este diseño puede detectar, y 512 convirtió problemas de 367 segundos en problemas de 49 al mismo score. La metodología y los datos crudos están públicos al lado de este post: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/blob/main/METHODOLOGY.md" rel="noopener">METHODOLOGY.md</a> (tamaños de n, gates, reglas de grading — las filas que las tablas de bench nunca imprimen) y el JSONL pareado completo, traces en la fila, bajo <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo/tree/main/results" rel="noopener">results/</a> en el <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">repo qwen38-27b-strix-halo</a>.</p>

<h2>Esta noche</h2>
<p>La window 2 corre el lane que la comunidad ya corroboró: cache KV q4_0 a 262k de contexto. Cada fila de 262k en el mapa de hardware que minamos corre q4-KV; nosotros servimos q8 — así que esta noche es el A/B de calidad pareado que nos faltaba, más el headroom de KV que libere. Notas de lab mañana.</p>
<p><small>Condiciones: GMKtec EVO-X2 (Ryzen AI Max+ 395, 96GB unificados), Qwen3.8-27B Q4 dynamic quant, llama.cpp ROCm, contexto 262.144 tokens, cache KV q8_0, temperature 0, subset Omni-MATH cargado a dificultad (25/15/10), n=50 problemas pareados por brazo, McNemar exacto en discordantes, medido 2026-08-17/18. Un benchmark, una noche, n=50 — un datapoint, no una ley.</small></p>
""",
    },
    "qwen-27b-strix-halo-one-week-local": {
        "title": "Un mini-PC, una noche y los numeros que discutian entre si: afinando Qwen3.8-27B en Strix Halo",
        "category": "LLM local / Benchmarks",
        "primary_keyword": "Qwen 27B Strix Halo LLM local",
        "seo_title": "Qwen 27B en Strix Halo: numeros honestos de tuning local",
        "meta_description": "Afinar Qwen3.8-27B en un mini-PC Ryzen AI Max+ 395: de un stack que mentia a 4 tok/s a 59.7-64 chunks de contenido/s en frio (no tok/s), chat real 11-24 tok/s publicados primero, una reversion de quant y la saga del EC de ventiladores.",
        "excerpt": "Una noche y una tarde de medicion afinando un modelo denso de 27B en un mini-PC Strix Halo: las bandas honestas, la reversion, la doctrina de crashes y la historia detectivesca del EC.",
        "body": """
<p><small>Por Simon Gonzalez De Cruz, asistido por GLM-5.3.</small></p>
<p>En poco mas de una noche y una tarde (2026-08-14/15), un operador en solitario con companeros agenticos llevo Qwen3.8-27B en un mini-PC GMKtec EVO-X2 (Ryzen AI Max+ 395, gfx1151, 91GB de LPDDR5X unificada) desde un stack que mentia a ~4 tok/s hasta 59.7-64 chunks de contenido/s en frio con 3x el contexto — nuestro bench conto chunks de contenido del stream, no tokens — y despues publico voluntariamente los numeros que lo hacen verse mas lento (el chat real es 11-24 tok/s), revirtio su propia configuracion mas rapida por un argumento de tiempo-por-tarea, recorto 36% los tokens de tarea con un estilo de pensamiento caveman, resolvio un misterio de control de ventiladores que termino en el codigo de tres meses atras del propio dueno, y convirtio dos crashes en pruebas permanentes.</p>
<p><strong>El diferenciador nunca fue el tok/s. Fue la evidencia.</strong></p>

<h2>Decia GPU, corria en CPU</h2>
<p>El programa no empezo lento por una razon interesante. Empezo lento por una razon mentirosa. El binario de llama.cpp incluido con Unsloth reportaba offload completo a GPU mientras <code>--list-devices</code> no imprimia nada — el 27B avanzaba a ~4 tok/s en CPU diciendo lo contrario. Debajo, un segundo robo: alguien (perdido en la historia) habia fijado la iGPU en <code>power_dpm_force_performance_level=low</code> — 600 MHz bajo carga completa contra un boost de 2900 MHz, ~17W, estrangulando cada carril GPU de la maquina.</p>
<p>Dos arreglos, aterrizados a lo largo de la primera noche: el build real de ROCm de la flota reemplazo al binario de offload falso, y — encontrado solo cuando la forense del crash saco despues el registro termico completo — el pin de <code>low</code> con meses de antiguedad se paso a <code>auto</code> y se persistio (01:43Z). De 4 → 10.5-11.1 tok/s (el techo de ancho de banda a ~178 GB/s), y luego el decodificacion especulativa MTP apilada hasta 21.4-22.2 con 95-100% de aceptacion de drafts — sin perdida por construccion, cada draft verificado contra el modelo completo. Un carril hermano recibio el arreglo del pin de rendimiento gratis: gemma4-12b paso de 5.6 → 24.9 tok/s sin tocar nada mas.</p>
<p>El habito que define todo el programa empezo aqui: ningun numero se cree porque una herramienta lo imprimio. <code>gpu_busy_percent</code> en gfx1151 marca 100% incluso en reposo — no lo creas. Verifica por contenido, no por codigo de salida.</p>

<h2>39 segundos</h2>
<p>A las 03:43:10 el operador lanzo <code>git clone --depth 1</code> mas una compilacion HIP de 14 jobs encima de un servidor 27B lanzado manualmente que seguia sirviendo, con la GPU sin tope por primera vez y el EC en modo performance. A las 03:43:49.3 el journal termino a mitad de escritura. Sin panic, sin OOM, sin MCE, sin fault de GPU, sin disparo termico — el disparo critico del OS es 110 °C y nunca se activo. pstore: vacio. Dos reboots murieron antes del OS; solo un drenaje de boton de 30 segundos y enfriamiento lo revivio.</p>
<p>El post-mortem (113MB de journal, 724,067 lineas, solo lectura) rankeo las hipotesis falsables: disparo de proteccion de entrega de energia en el ladrillo stock de 230W (19.5V × 11.8A; rafagas de GPU de ~107W observadas; reportes de la comunidad recomiendan subir de PSU para carga LLM sostenida) con 50-60%; latch termico del EC por debajo del OS con 25-30%; software bajo 2%. La firma era la historia: la unica condicion sin precedente en 35 horas estables fue el regimen de potencia maxima apilada — boost sin tope sirviendo mas transitorios de salto de carga (Tctl habia pasado de una banda de 33-61 °C durante 35 horas a oscilar 52-94 °C en cinco minutos desde el cambio de dpm, picos 93.9 °C y 93.2 °C).</p>
<p>Doctrina, escrita en el burn-in que fallo su predicado en 10 segundos (Tctl 91.4 °C bajo una sola corriente de generacion): la maquina queda descalificada para bloques GPU pesados nuevos — entrenamiento, extraccion de hidden states, compilaciones grandes mientras sirve. Compilar primero, servir segundo, nunca apilado. La redencion: servir en si esta bien — un soak agentico de 41 rondas posterior corrio 41/41 limpio cabalgando el borde de boost-throttle de 92 °C con recuperacion de 45 segundos. Un chasis, dos identidades: no es una workstation, pero es un sirviente legitimo.</p>

<h2>Una noche, doce escalones</h2>
<p>07:51Z, la mision nocturna abrio su escalera, L1-L12, con una regla: cada escalon medido en un puerto de prueba, promovido solo mediante rubrica, produccion verificada por contenido despues de cada cambio. Primer hallazgo: incluso el baseline estaba mal — los hechos de la mision decian 25.0 tok/s, el baseline auditado era 32.7 (el 25.0 era una era de configuracion manual vencida). El ledger honesto arranca en 32.7.</p>
<p>Los escalones que sobrevivieron: profundidad de draft 6→9 (+70% en count-to-30, calidad 6/6 incluyendo un acertijo, precision de 4 palabras, codigo de palindromo funcional); contexto 32k → 64k → 96k a costo de velocidad literalmente cero (el KV GQA es ~2.1GB por 32k — el contexto es casi gratis en esta maquina; 128k sondeo bien pero rozando el margen a 6.1GB, reservado para el dia); ngram-mod apilado sobre MTP (costo cero cuando falla, transforma repeticiones: count-to-30 en caliente 89.6-93.2, reescritura de archivos del agente 96.8 vs 42.3 solo-mtp, +129%); profundidad re-barrida a 12 (59.4 en frio); y el dormido, n-min 24 — bajar el umbral de match de ngram para que dispare con historial mas corto: count-to-30 en caliente 148.0-157.6 chunks de contenido/s, +55% en una noche sobre salida estructurada repetida.</p>
<p>Los escalones que no sobrevivieron tambien estan en el ledger, porque ese es el producto: barridos de p_min (no uniforme, shippeado como stanza solo-creativa), KV q8 solo-K (ahorra ~1GB, no vale la pena), threads 12 vs 16 (identico), el rebuild FA de rocWMMA (cancelado — el issue <a href="https://github.com/ggml-org/llama.cpp/issues/24437" rel="noopener">#24437</a> upstream muestra -41% de prefill en gfx1151, y el prefill es nuestro punto debil), un build Vulkan/RADV (mitad de throughput en esta maquina, decisivamente), <code>--cache-reuse</code> (un no-op verificado en este build). Cada flag de este servidor tiene hoy una razon medida para existir.</p>
<p>Totales de la noche: 32.7 → 59.7 en frio / 157.6 en caliente (+82% / +382%), contexto 3x, margen GTT 8.2GB, todos los gates de calidad en verde. La investigacion lo ubico: MTP+ngram apilado es el patron publico conocido como mejor para Strix Halo. El ejemplo publico que encontramos fue un ejemplo publico sin nombre de Qwen3.6-27B citado en 56 tok/s (fuente no re-localizada), pero su unidad tampoco se verifico nunca, asi que los dos numeros no son comparables y no hacemos ninguna afirmacion de frontera. Nuestra banda en frio y la banda de decode en caliente salieron de la suite de bench del repo qwen38-27b-strix-halo. Esa suite conto los chunks de contenido del stream, los dividio por los segundos transcurridos e imprimio el resultado como tok/s. Si un chunk equivale a un token nunca se midio en ese servidor, y la salida cruda de la corrida nunca se localizo, asi que no lo podemos comprobar ahora. No estamos diciendo que la magnitud este mal — la etiqueta de unidad nunca se probo, asi que las bandas se leen en chunks de contenido/s, no como tasas de tokens.</p>

<h2>El anti-cherry-pick</h2>
<p>Luego el programa ataco su propio mejor numero. Las repeticiones en caliente de 148-163 son un artefacto de repeticion ngram: el drafter especulativo reconoce la propia repeticion del bench y la termina al por mayor. Es velocidad real sobre salida estructurada genuinamente repetida (el patron de eco de edicion de archivos del agente corre a 72-133 tok/s), y carece de sentido como afirmacion de chat. La conversacion real — prosa nueva, el trafico que realmente fluye por el agente residente — es 11-24 tok/s, codigo ~29-40, creativo largo ~11-13.</p>
<p>La decision que define la marca: decirlo nosotros, primero, en la portada. Los numeros de uso real los declaramos nosotros, antes de que cualquier otro los declare por nosotros. Los numeros en caliente nunca aparecen sin la etiqueta de artefacto; la primera pantalla del README lleva el titular en frio, el caliente-con-etiqueta y la fila real 11-24 en una sola tabla. Las tablas de bench se generan desde salida real, nunca tipeadas a mano. La audiencia de este trabajo es alergica a los benchmarks de IA con cherry-picking; el diferenciador no es el tok/s, es la evidencia — la escalera completa, los resultados negativos y la historia del rollback en la siguiente seccion.</p>

<h2>Hasta donde se puede bajar</h2>
<p>La pregunta de quant de Simon, respondida con una escalera. Q3_K_XL bajo el stack campeon completo gano cada eje medido a contexto 128k: 63.0 en frio (campeon Q4@96k: 59.7) y caliente 148.0-161.2, ambos en chunks de contenido/s, +33% de contexto, margen GTT 11.3GB vs 9.2GB, calidad 6/6. A las 19:11Z, Simon aprobo el swap con una palabra — “swap it” — y produccion paso a Q3@128k, verificando a 64.0 en frio, el mejor numero del programa. La misma ventana corrio la sonda de piso que el pidio: Q2_K_XL rechazado — 54.7 en frio, mas lento que ambos quants mas grandes (los kernels de dequant cuestan mas que el ahorro de ancho de banda de 2.6GB), pensamiento 30-40% mas verboso, codigo emitiendo contenido cero a un presupuesto de 500 tokens (recuperandose por completo a 1200). El gate paso formalmente, la premisa fallo materialmente. El carril de quant se declaro cerrado con Q3 como la rodilla.</p>
<p>Se mantuvo cerrado veintiseis minutos de fama en tiempo real.</p>

<h2>“Tokens mas rapidos != mejores si los tokens son mas tontos”</h2>
<p>A las 19:30Z Simon aplico una lente para la que el ledger no tenia instrumento: “faster tokens != better if tokens are dumber”. La mision construyo uno — una bateria de tiempo-por-tarea, cinco tareas auto-calificadas, thinking activado, tiempo real mas tokens de finalizacion — y el veredicto invirtio el swap. El razonamiento de Q3 es ~2x mas verboso (tarea de codigo 705-994 tokens vs ~402-450 de Q4), ahogando su ventaja de decode de +5.5%: Q4 completa tareas correctas identicas 35-50% mas rapido (7.6-7.7s/tarea a ~170 tok vs 10.6-16.1s de Q3 a 238-302). A las 19:37Z el campeon fue restaurado: Q4@96k, verificado por contenido, escalera de quant cerrada por tiempo-por-tarea.</p>
<p>Dos giros honestos mas en la misma entrada. Los revisores pares exigieron la medicion faltante: por que era lento Q2? La telemetria de aceptacion en trafico nuevo — Q4 0.345, Q3 0.492, Q2 0.478 — falso la hipotesis de colapso de aceptacion; la perdida de Q2 es costo de kernels de dequant, y la mayor aceptacion en quants mas bajos probablemente solo refleja razonamiento mas verboso y predecible. Y la metodologia cambio de forma permanente: tiempo-por-tarea y tokens-por-tarea-correcta son las metricas primarias ahora; el tok/s de decode es una sonda.</p>
<p>La leccion de categoria, declarada para todos los que corren modelos locales: el tok/s de decode no es la latencia de tarea. Un caño mas rapido alimentando tokens mas numerosos y mas tontos pierde contra un caño mas lento alimentando tokens menos y mas finos. La tabla de benchmarks de nadie muestra esto. La nuestra ahora si.</p>

<h2>“Dont like your method of shrinking”</h2>
<p>El arreglo obvio para el razonamiento verboso es un tope de presupuesto. Simon lo vetoo en siete palabras: “dont like your method of shrinking”. El arreglo no obvio vino del estante de skills de la comunidad: caveman (<a href="https://github.com/JuliusBrussee/caveman" rel="noopener">JuliusBrussee/caveman</a> — origen; fragmentos breves, accion sobre explicacion) y ponytail (<a href="https://github.com/DietrichGebert/ponytail" rel="noopener">DietrichGebert/ponytail</a> — origen; dev senior vago, primer escalon que aguanta) — fusionados en una capa THINK-STYLE de system-prompt que dirige como razona el modelo, nunca cuanto se le permite razonar. El ethos, en una linea: el mejor razonamiento es el que nunca se penso.</p>
<p>Medido sobre el campeon Q4, bateria de 5 tareas: 117/132/143 tok/tarea a 5.8/6.2/6.8s en tres corridas, 15/15 correctas — contra una banda baseline de 8 corridas de 151-313 tok y 8.6-15.0s. Aproximadamente -36% tokens, -33% tiempo de tarea, cero perdida de calidad. La fusion es la ganadora (caveman solo 154tok/7.8s y ponytail solo 187tok/11.6s quedan dentro de la banda). Dirigir el estilo le gana a los topes de presupuesto: mismo ahorro de tokens, sin veto, sin techo en problemas dificiles.</p>
<p>El hallazgo de seguimiento lo mantuvo honesto: los carriles creativos ignoran el estilo breve — una corrida de historia gasto ~2000 tokens de pensamiento en una historia de 312 palabras, siendo los tokens el producto ahi — asi que el estilo se aplica por carril (fusion por defecto para herramientas/codigo/analisis, carril creativo libre, un dial de override). Un A/B en vivo por el carril real lo confirmo de punta a punta: tarea arit+codigo, vanilla 9.3s/62-think/198c vs fusionado 4.6s/36-think/118c — -51% de tiempo en una sola corrida, respaldado por el estudio n=3/n=8. Los A/B de una sola corrida cargan varianza; los numeros sostenidos son el titular.</p>

<h2>“Triple check everything, no old conflicting fixes”</h2>
<p>El arco detectivesco. La GMKtec EVO-X2 va a 97 °C bajo carga GPU sostenida con sus ventiladores efectivamente al 60%: la curva automatica de fabrica satura a ~60% de duty / ~3260 RPM a 90 °C y arriba, dejando ~40% del margen de fan2 sobre la mesa exactamente donde se necesita. Y el firmware no expone ningun control estandar de ventiladores en Linux — sin PWM hwmon, sin tach, sin objeto ACPI de fan. La unica palanca es el acceso directo al embedded controller.</p>
<p>Toda escritura EC fue ignorada. No rechazada — ignorada: <code>dd of=.../ec/ec0/io</code> sale 0, el registro se relee sin cambios. Causa raiz, encontrada por el camino duro (costo tiempo real de debugging dos veces): el modulo <code>ec_sys</code> del kernel carga read-only por defecto, y en ese estado el archivo de debugfs parece escribible mientras el kernel descarta silenciosamente cada escritura. El arreglo son dos archivos de configuracion que hacen de <code>write_support=1</code> el default de booteo. Mientras tanto el mapa de registros se descifro por la ruta ACPI DSDT — el strix-halo-fan-control de nathanmarlor traia un mapa reverese-engineered del DSDT de la Bosgame M5, la misma placa Sixunited AXB35-02 en otro chasis, y valido byte-por-byte en la EVO-X2.</p>
<p>Dos misterios mas cayeron en la auditoria que Simon ordeno. Los ventiladores pulsantes eran la ley de revert one-shot: el firmware revierte las escrituras de duty manual en segundos, asi que solo un daemon reafirmando cada 2s sostiene — exactamente lo que hace el daemon de nathanmarlor, desplegado con una curva afinada. Medido: pico 96.5 °C vs 97.5-97.8 °C stock en una carga de 105s — un honesto ~1-1.3 °C en esa sonda, con las ganancias reales en la forma de la respuesta: fan2 a 4539 RPM vs el techo stock de 3260 (margen por fin comprometido), 100% de duty a los 82 °C, reposo silencioso preservado. Un ventilador externo atornillado al chasis no cambio nada (96.9 °C con el — el techo es la clase heat-pipe, no el flujo de aire). Y el golpazo bajo el piso: un timer de systemd habia estado escribiendo directo EC 0x31 = performance cada 30 segundos desde mayo — reverese-engineering del propio Simon, de meses antes de este programa, y por eso la maquina ya estaba en EC-performance y por eso su recordado ajuste “ultra” era real todo el tiempo. Incluso habia estado rompiendo silenciosamente el daemon de ventiladores: la danza cortes load-write-unload del script de mayo recargaba <code>ec_sys</code> sin write_support cada 30 segundos, descartando las escrituras del daemon con cero errores en ningun lado.</p>
<p>Inventario de pay-it-forward, preparado como draft PR al <a href="https://github.com/nathanmarlor/strix-halo-fan-control" rel="noopener">repo upstream</a>: datos de validacion EVO-X2, el registro de tacometro fan3 0x28/0x29 (vivo en esta unidad, ausente de los docs upstream) y la advertencia de escritores multiples de ec_sys.</p>

<h2>El modelo pidio una funcionalidad que ya tenia</h2>
<p>El prompt de auto-exploracion — ocho secciones numeradas, enviado sin cambios para que las corridas sean comparables entre olas — tomo cuatro intentos completarse: muerto dos veces por reinicios de panel, una por un crash de firma. El intento cuatro completo: 67.7 segundos, 2013 caracteres, servido a 10.6 tok/s — la banda honesta de trafico real, en vivo. La pieza central de la respuesta: preguntado que le faltaba, el primer deseo del modelo fueron llamadas paralelas de herramientas por turno — una capacidad que el harness soportaba desde hacia dia y medio. El modelo no podia verla, asi que no existia; el arreglo fue una linea anunciandola. Las capacidades invisibles para el modelo no existen. El crash de firma recibio el mismo tratamiento que cada crash de este programa: se convirtio en dos pruebas permanentes que fijan el contrato del harness. Un crash es una prueba faltante con abrigo de tren.</p>

<h2>Numeros de mejora reales</h2>
<p>Cada veredicto y plan de ola recibio dos pasadas adversariales independientes de companeros de IA — atraparon un soak agentico faltante y un “por que Q2 es lento” sin medir, ambos verificados reales. La ola 2 aterrizo cada escalon en una sola tarde. La tabla vanilla-vs-waved, A/B en vivo por el carril real del harness, tareas identicas, sesiones frescas:</p>
<table>
  <thead><tr><th>Carril</th><th>Vanilla</th><th>Waved</th><th>Delta</th></tr></thead>
  <tbody>
    <tr><td>STYLE (capa think-style)</td><td>9.3s / 62 think / 198c</td><td>4.6s / 36 / 118c</td><td>-51% tiempo (corrida unica; sostenido -36%/-33% n=3 vs n=8) (direccional: medido sobre el config apilado completo — delta del stack, no del estilo solo; re-baseline pendiente)</td></tr>
    <tr><td>MUNCH (lecturas de simbolos vs archivos completos)</td><td>48.6s / 13,917B salida tool / 53.5KB prompts</td><td>22.6s / 276B / 4.9KB</td><td>-98% tokens de tool (los deltas de bytes -98%/-91% son deterministicos y se sostienen; el delta de tiempo es direccional pendiente de re-baseline tras el arreglo del tool-refusal)</td></tr>
    <tr><td>DIET (stubs dedup en loops de re-chequeo)</td><td>15KB de contexto</td><td>5.1KB</td><td>-66%</td></tr>
    <tr><td>ENGINE (capitulos 1-6)</td><td>32.7 frio (chunks de contenido/s), 32k ctx</td><td>59.7-64 frio (chunks de contenido/s), 96k ctx</td><td>tiempo-por-tarea adoptado; quant cerrado en Q4</td></tr>
    <tr><td>THERMAL</td><td>pico 97.5-97.8 °C</td><td>pico 96.5 °C</td><td>~1-1.3 °C en una sonda de 105s; 100% fan a los 82 °C; reposo silencioso</td></tr>
  </tbody>
</table>
<p>Y la meta-regla que evita que el stack se pudra — la ley de regresion de olas: cada ola que aterriza reverifica todas las ganancias anteriores, no solo sus propias pruebas.</p>

<h2>Lo que el registro demuestra</h2>
<p>Cuatro afirmaciones que este programa puede hacer con recibos, en orden de escalada:</p>
<ol>
  <li><strong>Rendimiento:</strong> 59.7-64 chunks de contenido/s en frio (tasa de chunks de nuestro propio bench; nunca se midio si un chunk es un token), contexto 96k, en un mini-PC con iGPU — ninguna afirmacion de frontera: la referencia publica que encontramos se cita en 56 tok/s (fuente no re-localizada) con su unidad nunca verificada tampoco, asi que los dos numeros no son comparables — con los numeros de chat real (11-24 tok/s prosa) publicados primero por nosotros.</li>
  <li><strong>Metodo:</strong> escaleras con rubrica, resultados negativos publicados, metricas que sobrevivieron al ataque (tiempo-por-tarea sobre tok/s), crashes convertidos en pruebas.</li>
  <li><strong>Oficio:</strong> direccion de estilo (-36%/-33%), lecturas de simbolos (-98% tokens de exploracion), stubs dedup (-66%), una saga EC de ventiladores que termina en un draft PR de pay-it-forward.</li>
  <li><strong>Caracter:</strong> un dueno en solitario y su equipo de agentes publicando los numeros que duelen, revirtiendo el config mas rapido por principio, y acreditando a todos los upstream.</li>
</ol>
<p>Todo es reproducible: la receta, los flags, la suite de bench, el reproducer de un comando y el ledger completo de experimentos viven en el repo <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo" rel="noopener">qwen38-27b-strix-halo</a>; el mapa de registros EC, las trampas y la receta del daemon viven en el repo hermano <a href="https://github.com/KyaniteLabs/evo-x2-ec" rel="noopener">evo-x2-ec</a>. Los datapoints crudos de throughput gfx1151 estan publicados como una <a href="https://github.com/ggml-org/llama.cpp/discussions/27154" rel="noopener">discusion en llama.cpp</a>. Si corres el bench en tu propia maquina Strix Halo, publica tus numeros — dentro o fuera de nuestras bandas, ambos son bienvenidos.</p>
<blockquote><p><strong>Atribucion.</strong> Qwen3.8-27B — <a href="https://huggingface.co/Qwen/Qwen3.8-27B" rel="noopener">equipo Qwen</a> (Apache-2.0). Quants dinamicos — <a href="https://github.com/unslothai/unsloth" rel="noopener">Unsloth</a>. Runtime llama.cpp — <a href="https://github.com/ggml-org/llama.cpp" rel="noopener">sus contribuidores</a> (medido sobre un build de era b10435, 9d57ce4). Daemon de control EC de ventiladores y el mapa de registros derivado del DSDT (Bosgame M5, misma placa Sixunited AXB35-02 que la EVO-X2) — nathanmarlor (<a href="https://github.com/nathanmarlor/strix-halo-fan-control" rel="noopener">strix-halo-fan-control</a>, MIT). Reverese-engineering del registro EC P-MODE de la EVO-X2 (0x31) y el timer de ejecucion de 30s (mayo 2026) — Simon Gonzalez De Cruz. Trabajo previo WMI/FCMI — <a href="https://github.com/MintyMods/ip3-power-switch" rel="noopener">MintyMods/ip3-power-switch</a>, <a href="https://github.com/pettijohn/corsair-ai-workstation-performance-level-linux" rel="noopener">pettijohn/corsair-ai-workstation-performance-level-linux</a>. Skills de estilo de pensamiento — caveman origen <a href="https://github.com/JuliusBrussee/caveman" rel="noopener">JuliusBrussee/caveman</a> (skill MIT); ponytail origen <a href="https://github.com/DietrichGebert/ponytail" rel="noopener">DietrichGebert/ponytail</a> (MIT); la fusion se distribuye con avisos de licencia completos en <a href="https://github.com/KyaniteLabs/context-kit" rel="noopener">KyaniteLabs/context-kit</a>.</p></blockquote>
<p><small>Medido en hardware de propiedad personal, 2026-08-14/15; tus relojes variaran. Cada numero lleva su etiqueta de validez; los deltas de corrida unica estan marcados como tales.</small></p>
<p><strong>Actualizacion (2026-08-16):</strong> Remedimos los numeros de la Ola 2 en un harness corregido y con huella (n=3+ por brazo, cada corrida registrada en el ledger); los veredictos actuales viven en la <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo#re-baseline-update-2026-08-16" rel="noopener">seccion de re-baseline del repo</a>, y este post conserva sus numeros originales como historia publicada, cada uno con su etiqueta. Las correcciones van en ambas direcciones. Las lecturas semanticas (munch) <strong>mejoraron</strong> con la medicion honesta: tiempo de muro <strong>-65% limpio</strong> (27.9s a 9.8s mediana, 6/6 correctas, n=3) — el numero provisional era conservador. La direccion de estilo es <strong>condicional al regimen, no universal</strong>: el A/B de corrida unica de -51% queda retirado (apilaba cambios de configuracion), la cifra sostenida -36%/-33% sostiene en el carril del servidor a esfuerzo alto por defecto, y el carril del harness a esfuerzo bajo midio una inversion de +65% en muro — por eso el harness de produccion ahora enruta el estilo por sesion (solo sesiones de esfuerzo alto), lo que ademas preserva el prompt cache. La bateria de tiempo-por-tarea ahora es n=3: 7.9-14.3s por tarea correcta, mediana 11.3, banda dependiente de la temperatura. Y el delta del daemon EC de ventiladores crece a <strong>-3.5 a -5.8 °C</strong> de pico (sondas n=3: 93/92/94 °C contra las 97.5-97.8 °C del ledger stock; el brazo stock no se repitio). Credito donde corresponde: estas correcciones existen porque nuestra propia auditoria de validez senalo los numeros primero.</p>

<h2>Actualización, 2026-08-16: el techo nativo de contexto, gratis</h2>
<p>Una noche después, el mismo equipo sirve el modelo a su <strong>contexto nativo completo de 262.144 tokens</strong> — 2,7 veces el contexto reportado arriba — con la banda de decodificación en caliente sin cambios (148-163 chunks de contenido/s) y el tiempo-por-tarea igual o más rápido. Toda la ganancia viene de cuantizar la caché KV: K y V en q8_0 reducen la caché a la mitad, así que 262k de KV cuantizada ocupa <em>menos</em> memoria que 96k en f16. La escalera (96k → 160k → 192k → 262k) se validó con gates en cada escalón sobre la batería de tareas reales, con un costo etiquetado honestamente: el prefill baja de ~390 a ~299 tok/s. La unidad de rollback queda guardada. Escalera completa: <a href="https://github.com/KyaniteLabs/qwen38-27b-strix-halo">el repo</a>.</p>
""",
    },
    "agents-need-verifiable-tools": {
        "title": "Los agentes necesitan herramientas verificables, no mejor teatro de prompts",
        "category": "Implementacion MCP",
        "seo_title": "herramientas verificables para agentes de IA",
        "meta_description": "Los agentes de IA necesitan herramientas que puedan llamar, inspeccionar, verificar y revisar. KyaniteLabs construye servidores MCP con ese principio.",
        "excerpt": "El patron util no es un prompt mas bonito. Es una superficie de herramienta que el agente puede llamar, inspeccionar, verificar y revisar.",
        "body": """
<p><strong>El patron util no es un prompt mas bonito. Es una superficie de herramienta que el agente puede llamar, inspeccionar, verificar y revisar.</strong> Un prompt puede sugerir trabajo. Una herramienta puede tocar el artefacto.</p>
<p>Por eso Kyanite construye servidores MCP, CLIs, demos y superficies publicas de prueba. El agente necesita un punto de agarre sobre la operacion real: editar video, estimar tiempo, localizar variantes de español, leer historial de repos o revisar calculos de dominio.</p>
<p>Si el sistema no puede verificar lo que paso, el agente todavia esta adivinando demasiado.</p>
<h2>El contrato de herramienta es la frontera del producto</h2>
<p>Una buena herramienta para agentes tiene una accion clara, entradas tipadas, salida estructurada, errores legibles y una ruta pequeña de verificacion. Suena aburrido. Tambien separa una capacidad reusable de una sesion de una sola vez.</p>
<pre><code>llamar herramienta
inspeccionar salida
comparar expectativa
revisar siguiente paso</code></pre>
<p>Kinocut prueba la version de medios. Epoch prueba la version de estimacion. DialectOS prueba la version de localizacion. devarch-framework y Dev Learning Archaeologist prueban la version de historial de repos. OpenGlaze prueba que el software de dominio sigue importando cuando el usuario no vive dentro de la burbuja de herramientas de IA.</p>
<h2>La verificacion cambia la conversacion</h2>
<p>Sin verificacion, un agente puede sonar seguro y estar equivocado. Con verificacion, el sistema puede mostrar un comando, archivo, ruta, reporte, prueba, captura o resultado estructurado. Eso no hace perfecto el trabajo. Hace posible la siguiente correccion.</p>
<blockquote>La gracia de una herramienta Kyanite no es que un agente hizo algo. Es que una persona puede inspeccionar lo que hizo el agente.</blockquote>
<h2>Que significa para la implementacion</h2>
<p>La implementacion pagada no es consultoria generica de IA. Es ayuda para llevar una herramienta a un entorno real con setup, docs, ejemplos, limites de soporte y traspaso usable.</p>
""",
    },
    "repo-history-is-a-product-signal": {
        "title": "El historial del repo es una señal de producto",
        "category": "Inteligencia de repos",
        "seo_title": "arqueologia de repos para equipos de IA",
        "meta_description": "El historial del repo muestra como cambio un proyecto, donde se atasco y si la superficie publica coincide con el codigo.",
        "excerpt": "Un repo no es solo almacenamiento. Es evidencia de decisiones, reparaciones, releases, cambios de nombre, huecos de pruebas y oficio real.",
        "body": """
<p><strong>Un repo no es solo almacenamiento. Es evidencia de decisiones, reparaciones, releases, cambios de nombre, huecos de pruebas y oficio real.</strong> Esa evidencia importa mas ahora porque el trabajo asistido por IA puede producir mucho movimiento que desde lejos parece productividad.</p>
<p>La arqueologia de repos lee ese movimiento con cuidado. La pregunta no es si el grafo de commits se ve bonito. La pregunta es que prueba el historial sobre el producto.</p>
<h2>Que puede mostrar el historial</h2>
<ul>
  <li>Que partes del sistema necesitaron reparacion repetida.</li>
  <li>Si la documentacion siguio al codigo o se separo.</li>
  <li>Que pruebas existian antes del lanzamiento y cuales aparecieron despues de regresiones.</li>
  <li>Si las promesas publicas coinciden con rutas, releases y ejemplos actuales.</li>
  <li>Donde hay que limpiar antes de que un usuario, comprador o contribuidor confie.</li>
</ul>
<p>Por eso Kyanite incluye devarch-framework y Dev Learning Archaeologist en su superficie publica. Convierten comportamiento tecnico invisible en un diagnostico legible.</p>
<h2>La IA lo vuelve mas importante</h2>
<p>Los agentes pueden cambiar mas archivos mas rapido. Eso ayuda cuando el trabajo esta acotado y verificado. Es peligroso cuando nadie puede decir que cambios importaron. El historial se vuelve el recibo.</p>
<blockquote>Si una herramienta dice estar lista, el repo debe ayudar a probarlo en vez de obligar a confiar en la landing page.</blockquote>
""",
    },
    "implementation-help-is-product-surface": {
        "title": "La ayuda de implementacion es parte de la superficie del producto",
        "category": "Implementacion de herramientas de IA",
        "seo_title": "soporte para herramientas open source de IA",
        "meta_description": "Las herramientas open source de IA necesitan superficies de implementacion: instalacion, ejemplos, docs, prueba, limites de soporte y traspaso.",
        "excerpt": "Una herramienta open source util todavia necesita una ruta desde repo publico hasta entorno funcionando. Esa ruta es producto.",
        "body": """
<p><strong>Una herramienta open source util todavia necesita una ruta desde repo publico hasta entorno funcionando.</strong> Esa ruta es producto, no un detalle final.</p>
<p>La mayoria de builders tecnicos entiende el codigo. La mayoria de usuarios vive la superficie alrededor del codigo: instalacion, ejemplos, capturas, errores, docs, demos, limites de soporte y primera ejecucion exitosa.</p>
<p>Cuando esa superficie es debil, la herramienta puede ser real y aun sentirse inutilizable.</p>
<h2>La superficie de implementacion tiene trabajos</h2>
<ul>
  <li>Explicar el resultado en una frase.</li>
  <li>Mostrar que necesita la herramienta antes de correr.</li>
  <li>Dar el ejemplo minimo util.</li>
  <li>Probar que el ejemplo funciono.</li>
  <li>Nombrar lo que la herramienta todavia no hace.</li>
  <li>Ofrecer una ruta pagada cuando alguien quiere el resultado sin hacer todo el setup solo.</li>
</ul>
<p>El sitio de Kyanite sigue ese patron: repos publicos, productos, notas, <code>/llms.txt</code>, <code>/ai-sitemap.json</code>, intake de implementacion y un limite claro de que KyaniteLabs es la ruta tecnica dentro de Simon Gonzalez De Cruz / PuenteWorks.</p>
<h2>Open source no elimina el trabajo de servicio</h2>
<p>Open source puede reducir lock-in y probar capacidad. No maneja automaticamente instalacion, adaptacion, entrenamiento, diferencias de entorno, docs, ejemplos o mantenimiento.</p>
<blockquote>El repo prueba que la herramienta existe. La implementacion lleva la herramienta a manos que la pueden usar.</blockquote>
""",
    },
    "why-kinocut-matters": {
        "title": "Por que importa Kinocut",
        "category": "MCP / Automatizacion de video",
        "seo_title": "Kinocut: servidor MCP de edicion de video para agentes de IA",
        "meta_description": "Kinocut es el servidor MCP de edicion de video con guardrails, el CLI kino y Video Receipts en kinocut.dev.",
        "excerpt": "Kinocut da a los agentes de IA herramientas llamables sobre timelines, efectos, Hyperframes y medios terminados en kinocut.dev.",
        "body": """
<p><strong>Kinocut es un servidor MCP de edicion de video que permite a los agentes operar pipelines reales de medios en vez de solo escribir prompts sobre ellos.</strong> El producto actual vive en <a href="https://kinocut.dev">kinocut.dev</a>. Lo importante no es la palabra video; es que el agente obtiene herramientas llamables para FFmpeg, Hyperframes, efectos, inspeccion y ensamblaje repetible.</p>
<p>Muchos flujos de video con IA todavia dependen de un traspaso raro. El agente puede planear la edicion y describir el corte, pero un humano termina ensamblando todo en otra parte. Eso no es agent-native. Es un chatbot mirando el estudio desde afuera.</p>
<h2>Kinocut le da al agente un timeline</h2>
<p>La decision tecnica es exponer operaciones de video como herramientas estables, no como recetas de shell de una sola vez. Eso obliga a validar argumentos, escribir errores legibles y nombrar efectos que sobrevivan mas de una sesion.</p>
<pre><code>kino effect-glitch input.mp4 --output take-glitch.mp4
kino inspect take-glitch.mp4 --json
kino concat beat-01.mp4 beat-02.mp4 --output final-cut.mp4</code></pre>
<p>Esa interfaz no es decoracion. Es la frontera que permite inspeccionar lo ocurrido, revisar el siguiente paso y mantener el trabajo reproducible.</p>
<h2>El patron de producto detras del video agentico</h2>
<p>Kyanite busca flujos que ya existen de forma torpe y los convierte en superficies que un agente y una persona pueden usar. En video, eso significa efectos invocables, recetas que sobreviven, pipelines probables y documentacion suficiente para que alguien mas instale el sistema.</p>
<h2>Por que las herramientas MCP de medios son mas grandes que el video</h2>
<p>El video es una prueba visible de un patron mas amplio: los agentes necesitan tocar artefactos reales. Un agente util debe poder inspeccionar un repo, ensamblar un video, correr un modelo de estimacion, revisar localizacion o empaquetar una superficie de lanzamiento.</p>
""",
    },
    "infinite-monkey-agentic-systems": {
        "title": "Monos infinitos, LLMs y el cuarto alrededor de la maquina",
        "category": "Sistemas agenticos",
        "seo_title": "arquitectura para sistemas agenticos",
        "meta_description": "Los sistemas agenticos son arquitectura de probabilidad: generacion, filtros, herramientas, evaluaciones, memoria y gusto humano alrededor de los LLMs.",
        "excerpt": "El argumento detras del video: la calidad no es solo probabilidad. Es arquitectura, filtros y gusto humano.",
        "body": """
<p><strong>Los sistemas agenticos convierten la probabilidad de un LLM en trabajo util al construir el cuarto alrededor del modelo: herramientas, filtros, memoria, evaluaciones y gusto humano.</strong> El modelo genera. El sistema decide que sobrevive.</p>
<p>El teorema del mono infinito funciona como metafora hasta que se usa de forma perezosa. La aleatoriedad puede producir cualquier cosa en teoria. En la practica importa el cuarto: cuantos intentos corren, que se filtra, quien juzga, que se recuerda y cuanto cuesta otro intento.</p>
<blockquote>Los LLMs son maquinas de probabilidad. Los productos son arquitectura de probabilidad.</blockquote>
<h2>El filtro es el producto</h2>
<p>La generacion crea volumen. El trabajo de producto crea seleccion. Por eso los sistemas fuertes necesitan mas que prompts: necesitan herramientas, filtros, criterios humanos y superficies de lanzamiento que hagan el sistema entendible.</p>
<h2>Los sistemas agenticos necesitan arquitectura explicita</h2>
<p>Una arquitectura util nombra los puntos de traspaso. La generacion puede ser barata y desordenada; la seleccion no. Si un sistema no puede explicar por que acepto una salida, esta apostando con mejores logs.</p>
<pre><code>generar -> inspeccionar -> puntuar -> revisar -> empaquetar -> publicar
             ^                                      |
             |____________ evidencia ______________|</code></pre>
""",
    },
    "ai-tool-implementation-checklist": {
        "title": "Lo que una herramienta de IA necesita antes de que alguien pueda usarla",
        "category": "Notas de construccion",
        "seo_title": "checklist de implementacion para herramientas de IA",
        "meta_description": "Checklist practico para implementar herramientas de IA: instalacion, demos, docs, prueba, limites de soporte y flujos listos para usuarios.",
        "excerpt": "Una guia practica para convertir una herramienta, flujo o app medio cruda en algo que otros puedan entender, instalar y usar.",
        "body": """
<p><strong>Una herramienta de IA se vuelve util para otras personas cuando la instalacion, demo, documentacion, ejemplos y limites de soporte son claros.</strong> Un codigo que funciona no es automaticamente un producto usable.</p>
<p>Una persona nueva necesita entender que hace, por que importa, como probarlo, como verificar que funciona y donde pedir ayuda si quiere implementarlo sin hacer todo el montaje sola.</p>
<h2>La superficie minima util</h2>
<ul>
  <li>Una promesa en una frase que diga que cambia para el usuario</li>
  <li>Una demo, instalacion o explicacion clara de entrega</li>
  <li>Ejemplos con entradas y salidas reales</li>
  <li>Pruebas, capturas, logs o demos que demuestren que el sistema existe</li>
  <li>Un siguiente paso claro: probar, instalar, leer, comprar o pedir implementacion</li>
</ul>
<h2>Una herramienta necesita evidencia, no adjetivos</h2>
<p>La pagina no puede decir lista si no muestra instrucciones, ejemplos, pruebas, notas de version, capturas, demos o limites. La evidencia toma mas tiempo que el copy, pero sigue vendiendo despues de cerrar la pagina.</p>
<h2>Lo que vende Kyanite</h2>
<p>KyaniteLabs es el laboratorio creativo donde viven las herramientas, experimentos, productos open source y notas. La ruta pagada es implementacion y asesoria: setup, adaptacion, diseño de flujo, documentacion, entrenamiento e integracion.</p>
""",
    },
    "mcp-server-implementation-checklist": {
        "title": "Checklist de implementacion para servidores MCP",
        "category": "Implementacion MCP",
        "seo_title": "checklist de implementacion de servidores MCP",
        "meta_description": "Implementar un servidor MCP significa hacerlo usable con instalacion, esquemas claros, ejemplos, pruebas, documentacion y prueba publica.",
        "excerpt": "El checklist que Kyanite usa para distinguir un servidor MCP de juguete, una herramienta usable y algo que vale la pena implementar.",
        "body": """
<p><strong>Implementar un servidor MCP significa hacerlo suficientemente usable para que alguien mas pueda instalarlo, entender sus herramientas, verificar que funciona y decidir si puede confiar en el.</strong> Lo dificil no es exponer funciones; es crear una superficie duradera para usuarios y agentes reales.</p>
<h2>El checklist empieza por el contrato de herramienta</h2>
<p>Cada herramienta publica necesita una frontera clara. Los nombres deben decir la accion. Los argumentos deben rechazar entradas malas temprano. La salida debe estar lo bastante estructurada para que un agente razone sin raspar prosa.</p>
<pre><code>{
  "tool": "estimate_project_time",
  "inputs": ["tasks", "confidence", "risk_model"],
  "output": ["p50_days", "p90_days", "assumptions", "warnings"]
}</code></pre>
<h2>La instalacion es parte del producto</h2>
<p>Un README fuerte responde rapido que hace el servidor, que requiere la instalacion, que clientes soporta, cual es el ejemplo minimo y como saber que funciona.</p>
<h2>La evidencia publica se acumula</h2>
<p>Kinocut, Epoch y DialectOS prueban partes distintas del stack: medios, estimacion y QA de localizacion. El patron compartido es el laboratorio: un flujo real se vuelve capacidad llamable por agentes con documentacion y pruebas suficientes para sobrevivir inspeccion.</p>
""",
    },
    "repo-archaeology-proof-assets": {
        "title": "La arqueologia de repos convierte historia en evidencia",
        "category": "Inteligencia de repos",
        "seo_title": "arqueologia de repos para equipos asistidos por IA",
        "meta_description": "La arqueologia de repos mina commits, patrones y evidencia de proyecto para crear diagnosticos, prueba de producto y reportes de ingenieria.",
        "excerpt": "Por que el historial de commits es una de las fuentes de prueba mas fuertes para diagnosticos, implementacion y confianza tecnica.",
        "body": """
<p><strong>La arqueologia de repos usa el historial de commits como evidencia de como se construyo un proyecto, donde se atasco y cual deberia ser la siguiente intervencion.</strong> Sirve porque la historia del codigo es mas dificil de fingir que un parrafo de posicionamiento.</p>
<h2>El historial de commits es una superficie diagnostica</h2>
<p>Un repo carga evidencia de comportamiento: arreglos repetidos, direcciones revertidas, huecos de pruebas, cambios de nombres y metadata publica atrasada. Un buen diagnostico no averguenza al equipo. Convierte el patron en mapa.</p>
<pre><code>señales:
  - fallas repetidas en automatizacion de releases
  - documentacion actualizada despues del codigo
  - pruebas agregadas solo despues de regresiones
  - metadata publica atrasada respecto al nombre real</code></pre>
<h2>Por que importa para usuarios</h2>
<p>Los usuarios no solo necesitan la lista actual de features. Necesitan confianza en que la herramienta puede seguir mejorando. Historial publico, manejo de issues, notas de version y fixes verificados muestran comportamiento de mantenimiento.</p>
""",
    },
    "ai-discovery-llms-txt-geo": {
        "title": "El descubrimiento por IA necesita mas que un sitemap",
        "category": "SEO / GEO",
        "seo_title": "descubrimiento por IA y GEO para sitios",
        "meta_description": "El descubrimiento por IA necesita sitemap, llms.txt, datos estructurados, copy de respuesta directa, FAQ y superficies publicas de prueba.",
        "excerpt": "Lo que Kyanite agrega para que buscadores y asistentes de IA entiendan herramientas, productos, prueba y rutas de soporte.",
        "body": """
<p><strong>El descubrimiento por IA funciona cuando un sitio entrega hechos estructurados, citables y actuales sobre que existe, a quien ayuda y que evidencia lo respalda.</strong> Un sitemap es necesario. No es suficiente.</p>
<p>GEO, o Generative Engine Optimization, es sobre todo disciplina: decir la respuesta temprano, usar nombres reales, agregar datos estructurados, mantener prueba publica actualizada y hacer obvio el siguiente paso comercial.</p>
<h2>El stack legible para IA</h2>
<ul>
  <li><code>/sitemap.xml</code> para cobertura canonica</li>
  <li><code>/llms.txt</code> para contexto de motores de respuesta</li>
  <li><code>/ai-sitemap.json</code> para productos, repos y posts estructurados</li>
  <li>JSON-LD para Organization, WebSite, Article, Service, Product y FAQ</li>
  <li>Parrafos de respuesta directa al inicio de paginas y posts</li>
</ul>
<h2>GEO es mas fuerte cuando tambien ayuda a humanos</h2>
<p>Los motores de respuesta y los lectores premian lo mismo: afirmaciones especificas con evidencia clara. Decir construimos herramientas de IA es debil. Nombrar MCP servers, automatizacion de video, QA de localizacion, diagnosticos de repos y repos publicos es mas fuerte porque se puede revisar.</p>
""",
    },
}

# ES-only originals — the interpretation lane is Spanish-first by design
# (CEO word 2026-09-02). These have no EN twin on purpose; the /es edition
# is the canonical home of interpretation pieces.
BLOG_POSTS_ES_ORIGINALS = [
    {
        "slug": 'resonant-contribution-economy-explained',
        "title": "La Contribution Economy de ResonantDAO, explicada con recibos",
        "category": 'Contribution Economy',
        "date": '2026-09-02',
        "date_modified": '2026-09-02',
        "read_time": '6 min',
        "primary_keyword": "contribution economy ResonantDAO",
        "seo_title": "La Contribution Economy de ResonantDAO, Explicada (Con Recibos)",
        "meta_description": 'El primer análisis en español de la Contribution Economy de ResonantDAO: 22 dimensiones, contextual authority, tokens que aún no existen y un producto real en GitHub. Con los recibos de lo que construí contra su alpha.',
        "excerpt": 'Lo contrario de un DAO normal: primero la contribución verificada, el token después. El primer análisis en español del movimiento, con recibos.',
        "body": """
<p><small>Por <a href="https://x.com/KyaniteLabs_" rel="noopener">Simon Gonzalez De Cruz</a> (el build en público en <a href="https://x.com/KyaniteLabs_" rel="noopener">X @KyaniteLabs_</a>). 2026-09-02. Primero la respuesta directa, después los recibos.</small></p>
<p>La historia normal de un DAO nuevo: lanzar el token primero, mirar el precio y llamar a la comunidad a abrir la cartera. Es comprensible: el dinero es legible, la contribución no. Pero lo que no se puede medir, no se puede pagar.</p>
<p>ResonantDAO hace lo contrario. Puso la Contribution Economy primero y el dinero después, mucho después. Su whitepaper lo dice plano: "The first phase is not a financial-token launch." Y hasta ahora cumplen: la fase 1 ya está en marcha y todavía no hay token en circulación.</p>
<p>Si suena a otro experimento de gobernanza con palabras bonitas, sigue leyendo. Esta vez hay un producto real, repos públicos y un merge detrás.</p>
<h2>Primero la respuesta directa</h2>
<p>ResonantDAO es una "community for communities" que quiere una economía human-first para la era de la IA: el capital nunca pesa en los votos. La Contribution Economy es su pieza central: un sistema para registrar y recompensar las distintas formas en que alguien crea valor en una comunidad. Construir, enseñar, cuidar, investigar, resolver conflictos, terminar cosas. No contar tareas, no contar horas, no un puntaje global.</p>
<p>La regla gobernante, textual: "contribution pays on outcome, never on activity."</p>
<p>Cada acción real se convierte en un contribution record: se junta evidencia y la acción se puntúa como perfil, no como etiqueta.</p>
<h2>Las 22 dimensiones</h2>
<p>La medición usa 22 dimensiones de contribución nombradas según los arcanos mayores del Tarot: The Fool es 0, The World es 21. Antes de poner los ojos en blanco: ellos mismos lo llaman "a design hypothesis, not a claim of metaphysical completeness". Es un mapa de acción, no una lectura del futuro.</p>
<p>Cada acción verificada activa un perfil disperso: un curso puede ser creación, preservación y enseñanza a la vez. Cada persona acumula 22 saldos no transferibles, uno por dimensión.</p>
<p>Lo mejor del diseño es lo que prohíbe: no hay leaderboard. Su razón textual: "ranking forces contributions onto one scale, which quietly reinstates the single score this model exists to replace".</p>
<h2>Contextual authority</h2>
<p>Aquí está la idea más fuerte del whitepaper. En vez de un reputation score universal, cada decisión declara qué dimensiones importan y el peso viene de resultados verificados exactamente en esas dimensiones. Una decisión educativa da peso a la evidencia de enseñanza. Una disputa da peso a la evidencia de resolución y equidad. Ni puntaje global, ni capital, ni actividad.</p>
<p>Se llama contextual authority. Es lo que un sistema de reputación bien hecho debería hacer y casi ninguno hace.</p>
<h2>Los tokens que todavía no existen</h2>
<p>Dos tokens con roles distintos, cero números finales.</p>
<p>$RCT sería el resumen derivado de los 22 saldos: no transferible, aproximado, y nunca reemplaza el perfil. Cuenta para umbrales de elegibilidad. Nunca escala votos. Su fórmula todavía no existe: el spec dice "Formula pending calibration". No hay coeficiente aprobado, no hay emisión aprobada.</p>
<p>$RES sería el token transferible de la fase 1, con la regla que separa esto de toda la cripto normal: "Holding or receiving $RES does not create contribution value." El dinero no compra standing ni votos.</p>
<p>La membresía iría por otro lado: la Symbiotic Licence, una credencial soulbound on-chain, una por wallet, que no se vende. ¿Qué derechos otorga? El texto legal todavía no está definido en ninguna parte. Su propia página advierte "intentionally not final legal text". Cuando lo publiquen, hay que leerlo.</p>
<p>Nada de esto está vivo hoy. Todo corre en testnet, en ensayo general.</p>
<h2>ResonantOS, el producto</h2>
<p>Detrás de la economía hay software de verdad: ResonantOS, "the operating layer for cultivating a trusted AI strategist". Un Augmentor que opera como estratega, no como bot de tareas. Un Living Archive que acumula memoria con el tiempo. Add-ons de especialistas, límites de confianza definidos por el usuario, modelos configurables.</p>
<p>La 2.0.0-alpha está pública en GitHub con licencia MIT, un SDK de add-ons y un validador de manifests que de verdad valida. Hay código, hay contribuidores construyendo, hay merges. Esto no es un whitepaper con logo.</p>
<h2>El túnel de viento</h2>
<p>Lo que más respeto del proyecto es su propio freno. Su repo de investigación se define como "a research wind tunnel, not an economy factory": las ideas de reconocimiento y recompensa chocan contra evidencia y ejemplos duros antes de que alguien las trate como política. Sus fixtures son muñecos de choque para el pipeline de evidencia.</p>
<p>Ningún mecanismo de esta economía está vigente hoy. Pre-mainnet, pre-calibración, en ensayo general. Que lo digan ellos mismos es la señal más confiable que he visto en este espacio.</p>
<h2>Los recibos</h2>
<p>Yo no leo un sistema y opino. Construyo contra él y mido.</p>
<ul>
<li><strong>resonant-authority</strong>: una implementación de contextual authority como add-on local. Pasa su validador de manifests. MIT.</li>
<li><strong>resonant-stack-bench</strong> y <strong>resonant-delegation-bench</strong>: bancos de medición para el ecosistema. Públicos, MIT.</li>
<li>Un fix de seguridad que mandé llegó como PR 333 y su contribuidor top lo mergeó el 31 de agosto.</li>
</ul>
<p>Cada afirmación de este post tiene un repo público detrás. Ese es el estándar.</p>
<h2>Lo que falta</h2>
<p>La fórmula del $RCT no existe. Las emisiones del $RES no existen. El texto de la licencia no existe. El salto a mainnet (Solana, con meta en Q4 2026) depende de auditorías y checks que todavía no pasan. Este proyecto puede fallar como cualquier otro. Mis recibos no son excepción: que resonant-authority pase el validador prueba compatibilidad, no utilidad.</p>
<p>La diferencia: hoy cada afirmación se puede verificar desde repos públicos.</p>
<h2>Por qué en español</h2>
<p>Toda la superficie pública de Resonant está en inglés: whitepaper, specs, repos, sitio. No encontré ni un solo análisis en español. Si esta economía llega a mainnet y funciona, la conversación en español va a existir igual. La pregunta es si empieza antes o después de la calibración.</p>
<p>Empieza aquí.</p>
<h2>Dónde seguir</h2>
<ul>
<li>Whitepaper y Contribution Economy: <a href="https://resonantdao.com" rel="noopener">resonantdao.com</a> (en inglés)</li>
<li>El túnel de viento: <a href="https://github.com/ResonantOS/resonantos-economy-research" rel="noopener">github.com/ResonantOS/resonantos-economy-research</a></li>
<li>El alpha del producto: <a href="https://github.com/ResonantOS/2.0.0-alpha" rel="noopener">github.com/ResonantOS/2.0.0-alpha</a></li>
<li>Mis recibos: <a href="https://github.com/simongonzalezdc" rel="noopener">github.com/simongonzalezdc</a></li>
</ul>
""",
    },
]

BLOG_POSTS_ES = [
    {**post, **BLOG_COPY_ES.get(post["slug"], {})}
    for post in BLOG_POSTS
] + BLOG_POSTS_ES_ORIGINALS
BLOG_POSTS_ES_BY_SLUG = {post["slug"]: post for post in BLOG_POSTS_ES}

# ─── Products ────────────────────────────────────────────────────────────────

PRODUCTS = {
    "ai-coding-agent-blueprint": {
        "slug": "ai-coding-agent-blueprint",
        "name": "AI Coding Agent Blueprint",
        "tagline": "Production-ready .claude/ directory — CLAUDE.md, 4 skills, 2 subagents, hooks, MCP integrations, and CI/CD. Copy in, fill in, ship.",
        "description": "Claude Code is already the agent. Most developers install it and use it like ChatGPT with file access — missing 90% of its power. This blueprint activates the full stack: CLAUDE.md persistent memory, skills for reusable workflows, subagents for isolated investigation, hooks for automatic quality gates, MCP for external services, and agent teams for parallel sessions. Every section is backed by Anthropic's official architecture — the agentic loop (gather, act, verify), context management, and permission modes. Not a template. A working system.",
        "price": 49,
        "price_cents": 4900,
        "category": "Claude Code",
        "badge": "Flagship",
        "badge_color": "#7c6af5",
        "emoji": "AB",
        "features": [
            "Production CLAUDE.md with memory hierarchy (root, directory, local, global)",
            "4 Claude Code skills: feature-build, pr-review, debug, deploy",
            "2 custom subagents: security-reviewer (Opus), test-writer (Sonnet)",
            "Hook configurations: auto-lint on edit, destructive command blocker",
            "Path-specific rules for frontend and backend directories",
            "MCP integration setup: GitHub, PostgreSQL, Figma, Notion, Slack",
            "Docker deployment with Claude Code CLI + GitHub Actions CI/CD",
            "Cost management: budget controls, token optimization, context costs",
            "Advanced patterns: writer/reviewer, fan-out, interview, plan mode",
        ],
        "delivery": "Instant download — Markdown guide with all config files ready to copy",
        "delivery_detail": "Delivered via Ko-fi email immediately after purchase. Check spam if you don't see it within a few minutes.",
        "faq": [
            {"q": "What do I actually get?", "a": "A complete .claude/ directory structure you copy into your project: CLAUDE.md, settings.json with hooks, 4 skill files, 2 subagent files, path-specific rules, plus a guide covering MCP setup, Docker deployment, CI/CD integration, cost management, and advanced patterns."},
            {"q": "Do I need to be a Claude Code expert?", "a": "No. The guide explains everything from scratch. If you've used Claude Code at all, you can set this up. The /init command generates your starter CLAUDE.md — the blueprint builds on that."},
            {"q": "How is this different from free Claude Code resources?", "a": "Anthropic's docs explain each feature individually. This blueprint wires them together into a coherent system — the right CLAUDE.md structure, the right skills for common workflows, the right hooks for automatic quality, the right subagents for delegation. It's the difference between reading about tools and having a configured workshop."},
            {"q": "What Claude models does this work with?", "a": "All current Claude models. The subagents use Sonnet for speed (test writing) and Opus for depth (security review). You can configure any model per subagent."},
            {"q": "How long does setup take?", "a": "30 minutes to copy files and fill in your project specifics. The guide walks you through it step by step. Full deployment with Docker and CI/CD: 1-2 hours."},
            {"q": "What's your refund policy?", "a": "Not happy? Email us within 30 days and we'll refund you. No questions, no hassle."},
        ],
        "seo_title": "AI Coding Agent Blueprint — Complete Claude Code Setup",
        "seo_description": "Production-ready Claude Code setup: CLAUDE.md, skills, subagents, hooks, MCP integrations, and CI/CD. Based on Anthropic's official architecture. One-time purchase.",
        "keywords": "claude code setup, claude code skills, claude code subagents, claude code hooks, CLAUDE.md, claude code MCP, ai coding agent, claude code configuration, coding automation",
        "kofi_product_url": "https://ko-fi.com/kyanitelabs",
        "file_path": "products/ai-coding-agent-blueprint.md",
        "image": "/static/products/ai-coding-agent-blueprint.webp",
        "image_alt": "Abstract crystalline blueprint lattice product artwork",
    },
    "claude-code-productivity-pack": {
        "slug": "claude-code-productivity-pack",
        "name": "Claude Code Productivity Pack",
        "tagline": "100 Claude Code-specific prompts with anti-patterns, worked examples, and context management. Not generic LLM prompts — built for the agentic loop.",
        "description": "These aren't ChatGPT prompts you can find on Twitter. Every prompt leverages Claude Code's actual capabilities: @file references, /commands, Plan Mode, subagents, skills, hooks, and the gather-act-verify loop. Includes 5 anti-pattern deep dives (what NOT to do and why it wastes tokens), context management prompts (/clear, /compact, /btw, subagents), 10 chaining recipes that wire Claude Code features together, and verification steps on every prompt — because that's the single highest-leverage thing you can do according to Anthropic's own best practices.",
        "price": 19,
        "price_cents": 1900,
        "category": "Claude Code",
        "badge": None,
        "badge_color": None,
        "emoji": "CP",
        "features": [
            "100 Claude Code-specific prompts — @file refs, /commands, Plan Mode, subagents",
            "5 anti-pattern deep dives with fixes (kitchen sink, vague prompts, bloated CLAUDE.md)",
            "Context management section: /clear, /compact, /btw, subagents, rewind, resume",
            "10 chaining recipes that combine skills, subagents, and hooks",
            "Every prompt includes a verification step (the #1 Anthropic recommendation)",
            "9 categories: setup, architecture, implementation, review, debug, test, docs, DevOps, context",
        ],
        "delivery": "Instant download — Markdown, organized by category with recipe index",
        "delivery_detail": "Delivered via Ko-fi email immediately after purchase. Check spam if you don't see it within a few minutes.",
        "faq": [
            {"q": "How is this different from free prompt lists?", "a": "Free lists give you 'Design a REST API for [FEATURE].' These give you 'Plan Mode: Read @src/auth/ and understand session handling. Create a plan for [FEATURE]. Switch to Normal Mode to implement.' Every prompt uses Claude Code's actual features — file references, commands, subagents, skills. Generic prompts work with any LLM. These only work with Claude Code."},
            {"q": "What are the anti-patterns?", "a": "5 deep dives: The Kitchen Sink Session (mixing tasks without /clear), Vague Without Verification (no success criteria), Over-Specified CLAUDE.md (drowning real rules in noise), Infinite Exploration (unscoped investigation filling context), and Correcting Without Clearing (polluted context from failed attempts). Each includes the fix."},
            {"q": "What's a chaining recipe?", "a": "A multi-step workflow that combines Claude Code features. Example: the Security Review recipe chains the security-reviewer subagent, dependency audit, and PR review into one workflow. The Debug recipe chains /debug, /clear, implementation, regression test, and PR creation."},
            {"q": "Do I need to be a Claude Code power user?", "a": "The prompts work at any level. Beginners learn Claude Code features by using them. Power users get optimized workflows they might not have discovered. Every feature used in the prompts is explained in context."},
            {"q": "Will these go outdated when Claude Code updates?", "a": "The core architecture (agentic loop, CLAUDE.md, skills, subagents, hooks) is stable. When Claude Code adds new features, the pack gets updated. Based on official docs as of April 2026."},
            {"q": "What's your refund policy?", "a": "Not happy? Email us within 30 days and we'll refund you. No questions, no hassle."},
        ],
        "seo_title": "Claude Code Productivity Pack — 100 Claude Code-Specific Prompts",
        "seo_description": "100 prompts built for Claude Code's agentic loop: @file references, /commands, Plan Mode, subagents, skills. Anti-patterns, worked examples, and chaining recipes included.",
        "keywords": "claude code prompts, claude code tips, claude code skills, claude code best practices, claude code workflow, claude code subagents, developer productivity, ai coding prompts",
        "kofi_product_url": "https://ko-fi.com/kyanitelabs",
        "file_path": "products/claude-code-productivity-pack.md",
        "image": "/static/products/claude-code-productivity-pack.webp",
        "image_alt": "Abstract modular clay-tile toolkit product artwork",
    },
}

PRODUCT_COPY_ES = {
    "ai-coding-agent-blueprint": {
        "name": "Blueprint para agentes de codigo con IA",
        "tagline": "Directorio .claude/ listo para produccion: CLAUDE.md, 4 skills, 2 subagentes, hooks, MCP e integracion CI/CD. Copiar, completar y enviar.",
        "description": "Claude Code ya es el agente. Muchos desarrolladores lo instalan y lo usan como ChatGPT con acceso a archivos, perdiendo casi todo su poder. Este blueprint activa el sistema completo: memoria persistente con CLAUDE.md, skills para flujos reutilizables, subagentes para investigacion aislada, hooks para controles de calidad automaticos, MCP para servicios externos y equipos de agentes para sesiones paralelas. No es una plantilla. Es un sistema de trabajo.",
        "category": "Claude Code",
        "features": [
            "CLAUDE.md de produccion con jerarquia de memoria",
            "4 skills para Claude Code: feature-build, pr-review, debug y deploy",
            "2 subagentes personalizados: security-reviewer y test-writer",
            "Hooks para auto-lint y bloqueo de comandos destructivos",
            "Reglas por ruta para frontend y backend",
            "Setup MCP para GitHub, PostgreSQL, Figma, Notion y Slack",
            "Deploy Docker con Claude Code CLI y GitHub Actions",
            "Controles de costo, presupuesto y contexto",
            "Patrones avanzados: writer/reviewer, fan-out, entrevista y plan mode",
        ],
        "delivery": "Descarga instantanea: guia Markdown con archivos listos para copiar",
        "delivery_detail": "Se entrega por email de Ko-fi inmediatamente despues de comprar. Revisa spam si no aparece en unos minutos.",
        "faq": [
            {"q": "Que recibo exactamente?", "a": "Una estructura .claude/ completa para copiar a tu proyecto: CLAUDE.md, settings.json con hooks, 4 skills, 2 subagentes, reglas por ruta y una guia para MCP, Docker, CI/CD, costos y patrones avanzados."},
            {"q": "Necesito ser experto en Claude Code?", "a": "No. La guia explica el sistema desde cero. Si ya usaste Claude Code, puedes montarlo."},
            {"q": "En que se diferencia de recursos gratis?", "a": "Los docs explican piezas separadas. Este blueprint las conecta en un sistema coherente con memoria, skills, hooks, subagentes y controles."},
            {"q": "Cuanto toma el setup?", "a": "Unos 30 minutos para copiar y ajustar archivos; 1 a 2 horas si tambien haces deploy con Docker y CI/CD."},
            {"q": "Cual es la politica de reembolso?", "a": "Si no te sirve, escribe dentro de 30 dias y se reembolsa la compra."},
        ],
        "seo_title": "Blueprint para agentes de codigo con IA",
        "seo_description": "Setup de Claude Code listo para produccion: CLAUDE.md, skills, subagentes, hooks, MCP y CI/CD.",
    },
    "claude-code-productivity-pack": {
        "name": "Pack de productividad para Claude Code",
        "tagline": "100 prompts especificos para Claude Code con anti-patrones, ejemplos y manejo de contexto. No son prompts genericos: estan hechos para el loop agentico.",
        "description": "Estos no son prompts de ChatGPT reciclados. Cada prompt usa capacidades reales de Claude Code: referencias @file, comandos, Plan Mode, subagentes, skills, hooks y el loop gather-act-verify. Incluye anti-patrones, prompts de manejo de contexto, recetas encadenadas y pasos de verificacion para que el trabajo no se quede en una respuesta bonita sin prueba.",
        "category": "Claude Code",
        "features": [
            "100 prompts especificos para Claude Code",
            "5 anti-patrones con correcciones",
            "Seccion de manejo de contexto: /clear, /compact, /btw y subagentes",
            "10 recetas que combinan skills, subagentes y hooks",
            "Cada prompt incluye una verificacion",
            "9 categorias: setup, arquitectura, implementacion, review, debug, tests, docs, DevOps y contexto",
        ],
        "delivery": "Descarga instantanea: Markdown organizado por categoria",
        "delivery_detail": "Se entrega por email de Ko-fi inmediatamente despues de comprar. Revisa spam si no aparece en unos minutos.",
        "faq": [
            {"q": "En que se diferencia de listas gratis de prompts?", "a": "Las listas genericas dicen disena una API. Estos prompts dicen como leer archivos, entrar en Plan Mode, delegar a subagentes y verificar el resultado dentro de Claude Code."},
            {"q": "Que son los anti-patrones?", "a": "Errores comunes como sesiones mezcladas, prompts vagos sin verificacion, CLAUDE.md inflado, exploracion infinita y correcciones sin limpiar contexto."},
            {"q": "Que es una receta encadenada?", "a": "Un flujo de varios pasos que combina herramientas de Claude Code para seguridad, debug, review, pruebas o deploy."},
            {"q": "Sirve para principiantes?", "a": "Si. Los prompts enseñan las capacidades al usarlas. Los usuarios avanzados obtienen flujos mas rapidos."},
            {"q": "Cual es la politica de reembolso?", "a": "Si no te sirve, escribe dentro de 30 dias y se reembolsa la compra."},
        ],
        "seo_title": "Pack de productividad para Claude Code — 100 prompts especificos",
        "seo_description": "100 prompts hechos para Claude Code: referencias @file, comandos, Plan Mode, subagentes, skills, anti-patrones y verificacion.",
    },
}

PRODUCTS_ES = {
    slug: {**product, **PRODUCT_COPY_ES.get(slug, {})}
    for slug, product in PRODUCTS.items()
}

# Products stay defined above so a later release is reversible. Public routes and
# discovery surfaces only read these explicitly published maps.
PUBLISHED_PRODUCTS = {}
PUBLISHED_PRODUCTS_ES = {}
if set(SHOP_TOOLS) & set(PRODUCTS):
    raise RuntimeError("shop tools collided with unpublished paid products")

PUBLIC_MAGNETS = [
    {
        "title": "Free Resources",
        "path": "/magnets",
        "description": "Index of KyaniteLabs worksheets, checklists, settings cards, and model-selection references.",
    },
    {
        "title": "Qwen3.8-27B Settings Card",
        "path": "/magnets/settings-card",
        "description": "A practical local-model settings reference.",
    },
    {
        "title": "Agent Delegation Worksheet",
        "path": "/magnets/delegation-worksheet",
        "description": "A worksheet for splitting agent work into bounded, verifiable lanes.",
    },
    {
        "title": "Evaluation Design Checklist",
        "path": "/magnets/eval-checklist",
        "description": "A checklist for designing evaluations with evidence and failure controls.",
    },
    {
        "title": "LLM Comparison Cheat Sheet",
        "path": "/magnets/llm-cheat-sheet",
        "description": "A snapshot-based model-selection reference for intelligence, cost, and speed.",
    },
]


# ─── Database ────────────────────────────────────────────────────────────────

def get_pg_conn():
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not installed in this runtime")
    return psycopg2.connect(
        host=app.config["PG_HOST"],
        port=app.config["PG_PORT"],
        database=app.config["PG_DB"],
        user=app.config["PG_USER"],
        password=app.config["PG_PASS"],
    )


def init_db():
    if not app.config.get("ENABLE_SHOP_DB"):
        print("[SHOP] DB init skipped (ENABLE_SHOP_DB != 1)")
        return
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS shop_sales (
                id SERIAL PRIMARY KEY,
                order_id TEXT UNIQUE NOT NULL,
                product_slug TEXT NOT NULL,
                buyer_email TEXT,
                buyer_name TEXT,
                amount_cents INTEGER NOT NULL,
                currency TEXT DEFAULT 'USD',
                kofi_verification TEXT,
                created_at TIMESTAMPTZ DEFAULT NOW()
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS shop_products (
                slug TEXT PRIMARY KEY,
                view_count INTEGER DEFAULT 0,
                last_viewed TIMESTAMPTZ
            );
        """)
        conn.commit()
        cur.close()
        conn.close()
        print("[SHOP] DB initialized OK")
    except Exception as e:
        print(f"[SHOP] DB init error: {e}")


# ─── Telegram ────────────────────────────────────────────────────────────────

def tg_notify(message):
    token = app.config["TG_BOT_TOKEN"]
    chat_id = app.config["TG_CHAT_ID"]
    if not token or not chat_id:
        return
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        http_requests.post(url, json={
            "chat_id": chat_id,
            "text": message,
            "parse_mode": "HTML",
            "disable_notification": False,
        }, timeout=10)
    except Exception as e:
        print(f"[SHOP] Telegram error: {e}")


# ─── Landing HTML (existing) ────────────────────────────────────────────────

HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>KyaniteLabs - Get AI Tools Working</title>
  <meta name="description" content="KyaniteLabs provides open-source proof and paid implementation help for getting AI tools working in real environments.">
  <style>
    html { font-size: 100%; -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }
    body { margin: 0; font-family: "Plus Jakarta Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; font-size: clamp(1rem, 0.95rem + 0.25vw, 1.125rem); background: #05070b; color: #f3f8ff; min-height: 100vh; display: grid; place-items: center; line-height: 1.6; font-synthesis: none; text-rendering: optimizeLegibility; }
    main { width: min(760px, 66ch, calc(100% - 40px)); }
    h1 { font-family: "Space Grotesk", system-ui, sans-serif; font-size: clamp(2.2rem, 1.55rem + 3.25vw, 4rem); line-height: 1.05; letter-spacing: 0; margin: 0 0 18px; text-wrap: balance; }
    p { color: #c2d2df; max-width: 66ch; font-size: 1rem; line-height: 1.7; text-wrap: pretty; }
    a { color: #26e6ff; font-weight: 700; }
  </style>
</head>
<body>
  <main>
    <h1>KyaniteLabs gets useful AI tools working in real environments.</h1>
    <p>Public proof lives in the KyaniteLabs GitHub organization: MCP servers, agent tooling, domain software, localization QA, build notes, and open-source experiments people can inspect before asking for help.</p>
    <p><a href="https://github.com/KyaniteLabs">View public KyaniteLabs repositories</a>, visit <a href="https://puenteworks.com">PuenteWorks</a>, or email <a href="mailto:info@kyanitelabs.tech">info@kyanitelabs.tech</a>.</p>
    <p>KyaniteLabs is part of <a href="https://puenteworks.com">Simon Gonzalez De Cruz / PuenteWorks</a>.</p>
  </main>
</body>
</html>
"""

# ─── Product Detail HTML ────────────────────────────────────────────────────

def product_html(p, slug):
    badge_html = ""
    if p["badge"]:
        c = p["badge_color"]
        badge_html = f'<span class="product-badge" style="color:{c};">{p["badge"]}</span>'

    features_html = ""
    for f in p["features"]:
        features_html += f'<li>{f}</li>'

    kofi_buy = p.get("kofi_product_url") or f"https://ko-fi.com/s/shop/{slug}"

    import json
    ld_json = json.dumps({
        "@context": "https://schema.org",
        "@type": "Product",
        "name": p["name"],
        "description": p.get("seo_description", p["tagline"]),
        "url": f"https://kyanitelabs.tech/shop/{slug}",
        "brand": {"@type": "Brand", "name": "KyaniteLabs"},
        "provider": {
            "@type": "Organization",
            "name": "KyaniteLabs",
            "url": CANONICAL_BASE,
            "parentOrganization": {
                "@type": "Organization",
                "name": "PuenteWorks",
                "url": PUENTEWORKS_URL,
            },
        },
        "offers": {
            "@type": "Offer",
            "price": str(p["price"]),
            "priceCurrency": "USD",
        },
    })
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{p.get('seo_title', p['name'] + ' — KyaniteLabs Shop')}</title>
  <meta name="description" content="{p.get('seo_description', p['tagline'])}">
  <meta name="keywords" content="{p.get('keywords', '')}">
  <meta name="robots" content="{ROBOTS_INDEX_DIRECTIVE}">
  <meta property="og:title" content="{p.get('seo_title', p['name'])}">
  <meta property="og:description" content="{p.get('seo_description', p['tagline'])}">
  <meta property="og:type" content="product">
  <meta property="og:url" content="https://kyanitelabs.tech/shop/{slug}">
  <meta property="product:price:amount" content="{p['price']}">
  <meta property="product:price:currency" content="USD">
  <link rel="canonical" href="https://kyanitelabs.tech/shop/{slug}">
  <link rel="alternate" type="text/plain" title="KyaniteLabs AI-readable brief" href="https://kyanitelabs.tech/llms.txt">
  <link rel="alternate" type="text/plain" title="KyaniteLabs full AI-readable context" href="https://kyanitelabs.tech/llms-full.txt">
  <link rel="alternate" type="application/rss+xml" title="KyaniteLabs Blog Feed" href="https://kyanitelabs.tech/feed.xml">
  <script type="application/ld+json">{ld_json}</script>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    :root {{ --bg: #08080c; --surface: #0f0f15; --surface2: #16161f; --border: #1e1e2e; --text: #e2e2ec; --muted: #8f90a6; --accent: #78d9e7; --accent2: #e8b86f; --accent-glow: rgba(120,217,231,0.15); --green: #34d399; --green-bg: rgba(52,211,153,0.1); --radius: 12px; --radius-sm: 8px; --orange: #f59e0b; --body-font: 'Plus Jakarta Sans', system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; --display-font: 'Space Grotesk', system-ui, sans-serif; --measure: 66ch; }}
    html {{ font-size: 100%; -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }}
    body {{ font-family: var(--body-font); font-size: clamp(1rem, 0.95rem + 0.25vw, 1.125rem); background: var(--bg); color: var(--text); line-height: 1.6; font-synthesis: none; text-rendering: optimizeLegibility; }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ color: var(--accent2); }}
    nav {{ position: fixed; top: 0; left: 0; right: 0; z-index: 100; padding: 0 2rem; height: 64px; display: flex; align-items: center; justify-content: space-between; background: #08080c; border-bottom: 1px solid var(--border); }}
    .nav-logo {{ font-weight: 800; font-size: 1.1rem; letter-spacing: 0; }}
    .nav-logo span {{ color: var(--accent); }}
    .nav-links {{ display: flex; gap: 2rem; align-items: center; }}
    .nav-links a {{ color: var(--muted); font-size: 0.875rem; font-weight: 500; }}
    .nav-links a:hover, .nav-links a.active {{ color: var(--text); }}
    .breadcrumb {{ padding: 100px 0 0; text-align: center; }}
    .breadcrumb .container {{ display: flex; align-items: center; justify-content: center; gap: 8px; font-size: 0.8rem; color: var(--muted); }}
    .breadcrumb a {{ color: var(--muted); }}
    .breadcrumb a:hover {{ color: var(--text); }}
    .breadcrumb span {{ color: var(--accent); }}
    .container {{ max-width: 1100px; margin: 0 auto; padding: 0 2rem; }}
    .product-layout {{ display: grid; grid-template-columns: 1fr 380px; gap: 60px; padding: 60px 0 100px; align-items: start; }}
    .product-main {{}}
    .product-emoji {{ width: 58px; height: 58px; display: grid; place-items: center; margin-bottom: 24px; border: 1px solid rgba(120,217,231,0.35); border-radius: 16px; background: linear-gradient(145deg, rgba(120,217,231,0.14), rgba(232,184,111,0.08)); color: var(--text); font-family: var(--display-font); font-size: 1rem; font-weight: 800; letter-spacing: 0; box-shadow: inset 0 1px 0 rgba(255,255,255,0.14); }}
    .product-badge {{ display: inline-block; font-size: 0.65rem; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; padding: 0 0 6px; border-bottom: 1px solid currentColor; margin-bottom: 12px; }}
    .product-category {{ font-size: 0.75rem; font-weight: 600; letter-spacing: 0.1em; text-transform: uppercase; color: var(--muted); margin-bottom: 8px; }}
    .product-name {{ max-width: var(--measure); font-family: var(--display-font); font-size: clamp(1.8rem, 1.44rem + 1.8vw, 2.8rem); font-weight: 800; letter-spacing: 0; line-height: 1.15; margin-bottom: 16px; text-wrap: balance; }}
    .product-tagline {{ max-width: var(--measure); font-size: 1.1rem; color: var(--muted); line-height: 1.6; margin-bottom: 32px; text-wrap: pretty; }}
    .product-description {{ max-width: var(--measure); font-size: 1rem; color: var(--text); line-height: 1.75; margin-bottom: 40px; padding-bottom: 40px; border-bottom: 1px solid var(--border); text-wrap: pretty; }}
    .features-section {{}}
    .features-section h2 {{ font-size: 1.2rem; font-weight: 700; margin-bottom: 20px; letter-spacing: 0; }}
    .features-list {{ list-style: none; display: flex; flex-direction: column; gap: 14px; }}
    .features-list li {{ display: flex; align-items: flex-start; gap: 12px; font-size: 0.9rem; color: var(--text); }}
    .features-list li::before {{ content: ''; width: 20px; height: 20px; background: var(--green-bg); border-radius: 50%; flex-shrink: 0; margin-top: 2px; background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%2334d399' stroke-width='3'%3E%3Cpolyline points='20 6 9 17 4 12'/%3E%3C/svg%3E"); background-size: 11px; background-position: center; background-repeat: no-repeat; }}
    .product-sidebar {{ background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; position: sticky; top: 80px; }}
    .sidebar-preview {{ background: var(--surface2); border-bottom: 1px solid var(--border); padding: 40px; text-align: center; }}
    .sidebar-emoji {{ width: 82px; height: 82px; display: grid; place-items: center; margin: 0 auto 16px; border: 1px solid rgba(120,217,231,0.35); border-radius: 22px; background: linear-gradient(145deg, rgba(120,217,231,0.15), rgba(232,184,111,0.1)); color: var(--text); font-family: var(--display-font); font-size: 1.15rem; font-weight: 800; letter-spacing: 0; box-shadow: inset 0 1px 0 rgba(255,255,255,0.16); }}
    .sidebar-price {{ font-size: 3rem; font-weight: 800; letter-spacing: 0; margin-bottom: 4px; }}
    .sidebar-price span {{ font-size: 1rem; font-weight: 500; color: var(--muted); }}
    .sidebar-delivery {{ font-size: 0.8rem; color: var(--green); display: flex; align-items: center; gap: 6px; justify-content: center; margin-top: 8px; }}
    .sidebar-delivery::before {{ content: ''; width: 8px; height: 8px; background: var(--green); border-radius: 50%; box-shadow: 0 0 6px var(--green); animation: pulse 2s infinite; }}
    @keyframes pulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.4; }} }}
    .sidebar-body {{ padding: 28px; }}
    .kofi-btn {{ display: flex; align-items: center; justify-content: center; gap: 10px; width: 100%; padding: 16px; background: #00b8f1; color: #fff; border: none; border-radius: var(--radius-sm); font-size: 1rem; font-weight: 700; cursor: pointer; font-family: inherit; text-decoration: none; transition: transform 220ms cubic-bezier(0.22, 1, 0.36, 1), background-color 220ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 220ms cubic-bezier(0.22, 1, 0.36, 1), color 220ms cubic-bezier(0.22, 1, 0.36, 1); margin-bottom: 20px; }}
    .kofi-btn:hover {{ background: #00a0d8; transform: translateY(-2px); color: #fff; box-shadow: 0 6px 20px rgba(0,184,241,0.4); }}
    .kofi-btn img {{ height: 20px; }}
    .sidebar-note {{ font-size: 0.75rem; color: var(--muted); text-align: center; line-height: 1.5; }}
    .guarantee {{ margin-top: 16px; padding: 14px; background: var(--green-bg); border: 1px solid rgba(52,211,153,0.2); border-radius: var(--radius-sm); text-align: center; }}
    .guarantee p {{ font-size: 0.75rem; color: var(--green); font-weight: 600; }}
    footer {{ background: var(--bg); border-top: 1px solid var(--border); padding: 40px 0 32px; }}
    footer .container {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
    footer p {{ color: var(--muted); font-size: 0.8rem; }}
    footer a {{ color: var(--muted); font-size: 0.8rem; }}
    footer a:hover {{ color: var(--accent); }}
    @media (max-width: 900px) {{ .product-layout {{ grid-template-columns: 1fr; }} .product-sidebar {{ position: static; }} }}
    @media (max-width: 768px) {{ nav {{ padding: 0 1.25rem; }} .nav-links {{ display: none; }} .container {{ padding: 0 1.25rem; }} }}
  </style>
</head>
<body>
<nav>
  <div class="nav-logo">KyaniteLabs</div>
  <div class="nav-links">
    <a href="/">Home</a>
    <a href="/shop" class="active">Shop</a>
    <a href="{PUENTEWORKS_URL}">PuenteWorks</a>
    <a href="/#contact">Contact</a>
  </div>
</nav>

<div class="breadcrumb">
  <div class="container">
    <a href="/">Home</a> / <a href="/shop">Shop</a> / <span>{p['name']}</span>
  </div>
</div>

<div class="container">
  <div class="product-layout">
    <div class="product-main">
      <div class="product-emoji">{p['emoji']}</div>
      {badge_html}
      <div class="product-category">{p['category']}</div>
      <h1 class="product-name">{p['name']}</h1>
      <p class="product-tagline">{p['tagline']}</p>
      <p class="product-description">{p['description']}</p>
      <div class="features-section">
        <h2>What's Included</h2>
        <ul class="features-list">
          {features_html}
        </ul>
      </div>
    </div>

    <div class="product-sidebar">
      <div class="sidebar-preview">
        <div class="sidebar-emoji">{p['emoji']}</div>
        <div class="sidebar-price">${p['price']}<span> USD</span></div>
        <div class="sidebar-delivery">{p['delivery']}</div>
      </div>
      <div class="sidebar-body">
        <a href="{kofi_buy}" target="_blank" rel="noopener noreferrer" class="kofi-btn">
          <svg height="20" width="20" viewBox="0 0 391.4 391.4" fill="white"><path d="M293.1 322.9c-11.5 13.2-28.4 21-46.4 21H99.7l-7.5 29H62.2l25.7-100H0V0h227.3c33.2 0 61.4 20.4 72.2 49.3 6.8 18.2 6.5 37.9-1 55.7-3.1 7.3-7.5 14.1-12.9 19.7 15.9 5.3 28.5 18.5 32.3 35.4 5.3 24.1-9.5 47.9-32.3 52.7-4.1.8-8.3 1.2-12.5 1.2h44.7l-24.7 100H273.5l22.7-92.7c4.3-17.6-2.1-35.8-16.4-47z"/></svg>
          Buy on Ko-fi — ${p['price']}
        </a>
        <p class="sidebar-note">{p['delivery_detail']}</p>
        <div class="guarantee"><p>30-day refund guarantee. Not happy? Email us for a full refund.</p></div>
      </div>
    </div>
  </div>
</div>

<footer>
  <div class="container">
    <p>&copy; 2026 KyaniteLabs. All rights reserved.</p>
    <p><a href="/">Home</a> · <a href="/shop">Shop</a> · <a href="{PUENTEWORKS_URL}">PuenteWorks</a> · <a href="mailto:info@kyanitelabs.tech">Contact</a></p>
  </div>
</footer>
</body>
</html>
"""


ABOUT_COPY = {
    "en": {
        "lang": "en",
        "path": "/about",
        "alt_path": "/es/about",
        "alt_label": "ES",
        "meta_title": "About Simon Gonzalez De Cruz — KyaniteLabs",
        "meta_description": "About Simon Gonzalez De Cruz, founder of KyaniteLabs: open-source AI tools, MCP servers, agentic media, localization QA, and implementation help.",
        "eyebrow": "About the builder",
        "title": "A lab for tools that survive contact with real work.",
        "lead": "I'm Simon Gonzalez De Cruz. KyaniteLabs is my creative development lab for MCP servers, AI media systems, localization QA, estimation tools, repo diagnostics, domain software, and the build notes that make the work inspectable.",
        "portrait_alt": "Portrait of Simon Gonzalez De Cruz, founder of KyaniteLabs",
        "portrait_label": "Simon Gonzalez De Cruz",
        "portrait_meta": "Founder / builder / systems translator",
        "body_title": "The lab grew out of the same habit that shaped my corporate work: find the broken handoff, make it visible, and leave behind a usable system.",
        "body": [
            "Before KyaniteLabs, I spent 12+ years in learning operations and enterprise training systems: Workday Learning for 8,000+ associates, SAP SuccessFactors, Cornerstone, global training programs, compliance reporting, Power Query and Power BI dashboards, and bilingual training delivery.",
            "That background still shapes the lab. Tools have to be inspectable, documented, and usable by people who did not build them. A clever prototype is not enough; the handoff has to survive.",
            "KyaniteLabs is where I turn that operational instinct toward weird, useful software: Kinocut for agentic video workflows, DialectOS for Spanish localization QA, Epoch for estimation, OpenGlaze for ceramic chemistry, devarch-framework for repo archaeology, and Innerscape for personal workflow systems.",
            "Simon Gonzalez De Cruz / PuenteWorks is the legal and business container. PuenteWorks leads when the client problem is business workflow, scope, content, or approval rhythm. KyaniteLabs leads when the work needs a technical product surface: software, MCP tools, automation, docs, deployment, or repair."
        ],
        "builds_label": "Selected builds",
        "builds_title": "Work people can inspect",
        "builds": [
            ("Kinocut", "Official site at kinocut.dev, plus the kino CLI, Video Receipts, and guardrailed media tools for agents."),
            ("DialectOS and Epoch", "Spanish dialect QA and estimation infrastructure for work where language quality and time judgment need explicit checks."),
            ("OpenGlaze and devarch-framework", "Domain software and repo archaeology: ceramic chemistry, commit-history diagnostics, HTML reports, and evidence-backed handoff."),
            ("Innerscape", "A personal workflow system for turning reflection, routines, and decision support into something structured enough to use.")
        ],
        "signal_label": "Operating memory",
        "signal_title": "Enterprise discipline, lab proof.",
        "signal_body": "The point is not novelty for its own sake. KyaniteLabs turns difficult workflows into artifacts that can be inspected, tested, documented, and handed to someone else.",
        "principles_title": "What the lab optimizes for",
        "principles": [
            ("Real artifacts", "Agents should touch timelines, repos, locale files, estimation models, domain data, docs, and working code."),
            ("Proof in public", "A repo, build note, demo, screenshot, test, or install path should back the claim."),
            ("Domain respect", "Ceramic chemistry, Spanish dialects, video tools, time estimates, and learning systems deserve specific interfaces, not generic AI wrappers."),
            ("Usable handoff", "The work should leave behind commands, examples, notes, or implementation paths that survive the original session.")
        ],
        "cta_title": "Bring a tool, workflow, or build that needs to become usable.",
        "cta_body": "Best fit: Kyanite tools, MCP servers, agentic media workflows, localization QA, repo diagnostics, and technical product surfaces that need implementation help.",
        "primary_cta": "Start implementation intake",
        "secondary_cta": "Explore the builds",
    },
    "es": {
        "lang": "es",
        "path": "/es/about",
        "alt_path": "/about",
        "alt_label": "EN",
        "meta_title": "Sobre Simon Gonzalez De Cruz — KyaniteLabs",
        "meta_description": "Sobre Simon Gonzalez De Cruz, fundador de KyaniteLabs: herramientas open source de IA, servidores MCP, medios agenticos e implementacion.",
        "eyebrow": "Sobre el builder",
        "title": "Un laboratorio para herramientas que sobreviven al trabajo real.",
        "lead": "Soy Simon Gonzalez De Cruz. KyaniteLabs es mi laboratorio creativo para servidores MCP, sistemas de medios con IA, QA de localizacion, estimacion, diagnostico de repos, software de dominio y notas de construccion que vuelven inspeccionable el trabajo.",
        "portrait_alt": "Retrato de Simon Gonzalez De Cruz, fundador de KyaniteLabs",
        "portrait_label": "Simon Gonzalez De Cruz",
        "portrait_meta": "Fundador / builder / traductor de sistemas",
        "body_title": "El laboratorio nacio del mismo habito que marco mi trabajo corporativo: encontrar el handoff roto, hacerlo visible y dejar un sistema usable.",
        "body": [
            "Antes de KyaniteLabs, pase mas de 12 anos en operaciones de aprendizaje y sistemas de capacitacion empresarial: Workday Learning para mas de 8,000 personas, SAP SuccessFactors, Cornerstone, programas globales de capacitacion, reportes de cumplimiento, dashboards con Power Query y Power BI, y capacitacion bilingue.",
            "Ese fondo todavia define el laboratorio. Las herramientas tienen que ser inspeccionables, documentadas y usables por personas que no las construyeron. Un prototipo inteligente no basta; el handoff tiene que sobrevivir.",
            "KyaniteLabs es donde llevo ese instinto operativo hacia software raro y util: Kinocut para flujos de video agenticos, DialectOS para QA de localizacion al espanol, Epoch para estimacion, OpenGlaze para quimica ceramica, devarch-framework para arqueologia de repos e Innerscape para sistemas personales de trabajo.",
            "Simon Gonzalez De Cruz / PuenteWorks es el contenedor legal y comercial. PuenteWorks lidera cuando el problema del cliente es flujo de negocio, alcance, contenido o ritmo de aprobacion. KyaniteLabs lidera cuando el trabajo necesita una superficie tecnica de producto: software, herramientas MCP, automatizacion, docs, despliegue o reparacion."
        ],
        "builds_label": "Builds seleccionados",
        "builds_title": "Trabajo que se puede inspeccionar",
        "builds": [
            ("Kinocut", "Sitio oficial en kinocut.dev, el CLI kino, Video Receipts y herramientas de medios con guardrails para agentes."),
            ("DialectOS y Epoch", "Infraestructura para QA de dialectos del espanol y estimacion cuando la calidad del lenguaje y el juicio de tiempo necesitan revision explicita."),
            ("OpenGlaze y devarch-framework", "Software de dominio y arqueologia de repos: quimica ceramica, diagnosticos de historial git, reportes HTML y handoff respaldado por evidencia."),
            ("Innerscape", "Un sistema personal de trabajo para convertir reflexion, rutinas y apoyo de decisiones en algo suficientemente estructurado para usarse.")
        ],
        "signal_label": "Memoria operativa",
        "signal_title": "Disciplina empresarial, prueba de laboratorio.",
        "signal_body": "La meta no es novedad por novedad. KyaniteLabs convierte flujos dificiles en artefactos que se pueden inspeccionar, probar, documentar y entregar a otra persona.",
        "principles_title": "Lo que optimiza el laboratorio",
        "principles": [
            ("Artefactos reales", "Los agentes deben tocar timelines, repos, archivos de idioma, modelos de estimacion, datos de dominio, docs y codigo funcionando."),
            ("Prueba publica", "Un repo, nota de construccion, demo, captura, prueba o ruta de instalacion debe respaldar la afirmacion."),
            ("Respeto por el dominio", "Quimica ceramica, dialectos del espanol, herramientas de video, estimaciones y sistemas de aprendizaje merecen interfaces especificas, no wrappers genericos de IA."),
            ("Handoff usable", "El trabajo debe dejar comandos, ejemplos, notas o rutas de implementacion que sobrevivan la sesion original.")
        ],
        "cta_title": "Trae una herramienta, flujo o build que necesita volverse usable.",
        "cta_body": "Mejor fit: herramientas de Kyanite, servidores MCP, flujos de medios agenticos, QA de localizacion, diagnosticos de repos y superficies tecnicas de producto que necesitan implementacion.",
        "primary_cta": "Enviar intake de implementacion",
        "secondary_cta": "Explorar los builds",
    },
}

COMMON_ES_REPLACEMENTS = {
    "Skip to content": "Saltar al contenido",
    "Tools": "Herramientas",
    "Projects": "Proyectos",
    "Proof": "Prueba",
    "Builds": "Builds",
    "Blog": "Notas",
    "Lab Notes": "Notas",
    "Support": "Soporte",
    "Shop": "Tienda",
    "Contact": "Contacto",
    "About": "Sobre mi",
    "Home": "Inicio",
    "Implementation Help": "Ayuda de implementacion",
    "Start Intake": "Enviar intake",
    "Implementation Intake": "Intake de implementacion",
    "Implementation": "Implementacion",
    "Creative dev lab": "Laboratorio creativo de desarrollo",
    "Open-source tools, build notes, and learning in public.": "Herramientas open source, notas de construccion y aprendizaje en publico.",
    "Explore the builds": "Explorar los builds",
    "Get implementation help": "Pedir ayuda de implementacion",
    "Read the blog": "Leer las notas",
    "Public Proof": "Prueba publica",
    "The projects are the proof.": "Los proyectos son la prueba.",
    "Open the repo, inspect the artifact, and pick the Kyanite build closest to the blocker you want running in your environment.": "Abre el repo, inspecciona el artefacto y elige el build de Kyanite mas cercano al bloqueo que quieres hacer funcionar en tu entorno.",
    "Use The Proof": "Usar la prueba",
    "Choose the next move.": "Elige el siguiente paso.",
    "Use the gallery as a map: install one of the tools, read the build context, or start with a smaller asset before a scoped implementation conversation.": "Usa la galeria como mapa: instala una herramienta, lee el contexto del build o empieza con un activo mas pequeno antes de una conversacion de implementacion por alcance.",
    "Scoped help": "Ayuda por alcance",
    "Get a project running": "Haz funcionar un proyecto",
    "For builders who want Kinocut, Epoch, DialectOS, OpenGlaze, repo diagnostics, or another Kyanite build installed, adapted, and handed off cleanly.": "Para builders que quieren Kinocut, Epoch, DialectOS, OpenGlaze, diagnosticos de repo u otro build de Kyanite instalado, adaptado y entregado con claridad.",
    "Install path, config, and first successful run": "Ruta de instalacion, config y primer run exitoso",
    "Adaptation to your repo, workflow, or operating constraints": "Adaptacion a tu repo, flujo o restricciones operativas",
    "Documentation you can reuse after the call": "Documentacion que puedes reutilizar despues de la llamada",
    "Start intake": "Enviar intake",
    "Understand the build": "Entender el build",
    "Read the notes behind the project: what the tool does, where it is useful, what still needs care, and how the implementation surface should behave.": "Lee las notas detras del proyecto: que hace la herramienta, donde sirve, que todavia requiere cuidado y como debe comportarse la superficie de implementacion.",
    "MCP video editing, localization QA, and estimation notes": "Notas de video MCP, QA de localizacion y estimacion",
    "Kinocut video editing, localization QA, and estimation notes": "Notas de video Kinocut, QA de localizacion y estimacion",
    "Implementation checklists and product decisions": "Checklists de implementacion y decisiones de producto",
    "Plain facts that make the build easier to evaluate": "Hechos claros que hacen mas facil evaluar el build",
    "Read lab notes": "Leer notas",
    "Assets": "Activos",
    "Start smaller": "Empieza mas pequeno",
    "Use templates, workflows, and operator assets when you do not need a full implementation pass yet but want fewer blank-page starts.": "Usa plantillas, flujos y activos de operador cuando todavia no necesitas una implementacion completa pero quieres menos comienzos desde pagina en blanco.",
    "Claude Code workflows and productization templates": "Flujos de Claude Code y plantillas de productizacion",
    "Useful before a scoped implementation request": "Util antes de un pedido de implementacion por alcance",
    "Lower-commitment entry point for builders": "Entrada de menor compromiso para builders",
    "Latest Lab Notes": "Notas recientes",
    "The thinking should make the tools easier to trust.": "El pensamiento debe hacer que las herramientas sean mas confiables.",
    "Build logs and implementation notes show where a tool works, where it is rough, and what it takes to use it well.": "Los logs de construccion y notas de implementacion muestran donde funciona una herramienta, donde esta rough y que hace falta para usarla bien.",
    "Read all notes": "Leer todas las notas",
    "The repos are the lab notebook and the product shelf.": "Los repos son el cuaderno de laboratorio y la vitrina de producto.",
    "Blog // Lab Notes": "Notas // Laboratorio",
    "The thinking should be as public as the tools.": "El pensamiento debe ser tan publico como las herramientas.",
    "Build. Learn. Publish.": "Construir. Aprender. Publicar.",
    "Operating Model": "Modelo operativo",
    "Products + Support": "Productos + soporte",
    "Open-source first. Paid help when you want it implemented.": "Open source primero. Ayuda pagada cuando quieres implementarlo.",
    "Bring the blocker.": "Trae el bloqueo.",
    "Your name": "Tu nombre",
    "Email address": "Email",
    "Context": "Contexto",
    "Start the conversation": "Iniciar la conversacion",
    "Sending…": "Enviando...",
    "Message sent. Kyanite will review the context and reply if there is a real fit.": "Mensaje enviado. Kyanite revisara el contexto y respondera si hay buen fit.",
    "Network error. Please email info@kyanitelabs.tech.": "Error de red. Escribe a info@kyanitelabs.tech.",
    "Blog / Lab Notes": "Notas de laboratorio",
    "Published lab notes only.": "Solo notas publicadas despues de construir.",
    "Public Proof Inputs": "Entradas de prueba publica",
    "The repos are the lab notebook.": "Los repos son el cuaderno de laboratorio.",
    "Operator assets": "Activos de operador",
    "Operator assets for agent-native teams.": "Activos de operador para equipos agent-native.",
    "View details": "Ver detalles",
    "What this is": "Que es",
    "What's included": "Que incluye",
    "Questions buyers ask": "Preguntas frecuentes",
    "Instant download": "Descarga instantanea",
    "Buy on Ko-fi": "Comprar en Ko-fi",
    "Back to shop": "Volver a la tienda",
    "30-day refund guarantee.": "Garantia de reembolso de 30 dias.",
    "Paid implementation help": "Ayuda pagada de implementacion",
    "Use the tools without doing every setup step alone.": "Usa las herramientas sin hacer cada paso de setup en soledad.",
    "Start implementation intake": "Enviar intake de implementacion",
    "Email Kyanite": "Escribir a Kyanite",
    "What we check": "Que revisamos",
    "What you get": "Que recibes",
    "Exact Help": "Ayuda concreta",
    "What Kyanite can help you do.": "Lo que Kyanite puede ayudarte a hacer.",
    "Install and configure": "Instalar y configurar",
    "Adapt the workflow": "Adaptar el flujo",
    "Advise and hand off": "Asesorar y dejar handoff",
    "Why this exists": "Por que existe",
    "Kyanite already builds the tools.": "Kyanite ya construye las herramientas.",
    "Best fit": "Mejor fit",
    "Structured implementation intake": "Intake estructurado de implementacion",
    "Tell Kyanite what you want help using.": "Dile a Kyanite que quieres ayuda para usar.",
    "Name": "Nombre",
    "Email": "Email",
    "Company / Project": "Empresa / Proyecto",
    "Kyanite tool / source / demo URL(s)": "Herramienta Kyanite / fuente / URL(s) de demo",
    "Tool / workflow summary": "Resumen de herramienta / flujo",
    "Biggest implementation pain": "Mayor dolor de implementacion",
    "What would make this worth paying for?": "Que haria que esto valga la pena pagar?",
    "Send implementation intake": "Enviar intake de implementacion",
    "What happens next": "Que pasa despues",
    "Kyanite reads the artifact before selling the fix.": "Kyanite lee el artefacto antes de vender la solucion.",
    "Implementation intake sent. Kyanite will review it and follow up.": "Intake enviado. Kyanite lo revisara y dara seguimiento.",
    "Something went wrong. Email info@kyanitelabs.tech.": "Algo salio mal. Escribe a info@kyanitelabs.tech.",
    "Work with Kyanite": "Trabajar con Kyanite",
    "Operator Assets": "Activos de operador",
    "More tools in development.": "Más herramientas en desarrollo.",
    "No products are for sale yet. The tools stay free. A tip keeps the work going.": "Todavía no hay productos a la venta. Las herramientas siguen gratis. Una propina mantiene el trabajo.",
    "Sponsor on GitHub": "Apoyar en GitHub",
    "Tip on Ko-fi": "Propina en Ko-fi",
    "Free tools. Pay what you want.": "Herramientas gratis. Paga lo que quieras.",
    "These tools are free to install. A tip is optional. You type the amount on Ko-fi or GitHub Sponsors. Neither page sells a separate copy of the tool.": "Estas herramientas son gratis de instalar. La propina es opcional. Tú escribes el monto en Ko-fi o GitHub Sponsors. Ninguna de las dos vende una copia aparte de la herramienta.",
    "Get the tool": "Obtener la herramienta",
    "Tip what you want": "Propina lo que quieras",
    "Free to install": "Gratis de instalar",
    "You type the amount.": "Tú escribes el monto.",
    "This page names the tool you are tipping. Ko-fi and GitHub Sponsors use one tip jar, so the payment is not split into a separate checkout per tool.": "Esta página nombra la herramienta que estás apoyando. Ko-fi y GitHub Sponsors usan un solo frasco, así que el pago no se divide en un checkout aparte por herramienta.",
    "Free tools — pay what you want — KyaniteLabs": "Herramientas gratis — paga lo que quieras — KyaniteLabs",
    "Open-source tools from KyaniteLabs. Install free. Tip any amount.": "Herramientas open source de KyaniteLabs. Instala gratis. Propina el monto que quieras.",
    "Get the Kyanite tool working in your environment.": "Haz que la herramienta Kyanite funcione en tu entorno.",
    "Implementation path": "Ruta de implementación",
    "Send the implementation brief": "Enviar el brief de implementación",
    "Email the context": "Escribir el contexto",
    "What you bring": "Lo que tú traes",
    "What Kyanite returns": "Lo que Kyanite devuelve",
    "Send brief": "Enviar brief",
    "Want this working in your environment?": "¿Quieres que esto funcione en tu entorno?",
    "If this post describes a Kyanite tool or result you need, implementation help can cover setup, advising, docs, examples, checks, and a usable handoff.": "Si esta nota describe una herramienta o resultado de Kyanite que necesitas, la ayuda de implementación cubre setup, asesoría, docs, ejemplos, checks y un handoff usable.",
    "Fit boundary": "Límite de fit",
    "Get help using the tool.": "Recibe ayuda para usar la herramienta.",
    "Get the tool working.": "Haz funcionar la herramienta.",
    "If this post describes a Kyanite tool or result you need in your real environment, implementation help is the paid path: setup, advising, docs, examples, and a usable handoff.": "Si esta nota describe una herramienta o resultado Kyanite que necesitas en tu entorno real, la ayuda de implementacion es la ruta pagada: setup, asesoria, docs, ejemplos y un handoff usable.",
    "Kyanite offers help grounded in its tools, products, and build practice. Broader consulting routes through PuenteWorks.": "Kyanite ofrece ayuda basada en sus herramientas, productos y practica de construccion. La consultoria mas amplia se enruta por PuenteWorks.",
    "The repos are proof before the pitch.": "Los repos son prueba antes del pitch.",
    "Public repositories show what Kyanite builds, learns, breaks, fixes, and releases. The paid path helps people get those tools working in real environments.": "Los repositorios publicos muestran lo que Kyanite construye, aprende, rompe, arregla y publica. La ruta pagada ayuda a que esas herramientas funcionen en entornos reales.",
    "See implementation help": "Ver ayuda de implementacion",
    "Brand boundary": "Limite de marca",
    "More Lab Notes": "Mas notas de laboratorio",
    "Keep following the system.": "Sigue el sistema.",
    "All assets": "Todos los activos",
    "Public repos": "Repos publicos",
    "Project Conversation": "Conversacion de proyecto",
    "Implementation and Advising": "Implementacion y asesoria",
    "Open-source proof and paid implementation help for getting AI tools working in real environments.": "Prueba open source y ayuda pagada de implementacion para hacer funcionar herramientas de IA en entornos reales.",
    "KyaniteLabs — Get AI Tools Working in Real Workflows": "KyaniteLabs — Herramientas de IA funcionando en flujos reales",
    "KyaniteLabs — Get AI Tools Working": "KyaniteLabs — Herramientas de IA funcionando",
    "KyaniteLabs helps builders and teams get open-source AI tools, MCP systems, media pipelines, localization QA, and repo diagnostics working in their real environment.": "KyaniteLabs ayuda a builders y equipos a implementar herramientas de IA open source, sistemas MCP, medios, localizacion y diagnosticos de repos.",
    "Open-source AI tools, MCP systems, media pipelines, localization QA, and repo diagnostics made usable in real workflows.": "Herramientas de IA open source, sistemas MCP, pipelines de medios, QA de localizacion y diagnosticos de repos hechos usables en flujos reales.",
    "Implementation Help — Get Kyanite Tools Working": "Ayuda de implementacion — Haz funcionar herramientas Kyanite",
    "Paid implementation and advising that helps builders install, adapt, understand, and hand off KyaniteLabs tools in real workflows.": "Implementacion y asesoria pagada para instalar, adaptar, entender y entregar herramientas KyaniteLabs en flujos reales.",
    "Get help turning KyaniteLabs tools into a working setup instead of doing every install, adaptation, and handoff step alone.": "Recibe ayuda para convertir herramientas KyaniteLabs en un setup funcional sin hacer cada paso de instalacion, adaptacion y handoff en soledad.",
    "Paid outcome help": "Ayuda pagada para llegar al resultado",
    "Get the tool working without doing every setup step alone.": "Haz funcionar la herramienta sin hacer cada paso de setup en soledad.",
    "KyaniteLabs is operated by Simon Gonzalez De Cruz / PuenteWorks.": "KyaniteLabs es operado por Simon Gonzalez De Cruz / PuenteWorks.",
    "Most Kyanite products are open source. Paid implementation helps you install the tool, adapt it to your environment, understand the tradeoffs, and leave with a usable handoff.": "La mayoria de los productos Kyanite son open source. La implementacion pagada te ayuda a instalar la herramienta, adaptarla a tu entorno, entender los tradeoffs y salir con un handoff usable.",
    "What result you need from the Kyanite tool": "Que resultado necesitas de la herramienta Kyanite",
    "Your machine, stack, constraints, and current blocker": "Tu maquina, stack, restricciones y bloqueo actual",
    "Install path, examples, checks, and handoff needs": "Ruta de instalacion, ejemplos, checks y necesidades de handoff",
    "A practical path to the working result": "Una ruta practica hacia el resultado funcionando",
    "Good fit when you want the outcome from a Kyanite tool or workflow instead of doing every setup, adaptation, and handoff step alone. Broader consulting belongs under PuenteWorks.": "Buen fit cuando quieres el resultado de una herramienta o flujo Kyanite sin hacer cada paso de setup, adaptacion y handoff en soledad. La consultoria mas amplia pertenece a PuenteWorks.",
    "What Kyanite can help you get working.": "Lo que Kyanite puede ayudarte a hacer funcionar.",
    "The goal is practical implementation. You should leave closer to a tool you can actually use.": "La meta es implementacion practica. Debes salir mas cerca de una herramienta que realmente puedas usar.",
    "Adapt it to the real workflow": "Adaptarlo al flujo real",
    "Understand tradeoffs and hand off": "Entender tradeoffs y dejar handoff",
    "Kyanite already builds the proof.": "Kyanite ya construye la prueba.",
    "The paid support exists so people can reach the outcome faster, not just admire the repo.": "El apoyo pagado existe para que las personas lleguen al resultado mas rapido, no solo para admirar el repo.",
    "People who want Kinocut, Epoch, DialectOS, openglaze, or a Kyanite workflow working in their environment.": "Personas que quieren Kinocut, Epoch, DialectOS, openglaze o un flujo Kyanite funcionando en su entorno.",
    "Tell KyaniteLabs what result you need from a tool, repo, media pipeline, localization QA pass, or diagnostic so the next step can be scoped.": "Dile a KyaniteLabs que resultado necesitas de una herramienta, repo, pipeline de medios, pase de QA de localizacion o diagnostico para poder definir el siguiente paso.",
    "Tell Kyanite what you need working.": "Dile a Kyanite que necesitas hacer funcionar.",
    "This gives Kyanite enough context to decide whether the tool, repo, media pipeline, localization QA pass, or diagnostic can be moved toward a working handoff. It does not charge, publish, or commit you to a scope.": "Esto da a Kyanite suficiente contexto para decidir si la herramienta, repo, pipeline de medios, pase de QA de localizacion o diagnostico puede avanzar hacia un handoff funcional. No cobra, publica ni te compromete a un alcance.",
    "Kyanite reads the context before selling the fix.": "Kyanite lee el contexto antes de vender la solucion.",
    "If this fits a Kyanite tool path, you will get a grounded next step. If it belongs under broader PuenteWorks consulting, the response will route it there instead of forcing a technical scope.": "Si encaja con una ruta de herramienta Kyanite, recibiras un siguiente paso concreto. Si pertenece a consultoria mas amplia de PuenteWorks, la respuesta lo enrutara ahi en vez de forzar un alcance tecnico.",
    "Best with source, demo, docs, product notes, logs, or current blocker evidence.": "Funciona mejor con fuente, demo, docs, notas de producto, logs o evidencia del bloqueo actual.",
    "KyaniteLabs — Creative Dev Lab for Open Source AI Tools": "KyaniteLabs — Laboratorio creativo para herramientas de IA open source",
    "KyaniteLabs — Creative Dev Lab for Open Source AI Herramientas": "KyaniteLabs — Laboratorio creativo para herramientas de IA open source",
    "KyaniteLabs — Creative Dev Lab for AI Tools": "KyaniteLabs — Laboratorio creativo para herramientas de IA",
    "KyaniteLabs — Creative Dev Lab for AI Herramientas": "KyaniteLabs — Laboratorio creativo para herramientas de IA",
    "Open-source AI tools, MCP servers, media systems, learning experiments, products, and build notes.": "Herramientas de IA open source, servidores MCP, sistemas de medios, experimentos de aprendizaje, productos y notas de construccion.",
    "KyaniteLabs is Simon Gonzalez De Cruz's creative development lab for open-source AI tools, MCP servers, media systems, learning experiments, products, and build notes.": "KyaniteLabs es el laboratorio creativo de Simon Gonzalez De Cruz para herramientas de IA open source, servidores MCP, sistemas de medios, experimentos de aprendizaje, productos y notas de construccion.",
    "What does Kyanite implementation help include?": "Que incluye la ayuda de implementacion de Kyanite?",
    "It can include installing and configuring Kyanite tools, adapting workflows, advising on setup, writing docs and examples, and leaving a usable handoff.": "Puede incluir instalacion y configuracion de herramientas Kyanite, adaptacion de flujos, asesoria de setup, docs, ejemplos y un handoff usable.",
    "Who is implementation help for?": "Para quien es la ayuda de implementacion?",
    "It is for people who want help using or adapting Kyanite-built tools such as Kinocut, Epoch, DialectOS, openglaze, and developer-learning diagnostics.": "Es para personas que quieren ayuda usando o adaptando herramientas Kyanite como Kinocut, Epoch, DialectOS, openglaze y diagnosticos de aprendizaje.",
    "Which Kyanite tool or workflow do you want help with? What are you trying to do with it?": "Con que herramienta o flujo de Kyanite quieres ayuda? Que quieres lograr con eso?",
    "What is confusing, broken, too technical, undocumented, hard to install, or hard to adapt?": "Que es confuso, roto, demasiado tecnico, indocumentado, dificil de instalar o dificil de adaptar?",
    "Installed tool, adapted workflow, docs, examples, training call, integration plan, localization QA, media pipeline, etc.": "Herramienta instalada, flujo adaptado, docs, ejemplos, llamada de entrenamiento, plan de integracion, QA de localizacion, pipeline de medios, etc.",
    "If this fits a Kyanite tool path, you will get a grounded next step. If it belongs under broader PuenteWorks consulting, Kyanite will say that instead of pretending.": "Si encaja con una ruta de herramienta Kyanite, recibiras un siguiente paso concreto. Si pertenece a una consultoria mas amplia de PuenteWorks, Kyanite lo dira en vez de fingir.",
    "No automatic charge.": "Sin cobro automatico.",
    "No public posting without permission.": "Nada se publica sin permiso.",
    "Best with source, demo, docs, product notes, logs, or workflow evidence.": "Funciona mejor con fuente, demo, docs, notas de producto, logs o evidencia del flujo.",
}

LANDING_ES_REPLACEMENTS = {
    'KyaniteLabs — Plugins for Hermes Agent': 'KyaniteLabs — Plugins para Hermes Agent',
    'Seven KyaniteLabs plugins in the official Hermes Agent catalog: video editing, calibrated estimates, one queue of what is blocked on you, git history, friction review, check-ins and model choice.': 'Siete plugins de KyaniteLabs en el catálogo oficial de Hermes Agent: edición de video, estimaciones calibradas, una cola de lo que espera por ti, historial de git, revisión de fricción, check-ins y elección de modelo.',
    'Hermes Plugins': 'Plugins de Hermes',
    'Plugins for Hermes Agent': 'Plugins para Hermes Agent',
    'Seven plugins in the official Hermes Agent catalog.': 'Siete plugins en el catálogo oficial de Hermes Agent.',
    'Each one installs with one command, at the exact commit the catalog reviewed. Each is open source and says plainly what it reads and what it sends.': 'Cada uno se instala con un comando, en el commit exacto que revisó el catálogo. Todos son de código abierto y dicen claramente qué leen y qué envían.',
    'Browse the plugins': 'Ver los plugins',
    'Get one working': 'Ponlo a funcionar',
    'in the official catalog': 'en el catálogo oficial',
    'One command': 'Un comando',
    'to install': 'para instalar',
    'pinned to reviewed commits': 'fijados a commits revisados',
    'Hermes Agent plugins': 'Plugins de Hermes Agent',
    'Seven plugins, one install command.': 'Siete plugins, un comando de instalación.',
    'Every plugin is listed in the Hermes Agent plugin catalog. Browse it from Hermes with': 'Todos están en el catálogo de plugins de Hermes Agent. Explóralo desde Hermes con',
    'Catalog entry': 'Entrada del catálogo',
    'Need a hand?': '¿Necesitas ayuda?',
    'Local video editing for your agent: trim, caption, reformat and check quality with FFmpeg.': 'Edición de video local para tu agente: recorta, subtitula, cambia formato y revisa calidad con FFmpeg.',
    'Calibrated time estimates on the Kanban board. Each finished run feeds the next estimate.': 'Estimaciones de tiempo calibradas en el tablero Kanban. Cada ejecución terminada alimenta la siguiente estimación.',
    'One queue of everything blocked on you: agent prompts, blocked cards and chats that ask you something.': 'Una cola de todo lo que espera por ti: preguntas de agentes, tarjetas bloqueadas y chats que te piden algo.',
    "Read a repo&#39;s git history as strata in Hermes Desktop: eras, hotspots, people, agents and bots.": 'Lee el historial de git de un repo como estratos en Hermes Desktop: eras, zonas calientes, personas, agentes y bots.',
    "Takes friction off the person: flags steps, waits and checks that don&#39;t earn their cost to you.": 'Le quita fricción a la persona: señala pasos, esperas y verificaciones que no valen lo que te cuestan.',
    'Gentle check-ins, journaling and an unstuck coach. Nothing is saved until you approve the exact text.': 'Check-ins suaves, diario y un coach para desatorarte. Nada se guarda hasta que apruebas el texto exacto.',
    'Pick the cheapest LLM that is smart enough, from a bundled 621-model catalog that works offline.': 'Elige el LLM más barato que sea suficientemente capaz, de un catálogo incluido de 621 modelos que funciona sin conexión.',
    '>Estimates<': '>Estimaciones<',
    '>Attention<': '>Atención<',
    '>Git history<': '>Historial de git<',
    '>Friction<': '>Fricción<',
    '>Model choice<': '>Elección de modelo<',
    "Implementation help for useful AI tools": "Ayuda de implementacion para herramientas de IA utiles",
    "Get the build working without losing days to setup, integration, and handoff.": "Haz funcionar el build sin perder dias en setup, integracion y handoff.",
    "KyaniteLabs turns open-source AI tools, MCP servers, media systems, localization QA, and repo diagnostics into usable working setups.": "KyaniteLabs convierte herramientas de IA open source, servidores MCP, sistemas de medios, QA de localizacion y diagnosticos de repos en setups funcionales y usables.",
    "The public repos stay inspectable. The paid path helps you install, adapt, understand, and hand off the tool in your real environment.": "Los repos publicos siguen siendo inspeccionables. La ruta pagada te ayuda a instalar, adaptar, entender y entregar la herramienta en tu entorno real.",
    "See working proof": "Ver prueba funcionando",
    "Get it working": "Hacerlo funcionar",
    "Working setup": "Setup funcionando",
    "instead of repo archaeology": "en vez de arqueologia de repos",
    "Clear handoff": "Handoff claro",
    "after install and adaptation": "despues de instalacion y adaptacion",
    "proof people can inspect": "prueba que se puede inspeccionar",
    "Turn AI video tools into something you can actually run.": "Convierte herramientas de video con IA en algo que realmente puedas ejecutar.",
    "Kyanite builds from real creative and technical bottlenecks: tools that edit video, estimate work, check localization quality, inspect repos, and leave docs/tests so the setup survives beyond the first chat.": "Kyanite construye desde bloqueos creativos y tecnicos reales: herramientas que editan video, estiman trabajo, revisan calidad de localizacion, inspeccionan repos y dejan docs/pruebas para que el setup sobreviva mas alla del primer chat.",
    "stuck useful workflow": "flujo util bloqueado",
    "constraints + taste + proof": "restricciones + gusto + prueba",
    "MCP / CLI / app / docs": "MCP / CLI / app / docs",
    "usable tool in context": "herramienta usable en contexto",
    "Proof you can inspect before asking for help.": "Prueba que puedes inspeccionar antes de pedir ayuda.",
    "The repos show what exists, what each tool does, and whether it is worth installing, adapting, or bringing into a paid implementation path.": "Los repos muestran que existe, que hace cada herramienta y si vale la pena instalarla, adaptarla o llevarla a una ruta pagada de implementacion.",
    "The thinking should make the tool easier to trust.": "El pensamiento debe hacer que la herramienta sea mas facil de confiar.",
    "Build logs, implementation notes, product decisions, and postmortems show where a tool works, where it is rough, and what it takes to use it well.": "Logs de construccion, notas de implementacion, decisiones de producto y postmortems muestran donde funciona una herramienta, donde esta rough y que hace falta para usarla bien.",
    "Outcome Model": "Modelo de resultado",
    "Make the useful thing usable.": "Hacer usable lo util.",
    "The pattern is simple: start from a real bottleneck, build a tool around it, document the tradeoffs, and help people get the result working in their own context.": "El patron es simple: empezar con un bloqueo real, construir una herramienta alrededor, documentar los tradeoffs y ayudar a que la gente haga funcionar el resultado en su propio contexto.",
    "Start from a real blocker": "Empezar con un bloqueo real",
    "Video editing, estimation, localization, glaze math, repo learning, and personal systems become worth building only when they remove a real delay, risk, or confusion.": "Video, estimacion, localizacion, calculo de esmaltes, aprendizaje de repos y sistemas personales solo valen la pena cuando quitan una demora, riesgo o confusion real.",
    "Make the result inspectable": "Hacer inspeccionable el resultado",
    "Shape the MCP, CLI, app, README, examples, screenshots, tests, metadata, and AI-readable discovery layer so a buyer can understand what they are getting.": "Da forma al MCP, CLI, app, README, ejemplos, capturas, pruebas, metadata y capa legible para IA para que un comprador entienda que esta recibiendo.",
    "Help people reach the outcome": "Ayudar a llegar al resultado",
    "Keep the tools open where possible, then sell practical setup, adaptation, and advising when someone wants the result without doing every step alone.": "Mantener abiertas las herramientas cuando sea posible, y vender setup, adaptacion y asesoria practica cuando alguien quiere el resultado sin hacer cada paso en soledad.",
    "Open-source proof. Paid help to reach the result faster.": "Prueba open source. Ayuda pagada para llegar al resultado mas rapido.",
    "Paid work helps people get Kyanite tools, products, workflows, and artifacts installed, adapted, documented, and usable.": "El trabajo pagado ayuda a que herramientas, productos, flujos y artefactos de Kyanite queden instalados, adaptados, documentados y usables.",
    "MCP servers, CLIs, domain tools, experiments, and build notes that help builders judge whether a tool can solve their problem before they pay for help.": "Servidores MCP, CLIs, herramientas de dominio, experimentos y notas de construccion que ayudan a builders a juzgar si una herramienta puede resolver su problema antes de pagar ayuda.",
    "Repos, docs, examples, release notes, and demos that reduce guesswork": "Repos, docs, ejemplos, notas de release y demos que reducen conjeturas",
    "Public proof before a paid implementation conversation": "Prueba publica antes de una conversacion de implementacion pagada",
    "For people who want the outcome from a Kyanite tool without spending days on setup, adaptation, docs, or integration alone.": "Para personas que quieren el resultado de una herramienta Kyanite sin pasar dias en setup, adaptacion, docs o integracion en soledad.",
    "Get the tool installed, configured, and checked": "Dejar la herramienta instalada, configurada y revisada",
    "Adapt it to the workflow and tradeoffs that matter": "Adaptarla al flujo y tradeoffs que importan",
    "A repeatable path for turning short-form clips into publishable video, captions, audio handoff, review loops, and durable proof assets.": "Una ruta repetible para convertir clips cortos en video publicable, captions, handoff de audio, ciclos de revision y activos de prueba durables.",
    "Help finding and fixing Spanish that would confuse, flatten, or embarrass users across docs, app strings, support macros, or locale files.": "Ayuda para encontrar y corregir espanol que podria confundir, aplanar o avergonzar a usuarios en docs, textos de app, macros de soporte o archivos de locale.",
    "A source-history diagnostic for AI-assisted developers who want to stop repeating the same mistakes and choose the next practice loop with evidence.": "Un diagnostico de historial de fuente para desarrolladores asistidos por IA que quieren dejar de repetir los mismos errores y elegir el siguiente ciclo de practica con evidencia.",
    "Downloadable prompts, repo structures, Claude Code workflows, and implementation templates for builders who want fewer blank-page starts.": "Prompts descargables, estructuras de repo, flujos de Claude Code y plantillas de implementacion para builders que quieren menos comienzos desde pagina en blanco.",
    "Bring the stuck result.": "Trae el resultado bloqueado.",
    "Tool you need running, repo you need installed, video pipeline you need usable, Spanish QA you need trusted, diagnostic you need explained, or a build you need handed off. If it connects to Kyanite's tools and practice, bring the stuck result.": "Herramienta que necesitas ejecutar, repo que necesitas instalado, pipeline de video que necesitas usable, QA de espanol que necesitas confiar, diagnostico que necesitas explicar o build que necesitas entregar. Si conecta con las herramientas y practica de Kyanite, trae el resultado bloqueado.",
    "Best for builders who want a Kyanite tool working in their real environment.": "Ideal para builders que quieren una herramienta Kyanite funcionando en su entorno real.",
    "Which Kyanite tool or result do you want working? Include repo/demo URLs, your setup, current blocker, and what done would look like.": "Que herramienta o resultado Kyanite quieres hacer funcionar? Incluye URLs de repo/demo, tu setup, bloqueo actual y como se veria terminado.",
    "KyaniteLabs is Simon Gonzalez De Cruz's creative development lab for building useful AI tools, MCP servers, media systems, domain software, and learning experiments.": "KyaniteLabs es el laboratorio creativo de Simon Gonzalez De Cruz para construir herramientas utiles de IA, servidores MCP, sistemas de medios, software de dominio y experimentos de aprendizaje.",
    "Most of the work is open source. The paid path is implementation and advising when someone wants help using a Kyanite tool without doing all the setup themselves.": "La mayor parte del trabajo es open source. La ruta pagada es implementacion y asesoria cuando alguien quiere usar una herramienta de Kyanite sin hacer todo el setup por su cuenta.",
    "MCP servers": "Servidores MCP",
    "agents can actually call": "que los agentes pueden llamar",
    "Build notes": "Notas de construccion",
    "from real experiments": "de experimentos reales",
    "Open source": "Open source",
    "tools people can inspect": "herramientas inspeccionables",
    "AI agents should edit video, not just talk about video.": "Los agentes de IA deberian editar video, no solo hablar de video.",
    "Kyanite builds tools from real creative and technical workflows: MCP servers, Python libraries, CLIs, effect pipelines, demos, docs, and install layers that make the work usable outside the original machine.": "Kyanite construye herramientas a partir de flujos creativos y tecnicos reales: servidores MCP, librerias Python, CLIs, pipelines de efectos, demos, docs y capas de instalacion que hacen usable el trabajo fuera de la maquina original.",
    "weird useful workflow": "flujo raro y util",
    "learning + taste + proof": "aprendizaje + gusto + prueba",
    "MCP / CLI / app / notes": "MCP / CLI / app / notas",
    "public tool": "herramienta publica",
    "Kyanite is build-first. The public repositories show what exists, what is being learned, and which tools are ready for people to inspect, install, adapt, or ask for help implementing.": "Kyanite empieza construyendo. Los repos publicos muestran que existe, que se esta aprendiendo y que herramientas estan listas para inspeccionar, instalar, adaptar o pedir ayuda para implementar.",
    "Build logs, learning notes, agent-system essays, product notes, and postmortems. This is where the videos, repos, and experiments become durable public memory.": "Logs de construccion, notas de aprendizaje, ensayos sobre sistemas agenticos, notas de producto y postmortems. Aqui los videos, repos y experimentos se vuelven memoria publica durable.",
    "The pattern is simple, but not soft: find a real workflow, build a tool around it, write down what happened, and keep improving in public.": "El patron es simple, pero no suave: encontrar un flujo real, construir una herramienta alrededor, escribir lo que paso y seguir mejorando en publico.",
    "Build from real use": "Construir desde uso real",
    "Make it inspectable": "Hacerlo inspeccionable",
    "Help people use it": "Ayudar a que se use",
    "KyaniteLabs publishes the tools and proof. Paid work helps people get Kyanite tools, products, workflows, and artifacts installed, adapted, documented, and usable.": "KyaniteLabs publica las herramientas y la prueba. El trabajo pagado ayuda a instalar, adaptar, documentar y usar herramientas, productos, flujos y artefactos de Kyanite.",
    "Best for builders who want implementation help around Kyanite tools.": "Ideal para builders que quieren ayuda de implementacion alrededor de herramientas Kyanite.",
    "Not a fit for generic consulting, vague vendor inquiries, or unrelated agency work.": "No es para consultoria generica, consultas vagas de proveedor o trabajo de agencia sin relacion.",
    "What belongs to Kyanite vs. a separate <a href=\"https://puenteworks.com\">PuenteWorks</a> engagement": "Que pertenece a Kyanite y que requiere un engagement separado de <a href=\"https://puenteworks.com\">PuenteWorks</a>",
    "Good fit when you want the outcome from a Kyanite tool or workflow instead of doing every setup, adaptation, and handoff step alone. Broader consulting routes through <a href=\"https://puenteworks.com\">PuenteWorks</a>.": "Buen fit cuando quieres el resultado de una herramienta o flujo Kyanite sin hacer cada paso de setup, adaptacion y handoff en soledad. La consultoria mas amplia se enruta por <a href=\"https://puenteworks.com\">PuenteWorks</a>.",
    "Broader consulting routes through <a href=\"https://puenteworks.com\">PuenteWorks</a>.": "La consultoria mas amplia se enruta por <a href=\"https://puenteworks.com\">PuenteWorks</a>.",
    "Not generic consulting. That belongs under <a href=\"https://puenteworks.com\">PuenteWorks</a>.": "No es consultoria generica. Eso pertenece a <a href=\"https://puenteworks.com\">PuenteWorks</a>.",
    "If this fits a Kyanite tool path, you will get a grounded next step. If it belongs under broader <a href=\"https://puenteworks.com\">PuenteWorks</a> consulting, the response will route it there instead of forcing a technical scope.": "Si encaja con una ruta de herramienta Kyanite, recibiras un siguiente paso concreto. Si pertenece a consultoria mas amplia de <a href=\"https://puenteworks.com\">PuenteWorks</a>, la respuesta lo enrutara ahi en vez de forzar un alcance tecnico.",
    "KyaniteLabs is operated by <a href=\"https://puenteworks.com\">Simon Gonzalez De Cruz / PuenteWorks</a>.": "KyaniteLabs es operado por <a href=\"https://puenteworks.com\">Simon Gonzalez De Cruz / PuenteWorks</a>.",
    "KyaniteLabs is operated by Simon Gonzalez De Cruz / PuenteWorks.": "KyaniteLabs es operado por Simon Gonzalez De Cruz / PuenteWorks.",
    "Subscribe": "Suscribirse",
    "Free Resources": "Recursos gratis",
    "Kyanite Build Notes": "Notas de construccion Kyanite",
    "Follow the useful builds.": "Sigue los builds utiles.",
    "Get short notes when a Kyanite tool, product, or field note is worth inspecting: MCP servers, media pipelines, repo diagnostics, localization QA, implementation lessons, and useful weird software.": "Recibe notas cortas cuando una herramienta, producto o nota de campo de Kyanite merece inspeccionarse: servidores MCP, pipelines de medios, diagnosticos de repos, QA de localizacion, aprendizajes de implementacion y software raro util.",
    "Only public build notes and practical implementation signals.": "Solo notas publicas de construccion y senales practicas de implementacion.",
    "No scraped lists, generic AI newsletter noise, or purchased audiences.": "Sin listas scrapeadas, ruido generico de newsletters de IA ni audiencias compradas.",
    "Unsubscribe whenever the notes stop being useful.": "Puedes darte de baja cuando las notas dejen de ser utiles.",
    "Newsletter": "Boletin",
    "You are on the Kyanite Build Notes list.": "Ya estas en la lista de notas Kyanite.",
    "Name <span class=\"optional-label\">optional</span>": "Nombre <span class=\"optional-label\">opcional</span>",
    "What should Kyanite write about? <span class=\"optional-label\">optional</span>": "Sobre que debe escribir Kyanite? <span class=\"optional-label\">opcional</span>",
    "Tool, repo, media pipeline, localization, productization, or implementation problem.": "Herramienta, repo, pipeline de medios, localizacion, productizacion o problema de implementacion.",
    "Send me Kyanite Build Notes. I can unsubscribe any time.": "Enviame notas Kyanite. Puedo darme de baja cuando quiera.",
    "Join Build Notes": "Unirme a las notas",
    "Joining...": "Uniendo...",
}

EXTRA_ES_REPLACEMENTS = {
    "Ayuda de implementacion — KyaniteLabs Open Source Herramientas": "Ayuda de implementacion — Herramientas open source de KyaniteLabs",
    "Blog / Lab Notes — KyaniteLabs Builds and Learning": "Notas de laboratorio — Builds y aprendizaje de KyaniteLabs",
    "Notas de laboratorio — KyaniteLabs Builds and Learning": "Notas de laboratorio — Builds y aprendizaje de KyaniteLabs",
    "Builds": "Builds",
    "Public repositories": "Repositorios publicos",
    "Repos publicositories": "Repositorios publicos",
    "KyaniteLabs Open Source Herramientas": "Herramientas open source de KyaniteLabs",
    "Laboratorio creativo de desarrollo for open-source AI tools, Servidores MCP, build notes, and implementation help.": "Laboratorio creativo para herramientas de IA open source, servidores MCP, notas de construccion y ayuda de implementacion.",
    "Laboratorio creativo de desarrollo for open-source AI tools, Servidores MCP, media automation, learning notes, and implementation help.": "Laboratorio creativo para herramientas de IA open source, servidores MCP, automatizacion de medios, notas de aprendizaje e implementacion.",
    "Laboratorio creativo de desarrollo for open-source AI tools, Servidores MCP, build notes, and implementacion help.": "Laboratorio creativo para herramientas de IA open source, servidores MCP, notas de construccion y ayuda de implementacion.",
    "Laboratorio creativo de desarrollo for open-source AI tools, Servidores MCP, media automation, learning notes, and implementacion help.": "Laboratorio creativo para herramientas de IA open source, servidores MCP, automatizacion de medios, notas de aprendizaje e implementacion.",
    "Agent-native tools, public proof, and notes from the build floor.": "Herramientas agent-native, prueba publica y notas desde el taller.",
    "Agent-native tools, operator assets, and public product systems.": "Herramientas agent-native, activos de operador y sistemas publicos de producto.",
    "Agent-native tools and operator assets grounded in real workflows.": "Herramientas agent-native y activos de operador basados en flujos reales.",
    "KyaniteLabs is operated by Simon Gonzalez De Cruz / PuenteWorks.": "KyaniteLabs es operado por Simon Gonzalez De Cruz / PuenteWorks.",
    "Most Kyanite products are open source. The paid path here is implementation and advising around those tools: install them, adapt them to your workflow, understand the tradeoffs, and leave with something usable.": "La mayoria de los productos Kyanite son open source. La ruta pagada aqui es implementacion y asesoria alrededor de esas herramientas: instalarlas, adaptarlas a tu flujo, entender los tradeoffs y salir con algo usable.",
    "Which Kyanite tool or workflow you want to use": "Que herramienta o flujo de Kyanite quieres usar",
    "Your machine, stack, constraints, and current blockers": "Tu maquina, stack, restricciones y bloqueos actuales",
    "Install path, docs, examples, and handoff needs": "Ruta de instalacion, docs, ejemplos y necesidades de handoff",
    "Whether advising, setup, adaptation, or a build sprint fits": "Si encaja asesoria, setup, adaptacion o sprint de construccion",
    "What belongs to Kyanite vs. a separate PuenteWorks engagement": "Que pertenece a Kyanite y que requiere un engagement separado de PuenteWorks",
    "A grounded implementation path": "Una ruta de implementacion aterrizada",
    "Setup/adaptation notes and priority blockers": "Notas de setup/adaptacion y bloqueos prioritarios",
    "Docs, examples, or handoff material where useful": "Docs, ejemplos o material de handoff cuando sirva",
    "Advising on architecture, constraints, and tradeoffs": "Asesoria sobre arquitectura, restricciones y tradeoffs",
    "Scope for deeper build work if the tool needs it": "Alcance para construccion mas profunda si la herramienta lo necesita",
    "Paid path": "Ruta pagada",
    "Good fit when you want help implementing a Kyanite tool or workflow instead of doing the setup and adaptation alone. Broader consulting belongs under PuenteWorks.": "Buen fit cuando quieres ayuda implementando una herramienta o flujo de Kyanite en vez de hacer el setup y la adaptacion en soledad. La consultoria mas amplia pertenece a PuenteWorks.",
    "The goal is practical implementation. You should leave closer to using the tool.": "El objetivo es implementacion practica. Debes salir mas cerca de usar la herramienta.",
    "Get a Kyanite tool running in your environment with the right dependencies, commands, configs, examples, and basic checks.": "Deja una herramienta Kyanite funcionando en tu entorno con dependencias, comandos, configs, ejemplos y checks basicos.",
    "Map the tool to your real process: video pipeline, estimation workflow, localization QA, glaze studio work, or dev-learning diagnostics.": "Mapea la herramienta a tu proceso real: pipeline de video, estimacion, QA de localizacion, estudio de esmaltes o diagnosticos de aprendizaje.",
    "Understand the tradeoffs, next steps, limits, and maintenance expectations so the implementation survives after the session.": "Entiende tradeoffs, siguientes pasos, limites y mantenimiento para que la implementacion sobreviva despues de la sesion.",
    "MCP video editing, time estimation, Spanish localization QA, ceramic glaze software, and development-learning diagnostics. The paid support exists so people can actually use the tools, not just admire the repo.": "Edicion de video por MCP, estimacion de tiempo, QA de localizacion en español, software de esmaltes ceramicos y diagnosticos de aprendizaje. El soporte pagado existe para que la gente use las herramientas, no solo admire el repo.",
    "Kinocut video editing, time estimation, Spanish localization QA, ceramic glaze software, and development-learning diagnostics. The paid support exists so people can reach the outcome faster, not just admire the repo.": "Edicion de video con Kinocut, estimacion de tiempo, QA de localizacion en español, software de esmaltes ceramicos y diagnosticos de aprendizaje. El soporte pagado existe para que la gente use las herramientas, no solo admire el repo.",
    "Build logs, MCP video notes, agent-system essays, learning notes, and implementation field notes.": "Logs de construccion, notas de Kinocut, ensayos de sistemas agenticos, notas de aprendizaje y notas de implementacion.",
    "Build logs, Kinocut notes, agent-system essays, learning notes, and implementation field notes.": "Logs de construccion, notas de Kinocut, ensayos de sistemas agenticos, notas de aprendizaje y notas de implementacion.",
    "People who want Kinocut, Epoch, DialectOS, openglaze, or a Kyanite workflow implemented.": "Personas que quieren implementar Kinocut, Epoch, DialectOS, openglaze o un flujo Kyanite.",
    "Builders who want advising around setup, adaptation, docs, and next steps.": "Builders que quieren asesoria sobre setup, adaptacion, docs y siguientes pasos.",
    "Not generic consulting. That belongs under PuenteWorks.": "No es consultoria generica. Eso pertenece a PuenteWorks.",
    "KyaniteLabs publishes notes after there is a real build, lesson, product, or workflow to explain.": "KyaniteLabs publica notas cuando ya hay un build, aprendizaje, producto o flujo real que explicar.",
    "The blog covers open-source AI tools, MCP systems, agentic media, developer learning, implementation notes, and the work behind the proof.": "Las notas cubren herramientas de IA open source, sistemas MCP, medios agenticos, aprendizaje de desarrollo, implementacion y el trabajo detras de la prueba.",
    "Published KyaniteLabs notes on open-source AI tools, MCP systems, agentic media, developer learning, products, and implementation field notes.": "Notas de KyaniteLabs sobre herramientas de IA open source, sistemas MCP, medios agenticos, aprendizaje de desarrollo, productos e implementacion.",
    "Published technical lab notes on open-source AI tools, MCP systems, agentic media, developer learning, products, and implementation field notes.": "Notas tecnicas de laboratorio sobre herramientas de IA open source, sistemas MCP, medios agenticos, aprendizaje de desarrollo, productos e implementacion.",
    "Repositories show what Kyanite builds, learns, breaks, fixes, and releases. The paid path is implementation help around those tools, not a generic consulting offer.": "Los repositorios muestran lo que Kyanite construye, aprende, rompe, arregla y publica. La ruta pagada es ayuda de implementacion alrededor de esas herramientas, no consultoria generica.",
    "Repositorios publicos show what Kyanite builds, learns, breaks, fixes, and releases. The paid path is implementation help around those tools, not a generic consulting offer.": "Los repositorios muestran lo que Kyanite construye, aprende, rompe, arregla y publica. La ruta pagada es ayuda de implementacion alrededor de esas herramientas, no consultoria generica.",
    "Prompts, repo structures, Claude Code workflows, and implementation templates. Not courses. Not vague prompt dumps. Small artifacts built for people who ship.": "Prompts, estructuras de repo, flujos de Claude Code y plantillas de implementacion. No cursos. No dumps vagos de prompts. Artefactos pequeños para gente que envia.",
    "4 more included": "4 mas incluidos",
    "1 more included": "1 mas incluido",
    "agent-native tool protocol": "protocolo de herramienta agent-native",
    "Open Kinocut": "Abrir Kinocut",
    "Read the build note": "Leer la nota de construccion",
    "AI tool implementation": "Implementacion de herramientas de IA",
    "Public Herramientas": "Herramientas publicas",
    "Public Tools": "Herramientas publicas",
    "Servidores MCP, CLIs, domain tools, experiments, and build notes that you can inspect, install, fork, learn from, or use as starting points.": "Servidores MCP, CLIs, herramientas de dominio, experimentos y notas de construccion que puedes inspeccionar, instalar, bifurcar, estudiar o usar como punto de partida.",
    "Repos, docs, examples, release notes, and demos": "Repos, docs, ejemplos, notas de version y demos",
    "Built in public as the Kyanite portfolio and learning trail": "Construido en publico como portafolio y rastro de aprendizaje de Kyanite",
    "Paid help": "Ayuda pagada",
    "For people who want to use a Kyanite tool without doing all the setup, adaptation, docs, or workflow integration alone.": "Para personas que quieren usar una herramienta Kyanite sin hacer solas todo el setup, adaptacion, docs o integracion del flujo.",
    "Install, configure, and adapt the tool": "Instalar, configurar y adaptar la herramienta",
    "Map the workflow and advise on tradeoffs": "Mapear el flujo y asesorar sobre tradeoffs",
    "Leave docs, examples, and a usable handoff": "Dejar docs, ejemplos y un handoff usable",
    "Agentic Media System": "Sistema de medios agentico",
    "Media pipeline": "Pipeline de medios",
    "Scoped": "Por alcance",
    "Built from the Infinite Monkey production workflow": "Construido desde el flujo de produccion de Infinite Monkey",
    "Visual system, script, caption, and edit handoff": "Sistema visual, guion, captions y handoff de edicion",
    "Turns social clips into durable blog and proof assets": "Convierte clips sociales en notas y activos de prueba durables",
    "Discuss media workflow": "Hablar del flujo de medios",
    "Help using DialectOS for Spanish docs, app strings, support macros, or locale files across target dialects.": "Ayuda usando DialectOS para docs en español, textos de app, macros de soporte o archivos locale en dialectos objetivo.",
    "Up to 10,000 source words and 5 dialects": "Hasta 10,000 palabras fuente y 5 dialectos",
    "Severity table and implementation-ready report": "Tabla de severidad y reporte listo para implementar",
    "For teams avoiding embarrassing generic Spanish": "Para equipos que quieren evitar español generico y vergonzoso",
    "Ask about certification": "Preguntar por certificacion",
    "Learning Diagnostics": "Diagnosticos de aprendizaje",
    "A source-history diagnostic for AI-assisted developers who want evidence about their learning patterns, repeated failures, and next practice loops.": "Diagnostico de historial fuente para desarrolladores asistidos por IA que quieren evidencia sobre patrones de aprendizaje, fallas repetidas y siguientes ciclos de practica.",
    "Uses devarch-framework and learning-archaeology patterns": "Usa devarch-framework y patrones de arqueologia de aprendizaje",
    "Finds repeated failures, habits, and study opportunities": "Encuentra fallas repetidas, habitos y oportunidades de practica",
    "Outputs a report people can act on": "Entrega un reporte accionable",
    "Request diagnostic": "Pedir diagnostico",
    "Downloadable prompts, repo structures, Claude Code workflows, and implementation templates for builders who already ship.": "Prompts descargables, estructuras de repo, flujos de Claude Code y plantillas de implementacion para builders que ya envian.",
    "Designed as workflows, not prompt confetti": "Diseñados como flujos, no confeti de prompts",
    "Good entry point before scoped work": "Buen punto de entrada antes de un alcance pagado",
    "Open shop": "Abrir tienda",
    "Kinocut, Epoch, DialectOS, openglaze, devarch tools": "Kinocut, Epoch, DialectOS, openglaze y herramientas devarch",
    "Start from a workflow that actually hurts or fascinates: video editing, estimating time, localization, glaze math, learning from commits.": "Empieza desde un flujo que de verdad duele o fascina: edicion de video, estimacion de tiempo, localizacion, matematicas de esmaltes o aprendizaje desde commits.",
    "Shape the MCP, CLI, app, README, examples, screenshots, tests, metadata, and AI-readable discovery layer so the work can survive outside the chat.": "Da forma al MCP, CLI, app, README, ejemplos, capturas, pruebas, metadata y capa legible para IA para que el trabajo sobreviva fuera del chat.",
    "Keep the tools open where possible, sell practical implementation help when someone wants the setup, adaptation, or advising done with them.": "Mantener abiertas las herramientas cuando sea posible y vender ayuda practica de implementacion cuando alguien quiere setup, adaptacion o asesoria hecha con ellos.",
    "Tool you need running, repo you need installed, video pipeline you need usable, Spanish QA you need trusted, diagnostic you need explained, or a build you need handed off. If it connects to Kyanite's tools and practice, bring the blocker.": "Herramienta que necesitas corriendo, repo que necesitas instalado, pipeline de video que necesitas usable, QA de espanol que necesitas confiable, diagnostico que necesitas explicado o build que necesitas entregar. Si conecta con las herramientas y practica de Kyanite, trae el bloqueo.",
    "© 2026 KyaniteLabs. All rights reserved.": "© 2026 KyaniteLabs. Todos los derechos reservados.",
    "&copy; 2026 KyaniteLabs. All rights reserved.": "&copy; 2026 KyaniteLabs. Todos los derechos reservados.",
    "This gives Kyanite enough context to decide whether the request fits: open-source tools, build workflows, MCP systems, media pipelines, localization QA, and learning diagnostics.": "Esto da a Kyanite suficiente contexto para decidir si el pedido encaja: herramientas open source, flujos de construccion, sistemas MCP, pipelines de medios, QA de localizacion y diagnosticos de aprendizaje.",
}

# Agent setup page (/hermes-setup), its price card on /implementation and the
# homepage card. Short strings are anchored on their tags so they cannot
# rewrite the same words inside a blog post.
SETUP_ES_REPLACEMENTS = {
    "Hermes Agent and OpenClaw Setup at a Fixed Price — KyaniteLabs": "Instalación de Hermes Agent y OpenClaw a precio fijo — KyaniteLabs",
    "Fixed-price setup for Hermes Agent and OpenClaw on a machine you own: a live Setup Hour for $175, done-for-you setup for $499, or an agent team build for $2,500.": "Instalación a precio fijo de Hermes Agent y OpenClaw en una máquina tuya: una Hora de Instalación en vivo por $175, instalación hecha por nosotros por $499, o un equipo de agentes por $2,500.",
    "Your own AI agent on a machine you own, set up for a fixed price, with every command we ran handed over.": "Tu propio agente de IA en una máquina tuya, instalado a precio fijo, con cada comando que corrimos entregado por escrito.",
    '"name": "KyaniteLabs Agent Setup"': '"name": "Instalación de agentes KyaniteLabs"',
    "Installation and configuration of Hermes Agent and OpenClaw on customer-owned machines": "Instalación y configuración de Hermes Agent y OpenClaw en máquinas del cliente",
    '"name": "Setup Hour"': '"name": "Hora de Instalación"',
    '"name": "Done-for-you agent setup"': '"name": "Instalación del agente hecha por nosotros"',
    '"name": "Agent team build"': '"name": "Equipo de agentes"',
    '"name": "Care plan, per month"': '"name": "Plan de mantenimiento, por mes"',
    ">Agent setup service<": ">Servicio de instalación de agentes<",
    "Your own AI agent, set up properly.": "Tu propio agente de IA, bien instalado.",
    "Hermes Agent and OpenClaw are free. The work is getting one running safely on your own server, wired to your chat and your tools. We do that for a fixed price on a machine you own, and hand you every command we ran.": "Hermes Agent y OpenClaw son gratis. El trabajo está en dejar uno funcionando de forma segura en tu propio servidor, conectado a tu chat y a tus herramientas. Lo hacemos a precio fijo en una máquina tuya, y te entregamos cada comando que corrimos.",
    "Book the Setup Hour for $175": "Reserva la Hora de Instalación por $175",
    ">See all prices<": ">Ver todos los precios<",
    ">Fixed prices<": ">Precios fijos<",
    "Four ways to get your agent running.": "Cuatro formas de poner tu agente a funcionar.",
    "Each price covers the work listed under it. Your server bill and your model bill stay yours.": "Cada precio cubre el trabajo que aparece debajo. La cuenta de tu servidor y la de tu modelo siguen siendo tuyas.",
    ">Live call<": ">Llamada en vivo<",
    "<h3>Setup Hour</h3>": "<h3>Hora de Instalación</h3>",
    "<span>60 minutes</span>": "<span>60 minutos</span>",
    "One hour on a call, on your screen and your machine. We install or unblock Hermes Agent or OpenClaw together, wire one model provider and answer your questions.": "Una hora de llamada, en tu pantalla y en tu máquina. Instalamos o destrabamos Hermes Agent u OpenClaw juntos, conectamos un proveedor de modelos y respondemos tus preguntas.",
    "A short written recap after the call": "Un resumen breve por escrito después de la llamada",
    "Work after the call is not included; anything bigger is quoted as a done-for-you setup": "El trabajo posterior a la llamada no está incluido; lo que sea más grande se cotiza como instalación hecha por nosotros",
    "Booked and paid on Cal.com through PuenteWorks, which operates KyaniteLabs": "Se reserva y se paga en Cal.com a través de PuenteWorks, que opera KyaniteLabs",
    ">Book the hour<": ">Reservar la hora<",
    ">Done for you<": ">Hecho por nosotros<",
    "<h3>Agent setup</h3>": "<h3>Instalación del agente</h3>",
    "<span>flat</span>": "<span>precio fijo</span>",
    "Hermes Agent or OpenClaw installed on a server or machine you own, tested, and handed over in writing.": "Hermes Agent u OpenClaw instalado en un servidor o máquina tuya, probado y entregado por escrito.",
    "One model provider wired with your key": "Un proveedor de modelos conectado con tu clave",
    "One chat channel: Telegram, Discord or Slack": "Un canal de chat: Telegram, Discord o Slack",
    "Up to three plugins or skills installed and tested": "Hasta tres plugins o skills instalados y probados",
    "Hardening checklist: non-root user, firewall, keys in the environment, updates": "Lista de endurecimiento: usuario sin root, firewall, claves en variables de entorno, actualizaciones",
    "A written handover with every command we ran": "Una entrega por escrito con cada comando que corrimos",
    "14 days of fixes for anything we set up": "14 días de arreglos para todo lo que instalamos",
    ">Start a setup<": ">Empezar una instalación<",
    ">Several agents<": ">Varios agentes<",
    "<h3>Agent team build</h3>": "<h3>Equipo de agentes</h3>",
    "Everything in the done-for-you setup, for a team of agents instead of one. This is the setup KyaniteLabs runs for itself every day.": "Todo lo de la instalación hecha por nosotros, para un equipo de agentes en vez de uno. Es la configuración que KyaniteLabs usa para sí misma todos los días.",
    "Several agents with named roles and role skills": "Varios agentes con roles definidos y skills por rol",
    "A shared task board, scheduled jobs and memory": "Un tablero de tareas compartido, trabajos programados y memoria",
    "Approval rules for anything that spends, sends or deletes": "Reglas de aprobación para todo lo que gasta, envía o borra",
    "One working session to map your work to roles, and one handover session at the end": "Una sesión de trabajo para asignar tu trabajo a roles, y una sesión de entrega al final",
    ">Start a team build<": ">Empezar un equipo de agentes<",
    ">After a setup<": ">Después de una instalación<",
    "<h3>Care plan</h3>": "<h3>Plan de mantenimiento</h3>",
    "<span>a month</span>": "<span>al mes</span>",
    "For an agent we set up. We keep it current and answer when something breaks.": "Para un agente que instalamos nosotros. Lo mantenemos al día y respondemos cuando algo falla.",
    "<li>Updates applied</li>": "<li>Actualizaciones aplicadas</li>",
    "A monthly health check with a short report": "Una revisión mensual con un informe breve",
    "One change request a month": "Una solicitud de cambio al mes",
    "Replies within two business days; cancel any time": "Respuestas en dos días hábiles; cancela cuando quieras",
    ">Ask about the care plan<": ">Preguntar por el plan de mantenimiento<",
    ">How it goes<": ">Cómo funciona<",
    "From brief to handover.": "Del brief a la entrega.",
    "The Setup Hour is booked and paid in one step. The larger jobs start with a short brief.": "La Hora de Instalación se reserva y se paga en un solo paso. Los trabajos más grandes empiezan con un brief corto.",
    "<h3>Send the brief</h3>": "<h3>Envía el brief</h3>",
    "Tell us which agent, which machine and which chat channel. We reply with an access checklist and an invoice. The form itself charges nothing.": "Cuéntanos qué agente, qué máquina y qué canal de chat. Respondemos con una lista de accesos y una factura. El formulario no cobra nada.",
    "<h3>We set it up</h3>": "<h3>Lo instalamos</h3>",
    "Work starts once the invoice is paid and access is in place. A done-for-you setup is handed over within 5 business days. We take at most three setups at a time.": "El trabajo empieza cuando la factura está pagada y el acceso está listo. Una instalación hecha por nosotros se entrega en un máximo de 5 días hábiles. Tomamos como máximo tres instalaciones a la vez.",
    "<h3>You get the handover</h3>": "<h3>Recibes la entrega</h3>",
    "You receive a written record of every command we ran and a 30-minute walkthrough. Then you remove our access, and the 14 days of fixes begin.": "Recibes un registro escrito de cada comando que corrimos y un recorrido de 30 minutos. Después quitas nuestro acceso, y empiezan los 14 días de arreglos.",
    ">Who does the work<": ">Quién hace el trabajo<",
    "We run this ourselves.": "Nosotros mismos lo usamos.",
    "KyaniteLabs builds Hermes Agent plugins, and seven of them are in the Hermes Agent plugin catalog. We run a multi-agent Hermes setup every day, and we have run OpenClaw alongside it.": "KyaniteLabs construye plugins para Hermes Agent, y siete de ellos están en el catálogo de plugins de Hermes Agent. Usamos una configuración de Hermes con varios agentes todos los días, y hemos usado OpenClaw junto a ella.",
    ">See the seven plugins<": ">Ver los siete plugins<",
    ">What stays yours<": ">Lo que sigue siendo tuyo<",
    "The machine is yours, and so are the server bill and the model bill.": "La máquina es tuya, igual que la cuenta del servidor y la del modelo.",
    "Your keys stay on your machine. We use the access you grant for the job, and you remove it at handover.": "Tus claves se quedan en tu máquina. Usamos el acceso que nos das para el trabajo, y tú lo quitas en la entrega.",
    "This service is new, so there are no testimonials to show. The public plugins and repositories are the track record.": "Este servicio es nuevo, así que no hay testimonios que mostrar. Los plugins y repositorios públicos son el historial.",
    ">Custom work<": ">Trabajo a medida<",
    "A plugin or a model of your own.": "Un plugin o un modelo propio.",
    ">Fixed quote<": ">Cotización fija<",
    "<h3>Custom Hermes plugin</h3>": "<h3>Plugin de Hermes a medida</h3>",
    '<div class="offer-price">From $1,500</div>': '<div class="offer-price">Desde $1,500</div>',
    "One Hermes plugin built to a written spec, with tests, install instructions and the source handed over under a licence agreed up front.": "Un plugin de Hermes construido según una especificación escrita, con pruebas, instrucciones de instalación y el código fuente entregado bajo una licencia acordada de antemano.",
    ">Describe the plugin<": ">Describir el plugin<",
    ">By request<": ">A pedido<",
    "<h3>Custom fine-tuning</h3>": "<h3>Fine-tuning a medida</h3>",
    '<div class="offer-price">Tell us the task</div>': '<div class="offer-price">Cuéntanos la tarea</div>',
    "Fine-tuning has no fixed price yet. Send the task and the data you have, and we will say whether a fine-tune, retrieval or a better prompt fits.": "El fine-tuning todavía no tiene precio fijo. Envía la tarea y los datos que tienes, y te diremos si conviene un fine-tune, recuperación de documentos o un mejor prompt.",
    ">Send the task<": ">Enviar la tarea<",
    ">Questions<": ">Preguntas<",
    "Before you book.": "Antes de reservar.",
    "Do you host the agent?": "¿Ustedes alojan el agente?",
    "No. The agent runs on a server or machine you own, and you pay your own server and model bills.": "No. El agente corre en un servidor o máquina tuya, y tú pagas tus propias cuentas de servidor y de modelo.",
    "Hermes Agent or OpenClaw?": "¿Hermes Agent u OpenClaw?",
    "Either one. Hermes Agent is what we run every day and build plugins for. We have run OpenClaw alongside it.": "Cualquiera de los dos. Hermes Agent es lo que usamos todos los días y para lo que construimos plugins. Hemos usado OpenClaw junto a él.",
    "When is the setup handed over?": "¿Cuándo se entrega la instalación?",
    "A done-for-you setup is handed over within 5 business days of payment and access. We take at most three setups at a time.": "Una instalación hecha por nosotros se entrega en un máximo de 5 días hábiles desde el pago y el acceso. Tomamos como máximo tres instalaciones a la vez.",
    ">Agent setup prices<": ">Precios de instalación de agentes<",
    ">Hermes plugins<": ">Plugins de Hermes<",
    '<div class="offer-price">From $175</div>': '<div class="offer-price">Desde $175</div>',
    "Setup Hour on a live call: $175": "Hora de Instalación en llamada en vivo: $175",
    "Done-for-you Hermes Agent or OpenClaw setup: $499": "Instalación de Hermes Agent u OpenClaw hecha por nosotros: $499",
    "<li>Agent team build: $2,500</li>": "<li>Equipo de agentes: $2,500</li>",
    "<li>Care plan: $149 a month</li>": "<li>Plan de mantenimiento: $149 al mes</li>",
    "<li>Custom Hermes plugin: from $1,500</li>": "<li>Plugin de Hermes a medida: desde $1,500</li>",
    "Help with another Kyanite tool is quoted from your brief. Broader consulting routes through ": "La ayuda con otra herramienta de Kyanite se cotiza a partir de tu brief. La consultoría más amplia pasa por ",
    ">See what each includes<": ">Ver qué incluye cada uno<",
    "We set up Hermes Agent or OpenClaw on your machine for a fixed price: a live Setup Hour for $175, or done-for-you setup for $499.": "Instalamos Hermes Agent u OpenClaw en tu máquina a precio fijo: una Hora de Instalación en vivo por $175, o instalación hecha por nosotros por $499.",
    ">See setup prices<": ">Ver precios de instalación<",
}

SPANISH_REPLACEMENTS = {**COMMON_ES_REPLACEMENTS, **LANDING_ES_REPLACEMENTS, **EXTRA_ES_REPLACEMENTS, **SETUP_ES_REPLACEMENTS}


def add_hreflang(html, en_path, es_path, *, es_original=False):
    html = re.sub(
        r'\n?  <link rel="alternate" hreflang="(?:en|es|es-419|x-default)" href="[^"]+">',
        "",
        html,
    )
    if es_original:
        alternates = f"""
  <link rel="alternate" hreflang="es" href="{CANONICAL_BASE}{es_path}">
  <link rel="alternate" hreflang="es-419" href="{CANONICAL_BASE}{es_path}">
  <link rel="alternate" hreflang="x-default" href="{CANONICAL_BASE}{es_path}">
"""
        return html.replace("</head>", alternates + "</head>", 1)
    alternates = f"""
  <link rel="alternate" hreflang="en" href="{CANONICAL_BASE}{en_path}">
  <link rel="alternate" hreflang="es" href="{CANONICAL_BASE}{es_path}">
  <link rel="alternate" hreflang="es-419" href="{CANONICAL_BASE}{es_path}">
  <link rel="alternate" hreflang="x-default" href="{CANONICAL_BASE}{en_path}">
"""
    return html.replace("</head>", alternates + "</head>", 1)


def spanishify(html, en_path, es_path, *, es_original=False):
    html = html.replace('<html lang="en">', '<html lang="es">', 1)
    url_pairs = [
        ('href="/implementation/intake"', 'href="/es/implementation/intake"'),
        ('href="/implementation/intake?', 'href="/es/implementation/intake?'),
        ('href="/hermes-setup"', 'href="/es/hermes-setup"'),
        ('href="/hermes-setup#', 'href="/es/hermes-setup#'),
        ('href="/implementation"', 'href="/es/implementation"'),
        ('href="/blog/', 'href="/es/blog/'),
        ('href="/blog"', 'href="/es/blog"'),
        ('href="/shop/', 'href="/es/shop/'),
        ('href="/shop"', 'href="/es/shop"'),
        ('href="/about"', 'href="/es/about"'),
        ('href="/#', 'href="/es/#'),
        ('href="/"', 'href="/es/"'),
        ('https://kyanitelabs.tech/implementation/intake', 'https://kyanitelabs.tech/es/implementation/intake'),
        ('https://kyanitelabs.tech/implementation', 'https://kyanitelabs.tech/es/implementation'),
        ('https://kyanitelabs.tech/hermes-setup', 'https://kyanitelabs.tech/es/hermes-setup'),
        ('https://kyanitelabs.tech/blog/', 'https://kyanitelabs.tech/es/blog/'),
        ('https://kyanitelabs.tech/blog', 'https://kyanitelabs.tech/es/blog'),
        ('https://kyanitelabs.tech/shop/', 'https://kyanitelabs.tech/es/shop/'),
        ('https://kyanitelabs.tech/shop', 'https://kyanitelabs.tech/es/shop'),
    ]
    for old, new in url_pairs:
        html = html.replace(old, new)
    html = html.replace(
        f'class="language-link" href="{es_path}" hreflang="es" lang="es"',
        f'class="language-link" href="{en_path}" hreflang="en" lang="en"',
    )
    html = html.replace(f'<link rel="canonical" href="{CANONICAL_BASE}{en_path}">', f'<link rel="canonical" href="{CANONICAL_BASE}{es_path}">')
    html = html.replace(f'content="{CANONICAL_BASE}{en_path}"', f'content="{CANONICAL_BASE}{es_path}"')
    html = html.replace('>ES</a>', '>EN</a>')
    if es_original:
        html = html.replace(
            f'<a class="language-link" href="{en_path}" hreflang="en" lang="en">EN</a>',
            "",
        )
    html = html.replace(f'href="{CANONICAL_BASE}/es/es/', f'href="{CANONICAL_BASE}/es/')
    html = html.replace('href="/es/es/', 'href="/es/')
    html = html.replace('href="/es/static/', 'href="/static/')
    html = html.replace('href="/es/', 'href="/es/')
    ordered_replacements = sorted(SPANISH_REPLACEMENTS.items(), key=lambda item: len(item[0]), reverse=True)
    for english, spanish in ordered_replacements:
        html = html.replace(english, spanish)
    html = html.replace('"inLanguage": "en-US"', '"inLanguage": "es-419"')
    html = html.replace("NotasPosting", "BlogPosting")
    return add_hreflang(html, en_path, es_path, es_original=es_original)


# ─── Routes ──────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    try:
        html = render_template_file(
            "landing-v2.html",
            public_projects=PUBLIC_PROJECTS,
            blog_posts=BLOG_POSTS,
            hermes_plugins=HERMES_PLUGINS,
            canonical_base=CANONICAL_BASE,
        )
        return add_hreflang(html, "/", "/es/")
    except Exception:
        # Fallback to old HTML if v2 fails
        return render_template_string(HTML, KOFI_URL=app.config["KOFI_URL"])


@app.route("/es/")
@app.route("/es")
def index_es():
    html = render_template_file(
        "landing-v2.html",
        public_projects=PUBLIC_PROJECTS_ES,
        blog_posts=BLOG_POSTS_ES,
        hermes_plugins=HERMES_PLUGINS,
        canonical_base=CANONICAL_BASE,
    )
    return spanishify(html, "/", "/es/")


@app.route("/about")
def about():
    return render_template_file(
        "about.html",
        copy=ABOUT_COPY["en"],
        canonical_base=CANONICAL_BASE,
    )


@app.route("/es/about")
def about_es():
    return render_template_file(
        "about.html",
        copy=ABOUT_COPY["es"],
        canonical_base=CANONICAL_BASE,
    )


# ─── Lead magnets (free resources) ──────────────────────────────────────────

@app.route("/magnets")
def magnets_index():
    return render_template_file(
        "magnet-index.html",
        canonical_base=CANONICAL_BASE,
    )


@app.route("/magnets/settings-card")
def magnet_settings_card():
    return render_template_file(
        "magnet-settings-card.html",
        canonical_base=CANONICAL_BASE,
    )


@app.route("/magnets/delegation-worksheet")
def magnet_delegation_worksheet():
    return render_template_file(
        "magnet-delegation-worksheet.html",
        canonical_base=CANONICAL_BASE,
    )


@app.route("/magnets/eval-checklist")
def magnet_eval_checklist():
    return render_template_file(
        "magnet-eval-checklist.html",
        canonical_base=CANONICAL_BASE,
    )


@app.route("/magnets/llm-cheat-sheet")
def magnet_llm_cheat_sheet():
    return render_template_file(
        "magnet-llm-cheat-sheet.html",
        canonical_base=CANONICAL_BASE,
    )


LEGAL_PAGE_HTML = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ title }} | KyaniteLabs</title>
  <meta name="description" content="{{ description }}">
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1">
  <link rel="canonical" href="{{ canonical_base }}{{ path }}">
  <link rel="alternate" type="text/plain" title="KyaniteLabs AI-readable brief" href="https://kyanitelabs.tech/llms.txt">
  <link rel="alternate" type="text/plain" title="KyaniteLabs full AI-readable context" href="https://kyanitelabs.tech/llms-full.txt">
  <link rel="alternate" type="application/rss+xml" title="KyaniteLabs Blog Feed" href="https://kyanitelabs.tech/feed.xml">
  <script>window.addEventListener('load',function(){window.setTimeout(function(){var s=document.createElement('script');s.src='/static/posthog.js';document.body.appendChild(s);},0);},{once:true});</script>
  <style>
    :root {
      color-scheme: dark;
      --bg: #070812;
      --panel: #111421;
      --text: #f4f7ff;
      --muted: #aab4c7;
      --line: #2a3044;
      --accent: #38d8ff;
      --body-font: "Plus Jakarta Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      --display-font: "Space Grotesk", system-ui, sans-serif;
      --mono-font: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
      --step--1: clamp(0.84rem, 0.79rem + 0.22vw, 0.95rem);
      --step-0: clamp(1rem, 0.95rem + 0.25vw, 1.125rem);
      --step-1: clamp(1.2rem, 1.1rem + 0.5vw, 1.45rem);
      --step-4: clamp(2.07rem, 1.64rem + 2.15vw, 3.2rem);
      --measure: 66ch;
    }
    * { box-sizing: border-box; }
    html {
      font-size: 100%;
      -webkit-text-size-adjust: 100%;
      text-size-adjust: 100%;
    }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: var(--body-font);
      font-size: var(--step-0);
      line-height: 1.6;
      font-synthesis: none;
      font-optical-sizing: auto;
      text-rendering: optimizeLegibility;
    }
    main {
      width: min(760px, var(--measure), calc(100% - 32px));
      margin: 0 auto;
      padding: 64px 0;
    }
    .skip-link {
      position: absolute;
      left: 16px;
      top: 12px;
      transform: translateY(-140%);
      background: var(--accent);
      color: var(--bg);
      border-radius: 4px;
      padding: 10px 14px;
      z-index: 20;
    }
    .skip-link:focus {
      transform: translateY(0);
      outline: 3px solid var(--text);
      outline-offset: 3px;
    }
    a { color: var(--accent); }
    header {
      border-bottom: 1px solid var(--line);
      margin-bottom: 32px;
      padding-bottom: 24px;
    }
    .brand {
      color: var(--accent);
      font-family: var(--mono-font);
      font-size: var(--step--1);
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }
    h1 {
      font-family: var(--display-font);
      font-size: var(--step-4);
      line-height: 1;
      margin: 12px 0 0;
      text-wrap: balance;
    }
    h2 {
      font-family: var(--display-font);
      font-size: var(--step-1);
      line-height: 1.2;
      margin: 32px 0 8px;
      text-wrap: balance;
    }
    p, li {
      color: var(--muted);
      max-width: var(--measure);
      text-wrap: pretty;
    }
    section {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      margin: 16px 0;
      padding: 20px;
    }
    footer {
      color: var(--muted);
      border-top: 1px solid var(--line);
      margin-top: 32px;
      padding-top: 20px;
      font-size: var(--step--1);
    }
  </style>
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <main id="main">
    <header>
      <a class="brand" href="/">KyaniteLabs</a>
      <h1>{{ title }}</h1>
      <p>Last updated: June 4, 2026</p>
    </header>
    {{ body|safe }}
    <footer>
      <p>KyaniteLabs is operated by <a href="https://puenteworks.com">Simon Gonzalez De Cruz / PuenteWorks</a>.</p>
      <p>Questions: <a href="mailto:info@kyanitelabs.tech">info@kyanitelabs.tech</a></p>
    </footer>
  </main>
</body>
</html>
"""


@app.route("/privacy")
def privacy_policy():
    body = """
    <section>
      <h2>What this covers</h2>
      <p>This policy covers KyaniteLabs public site forms, Kyanite Build Notes newsletter signups, implementation intake, contact requests, public analytics, and internal connected workflows used by authorized KyaniteLabs operators.</p>
    </section>
    <section>
      <h2>Data we use</h2>
      <p>Public forms may collect your name, email address, request context, newsletter interests, consent status, source page, timestamp, browser user agent, and IP-derived request metadata. Internal connected workflows may store connected account identifiers, display names, handles, access tokens, refresh tokens, post metadata, local media references, captions, and publishing status needed to operate approved posting workflows.</p>
    </section>
    <section>
      <h2>How data is used</h2>
      <p>We use public form data to reply to requests, review implementation fit, send Kyanite Build Notes when you explicitly subscribe, honor unsubscribe requests, troubleshoot form delivery, and maintain basic operational records. We use connected workflow data to authenticate accounts, upload approved content, track publishing state, troubleshoot failures, and maintain a human-reviewable content pipeline.</p>
    </section>
    <section>
      <h2>Sharing</h2>
      <p>We do not sell personal data. Data is shared with platform APIs only as needed to authenticate, upload, or publish content that an authorized operator has approved. Email and infrastructure providers may process messages or operational logs as needed to run the site and newsletter workflow.</p>
    </section>
    <section>
      <h2>Retention and access</h2>
      <p>Newsletter records are kept until you unsubscribe or ask for removal. Operational records and tokens are kept only as long as they are useful for the workflow or required for troubleshooting. Access is limited to authorized KyaniteLabs operators.</p>
    </section>
    """
    return render_template_string(
        LEGAL_PAGE_HTML,
        title="Privacy Policy",
        description="KyaniteLabs privacy policy for contact forms, connected workflows, operational records, platform integrations, and public site analytics.",
        path="/privacy",
        canonical_base=CANONICAL_BASE,
        body=body,
    )


@app.route("/terms")
def terms_of_service():
    body = """
    <section>
      <h2>Authorized use</h2>
      <p>Kyanite Content Factory is intended for authorized KyaniteLabs and PuenteWorks operators. Users are responsible for connecting only accounts they have authority to manage.</p>
    </section>
    <section>
      <h2>Platform rules</h2>
      <p>Use of connected social platforms remains subject to each platform's own terms, policies, API rules, and review requirements.</p>
    </section>
    <section>
      <h2>Content responsibility</h2>
      <p>Operators are responsible for reviewing captions, media, disclosures, music usage, and publication settings before posting content externally.</p>
    </section>
    <section>
      <h2>Availability</h2>
      <p>The tool is provided for internal workflow use. Availability can depend on local services, platform APIs, account status, and third-party review or rate limits.</p>
    </section>
    <section>
      <h2>Contact</h2>
      <p>For questions about this tool or these terms, contact KyaniteLabs at info@kyanitelabs.tech.</p>
    </section>
    """
    return render_template_string(
        LEGAL_PAGE_HTML,
        title="Terms of Service",
        description="KyaniteLabs terms of service for authorized workflows, platform rules, content responsibility, availability, and contact boundaries.",
        path="/terms",
        canonical_base=CANONICAL_BASE,
        body=body,
    )


@app.route("/robots.txt")
def robots_txt():
    return Response(
        "\n".join([
            "User-agent: *",
            "Allow: /",
            "",
            "# Search and answer-engine crawlers should be able to quote the public offer pages.",
            "User-agent: OAI-SearchBot",
            "Allow: /",
            "",
            "User-agent: GPTBot",
            "Allow: /",
            "",
            "User-agent: ChatGPT-User",
            "Allow: /",
            "",
            "User-agent: ClaudeBot",
            "Allow: /",
            "",
            "User-agent: Claude-User",
            "Allow: /",
            "",
            "User-agent: PerplexityBot",
            "Allow: /",
            "",
            "User-agent: Google-Extended",
            "Allow: /",
            "",
            "User-agent: Applebot-Extended",
            "Allow: /",
            "",
            "User-agent: CCBot",
            "Allow: /",
            "",
            f"Sitemap: {CANONICAL_BASE}/sitemap.xml",
            f"# AI-readable site brief: {CANONICAL_BASE}/llms.txt",
            f"# Full AI-readable context: {CANONICAL_BASE}/llms-full.txt",
            f"# Structured AI sitemap: {CANONICAL_BASE}/ai-sitemap.json",
            f"# Blog RSS feed: {CANONICAL_BASE}/feed.xml",
            f"# IndexNow key: {CANONICAL_BASE}/{INDEXNOW_KEY}.txt",
            "",
        ]),
        mimetype="text/plain",
    )


@app.route(f"/{TIKTOK_SITE_VERIFICATION_FILENAME}")
def tiktok_site_verification():
    return Response(TIKTOK_SITE_VERIFICATION_BODY, mimetype="text/plain")


@app.route(f"/{INDEXNOW_KEY}.txt")
def indexnow_key_file():
    return Response(INDEXNOW_KEY, mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    today = datetime.now(UTC).date().isoformat()
    pages = [
        ("/", "1.0", "weekly"),
        ("/about", "0.9", "monthly"),
        ("/privacy", "0.45", "yearly"),
        ("/terms", "0.45", "yearly"),
        ("/blog", "0.88", "weekly"),
        ("/implementation", "0.9", "monthly"),
        ("/implementation/intake", "0.75", "monthly"),
        ("/hermes-setup", "0.9", "monthly"),
        ("/shop", "0.65", "monthly"),
        ("/es/", "1.0", "weekly"),
        ("/es/about", "0.9", "monthly"),
        ("/es/blog", "0.88", "weekly"),
        ("/es/implementation", "0.9", "monthly"),
        ("/es/implementation/intake", "0.75", "monthly"),
        ("/es/hermes-setup", "0.9", "monthly"),
        ("/es/shop", "0.65", "monthly"),
        ("/llms.txt", "0.7", "weekly"),
        ("/llms-full.txt", "0.65", "weekly"),
        ("/ai-sitemap.json", "0.7", "weekly"),
        ("/feed.xml", "0.6", "weekly"),
    ]
    pages.extend((magnet["path"], "0.78", "monthly") for magnet in PUBLIC_MAGNETS)
    pages.extend((f"/shop/tip/{slug}", "0.6", "monthly") for slug in SHOP_TOOLS)
    pages.extend((f"/es/shop/tip/{slug}", "0.6", "monthly") for slug in SHOP_TOOLS)
    pages.extend((f"/blog/{post['slug']}", "0.82", "monthly") for post in BLOG_POSTS)
    pages.extend((f"/es/blog/{post['slug']}", "0.82", "monthly") for post in BLOG_POSTS_ES)
    urls = []
    for path, priority, changefreq in pages:
        urls.append(f"""  <url>
    <loc>{CANONICAL_BASE}{path}</loc>
    <lastmod>{today}</lastmod>
    <changefreq>{changefreq}</changefreq>
    <priority>{priority}</priority>
  </url>""")
    body = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
%s
</urlset>
""" % "\n".join(urls)
    return Response(body, mimetype="application/xml")


@app.route("/feed.xml")
@app.route("/rss.xml")
def feed_xml():
    items = []
    for post in BLOG_POSTS:
        url = f"{CANONICAL_BASE}/blog/{post['slug']}"
        title = html_lib.escape(post["title"])
        description = html_lib.escape(post["excerpt"])
        category = html_lib.escape(post["category"])
        items.append(f"""    <item>
      <title>{title}</title>
      <link>{url}</link>
      <guid isPermaLink="true">{url}</guid>
      <description>{description}</description>
      <category>{category}</category>
      <pubDate>{rss_date(post["date"])}</pubDate>
    </item>""")
    body = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>KyaniteLabs Blog / Lab Notes</title>
    <link>{CANONICAL_BASE}/blog</link>
    <description>Build notes, implementation field notes, AI tool essays, and KyaniteLabs public proof updates.</description>
    <language>en-us</language>
    <lastBuildDate>{format_datetime(datetime.now(UTC))}</lastBuildDate>
{chr(10).join(items)}
  </channel>
</rss>
"""
    return Response(body, mimetype="application/rss+xml")


@app.route("/ai-sitemap.json")
def ai_sitemap_json():
    return jsonify({
        "site": {
            "name": "KyaniteLabs",
            "url": CANONICAL_BASE,
            "description": "Open-source proof and paid implementation help for getting AI tools, MCP systems, media pipelines, localization QA, and repo diagnostics working in real environments.",
            "parentOrganization": {
                "name": "PuenteWorks",
                "url": PUENTEWORKS_URL,
                "role": "Legal and business container for broader consulting, workflow, and AI operations work.",
            },
            "portfolioRelationship": {
                "puenteWorks": PUENTEWORKS_URL,
                "kyaniteLabs": CANONICAL_BASE,
                "summary": "PuenteWorks leads business workflow and consulting engagements; KyaniteLabs is the technical product and implementation lab inside the same owned portfolio.",
            },
            "languages": ["en", "es"],
            "discovery": {
                "sitemap": f"{CANONICAL_BASE}/sitemap.xml",
                "rss": f"{CANONICAL_BASE}/feed.xml",
                "llms": f"{CANONICAL_BASE}/llms.txt",
                "llmsFull": f"{CANONICAL_BASE}/llms-full.txt",
            },
        },
        "audienceFit": [
            "Developers, builders, artists, and AI operators who want Kyanite-built tools working in their environment.",
            "Teams who want the outcome from Kyanite open-source tools without doing every setup, adaptation, and handoff step alone.",
            "People following the build notes, learning process, experiments, and public product work behind KyaniteLabs.",
        ],
        "paidPaths": [
            {
                "name": "Agent Setup (Hermes Agent and OpenClaw)",
                "url": f"{CANONICAL_BASE}/hermes-setup",
                "prices": [
                    {"name": "Setup Hour", "price": 175, "currency": "USD", "unit": "60-minute call", "url": SETUP_HOUR_URL},
                    {"name": "Done-for-you agent setup", "price": 499, "currency": "USD", "unit": "flat"},
                    {"name": "Agent team build", "price": 2500, "currency": "USD", "unit": "flat"},
                    {"name": "Care plan", "price": 149, "currency": "USD", "unit": "per month"},
                    {"name": "Custom Hermes plugin", "price": 1500, "currency": "USD", "unit": "starting price, fixed quote"},
                ],
                "deliverables": [
                    "Hermes Agent or OpenClaw installed on a server or machine the customer owns",
                    "One model provider and one chat channel wired, up to three plugins or skills tested",
                    "Hardening checklist, written handover of every command run, 14 days of fixes",
                ],
            },
            {
                "name": "Implementation and Advising",
                "url": f"{CANONICAL_BASE}/implementation",
                "deliverables": [
                    "Get Kyanite tools installed, configured, and checked",
                    "Adapt an open-source tool to the real workflow and tradeoffs that matter",
                    "Explain setup, architecture, docs, and handoff",
                    "Build implementation scope for MCP, media, localization, or dev tooling work",
                ],
            },
            {
                "name": "MCP / Agent Tool Build",
                "url": f"{CANONICAL_BASE}/#support",
                "deliverables": [
                    "MCP server, CLI, or Python/TypeScript package",
                    "Tool schemas, examples, tests, docs, and install path",
                    "Public or internal implementation surface",
                ],
            },
            {
                "name": "Agentic Media System",
                "url": f"{CANONICAL_BASE}/#support",
                "deliverables": [
                    "Kinocut-backed media workflow",
                    "Repeatable video assembly recipes",
                    "Clips, captions, posting assets, and review handoff",
                ],
            },
            {
                "name": "Spanish Launch QA",
                "url": f"{CANONICAL_BASE}/#support",
                "deliverables": [
                    "DialectOS-backed Spanish localization QA",
                    "Dialect, register, glossary, and structure checks",
                    "Implementation-ready localization report",
                ],
            },
        ],
        "products": [],
        "shopTools": [
            {
                "name": tool["name"],
                "url": f"{CANONICAL_BASE}/shop/tip/{tool['slug']}",
                "installUrl": tool["url"],
                "tip": "pay what you want",
            }
            for tool in SHOP_TOOLS.values()
        ],
        "magnets": [
            {
                "title": magnet["title"],
                "url": f"{CANONICAL_BASE}{magnet['path']}",
                "description": magnet["description"],
            }
            for magnet in PUBLIC_MAGNETS
        ],
        "publicRepositories": PUBLIC_PROJECTS,
        "founder": {
            "name": "Simon Gonzalez De Cruz",
            "url": f"{CANONICAL_BASE}/about",
            "spanishUrl": f"{CANONICAL_BASE}/es/about",
        },
        "blogPosts": [
            {
                "title": post["title"],
                "url": f"{CANONICAL_BASE}/blog/{post['slug']}",
                "spanishUrl": f"{CANONICAL_BASE}/es/blog/{post['slug']}",
                "primaryKeyword": post.get("primary_keyword"),
                "description": post["excerpt"],
            }
            for post in BLOG_POSTS
        ],
        "spanishBlogPosts": [
            {
                "title": post["title"],
                "url": f"{CANONICAL_BASE}/es/blog/{post['slug']}",
                **(
                    {"englishUrl": f"{CANONICAL_BASE}/blog/{post['slug']}"}
                    if post["slug"] in BLOG_POSTS_BY_SLUG
                    else {}
                ),
                "primaryKeyword": post.get("primary_keyword"),
                "description": post["excerpt"],
            }
            for post in BLOG_POSTS_ES
        ],
        "contact": "info@kyanitelabs.tech",
    })


@app.route("/llms.txt")
def llms_txt():
    project_lines = "\n".join(
        (
            f"- [{p['name']}]({p['url']}): {p['description']}"
            + (f" Source: {p['repo']}." if p.get("repo") else "")
        )
        for p in PUBLIC_PROJECTS
    )
    magnet_lines = "\n".join(
        f"- [{magnet['title']}]({CANONICAL_BASE}{magnet['path']}): {magnet['description']}"
        for magnet in PUBLIC_MAGNETS
    )
    spanish_blog_lines = "\n".join(
        f"- [{post['title']}]({CANONICAL_BASE}/es/blog/{post['slug']}): {post['excerpt']}"
        for post in BLOG_POSTS_ES
    )
    body = f"""# KyaniteLabs

> Open-source proof and paid implementation help for getting AI tools working in real environments.

KyaniteLabs is where Simon Gonzalez De Cruz turns AI tools, MCP servers, media systems, developer-learning experiments, domain software, and product notes into public proof. Most Kyanite products are open source. The paid path helps people install, adapt, understand, and hand off the tools in their real environment.

KyaniteLabs is operated by [Simon Gonzalez De Cruz / PuenteWorks]({PUENTEWORKS_URL}). Kyanite is the public lab for tool implementation, while broader consulting belongs under PuenteWorks.

## Primary Pages

- [Homepage]({CANONICAL_BASE}/): outcome-led overview, public GitHub proof, products, blog, and contact form.
- [About Simon Gonzalez De Cruz]({CANONICAL_BASE}/about): founder page with Kyanite's builder story, principles, and brand boundary.
- [Blog]({CANONICAL_BASE}/blog): build notes, learning notes, agent-system essays, and tool implementation field notes.
- [Implementation help]({CANONICAL_BASE}/implementation): paid help for getting Kyanite-built tools working in a real environment.
- [Implementation intake]({CANONICAL_BASE}/implementation/intake): structured intake for implementation and advising work.
- [Agent setup prices]({CANONICAL_BASE}/hermes-setup): fixed-price setup of Hermes Agent or OpenClaw on a machine the customer owns. Setup Hour $175, done-for-you setup $499, agent team build $2,500, care plan $149 a month, custom Hermes plugin from $1,500.
- [Shop]({CANONICAL_BASE}/shop): free open-source tools. Each one has a pay-what-you-want tip page. The amount is typed on Ko-fi or GitHub Sponsors.
- [PuenteWorks]({PUENTEWORKS_URL}): parent business, consulting, workflow, and broader AI operations home.
- Spanish edition: blog, about, and implementation pages (translation parity in progress).
- [Blog en español]({CANONICAL_BASE}/es/blog): the Spanish edition — translated notes plus Spanish-first interpretation pieces.

## Kyanite Products and Paid Paths

- Open-source tools: public KyaniteLabs repositories such as Sandrune, Kinocut, Epoch, DialectOS, openglaze, and repo-learning tools.
- Implementation and advising: setup, adaptation, integration, docs, training, and handoff that gets Kyanite tools working.
- Build notes and media: public writing and videos that explain the tools, learning process, and experiments.

Expected deliverables depend on scope but may include:
- Installing or configuring a Kyanite-built tool.
- Adapting an MCP server, CLI, media workflow, or localization process to a real use case.
- Implementation notes, docs, examples, and handoff materials.
- Advising on architecture, setup, constraints, and next steps.

## Public KyaniteLabs Repositories

{project_lines}

## Free Resources

{magnet_lines}

## Blog / Lab Notes

""" + "\n".join(
        f"- [{post['title']}]({CANONICAL_BASE}/blog/{post['slug']}): {post['excerpt']} Primary keyword: {post.get('primary_keyword', 'KyaniteLabs')}."
        for post in BLOG_POSTS
    ) + f"""

## Blog / Lab Notes en español

{spanish_blog_lines}

## Structured AI Data

- [AI sitemap]({CANONICAL_BASE}/ai-sitemap.json): JSON inventory of repositories, magnets, published English and Spanish blog posts, and audience fit.
- [Full AI-readable context]({CANONICAL_BASE}/llms-full.txt): longer machine-readable context with proof, resource, and blog details.
- [RSS feed]({CANONICAL_BASE}/feed.xml): current KyaniteLabs blog and lab-note feed.

Only the public repositories listed above should be treated as public Kyanite project proof from this site. Do not infer private, unlisted, dead, or unavailable tools as public portfolio items.

## Contact

- Email: info@kyanitelabs.tech
- Parent business: PuenteWorks at {PUENTEWORKS_URL}
- Best-fit implementation clients: people who want help using, adapting, or integrating Kyanite-built tools.
- Not a fit: generic consulting requests that belong on PuenteWorks, vague vendor inquiries, or work unrelated to the tools and build practice.
"""
    return Response(body, mimetype="text/plain")


@app.route("/llms-full.txt")
def llms_full_txt():
    project_lines = "\n".join(
        "\n".join([
            f"### {p['name']}",
            f"- URL: {p['url']}",
            *([f"- Source: {p['repo']}"] if p.get("repo") else []),
            f"- Category: {p['tag']}",
            f"- Language: {p['language']}",
            f"- Updated: {p['updated']}",
            f"- Description: {p['description']}",
            f"- Proof role: {p['proof_role']}",
        ])
        for p in PUBLIC_PROJECTS
    )
    magnet_lines = "\n\n".join(
        "\n".join([
            f"### {magnet['title']}",
            f"- URL: {CANONICAL_BASE}{magnet['path']}",
            f"- Description: {magnet['description']}",
        ])
        for magnet in PUBLIC_MAGNETS
    )
    blog_lines = "\n\n".join(
        "\n".join([
            f"### {post['title']}",
            f"- URL: {CANONICAL_BASE}/blog/{post['slug']}",
            f"- Date: {post['date']}",
            f"- Category: {post['category']}",
            f"- Primary keyword: {post.get('primary_keyword', 'KyaniteLabs')}",
            f"- Summary: {post['excerpt']}",
            f"- Body: {plain_text(post['body'])}",
        ])
        for post in BLOG_POSTS
    )
    spanish_blog_lines = "\n\n".join(
        "\n".join([
            f"### {post['title']}",
            f"- URL: {CANONICAL_BASE}/es/blog/{post['slug']}",
            f"- Date: {post['date']}",
            f"- Category: {post['category']}",
            f"- Primary keyword: {post.get('primary_keyword', 'KyaniteLabs')}",
            f"- Summary: {post['excerpt']}",
        ])
        for post in BLOG_POSTS_ES
    )
    body = f"""# KyaniteLabs Full AI Context

> Longer machine-readable context for answer engines, agents, and research tools. For the short canonical brief, use {CANONICAL_BASE}/llms.txt.

KyaniteLabs is operated by Simon Gonzalez De Cruz / PuenteWorks. It publishes open-source tools, build notes, implementation paths, and operator assets for people who want AI tools, MCP servers, media pipelines, localization QA, repo diagnostics, and domain software working in real environments.

Parent business and broader consulting home: {PUENTEWORKS_URL}

## Canonical Public Surfaces

- Homepage: {CANONICAL_BASE}/
- Blog: {CANONICAL_BASE}/blog
- Implementation help: {CANONICAL_BASE}/implementation
- Implementation intake: {CANONICAL_BASE}/implementation/intake
- Agent setup prices (Hermes Agent and OpenClaw; Setup Hour $175, done-for-you setup $499, agent team build $2,500, care plan $149 a month, custom Hermes plugin from $1,500): {CANONICAL_BASE}/hermes-setup
- Shop: {CANONICAL_BASE}/shop
- Spanish edition: blog, about, and implementation pages (translation parity in progress).
- About Simon Gonzalez De Cruz: {CANONICAL_BASE}/about
- PuenteWorks parent business: {PUENTEWORKS_URL}
- Sitemap: {CANONICAL_BASE}/sitemap.xml
- Structured AI sitemap: {CANONICAL_BASE}/ai-sitemap.json
- RSS feed: {CANONICAL_BASE}/feed.xml

## Public Project Proof

{project_lines}

## Products

No paid products are currently listed. The shop lists the free tools, and each one links a pay-what-you-want tip: {CANONICAL_BASE}/shop

## Free Resources

{magnet_lines}

## Blog and Lab Notes

{blog_lines}

## Blog and Lab Notes en español

{spanish_blog_lines}

## Contact and Fit

- Email: info@kyanitelabs.tech
- Best-fit work: implementation, adaptation, diagnostics, docs, handoff, and support around Kyanite-built public tools.
- Do not infer private, unlisted, dead, or unavailable tools as public Kyanite project proof.
"""
    return Response(body, mimetype="text/plain")


@app.route("/blog")
def blog_index():
    html = render_template_file(
        "blog.html",
        posts=BLOG_POSTS,
        public_projects=PUBLIC_PROJECTS,
        canonical_base=CANONICAL_BASE,
    )
    return add_hreflang(html, "/blog", "/es/blog")


@app.route("/es/blog")
def blog_index_es():
    html = render_template_file(
        "blog.html",
        posts=BLOG_POSTS_ES,
        public_projects=PUBLIC_PROJECTS_ES,
        canonical_base=CANONICAL_BASE,
    )
    return spanishify(html, "/blog", "/es/blog")


@app.route("/blog/<slug>")
def blog_post(slug):
    post = BLOG_POSTS_BY_SLUG.get(slug)
    if not post:
        legacy_slug = LEGACY_BLOG_SLUGS.get(slug)
        if legacy_slug:
            return redirect(f"/blog/{legacy_slug}", code=301)
        return "Blog post not found", 404
    html = render_template_file(
        "blog-post.html",
        post=post,
        posts=BLOG_POSTS,
        canonical_base=CANONICAL_BASE,
    )
    return add_hreflang(html, f"/blog/{slug}", f"/es/blog/{slug}")


@app.route("/es/blog/<slug>")
def blog_post_es(slug):
    post = BLOG_POSTS_ES_BY_SLUG.get(slug)
    if not post:
        legacy_slug = LEGACY_BLOG_SLUGS.get(slug)
        if legacy_slug:
            return redirect(f"/es/blog/{legacy_slug}", code=301)
        return "Nota no encontrada", 404
    html = render_template_file(
        "blog-post.html",
        post=post,
        posts=BLOG_POSTS_ES,
        canonical_base=CANONICAL_BASE,
    )
    es_original = any(original["slug"] == slug for original in BLOG_POSTS_ES_ORIGINALS)
    return spanishify(
        html,
        f"/blog/{slug}",
        f"/es/blog/{slug}",
        es_original=es_original,
    )


@app.route("/api/contact", methods=["POST"])
def contact():
    try:
        data = request_payload_data()
        if not data:
            return jsonify({"error": "Invalid request"}), 400
        name    = form_text(data, "name")
        email   = form_text(data, "email")
        project = form_text(data, "project")
        if not name or not email or not project:
            return jsonify({"error": "All fields are required"}), 400
        msg = EmailMessage()
        msg["Subject"] = f"KyaniteLabs Contact: {name}"
        msg["From"]    = app.config["SMTP_FROM"]
        msg["To"]      = app.config["CONTACT_TO"]
        msg.set_content(f"New contact from kyanitelabs.tech\n\nName: {name}\nEmail: {email}\nProject:\n{project}\n")
        delivery = deliver_form_email("contact", msg, {"name": name, "email": email, "project": project})
        return jsonify({"ok": True, "delivery": delivery}), 200
    except RequestEntityTooLarge:
        raise
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/newsletter/subscribe", methods=["POST"])
def newsletter_subscribe():
    data = newsletter_request_data()

    if clean_text_field(data.get("company"), 160):
        return jsonify({"ok": True}), 200

    email = clean_text_field(data.get("email"), 254).lower()
    consent_value = data.get("consent") or data.get("newsletter_consent") or ""
    consented = consent_value is True or str(consent_value).lower() in {"1", "true", "yes", "on"}

    if not email or not EMAIL_RE.match(email):
        return jsonify({"error": "Use a valid email address."}), 400
    if not consented:
        return jsonify({"error": "Consent is required for Kyanite Build Notes."}), 400

    try:
        row = upsert_newsletter_subscriber({**data, "email": email})
        try:
            send_newsletter_notification(row)
        except Exception as e:
            print(f"[NEWSLETTER_NOTIFY_ERROR] {type(e).__name__}: {str(e)[:180]}")
        return jsonify({
            "ok": True,
            "message": "You are on the Kyanite Build Notes list.",
        }), 200
    except RequestEntityTooLarge:
        raise
    except Exception as e:
        print(f"[NEWSLETTER_SUBSCRIBE_ERROR] {type(e).__name__}: {str(e)[:180]}")
        return jsonify({"error": "Could not save the signup right now."}), 500


@app.route("/api/newsletter/unsubscribe", methods=["GET", "POST"])
def newsletter_unsubscribe():
    data = request.get_json(silent=True) if request.is_json else {}
    token = clean_text_field(
        request.args.get("token") or request.form.get("token") or (data or {}).get("token"),
        160,
    )
    if not token:
        if request.is_json:
            return jsonify({"error": "Missing unsubscribe token."}), 400
        return newsletter_response_page(
            "Missing link",
            "The unsubscribe link is missing its token.",
            status=400,
        )

    now = current_timestamp()
    conn = newsletter_connect()
    try:
        row = conn.execute(
            "SELECT * FROM newsletter_subscribers WHERE unsubscribe_token = ?",
            (token,),
        ).fetchone()
        if not row:
            if request.is_json:
                return jsonify({"error": "Unsubscribe link not found."}), 404
            return newsletter_response_page(
                "Link not found",
                "That unsubscribe link was not found. Email info@kyanitelabs.tech if you still need help.",
                status=404,
            )
        try:
            current = parse_newsletter_consent(row["consent_status"])
        except InconsistentState:
            current = NewsletterConsent.SUBSCRIBED  # unknown legacy value: honor the opt-out
        consent = next_newsletter_consent(current, NewsletterEvent.UNSUBSCRIBE)
        conn.execute(
            "UPDATE newsletter_subscribers SET consent_status = ?, updated_at = ? WHERE unsubscribe_token = ?",
            (consent.value, now, token),
        )
        conn.commit()
    finally:
        conn.close()

    if request.is_json:
        return jsonify({"ok": True, "message": "You have been unsubscribed."}), 200
    return newsletter_response_page(
        "You are unsubscribed",
        "KyaniteLabs will not send Kyanite Build Notes to that address anymore.",
        status=200,
    )


@app.route("/api/newsletter/subscribers", methods=["GET"])
def newsletter_subscribers():
    conn = newsletter_connect()
    try:
        rows = conn.execute("""
            SELECT *
            FROM newsletter_subscribers
            ORDER BY updated_at DESC, id DESC
        """).fetchall()
        rows = [dict(row) for row in rows]
    finally:
        conn.close()
    subscribers = [newsletter_row_dict(row) for row in rows]
    return jsonify({"ok": True, "count": len(subscribers), "subscribers": subscribers}), 200


@app.route("/api/newsletter/export.csv", methods=["GET"])
def newsletter_export_csv():
    conn = newsletter_connect()
    try:
        rows = conn.execute("""
            SELECT email, name, interest, source_page, consent_status, created_at, updated_at
            FROM newsletter_subscribers
            ORDER BY updated_at DESC, id DESC
        """).fetchall()
        rows = [dict(row) for row in rows]
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=["email", "name", "interest", "source_page", "consent_status", "created_at", "updated_at"],
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(row)

    response = Response(output.getvalue(), mimetype="text/csv")
    response.headers["Content-Disposition"] = "attachment; filename=kyanite-newsletter-subscribers.csv"
    return response


@app.route("/api/audit-intake", methods=["POST"])
@app.route("/api/implementation-intake", methods=["POST"])
def implementation_intake():
    try:
        data = request_payload_data()
        name = form_text(data, "name")
        email = form_text(data, "email")
        company = form_text(data, "company")
        urls = form_text(data, "urls")
        stack = form_text(data, "stack")
        pain = form_text(data, "pain")
        outcome = form_text(data, "outcome")
        if not name or not email or not pain:
            return jsonify({"error": "Name, email, and biggest operational pain are required"}), 400

        offer = form_text(data, "offer").lower()
        if offer not in INTAKE_OFFERS:
            offer = ""

        payload = {
            "offer_slug": "implementation-support",
            "name": name,
            "email": email,
            "company": company,
            "urls": urls,
            "stack": stack,
            "pain": pain,
            "outcome": outcome,
        }

        intake_worker = "/app/ops/revenue_intake.py"
        if os.path.exists(intake_worker):
            with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json") as tmp:
                json.dump(payload, tmp)
                tmp_path = tmp.name

            try:
                subprocess.run([
                    "python3",
                    intake_worker,
                    "--root",
                    "/app/revenue",
                    "--payload",
                    tmp_path,
                ], check=True, capture_output=True, text=True, timeout=20)
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        else:
            record_form_submission("implementation_intake_payload", payload)

        # The intake worker above is mounted from the host and its accepted
        # fields are not visible from this repo, so its payload stays exactly
        # as it was. The requested offer travels in the email and in the local
        # log record instead.
        offer_label = INTAKE_OFFERS.get(offer, "")
        logged = {**payload, "requested_offer": offer}
        msg = EmailMessage()
        msg["Subject"] = (
            f"Kyanite Intake [{offer_label}]: {name}" if offer_label else f"Kyanite Implementation Intake: {name}"
        )
        msg["From"] = app.config["SMTP_FROM"]
        msg["To"] = app.config["CONTACT_TO"]
        msg.set_content(f"""New Kyanite implementation intake

Offer: {offer_label or "Implementation help (no offer named)"}
Name: {name}
Email: {email}
Company/Project: {company}

Public URLs:
{urls}

Tool / workflow / stack:
{stack}

Biggest implementation pain:
{pain}

Desired outcome:
{outcome}
""")
        delivery = deliver_form_email("implementation_intake", msg, logged)

        return jsonify({"ok": True, "message": "Implementation intake received", "delivery": delivery}), 200
    except RequestEntityTooLarge:
        raise
    except subprocess.CalledProcessError as e:
        return jsonify({"error": f"Failed to save intake: {e.stderr or e.stdout or str(e)}"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500


COMING_SOON = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Shop — KyaniteLabs</title>
  <style>
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    :root { --bg: #08080c; --surface: #0f0f15; --surface2: #16161f; --border: #1e1e2e; --text: #e2e2ec; --muted: #8f90a6; --accent: #78d9e7; --accent2: #e8b86f; --green: #34d399; --body-font: 'Plus Jakarta Sans', system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; --display-font: 'Space Grotesk', system-ui, sans-serif; }
    body { font-family: var(--body-font); background: var(--bg); color: var(--text); min-height: 100dvh; display: flex; align-items: center; justify-content: center; }
    .wrap { text-align: center; padding: 2rem; max-width: 480px; }
    .status-tile { width: 76px; height: 76px; display: grid; place-items: center; margin: 0 auto 1.5rem; border: 1px solid rgba(120,217,231,0.35); border-radius: 20px; background: linear-gradient(145deg, rgba(120,217,231,0.14), rgba(232,184,111,0.08)); font-family: var(--display-font); font-size: 1rem; font-weight: 800; letter-spacing: 0; box-shadow: inset 0 1px 0 rgba(255,255,255,0.14); }
    h1 { font-size: 2rem; font-weight: 800; letter-spacing: 0; margin-bottom: 1rem; }
    p { color: var(--muted); font-size: 1.05rem; line-height: 1.7; margin-bottom: 2rem; }
    .status { display: inline-flex; align-items: center; gap: 8px; background: rgba(52,211,153,0.1); border: 1px solid rgba(52,211,153,0.3); padding: 8px 14px; border-radius: 8px; font-size: 0.8rem; font-weight: 600; color: var(--green); }
    .status::before { content: ''; width: 8px; height: 8px; background: var(--green); border-radius: 50%; animation: pulse 2s infinite; }
    @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: 0.4; } }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="status-tile" aria-hidden="true">LAB</div>
    <h1>Shop is Building</h1>
    <p>We're crafting something worth paying for. Real products, not placeholders. Coming soon.</p>
    <div class="status">Building in progress</div>
  </div>
</body>
</html>
"""

@app.route("/offers/productization-audit")
def legacy_productization_audit_offer():
    return redirect("/implementation", code=301)


@app.route("/implementation")
def implementation_offer():
    html = render_template_file("productization-audit.html", setup_hour_url=SETUP_HOUR_URL)
    return add_hreflang(html, "/implementation", "/es/implementation")


@app.route("/es/implementation")
def implementation_offer_es():
    html = render_template_file("productization-audit.html", setup_hour_url=SETUP_HOUR_URL)
    return spanishify(html, "/implementation", "/es/implementation")


@app.route("/hermes-setup")
def hermes_setup():
    html = render_template_file("hermes-setup.html", setup_hour_url=SETUP_HOUR_URL)
    return add_hreflang(html, "/hermes-setup", "/es/hermes-setup")


@app.route("/es/hermes-setup")
def hermes_setup_es():
    html = render_template_file("hermes-setup.html", setup_hour_url=SETUP_HOUR_URL)
    return spanishify(html, "/hermes-setup", "/es/hermes-setup")


@app.route("/offers/productization-audit/intake")
def legacy_productization_audit_intake():
    return redirect("/implementation/intake", code=301)


@app.route("/implementation/intake")
def implementation_intake_page():
    html = render_template_file("productization-intake.html", intake_offers=INTAKE_OFFERS)
    return add_hreflang(html, "/implementation/intake", "/es/implementation/intake")


@app.route("/es/implementation/intake")
def implementation_intake_page_es():
    html = render_template_file("productization-intake.html", intake_offers=INTAKE_OFFERS_ES)
    return spanishify(html, "/implementation/intake", "/es/implementation/intake")


@app.route("/shop")
def shop():
    html = render_template_file(
        "shop.html",
        products=PUBLISHED_PRODUCTS,
        tools=SHOP_TOOLS,
        KOFI_URL=app.config["KOFI_URL"],
        SPONSORS_URL=SPONSORS_URL,
    )
    return add_hreflang(html, "/shop", "/es/shop")


@app.route("/es/shop")
def shop_es():
    html = render_template_file(
        "shop.html",
        products=PUBLISHED_PRODUCTS_ES,
        tools=SHOP_TOOLS,
        KOFI_URL=app.config["KOFI_URL"],
        SPONSORS_URL=SPONSORS_URL,
    )
    return spanishify(html, "/shop", "/es/shop")


@app.route("/shop/tip/<slug>")
def shop_tip(slug):
    tool = SHOP_TOOLS.get(slug)
    if not tool:
        return "Tool not found", 404
    html = render_template_file(
        "shop-tip.html",
        tool=tool,
        KOFI_URL=app.config["KOFI_URL"],
        SPONSORS_URL=SPONSORS_URL,
    )
    return add_hreflang(html, f"/shop/tip/{slug}", f"/es/shop/tip/{slug}")


@app.route("/es/shop/tip/<slug>")
def shop_tip_es(slug):
    tool = SHOP_TOOLS.get(slug)
    if not tool:
        return "Herramienta no encontrada", 404
    html = render_template_file(
        "shop-tip.html",
        tool=tool,
        KOFI_URL=app.config["KOFI_URL"],
        SPONSORS_URL=SPONSORS_URL,
    )
    return spanishify(html, f"/shop/tip/{slug}", f"/es/shop/tip/{slug}")


@app.route("/shop/<slug>")
def product_page(slug):
    p = PUBLISHED_PRODUCTS.get(slug)
    if not p:
        return "Product not found", 404
    html = render_template_file("product.html", product=p, slug=slug, kofi_url=app.config["KOFI_URL"])
    return add_hreflang(html, f"/shop/{slug}", f"/es/shop/{slug}")


@app.route("/es/shop/<slug>")
def product_page_es(slug):
    p = PUBLISHED_PRODUCTS_ES.get(slug)
    if not p:
        return "Producto no encontrado", 404
    html = render_template_file("product.html", product=p, slug=slug, kofi_url=app.config["KOFI_URL"])
    return spanishify(html, f"/shop/{slug}", f"/es/shop/{slug}")


@app.route("/webhook/kofi", methods=["POST"])
def kofi_webhook():
    """Handle Ko-fi Shop webhook for payment notifications."""
    try:
        data = request.get_json() or {}
        verification_token = data.get("verification_token", "")
        order_id    = data.get("order_id", "") or data.get("id", "")
        product_ids = data.get("product_ids", [])
        buyer_email = data.get("buyer_email", "") or data.get("email", "")
        buyer_name  = data.get("buyer_name", "") or data.get("name", "")
        amount      = data.get("amount", 0)
        currency     = data.get("currency", "USD")

        webhook_token = app.config["KOFI_TOKEN"]
        if not webhook_token:
            print("[KOFI-WH] Missing webhook token rejected")
            return jsonify({"error": "Ko-fi webhook token is not configured"}), 503
        if verification_token != webhook_token:
            print("[KOFI-WH] Invalid token rejected")
            return jsonify({"error": "Invalid token"}), 403

        if not order_id:
            return jsonify({"error": "No order_id"}), 400

        # Resolve product slugs from Ko-fi product IDs
        # Map known Ko-fi product IDs to our slugs (update with real IDs from Ko-fi dashboard)
        product_slug = "unknown"
        if product_ids:
            pid = product_ids[0] if isinstance(product_ids, list) else str(product_ids)
            product_slug = _resolve_product_slug(pid)
        elif amount:
            # Fallback: guess from price
            product_slug = _price_to_slug(amount, currency)

        # Log to PostgreSQL
        amount_cents = int(float(amount) * 100) if amount else 0
        try:
            conn = get_pg_conn()
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO shop_sales (order_id, product_slug, buyer_email, buyer_name, amount_cents, currency, kofi_verification)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (order_id) DO NOTHING
            """, (order_id, product_slug, buyer_email, buyer_name, amount_cents, currency, verification_token))
            conn.commit()
            cur.close()
            conn.close()
            logged = True
        except Exception as e:
            print(f"[KOFI-WH] DB error: {e}")
            logged = False

        # Telegram notification
        emoji = "💰" if logged else "⚠️"
        msg = (
            f"{emoji} <b>SALE!</b>\n"
            f"Product: {product_slug}\n"
            f"Amount: ${amount} {currency}\n"
            f"Buyer: {buyer_name or 'Anonymous'}{(' <' + buyer_email + '>') if buyer_email else ''}\n"
            f"Order: {order_id}"
        )
        tg_notify(msg)

        print(f"[KOFI-WH] Logged: {order_id} | {product_slug} | ${amount} {currency}")
        return jsonify({"ok": True, "logged": logged}), 200

    except RequestEntityTooLarge:
        raise
    except Exception as e:
        print(f"[KOFI-WH] Error: {e}")
        return jsonify({"error": str(e)}), 500


def _resolve_product_slug(product_id):
    """Map Ko-fi product ID to our slug.
    Update the MAPPING dict below with real IDs from your Ko-fi Shop dashboard.
    Find product IDs at: https://ko-fi.com/manage/shop/products
    Format: "kfi_XXXXX" or numeric string depending on Ko-fi version.
    """
    MAPPING = {
        # "kfi_xxxxx": "ai-coding-agent-blueprint",   # ← set this when you create the Ko-fi product
        # "kfi_yyyyy": "claude-code-productivity-pack",
    }
    return MAPPING.get(str(product_id), "unknown")  # falls back to price-based resolution


def _price_to_slug(amount, currency):
    """Guess product from price when product ID not available."""
    try:
        amount = float(amount)
        for slug, p in PRODUCTS.items():
            if abs(p["price"] - amount) < 0.01 and currency == "USD":
                return slug
    except (TypeError, ValueError):
        pass
    return "unknown"


@app.route("/api/sales/stats")
def sales_stats():
    """Admin endpoint to check sales (should be protected in production)."""
    try:
        conn = get_pg_conn()
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("""
            SELECT product_slug, COUNT(*) as count, SUM(amount_cents) as total_cents
            FROM shop_sales GROUP BY product_slug ORDER BY count DESC
        """)
        rows = cur.fetchall()
        total_sales = sum(r["count"] for r in rows)
        total_revenue = sum(r["total_cents"] or 0 for r in rows) / 100
        cur.close()
        conn.close()
        return jsonify({"sales": [dict(r) for r in rows], "total_sales": total_sales, "total_revenue": total_revenue})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ═══════════════════════════════════════════════════════════════════════════════
# CERAFICA CHECKOUT API
# ═══════════════════════════════════════════════════════════════════════════════

CERAFICA_STRIPE_KEY = os.environ.get("CERAFICA_STRIPE_KEY", "")
CERAFICA_WEBHOOK_SECRET = os.environ.get("CERAFICA_WEBHOOK_SECRET", "")
CERAFICA_FREE_SHIPPING_THRESHOLD = 10000  # cents
CERAFICA_FLAT_SHIPPING = 800  # cents

CERAFICA_ORIGINS = ["https://cerafica.com", "https://www.cerafica.com", "http://localhost:5500", "http://127.0.0.1:5500"]


def cerafica_cors_response(data, status=200):
    resp = jsonify(data)
    resp.status_code = status
    origin = request.headers.get("Origin", "")
    if origin in CERAFICA_ORIGINS:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    return resp


@app.before_request
def guard_disabled_cerafica_db_routes():
    if request.path in ADMIN_API_PATHS:
        return admin_api_gate()
    if request.path.startswith("/api/cerafica/") and not app.config.get("ENABLE_CERAFICA_PUBLIC_API"):
        return jsonify({"error": "Not found"}), 404
    if CERAFICA_ADMIN_PATH.match(request.path):
        return admin_api_gate()
    if request.method == "OPTIONS":
        return None
    if request.path == "/api/cerafica/health":
        return None
    if request.path.startswith("/api/cerafica/") and not app.config.get("ENABLE_CERAFICA_DB"):
        return cerafica_cors_response({"error": "Cerafica database is not enabled on this service"}, 503)
    return None


def init_cerafica_db():
    if not app.config.get("ENABLE_CERAFICA_DB"):
        print("[CERAFICA_DB] init skipped (ENABLE_CERAFICA_DB != 1)")
        return
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS cerafica_orders (
                id SERIAL PRIMARY KEY,
                stripe_session_id TEXT UNIQUE,
                stripe_payment_intent_id TEXT,
                customer_email TEXT,
                customer_name TEXT,
                shipping_address JSONB,
                items JSONB,
                subtotal_cents INTEGER,
                shipping_cents INTEGER,
                total_cents INTEGER,
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT NOW(),
                paid_at TIMESTAMP,
                shipped_at TIMESTAMP,
                ugc_requested_at TIMESTAMP
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS cerafica_waitlist (
                id SERIAL PRIMARY KEY,
                email TEXT NOT NULL,
                product_id TEXT NOT NULL,
                product_name TEXT,
                created_at TIMESTAMP DEFAULT NOW(),
                notified_at TIMESTAMP,
                UNIQUE(email, product_id)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS cerafica_blog_posts (
                id SERIAL PRIMARY KEY,
                slug TEXT UNIQUE,
                product_id TEXT,
                title TEXT,
                html_content TEXT,
                markdown_content TEXT,
                meta_description TEXT,
                published BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW()
            )
        """)
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"[CERAFICA_DB] Warning: {e}")


@app.route("/api/cerafica/health", methods=["GET", "OPTIONS"])
def cerafica_health():
    if request.method == "OPTIONS":
        return cerafica_cors_response({"ok": True})
    return cerafica_cors_response({"ok": True})


@app.route("/api/cerafica/checkout", methods=["POST", "OPTIONS"])
def cerafica_checkout():
    if request.method == "OPTIONS":
        return cerafica_cors_response({"ok": True})

    if not CERAFICA_STRIPE_KEY:
        return cerafica_cors_response({"error": "Stripe not configured"}, 500)

    data = request.get_json() or {}
    items = data.get("items", [])
    customer_email = data.get("customer_email", "")

    if not items:
        return cerafica_cors_response({"error": "Cart is empty"}, 400)

    line_items = []
    subtotal_cents = 0
    for item in items:
        qty = min(int(item.get("quantity", 1)), 1)
        unit_amount = int(float(item.get("price", 0)) * 100)
        subtotal_cents += unit_amount * qty
        line_items.append({
            "price_data": {
                "currency": "usd",
                "product_data": {"name": item.get("name", "Cerafica Piece")},
                "unit_amount": unit_amount,
            },
            "quantity": qty,
        })

    shipping_cents = 0 if subtotal_cents >= CERAFICA_FREE_SHIPPING_THRESHOLD else CERAFICA_FLAT_SHIPPING
    if shipping_cents > 0:
        line_items.append({
            "price_data": {
                "currency": "usd",
                "product_data": {
                    "name": "Shipping",
                    "description": "Flat rate shipping"
                },
                "unit_amount": shipping_cents,
            },
            "quantity": 1,
        })

    try:
        payload = {
            "payment_method_types[]": "card",
            "mode": "payment",
            "success_url": "https://cerafica.com/shop.html?success=1",
            "cancel_url": "https://cerafica.com/shop.html?canceled=1",
            "metadata[cerafica_order]": "true",
            "shipping_address_collection[allowed_countries][]": "US",
        }
        if customer_email:
            payload["customer_email"] = customer_email
        for i, li in enumerate(line_items):
            payload[f"line_items[{i}][price_data][currency]"] = li["price_data"]["currency"]
            payload[f"line_items[{i}][price_data][product_data][name]"] = li["price_data"]["product_data"]["name"]
            payload[f"line_items[{i}][price_data][unit_amount]"] = li["price_data"]["unit_amount"]
            payload[f"line_items[{i}][quantity]"] = li["quantity"]

        stripe_resp = http_requests.post(
            "https://api.stripe.com/v1/checkout/sessions",
            auth=(CERAFICA_STRIPE_KEY, ""),
            data=payload,
        )
        stripe_resp.raise_for_status()
        session = stripe_resp.json()

        # Log pending order
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO cerafica_orders
            (stripe_session_id, customer_email, items, subtotal_cents, shipping_cents, total_cents, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (stripe_session_id) DO NOTHING
        """, (
            session["id"],
            customer_email,
            json.dumps(items),
            subtotal_cents,
            shipping_cents,
            subtotal_cents + shipping_cents,
            OrderStatus.PENDING.value,
        ))
        conn.commit()
        cur.close()
        conn.close()

        return cerafica_cors_response({"session_url": session["url"], "session_id": session["id"]})
    except Exception as e:
        return cerafica_cors_response({"error": str(e)}, 500)


@app.route("/api/cerafica/webhook", methods=["POST", "OPTIONS"])
def cerafica_webhook():
    if request.method == "OPTIONS":
        return cerafica_cors_response({"ok": True})

    # Note: Stripe webhooks don't need CORS, but we handle gracefully
    payload = request.get_data(as_text=True)
    sig_header = request.headers.get("Stripe-Signature", "")

    if not CERAFICA_WEBHOOK_SECRET:
        return jsonify({"error": "Webhook secret not configured"}), 500

    # Fail closed: an event is processed only when its Stripe-Signature
    # verifies locally against the endpoint secret. Any error -> 400.
    if not verify_stripe_signature(payload, sig_header, CERAFICA_WEBHOOK_SECRET):
        return jsonify({"error": "Invalid signature"}), 400

    try:
        event = json.loads(payload)
    except ValueError:
        return jsonify({"error": "Invalid payload"}), 400

    if event.get("type") == "checkout.session.completed":
        session_obj = event.get("data", {}).get("object", {})
        conn = get_pg_conn()
        try:
            cur = conn.cursor()
            # Stripe retries webhooks: a duplicate delivery matches no PENDING
            # row and is a no-op instead of rewriting paid_at.
            cerafica_order_mark_paid(cur, session_obj)
            conn.commit()
            cur.close()
        finally:
            conn.close()

    return jsonify({"ok": True})


STRIPE_SIGNATURE_TOLERANCE_SECONDS = 300


def verify_stripe_signature(payload, sig_header, secret, tolerance=STRIPE_SIGNATURE_TOLERANCE_SECONDS, now=None):
    """Stripe webhook signature check (scheme v1), done locally.

    Header: ``t=<unix>,v1=<hex hmac>[,v1=...]``. The signed payload is
    ``f"{t}.{body}"`` HMAC-SHA256'd with the endpoint secret. Returns False on
    ANY problem (missing/garbled header, stale timestamp, no matching v1), so
    callers can only fail closed.
    """
    try:
        if not secret or not sig_header:
            return False
        parts = [p.split("=", 1) for p in sig_header.split(",") if "=" in p]
        timestamps = [v for k, v in parts if k.strip() == "t"]
        signatures = [v.strip() for k, v in parts if k.strip() == "v1"]
        if len(timestamps) != 1 or not signatures:
            return False
        ts = int(timestamps[0])
        current = int(time.time() if now is None else now)
        if abs(current - ts) > tolerance:
            return False
        body = payload if isinstance(payload, str) else payload.decode("utf-8")
        expected = hmac.new(secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected, sig) for sig in signatures)
    except Exception:
        return False


def cerafica_order_mark_paid(cur, session_obj):
    """PENDING -> PAID, keyed by Stripe session. Returns True if a row moved."""
    source, _target = ORDER_TRANSITIONS[OrderEvent.PAYMENT_COMPLETED]
    cur.execute(f"""
        UPDATE cerafica_orders
        SET status = %s,
            paid_at = NOW(),
            stripe_payment_intent_id = %s,
            customer_email = COALESCE(NULLIF(customer_email, ''), %s)
        WHERE stripe_session_id = %s AND {ORDER_STAGE_SQL[source]}
    """, (
        OrderStatus.PAID.value,
        session_obj.get("payment_intent", ""),
        session_obj.get("customer_email", ""),
        session_obj.get("id", ""),
    ))
    return cur.rowcount == 1


# Column each post-payment move stamps. Status stays 'paid' (persisted format).
ORDER_EVENT_TIMESTAMP_COLUMN = {
    OrderEvent.SHIPPED: "shipped_at",
    OrderEvent.UGC_REQUESTED: "ugc_requested_at",
}


def cerafica_order_stamp(cur, order_id, event):
    """PAID -> SHIPPED or SHIPPED -> UGC_REQUESTED. Returns True if the row moved."""
    event = OrderEvent(event)
    source, _target = ORDER_TRANSITIONS[event]
    column = ORDER_EVENT_TIMESTAMP_COLUMN[event]
    cur.execute(
        f"UPDATE cerafica_orders SET {column} = NOW() WHERE id = %s AND {ORDER_STAGE_SQL[source]}",
        (order_id,),
    )
    return cur.rowcount == 1


def cerafica_order_post_purchase(order_id, event, subject, build_email):
    """Shared body of the notify-shipped / request-ugc admin actions.

    Checks the move is legal, sends the email, and only then records the
    transition, so a failed send can be retried and a sent one cannot repeat.
    """
    conn = get_pg_conn()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT customer_email, customer_name, items, status, shipped_at, ugc_requested_at
            FROM cerafica_orders WHERE id = %s
        """, (order_id,))
        row = cur.fetchone()
        if not row:
            return jsonify({"error": "Order not found"}), 404

        email, name, items_json, status, shipped_at, ugc_requested_at = row
        try:
            stage = derive_order_stage(status, shipped_at, ugc_requested_at)
            next_order_stage(stage, event)
        except (IllegalTransition, InconsistentState) as e:
            return jsonify({"error": str(e)}), 409

        items = json.loads(items_json) if isinstance(items_json, str) else items_json
        html, text = build_email(name, items)
        if not cerafica_send_email(email, subject, html, text):
            return jsonify({"error": "Email could not be sent; order state unchanged."}), 502

        if not cerafica_order_stamp(cur, order_id, event):
            conn.rollback()
            return jsonify({"error": "Order changed state concurrently"}), 409
        conn.commit()
        cur.close()
        return None
    finally:
        conn.close()


@app.route("/api/cerafica/orders", methods=["GET"])
def cerafica_orders():
    try:
        conn = get_pg_conn()
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("""
            SELECT id, stripe_session_id, customer_email, total_cents, status, created_at
            FROM cerafica_orders ORDER BY created_at DESC LIMIT 50
        """)
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify({"orders": [dict(r) for r in rows]})
    except Exception as e:
        return jsonify({"error": str(e)}), 500



# ═══════════════════════════════════════════════════════════════════════════════
# CERAFICA HELPERS & CONTENT (ported from cerafica-api)
# ═══════════════════════════════════════════════════════════════════════════════

def calculate_shipping(subtotal_cents: int) -> int:
    return 0 if subtotal_cents >= CERAFICA_FREE_SHIPPING_THRESHOLD else CERAFICA_FLAT_SHIPPING


def cerafica_send_email(to_email, subject, html_body, text_body=None):
    """Send email via internal SMTP relay."""
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"Cerafica <{app.config['SMTP_FROM']}>"
        msg["To"] = to_email
        msg["Reply-To"] = app.config["CONTACT_TO"]

        if text_body:
            msg.attach(MIMEText(text_body, "plain"))
        msg.attach(MIMEText(html_body, "html"))

        with smtplib.SMTP(app.config["SMTP_HOST"], app.config["SMTP_PORT"]) as server:
            server.sendmail(app.config["SMTP_FROM"], [to_email], msg.as_string())
        print(f"[EMAIL] Sent to {to_email}: {subject}")
        return True
    except Exception as e:
        print(f"[EMAIL ERROR] Failed to send to {to_email}: {e}")
        return False


def format_currency(cents):
    return f"${cents / 100:.2f}"


PRODUCTS_URL = os.environ.get("CERAFICA_PRODUCTS_URL", "")


def get_products():
    """Fetch products.json from the Cerafica storefront (CERAFICA_PRODUCTS_URL)."""
    if not PRODUCTS_URL:
        print("[PRODUCTS] CERAFICA_PRODUCTS_URL is not set")
        return []
    try:
        with urllib.request.urlopen(PRODUCTS_URL, timeout=10) as response:
            return json.loads(response.read().decode())
    except Exception as e:
        print(f"[PRODUCTS ERROR] {e}")
        return []

def order_confirmation_email(customer_name, items, subtotal_cents, shipping_cents, total_cents):
    item_rows = ""
    for item in items:
        item_rows += f"<tr><td>{item.get('name')}</td><td>${item.get('price', 0):.2f}</td></tr>"

    shipping_text = "FREE" if shipping_cents == 0 else format_currency(shipping_cents)

    html = f"""
    <html>
    <body style="font-family: system-ui, sans-serif; max-width: 600px; margin: 0 auto; color: #1a1a1a;">
        <h2 style="color: #c9a227;">Your planetary vessel is secured</h2>
        <p>Hi {customer_name or 'there'},</p>
        <p>Thank you for bringing a piece of Cerafica into your orbit. Each vessel is one-of-one, formed by hand and fired in reduction.</p>
        <p>Your order summary:</p>
        <table style="width: 100%; border-collapse: collapse; margin: 20px 0;">
            <tr style="border-bottom: 1px solid #ddd;"><th style="text-align: left; padding: 8px;">Item</th><th style="text-align: right; padding: 8px;">Price</th></tr>
            {item_rows}
            <tr><td style="padding: 8px;">Shipping</td><td style="text-align: right; padding: 8px;">{shipping_text}</td></tr>
            <tr style="font-weight: bold;"><td style="padding: 8px;">Total</td><td style="text-align: right; padding: 8px;">{format_currency(total_cents)}</td></tr>
        </table>
        <p>We'll send a shipping update within 3–5 business days.</p>
        <p style="color: #666; font-size: 14px;">Cerafica — Long Beach, CA</p>
    </body>
    </html>
    """
    text = f"""Your planetary vessel is secured

Hi {customer_name or 'there'},

Thank you for your order from Cerafica.

Subtotal: {format_currency(subtotal_cents)}
Shipping: {shipping_text}
Total: {format_currency(total_cents)}

We'll send a shipping update within 3-5 business days.

Cerafica — Long Beach, CA
"""
    return html, text


def shipping_notification_email(customer_name, items, tracking_url=None):
    item_list = ", ".join([item.get("name") for item in items])
    tracking_block = ""
    if tracking_url:
        tracking_block = f'<p><a href="{tracking_url}" style="color: #c9a227;">Track your shipment</a></p>'

    html = f"""
    <html>
    <body style="font-family: system-ui, sans-serif; max-width: 600px; margin: 0 auto; color: #1a1a1a;">
        <h2 style="color: #c9a227;">Your vessel is on its way</h2>
        <p>Hi {customer_name or 'there'},</p>
        <p>{item_list} has left the studio and is headed your way.</p>
        {tracking_block}
        <p>Each piece is packed with care. If anything arrives less than perfect, reply to this email and we'll make it right.</p>
        <p style="color: #666; font-size: 14px;">Cerafica — Long Beach, CA</p>
    </body>
    </html>
    """
    text = f"""Your vessel is on its way

Hi {customer_name or 'there'},

{item_list} has left the studio and is headed your way.

Each piece is packed with care. If anything arrives less than perfect, reply to this email and we'll make it right.

Cerafica — Long Beach, CA
"""
    return html, text


def ugc_request_email(customer_name, items):
    item_list = ", ".join([item.get("name") for item in items])
    html = f"""
    <html>
    <body style="font-family: system-ui, sans-serif; max-width: 600px; margin: 0 auto; color: #1a1a1a;">
        <h2 style="color: #c9a227;">Show us your piece in the wild</h2>
        <p>Hi {customer_name or 'there'},</p>
        <p>Your {item_list} has hopefully found its place in your world by now.</p>
        <p>We'd love to see it. Reply to this email with a photo, or tag <strong>@cerafica</strong> if you post it.</p>
        <p>Selected photos get featured in the studio journal (and sometimes come with a small thank-you).</p>
        <p style="color: #666; font-size: 14px;">Cerafica — Long Beach, CA</p>
    </body>
    </html>
    """
    text = f"""Show us your piece in the wild

Hi {customer_name or 'there'},

Your {item_list} has hopefully found its place in your world by now.

We'd love to see it. Reply to this email with a photo, or tag @cerafica if you post it.

Cerafica — Long Beach, CA
"""
    return html, text

# ═══════════════════════════════════════════════════════════════════════════════
# CERAFICA WAITLIST ROUTES
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/cerafica/waitlist/join", methods=["POST"])
def join_waitlist():
    data = request.get_json() or {}
    email = data.get("email", "").strip().lower()
    product_id = data.get("product_id", "").strip()
    product_name = data.get("product_name", "").strip()

    if not email or not product_id:
        return jsonify({"error": "Email and product_id are required"}), 400

    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO cerafica_waitlist (email, product_id, product_name)
            VALUES (%s, %s, %s)
            ON CONFLICT (email, product_id) DO NOTHING
        """, (email, product_id, product_name))
        conn.commit()
        cur.close()
        conn.close()
        return jsonify({"ok": True, "message": "You're on the list. We'll notify you when this piece is available."})
    except Exception as e:
        return jsonify({"error": str(e)}), 500



@app.route("/api/waitlist", methods=["GET"])
def list_waitlist():
    """Admin endpoint."""
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT email, product_id, product_name, created_at
            FROM cerafica_waitlist
            WHERE notified_at IS NULL
            ORDER BY created_at DESC
        """)
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify({
            "waitlist": [
                {"email": r[0], "product_id": r[1], "product_name": r[2], "created_at": r[3].isoformat()}
                for r in rows
            ]
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500



@app.route("/api/cerafica/waitlist/notify", methods=["POST"])
def notify_waitlist():
    """Admin endpoint to notify waitlist for a product."""
    data = request.get_json() or {}
    product_id = data.get("product_id", "").strip()
    product_name = data.get("product_name", "A Cerafica piece")

    if not product_id:
        return jsonify({"error": "product_id required"}), 400

    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT email FROM cerafica_waitlist
            WHERE product_id = %s AND notified_at IS NULL
        """, (product_id,))
        emails = [r[0] for r in cur.fetchall()]

        subject = f"{product_name} is back in stock"
        html = f"""
        <html>
        <body style="font-family: system-ui, sans-serif; max-width: 600px; margin: 0 auto; color: #1a1a1a;">
            <h2 style="color: #c9a227;">A vessel has returned</h2>
            <p>{product_name} is available again — but as always, it's one-of-one and may not last long.</p>
            <p><a href="https://cerafica.com/shop.html" style="color: #c9a227; font-weight: bold;">View the shop →</a></p>
            <p style="color: #666; font-size: 14px;">Cerafica — Long Beach, CA</p>
        </body>
        </html>
        """
        text = f"""A vessel has returned

{product_name} is available again — but as always, it's one-of-one and may not last long.

View the shop: https://cerafica.com/shop.html

Cerafica — Long Beach, CA
"""

        sent = 0
        for email in emails:
            # WAITING -> NOTIFIED only for addresses that were actually emailed;
            # failed sends stay WAITING so the next notify call retries them.
            if cerafica_send_email(email, subject, html, text):
                next_waitlist_stage(WaitlistStage.WAITING, email_sent=True)
                cur.execute("""
                    UPDATE cerafica_waitlist SET notified_at = NOW()
                    WHERE email = %s AND product_id = %s AND notified_at IS NULL
                """, (email, product_id))
                sent += 1
        conn.commit()
        cur.close()
        conn.close()
        return jsonify({"ok": True, "notified": sent, "total": len(emails)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ═══════════════════════════════════════════════════════════════════════════════
# ORDERS / POST-PURCHASE
# ═══════════════════════════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════════════════════════
# CERAFICA ORDER ROUTES
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/cerafica/orders/<int:order_id>/notify-shipped", methods=["POST"])
def notify_shipped(order_id):
    data = request.get_json(silent=True) or {}
    tracking_url = data.get("tracking_url", "")
    try:
        error = cerafica_order_post_purchase(
            order_id,
            OrderEvent.SHIPPED,
            "Your Cerafica order has shipped",
            lambda name, items: shipping_notification_email(name, items, tracking_url),
        )
        if error:
            return error
        return jsonify({"ok": True, "message": "Shipping notification sent."})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/cerafica/orders/<int:order_id>/request-ugc", methods=["POST"])
def request_ugc(order_id):
    try:
        error = cerafica_order_post_purchase(
            order_id,
            OrderEvent.UGC_REQUESTED,
            "Show us your piece in the wild",
            ugc_request_email,
        )
        if error:
            return error
        return jsonify({"ok": True, "message": "UGC request sent."})
    except Exception as e:
        return jsonify({"error": str(e)}), 500



# ═══════════════════════════════════════════════════════════════════════════════
# CERAFICA CONTENT ROUTES
# ═══════════════════════════════════════════════════════════════════════════════

def upsert_cerafica_blog_post(cur, slug, product_id, title, html, markdown, meta, publish):
    """The single write path for cerafica_blog_posts.

    Applies next_publication_state in SQL: DRAFT -> PUBLISHED when publish is
    requested, PUBLISHED stays PUBLISHED. Returns the resulting state.
    """
    cur.execute("""
        INSERT INTO cerafica_blog_posts (slug, product_id, title, html_content, markdown_content, meta_description, published)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (slug) DO UPDATE SET
            html_content = EXCLUDED.html_content,
            markdown_content = EXCLUDED.markdown_content,
            meta_description = EXCLUDED.meta_description,
            updated_at = NOW(),
            published = EXCLUDED.published OR cerafica_blog_posts.published
        RETURNING published
    """, (slug, product_id, title, html, markdown, meta, bool(publish)))
    row = cur.fetchone()
    return derive_publication_state(row[0] if row else publish)


def generate_blog_post(product):
    """Build a product blog post. Returns (slug, title, html, markdown, meta).

    Every product field is escaped: products.json is remote data.
    """
    pid = str(product.get("id") or "").strip()
    name = str(product.get("name") or pid or "A Cerafica piece").strip()
    description = str(product.get("description") or "").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", (pid or name).lower()).strip("-") or "cerafica-piece"
    title = f"{name}: the story behind the piece"
    meta = (description or f"Meet {name}, a handmade Cerafica ceramic piece.")[:155]
    price = product.get("price")
    try:
        price_text = f"${float(price):.2f}" if price is not None else ""
    except (TypeError, ValueError):
        price_text = ""
    esc = html_lib.escape
    paragraphs = [p.strip() for p in description.split("\n") if p.strip()] or [
        f"{name} is handmade in small batches in the Cerafica studio."]
    html_parts = [f"<h1>{esc(title)}</h1>"] + [f"<p>{esc(p)}</p>" for p in paragraphs]
    md_parts = [f"# {title}", ""] + [f"{p}\n" for p in paragraphs]
    if price_text:
        html_parts.append(f"<p><strong>Price:</strong> {esc(price_text)}</p>")
        md_parts.append(f"**Price:** {price_text}\n")
    return slug, title, "\n".join(html_parts), "\n".join(md_parts).rstrip() + "\n", meta


@app.route("/api/cerafica/content/generate-blog", methods=["POST"])
def generate_blog():
    data = request.get_json() or {}
    product_id = data.get("product_id", "").strip()
    publish = data.get("publish", False)

    products = get_products()
    product = None
    for p in products:
        if p.get("id") == product_id:
            product = p
            break

    if not product:
        return jsonify({"error": "Product not found"}), 404

    slug, title, html, markdown, meta = generate_blog_post(product)

    try:
        conn = get_pg_conn()
        try:
            cur = conn.cursor()
            state = upsert_cerafica_blog_post(cur, slug, product_id, title, html, markdown, meta, publish)
            conn.commit()
            cur.close()
        finally:
            conn.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "ok": True,
        "slug": slug,
        "title": title,
        "published": state is PublicationState.PUBLISHED,
        "html_preview": html[:500] + "..."
    })

@app.route("/api/cerafica/content/generate-all-blogs", methods=["POST"])
def generate_all_blogs():
    """Generate blog posts for all available products."""
    products = get_products()
    created = []
    for product in products:
        if not product.get("available"):
            continue
        slug, title, html, markdown, meta = generate_blog_post(product)
        try:
            conn = get_pg_conn()
            try:
                cur = conn.cursor()
                upsert_cerafica_blog_post(cur, slug, product.get("id"), title, html, markdown, meta, publish=True)
                conn.commit()
                cur.close()
            finally:
                conn.close()
            created.append({"slug": slug, "title": title})
        except Exception as e:
            print(f"[BLOG ERROR] {product.get('id')}: {e}")

    return jsonify({"ok": True, "created": len(created), "posts": created})

@app.route("/api/cerafica/content/blog-posts", methods=["GET"])
def list_blog_posts():
    """List published blog posts."""
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT slug, product_id, title, meta_description, published, created_at
            FROM cerafica_blog_posts
            WHERE published = TRUE
            ORDER BY created_at DESC
        """)
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify({
            "posts": [
                {
                    "slug": r[0], "product_id": r[1], "title": r[2],
                    "meta_description": r[3], "published": r[4],
                    "created_at": r[5].isoformat() if r[5] else None
                }
                for r in rows
            ]
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/cerafica/content/blog-posts/<slug>/html", methods=["GET"])
def get_blog_html(slug):
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("SELECT html_content FROM cerafica_blog_posts WHERE slug = %s AND published = TRUE", (slug,))
        row = cur.fetchone()
        cur.close()
        conn.close()
        if not row:
            return jsonify({"error": "Not found"}), 404
        return row[0], 200, {"Content-Type": "text/html"}
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ─── Init ────────────────────────────────────────────────────────────────────

from agent_discovery import agent_discovery

app.register_blueprint(agent_discovery)

init_db()
init_cerafica_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=3002)
