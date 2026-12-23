# LiberChat

An anonymous board for adults to meet people, starting in Tanzania. People
post what they're looking for, others answer in a private chat.

## Structure

```
app/          FastAPI backend: accounts, posts, chat, media, reports, admin
alembic/      Database migrations
frontend/     The web app: one HTML file, no build step
scripts/      create_admin.py, seed_demo_data.py, wipe_users.py
tests/        API tests, plus a two-person browser test
web/          Early Next.js sketches, not used
```

Live: frontend and API on Render, database on Neon, Redis on Render. A push to
`main` deploys both. Migrations run when the API starts.

## Run it locally

```bash
cp .env.example .env
docker compose up --build                 # API on :8000, codes in its log
docker compose exec api python scripts/create_admin.py <username>
cd frontend && python3 -m http.server 8080
```

Open http://localhost:8080. The admin console is at `/#admin`.

There is no web page for making the first admin. For the live database, run
`create_admin.py` on your own computer with `SYNC_DATABASE_URL` set to the
Neon connection string. After that, add admins from the console.

## Tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest                          # needs Postgres and Redis
API_LOG=/tmp/api.log node tests/browser/run.js   # needs Playwright and Chrome
```

## How private is it?

- **Text messages** are end-to-end encrypted with a Double Ratchet built on
  the browser's own cryptography. The server refuses unencrypted text. The
  protocol code is our own and has **not had an independent security review**.
- The server hands out public keys, so whoever controls it could in theory
  swap one. There is no key comparison screen yet.
- Moving to a new device starts fresh keys. Old messages stay on the old one.
- **Photos, videos and voice notes are not end-to-end encrypted**, because
  they have to be scanned. They are deleted once viewed.
- Reporting a conversation sends moderators the readable copy on the
  reporter's screen. It is their account, not proof.
- The server can see who talks to whom and when. Phone numbers are stored only
  as a salted hash. No web page can stop screenshots.

## Must be done before real users

- **Texting codes.** Without an SMS provider, codes go to the server log.
- **Photo and video scanning.** Uploads are off. Build `scan()` in
  `app/services/scan_client.py`, set `INTEGRATED = True`, then set
  `MEDIA_UPLOADS_ENABLED`, `SAFER_API_KEY` and the storage settings.
- **Reporting child abuse material.** The console's Urgent tab lists cases, but
  a person has to file them. Register with the right authority first.
- **Age checks.** Only a typed date of birth and a phone code today.
- **Legal review** of the terms, guidelines and data protection duties.
