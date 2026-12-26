# kyanite-landing

Public Kyanite Labs landing site sources for [kyanitelabs.tech](https://kyanitelabs.tech).

**Who it is for:** operators of the public org landing surface.

**What you get:** landing site workspace (Python/static assets as present in-tree).

## Quick start

```bash
git clone https://github.com/KyaniteLabs/kyanite-landing.git
cd kyanite-landing
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
flask --app app run --port 3002
```

Then open <http://localhost:3002/>. Both `flask --app app run` and `python app.py` work locally (`app.py` includes a `__main__` runner); the container runs `gunicorn app:app` on port 3002 (see [`Dockerfile`](Dockerfile)). Optional integrations (Postgres, SMTP, Ko-fi, Telegram) are configured through environment variables read in `app.py`; database-backed features stay off unless the `ENABLE_*` flags are set.

## Portfolio drift check

```bash
python3 scripts/check_portfolio.py          # offline catalog, artwork, and design provenance check
python3 scripts/check_portfolio.py --github # also compare against public KyaniteLabs GitHub metadata
```

## Docs

- Live site: [kyanitelabs.tech](https://kyanitelabs.tech)
- Sibling Pages surface: [kyanitelabs.github.io](https://github.com/KyaniteLabs/kyanitelabs.github.io) (private repository, maintainers only)
