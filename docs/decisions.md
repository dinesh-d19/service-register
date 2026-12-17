# Decisions

Answers from the owner (2026-10-03) that change the original brief. Where this file and the
brief disagree, this file wins.

| # | Topic | Decision | Effect on the build |
|---|-------|----------|---------------------|
| 1 | Serial numbers | Fans are identified by **fan name (model)**, not serial number. | No `serial_no` on JobUnit. Repeat repairs are matched on sender mobile + fan name. |
| 2 | Warranty | The service desk checks the purchase invoice physically and decides. (Roughly: motor 5 yrs, other parts 3 yrs — not enforced.) | `warranty_status` is just **in_warranty / chargeable**. No `to_verify`, no automatic calculation. Purchase date and invoice ref stay as optional info fields. |
| 3 | Consumables | Every part — even a capacitor, sensor, remote or blade — needs a spares receipt. | No receipt-less issue path. |
| 4 | Locations | One workshop for the whole company. | No location field. |
| 5 | Spare stock | Stock is **not** tracked in this app. If the store does not have a part, the job goes on hold (awaiting procurement). | No `StockMovement`, no stock quantities, no reorder alerts. The Spare master stays (name, code, compatible models) so the picker works; the store marks lines as issued or unavailable. |
| 6 | QC | No separate QC. The technician checks the fan works and marks repair complete. | No `qc_failed` status. `repair_completed` goes straight to `ready_for_dispatch`. |
| 7 | Estimates | Coordinator records the customer's yes/no (phone call). A declined estimate means the fan is returned unrepaired. | Keep `awaiting_estimate_approval`; decline → `returned_unrepaired`. |
| 8 | Charges / GST | To be decided later. | Estimate and Payment amounts are typed in by hand for now; no labour rates or tax calculation. |
| 9 | Payment | Chargeable job: full payment first, then the work starts. | Payment gate before the receipt is released to the store (brief rule 1). |
| 10 | Old data | No import from the handwritten register. Start fresh. | Numbering starts at 00001 / 0001. |
| 11 | Hosting | Local Ubuntu server on the office LAN first; workshop and store staff use their phones. Cloud later. | Mobile-first technician/store screens. Prod settings are env-driven with an HTTPS switch (`DJANGO_HTTPS`) for the later cloud move. |

## Tech-stack choices (beyond the brief)

- **Django 5.2 LTS** (security support to April 2028). Next LTS to move to: 6.2 (April 2027).
- **SQLite** (31 Oct 2026; was PostgreSQL 17): the app moves to one small EC2 instance with
  two other SQLite apps, so one backup method and no database server. WAL + IMMEDIATE
  transactions, one writer at a time; go back to Postgres if write concurrency ever matters.
- **django-axes**: lock a username+IP for 30 min after 5 wrong passwords.
- **Stay signed in until "Log out"** (14 Oct 2026; was a 10-hour idle timeout):
  `SESSION_IDLE_HOURS` now defaults to 8760 (a year, renewed on every request).
- **Nightly `pg_dump` backup container**, 30 daily + 12 monthly copies.
- **Tailwind v4 standalone CLI** — no Node.js anywhere in the project.
- HTMX and Alpine are **vendored** into `static/vendor/` so the app works with no internet.

## Flow decisions made while building (2026-10-05)

These fill gaps in the brief. Each is a small change in `service/workflow.py` if you want it different.

- **Status machine** (`service/workflow.py`): received → pending_inspection (technician assigned) →
  under_diagnosis → one of:
  - *spares needed* → receipt_raised (technician's list) → **in warranty:** receipt_approved;
    **chargeable:** awaiting_estimate_approval → awaiting_payment → payment_received →
    receipt_approved → (store issues, technician confirms) spares_issued → under_repair
    *(changed 2026-10-05 — see below)*
  - *no spares needed* → under_repair directly (rule 2)
  - *beyond economic repair* → beyond_repair → returned_unrepaired
  - *no fault found* → ready_for_dispatch
  - under_repair → repair_completed → ready_for_dispatch → dispatched → closed.
- **No `awaiting_procurement` or `qc_failed` status.** A part missing at the store puts the job
  ON HOLD with reason "Spare not available"; releasing the hold returns it to the store queue.
  QC was dropped (decision 6).
- **Hold** is allowed from any open status by the desk or the store, always with a reason.
  Recording a payment automatically releases a "payment not received" hold.
- **Spares receipt**: raised by the technician's submission; the desk approves it
  ("Approve & send to store"), adjusting quantities if needed. A chargeable fan cannot be
  approved until a payment exists (rule 1).
- **Store issue is all-or-nothing**: either every approved part is issued, or the job is held
  until the missing ones arrive.
- **Chargeable + no spares needed** goes straight to repair (rule 2 wins); the desk can still
  record a payment any time before dispatch.
- **Re-diagnosis** is allowed from diagnosed or under_repair; it adds a new Diagnosis row and
  replaces any spares list the desk has not raised yet.
- **Dispatch can be cancelled** (wrong entry): fans return to the status they had before.
- **Unused parts**: the technician enters returned quantities when completing the repair; the
  store confirms it received them back. Nothing else is tracked about stock.

## Workshop page and single technician (2026-10-05)

- **One technician** does all repairs. When exactly one active user has the Repair technician
  role, every new fan is assigned to them at inward (`services.sole_technician()`), so the
  "To assign" step is skipped. Add a second technician and assignment becomes manual again.
- **Workshop page** (`/workshop/`, sidebar between New inward and Store) replaces "My jobs":
  Step 3 to diagnose, Steps 4–5 spares listed, collect parts, in repair, on hold.
  Coordinators and managers can view it; only the technician (and admin) act on it.
- **Diagnosis modal** covers Steps 3–5 at once: diagnosed fault, *Spares needed? Yes / No*.
  - **No** → "Repair done now" goes straight to Repair Completed (→ ready for dispatch), or
    "finish later" leaves it in repair.
  - **Yes** → multi-select searchable picker (parts that fit the model first) with quantities;
    submitting **raises the numbered spares receipt** (status `receipt_raised`).
- **This changes the receipt flow**: the technician raises the receipt; the desk only
  approves it (and may reduce quantities). Chargeable fans go receipt raised → estimate →
  customer approval → payment → approve. The technician can change the list until the desk
  approves; the replaced receipt stays on record as cancelled. The `diagnosed` status and
  draft receipts are no longer used (old jobs at `diagnosed` can still be re-diagnosed).

## Visual redesign (2026-10-05)

Light theme modelled on a reference dashboard the owner supplied: lavender/purple accent, soft
grey canvas with white rounded cards, pill buttons and nav, Plus Jakarta Sans. The dark sidebar
became a top header (Dashboard · Desk · Workshop · Jobs · Store · Dispatch · Reports, shown per
role). "Jobs" was kept as a pill although the brief's list omitted it — it is the only way for
the store and manager to browse all jobs. A new **Dashboard** is the home page for coordinators
and managers; the old manager dashboard is now "Reports & analytics". The workflow is unchanged.

## Spares approval gate, sidebar, inward changes (2026-10-05)

- **`spares_requested`** replaces `receipt_raised` (data migration `service/0002` renamed existing
  rows, timeline and audit history). Meaning: the technician's spares request, numbered as a
  spares receipt, **pending desk approval**.
- **Desk approval** ("Approve spares request" modal): review/reduce quantities, **download the
  spares receipt PDF**, and for a chargeable fan without a payment, enter the payment (method +
  transaction/receipt ref) — recorded and approved in one transaction
  (`services.approve_spares_request`). Payment shows on the job sheet (header chip, Details tab,
  printed job card). The estimate route is kept as an optional "Send estimate first".
- The **store never sees** a request until the desk approves it (`receipt_approved`).
- Desk indicator: "Spares Pending Approval (N)" call-out on the Desk page, a queue tile, and a
  badge on the Desk sidebar item.
- **Inward**: Finish colour removed (also the Product "finishes" master field it fed; migrations
  `service/0003`, `masters/0002`). Reported issue optional — blank is saved as
  "Awaiting Technician Diagnosis".
- **Navigation**: collapsible light left sidebar again (state remembered per browser); below
  768px it is a slide-over drawer, plus the bottom tab bar on phones.
- **Phones**: Workshop cards have one-tap Diagnose fault / Request spares / Complete repair;
  parts are picked in a slide-up bottom sheet with +/− steppers. Store has sticky tabs
  (To issue · Issued · On hold · Returns) and one-touch Issue parts / Out of stock. All main
  pages were checked for zero horizontal scroll at 375px.

## Job list progress (2026-10-05)

Progress follows 7 steps (warranty is recorded at inward, so it merges with step 1):
1 Inward & warranty 14% · 2 Fault diagnosed 28% · 3 Spares listed 43% · 4 Receipt approved 57% ·
5 Spares issued / in repair 71% · 6 Repair completed 85% · 7 Dispatched & closed 100%.
Status → step mapping is `STATUS_STEP` in `service/constants.py`. "Under diagnosis" stays at 14%
(fault not recorded yet); estimate/payment waits stay at 43%; the no-spares shortcut jumps to
71%; no-fault / returned-unrepaired sit at 85% until dispatched; on hold keeps the held step;
cancelled shows "—". The All jobs table is Job · Model · Sender · Status · Warranty · Progress ·
Age (no Technician column); the Excel export gained a "Progress %" column. Status badges in
lists use short labels (full label on hover).

## Shared workshop pool — no technician assignment (2026-10-05)

Supersedes "Workshop page and single technician" above.
- Inward moves every fan straight to `pending_inspection`, now labelled **"In workshop – awaiting
  diagnosis"**. Nobody is assigned; there is no assign step, field, filter or button anywhere.
- **Any technician can act on any job** (diagnose, request spares, confirm parts, complete).
  `workflow.check_permission` only checks the role; technicians see every job.
- `JobUnit.assigned_technician` is kept but now means **"picked up by"**: set to the first
  technician who starts/records the diagnosis (`services._pick_up`). It feeds the manager's
  technician-output report and the job history; it is not shown as an assignment.
- Desk cards (in order): In workshop · Spares pending approval · Estimate with customer ·
  Awaiting payment · At store · In repair · Beyond repair · Ready to dispatch · On hold
  (`DESK_TILES` in `service/stages.py`). "Dispatched, not closed" remains a job-list filter.
- Jobs created before this change may still be `received`; they count as in the pool and can be
  diagnosed directly.

## Fan model master from Excel (2026-10-06)

- The fan model list comes from the company sheet (`fan name.xlsx`, 306 names, finish included
  in the name). Import: **Fan models → Import from Excel** or
  `python manage.py import_fan_models <file.xlsx>` — first column, "ITEM NAME" header skipped,
  spacing tidied, existing names (any case) skipped, nothing removed. Re-import is safe.
- Fan models can be added, edited and **deleted** by Admin and Service coordinator (sidebar
  "Fan models"). Delete is allowed only for a model no job uses (`Product.delete_if_unused`);
  a used model must be deactivated instead so its jobs keep their history. This is the one
  exception to "masters are never deleted".
- A spare part with no compatible models ticked now counts as fitting every model in the
  spares picker (the demo compatibility links went with the demo models).

## Inward fields and job card redesign (2026-10-06)

- Inward form: **Promised date removed** (still settable later under "Edit details").
  **Accessories received is required** and comes before Reported issue (still optional →
  "Awaiting Technician Diagnosis").
- **Purchase age**: shown live under the purchase date, and on the job page / job card as
  "X years Y months Z days old at inward" — measured to the inward's received date (stable,
  and what matters for warranty), not to whatever day it's printed. Rules: whole months first,
  clamping to shorter months (31 Jan + 1 month = end of Feb), then days; units from the largest
  non-zero one down ("18 days", "6 months 5 days", "3 years 0 months 24 days").
  `core/dates.py` + `calendarAge()` in `static/js/app.js` — keep them in step.
- The purchase date is the invoice date; there is no separate invoice-date field.
- **Job card PDF** (A5, one per fan): header with logo + job number badge + QR code of the job
  number (`segno`), model banner with warranty/urgent badges, then sections that appear only
  when filled — Customer & sender, Fan & purchase, Accessories & condition, Diagnosis & spares
  (status-aware), Payment (chargeable, once paid) — and signature lines. No dashes or empty
  boxes; the old blank "Technician notes" box was dropped.
- `static/img/logo.svg` is generated: `python manage.py render_static_logo` (solid strokes,
  because WeasyPrint draws gradient strokes badly).
- (2026-10-06, later) The fan-name banner was removed from the job card; the warranty / urgent
  badges sit under the job number and the model is in "Fan & purchase". **Every job card is one
  sheet**: `documents.job_cards_response` renders each fan at normal → compact → tight sizing
  and keeps the first that fits one page (tight also clips very long text and caps the parts
  list at 6, pointing to the spares receipt). "Print job cards" on an inward = one sheet per fan.
- Job card signature lines print the names: "Received by (Desk)" = the user who logged the
  inward; "Technician" = who picked the job up from the workshop pool (else who diagnosed it).
- Job card signature lines print names from the login accounts: "Received by (Desk)" = the
  user who logged the inward; "Technician" = the technician who picked the job up from the
  workshop pool (else who recorded the diagnosis). Unknown yet: the label alone.
- (2026-10-07) Inward fan rows: Row 1 model · warranty · accessories*; Row 2 reported issue ·
  physical condition · priority; Row 3 purchase/invoice date (+ live age) · invoice no. —
  **shown only for In warranty** (disabled when hidden; `JobRowForm.clean` also blanks purchase
  details for chargeable fans). Repeat-customer repair history scrolls inside a fixed-height
  panel (latest 20). `tests/test_templates.py` fails on multi-line `{# #}` comments, which
  Django prints as text.

## New Inward page redesign (2026-10-07)

Matches the approved mock: breadcrumb + hero banner (box → + → fan illustration, originally
an SVG partial, since replaced by `static/img/inward-hero.png` — see below), "1. Who sent it?" with an icon inside every field
(`components/icon_field.html` + `|pad_icon`), Known Sender card + scrollable Repair History
(max 220px), "2. Fans in the box" with the 3-row layout and an **Auto-copy from above** on/off
switch, footer "+ Add another fan" / green "Save inward". City is now required at inward.
The page fits a 1920×1080 screen without scrolling (the in-warranty purchase row adds ~90px).
Green (`forest-*` tokens) is the primary button colour app-wide, as in the mock's header.
Sidebar has a "Need help?" widget → `/help/` (how-to per step); **Ctrl/Cmd+K** focuses search.
- (2026-10-07, later) Inward page polish: mint hero card (h-28 art), `max-w-7xl` with
  `space-y-4`; lavender Known Sender card with a `#004D40` "Use these details" button; bordered
  history items; fan rows with the "1 Fan details" label in a left column, Row 1 at 4/3/5 of
  12 columns and Row 2 at 40/40/20 %; section-level "Remove" (last row) beside Auto-copy.
  Still fits 1920×1080 without scrolling (purchase row adds ~90px when In warranty).
- (2026-10-07, later) Inward hero now uses the user's banner art directly:
  `static/img/inward-hero.png` (cropped from their reference image) sits on the right, fading in
  over a `#f5f9f6 → #e6f4ec` mint gradient; text stays real HTML. The SVG partial was deleted.
  The page is full width (`max-w-none`) so the form fills the screen; still no scroll at
  1920×1080; the art is hidden below `md`.
- (2026-10-07, later) In-warranty fans no longer add a third row: purchase date and invoice no.
  join Row 2 on screens ≥1280px (issue 3 · condition 2 · purchase date 3 · invoice 2 ·
  priority 2, via a `display: contents` fieldset so they stay disabled when hidden); narrower
  screens put them on a line under Row 2. The whole form, with a known sender loaded and an
  in-warranty fan, fits 1920×1080 with no scroll. A purchase date after the received date now
  reads "Purchase date is after the received date — check it" in red (it used to append "old").

## Desk stage-card art; Jobs page removed (2026-10-07)

- Each Desk stage card shows an icon bottom right beside the count. (First built as coloured
  two-tone illustrations; replaced the same day by thin slate line icons, see below.) Still
  only non-zero stages get a card.
- The separate Jobs page is gone — the Desk already shows the same filtered table. `/jobs/`
  redirects to `/desk/` keeping its query string (old bookmarks, pipeline links), and every
  internal link points at the desk. Managers and the store, who used the Jobs page, can now
  open the Desk; its Dispatch / New Inward buttons show only for the coordinator. Job detail
  (`/jobs/<id>/`) and the Excel export are unchanged.

## Desk greeting, quiet card icons, sortable table (2026-10-07)

- The Desk heading is "Hello <first name>," (username if no first name) with "Here is your
  service desk summary · N fans in the workshop · …" beneath; tighter page padding.
- Card icons are thin 1.5-stroke line icons (`stages.DESK_ICONS`), slate-400 in a faint
  slate-50 circle that warms to emerald on hover. Added `credit-card`, `package-check`,
  `chevron-up`, `arrows-up-down` to `core/templates/icons/`.
- Table header: slate-50 with slate borders, uppercase xs labels. Every heading sorts the
  table **server side** (`queries.sort_jobs`, `?sort=model` / `?sort=-model`), because the
  table is paginated — sorting only the visible 25 rows would be wrong. Status sorts by its
  label A–Z; Progress by the same % as the pill (held jobs keep their step). Age sorts by the
  received date, and the default is **newest first** (`-age`) — previously oldest first. The
  Excel export follows the same sort. The sort rides in a hidden input of the filter form,
  refreshed by an out-of-band swap, so changing a filter keeps it.
- (2026-10-07, later) Progress column redesigned (`ui.progress_bar`, also used on the phone
  job cards): percentage centred above a thin 6px rounded track (w-24). Fill is a blue →
  indigo gradient while the job moves, amber while it is on hold (any hold reason; it keeps
  its step's %), emerald at 100 %. Replaces the sky/amber/emerald pill riding the fill.

## Workshop page: stage tabs, Focus / Board layouts (2026-10-07)

- The five stage cards are tabs (plus "All stages"): picking one shows only that stage.
  Stages with no jobs are dimmed and disabled. "All stages" hides empty sections; each
  section has a sticky compact header ("Collect parts • 1 job") with "Show only these".
- Layout switch, top right: **Focus** (default; the tabbed card list) or **Board** (the five
  stages as Kanban columns; columns stay even when empty, since they are drop targets).
  Stage and layout live in the URL (`?stage=parts&view=board`); the last layout is
  remembered per browser. Old `#diagnose` / `#parts` links still select that stage.
- **Drag and drop never sets a status.** A card carries only the drops that match its own
  next step (`tech._board_moves`), and a drop opens that step exactly as the button would:
  To diagnose → Spares requested opens the diagnosis with spares; → In repair opens the
  diagnosis (no-spares fix); Collect parts → In repair asks "parts in hand?" then posts the
  acknowledgement; In repair → Spares requested opens "more spares". Anything else is
  refused with a toast. No On hold drops: holds belong to the desk and store (workflow rule).
  Desk users viewing the workshop get no draggable cards. HTML5 drag-and-drop doesn't work
  on touch screens; on phones the board scrolls sideways and the buttons do the work.
- `acknowledge` now only follows a same-site `next` URL (it redirected to any URL before).

## Diagnose Fan modal redesign (2026-10-07)

- Header: job-number badge, "Diagnose Fan", "<model> • <reported issue>"; round close button.
  All modals now share the frosted backdrop (`bg-slate-900/40 backdrop-blur-md`), a
  rounded-3xl card with a slate border and `shadow-2xl` (`components/modal.html`).
- **Fault category removed from the form.** `Diagnosis.fault_category` is now nullable
  (migration `service/0005`); older diagnoses keep theirs. The Faults-by-model report shows
  new diagnoses as "Not categorised"; repeat-repairs falls back to the fault text. The
  Fault categories master stays (admin) but technicians no longer pick from it.
- **Spare parts type-ahead** replaces the bottom-sheet picker: matches the spare parts list
  as you type (parts fitting this model first), arrow keys + Enter, and
  `+ Add "<typed>" as new spare part` when nothing matches by name. Picked parts are pills
  with − / × qty / + and remove. A typed-in part posts as `spare_id=new` + `spare_name` and
  the catalogue learns it **when the diagnosis is saved, in the same transaction** (nothing is
  stored if the save fails) — superseded in detail by "Self-learning spare parts catalogue"
  below. Names match
  case/spacing-insensitively, so a typed name that exists reuses that part; a part the store
  had hidden is re-activated rather than duplicated. The store can rename it and set its
  code, rack and rate later.
- **Not repairable** fast track: a prominent orange button sets the outcome to beyond repair,
  hides spares, shows what will happen, and turns the submit button orange ("Mark beyond
  repair"); "It can be repaired after all" undoes it. "No fault found" stays as a small link.
- Buttons: ghost Cancel, emerald "Submit request".

## Self-learning spare parts catalogue (2026-10-07)

- `masters/catalog.py` owns the logic; `Spare` gained `source` (manual / auto-learned from
  diagnosis), `learned_from` (job no.), `needs_review`, and `name_key` — the name normalised
  (case, Unicode, any dash, spacing around - and /) and **unique**, so "Blade set – Aero" and
  "blade set-aero" can never be two parts. Codes are upper-cased; names single-spaced.
  Migration `masters/0003` fills keys for existing rows (a clash gets a `#id` suffix).
- **Learning**: a part typed in the diagnosis (name *or* code) → `catalog.learn()`: exact
  name-key or code match reuses the part (an archived one is re-activated and flagged);
  otherwise a new part with a guessed category (keyword rules, e.g. "LED driver" → Light,
  "controller board" → PCB) and a category-prefixed code (`BRG-0001`, `BLD-0001`,
  `SP-0001` for Other), `needs_review` on. Concurrent duplicates are caught by the unique
  key and resolved to the existing part.
- **Search**: `GET /masters/spares/search/?q=&product=` (any signed-in user) — every spare
  field uses it; the diagnosis type-ahead now queries it live (150 ms debounce, aborts stale
  requests) instead of embedding the whole list. Words match name, code, category, rack;
  ranked exact code / name, then prefix, word starts, fits this fan model, then how often the
  part has been used. `exact` tells the picker not to offer "+ Add".
- **Page** `/masters/spares/`: search (code, name, category incl. its label, rack), status
  Active / Auto-learned / Needs review / Archived / All, "+ Add spare part"; columns Code
  (mono badge), Name (+ Review / Archived tags, times used), Category pill, Source badge,
  Rack, Rate (₹), ✎ edit. A banner counts parts awaiting review. The form: code optional
  (auto), duplicate names refused ("Already listed as CAP-25 …"), saving marks a part
  reviewed; untick Active to archive (never deleted — receipts reference parts).
- Only the diagnosis modal takes spare names today; any new spare field should use the
  search endpoint and post names through `catalog.learn`.
- (2026-10-07) Local dev data wiped at the user's request: all spare parts, all inwards / jobs
  / receipts / dispatches / payments and their history, and the number counters (numbering
  restarts at 00001). Kept: users, fan models, senders, couriers, fault categories, settings.
  Backup taken first: `backups/before-spares-wipe-2026-10-07.dump` (pg_restore -Fc).

## Workshop clean-up for technicians on phones (2026-10-08)

- Header: "Hi <first name>," on phones, "Workshop" from md up; the in-page search box and
  the Focus / Board switch are gone (stage tabs sit right under the header). The Kanban
  layout still exists at `?view=board` but isn't offered or remembered any more.
- Cards: "<job no.> (<customer>)"; the reported issue only when it's a real complaint (the
  "Awaiting Technician Diagnosis" placeholder is hidden, here and in the Diagnose Fan
  subtitle — `JobUnit.has_reported_issue`); no "In workshop" tag at the To diagnose stage;
  one "Diagnose fault" button (spares are requested inside the popup).
- Stage sections tinted with a coloured left edge: To diagnose amber, Spares requested
  purple, Collect parts sky, In repair indigo, On hold rose (tab dots match).
- Bottom tab bar: dropped on the Workshop page, and everywhere for users with a single
  nav item (technicians — the bar would only hold "Workshop"); the menu stays in the top bar.
- Modals are centred on phones too (no more bottom sheet): `p-4`, `bg-slate-900/50
  backdrop-blur-sm`.
- (2026-10-08) Workshop action buttons take their stage's colour instead of the dark green
  primary: Diagnose fault amber, I received the parts sky, Complete repair indigo (More
  spares soft indigo), and "Mark repair complete" on the repair page emerald. Rounded-xl,
  soft coloured shadow, icon at 80 % opacity. Classes `.btn-stage` + `.btn-diagnose /
  -collect / -repair / -repair-soft / -finish` in assets/tailwind.css. Amber, sky and emerald
  use the 700 shade (not the requested 600) so white text meets WCAG AA contrast.
- (2026-10-08) "+ New Inward Job" (top bar, phone drawer, Desk, Dashboard) is slate-black:
  `.btn-inward` in assets/tailwind.css — bg-slate-900 → black on hover, slate-800 border,
  rounded-xl, xs semibold wide-tracked text, plain slate-300 plus icon (the white circle went).

## Approve spares request: redesign + "Pay later" (2026-10-08) — PAY LATER REMOVED

> Superseded the same day: the user dropped "Pay later". Its fields, migration (never
> deployed) and dispatch gate were deleted; see "Spares approval billing" below. The modal
> redesign notes still apply.


- Modal: max-w-lg, slate "Requested by <technician>" pill, subtitle job no · model · receipt
  no. Each part shows just its name and a compact − [qty] + stepper (whole numbers, "1" not
  "1.00"; max = what was asked, 0 leaves it out). Approve button `.btn-exec` (slate-900 →
  black, rounded-xl). Missing payment fields now say what's missing.
- **Pay later** (chargeable, nothing paid yet): "Allow pay later (defer payment until
  dispatch)" disables the payment fields and requires a reason. Business-rule change, agreed
  with the user: the old rule "chargeable spares are never released before payment" now
  has this exception.
  - Stored on the job, not as a new status: `JobUnit.pay_later_at / _by / _note`
    (migration `service/0006`); `job.payment_pending` = pay later and no payment yet. A
    status would be lost as the fan moves on (issued → repair → ready), and the payment is
    due at the very end. The approval's history line and receipt remarks note it.
  - Rule 1 (receipt approval) and rule 4 (issue acknowledged) accept a pay-later job.
  - **Rule 1b (dispatch gate)**: `READY_FOR_DISPATCH / RETURNED_UNREPAIRED → DISPATCHED`
    refuses while `payment_pending`, so `create_dispatch` rolls back entirely. The dispatch
    screen shows such fans disabled with "Payment pending" + a Record payment button.
  - Settling: the Record payment form then requires the reference too (amount, method, ref).
    The job page makes "Record payment" the primary action and hides Dispatch until paid;
    status badges add an amber "Payment pending" chip.

## Spares approval billing (2026-10-08)

- The approval modal decides how the spares are billed (`constants.Billing`, on the job:
  `billing`, `billing_reason`, `waived_by`; migration `service/0006_job_billing`), unless
  money is already in (e.g. paid after an estimate). The options shown fit the fan:
  - **In-warranty fan**: "In warranty — no charge" (default) or "Out-of-warranty part" —
    chargeable reason + payment (amount, method, UTR/ref, date); badge **In warranty
    (partial chargeable)**.
  - **Chargeable fan**: "Fully chargeable" (default) — payment; or "Waive-off by manager" —
    manager (dropdown of users with the manager role; admins count) + reason; payment inputs
    disabled at ₹0, nothing recorded; badge **Chargeable – waived off**.
- Rule 1 (and rule 4) now use `JobUnit.needs_payment`: chargeable or partial, unless
  waived. The service re-checks the combinations (no partial on a chargeable fan, no
  waiver on a warranty fan, waiver only by a manager). The history line notes partial /
  waived with the reason (and manager).
- `{% billing_badge job %}` shows the four states wherever the warranty chip was (desk
  table, job rows, job page, workshop cards, job-card PDF). Modal Cancel buttons are ghost
  buttons app-wide.
- (2026-10-08, later) Approval modal: header is one line "<job no.> • <model>"; the
  "set it to 0" hint is gone; the tab is "Waive-off" and **"Approved by" is typed text**
  (`JobUnit.waived_by` is now a CharField — the local-only billing migration was redone),
  and the payment fields are hidden (not posted) for a waiver.
- Spares receipt is always downloadable from the request on: `/jobs/<id>/spares-receipt.pdf`
  (the job's latest non-cancelled receipt; 404 if none) — a "Download spares receipt" action
  on the job page for every role that can see the job, a labelled button on each receipt in
  its Spares tab, a "Download receipt PDF" link on workshop cards past diagnosis, and the
  link inside the approval modal. (No /api/ prefix: this app is server-rendered; the job's
  other pages live under /jobs/<id>/.) The PDF now carries customer name + mobile, an
  APPROVED stamp (approver, date/time) or AWAITING APPROVAL, and a billing summary
  (chargeable / partial with reason / waived off with who approved, plus payments).
- Amount fields (approval + Record payment) start empty with a "0.00" placeholder when
  there's nothing real to suggest, and select their contents on focus, so typing replaces
  instead of producing "0.00500".
- (2026-10-08, later) The approval's "Transaction / UTR ref. no." is **optional** (label says
  so; placeholder "Optional (e.g. UTR no., card slip, or cash receipt no.)") — cash often has
  no reference. Amount, method and date are still required for a charge. (Record payment's
  reference was already optional.)

## Single-screen pages on laptops (2026-10-08)

- Desk, Store, Dispatch, Reports and Spare parts fit one screen from 1024px wide: the window
  never scrolls. Opt-in per page with `{% block fit %}fit-screen{% endblock %}` (app.html);
  rules in assets/tailwind.css (unlayered, inside a ≥64rem media query). The page header and
  cards stay put; the region marked `.fit-fill` takes the remaining height and its
  `.fit-scroll` box scrolls, with table header rows pinned. Pagination stays visible below.
- Reports is a dashboard, not a list: stage bars, the 8-week trend and technician load now
  share one row, report links are a compact grid — it fits 1920×1080 outright and scrolls
  inside its content area on shorter screens.
- Phones keep ordinary page scrolling (a fixed-height page would squash them).
- Dev note: `static/css/app.css` has no version in its URL in dev, so a browser can keep an
  old copy after a CSS change (hard-refresh). Production uses ManifestStaticFilesStorage
  (hashed names), so it is not affected.

## Short job numbers on screen; A4 job sheet (2026-10-09)

- Screens show `#00003` (`JobUnit.display_no`; `short_no` = "00003"): tables, cards, modal
  headers, messages, workflow errors. `job_no` (FZ/SRV/26-27/00003) stays the record —
  database, Excel/report exports, status history, a learned spare's `learned_from` — and is
  printed small next to the short number on the job page and every PDF. **Caveat:** the
  running number restarts each financial year, so from April two jobs can both show
  `#00001`; search for a bare number ("#00003", "00003", "3") opens the latest year's.
- **Job sheet** `/jobs/<id>/print/` (`documents.job_sheet`, `pdf/job_sheet.html`), A4, for
  anyone who can see the job; "Print job sheet" in the top bar of the job page
  (`{% block topbar_actions %}` in app.html) and in the job's More menu. Layout follows the
  trade job sheet reference: Acme wordmark (`static/img/acme-wordmark.png`, from the
  user's logo) + company lines | CUSTOMER JOB NO. #… / Service & Repair Sheet; strip with
  inward/docket, created, inward date, technician, status; Customer | Fan boxes; job notes
  (condition, courier, inward remarks); work requested; spares table (part, description,
  requested, issued, billing) + payments/waiver; diagnosis & work completed; satisfaction
  statement with customer and technician/manager signature lines.
- Company lines come from `settings.COMPANY` (env `FZ_COMPANY_ADDRESS/PHONE/EMAIL/WEBSITE`,
  documented in .env.example); blank ones are left out — nothing is invented.
- Mapped/omitted versus the request: no PO concept, so the strip shows inward no. + docket;
  no fan serial no. or customer email is captured, so those lines are not on the sheet.
- (2026-10-09) **Desk scrolls normally again** (taken out of single-screen mode at the user's
  request; Store, Dispatch, Reports and Spare parts are still single-screen). Its "All jobs"
  card grows with the table and ends in a footer that sticks to the bottom of the screen while
  the table is in view (`partials/table_pager.html`; the card is `overflow-clip`, not
  `overflow-hidden`, so sticky works): "Showing 1 to 10 of 24 jobs", rows per page 10 / 25 /
  50 (default 10, `?per=`, carried by the filter form like the sort; `setPageSize` in
  app.js), Prev · page numbers (first, last, ±2 around the current, … between) · Next.

## Ops board — ATC flight strips in a U (2026-10-09)

- `/ops/` (`views/ops.py`, `ops.html`), in the menu for desk, manager and store (technicians
  can open it; their menu stays just the Workshop). Open fans as flight strips (callsign
  #00003 · customer • model · received date · time in stage · technician initials · squawk
  code such as REQ SPARES / TO ISSUE / READY / HOLD) in four bays laid out as a U:
  Inwarded (received, not yet picked up) → In workshop (diagnosis … repair, beyond repair) →
  In store (approved spares to issue) → Ready for dispatch (+ returning unrepaired). Held fans
  stay in the bay they were held from with a red HOLD squawk. Single-screen on laptops; bays
  scroll inside; phones stack the bays in flow order.
- Drag-and-drop never sets a status — a drop opens the real next step for the user's role:
  technician Inwarded→Workshop (diagnose) and Workshop→Ready (complete repair page) and
  Store→Workshop (confirm parts in hand); desk Workshop→Store (approve spares) and
  beyond-repair → Ready (return unrepaired); store Store→Workshop (issue parts). Others are
  refused with a toast. The drag code is shared with the Workshop board (`boardDrag` in
  app.js; adds a "link" move type and a quiet Web Audio tick on a legal drop).
- After a step the page reloads and each strip glides to its new bay: cross-document View
  Transitions (`@view-transition { navigation: auto }`, a `view-transition-name` per strip;
  browsers without support simply reload). Approve spares, return unrepaired, payment and the
  store's issue now return to the page they were opened from (same-site only).
- Filters in the toolbar (search, technician, model, urgent) run in the page.

## One job sheet for every job print (2026-10-09)

- `pdf/job_sheet.html` is the only job document: the job card (`/jobs/<id>/card.pdf`, the
  Job card button), Print job sheet (`/jobs/<id>/print/`) and an inward's cards (one page per
  fan) all render it via `documents.job_cards_response`, still guaranteed one A4 page per fan
  (fit levels normal → compact → tight; tight clips long text and lists ≤ 8 parts, pointing
  to the spares receipt). The old `pdf/job_cards.html` was removed.
- Layout per the formal reference: full-width dark top strip; Acme wordmark with the
  company lines under it (`settings.COMPANY`: unit line "Acme Service Workshop • Head
  Office" by default, address / phone / email / website from env, blank lines left out — the
  request's "+91-XXXX…" and email were placeholders, so nothing is hard-coded); QR + job box
  "CUSTOMER JOB NO. #…" / Service and Repair Sheet with Inward date, Received by (desk user),
  Technician, Warranty status, Status, full job no.; A Customer | Fan/Product boxes;
  B Job notes & reported issue; C Materials & spares (name, part no., qty issued/requested,
  billing type); D Work completed & technician findings; E Payment bar per payment (amount,
  method + ref, date, received by) or the billing line (in warranty / waived by … / not paid);
  sign-off. Section headings don't become PDF bookmarks (`bookmark-level: none`).
- (2026-10-09) Ops board header: on laptops the New Inward / bell / account group is replaced
  by a "✈ DISPATCHES OF THE DAY" airport departures board (`{% block topbar_right %}` in
  app.html; phones and tablets keep the usual group via block.super). Amber strip with a live
  clock; a dot-matrix LED screen (CSS dot grid + glow, no web font — the app runs offline on
  the LAN) with time · destination/job (#00012 CUSTOMER) · gate · info, two rows at a time,
  split-flap flipping to the next pair every 4 s (Alpine `departures`). Rows: dispatched
  today (green, gate = courier or HAND), ready for dispatch (amber, BAY-4), returning
  unrepaired (orange), ready fans on hold (red HOLD) — earliest first (`ops._departures`).
- (2026-10-09) Ops board: the "Drag a strip to its next bay…" hint is gone; the departures
  board takes the width of the Ready for dispatch bay and its right edge sits flush with that
  bay's (measured in the browser — header and board live in different containers — and kept
  aligned on window resize / sidebar collapse via ResizeObserver; `departures(count, alignTo)`).
- (2026-10-09, later) Ops board top reworked: the departures board moved out of the 72px
  header into the page's toolbar row (right side, natural 31rem width — the bay-width
  matching was dropped as it stretched the board), bottom edge in line with the filter row;
  5 rows tall (blank dimmed rows fill it, a longer list scrolls), rows flip in once on load,
  live clock kept. With the board out of the header, the header keeps New Inward / bell /
  account on this page too. Filters compacted (search w-56, xs selects); the Urgent toggle was
  removed (urgent strips still show a red callsign).
- (2026-10-09, later) Ops board: no global top bar from laptop size up
  (`{% block header_class %}lg:hidden{% endblock %}`; phones keep it for the menu button), so
  the page starts at the top with its own header — "OPS BOARD" + "12 STRIPS ACTIVE" pill,
  filters (search w-72, rounded xs selects), and the 420px departures board in the top-right
  corner. One row on 2xl screens; on narrower laptops the title sits over the filters with the
  board beside them (no wrapped gaps). The search box shrinks before the technician list.
- (2026-10-09, later) Ops board restyled "executive": graphite board (`bg-slate-950`, slate-800
  border, rounded-2xl, shadow-2xl), bays as dark slate tiles (`bg-slate-900/90`, backdrop
  blur, inner shadow) with a thin divider header in slate-400 mono; strips white-ish cards
  (`bg-slate-50 → white` on hover, rounded-lg, soft shadow) with a black callsign block (urgent
  shown as a rose "URGENT" line, not a red block); squawks are soft pastel bordered pills —
  NEW sky, diagnosis/repair indigo, desk/customer waits amber, at store violet, ready emerald,
  beyond repair orange, hold rose; flow arrows are slate-800 discs with a faint glow ring.
- (2026-10-09, later) Ops palette refined again: board `#0B0F17` with backdrop blur, bays
  `slate-900/70` glass with a `slate-900/90` header bar, callsigns `text-xs` with a small
  uppercase tag, `/80` pastel badge borders, flow arrows as dark nodes that glow amber on
  hover. **Static versioning in dev:** `{% asset 'css/app.css' %}` (ui tag) adds
  `?v=<file modified time>` to the CSS/JS links in base.html, so a changed stylesheet is never
  served from a browser's cache (the user kept seeing old styling). Production's hashed
  ManifestStaticFilesStorage names still apply underneath.
- (2026-10-09, later) **Job sheet = two A5 copies on one A4 landscape page**: Workshop / Office
  copy (left) and Customer / Filing copy (right), identical, a dashed cut line down the exact
  middle with "✂ CUT HERE / TEAR LINE", and a 12 mm blank binder margin on the left of each
  copy. QR code removed; type rescaled for A5 (section titles ~7.4pt bold caps, labels ~7pt
  slate, key values ~7.6pt semibold); logo 24pt tall; signatures pinned to the bottom of each
  copy ("Customer Signature" / "Technician Signature"); each copy carries its own "printed
  … by …" stamp (the page has no margin, so the base footer is switched off). The fit levels
  still guarantee one A4 sheet per fan.

## Line-item spares billing (2026-10-12)

- Each spares line is **Covered (FOC)** or **Chargeable** at a price per unit
  (`SpareReceiptLine.billing` + `unit_rate`, migration `service/0007`; `line.charge` = rate ×
  approved qty, 0 when covered; `receipt.chargeable_total`). Set per line in the approval modal
  (segmented toggle, price box with live line total). Defaults: Covered on in-warranty fans,
  Chargeable at the spare's standard rate on chargeable fans.
- Only chargeable lines are paid for: the modal sums them (Alpine `approval`), pre-fills Amount
  received with the total (until the desk types their own), and hides/doesn't post the payment
  fields when the total is ₹0 — approval then needs no payment.
- The job's billing is now derived from the lines (`services.billing_for_lines`), replacing
  the job-level picker: in-warranty → all covered "" / any chargeable PARTIAL (reason);
  chargeable → all chargeable FULL / any covered PARTIAL or WAIVED (reason + who approved —
  free parts on an out-of-warranty fan are a concession). The service re-checks all of it
  (price for chargeable lines, reason, approver, payment when something is charged).
- Job sheet / spares receipt / job page show each line's "Covered (FOC)" or
  "Chargeable (₹…)" (`{% line_billing line job %}`; lines approved before this fall back to
  the job's billing), plus "Chargeable parts total" and the "Partial charge: …" /
  "Covered free (approved by …): …" summary under the spares table.
- Sample job #00015's lines were set to match its own reason (capacitor + motor covered, remote
  chargeable ₹425 × 2 = ₹850 = the payment).

## Fixes and simplifications (2026-10-12, later)

- **"Something went wrong" on Approve spares — fixed.** Cause: after a successful approval
  the HX-Redirect went back to the job page *with its #tab* (e.g. `/jobs/24/#spares`); a
  fragment-only change doesn't reload, so the modal stayed open and further clicks hit an
  already-approved request (404 → the error toast). Now `_back()` (and the diagnose modal)
  drop the fragment, a repeat submit gets "already approved" + redirect instead of 404, and
  every modal form disables its submit button while the request runs (`hx-disabled-elt`).
  Job #00019's approval had in fact succeeded the first time.
- Approval label is just "Transaction / UTR ref. no." (still optional).
- Repair done page: Work done is optional (workflow guard `_work_done_recorded` removed);
  unused-part quantities start blank with a "0" placeholder and select on focus (blank = 0).
- New dispatch: Freight optional (blank saved as ₹0), "0.00" placeholder, select on focus.
- **Part numbers removed everywhere**: `Spare.spare_code` dropped (migration
  `masters/0004`); parts are known by name (unique `name_key`). Catalogue matching/search,
  auto-codes, master list Code column, form, admin, search API, picker, store screens, job
  page, spares receipt, job sheet and the consumption report no longer use codes.
- Job sheet: "Job Ref No" (the full job number) replaces the inward reference; rows with no
  value are left out (no dashes); the signature block is replaced by **Dispatch & Delivery
  Details** — dispatch date · courier / transport · docket / LR no. from the fan's dispatch,
  or blank cells to fill in by hand before it's dispatched.
- (2026-10-12) Ops board recoloured to **neutral zinc charcoal** — the board kept reading as
  navy because every Tailwind *slate* shade (incl. the requested slate-900 = #0f172a) is
  blue-tinted. Board `bg-zinc-950` + zinc-800 border, p-5; bays `bg-zinc-900/80` glass with a
  solid `zinc-900` header bar (zinc-300 mono caps); callsign blocks zinc-950, min 80px, black
  weight; strips pure white with slate-200 borders, flex layout; pastel squawks with full
  -200 borders. Departures board: the dot grid is now faint (22%) and the glow a 2px
  drop-shadow (the old 55% grid + 6px glow blurred the text); column headers amber-200 bold
  10px caps; READY and DISPATCHED both emerald-400, HOLD red-400, returning unrepaired orange.
- 2026-10-12 — Ops board goes light. Board shell `slate-100/50`; bays `slate-200/50` with
  `slate-300/80` borders and a rounded `slate-300/60` header bar (slate-800 mono caps);
  light U arrows and "No traffic" placeholders. Strips are `h-12`; under the customer •
  model line, two amber pills: `RCV <date>` and `⏱ <days since received>` (time in the
  current stage moved to the age pill's tooltip). Technician initials removed from strips
  (the technician filter still works via `data-tech`). Departures board: 3 rows tall;
  GATE is the full courier name for DISPATCHED (or HAND), BAY-4 for fans waiting to go
  out, HOLD-BAY for held ones; DISPATCHED `emerald-400 font-black`, READY `amber-400`. The
  LED board itself stays dark.
- 2026-10-12 — Ops board is a 4-column Kanban: Inwarded → In workshop → In store → Ready for
  dispatch, left to right, each a full-height `slate-200/60` column (`p-3`, `rounded-2xl`)
  whose strip list scrolls on its own (`mt-2 space-y-2 pr-1`). The grid is the page's
  `fit-scroll` region rather than `h-[calc(100vh-140px)]`, so it fills exactly what the
  header leaves (the header is one row on 2xl, two below). Three small `→` connectors sit
  in the 16px gaps, level with the headers (25%−4px, 50%, 75%+4px). For quarter-width
  columns the strip squawk moved onto the name line (right side) so the RCV and age pills
  always fit on line two; the callsign is 64px; the full name/model is in a tooltip.
  Phones stack the columns; the filter row wraps there.
- 2026-10-12 — Repair done → Packed & ready → Logistics.
  - "Complete repair" (and the diagnose popup's "fixed on the spot") now stops at
    REPAIR_COMPLETED. The toast says "Repair completed for Job #NNNNN (MODEL). Please mark
    status as Packed & Ready." and carries one button, **Mark Packed & Ready**
    (`POST /jobs/<pk>/packed/` → `services.mark_packed` → READY_FOR_DISPATCH). The same
    button sits on the workshop card (repaired fans stay in the "In repair" stage until
    packed), on the job page, and as the Ops drag from In workshop → Ready (squawk "TO PACK").
    Toasts with `extra_tags="action:<label>|<url>"` render that button and don't auto-hide.
  - New role **Logistics** (group via `accounts/0003_logistics_group`): lands on
    `/dispatch/`; menu = Ops board + Dispatch (badge: packed & ready count); may open jobs,
    create/cancel dispatches, print dispatch notes, mark packed. Workflow rules for
    → DISPATCHED (and back from a cancelled dispatch) now allow Coordinator or Logistics.
    `/dispatch/new/` is titled "Dispatch desk"; fields read Courier name, Docket / LR no.,
    Freight charges (₹), Dispatch date; button "Complete Dispatch". Demo user `lokesh`.
  - Stable order: the desk defaults to job number descending (`-job`, was `-age`, which
    jumbled newer jobs received earlier); Ops strips and Workshop cards are ordered by job
    number descending too (no more priority / time-in-stage reshuffling after each step;
    urgent jobs keep their URGENT tag). Other orders only via the desk's column headings.
  - Departures board: latest activity on top; dispatched rows are today's only and the
    page reloads itself at midnight so they clear.
  - Ops callsigns coloured by bay: Inwarded slate-900, In workshop indigo-950, In store
    amber-950, Ready emerald-950 (matching -700/-800 borders). RCV pill slate-100 /
    slate-800 with slate-300 border; age pill amber-100 / amber-950 black with amber-300
    border.
- 2026-10-12 — Strict hand-off: Technician → Desk → Logistics (supersedes the same-day
  "Mark Packed & Ready on the technician's toast" entry).
  - Technician "Repair done" → REPAIR_COMPLETED only; toast "Repair completed for Job
    #NNNNN (MODEL). Pending Desk check & packing." — no button, no dispatch prompt. The
    workshop card just says "Repair done — pending desk check & packing".
  - The desk is notified by: a "Repair Done — Check & Pack (N)" panel at the top of /desk
    listing each job with its **Mark Packed & Ready** button; a "Check & pack" stage card
    (`to_pack`, split out of "In repair"); a bell item; the Desk menu badge (spares to
    approve + repairs to pack); the dashboard's "Next up". REPAIR_COMPLETED →
    READY_FOR_DISPATCH is now Coordinator-only (also on the job page and the Ops drag).
  - The desk has no dispatch form: its Dispatch button is gone, /dispatch/new/ is 403 for
    it, the job page's "Dispatch" button shows only for Logistics. The desk keeps the
    read-only dispatch list ("Dispatches") and "Delivered — close all".
  - Logistics alone dispatches: → DISPATCHED (and back from a cancelled dispatch) is
    Logistics-only in the workflow; create/cancel dispatch services require it. Logistics
    lands on the Dispatch desk (/dispatch/new/); menu = Ops board, Dispatch desk (badge:
    packed & ready), Dispatches. Local login `lokesh` (seed_demo's default password).
  - The toast "action button" support added earlier today was removed again (unused).
- 2026-10-12 — Desk: the two full-width banners ("Spares Pending Approval", "Repair Done —
  Check & Pack") became a compact **Action required** queue on the right (`lg:w-88`, sticky
  under the top bar). Greeting + stage cards fill the left (5 cards per row from xl while
  the queue shows; full width when there is nothing to act on). Card A: amber-50 row
  "Spares Pending Approval (N)" + "Review →". Card B: emerald-50 card "Repair Done — Check
  & Pack (N)" (+ "All →" stage filter) listing each job (number · model, sender · how
  long ago, full detail in the tooltip) with a small **Mark Packed & Ready** button.
  Phones stack the queue under the cards. The job table now starts ~1 card-row higher.
- 2026-10-12 — Desk, take 2: the right-hand "Action required" column is gone. Stage cards
  span the full width again (5 per row, right edge flush with the job table). The actions
  are two compact pills stacked flush right beside the greeting (next to New Inward Job):
  amber "Spares Pending Approval (N) · Review →" and emerald "Repair Done — Check & Pack
  (N) · Review →" (→ `?stage=to_pack`). No heading. The per-job list left the widget;
  instead every Repair-completed row in the desk table carries a small **Mark Packed &
  Ready** button under its status (desk only; xl table — narrower screens use the job page).
- 2026-10-12 — Ops callsigns went light: a 100-tint per bay with a 2px right accent edge
  and 950 mono black job numbers — sky (Inwarded), indigo (In workshop), amber (In store),
  emerald (Ready); tag subtext sky-700 / indigo-700 / amber-800 / emerald-800. Urgent jobs
  override any bay: rose-100, rose-600 edge, rose-950 number, "URGENT" in rose-700
  extrabold.
- 2026-10-12 — Desk: removed the page's own "+ New Inward Job" button (it duplicated the top
  bar's). The action pills now sit flush right, aligned with the cards and table. Phones
  still reach New Inward from the menu drawer.
- 2026-10-12 — New Inward hero: removed the checklist card, the subtitle ("Log the box, then
  add one row per fan inside…") and the old composite picture (`img/inward-hero.png`, now
  unused: branded box, (+) badge, dashed arrow, wooden fan). The banner keeps its CSS green
  gradient and shows two transparent PNGs as flex items on the right:
  `img/inward-box.png` (the same box cut out, "Acme" print painted over) and
  `img/inward-fan.png` (the matte black 3-blade flush-mount fan supplied 2026-10-12).
  Fan from lg, box too from xl; the heading never sits under them.
- 2026-10-12 — New Inward hero, take 2: richer gradient (`from-emerald-100/80 via-teal-100/60
  to-emerald-50/90`, emerald-200/80 border, p-6, shadow-sm). The box sits further left and an
  inline-SVG dotted arc (emerald-600, 2px, 4/4 dashes, open arrowhead) runs from the box down
  and up into the fan (xl+, with the box).
- 2026-10-13 — Estimate modal: Spares / Labour / Tax use the shared money-input attrs
  (`AMOUNT_ATTRS`: 0.00 placeholder, select-all on focus, decimal keypad). They start empty
  unless there is a real suggestion (spares from standard rates); a blank field saves as ₹0
  (EstimateForm.clean), so clearing a field mid-edit never errors or snaps back.
- 2026-10-13 — History stays visible after hand-offs.
  - Store › **Issued** is now the full issue history (was: only issues awaiting the
    technician): every receipt with an issue, on open and finished (dispatched/closed) jobs,
    latest handover first, capped at the latest 200. Card: job no. · receipt no., model,
    requested by, inward no., issued date/time, qty issued per part; green "✓ Issued" once
    the technician confirmed, blue "Awaiting technician" before that.
  - Workshop gets two read-only history tabs after the live stages: **Repair completed**
    (REPAIR_COMPLETED + READY_FOR_DISPATCH; tags "✓ Repaired" and "Pending desk check &
    packing" / "Packed — with logistics") and **Dispatched** (DISPATCHED + CLOSED jobs that
    left on a non-cancelled dispatch, latest 50, "✈ Dispatched on <date>"). Cards link to the
    job page (history) and the job sheet PDF; no workflow buttons, not draggable, not under
    "All stages", not on the board. Tabs are now 4 per row (8 tabs). REPAIR_COMPLETED left
    the "In repair" stage.
- 2026-10-13 — Dispatches of the Day headers: DATE · JOB · LOG/STG · INFO. The first column
  is now the date (dd/mm) for every row. LOG/STG: READY → PACKING, RTN UNREP → RET HOLD,
  held → HOLD-BAY, DISPATCHED → the courier logistics entered (uppercased; none or "Hand
  delivery" → HAND DEL). BAY-4 is gone.
- 2026-10-13 — Logo / wordmark repair + technician redraw. A partial rollback in another
  session had put back the old ringed `components/logo.html` and deleted
  `components/wordmark.html` while app.html / login.html / CSS / CLAUDE.md / tests still used
  the new version (login page 500). Restored both from that session's last write: the fan
  alone (blades + hub, turning anti-clockwise — unchanged) and the wordmark. The technician
  is redrawn after the approved reference: standing just after the last "e" (no longer
  leaning on it) — green cap (brim left), white face with navy outline and hair, navy shirt,
  green bib overalls with white pocket and two buttons, navy shoes, grey open-ended spanner
  raised beside the "e", left fist on the hip. `.fz-mascot`: left 0.5em, bottom 0.02em,
  height 1.48em; `.fz-e` padding-right 1em. static/img/logo.svg re-rendered.
- 2026-10-13 — The wordmark's technician is now the picture from the approved reference
  itself (`static/img/technician.png`, 194×278, cut out on a transparent background, the
  overlapping bit of the "e" removed), not a hand-drawn SVG — the user preferred the
  original. Use it as is; don't redraw it. `.fz-mascot` is an <img>: left 0.52em,
  bottom -0.02em, height 1.48em. The fan logo is unchanged.
- 2026-10-13 — Desk / Workshop / Store tidy-up.
  - Desk cards: "Estimate with customer" + "Awaiting payment" merged into one
    **Estimate & Payment** card (`estimate_payment` stage; the two old stage keys remain as
    list filters for the bell / dashboard links). "Beyond repair" reads **Unrepairable**.
  - Desk filters: the "Any stage" dropdown is gone (the stage comes only from the cards, kept
    as a hidden field). The status dropdown has just Open jobs / All jobs / Completed jobs
    (CLOSED) / Dispatched jobs (DISPATCHED, not closed yet).
  - Workshop history tabs (Repair completed, Dispatched) render as a compact table: Job ·
    Model | Technician (who marked the repair done) · Sender | ✓ Repaired <n>d ago + status
    | spares used (consumed qty) | Job history · Job sheet PDF links. The history branch of
    workshop_card.html was removed.
  - Store Issued, On hold and Returns are dense tables (one row each; On hold keeps "Parts
    arrived", Returns keeps "Received back" as small buttons). To issue stays as cards — it
    is the to-do list. store_card.html is now only the To issue card.
- 2026-10-13 — Dashboard and Reports merged into one **Dashboard** (`/dashboard/`;
  `/reports/` redirects there, the nine report pages stay at `/reports/<slug>/`). Sections:
  6 headline numbers (open + received today, on hold with payment/stock split, older than 10
  days, received / dispatched 30d and avg turnaround 30d, each with the change vs the previous
  30 days); **Open fans by step** (PIPELINE: each status in exactly one step — fixes the
  Reports page counting Estimate & Payment twice; new "Check & pack" step; "Unrepairable")
  with the oldest wait per step; **Technicians** (open fans picked up + repairs finished in
  30d, active users only); **Warranty mix · 30d**; received vs dispatched for 8 weeks (values
  on bars, tooltip, table); recent activity (compact list); the report links (managers only).
  Dropped: the Service Desk hero / Next up card (the Desk does that), the inward calendar and
  the completion donut. Menu: "Reports" removed. Landing: coordinators (and admin) → Desk,
  managers → Dashboard. `reports/templates/reports/dashboard.html` deleted (dead).
- 2026-10-13 — Approve spares modal, chargeable fans: every part starts **Chargeable** (the
  initial ignores any stale line billing). The summary never says "All parts covered (FOC) —
  no payment needed" on a chargeable fan — it was shown whenever the total was ₹0, i.e.
  before prices were typed (the spares have no standard rate). It now reads "Total spares
  billing amount: ₹X — will be added to customer estimate." plus "Enter the price for each
  chargeable part" while a price is missing. Switching a part to Covered (FOC) on a
  chargeable fan shows "FOC Waiver Applied: Approved by higher authority / special
  concession." on that line; the reason field becomes **Waiver remarks** (required, e.g.
  "Approved by Management / FOC goodwill waiver") with **Approved by**, and the Approve
  button stays disabled until both are filled (the server enforces the same). In-warranty
  fans unchanged.
- 2026-10-13 — Spares receipt PDF is now a **Spares requisition slip** (A5): Acme header
  with the reference no.; Job no., Date & time (when the request was raised), Customer name,
  Fan model, Requested by "<name> (Technician)"; a 3-column table Sl no. · Spare part name ·
  Qty (approved qty once approved — 0-qty parts left out — else the qty asked for); "Issued
  By" / "Received By" signature lines. Removed: the APPROVED / AWAITING APPROVAL stamp, the
  status subtitle, Rack / Approved / Issued / Returned / Billing columns, the chargeable total,
  issue lines and the billing / payment box. `documents.slip_context(receipt)` builds it.
- 2026-10-13 — static/img/logo.svg (PDFs, favicon) uses solid #0f172a fills: WeasyPrint
  dropped the gradient fills on the scaled/rotated blades, so PDF headers showed specks
  instead of the fan. `render_static_logo` now does the swap; re-run after logo changes.
- 2026-10-13 — Job sheet: the Dispatch & Delivery Details block follows the billing/payment
  line directly (it used to be pushed to the foot of each A5 copy by a spacer, leaving a big
  gap). The spacer now sits below it, so the sections stack tightly and only the "printed …
  by …" stamp stays at the bottom. Order per copy: header + job box, Customer | Fan, Job
  notes, Spares, Diagnosis & work, Billing / payment, Dispatch & delivery, stamp.
- 2026-10-13 — Spare Sheet (receipt PDF), final: the Acme logo artwork supplied by the user
  (`static/img/acme-logo.png`, 1000×336 — same art as acme-wordmark.png, higher res),
  title **Spare Sheet**, short serial "S.No: 00012" (last part of FZ/SR/26-27/0012, 5 digits)
  instead of the long reference; details are only Job no., Customer name and Date (no time,
  no fan model, no requester); an Excel-style bordered table (outer border, light gridlines,
  grey header row; Sl no. 45pt centred · name · Qty 60pt centred); "Issued By" / "Received
  By" fixed at the foot of every page, just above the "printed … by …" line (bottom margin
  30mm, margin boxes bottom-aligned on this sheet only).
- 2026-10-13 — Spare Sheet footer: no "Acme Service · printed … by …" line, and no page
  number on a one-page sheet. "Page x of y" appears only when the sheet runs past one page:
  `documents._receipt_pdf` renders once, counts the pages, and re-renders with
  `show_pages` if there is more than one (CSS can't test the page count).
- 2026-10-13 — Spare Sheet printed like the job sheet: two identical A5 copies side by side
  on one A4 landscape page (Store copy | Technician copy), dashed cut line in the middle,
  "Issued By" / "Received By" at the foot of each copy. Up to SLIP_ROWS = 16 parts per copy;
  a longer list carries on to another A4 sheet (Sl no. continues) and only then does "Page x
  of y" show — so the two-pass page count is gone. No printed-by line.
- 2026-10-13 — Job sheet conditionals and wording.
  - "Job Notes & Reported Issue" prints only when a real complaint (not the blank-inward
    placeholder) or an inward note was recorded.
  - "Received via <courier> (<docket>)" moved into the Fan / Product box.
  - The billing / waiver note is printed once — under the spares — and the Billing line no
    longer repeats it. Chargeable fans never say "Covered (FOC)": a free part reads
    "Chargeable — waived (₹0.00)" (the `line_billing` tag, so the job page too), the note
    reads "Waived off / Part waived (approved by …): …", and the Billing line "Chargeable —
    waived off, no charge" / "Chargeable — ₹X not received yet" / "Chargeable". In-warranty:
    "In warranty — covered (FOC), no charge" or "partial charge not received yet".
  - "Dispatch & Delivery Details" prints only once the fan is on a (non-cancelled) dispatch
    — no blank box to fill in by hand any more.
- 2026-10-13 — Spare Sheet details row: Job no. · Customer name · Fan model · Date & time,
  where the date & time is when the spares were requested (receipt raised_at, e.g. "12 Oct
  2026, 17:19"), not the inward date. Job sheet: each A5 copy is titled "Service Job Sheet"
  (under the logo); removed the company unit line ("Acme Service Workshop • Head Office"),
  the "Workshop / Office copy" / "Customer / Filing copy" labels and the job box's "Service
  and Repair Sheet" subtitle (company address / phone still print if configured).
- 2026-10-13 — Job sheet header: logo (38pt, balancing the box) on the left, the dark box now
  reads "JOB NO. #00011" (was "CUSTOMER JOB NO.") on the right; under that bar
  "SERVICE JOB SHEET" is centred across each copy, letter-spaced, with a hairline either side.
- 2026-10-13 — Job sheet header, take 2: one top row per copy — compact logo (24pt) on the
  left, "SERVICE JOB SHEET" (9.5pt bold, letter-spaced) centred between, the dark JOB NO. box
  on the right, all aligned to the top. The separate title line under the header is gone.
- 2026-10-13 — Job sheet header, take 3: top line = compact logo on the left and "SERVICE JOB
  SHEET" (11pt, letter-spaced) centred on the copy (grid 1fr | auto | 1fr); the JOB NO. box
  moved one line down, right-aligned, fixed 178pt wide so its values don't wrap. Company
  address / phone (when configured) sit to its left.
- 2026-10-13 — Job sheet header, take 4: the logo was being stretched sideways (a grid item
  stretches to its column) — now `justify-self: start`, 19pt tall, true proportions. The empty
  space under the logo is filled by moving the **Customer** box up beside the JOB NO. box
  (same height); **Fan / Product** runs full width below in two columns (model, job ref,
  received via | accessories, condition, purchase) via a 2-cell table (WeasyPrint sizes
  grid/flex boxes holding tables unreliably). Company details, when configured, sit top right.
- 2026-10-13 — Job sheet: "Fan / Product" is now **Received product details** — Model Name,
  Courier Name and Docket / LR No. (the inward courier, each only if entered), Accessories
  Received, Condition (only if noted), Purchase (if recorded). Job Ref No dropped (the JOB NO.
  box carries the number). Dates show a short time — "13 Oct 2026, 13:36" — via the new
  `{% date_time day moment %}` tag: datetimes use their own time; date-only fields (inward
  date, dispatch date) take the time from when the record was entered, only when it was
  entered that same day (a back-dated entry shows the date alone). The "Acme Service ·
  printed … by …" line is gone from the job sheet.
- 2026-10-13 — A fan's age stops when it is dispatched. New `JobUnit.dispatched_date` (the
  dispatch date logistics entered), set by `create_dispatch`, cleared by `cancel_dispatch`
  (the clock resumes), back-filled by migration 0008 from existing non-cancelled dispatches.
  `age_days` = inward → dispatched date (or closed / cancelled date), else → today. The desk's
  Age column still sorts by received date.
- 2026-10-13 — Job sheet "Received product details": Accessories Received now sits under
  Model Name (left column); Courier Name, Docket / LR No., Condition and Purchase on the right.
- 2026-10-13 — Desk status filter, redefined: **Completed jobs** = repair finished
  (`repair_completed_at` set) at any later stage — check & pack, ready, dispatched, closed;
  **Dispatched jobs** = left on a dispatch (`dispatched_date` set), closed or not. Before,
  they matched only the current status (Closed / Dispatched), so a closed job vanished from
  "Dispatched" and repaired-but-not-closed jobs weren't "Completed".
- 2026-10-13 — Job page › Details: "Reported issue" (full width) moved to the top of the list;
  in the middle of the two-column grid a short complaint left the right half of its row empty.
  A blank-inward placeholder shows "None given at inward"; the Inward line no longer ends in a
  stray "·" when there is no courier / docket.
- 2026-10-14 — Job page redesign (after the user's mock-up). Hero card: fan thumbnail (the
  matte-black fan image — fan models have no photos), job no. in extra-bold with the full
  number as a small reference pill, status / urgent / warranty badges, Job card on the right;
  model; map-pin + sender · phone · city; received date | age (clock, age colour); then the
  stage's primary action with a "More" menu. Tabs full width with icons, soft purple active
  pill (bg-purple-100/80 · text-purple-900 · border-purple-200). Below: tab content (7/12)
  | Timeline (5/12). "Job details" card: icon tile header and a two-column list with an icon
  per field (issue, condition, accessories, payment, warranty, inward ↗, purchase, created,
  priority pill, last change). Timeline: vertical line with colour-coded dots and a soft card
  per event (stage icon + colour via the `timeline_mark` tag, time right, who – note below);
  the History tab uses the same partial.
- 2026-10-14 — Job page hero: removed the fan thumbnail (it was the same stock image for
  every model). The title block now starts at the left edge of the card.
- 2026-10-14 — Ops board: removed the three "→" connector circles between the bay columns
  (plain gap-4 between them); the header badge reads "<n> ACTIVE JOBS" (was "STRIPS ACTIVE").
- 2026-10-14 — Job sheet: a repaired fan whose "Repair done" notes were left blank shows
  "Work completed: Fan tested and working fine (date, time)" instead of a bare date. Notes,
  when given, print as before.
- 2026-10-14 — Dispatching closes the job. `create_dispatch` moves each fan to DISPATCHED
  (kept in the history; reports count it) and straight on to CLOSED ("Closed on dispatch");
  DISPATCHED → CLOSED is allowed for Coordinator or Logistics. Cancelling a dispatch reopens
  closed jobs to their pre-dispatch status (new CLOSED → READY / RETURNED_UNREPAIRED rules,
  same guard) and clears closed_date / dispatched_date. Removed: the job page's "Close job"
  action and its view/URL, and the dispatch page's "Delivered — close all" (view/URL).
  `services.close_job` stays for jobs dispatched earlier. The status badge for Closed is an
  emerald "✓ Closed" pill. One-off: #00005, #00006, #00023 (dispatched, not closed) closed
  via the workflow (backup: backups/before-auto-close-2026-10-14.dump).
- 2026-10-14 — Job sheet "Received product details" balanced: left Model Name, Accessories
  Received, Condition (if noted); right Courier Name, Docket / LR No., Purchase Details
  (invoice · date). Values sit vertically centred beside two-line labels.
- 2026-10-14 — Fault categories retired completely: the Master Data card and list, the
  FaultCategory model and Diagnosis.fault_category column (migrations service 0009, masters
  0005 — no diagnosis used one), the record_diagnosis argument and the seed data. The "Faults
  by model" report became "Diagnosis results by model" (outcome per model).
- 2026-10-14 — Custom roles & feature permissions. Access is now feature-based: 21 features in
  7 groups (Desk, Ops Board, Workshop, Store, Dispatches, Reports, Setup & Masters —
  `accounts/features.py`), a `Role` per auth group holding its features (migration accounts
  0004 seeds the 6 built-ins with defaults matching their old access exactly; Admin = all,
  not editable). Every check — views (`feature_required`), services (`_require(user,
  feature)`), workflow rules (features per transition), job-page buttons, nav, badges, masters,
  landing page — asks `roles.can(user, feature)`. Added beyond the brief's list so every desk
  step has an owner: "Edit Estimates & record payments" and "Edit, hold, cancel & pack jobs";
  "View Analytics" = Dashboard, "Detailed Reports & Excel Export" = the /reports pages; Fan
  models + Senders share one feature, Couriers/Master data sit with "Manage Users, Roles &
  Master Data". Users › Roles & permissions (`/users/roles/`): list (features x of 21, people),
  "Create new role" / "Edit permissions" (name, description, grouped checklist with All/none
  per group; built-in names locked), delete only custom roles nobody holds. The user form lists
  every role (with its description) and links "+ Create New Role / Manage Feature
  Permissions". Workshop-only roles still don't get Ops board in the menu (they can open it).
- 2026-10-14 — Custom Excel export (Reports, `/reports/export/`, feature "Detailed Reports &
  Excel Export"; button on the Dashboard's Reports section). Filters: date range on inward /
  repair-completed / dispatch date; stage (In workshop, Awaiting approval / payment, At store,
  In repair, Check & pack, Ready, Dispatched = left on a dispatch, Closed, On hold,
  Unrepairable, Cancelled); billing (In warranty FOC, In warranty partial, Chargeable,
  Chargeable FOC waived); older than N days; technician; model / customer-dealer / city
  "contains". Column picker (19 columns; no Serial No. — the register has no serial numbers,
  per the brief). Money: Spares cost = chargeable parts, Repair cost = labour on the accepted
  estimate, Total billed = payments collected. "Count matches" first, then "Download Excel".
  Built server-side with openpyxl (the app's Excel library — SheetJS/exceljs are browser
  libraries): `core.excel.formatted_xlsx_response` — bold dark headers on light grey, fitted
  widths, ₹#,##0.00 and yyyy-mm-dd formats, frozen header row, auto-filter.
- 2026-10-14 — Job numbering is configurable (Master data › Job numbering,
  `/masters/job-numbering/`, feature "Manage Users, Roles & Master Data"). `NumberingSetting`
  (core 0002): prefix template with tokens {FY} 26-27, {YY}, {YY+1}, {YYYY}, {MM} (must end with
  / - _ or .), padding 3–6, reset never / 1 April (FY) / 1 January / monthly — the counter's
  period key (NumberSequence.financial_year widened to 10: "all", "26-27", "2026",
  "2026-10"). "Next running number" sets the current period's counter. New job numbers skip
  any number already used, so a lowered counter or a changed format never duplicates. Live
  preview in the page. Defaults reproduce FZ/SRV/{FY}/ + 5 digits, FY reset. short_no /
  display_no = the trailing digits of job_no (any template); search by number uses them.
- 2026-10-14 — Store page on phones: greeting "Hi <first name>" (the title stays "Store" from
  md); no menu (hamburger) or search buttons in the top bar and no bottom tab bar on this page
  (new layout blocks `menu_button` / `search_button`; the desktop sidebar is unchanged); the
  subtitle and the "Spare parts" button are gone (Spare parts stays in the sidebar). The four
  tabs sit 2 × 2 on phones, one row from sm. On hold: phone cards — job & model, sender and
  wait, the parts it waits for, the hold note, then a full-width "Parts arrived" — the table
  from sm. Checked at 375px: no page-wide horizontal scroll on any tab.
- 2026-10-14 — Workshop phone drawer: on /workshop the drawer's single "Workshop" item is
  replaced by the stage links with counts — All stages, To diagnose, Spares requested,
  Collect parts, In repair, On hold, Repair completed, Dispatched (`drawer_stages` from the
  view, rendered in _nav.html for the drawer only; the desktop sidebar is unchanged). Tapping
  one dispatches "workshop-stage" (the workshop component picks it — no reload) and closes the
  drawer; the active stage (Alpine.store("workshop"), kept in step by the page's tabs) is a
  bg-purple-100 / text-purple-900 / bold pill. Empty stages are dimmed and not tappable, like
  the page's tabs.
- 2026-10-14 — Store "To issue" cards: the metadata line is just "<sender> · requested by
  <technician>" (no FZ/SR/… receipt number). Workshop on phones: the stage pills under the
  greeting and the top-bar search button are gone — stages are picked from the menu drawer;
  the pills stay from md up (where there is no drawer).
- 2026-10-14 — Workshop greeting line is live: "There are <n> for diagnosis and <m> to collect
  parts" (counts of the To diagnose / Collect parts stages; "repaired today" still follows from
  md). Repair completed / Dispatched history on phones: cards instead of the wide table — job no.
  + model with a "✓ Completed" / "🚚 Dispatched" pill, technician · sender, completed /
  dispatched date & time and the billing badge (In warranty / Chargeable / partial / waived);
  the card opens the job. The table stays from md.
- 2026-10-14 — Store: "Issue parts" keeps you on the To issue list (redirect ?tab=issue, was
  ?tab=issued) with a toast "Parts issued for #… — waiting for the workshop to confirm. It's
  under Issued." Issued tab on phones: cards instead of the table — job & model with a status
  pill (blue "With technician" until the technician confirms, then green "✓ Issued"), sender ·
  requested by, the parts handed over with quantities, and an "Issued <date, time>" footer
  (tinted blue while waiting); tap opens the receipt. The table stays from sm.
- 2026-10-14 — Store › Issued on phones, take 2: a compact label/value card per handover — Job
  no. (opens the receipt), Fan name, Customer name, Spares & qty, Issue date & time — with a
  small download icon top-right for the spares receipt PDF. "Requested by" and the status
  pills / "waiting to confirm" note are gone from the phone cards (the sm+ table still shows
  the status).
- 2026-10-14 — Spare Sheet renamed **"Spare parts Requisition slip"**, centred across each
  copy's header bar (equal side columns: logo left, "S.No: 00012" right). The "Store copy" /
  "Technician copy" labels are gone; the two halves are identical.
- 2026-10-14 — Login page: dropped "Use the username given by your administrator."
- 2026-10-14 — **Stay signed in until "Log out".** The session cookie is persistent (survives
  closing the browser) and renewed on every request, with a one-year lifetime
  (`SESSION_IDLE_HOURS=8760` in settings, `.env` and `.env.example`). Only "Log out" ends it
  in practice. Failed-login lockout (axes) is unchanged.
- 2026-10-14 — **Dispatched fans show no running clock.** The age already stopped at dispatch;
  now the counter disappears too: the job page shows "Dispatched 14 Oct 2026" instead of
  "N days", desk rows show "Dispatched 14 Oct" instead of the age, search results show "—" in
  the Age column, and the Workshop › Dispatched tab shows "Repaired 14 Oct 2026" instead of
  "Repaired 1h ago". Fans still in the shop keep their counters.
- 2026-10-14 — **Help page simplified** (`templates/help.html`, steps in `core.views.HELP_STEPS`):
  seven short steps, each "what · who" plus one line naming the real button. It now matches
  today's flow: Desk packs, Logistics dispatches, and the job closes by itself. The old
  "Close the jobs once delivered" step is gone. Tips cut to three. "Contact support" became
  "Any doubts? Please reach out to Yuga or Dinesh. Why fear when they are here! 😊".
- 2026-10-14 — **Job numbers are FW00001**, one format everywhere: screens, job sheets, PDFs,
  exports and the database. The old FZ/SRV/26-27/00023 and the "#00023" short form are gone
  (`JobUnit.display_no` is `job_no`; `short_no` removed; the job page's grey full-number pill
  and the dispatch note's small second number are dropped). One continuous counter that never
  restarts (NumberSequence key "all").
  - **Inward numbers** follow: an inward takes the job number of its first fan (inward FW00007
    holds FW00007–FW00010). The separate inward counter (FZ/IN/…) is gone. A new job number
    skips any number already used by a job or an inward.
  - **Migration** `service/0010_job_numbers_fw` renumbers existing data and keeps the running
    number (FZ/SRV/26-27/00023 → FW00023). Clashes, e.g. two financial years' 00001, go to the
    end. It also rewrites history rows, status remarks ("Inward FW00002") and spare
    "learned from" notes. `core/0003` drops the date-token template and the reset rule for a
    plain `prefix` (FW). Dev DB backed up first: `backups/before-fw-numbering-2026-10-14.dump`.
  - **Master data › Job numbering** is now just Prefix (letters only, e.g. FW), Number padding
    and Next running number, with a live preview (FW00024).
  - Not changed: spare receipt / issue / dispatch numbers stay FZ/SR/26-27/0012 etc. (the slip
    shows S.No: 00012).
- 2026-10-14 — **Job sheet capitalises typed text** (Django `capfirst`): names, address/city,
  accessories, condition, reported issue, inward note, part names, billing note, findings, work
  done and couriers. "full fan" prints "Full fan". The stored text is unchanged.
- 2026-10-14 — Spare slip heading now uses the job sheet title's style: bold, uppercase and
  widely letter-spaced ("SPARE PARTS REQUISITION SLIP"; 10pt, .15em, against the job sheet's
  11pt, .18em, since it is twice as long). It stays centred between the logo, now 22pt, and
  "S.No: 00015".
- 2026-10-14 — **Full-app audit.** Results and fixes:
  - **Schema:** every FK is PROTECT and indexed, and records are never hard-deleted (users are
    deactivated), so nothing can be orphaned. A data check on the dev DB found no violations:
    each job's history ends at its current status, `dispatched_date` matches a live dispatch,
    inward number = first fan's number, no duplicate numbers.
  - **Indexes** (`service/0011_report_date_indexes`): `Inward.received_date`,
    `JobUnit.dispatched_date` and `StatusHistory(to_status, changed_at)`. These are the
    dashboard, report and export date filters, added before the tables grow.
  - **N+1 fixes:** the technician report ran 6 queries per technician; it is now a fixed 11.
    It also listed only the built-in "Repair technician" group; it now picks technicians by
    the `workshop.repair` feature, so custom roles count, like the dashboard. The job page went
    from 33 queries to 27: `active_receipt` / `latest_diagnosis` / `latest_estimate` reuse
    prefetched rows when a view prefetched them.
  - **Guard tests:** `tests/test_performance.py` checks that each of 20 pages runs the same
    number of queries with 1 or 4 fans at every stage.
  - **Concurrency** (`tests/test_concurrency.py`, real parallel connections): 8 inwards at once
    give 16 unique contiguous FW numbers; a double-clicked approve, two store users issuing the
    same parts, and two logistics users dispatching the same fan each happen exactly once; a
    save failing mid-inward leaves nothing and uses up no number. Stable over repeated runs.
  - **Permissions** (`tests/test_permissions_matrix.py`): for every feature, a one-feature
    custom role opens exactly its pages (21 pages) and gets the "Not allowed" 403 elsewhere.
    Signed-out visitors are sent to login; Admin opens all; no role sees only Help. Sign-in
    tests cover hashing (PBKDF2 in the real settings), wrong passwords, deactivated users (signed
    out on their next request) and the axes lockout after 5 tries (429).
  - **Load:** gunicorn (3 workers, the prod config) under 30 users at once, with no pause
    between clicks: 300 requests, 0 errors, ~27 req/s, p95 1.6 s from queueing. One user:
    p50 80 ms, p95 164 ms. Excel export DB time is 13–22 ms with several filters at once.
  - **Front end:** the server-backed inputs are debounced (250–350 ms; spare search 150 ms
    with abort). The only timer is the ops board's clock, which makes no network calls. No
    polling.
  - **UI fix:** at phone width the Spare parts master was 749 px wide. The Actions header's
    `sr-only` label (absolutely positioned) escaped its non-positioned `overflow-x-auto`
    wrapper. The wrappers holding `sr-only` cells (spares list, store tables) are now
    `relative`. Sweeps at 375 px (19 pages) and 768 px (11 table pages): no sideways
    scrolling, no console errors.
  - **Accessibility:** the job page tabs now have `role="tab"`, `aria-selected` and
    `role="tabpanel"`.
  - **PDFs:** all 23 job sheets, 16 spare slips and 6 dispatch notes in the dev DB render and
    pass. Job sheets: one page, "SERVICE JOB SHEET", FW number with no "#", no printed-by
    line, the "Fan tested and working fine" fallback. Slips: spaced uppercase heading, serial,
    no copy labels, signatures in the bottom 15 %. The one inward date without a time is a
    back-dated entry, by design.
  - Not applicable here: `npm run test` / `test:e2e` / `build` (no Node; Tailwind is the
    standalone CLI) and JWT (Django sessions). Job numbering reset rules were removed earlier
    today on request (FW00001 never restarts).
  - `check --deploy` warns about HSTS, SSL redirect and secure cookies only because
    `DJANGO_HTTPS=false` on the plain-HTTP office LAN; `prod.py` turns them on with HTTPS.
- 2026-10-14 — **Dispatch note removed** (not needed). The "Dispatch note" button on the
  dispatch page is gone. Removed in the backend too: the `dispatch/<pk>/note.pdf` URL,
  `documents.dispatch_note`, and the templates `pdf/dispatch_note.html` and
  `pdf/_head.html` (used only by the note). The old address now returns 404 (tested). The
  README and the login page no longer mention it. The dispatch record itself (consignee,
  courier, docket, freight, fans) and Cancel are unchanged. The only PDFs left are the job
  sheet and the spares requisition slip.
- 2026-10-14 — **Spare slip: details in two boxes** under the heading.
  - **Left box** (label | value rows): Job no., Customer name, Fan model, and Date & time,
    which is now when the **desk approved** the request (`approved_at`). Before approval it
    reads "Not approved yet".
  - **Right box**: Requested by (the technician who listed the spares) and Request date &
    time (when they sent it, `raised_at`), each label above its value so the date stays on
    one line.
  - Built as a two-cell table rather than a CSS grid: in WeasyPrint the grid left empty space
    under the boxes; the table keeps both boxes the same, tight height. No extra queries (the
    technician was already loaded). Tests cover both boxes and the not-yet-approved case.
- 2026-10-14 — **Spare slip details: two compact bordered tables of 3 rows.**
  - **Left:** Job no., Customer name, Fan model. The date moved out of this table.
  - **Right:** Requested by, Requested date (`raised_at`), Approved date (`approved_at`; "Not
    approved yet" before the desk approves).
  - **Look:** smaller text (labels 6.3pt, values 8pt) and tighter padding. Styled like the parts
    table below: 1pt outer border, gridlines between every cell, grey label column. Both
    tables are the same height.
- 2026-10-14 — **Workshop on phones opens on the most urgent stage, and stays put after
  actions.**
  - **Default stage:** with no `?stage=` in the URL, the server works out `priority_stage`,
    the first stage with jobs in workflow order: To diagnose → Spares requested → Collect
    parts → In repair → On hold → Repair completed → Dispatched ("all" when everything is
    empty). Phones (under 768 px) open on it; tablets and desktops still open on "All
    stages". Bell links with `#stage` still win.
  - **Stays put:** the stage is now always written to the URL, `?stage=all` included, so a
    deliberate "All stages" is never overridden. Every action comes back to that address:
    diagnosis (HTMX, back to the current URL), "I received the parts" (`next` = the current
    page), and Complete repair (the card passes `?next=`, the form carries it through the
    POST; outside addresses are refused and go to plain /workshop/).
  - **Emptied stage:** after finishing the last job in a stage the page stays on it and says
    so ("Nothing left to diagnose.", "No parts to collect.", …), with a "Next: <most urgent
    stage> (n) →" button instead of a blank screen.
  - Tests cover the priority order, the history fallback, URL stages kept (including
    `all`), the empty-stage prompt, and the return address for diagnose and complete repair.
- 2026-10-14 — Workshop › Dispatched: no technician name. The phone cards show just the sender
  ("Dinesh", not "Muthu · Dinesh"). The tablet/desktop table's column is "Sender" instead of
  "Technician · Sender". The Repair completed tab still shows who repaired the fan. Tested.
- 2026-10-15 — **Hosting on acme-server.** The app runs as the Docker production stack on
  port **8100**; the server's own nginx keeps 80/443 for its other apps.
  - **Links:** office Wi-Fi http://192.168.1.45:8100; Tailscale app
    http://gatepass.example.ts.net:8100; public https://fz-service.example.ts.net.
  - **Why its own Tailscale name:** Funnel only allows ports 443, 8443 and 10000, and on the
    server's name ("gatepass") they already serve Gate Pass, FanIQ and MailStream. So
    `docker-compose.funnel.yml` adds a Tailscale container, node `fz-service`, that publishes
    the app's nginx with Funnel. Plain HTTP stays on the LAN, so `DJANGO_HTTPS` stays false;
    the Funnel host is in ALLOWED_HOSTS and its https:// origin in CSRF_TRUSTED_ORIGINS.
  - **Fresh start:** only the 306 fan models and 6 couriers were carried over from dev
    (loaded once by the install script); everything else starts empty, job numbers at FW00001.
- 2026-10-15 — **Inward and priority batch.**
  - **Dashboard › Technicians:** people whose role can repair fans, or who repaired lately.
    Admins (superuser or Admin role, which holds every feature) show only while a job open
    in the workshop is under their name.
  - **Inward drafts:** the New Inward form autosaves to this browser's localStorage as you
    type, per user (`fz-inward-draft:<user id>`). "Save as draft" saves at once. Opening the
    page with a draft waiting shows "You have an unsaved inward draft. [Resume draft] [Start
    new inward]". Resume rebuilds every fan row and fills every field, firing the same events
    as typing. A submitted form clears the draft, unless an older one is still waiting for a
    choice. Drafts live per device by design: no database table for half-typed forms.
  - **Franchise:** the sender type `branch` is now labelled **Franchise** (value unchanged,
    migration masters/0006) and is the default on New Inward; Customer / Dealer / Site are one
    click away.
  - **Sender name look-up:** the name now comes first, before the mobile number. Typing 2+
    letters lists known senders (`/lookup/sender-names/`: name, mobile, type, city, address,
    past fans). Picking one fills name, type, city and mobile; the mobile then loads the
    known-sender panel with the repair history, which now also shows the address.
  - **Purchase details:** invoice no. (left) and purchase date (right) show once a warranty is
    chosen, chargeable too, and are now kept for chargeable fans (they used to be cleared).
  - **Physical condition:** Good / Not good (`JobUnit.condition_good`, migration service/0012).
    Not good needs a note ("Describe physical condition / defects…", stored in
    `physical_condition`); Good clears it. The job sheet and job page show "✓ Good", or for a
    Not good fan just the note ("Scratches on canopy"; no mark or label, changed same day). The migration sorted existing free text: "good"-like text became
    Good, other text became Not good with the text kept, blank stayed unset (shown as before).
    The edit form has the same choice.
  - **Urgent pinned:** `JobUnitQuerySet.urgent_first()` puts urgent jobs on top of every
    Workshop stage, the Ops board bays, the Store's To issue and On hold, and the Desk under
    any sort. Shown with a red "🚨 URGENT" pill (`{% urgent_badge %}`) and a red edge.
  - **Yesterday:** a "Yesterday" button beside Received date. The date picker itself (with
    its Clear button) belongs to the browser and can't be changed from the page.
- 2026-10-15 — Job sheet: the invoice no. and purchase date are two rows in "Received
  product details" ("Inv. No.: FR265256142" / "Purchase Date: 14 May 2026"). They used to
  share one "Purchase Details" row. Each row shows only when recorded.
- 2026-10-15 — **New flow: the store packs, the desk reviews; unrepairable fans can be
  replaced.**
  - **Lifecycle:** Repair done → **Store packs** (Packing page, "Packed" → status *Packed –
    desk review*) → **Desk reviews** ("Send to dispatch" → Ready for dispatch) → Logistics
    dispatches. The desk no longer packs: `packed` needs the new feature `store.pack`, and
    `send_to_dispatch` needs `desk.manage_jobs`. No-fault fans go through store packing too.
  - **Store pages:** Store is split into **Spare issue** (`/store/spares/`: To issue / Issued
    / On hold / Returns) and **Packing** (`/store/packing/`: To pack / With the desk), both in
    the menu drawer, which is back on the store pages. `/store/` forwards to Spare issue
    (keeps `?tab=`). A packing-only role lands on Packing.
  - **Unrepairable:** in the Diagnose window the technician picks **Return as it is**
    (unchanged: desk → Return unrepaired → dispatch) or **Replacement required** (new outcome
    `replacement` → *Replacement requested – at store*). The store sees a "Replacement
    Request" card at the top of To issue: "Issue replacement" (choose the fan model, default
    the same; saved as `JobUnit.replacement_product` / `replacement_issued_at`) → *Replacement
    issued – to pack* → Packing → desk → dispatch. "Out of stock" holds it under On hold until
    Parts arrived. The desk may still switch to Return as it is.
  - **Roles:** `accounts/0005` gives the built-in Store role `store.pack` and updates the
    built-in role descriptions. Custom roles need it ticked on Users › Roles.
  - **Everywhere else:** the Desk card and pill "Packed – review" (with a row button), store
    "Packing at store", "At store" includes replacements. Bell and menu badges: desk review,
    fans to pack, and Spare issue (which now counts exactly the To issue tab: parts already
    handed out wait under Issued). Ops board: packing and replacements in "In store", packed
    fans in "Ready" as REVIEW. Workshop history, dashboard pipeline, the Excel export stages,
    the job sheet and job page (replacement line), help steps and seed_demo all follow. The
    dashboard's "repaired" count leaves out no-fault fans.
- 2026-10-15 — **Replacements need desk approval first.** A technician's "Replacement required"
  now lands at *Replacement – awaiting desk approval* (`replacement_pending`, migration
  service/0014), not straight at the store.
  - **Desk:** "Approve replacement" (feature `desk.approve_spares`; job page and desk row
    button) sends it to the store's To issue list. "Return as it is instead" declines it.
    Shown as the Desk card "Replacement to approve", the pill "Replacement Approval (n)" and
    the bell "Replacements to approve".
  - **Technician:** can still change the diagnosis until the desk decides, as with a spares
    request.
  - **Full path:** technician → desk approves → store issues the replacement → store packs →
    desk reviews → logistics dispatches.
  - **Elsewhere:** the Ops board shows it in "In workshop" as REPL APPR; the Workshop history
    says "awaiting desk approval"; the Excel export counts it under approval / payment.
- 2026-10-15 — **Promised date removed** everywhere: the model field (migration
  service/0015), the edit form and the job page. **Job age** is days since the received
  date, everywhere: lists, workshop cards, the Ops board chip (its tooltip no longer mentions
  time in stage) and the dashboard's "Open fans by step", whose column was "Oldest wait" (time
  in the step) and is now "Oldest" (days since the oldest fan there was received). The Store's
  On hold "waiting Nd" still counts from the hold.
- 2026-10-15 — **Notifications (the bell).** `core.models.Notification` (one row per person;
  migration core/0004), sent by `core/notify.py::notify(feature, message, url, actor)`.
  - **Who gets them:** active users holding the feature through an operational role. The
    Admin role alone doesn't count, so admins' feeds stay clean unless they also hold, say, the
    Technician role. The person who caused it is left out. Saved in the step's transaction,
    so a failed step sends nothing.
  - **New inward** → `workshop.diagnose`: "New inward FW00012 (DAIZY) received and awaiting
    diagnosis." (one notice per box: "… 4 fans (…)").
  - **Spares request** → `store.issue`: "Spare request FW00012 raised by Muthu for DAIZY."
  - **Repair completed, no fault found, replacement issued** → `store.pack`: "Job FW00012 is
    ready for packing."
  - **Packed** → `desk.manage_jobs`: "Job FW00012 has been packed and is ready for review."
  - Job numbers are written without "#", as everywhere since FW numbering.
  - **The bell:** the badge is the unread count. The dropdown lists the latest 8 (unread
    highlighted; opening one marks it read and goes to its page) with "Mark all read",
    then "Needs your attention". It stays live by polling `/notifications/?after=<id>` every
    20 s while the page is visible: one small query, no websockets. New ones also pop up as
    clickable toasts with a bell icon. Page bell data is one query, so the desk stays within
    its query cap.
- 2026-10-15 — **Favicon: the technician** (from `static/img/technician.png`, trimmed and
  centred on a square): `favicon.ico` (16–64 px), `favicon-32.png`, `favicon-192.png`, and
  `apple-touch-icon.png` (180 px on white, since iOS fills transparency with black). Linked
  in `templates/base.html`. `/favicon.ico` redirects to it for browsers that ask on their own.
  `static/img/logo.svg` stays for the PDFs.
- 2026-10-15 — **Browser push notifications** (pop-ups on the phone or computer, even when the
  app is closed). Every bell notification is also sent as a Web Push to each of the
  recipient's devices that turned it on.
  - **Devices:** the bell's "Turn on" asks the browser's permission and saves the device
    (`core.models.PushSubscription`, migration core/0005; `/notifications/push/subscribe/`,
    `/unsubscribe/`). The same device signing in as someone else moves to that person.
  - **Sending:** `core/push.py` with pywebpush (VAPID), after the step commits, on a
    background thread so nobody waits; a device the push service reports gone (404/410) is
    deleted. Payload: title "Acme Service", the message, the technician icon, and a link
    that opens the job and marks the notice read. The service worker `/sw.js` (served from the
    root, so it covers the whole site) shows it and opens or focuses the app when tapped.
  - **Keys:** `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` in `.env`, one pair per server
    (`python manage.py vapid_keys`); changing them means every device turns alerts on again.
    Without keys the switch is hidden and the in-app bell works as before.
  - **Limits:** browsers only allow push on HTTPS (or localhost). On the plain office link
    the bell points staff to `FZ_PUBLIC_URL` (https://fz-service.example.ts.net). iPhones
    only allow it for the app added to the Home Screen (iOS 16.4+);
    `/manifest.webmanifest` and the Apple meta tags make that possible.
  - **Checked:** a real request to Google's push service was signed and answered (410 for a
    made-up device). The built-in test browser can't receive pushes, so the first real
    device test is on a phone after deploy.
  - **New packages:** pywebpush 2.5 and its dependencies, pinned in requirements.
- 2026-10-15 — Job sheet dates: **Inward Date** (in the job-number box) is now when the inward
  was entered in the app (`Inward.created_at`, with the time). **Received Date** (the day the
  box arrived, as typed on the form) heads the right column of "Received product details". The
  two differ for back-dated entries.
- 2026-10-15 — **Job age counts from the inward date** (the day the entry was made in the app,
  `Inward.inward_date` = local date of `created_at`), not the typed received date. This
  replaces "age from the received date" earlier the same day.
  - **Changed to the inward date:** `JobUnit.age_days` (lists, workshop cards, Ops board chip,
    "Older than 10 days", Excel "Age"), the desk's age sort (new index on
    `Inward.created_at`, migration service/0016), the dashboard's "Open fans by step" and
    average turnaround, the turnaround and pending reports (their column is now "Inward"),
    and the date shown under each job number in the desk table and lists.
  - **Still the received date:** "received today / 30d" counts and charts (they count boxes
    arriving), the desk table's "Received from/to" filter, and the fan's purchase age at
    arrival.
  - **Excel export:** "Inward Date" is the entry day; a new "Received Date" column and a
    "Received date" filter option sit beside it.
- 2026-10-16 — **Dispatch: Dispatched to, Contact mobile, Address and Freight charges removed**
  (unused). The Dispatch desk now asks only for Dispatch date, Courier name, Docket / LR no.,
  Invoice ref. and Remarks.
  - **Backend:** the four columns were dropped from `Dispatch` and its history table
    (migration service/0017). Values already saved on old dispatches are deleted with them.
    `DispatchForm` and `services.create_dispatch` take only the five fields above. The desk no
    longer prefills the address from the sender master.
  - **Who it went to:** the dispatch list and dispatch page show "To" as the senders of the
    fans in the dispatch (`Dispatch.consignees`, prefetched, so the list's query count stays
    flat). The list lost its Freight column, the dispatch page lost Address and Freight, and
    the job page's dispatch line drops the name.
  - **Wording:** the built-in Logistics role description no longer mentions freight
    (migration accounts/0006), and neither does the login page card.
- 2026-10-16 — **Sender type "Showroom"** added after Franchise (stored value `showroom`;
  migrations masters/0007 and service/0018, choices only, no data change). It appears in
  the inward form, the job filters, the job sheet and the known-sender lookup. Franchise
  stays the default.
- 2026-10-16 — **"Edit job details" now corrects the inward too.** The window (job page ›
  Edit) has three sections:
  - **A. Customer & sender:** sender name, mobile number, sender type, city / location.
  - **B. Inward & logistics:** received date (with the Yesterday button), courier / hand
    delivery, docket / LR number, no. of boxes, inward remarks.
  - **C. Fan & product:** fan model, sweep size, warranty, priority, purchase date, purchase
    invoice ref., reported issue, accessories received, physical condition (the defects note
    shows only for "Not good").
  - **Shared inward:** A and B belong to the inward, so a change there applies to every fan in
    that inward. The window says so when the inward has more than one fan. C is this fan only.
  - **Rules:** the same checks as New Inward (10-digit mobile, city required, defects needed
    for "Not good"), plus a purchase date can't be in the future. Both parts are checked
    together, and nothing is saved if either has an error. Only fields that were actually
    edited are written.
  - **Sender master:** editing any sender field refreshes the sender master the same way a
    new inward does (`upsert_sender`: a new mobile finds or makes that sender). Changing only
    the logistics leaves the sender master alone.
  - **Permissions:** still `desk.manage_jobs`, open jobs only.
  - **Design:** this is the app's HTMX modal (`JobDetailsForm` in service/forms.py, saved by
    `services.update_job_details(job, user, job_changes, inward_changes)`), not a separate
    JSON `PATCH /api/jobs/<id>` endpoint (the app has no JSON API).
- 2026-10-16 — **"Auto-copy from above" removed** from New Inward › 2. Fans in the box. "Add
  another fan" now always adds a blank row; the on/off switch and the "New rows copy the
  model and details from the row above" line are gone. Drafts still restore every row as
  typed.
- 2026-10-16 — **Coordinator queues, Cover Absentee Duty and Take Over** (service/queue.py).
  - **Channels:** Franchise / Dealer (sender types Franchise, Dealer) and Customer / Showroom /
    Site (Customer, Showroom, Site): `masters.Channel`, `channel_of()`. A job's channel is
    *derived* from its inward's sender type (`JobUnit.channel`), not stored a second time, so
    editing the sender type (Edit job details) can't leave a stale channel behind.
  - **Owner:** new `JobUnit.assigned_coordinator` (migration service/0019). Set at inward entry
    to the person saving it, if they coordinate jobs (`roles.coordinates_jobs`: desk.manage_jobs
    through a non-Admin role). An admin's entries stay shared (NULL), in every queue. The
    migration gave existing jobs to the coordinator who entered their inward; the rest stay
    shared.
  - **My Queue Only (default after sign-in):** a coordinator sees only their own and shared
    jobs on the desk (cards, table, counts, Excel export), the ops board (bays and departures),
    the workshop, the store pages, the dispatch desk and the dispatches list, and the menu
    badges. The segment bar can't get round it (user's choice, 16 Oct).
  - **Cover Absentee Duty:** the switch in the top bar (on the ops board, beside its segments).
    It shows teammates' jobs too, each tagged "ON LEAVE COVERAGE · name", with a "⚡ Take Over
    Job" button in the desk row and on the job page. The mode is kept in the session.
  - **Take Over Job** (`services.take_over_job`): only by a coordinator, only on an open job.
    It sets the owner and adds a timeline note: "Job reassigned from A to B
    via Absentee Coverage." A shared job offers "Assign to me". Notes are StatusHistory rows
    with blank statuses (`workflow.record_note`, `is_note`). Reports count by to_status, so
    notes never count as a step. The timeline shows them as "Reassigned", the dashboard's
    recent activity shows their text.
  - **Segments:** My Queue | Franchise & Dealer | Customer / Showroom / Site | All Jobs on the
    desk, ops board and workshop (`?queue=`, remembered in the session). People without a
    queue (technicians, store, logistics, managers, admins) get the three channel segments,
    default All Jobs.
  - **Notifications:** "packed, ready for review" now goes only to the job's coordinator
    (`notify(..., only=)`), to every coordinator for shared jobs or when the owner can't get it
    (inactive / no longer a coordinator).
  - **Ownership tags:** store spare-request and replacement cards show Coordinator, Technician
    and a 🔵 / 🟢 channel badge. The requisition slip has Coordinator (right box) and Channel
    (left box), four rows each now. The job page shows Coordinator and the channel badge.
  - **Not done:** no per-coordinator channel setting. "My Queue" is ownership, which follows
    who entered the inward (user's choice, 16 Oct).
- 2026-10-16 (later) — **Queues simplified to one switch: My Queue | All** (top bar; on the ops
  board, in its header on laptops). "Cover Absentee Duty" is now "All". The segment tabs are
  gone: My Queue / Franchise & Dealer / Customer / Showroom / Site / All Jobs on the desk, ops
  board and workshop (they did the same as the switch, or filtered by channel). The channel
  stays as a badge on the job page, the store cards and the requisition slip. People without a
  queue have no switch and see every job, as before.
  - **Kept:** My Queue still includes shared jobs (an admin's entries), so nothing falls
    between the two queues. On All, a teammate's jobs keep the ON LEAVE COVERAGE tag and Take
    Over Job.
  - **Code:** `Queue.apply`/segments removed, everything uses `Queue.lock`. The session key is
    now `queue_all`, and the switch posts to `/queue/` (`queue_switch`).
- 2026-10-16 — **Workshop is first in, first out.** Each work stage (To diagnose, Spares
  requested, Collect parts, In repair, On hold) lists the oldest job number first. Urgent jobs
  stay pinned on top. Repair completed (a record) keeps the latest on top, and Dispatched keeps
  the latest dispatch first. The desk and ops board are unchanged (newest first).
- 2026-10-16 — **Workshop › To diagnose cards show the accessories** on the complaint's line:
  “Not working” | Acc: Blades, canopy (small, semibold, near-black). Nothing is added when no
  accessories were written. "None" shows as "Acc: None". With no complaint, the line is just
  "Acc: …". Only on To diagnose, where the technician first handles the fan; later stages keep
  just the complaint.
- 2026-10-16 — **Replacement: a specific part or the entire fan.** When the technician picks
  Not repairable › Replacement required, they now choose **Replace specific part / accessory**
  (with the part's name) or **Replace entire fan unit**.
  - **Default:** a part when the fan came with accessories. "None", "Complete fan", "Full set"
    and the like count as no separate part, so the default is the entire fan.
  - **Part box:** suggests the fan's accessories one by one ("Blades, canopy & remote" → three),
    then the spare parts listed for its model. Any other name can be typed. The part is
    required when "part" is chosen.
  - **Saved:** `JobUnit.replacement_item_type` (part / full_fan) and `replacement_part_name`
    (migration service/0020). Changing the diagnosis to anything else clears them. The
    timeline reads "Unrepairable – replacement: Capacitor 1". Older requests (no type) count
    as the entire fan.
  - **Desk:** the job page says "Requested item: Capacitor 1 (Replacement)" (or "Entire fan
    unit") while it waits for approval and at the store. The desk row shows it above "Approve
    replacement".
  - **Store:** To issue cards and the On hold list carry "🟣 Replacement request: Capacitor 1".
    The card's item line is the part. For a part, Issue replacement has no fan-model picker
    ("Issue part", remarks only). The history says "Replacement part issued: Capacitor 1",
    and out of stock says "Replacement not in store: Capacitor 1". Packing shows a
    "Replacement part" row. The job page and job sheet say "replacement part issued /
    Replacement part: …".
  - **Not done:** there is no stock count for spares (as before). Issuing a part records it but
    doesn't decrement anything.
- 2026-10-16 (later) — **A part replacement is a replacement receipt.**
  - **Part to replace:** now a live type-ahead over the spare parts catalogue (the same search
    as the spares list, now with the rate). Picking a part binds its catalogue id
    (`replacement_spare_id`); the quick-pick chips stay (accessories, plus the model's spares
    with their ids). A typed name, or one retyped after picking, is matched to the catalogue
    or added to it (`catalog.learn`, flagged for review), like typed-in spares.
  - **Saved as a spare:** at the request, a one-line `SpareReceipt` of kind REPLACEMENT
    (`ReceiptKind`, migration service/0021) is raised with its own number: the part, qty 1,
    the catalogue rate, remark "Replacement". It shows in the job's Spares tab (tagged
    Replacement).
  - **Same flow as the receipt:** approving the replacement approves the receipt. Issuing the
    part in the store issues it: qty issued 1, an issue number, and no technician
    confirmation (the part goes to packing with the fan). It then appears under the store's
    Issued tab and in the spares report like any issued part. A changed request, or "Return
    as it is", cancels it. The entire fan raises no receipt.
  - **Still the replacement workflow:** the job keeps its replacement steps (desk approval →
    store To issue card → Packing), not the spares steps (pay / technician receives / repair).
  - **Requisition slip:** a "Type: Replacement request" strip under the title ("Type: Spares
    request" on ordinary slips) and a Type column reading "Replacement" on replacement slips.
    Coordinator and Requested by were already on it. Long customer names and fan models now
    wrap inside their box instead of running into the next one.
  - **Download receipt PDF:** on the store's replacement card, in the desk row of a
    replacement waiting for approval, and (as before) on the job page.
- 2026-10-16 (later) — **A replacement can be for several parts.** "Part to replace" (one name)
  became **Parts to replace**: the same picker as the spares list (catalogue type-ahead, add a
  new part by name, a quantity for each). The quick-pick chips add to it (accessories by name,
  the model's spares by catalogue id). All the parts go on the one replacement receipt.
  `job.replacement_part_name` lists them ("Capacitor 1.8uF, Remote ×2") wherever the request
  shows. The form no longer has replacement_part / replacement_spare_id. Parts post as
  spare_id / spare_qty / spare_name, and `record_diagnosis(..., replacement="part",
  spare_lines=...)` takes them. Only one picker is on the page at a time (both in x-if
  templates).
- 2026-10-17 — **Diagnose › Replacement simplified.**
  - **Choice:** after "Not repairable", just the two titles (Return as it is / Replacement
    required), with no explanatory text.
  - **Replacement view:** choosing Replacement collapses that to a "Replacement required"
    header (with "Return as it is instead") and two fields. **Part to replace** is the
    catalogue search, several parts allowed, and offers "Full fan — replace the entire unit".
    **Remarks** is optional.
  - **Removed:** the Part / Entire fan toggle and the suggestion chips.
  - **Routing:** parts picked = a part replacement (a replacement receipt). Nothing picked, or
    "Full fan" / "Entire fan" / "Whole fan" typed in (`forms.names_the_whole_fan`, never
    learned as a spare), = the entire fan.
  - **Remarks:** saved as `JobUnit.replacement_remarks` (migration service/0022) and on the
    replacement receipt. They're added to the timeline note, and shown with the requested
    item on the job page, in the desk row and on the store's replacement card.
- 2026-10-19 — **The desk remembers its list.** The desk saves the query of the list on show
  (stage card such as Replacement Approval / Spares Pending, filters, sort, page) in the
  session on every render, the table's HTMX re-filters included. "Back to desk" on the job
  page, and the redirect after Approve replacement / Send to dispatch when posted from the
  job page, go back to that list (`desk_list_url`). Opening the desk from the menu (plain
  /desk/) starts over on the default list. The queue switch (My Queue / All) was already kept
  in the session.
- 2026-10-19 — **Requisition slip: the "TYPE: …" strip removed.** The two boxes follow the title
  bar directly. Replacement slips keep the Type column ("Replacement") in the parts table.
- 2026-10-19 — **Back to the desk always shows current data.** The app is server-rendered, so
  there's no client query cache. The stale lists came from the browser's back-forward cache
  and HTMX's history snapshots (the desk table pushes its filters to the address bar).
  - **No-store:** signed-in HTML pages are sent no-store (`core.middleware.FreshPagesMiddleware`,
    plus Vary: HX-Request). PDFs, exports and static files are untouched.
  - **No HTMX snapshots:** `historyCacheSize: 0` with `refreshOnHistoryMiss`, so Back to a
    filtered list reloads it from the server.
  - **Fallback:** a `pageshow` handler reloads a page the browser restored from its
    back-forward cache anyway.
  - **Refresh on return:** the desk (`#desk-live`: counts, pills, stage cards, table) reloads
    in place when the tab comes back after a minute or more, unless a modal is open or a
    field has the focus.
  - **Already fresh:** steps done from the desk or a modal already end in a full page load.
- 2026-10-19 — **Whole-fan replacements get a requisition slip too.**
  - **The receipt:** "Replacement required" with nothing picked (the entire fan) now raises a
    replacement receipt as well, with its own number and no part lines (spare-part lines
    must name a catalogue part, and a fan isn't one).
  - **Its one item:** the fan, `SpareReceipt.fan_item` = "<model> — complete fan unit". That
    is the model the store hands out once issued, else the customer's. It shows as the row on
    the slip (Type: Replacement, Qty 1), in the job's Spares tab and in the store's Issued
    list.
  - **Same lifecycle as a part replacement:** approved with the replacement, issued by the
    store with it (issue number, no technician confirmation), cancelled if the request
    changes or the fan is returned as it is.
  - **Download receipt PDF:** shows for any replacement with a slip, on the store card and in
    the desk row. The desk row checks for a slip inside the list's own query (no extra
    query per row).
  - **Older requests:** whole-fan replacements from before this change have no receipt, so
    no slip.
- 2026-10-19 — **Older replacements get their slip:** `manage.py backfill_replacement_receipts`
  (`--dry-run` lists only). It gives every replacement request without a live replacement
  receipt one. The status follows where the job got to: raised (at the desk), approved (at the
  store or held) or issued (with an issue already confirmed). Parts come from the part names on
  the job; a whole fan has no lines. Returned-as-it-is and cancelled jobs are skipped. The
  request is the technician's "awaiting desk approval" step, or for the older flow their
  first "requested" step. Running it again does nothing. Run once after deploying. Locally it
  did FW00014, 25, 26, 28 (entire fan) and FW00029 (remote 2.2f).
- 2026-10-19 — **Fewer steps, easier finding** (staff said the app felt hard). From a walkthrough
  as a technician (phone), the desk (laptop) and the store (phone):
  - **Workshop:**
    - **Stage buttons on phones:** the stages are now a row of buttons with counts at the top.
      They were only in the ☰ menu. The active one scrolls into view.
    - **Find a job:** a box that filters the cards of every live stage as you type (job no.,
      model or customer).
    - **Collect parts:** the parts the store has handed out come first; those it hasn't
      issued yet follow under "Waiting for the store to issue". The greeting counts only the
      ready ones ("4 with parts ready to collect", not 8).
  - **Store:**
    - **Page switch on phones:** Spare issue | Packing as two buttons with their counts. They
      were only in the menu.
    - **Find a job:** the same box, filtering To issue, Issued and On hold on Spare issue, and
      the cards on Packing.
  - **Desk:** the table rows carry the next step. Approve spares (spares requested / payment
    received), Customer response (estimate sent) and Record payment (awaiting payment) each
    open the same window as on the job page and come back to the list. Approve replacement
    and Send to dispatch were already there. The estimate response now returns to where it
    was opened, like the payment and approval windows.
  - **Left as they were:** the desk's spares approval already takes the payment in the same
    window. Issue parts, Packed and Repair done are already one tap / one form each.
  - **Walkthrough users:** the ux_* users created for it were removed afterwards.
- 2026-10-19 (later) — **Removed again** (user's call): the phone workshop's stage buttons (the
  stages stay in the ☰ menu, the laptop tabs are unchanged) and the store pages' find box.
  Kept: the workshop's find box, parts ready first, the store's Spare issue | Packing switch,
  and the desk row actions.
- 2026-10-19 — **Daily Packing Manifest (PDF).** Packing has a date (today by default) and
  "Print daily manifest", which opens `/store/packing/daily-summary.pdf?date=` in a new tab.
  - **Who:** store.pack.
  - **Rows:** the fans packed that day, plus, for today, those still waiting to be packed.
    Urgent first, then oldest job number.
  - **Layout:** A4 landscape, black and white. Header: title, packing date, when generated,
    Channel / Coordinator (All queues, or "My queue — name" for a coordinator on My Queue) and
    total items (n to pack).
  - **Columns:** Sl no., Job no. (+ URGENT), Model / item, Sender / customer (city), Type,
    Accessories included, and a Packed box: empty to tick, or ticked with time and who if
    packed that day. Packed by / Checked by lines at the foot.
  - **Types:** Repaired fan, No fault — tested, Replacement fan ("<new> (replaces <old>)"),
    Replacement part ("<parts> (for <model>)").
  - **Not listed:** "Return as it is" fans don't pass through Packing in this app (the desk
    sends them straight to dispatch), so they aren't on it.
- 2026-10-19 (later) — **Packing manifest refined and moved to the desk.**
  - **Layout:** A4 portrait. The header keeps only Packing date and Total items (Generated and
    Channel / Coordinator removed). The Sign-off column and the Packed by / Checked by lines
    are gone.
  - **Columns:** Sl no. 5% · Job no. 15% · Model / item 30% · Sender / customer 20% · Type
    15% · Items to pack / accessories 15%.
  - **Items to pack:** a repaired or no-fault fan shows the accessories logged at inward. A
    replacement shows what was requested: the part(s) ("Capacitor 2.2uf, Remote 2.2f"), or
    "Entire fan unit". A part replacement's Model column is now just the fan model.
  - **Where:** "🖨 Print Daily Manifest" sits in the Desk page's top bar (today's sheet, new
    tab; an icon on phones). It's gone from the Packing page.
  - **Who:** the PDF now opens for desk.view as well as store.pack. It always covers the whole
    store, whatever queue the person printing is on (the queue line was dropped from the
    header).
- 2026-10-19 — **Packing page on laptops:** the cards were cut off above their Packed button.
  Each tab's scroll area was itself the grid, so overflow-hidden cards shrank to fit the
  window height. The scroll area is now a plain block with the grid inside it: 1 / 2 / 3
  columns (md / xl), on a page up to 1600px wide. The empty state spans the full width.
- 2026-10-19 (later) — The desk button is now **"Packing Manifest"**, at the right of the greeting
  row (beside the action pills) instead of in the top bar.
- 2026-10-19 (later) — Manifest heading shortened to **"STORE PACKING MANIFEST"** (the logo already
  says Acme).
- 2026-10-19 — **Job sheet: the spares table is headed by what happened to the fan.**
  - **Repair:** "Spares Required / Issued", as before.
  - **Replacement:** "Replacement Item Required / Issued" (column "Item"), with the requested
    part(s), or one row "Entire fan unit — <model>" (the model handed out, once issued),
    qty 1 req. / iss., billing "Replacement".
  - **Which counts as a replacement:** a replacement type, or a replacement fan handed out
    (older jobs).
- 2026-10-19 — **DBeaver on the live database.** Production Postgres now also listens on the
  server's loopback only: `127.0.0.1:${DB_LOCAL_PORT:-5433}` (docker-compose.prod.yml). Nothing
  on the LAN, the tailnet or the internet can reach it.
  - **Getting in from the laptop:** an SSH tunnel, `ssh -fN -L 5433:127.0.0.1:5433 gatepass`,
    then DBeaver on localhost:5433. The server uses Tailscale SSH ("none" auth), which
    DBeaver's own SSH client may not handle, so the system ssh runs the tunnel.
  - **The DBeaver connection:** "FZ Service — LIVE (read-only)", db and user `fzservice`,
    marked Production and read-only, password not saved. The user reads it on the server
    from `.env`.
- 2026-10-20 — **Phones open the workshop on ONE stage, never "All stages".**
  - **Default:** the first with work of To diagnose → Spares requested → Collect parts → In
    repair → Repair completed; To diagnose when all are empty (it used to fall back to All).
    On hold and Dispatched are never the default.
  - **"all" in the address on a phone:** e.g. carried over from a larger screen, it also opens
    the priority stage and rewrites the URL to it.
  - **Removed on phones:** the "Show all stages" button in each section header, and the "All
    stages" item in the phone menu.
  - **Unchanged:** the stage keys stay diagnose / listed / parts / repair / done (the bell's
    links use them). Larger screens still open on All stages. After an action the page comes
    back to the stage it was on (the stage is kept in the URL).
- 2026-10-20 — **Pop-up alerts: why nobody got one, and "Send a test".**
  - **What the live site showed:** 6 devices subscribed (dinesh 3, sabir, muthu, samayan), none
    ever sent a push. The live site had created only 3 notifications, all "New inward" for
    muthu on 16 Oct 06:39–06:51, before he turned alerts on (09:27).
  - **Why so few:** no inward has been entered since. Admin-only accounts (dinesh, yuga,
    sadhvik) get no notifications by design. There's no Store manager user, so store notices
    (spare request, ready for packing) have no one to go to, and without packing the
    coordinators' "packed" notice never comes.
  - **Server side works:** a direct test push from the server to dinesh's 3 devices was
    accepted by FCM and Mozilla (201 each).
  - **New:** the bell's alerts box has **Send a test** when alerts are on
    (`/notifications/push/test/`, `push.send_test`). It pushes one pop-up to that device
    straight away and says whether the push service took it (or why not). Nothing is added
    to the bell. `push.deliver()` is now the single send-one-payload path.
- 2026-10-20 — **Signing in never lands on "You don't have access".** The login page went back
  to the remembered ?next= page even when the person's roles don't open it. That happened,
  e.g., with a tab left on the desk by a coordinator, then a technician signing in on it. Now
  `accounts.views.SignInView` checks the page first and sends them to their own home page
  instead. `feature_required` tags each view with `required_features` for this. Pages they
  can open are still returned to.
- 2026-10-20 — **New palette: Workshop teal** (user's pick of 3 options drawn from Inspo
  references: Glide / Flomo teal, Flatfile / Contra copper, Statsig / Clay indigo).
  - **Brand:** the brand ramp is Tailwind's teal (#0f766e at 700), built from the logo's
    teal-green, replacing the soft lavender. It drives links, tints, active states, focus
    rings, the avatar, job-page tabs, the phone menu's active stage and the known-sender box.
  - **Primary buttons:** the forest ramp is a deeper teal for the solid buttons (Packed, Save,
    sign-in).
  - **Page:** the canvas is a warm off-white #f5f4ef, ink #13232b, muted #5b6b70. Gradients
    end in amber-100 instead of pink. The browser / home-screen theme colour follows the
    canvas. PDF headers use teal instead of purple.
  - **Desk stage cards:** each has a short bar and an icon chip in its stage colour
    (`stages.TONE_TILE`).
  - **Unchanged:** colours that carry meaning (violet = replacement / spares requested,
    indigo = in repair, rose = urgent / hold, amber = estimate, orange = unrepairable,
    emerald = done), and the black "New Inward Job" button.
- 2026-10-20 (later) — **Page background with depth** (from Inspo: Mintlify's teal-and-ochre
  hero band, Copilot's soft sidebar).
  - **Page (`body.app-bg`):** a soft teal band across the top of every page, with a teal glow
    at its left and an amber haze at its right, fading into the warm canvas by ~460px. It
    scrolls away with the page. Under it, a faint teal dot grid that stays put.
  - **Sidebar and top bar:** translucent white with blur, so the background shows through.
  - **Phones:** the My Queue | All switch reads "Mine | All", so the top bar fits (the avatar
    was cut off at the right edge).
- 2026-10-20 (later) — **Store tabs float:** the sticky bar behind Spare issue's and Packing's
  tabs lost its cream background and blur, which showed as a pale box over the teal band. The
  pills sit straight on the page background with a soft shadow, and stay sticky.
- 2026-10-23 — **One Back leaves the job page.** The app is server-rendered: there's no
  client router.
  - **What added the extra history entries:** the job tabs were `#tab` links (one per tab
    click), and the job page's action buttons posted a form that came back to the same page.
  - **Tabs:** `@click.prevent` plus `history.replaceState`, so the #tab is rewritten in place.
  - **Action buttons:** Packed, Send to dispatch, Approve replacement, I received the parts
    and Take over now post through HTMX (`action_button.html`).
  - **Same page = a refresh:** an HTMX request answered by a redirect becomes HX-Refresh when it
    lands on the page the browser is on (ignoring the #tab), else HX-Redirect
    (`core.middleware.HtmxRedirectMiddleware`, `same_page`). `helpers.go` does the same for
    the modal windows.
  - **Back to desk:** still a plain link to the remembered desk list (`desk_list_url`).
- 2026-10-23 — **Diagnose window:**
  - **Spare dropdown:** picking a spare closes the list and leaves the search box (tap it
    again for another part).
  - **Replacement:** the Remarks box is gone. The field stays on the job, and old remarks
    still show.
  - **Diagnosed fault:** optional (form, and the model, `blank=True`, migration service/0023),
    labelled "(optional)" instead of a red *. An empty one shows as "No fault description
    written." on the job page and "—" on the job sheet.
- 2026-10-23 — **The same look on every laptop.** Sabir's laptop (1920×1080 at Windows' usual
  150% scaling) gives the browser only ~1280×720 CSS px. The app came out 1.5× bigger than on
  a 1920px laptop at 100%: the sidebar scrolled, and the desk table turned into phone cards.
  - **Root size:** from 1024px wide it is `clamp(14px, 100vw / 120, 16px)` — 16px at 1920 (as
    before), 14px (87.5%) at ~1680 and below. Everything in rem scales with it; phones and
    tablets keep 16px. Breakpoints don't move (rem in media queries is the browser's 16px).
  - **Desk table:** shows from 1200px wide (was xl, 1280), so a scaled 1280px laptop gets the
    table.
  - **Checked at:** 1280×720, 1440×900, 1920×1080 and phone.
- 2026-10-23 (later) — **Diagnose window and staying on the stage.**
  - **Header:** "Acc: …" (or "Acc: None") in small bold black under the model (`subnote` in
    the shared modal header).
  - **Text removed:** the picker's helper sentences ("Pick from the list…" and "Nothing
    picked: the entire fan will be replaced."). A part count still shows once parts are
    picked. "(optional)" is gone from "Diagnosed Fault", which stays optional.
  - **One stage on every screen:** the Workshop opens on the single priority stage on larger
    screens too. They used to start on All stages, and that ?stage=all then stuck through
    every action. All stages is still a tab to pick on larger screens.
  - **No reload after a diagnosis from the Workshop:** the server answers 204 with HX-Trigger
    `workshop-refresh` plus a `toast`. app.js closes the window and swaps `#workshop-live` in
    place from the same address, so the stage is kept, the job moves on, and nothing is added
    to the history. From other pages (the job page) it is the usual refresh.
- 2026-10-23 — **Print Manifests menu, and a Spares & Replacements Manifest.**
  - **The menu:** the desk's top-right button is now "🖨 Print Manifests ▾", a small menu with
    Packing Manifest and Spares & Replacements Manifest. Each opens in a new tab.
  - **New sheet** (`/store/spares/daily-summary.pdf`, store.view or desk.view): A4 portrait,
    black and white. Header: Date and Total requisitions. One numbered row per job (Sl no.,
    Job no., Model / fan with the sender, Type) spanning its items, each with its qty.
  - **What's on it:** exactly the store's To issue list — approved spare requests not yet
    handed out ("Repair spare", approved qty), then approved replacements ("Replacement
    part", the replacement receipt's parts; "Replacement", "Full fan unit — model"). Urgent
    first, then job number. Whole store, whatever the printer's queue.
- 2026-10-23 (later) — **Job page: one page, no tabs.**
  - **Every stage on the page:** Job details, Diagnosis, Spares, Payment, Repair and Dispatch
    are stacked sections, in the order they happen, each with a tinted icon chip and a count
    (shared header: `partials/job_section_head.html`). A stage with nothing yet is one quiet
    line ("Not dispatched yet", "Not needed (in warranty)"). The old tab bar and
    `partials/tab.html` are gone. Old #spares, #history… links still land on their section.
  - **Payment** moved out of Job details into its own section (estimate, then payments, total
    on the right).
  - **Smaller timeline:** a narrower side column (4 of 12, was 5), sticky on laptops, the
    latest five in a compact style (short dates). **History (n)** opens the full history in
    place, scrolling inside the card; "Latest only" folds it back.
  - **Spares receipt download:** each receipt in the Spares section has its own Receipt
    button, and "Download spares receipt" stays in the More menu. A header button beside Job
    card was tried and removed the same day.
- 2026-10-23 (later) — **Diagnosed fault is mandatory again** (red *, `required`, and the
  form: "Describe the diagnosed fault."), for every outcome — spares, no spares, not
  repairable, no fault found. The model stays `blank=True`, so older empty ones still show
  "No fault description written."
- 2026-10-23 (later) — **Chargeable replacement: payment before approval.** "Approve
  replacement" was one click for every fan, so a chargeable fan reached the store unpaid
  (FW00035).
  - **Now:** on a chargeable fan (`job.needs_payment`), the button on the job page and the
    desk row opens an "Approve replacement" window (`/jobs/<id>/approve-replacement/payment/`)
    asking for Amount, Payment method, Transaction / UTR ref. no. and Received date. The
    payment is recorded with the approval. A part replacement pre-fills the amount from its
    parts' list rates; for a whole fan it is blank. Already paid → the window just confirms.
  - **In-warranty fans** are still approved in one click.
  - **Enforced in the service:** `approve_replacement` refuses an unpaid chargeable fan
    ("Record the customer's payment for the replacement first."), the same gate as spares
    (rule 1).
  - **Already approved without payment** (FW00035): record it with More → Record payment.
- 2026-10-26 — **Workshop greeting wording.** "There is 1 for diagnosis and 3 in the collect
  spare" (was "… with parts ready to collect"). The counts sit on soft tints and the stage
  words are bold, in the stage colours: amber for diagnosis, sky for collect spare.
- 2026-10-26 — **Store pages: lists in the side menu; replacement cards tinted.**
  - **Side menu:** the tab pills are gone from both store pages. Their lists now sit in the
    side menu (the drawer on phones) under the page's own item, each with its count:
    - Spare issue → To issue, Issued, On hold (count yellow when any), Returns.
    - Packing → To pack (count green when any), With the desk.
  - **Switching:** tapping a list switches the page in place (`Alpine.store("pageTab")`,
    `?tab=` kept in the address) and closes the drawer. The page names the list showing
    ("Issued 23"). Other pages show just the menu items. Built from `menu_tabs` /
    `menu_tabs_url` (views/store.py `_menu_tabs`) in layouts/_nav.html.
  - **Replacement cards** (To issue) now read like a spares card. A violet card (violet-100
    tint, violet ring) carries a solid "REPLACEMENT" tag top right, where a spares card shows
    "approved … ago". Below it: the fan, the owner, then one row per part with its qty (a
    whole fan is one row, "Entire fan · model"). The long "Replacement request: …" tag and
    the "Download receipt PDF" link are gone from the card; the slip is still on the job
    page. "Issue replacement" fits its button on a 360px phone.
  - **The store's menu** is just Spare issue and Packing. Desk, Ops board and Spare parts are
    hidden for store-only roles (`storekeeper` in core/context_processors.py: store.view or
    store.pack, but no job management, approval, reports or user admin). The pages still open
    from links, such as a card's job. Admins, managers and the desk are unchanged.
  - **Store cards** no longer show the channel badge (Franchise / Dealer, Customer /
    Showroom / Site). The requisition slip PDF still names the channel.
- 2026-10-26 — **Every role stays on its own pages.** A store user pressed Back on a job
  page and landed on the Desk. The app was then crawled as each built-in role (every link
  and window on the pages they reach, GET only), and every dead end or crossing was fixed:
  - **Job page "Back to …":** goes to a page of the person's own work (`_back_link` in
    views/desk.py):
    - desk roles and managers → the desk list as it was left;
    - the store → the store page it came from, with its list (Spare issue or Packing, else
      Spare issue);
    - logistics → the dispatch page it came from (a dispatch, Dispatches, or the Dispatch
      desk), else the Dispatch desk (before, "Back to desk", which they can't open: 403);
    - the workshop → the Workshop.
  - **Store at /desk/:** sent to Spare issue (`roles.is_storekeeper`). The store's menu has
    no Desk, Ops board or Spare parts.
  - **Inward page:** the desk's. The job page links its inward number only for those who can
    open it (not the store, not logistics: they bounced home). The store opening one is sent
    home. "Another inward" shows only with desk.inward (managers and the store got a 403).
  - **Result:** after the fixes the crawl finds no 403s and no crossings for the
    coordinator, technician, store, logistics or manager roles.
- 2026-10-26 — **Daily database backup to Google Drive.** The same way Gate Pass's register
  goes to Drive (rclone, remote `gdrive`, bot@example.com), in its own folder,
  `fz-service-backups`.
  - **When:** a user timer at 02:30 IST (`docker/backup/fz-drive-backup.{service,timer}`),
    half an hour after the backup container's 02:00 dump. `Persistent`, so a night the
    server was off is caught up.
  - **What it does** (`docker/backup/drive-backup.sh`):
    - takes the newest dump (or one now, if there's none from today);
    - writes the list of every row in it (table + id, from `pg_restore --data-only`);
    - uploads both and reads them back, checking sha256 — nothing is erased unless that
      passes.
  - **"Erase the last one if today's has all its data":** the previous Drive backup is erased
    only if every row it held is in today's. Edits still pass, since the history tables keep
    the old values. If any row is missing it is kept, and the log names the tables.
  - **Tables where rows go by design** don't count: sign-in sessions, lock-out records,
    browser-push registrations, role memberships and roles, spare-to-model links.
  - **Local copies:** the server's disk keeps its 30 daily / 12 monthly dumps as before.
  - **Setup:** `docker/backup/install-drive-backup.sh`, run as the app's user. The Drive
    sign-in belongs to Gate Pass's account (`/opt/gate-pass/.config/rclone`), so the installer
    prints the one `sudo install …` line that copies it to this account; the user runs it.
    Then it installs the timer and makes a first, verified upload.
  - **Tested locally** with a stand-in for rclone: first upload; an older backup fully
    covered (erased, its row list rebuilt from the Drive copy); one holding rows today's lacks
    (kept, tables named); by-design deletions (ignored, erased).
- 2026-10-27 — **Spare issue: compact cards side by side; tabs back on the page for laptops.**
  - **Grid:** To issue is a grid of compact cards: 1 on phones, then 2, then 3 to a row. The
    columns follow the list's own width (a container query), so collapsing the menu makes
    room too. The cards keep their buttons at the bottom, and the two buttons wrap under each
    other only when a card is too narrow for both.
  - **Tabs:** on laptops the lists are tabs on the page again (To issue / Issued / On hold /
    Returns; To pack / With the desk), in `partials/store_tabs.html`. The side-menu sub-links
    are now in the phone drawer only, and phones name the list showing above it. Both switch
    `Alpine.store("pageTab")`.
  - **Colours:** the spares card is white with an outlined teal "approved …" tag and lighter
    part rows. The replacement card fades from violet-100 to violet-50 with the solid violet
    tag. "Out of stock" is a calm outlined amber (`.btn-stock`) instead of solid yellow, so
    the dark Issue button leads. Spare issue is now as wide as Packing (1600px).
- 2026-10-27 — **Drive backup never erases.** The user will say when to delete old backups,
  so `drive-backup.sh` now only uploads the night's dump and checks the upload. The row lists
  and the "erase the previous one if today's holds all its data" step are gone. Every
  backup stays on Drive until it is deleted by hand.
- 2026-10-28 — **Three manifests: packing, spares to the workshop (per technician), replacements.**
  The desk's Print Manifests menu now offers:
  - **Daily Packing Manifest** (`/store/packing/daily-summary.pdf`): customers' own fans
    only, repaired or no-fault, with the accessories they came in with. Replacements are no
    longer on it.
  - **Spares to Handover to Workshop (technician)**
    (`/store/spares/workshop-handover.pdf?technician=<id>`):
    - The menu has one entry per technician with approved repair spares waiting at the store,
      with the job count. With two or more technicians, "All technicians" prints a page each.
    - Grouping is by the technician who listed the spares.
    - Title: "Spares to be handover to workshop (Name)". There is no "Acme —" prefix,
      since the logo sits beside it.
    - Columns: job, model, part, qty. No rack column and no signature row.
  - **Replacement Handover Manifest** (`/store/replacements/handover.pdf`):
    - Approved replacements to issue, then those issued and waiting to be packed and
      dispatched (to issue first), with no Stage column.
    - Shows the parts, or the full fan, with qty.
    - Title: "Replacement Handover Manifest", with no "Acme —" prefix.
  - **Old combined sheet gone:** the Spares & Replacements Manifest
    (`/store/spares/daily-summary.pdf`) is removed.
  - **Shared look:** the three sheets share `pdf/_manifest.html` (A4, black and white).
- 2026-11-11 — **Whole-project review: fixes and clean-up.** Tests: `tests/test_review_fixes.py`.
  - **Search (bug):** a search that matched no job or inward number went to `/desk/?q=…`
    unencoded, or to `/tech/?q=…`, which dropped the text and gave logistics "no access".
    Now: desk roles get the desk table (encoded); workshop roles get the Workshop with the
    text in its Find box (`?q=`, removed from the address once shown); the store and
    logistics get "Nothing found" on the search page. The Workshop no longer filters `?q=`
    on the server (nothing on the page showed or cleared that filter).
  - **Desk Age filter (bug):** it used the typed received date; it now counts from the
    inward (entry) date like the Age column and sort (decision of 15 Oct).
  - **Dashboard turnaround (bug):** its 30-day window included the first day of the previous
    period; it now uses the same window as the dispatched count.
  - **Return as it is from Awaiting payment (bug):** the unpaid spares request stayed live;
    `mark_returned_unrepaired` now cancels it, as a declined estimate does.
  - **Faster:** the desk's in-place table refresh (sort, page, filter) builds only the table
    (four queries fewer); the dashboard's "older than 10 days" count reuses the rows it
    already loads.
  - **One of each:** `helpers.back_to` replaces six copies of the "redirect to `next`" code;
    `core.notify.person` replaces two local copies; `job_card` is an alias of `job_sheet`.
  - **Removed (nothing used them):** `role_required`, `has_role`, `User.has_role`,
    `JobUnit.has_payment`, `StatusHistory.to_tone`, `SpareReceipt.has_returns`, the
    `status_badge` tag, the `qr_data_uri` filter and its `segno` dependency,
    `django.contrib.humanize`, six icons, `pdf/_kv.html`, seven CSS classes (`.btn-accent`,
    `.btn-soft`, `.btn-ghost`, `.with-icon`, `.field-icon`, `.section-label`, `.hero-card`),
    and `setView` / `removeLast` in app.js.
  - **Wording:** the `desk.manage_jobs` feature reads "Edit, hold, cancel & review packed
    jobs" (the store packs since 15 Oct); Senders says franchises and showrooms.
  - **Docs:** README's screen table, demo users and layout, and CLAUDE.md (masters, views,
    colours) rewritten to match the app; stale comments and docstrings corrected.
  - **Left for a decision** (not changed): `services.close_job` and the "Dispatched, not
    closed" stage; the hidden Workshop board (`?view=board`); the one-off
    `backfill_replacement_receipts` command; unused MEDIA settings / volume / nginx location;
    `DJANGO_ADMIN_EMAIL` with no mail settings; cookies not marked Secure while
    `DJANGO_HTTPS=false`; a session write on every request (the bell polls every 20 s);
    notifications are never pruned; `repeat_repairs` loads every job; Excel headers are
    still purple; `record_payment` on a payment hold needs `desk.manage_jobs` to release it.
