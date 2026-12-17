# Acme Service Register

> **Portfolio copy.** Built by me for a real internal workflow. Company names, contacts, branding and data have been replaced with placeholders ("Acme", example domains, sample data).

Internal web app that replaces the handwritten service register at the head-office repair
workshop. Tracks every fan (job unit) from inward entry through diagnosis, spares, repair and
dispatch.

**Stack:** Python 3.12 · Django 5.2 LTS · SQLite · Django templates + HTMX + Alpine.js +
Tailwind CSS v4 · WeasyPrint · pytest · Docker Compose (gunicorn + nginx + nightly backups).

See [docs/decisions.md](docs/decisions.md) for the business decisions behind the design.

## What's in the app

| Who | Screen | What they do |
|-----|--------|--------------|
| Service coordinator | **Desk** (`/desk/`, their home page) | Stage cards over the full job table (search, filters, sort, Excel). Approve spares requests and replacements, estimates and payments, review packed fans and send them to dispatch. My Queue / All switch to cover a teammate. Print Manifests |
| | **New inward** | One box → one row per fan. Sender name or mobile look-up fills the details and shows the repair history; an unsaved entry is kept as a draft in the browser |
| | **Job page** | Every stage on one page (details, diagnosis, spares, payment, repair, dispatch) with a compact timeline. The next step is always the big button |
| Repair technician | **Workshop** (phone) | Shared pool — no assignment. Stages: to diagnose, spares requested, collect parts, in repair. Diagnose window: the fault and its outcome — no spares (repair now or later), spares needed (pick parts, the request is raised), return as it is, replacement, or no fault. "I received the parts", "Repair done" |
| Store manager | **Spare issue**, **Packing** (phone/desktop) | Spare issue: To issue · Issued · On hold · Returns — only desk-approved requests and replacements. Issue parts / Out of stock (the job goes on hold) / Parts arrived / confirm returned parts. Packing: check and pack repaired and replacement fans; Packed sends them to the desk for review. Spare-parts master |
| Logistics | **Dispatch desk**, **Dispatches** | Pick ready fans (grouped by sender), courier and docket; the jobs close on dispatch |
| Desk, store, logistics, managers | **Ops board** (`/ops/`) | Every open fan as a strip in four bays; dragging a strip opens its real next step |
| Manager | **Dashboard** (`/dashboard/`) | KPIs, open fans by step, weekly received vs dispatched, technician load, 9 reports and a custom Excel export |
| Admin | **Users**, **Roles**, **Master data** | Users with one or more roles; a role is a set of features (six built in, more can be made); fan models, couriers, senders, spare parts, job numbering |

Printouts (PDF): job sheet per fan, spares requisition slip (two A5 copies on A4), and three
manifests from the desk — daily packing, spares to hand over to the workshop (per technician)
and replacement handover. No dispatch note.

---

## Development

Requirements: Docker with the Compose plugin. Nothing else is installed on the host.

```bash
cp .env.example .env            # then set DJANGO_SECRET_KEY
docker compose up -d --build    # web (runserver) + tailwind (watch)
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
```

Open <http://localhost:8100>. From a phone on the same Wi-Fi use `http://<this-machine-ip>:8100`.

**Demo data** (only on an empty database): `docker compose exec web python manage.py seed_demo`
creates 10 fan models, 25 spares, couriers and 15 jobs spread across the workflow, plus one
user per role — all with password `demo1234` (change with `--password`):

| Username | Role |
|----------|------|
| `admin` | Admin |
| `priya` | Service coordinator |
| `ravi` | Repair technician (workshop is a shared pool — any technician can pick up any fan) |
| `mohan` | Store manager |
| `lokesh` | Logistics |
| `vikram` | Manager |

To start again from empty: delete `db.sqlite3*` in the project folder, then `migrate`.

The `tailwind` service rebuilds `static/css/app.css` whenever a template changes. Set
`DJANGO_DEBUG_TOOLBAR=true` in `.env` (then `docker compose up -d`) to show the Django Debug
Toolbar — its **SQL** panel shows N+1 queries.

| Task | Command |
|------|---------|
| Run tests | `docker compose exec web pytest` |
| One test file | `docker compose exec web pytest tests/test_scaffold.py` |
| Lint | `docker compose exec web ruff check .` |
| Format | `docker compose exec web ruff format .` |
| Django shell | `docker compose exec web python manage.py shell` |
| New migrations | `docker compose exec web python manage.py makemigrations` |
| Logs | `docker compose logs -f web` |
| Stop | `docker compose down` |

The dev database is the file `db.sqlite3` in the project folder (open it with DBeaver etc.).

### Project layout

```
config/settings/   base.py (shared) · dev.py · test.py · prod.py
core/              audit base model, numbering, form styling, Excel export, template tags
accounts/          users, roles, permission decorator, login
masters/           fan models, couriers, senders, spare parts (self-learning catalogue)
service/           jobs: models, workflow (status machine), services, views per role, PDFs
reports/           the detailed reports and the custom Excel export (the dashboard is in service/)
templates/         layouts, shared components, login
assets/            Tailwind source (tailwind.css) — compiled to static/css/app.css
static/vendor/     htmx.min.js, alpine.min.js (vendored — no CDN, works offline)
docker/            entrypoint, gunicorn, nginx, backup and Tailscale Funnel configs
requirements/      base.txt, dev.txt (ranges) + constraints.txt (exact locked versions)
tests/             pytest tests
```

---

## Production (office Ubuntu server)

> **Out of date:** the app now runs on SQLite (`SQLITE_PATH`, required in prod). This
> Docker/Postgres setup and its `pg_dump` backups are being replaced by an EC2 setup.

### Moving the data from Postgres to SQLite

Dump on the old server **before** pulling this code (it can't reach Postgres), with no
migrations pending on either side. Stop staff saving first.

```bash
# 1. On the old server, still on the Postgres code:
docker compose -f docker-compose.prod.yml exec -T web python manage.py dumpdata \
  --natural-foreign --natural-primary \
  --exclude contenttypes --exclude auth.permission --exclude sessions --exclude axes \
  > fz.json

# 2. On the new server (this code, SQLITE_PATH set to the new file). History is switched off
#    while loading, or the spares' fan-model lists each get a fake "changed" history entry.
python manage.py migrate
python manage.py shell -c "from django.conf import settings; from django.core.management import call_command; settings.SIMPLE_HISTORY_ENABLED = False; call_command('loaddata', 'fz.json')"
```

Sessions (everyone signs in again) and lockout logs are not copied.

1. Install Docker Engine and the Compose plugin on the server and copy this repository there.
2. Create `.env` from `.env.example`:
   - `DJANGO_SECRET_KEY` — a fresh random value (command in the file).
   - `POSTGRES_PASSWORD` — a strong password.
   - `DJANGO_ALLOWED_HOSTS` — include the server's LAN IP, e.g. `localhost,192.168.1.50`.
   - `DJANGO_CSRF_TRUSTED_ORIGINS` — e.g. `http://192.168.1.50`.
   - `BACKUP_DIR` — a folder on a **second disk or NAS**, not the system disk.
3. Start everything:

   ```bash
   docker compose -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser
   ```

   Migrations and `collectstatic` run automatically each time the web container starts.
   Do **not** run `seed_demo` on the real server — create real users in **Users** instead.
   A `createsuperuser` account counts as **Admin** automatically; add everyone else in **Users**.
4. Give the server a fixed IP on the router (DHCP reservation) so phones can bookmark it.

**Updating** after pulling new code: `docker compose -f docker-compose.prod.yml up -d --build`.

**Public link for phones (Tailscale Funnel).** Staff phones off the office Wi-Fi, without the
Tailscale app, reach the app at its own name, `https://fz-service.<tailnet>.ts.net`, through
`docker-compose.funnel.yml`: a Tailscale container that publishes nginx with Funnel. The
server's other Funnel apps keep their names and ports. In `.env` set `TS_AUTHKEY` (a one-time
auth key from the Tailscale admin console › Settings › Keys) and
`COMPOSE_FILE=docker-compose.prod.yml:docker-compose.funnel.yml`. Add the link's host to
`DJANGO_ALLOWED_HOSTS` and `https://` + host to `DJANGO_CSRF_TRUSTED_ORIGINS`, then run
`docker compose up -d`. The tailnet policy must allow Funnel for the new node (the `funnel`
node attribute).

**Moving to the cloud later:** put the app behind HTTPS (e.g. a TLS-terminating proxy or
certbot on nginx), then set `DJANGO_HTTPS=true` and update `DJANGO_ALLOWED_HOSTS` /
`DJANGO_CSRF_TRUSTED_ORIGINS` to the domain. This turns on secure cookies, HTTPS redirect and HSTS.

### Backups

The `backup` container dumps the database every night at `BACKUP_HOUR` (default 02:00 IST)
into `BACKUP_DIR/daily/`, keeps 30 days, and keeps the 1st-of-month dump in
`BACKUP_DIR/monthly/` for 12 months.

```bash
# Take a backup right now
docker compose -f docker-compose.prod.yml exec backup /backup.sh now

# Restore a dump (overwrites the current database — stop web first)
docker compose -f docker-compose.prod.yml stop web
docker compose -f docker-compose.prod.yml exec -T db \
  pg_restore -U fzservice -d fzservice --clean --if-exists < backups/daily/fzservice_YYYY-MM-DD_HHMM.dump
docker compose -f docker-compose.prod.yml start web
```

Test a restore occasionally — a backup that has never been restored is not a backup.

**Google Drive copy.** Every night at 02:30 IST a user timer (`fz-drive-backup.timer`) runs
`docker/backup/drive-backup.sh`. It uploads the newest dump to `gdrive:fz-service-backups`
(the Drive Gate Pass backs up to, in its own folder) and reads it back to check it. It never
erases anything on Drive: every night's backup stays until someone deletes it by hand
(`rclone deletefile gdrive:fz-service-backups/<file>.dump`).
Set it up once, on the server, as the app's user:

```bash
docker/backup/install-drive-backup.sh          # prints a one-line sudo step if needed
journalctl --user -u fz-drive-backup -n 20 --no-pager -o cat    # the last runs
```

To restore from Drive: `rclone copy gdrive:fz-service-backups/<file>.dump backups/`, then
restore it as above.

---

## Upgrading dependencies

`requirements/base.txt` and `dev.txt` hold allowed version ranges; `constraints.txt` pins the
exact versions every build installs. To upgrade:

```bash
# 1. Edit the ranges in requirements/*.txt if needed, then empty the lock:
: > requirements/constraints.txt
docker compose build web && docker compose up -d web
# 2. Run the tests, then regenerate the lock:
docker compose exec web pytest
docker compose exec -T web pip freeze --exclude-editable | sort > requirements/constraints.txt
```
