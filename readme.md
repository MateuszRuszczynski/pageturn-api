# 📚 PageTurn API — Library Management Service

[![CI](https://github.com/MateuszRuszczynski/pageturn-api/actions/workflows/ci.yml/badge.svg)](https://github.com/MateuszRuszczynski/pageturn-api/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11-blue.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.2-green.svg)](https://www.djangoproject.com/)
[![Docker](https://img.shields.io/badge/Docker-Enabled-blue.svg)](https://www.docker.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-blue.svg)](https://www.postgresql.org/)
[![Redis](https://img.shields.io/badge/Redis-7-red.svg)](https://redis.io/)
[![Celery](https://img.shields.io/badge/Celery-5.7-green.svg)](https://docs.celeryq.dev/)
[![Stripe](https://img.shields.io/badge/Stripe-Integrated-purple.svg)](https://stripe.com/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

PageTurn API is a modern, fully containerized RESTful web service built with Django REST Framework for managing a library platform. It automates key library workflows including book tracking, user profiles, borrowing management, and overdue fine generation with integrated real-time Stripe payments, asynchronous background tasks, and Telegram notifications.

---

## 🌍 Live Demo

The API is deployed on [Render](https://render.com) (Docker, Redis), with PostgreSQL on [Neon](https://neon.com):

👉 **Swagger UI: https://pageturn-api-nrbb.onrender.com/api/doc/swagger/**

> ⏳ The demo runs on Render's free plan, so the instance sleeps after ~15 minutes of inactivity. **The first request can take up to ~50 seconds** while it wakes up — please be patient.

### Try it in 1 minute

1. Open the Swagger UI link above.
2. Call `POST /api/users/token/` with the demo account:
   ```json
   {
     "email": "reader@library.com",
     "password": "pageturndemo"
   }
   ```
3. Copy the `access` token from the response, click **Authorize** (top right) and paste it.
4. Browse the catalog with `GET /api/books/`, then create a borrowing with `POST /api/borrowings/`.
5. Pay for it: open `payments[0].session_url` from the response and use the test card below. An unpaid payment blocks the next borrowing.
6. Return the book with `POST /api/borrowings/{id}/return/`.

The demo account is a regular (non-admin) user, so book management endpoints are read-only for it. It is also shared: if borrowing is refused because of an unpaid payment, an earlier visitor left one open. Register your own account via `POST /api/users/` to start clean, or settle it: find it with `GET /api/payments/` and pay at its `session_url` (call `POST /api/payments/{id}/renew/` first if the session has expired).

### Demo limitations

* **Stripe** runs in test mode only — use card `4242 4242 4242 4242` with any future expiry date and any CVC. The webhook is not configured on the demo, so payment status is confirmed through the `success/` redirect endpoint.
* **Celery worker and Celery Beat are not deployed** on the free plan, so scheduled jobs (daily overdue report, expired payment sweeps) and Telegram notifications do not run. They work in the full Docker Compose stack (see [Quick Start](#️-quick-start--installation)).
* The database runs on Neon's free plan and sleeps when idle, so the first query after a break may take a moment.

---

## 📸 Screenshots

Taken on the local Docker Compose stack with Stripe in test mode.

| Stripe checkout for a borrowing | Stripe checkout for an overdue fine |
| --- | --- |
| <img src="docs/screenshots/stripe-checkout.png" alt="Stripe checkout for a borrowing" width="400"> | <img src="docs/screenshots/stripe-fine.png" alt="Stripe checkout for an overdue fine" width="400"> |

| Telegram: new borrowing | Telegram: daily overdue report |
| --- | --- |
| <img src="docs/screenshots/telegram-new-borrowing.jpg" alt="Telegram: new borrowing" width="400"> | <img src="docs/screenshots/telegram-overdue-report.jpg" alt="Telegram: daily overdue report" width="400"> |

**An unpaid fine blocks the next borrowing**

<img src="docs/screenshots/unpaid-fine-block.png" alt="API error for an unpaid fine" width="700">

**Signed Stripe webhook accepted**

<img src="docs/screenshots/webhook-200.png" alt="Stripe CLI showing a 200 response" width="800">

**Read-only payments in Django admin**

<img src="docs/screenshots/admin-payments.png" alt="Payments list in Django admin" width="700">

---

## 🛠️ Tech Stack & Architecture

* **Backend:** Python 3.11 / Django / Django REST Framework (DRF)
* **Database:** PostgreSQL (production-ready relational storage)
* **Caching, Throttling & Broker:** Redis (Celery broker, Django cache backing DRF throttling)
* **Asynchronous Tasks:** Celery + Celery Beat (daily overdue report, check of lapsed payment sessions every 15 minutes)
* **Notifications:** Telegram Bot API
* **Payment Gateway:** Stripe API Integration
* **Code Quality & Linting:** Ruff (linter and formatter)
* **Documentation:** OpenAPI 3.0 / drf-spectacular / ReDoc & Swagger UI
* **Containerization:** Docker / Docker Compose

---

## 🚀 Key Features

* **Users & Authentication:** Custom user model using `email` as the primary identifier. Secure JWT-based authentication (Access/Refresh tokens) via SimpleJWT; changing the password revokes issued tokens.
* **Books Management:** Full CRUD operations for library books with inventory tracking and role-based permissions (Admin-only management, read-only for public).
* **Borrowings System:** Dynamic checkout process. A user can hold only one active borrowing of a given book. Validates current book availability, updates inventory atomically, and accepts an optional expected return date (default 14 days, at most 30).
* **Stripe Payment Integration:** Automated Stripe checkout session generation for regular rentals and fine management. A payment is marked as paid only after Stripe confirms it: through the webhook, on the `success/` redirect or in the periodic check.
* **Overdue Fines:** When an overdue book is returned, a fine (`overdue days × daily fee × FINE_MULTIPLIER`, default `2.0`, configurable via env) is created together with its own Stripe checkout session. A Celery Beat task runs every morning and sends a Telegram report of all overdue borrowings.
* **Telegram Notifications:** Real-time messages sent directly to a specified Telegram channel/chat when a new borrowing is created (sent asynchronously via Celery after the transaction commits) and in the daily overdue report.

---

## 📦 API Documentation & Endpoints

Every endpoint is documented with OpenAPI (drf-spectacular) and grouped by tag. Once the application is running, the interactive documentation is available at:
* **Swagger UI:** `http://localhost:8000/api/doc/swagger/`
* **ReDoc:** `http://localhost:8000/api/doc/redoc/`

List endpoints are paginated (`?page=N`, 10 items per page).

### Primary Endpoint Modules
* `/api/users/` — Registration (`POST /`), profile (`me/`; a new `password` needs `current_password`), and JWT token pair (`token/`, `token/refresh/`).
* `/api/books/` — Catalog browsability and administrative asset management. Filter with `?title=`, `?author=` (case-insensitive contains), `?cover=Hardcover|Softcover` and `?available=true|false`. Request bodies use the same `cover` values.
* `/api/borrowings/` — Operational checkout registers and custom book return handling (`id/return/`). Filter with `?is_active=true|false` and, for admins, `?user_id=`.
* `/api/payments/` — Payment history, `POST {id}/renew/` (new Stripe session for an expired payment, including a pending one whose session has lapsed, or one whose session could not be created), the `success/` and `cancel/` endpoints Stripe redirects the user to, and `POST webhook/` for Stripe events (`checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.expired`) verified with `STRIPE_WEBHOOK_SECRET`.
* `/health/` — Liveness/readiness check of the database and cache (HTTP 503 when one is down).
* `/admin/` — Django admin for staff: books and users can be managed, borrowings and payments are view-only so manual edits cannot break the inventory or payment state.

Stripe sessions expire after `STRIPE_SESSION_TTL_MINUTES`. A Celery Beat task runs every 15 minutes and verifies overdue sessions with Stripe: paid ones become `PAID`, the rest `EXPIRED`. Any payment that is not `PAID` blocks new borrowings; expired ones can be renewed.

Throttling: `100/hour` anonymous, `1000/hour` authenticated, `10/min` on `token/` and `token/refresh/`, `20/hour` on registration, `30/min` on `payments/success/`. Anonymous clients are told apart by IP address, so behind a reverse proxy set `DJANGO_NUM_PROXIES`.

Design note: the Stripe session is created after the borrowing transaction commits, so no database transaction or row lock is held during an external API call. If session creation fails, the borrowing is removed, the copy returned to stock (compensation) and the API answers `502`. Session creation uses a Stripe idempotency key per payment.

---

## 🧭 Design Decisions

### Dependencies between `borrowings` and `payments`

The two apps depend on each other, but the module imports form a one-way chain with no import cycle:

```
borrowings.models  <--  payments.models  <--  payments.services  <--  borrowings.services
                                                                      (borrow_book, return_book)
```

* `payments.models.Payment` has a foreign key to `Borrowing`, so `payments` knows about the borrowing data model and nothing else about borrowings.
* `payments.services` and `payments.tasks` operate on `Payment` only: Stripe sessions, expiry, renewal, webhook events.
* `borrowings.services` is the orchestration layer: it reserves the copy, creates the `Payment`, asks `payments.services` for a Stripe session and rolls back if that fails.

### Multi-stage Docker image

The `Dockerfile` builds dependencies into a virtualenv in a `builder` stage and copies only that and the code into the final image, with no compiler or build packages. Image size: **867 MB → 409 MB**.

## ⚙️ Quick Start & Installation

### Installation
```bash
# Clone the repository
git clone https://github.com/MateuszRuszczynski/pageturn-api.git
cd pageturn-api

# Prepare environment variables, populate .env with the required data
cp .env.sample .env
```

### Environment variables

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Required. Django secret key. |
| `DJANGO_DEBUG` | `1` enables debug mode, anything else disables it. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated list of allowed hosts. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | PostgreSQL connection. |
| `DATABASE_URL` | Optional PostgreSQL connection string. When set, it replaces the `POSTGRES_*` connection settings (the demo uses it to reach Neon). |
| `CELERY_BROKER_URL` | Redis URL used by Celery (default `redis://redis:6379/0`). |
| `STRIPE_SECRET_KEY` | Stripe secret key. Without it, creating a borrowing with a payment fails and is rolled back. |
| `STRIPE_WEBHOOK_SECRET` | Signing secret of the Stripe webhook endpoint. Without it `payments/webhook/` returns 503. For local development run `stripe listen --events checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.expired --forward-to localhost:8000/api/payments/webhook/`. |
| `STRIPE_SESSION_TTL_MINUTES` | Checkout session lifetime, 30-1440 (default `1380`). |
| `REDIS_CACHE_URL` | Redis URL for the Django cache (default: in-process cache). |
| `DJANGO_SECURE_SSL` | `1` enables HTTPS redirect, HSTS, secure cookies and trusts `X-Forwarded-Proto`. Use behind a TLS-terminating proxy. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram bot credentials. Without them notifications are skipped with a warning. |
| `FINE_MULTIPLIER` | Overdue fine multiplier (default `2.0`). |
| `DJANGO_NUM_PROXIES` | Number of trusted reverse proxies in front of the app, used to read the client IP from `X-Forwarded-For` (default `0`: the header is ignored). |
| `DEMO_ACCOUNT_EMAIL` | Account whose password cannot be changed through the API, for a public demo (default: none). |

### Build & Run
```bash
# Build and start the stack (web, db, redis, Celery worker and Celery Beat)
docker compose up --build

# Populate the database with sample data
docker compose exec web python manage.py loaddata initial_data.json

# Set a password for the sample user reader@library.com (the fixture hash is a placeholder)
docker compose exec web python manage.py changepassword reader@library.com

# Create an administrator account for /admin/ and admin-only endpoints
docker compose exec web python manage.py createsuperuser
```
The API will be available at http://localhost:8000.

The Celery worker and Celery Beat start together with the stack. The overdue report is sent every day at 08:00 (Europe/Warsaw).

`docker-compose.yml` is a **development** stack (`runserver`, source bind-mounted).
For a production-like stack (gunicorn, debug mode off, static files served by WhiteNoise, a one-off `migrate` service, healthchecks, non-root containers, DB/Redis not exposed):
```bash
docker compose -f docker-compose.prod.yml up --build -d
```

### Example flow
Borrowing needs a Stripe test key: set `STRIPE_SECRET_KEY` (`sk_test_...`) in `.env` and run `docker compose up -d` to apply it. Without the key the API answers `502` and nothing is borrowed.
```bash
# Register
curl -X POST http://localhost:8000/api/users/ \
  -H "Content-Type: application/json" \
  -d '{"email": "john@example.com", "password": "StrongPass123!"}'

# Get tokens
curl -X POST http://localhost:8000/api/users/token/ \
  -H "Content-Type: application/json" \
  -d '{"email": "john@example.com", "password": "StrongPass123!"}'

# Borrow a book (use the access token); the response contains a Stripe checkout URL in payments[].session_url
curl -X POST http://localhost:8000/api/borrowings/ \
  -H "Authorization: Bearer <access>" \
  -H "Content-Type: application/json" \
  -d '{"book": 1}'

# Return it, using the borrowing id from the response above; an overdue return creates a fine with its own checkout session
curl -X POST http://localhost:8000/api/borrowings/1/return/ \
  -H "Authorization: Bearer <access>"
```

### Tests and linting
Tests need PostgreSQL and the variables from `.env`. The easiest way is to run them inside the stack:
```bash
docker compose exec web python manage.py test
```
Or locally, with the database from `docker-compose.yml` running and `POSTGRES_HOST=localhost` in `.env`:
```bash
pip install -r requirements-dev.txt
ruff check . && ruff format --check .
python manage.py test
```
The Docker image installs only `requirements.txt`, so run linting and coverage locally or in CI.

CI also fails on any OpenAPI schema warning:
```bash
python manage.py spectacular --validate --fail-on-warn --file /tmp/schema.yml
```

### Dependencies
Direct dependencies are listed in `requirements.in`. `requirements.txt` pins the whole tree and is generated from it:
```bash
uv pip compile requirements.in -o requirements.txt --universal --python-version 3.11 --no-annotate --no-header
```

### Test coverage
161 tests, ~98% line coverage of application code (migrations, tests and `asgi.py`/`wsgi.py` are excluded, see `[tool.coverage.run]` in `pyproject.toml`):
```bash
coverage run manage.py test
coverage report
```
