# CLAUDE.md

Acme repair-workshop service register. Django 5.2 LTS + SQLite (WAL) + server-rendered
templates with HTMX/Alpine/Tailwind v4. One maintainer: keep it plain, readable Django.

- **Read `docs/decisions.md` first** — it overrides parts of the original brief (no serial
  numbers, no stock tracking, no QC, warranty is a simple yes/no) and records flow choices.
- Everything runs in Docker: `docker compose exec web <cmd>`. Tests: `docker compose exec web pytest`.
- Guard tests to keep green: `tests/test_performance.py` (page query counts must not grow with
  rows: N+1), `tests/test_concurrency.py` (parallel saves: unique numbers, steps happen once),
  `tests/test_permissions_matrix.py` (each feature opens exactly its pages; add new pages there).
- A table's `overflow-x-auto` wrapper that holds an `sr-only` cell must also be `relative`, or
  the absolutely positioned label escapes and widens the page on phones.
  Lint: `docker compose exec web ruff check . && docker compose exec web ruff format --check .`
- Dev port: web 8100 (8000 belongs to InvenTree on this machine). Dev DB: `db.sqlite3` in the repo.
- Demo data: `docker compose exec web python manage.py seed_demo` (users in README).

## Layout

- `core/` — AuditedModel (created_by/updated_by, no hard delete), gapless numbering
  (`numbering.py`; job numbers are FW00001 — prefix + continuous counter, shown as-is everywhere,
  and an inward takes its first fan's job number), form styling (`forms.py`, ComboSelect type-ahead), Excel export, UI template
  tags (`templatetags/ui.py`: icons, status badges, ₹ formatting), nav context processor.
- `accounts/` — custom User; roles = auth Groups + a feature set (`models.Role`); the feature
  list and the built-in roles' defaults in `features.py`; `roles.can(user, feature)` and the
  `feature_required` decorator; users and Roles & permissions screens (`/users/roles/`).
- `masters/` — Product (fan model), Courier, Sender, Spare (a self-learning catalogue,
  `catalog.py`) + one generic list/edit view configured in `MASTERS`.
- `service/` — the core:
  - `models/` (inward, job, spares, money, dispatch), `constants.py` (statuses, choices)
  - `workflow.py` — THE status machine: `TRANSITIONS` table + guards + `transition()`, the only
    code that changes `current_status` (JobUnit.save refuses otherwise). Writes StatusHistory.
  - `services.py` — every business operation; views call these, never touch models directly.
  - `next_steps.py` — which buttons a user sees on a job; `stages.py` — named work queues.
  - `views/` split by role: desk, actions (HTMX modals), tech (Workshop page + diagnosis
    modal), store (Spare issue, Packing, the manifests), dispatch, ops (board), dashboard,
    documents (PDF). One-click POST views end with `helpers.back_to(request, fallback)`.
- `reports/` — `queries.py` builds each report as columns+rows (HTML table and Excel share it).

## Rules

- Business rules live in `services.py`/`workflow.py`, never in views or templates.
- Permissions are features, checked twice: `feature_required` on views, and `can()` /
  workflow rules (each transition lists the features that may make it) inside services. Never
  check a role name for access — admins make their own roles.
  The workshop is a shared pool: no technician assignment; any technician can act on any job.
  `assigned_technician` means "picked up by" (history/report only).
- Nothing is hard-deleted (cancel or deactivate). Money is Decimal. Time zone Asia/Kolkata.
- List views use `with_list_related()`; `tests/test_views.py` asserts the desk job-table query count. There is no separate Jobs page: `/jobs/` redirects to `/desk/` (managers and store view the desk read-only).
- Tailwind source is `assets/tailwind.css` (must stay outside `static/`); `static/css/app.css`
  is generated and git-ignored. Class names in `.py` files are scanned too (badge tones).
- Modal actions: `service/views/helpers.py::modal_action` + `components/modal.html`.

## Look and feel

Light, soft, rounded (redesigned 2026-10-05 from a reference dashboard). Tokens live in
`assets/tailwind.css` (`@theme`: brand teal scale for links, tints and focus rings, `forest`
for the solid primary buttons, `canvas` page grey, `ink`/`muted` text) and reusable classes in
the same file (`.card`, `.btn-*` pills — primary is forest green, `.field`, `.pill-search`,
`.page-eyebrow`/`.page-title`, `.delta-up/down`).
- Layout: collapsible left sidebar (`layouts/app.html` + `_nav.html`; collapsed state is the
  `sidebar-collapsed` class on <html>, Tailwind variant `collapsed:`), slim top bar with search,
  New Inward Job, bell (per-role "needs attention") and account menu. Nav items and badge counts
  come from `core/context_processors.py` (one lazy aggregate query). Below 768px: drawer +
  floating bottom tab bar.
- Status colours (`service/constants.py` STATUS_TONE/HOLD_TONE, rendered by `{% job_status job %}`):
  blue inward, amber workshop, violet receipt/store, pink payment, mint ready/dispatched;
  holds: payment = pink, stock = yellow.
- Job progress (7 steps, 14→100%): `PROGRESS_STEPS`/`STATUS_STEP` in `service/constants.py`,
  `JobUnit.progress`, rendered by `{% progress_bar job %}` (sky early, amber mid, green done).
- Logo: `templates/components/logo.html` (inline SVG, include with a unique `uid`) is the fan
  alone — hub + 3 crescent blades, Acme's mark, no ring or frame (13 Oct 2026) — turning
  slowly anti-clockwise, one turn per 10s (CSS in `assets/tailwind.css`, off for
  prefers-reduced-motion). `static/img/logo.svg` is a static render of the same template
  (favicon, PDFs) — regenerate with `python manage.py render_static_logo` after changing it.
- Wordmark: `templates/components/wordmark.html` ("Acme" bold + "Service" in slate, `cls`
  for size, `tone` for the Service colour) — always include it, never retype the text. The
  technician is `static/img/technician.png`, cut straight out of the approved reference image
  (13 Oct 2026) — use it as is, never redraw it. He stands just after the last "e", spanner
  touching it; sized in em (`.fz-wordmark` CSS: left 0.52em, bottom -0.02em, height 1.48em),
  measured for Plus Jakarta Sans — re-measure if the font changes.
- Charts (dashboard): brand teal (`bg-brand-600`) / amber `#f59e0b`; always show values or a
  legend because amber is low-contrast on white.
