/* Alpine components shared by all pages. Plain JS, no build step. */

document.addEventListener("alpine:init", () => {
  /* Searchable dropdown that enhances a normal <select> (which stays in the form). */
  Alpine.data("combo", () => ({
    open: false,
    query: "",
    active: 0,
    options: [],

    init() {
      const select = this.$refs.select;
      this.options = [...select.options]
        .filter((o) => o.value !== "")
        .map((o) => ({ value: o.value, label: o.text, hint: o.dataset.hint || "" }));
      this.sync();
      select.addEventListener("change", () => this.sync());
    },
    sync() {
      const o = this.$refs.select.selectedOptions[0];
      this.query = o && o.value ? o.text : "";
    },
    get filtered() {
      const selected = this.$refs.select.selectedOptions[0];
      const typed = this.query.trim().toLowerCase();
      const showingSelection = selected && selected.value && selected.text === this.query;
      let list = this.options;
      if (typed && !showingSelection) {
        const words = typed.split(/\s+/);
        list = list.filter((o) => words.every((w) => (o.label + " " + o.hint).toLowerCase().includes(w)));
      }
      return list.slice(0, 60);
    },
    openList() {
      this.open = true;
      this.active = 0;
    },
    move(step) {
      if (!this.open) return this.openList();
      const n = this.filtered.length;
      if (n) this.active = (this.active + step + n) % n;
      this.$nextTick(() => this.$refs.list?.children[this.active]?.scrollIntoView({ block: "nearest" }));
    },
    choose(option) {
      if (!option) return;
      const select = this.$refs.select;
      select.value = option.value;
      this.query = option.label;
      this.open = false;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    },
    close() {
      this.open = false;
      if (!this.query.trim()) {
        this.$refs.select.value = "";
        this.$refs.select.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        this.sync();
      }
    },
  }));

  /* Diagnose Fan modal (diagnose_form.html). Spare parts are a type-ahead over the spare
     parts catalogue (GET searchUrl → masters.catalog.search, parts fitting this fan's model
     first). When the text doesn't name a part it offers "+ Add … as new spare part"; the
     server adds that part to the catalogue when the diagnosis is saved. */
  Alpine.data("diagnosis", (pickedId, outcome, finish, searchUrl, productId) => ({
    outcome,
    // Not repairable: return as it is, or a replacement from the store (15 Oct 2026).
    get unrepairable() {
      return this.outcome === "beyond_repair" || this.outcome === "replacement";
    },
    finish,
    picked: JSON.parse(document.getElementById(pickedId).textContent).map((p) => ({
      ...p,
      qty: Number(p.qty) || 1,
    })),
    q: "",
    open: false,
    active: 0,
    results: [],
    exact: false,
    loading: false,
    _timer: null,
    _request: null,

    init() {
      this.$watch("q", () => {
        clearTimeout(this._timer);
        this._timer = setTimeout(() => this.fetchResults(), 150);
      });
    },
    async fetchResults() {
      this._request?.abort();
      this._request = new AbortController();
      const params = new URLSearchParams({ q: this.q.trim(), product: productId || "" });
      this.loading = true;
      try {
        const response = await fetch(`${searchUrl}?${params}`, { signal: this._request.signal });
        const data = await response.json();
        this.results = data.results;
        this.exact = data.exact;
        this.active = 0;
      } catch (e) {
        if (e.name !== "AbortError") this.results = [];
      } finally {
        this.loading = false;
      }
    },
    focusSearch() {
      this.open = true;
      if (!this.results.length && !this.q) this.fetchResults();
    },
    get options() {
      const typed = this.q.trim().replace(/\s+/g, " ");
      const found = this.results.map((s) => ({ ...s, key: s.id }));
      const same = (name) => name.toLowerCase().replace(/\s+/g, " ") === typed.toLowerCase();
      // Replacing: "Full fan" on top (empty box, or typing full / entire / whole fan).
      const lower = typed.toLowerCase();
      const fullFan =
        this.outcome === "replacement" &&
        (!lower || ["full fan", "entire fan", "whole fan"].some((w) => w.startsWith(lower) || lower.startsWith(w)));
      if (fullFan) found.unshift({ key: "full-fan", fullFan: true });
      if (typed && !fullFan && !this.exact && !this.loading && !this.picked.some((p) => same(p.name))) {
        found.push({ key: "add", add: true, name: typed });
      }
      return found;
    },
    get totalQty() {
      return this.picked.reduce((sum, p) => sum + p.qty, 0);
    },
    get ready() {
      // Replacement: the parts picked, or none = the entire fan (17 Oct 2026).
      if (this.outcome === "replacement") return true;
      return this.outcome && (this.outcome !== "spares_needed" || this.picked.length);
    },
    get submitLabel() {
      if (this.outcome === "spares_needed") return "Submit request";
      if (this.outcome === "no_spares") return this.finish === "later" ? "Start repair" : "Mark repaired";
      if (this.outcome === "beyond_repair") return "Return as it is";
      if (this.outcome === "replacement") return "Request replacement";
      if (this.outcome === "no_fault") return "Save — no fault found";
      return "Submit request";
    },
    move(step) {
      this.open = true;
      const n = this.options.length;
      if (n) this.active = (this.active + step + n) % n;
    },
    choose(index = this.active) {
      const option = this.options[index];
      if (!option) return;
      if (option.fullFan) {
        // The entire fan: nothing on the list.
        this.picked = [];
        this.q = "";
        this.open = false;
        return;
      }
      if (option.add) {
        this.picked.push({ id: `new:${option.name.toLowerCase()}`, name: option.name, new: true, qty: 1 });
      } else {
        this.inc(option);
      }
      // Picked: close the list and leave the box (23 Oct 2026) — tap it again for another part.
      this.q = "";
      this.open = false;
      this.$refs.search?.blur();
    },
    qtyOf(spare) {
      return this.picked.find((p) => p.id === spare.id)?.qty || 0;
    },
    inc(spare) {
      const row = this.picked.find((p) => p.id === spare.id);
      if (row) row.qty += 1;
      else this.picked.push({ id: spare.id, name: spare.name, qty: 1 });
    },
    dec(spare) {
      const row = this.picked.find((p) => p.id === spare.id);
      if (row && row.qty > 1) row.qty -= 1;
      else this.remove(spare);
    },
    remove(spare) {
      this.picked = this.picked.filter((p) => p.id !== spare.id);
    },
  }));

  /* The desk (19 Oct 2026): back on the tab after a minute or more, reload #desk-live from
     the server so jobs dealt with meanwhile drop off and the counts are current. Skipped
     while a modal is open or a field has the focus (nothing typed is lost). */
  Alpine.data("deskRefresh", () => ({
    hiddenAt: null,
    // Bound with @visibilitychange.document on #desk-live, so it goes away with the element.
    visibility() {
      if (document.hidden) {
        this.hiddenAt = Date.now();
        return;
      }
      const away = this.hiddenAt ? Date.now() - this.hiddenAt : 0;
      this.hiddenAt = null;
      const busy =
        document.querySelector("#modal > *") ||
        document.activeElement?.matches("input, textarea, select, [contenteditable]");
      if (away >= 60000 && !busy && window.htmx) {
        htmx.ajax("GET", window.location.href, { target: "#desk-live", select: "#desk-live", swap: "outerHTML" });
      }
    },
  }));

  /* Repeating rows (Django formsets): add a blank row, remove rows. (New rows no longer copy
     the row above — "Auto-copy from above" was removed 16 Oct 2026.) */
  Alpine.data("formset", () => ({
    addRow() {
      const total = this.$refs.total;
      const index = Number(total.value);
      const holder = document.createElement("div");
      holder.innerHTML = this.$refs.template.innerHTML.replaceAll("__prefix__", index).trim();
      const row = holder.firstElementChild;
      this.$refs.rows.appendChild(row);
      total.value = index + 1;
      this.$nextTick(() => {
        row.scrollIntoView({ behavior: "smooth", block: "nearest" });
        row.querySelector("[data-focus]")?.focus();
      });
    },
    /* Resuming an inward draft: make sure there are `n` fan rows. */
    ensureRows(n) {
      while (this.$refs.rows.querySelectorAll("[data-row]:not([hidden])").length < n) this.addRow();
    },
    /* "Remove all" on the inward page. One row always stays: a box with no fans in it
       is not an inward, and removeRow() refuses to drop the last one anyway. */
    removeAll() {
      let rows = this.$refs.rows.querySelectorAll("[data-row]:not([hidden])");
      while (rows.length > 1) {
        this.removeRow(rows[rows.length - 1]);
        rows = this.$refs.rows.querySelectorAll("[data-row]:not([hidden])");
      }
    },
    removeRow(button) {
      const row = button.closest("[data-row]");
      const visible = this.$refs.rows.querySelectorAll("[data-row]:not([hidden])").length;
      if (visible <= 1) return;
      const del = row.querySelector('[name$="-DELETE"]');
      if (del) {
        del.checked = true;
        row.hidden = true;
      } else {
        row.remove();
      }
    },
  }));

  /* New Inward drafts (inward_form.html). The form is kept in this browser's localStorage as
     you type (and at once with "Save as draft"): the sender fields plus one entry per fan row.
     Opening the page with a draft waiting offers Resume / Start new; resuming adds the rows and
     fills every field (firing input/change so lookups, type-aheads and show/hide all follow).
     A submitted form clears the draft — unless an older draft is still waiting for a choice. */
  Alpine.data("inwardDraft", (key, bound) => ({
    draft: null,
    savedAt: "",
    timer: null,
    blank: "",
    init() {
      this.form = this.$root.querySelector("form");
      let stored = null;
      try {
        stored = JSON.parse(localStorage.getItem(key) || "null");
      } catch (e) {}
      if (stored && !bound) this.draft = stored;
      // What an untouched form looks like, so an untouched form is never saved as a draft.
      this.$nextTick(() => (this.blank = JSON.stringify(this.collect())));
    },
    get summary() {
      if (!this.draft) return "";
      const s = this.draft.sender || {};
      const who = s.sender_name || s.sender_mobile || "No sender yet";
      const fans = (this.draft.rows || []).length;
      const when = new Date(this.draft.savedAt || Date.now()).toLocaleString("en-IN", {
        day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
      });
      return `${who} · ${fans} fan${fans === 1 ? "" : "s"} · saved ${when}`;
    },
    collect() {
      const sender = {};
      const rows = [];
      for (const el of this.form.querySelectorAll("input[name], select[name], textarea[name]")) {
        if (el.name === "csrfmiddlewaretoken" || el.name.startsWith("jobs-")) continue;
        sender[el.name] = el.value;
      }
      for (const row of this.form.querySelectorAll("[data-row]:not([hidden])")) {
        const data = {};
        for (const el of row.querySelectorAll("input[name], select[name], textarea[name]")) {
          const m = el.name.match(/^jobs-\d+-(.+)$/);
          if (m && m[1] !== "DELETE" && !el.matches(":disabled")) data[m[1]] = el.value;
        }
        rows.push(data);
      }
      return { sender, rows };
    },
    queueSave() {
      if (this.draft) return; // an older draft is waiting for Resume / Start new
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.save(), 700);
    },
    save() {
      const data = this.collect();
      try {
        if (JSON.stringify(data) === this.blank) localStorage.removeItem(key);
        else localStorage.setItem(key, JSON.stringify({ ...data, savedAt: Date.now() }));
        this.savedAt = new Date().toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
      } catch (e) {}
    },
    saveNow() {
      if (this.draft) this.startNew();
      clearTimeout(this.timer);
      this.save();
      window.dispatchEvent(new CustomEvent("toast", {
        detail: { message: "Draft saved on this device — it will be offered next time you open New Inward." },
      }));
    },
    resume() {
      const d = this.draft;
      this.draft = null;
      window.dispatchEvent(new CustomEvent("draft-rows", { detail: Math.max(1, (d.rows || []).length) }));
      this.$nextTick(() => setTimeout(() => this.apply(d), 50));
    },
    apply(d) {
      const set = (el, value) => {
        if (!el || value === undefined) return;
        el.value = value;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      };
      for (const [name, value] of Object.entries(d.sender || {})) {
        set(this.form.querySelector(`[name="${name}"]:not([name^="jobs-"])`), value);
      }
      const rows = this.form.querySelectorAll("[data-row]:not([hidden])");
      (d.rows || []).forEach((data, i) => {
        const row = rows[i];
        if (!row) return;
        // Warranty and condition first, so the fields they reveal are enabled when filled.
        const order = Object.keys(data).sort((a, b) =>
          ["warranty_status", "condition_good"].includes(b) - ["warranty_status", "condition_good"].includes(a));
        for (const suffix of order) set(row.querySelector(`[name$="-${suffix}"]`), data[suffix]);
      });
      this.save();
    },
    startNew() {
      try {
        localStorage.removeItem(key);
      } catch (e) {}
      this.draft = null;
    },
    submitted() {
      clearTimeout(this.timer);
      if (!this.draft) {
        try {
          localStorage.removeItem(key);
        } catch (e) {}
      }
    },
  }));

  /* New Inward: typing a sender's name offers known senders (2+ letters, from the server);
     picking one fills the name, the mobile (which loads the known-sender panel and repair
     history), the sender type and the city. */
  Alpine.data("senderNames", (url) => ({
    open: false,
    results: [],
    active: 0,
    timer: null,
    request: null,
    picking: false,
    search(q) {
      if (this.picking) return; // our own fill, not typing
      clearTimeout(this.timer);
      q = q.trim();
      if (q.length < 2) {
        this.results = [];
        this.open = false;
        return;
      }
      this.timer = setTimeout(async () => {
        this.request?.abort();
        this.request = new AbortController();
        try {
          const r = await fetch(`${url}?q=${encodeURIComponent(q)}`, { signal: this.request.signal });
          this.results = (await r.json()).results;
          this.active = 0;
          this.open = this.results.length > 0;
        } catch (e) {}
      }, 200);
    },
    move(step) {
      if (!this.results.length) return;
      this.open = true;
      this.active = (this.active + step + this.results.length) % this.results.length;
    },
    choose(s) {
      if (!s) return;
      this.open = false;
      const form = this.$root.closest("form");
      const set = (name, value) => {
        const el = form.querySelector(`[name="${name}"]`);
        if (!el || !value) return;
        el.value = value;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      };
      this.picking = true;
      set("sender_name", s.name);
      set("sender_type", s.type);
      set("sender_city", s.city);
      set("sender_mobile", s.mobile); // last: its lookup panel shows the repair history
      this.picking = false;
    },
  }));

  /* The bell (layouts/app.html): unread notifications for this person's role. Polls every 20 s
     while the page is visible (and right away when it comes back into view); new ones join the
     list and pop up as toasts (up to three at a time). */
  Alpine.data("notices", (unread, lastId, url) => ({
    open: false,
    unread,
    lastId,
    fresh: [],
    init() {
      setInterval(() => this.poll(), 20000);
      document.addEventListener("visibilitychange", () => !document.hidden && this.poll());
    },
    async poll() {
      if (document.hidden) return;
      try {
        const r = await fetch(`${url}?after=${this.lastId}`, { headers: { Accept: "application/json" } });
        if (!r.ok || !(r.headers.get("content-type") || "").includes("json")) return;
        const data = await r.json();
        this.unread = data.unread;
        data.new.forEach((n, i) => {
          this.lastId = Math.max(this.lastId, n.id);
          this.fresh.unshift(n);
          if (i < 3) window.dispatchEvent(new CustomEvent("toast", { detail: { message: n.message, level: "notice", url: n.url } }));
        });
      } catch (e) {}
    },
  }));

  /* Device notifications (bell dropdown, core/push.py): registers /sw.js and subscribes this
     browser to Web Push on "Turn on" (the permission prompt needs a tap). States: off, on,
     denied (blocked in site settings), insecure (plain-HTTP link — push needs HTTPS),
     unsupported (e.g. iPhone Safari outside a Home Screen app), error. */
  Alpine.data("pushSwitch", (publicKey, subscribeUrl, unsubscribeUrl, csrfToken, testUrl) => ({
    state: "",
    testing: false,
    testResult: "",
    testOk: false,
    async init() {
      if (!window.isSecureContext) return (this.state = "insecure");
      if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
        return (this.state = "unsupported");
      }
      if (Notification.permission === "denied") return (this.state = "denied");
      try {
        const reg = await navigator.serviceWorker.register("/sw.js");
        const sub = await reg.pushManager.getSubscription();
        if (Notification.permission === "denied") this.state = "denied";
        else if (sub && Notification.permission === "granted") {
          this.state = "on";
          this.save(sub); // keep the server's copy current (and with this person)
        } else this.state = "off";
      } catch (e) {
        this.state = "unsupported";
      }
    },
    async enable() {
      try {
        const permission = await Notification.requestPermission();
        if (permission !== "granted") return (this.state = permission === "denied" ? "denied" : "off");
        const reg = await navigator.serviceWorker.ready;
        const sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: this.key(publicKey),
        });
        const r = await this.save(sub);
        this.state = r.ok ? "on" : "error";
      } catch (e) {
        this.state = "error";
      }
    },
    async disable() {
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.getSubscription();
      if (sub) {
        await this.post(unsubscribeUrl, { endpoint: sub.endpoint });
        await sub.unsubscribe();
      }
      this.state = "off";
    },
    save(sub) {
      return this.post(subscribeUrl, sub.toJSON());
    },
    /* "Send a test" (20 Oct 2026): the server pushes a pop-up to this device right away. */
    async test() {
      this.testing = true;
      this.testResult = "";
      try {
        const reg = await navigator.serviceWorker.ready;
        const sub = await reg.pushManager.getSubscription();
        if (!sub) {
          this.state = "off";
          return;
        }
        await this.save(sub); // make sure the server has this device first
        const data = await (await this.post(testUrl, { endpoint: sub.endpoint })).json();
        this.testOk = data.ok;
        this.testResult = data.ok
          ? "Sent — the pop-up should appear in a few seconds. If it doesn't, check this phone's notification settings for the browser."
          : data.error || "Couldn't send a test.";
      } catch (e) {
        this.testOk = false;
        this.testResult = "Couldn't send a test.";
      } finally {
        this.testing = false;
      }
    },
    post(url, body) {
      return fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
        body: JSON.stringify(body),
      });
    },
    key(base64url) {
      const padded = (base64url + "=".repeat((4 - (base64url.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
      return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
    },
  }));

  // The workshop's current stage, shared with the phone drawer's stage links (_nav.html).
  Alpine.store("workshop", { stage: null });
  // The store pages' lists (Spare issue: To issue, Issued, On hold, Returns; Packing: To pack,
  // With the desk) are switched from the side menu (26 Oct 2026): ?tab=, else the page's
  // data-default-tab.
  Alpine.store("pageTab", {
    tab:
      new URLSearchParams(location.search).get("tab") ||
      document.querySelector("[data-default-tab]")?.dataset.defaultTab ||
      null,
  });

  /* Workshop page (workshop.html): stage tabs, the Find box, plus the Kanban layout
     (?view=board — not offered on the page, so no layout switch) and its drops. A drop only
     opens the step the card's own button would (moves come from the server), so a card can
     never skip the workflow by being dragged.
     Opening the page with no stage in the URL: phones start on ONE stage, the most urgent with
     work (`priority`, worked out by the server: To diagnose → Spares requested → Collect parts
     → In repair → Repair completed, else To diagnose); larger screens on "All stages". The
     stage is always written to the URL, so after an action — which returns to this same
     address — the technician is back on the stage they were on. */
  Alpine.data("workshop", (view, stage, priority, find = "") => ({
    ...boardDrag("use the buttons on the card"),
    view,
    stage,
    // "Find a job" (19 Oct 2026): filters the cards of every live stage as you type. It starts
    // with what the top bar's search sent (?q=), which then leaves the address.
    find,
    found(el) {
      const q = this.find.trim().toLowerCase();
      return !q || (el.dataset.find || "").includes(q);
    },
    anyFound(el) {
      return [...el.querySelectorAll("[data-find]")].some((card) => this.found(card));
    },
    init() {
      // Phones always open on one stage (20 Oct 2026): no stage asked, or "all" left in the
      // address from a larger screen, means the priority stage.
      // Every screen opens on ONE stage too (23 Oct 2026): larger screens used to start on
      // "All stages", and that ?stage=all then stuck. All stages stays a tab to pick there.
      const wide = window.matchMedia("(min-width: 768px)").matches;
      if (!this.stage || (this.stage === "all" && !wide)) this.stage = priority;
      // Older links (the bell, bookmarks) jump to a stage with #diagnose, #parts, ...
      const hash = location.hash.slice(1);
      if (hash && this.$root.querySelector(`[data-stage="${hash}"]:not([disabled])`)) this.stage = hash;
      this.sync();
    },
    sync() {
      Alpine.store("workshop").stage = this.stage;
      const params = new URLSearchParams(location.search);
      this.view === "board" ? params.set("view", "board") : params.delete("view");
      params.set("stage", this.stage);
      params.delete("q");
      const query = params.toString();
      history.replaceState(null, "", location.pathname + (query ? `?${query}` : ""));
    },
    pick(stage) {
      this.stage = stage;
      this.sync();
      this.reveal();
    },
    reveal() {
      if (this.view === "board" && this.stage !== "all") {
        document.getElementById(`col-${this.stage}`)?.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "start" });
      }
    },
  }));
  /* Approve spares request (receipt_approval_form.html): per part Covered (FOC) / Chargeable +
     price. Keeps the chargeable total, fills the amount received with it until the desk types
     their own, and says when a reason / approver is needed — the same rules as
     services.billing_for_lines (the server checks them again). */
  Alpine.data("approval", (chargeable, collect) => ({
    chargeable,
    collect,
    bills: {},
    qtys: {},
    totals: {},
    total: 0,
    charged: false,
    covered: false,
    missingRate: false,
    touched: false,
    init() {
      this.$root.querySelector("[name=amount]")?.addEventListener("input", () => (this.touched = true));
      this.recalc();
    },
    recalc() {
      let total = 0;
      let charged = false;
      let covered = false;
      let missingRate = false;
      const bills = {};
      const qtys = {};
      const totals = {};
      for (const row of this.$root.querySelectorAll("[data-line]")) {
        const id = row.dataset.line;
        const qty = Number(row.querySelector(`[name=line_${id}]`).value) || 0;
        const bill = row.querySelector(`input[name=bill_${id}]:checked`)?.value;
        const rate = Number(row.querySelector(`[name=rate_${id}]`).value) || 0;
        const line = bill === "chargeable" ? rate * qty : 0;
        bills[id] = bill;
        qtys[id] = qty;
        totals[id] = line.toFixed(2);
        total += line;
        if (qty > 0) bill === "chargeable" ? (charged = true) : (covered = true);
        if (qty > 0 && bill === "chargeable" && rate <= 0) missingRate = true;
      }
      Object.assign(this, {
        bills, qtys, totals, charged, covered, missingRate, total: Math.round(total * 100) / 100,
      });
      const amount = this.$root.querySelector("[name=amount]");
      if (amount && !this.touched) amount.value = this.total > 0 ? this.total.toFixed(2) : "";
      // Approve stays disabled until an FOC waiver on a chargeable fan has its remarks and
      // approver (the server checks the same).
      const submit = this.$root.closest("form")?.querySelector("button[type=submit]");
      if (submit) {
        submit.disabled = !this.ready;
        submit.title = this.ready ? "" : "Fill in the waiver remarks and who approved it first";
      }
    },
    get ready() {
      const text = (name) => (this.$root.querySelector(`[name=${name}]`)?.value || "").trim();
      if (this.needsReason && text("billing_reason").length < 5) return false;
      if (this.needsApprover && !text("waived_by")) return false;
      return true;
    },
    lineBill(id) {
      return this.bills[id];
    },
    lineQty(id) {
      return this.qtys[id] || 0;
    },
    lineTotal(id) {
      return this.totals[id] || "0.00";
    },
    get needsReason() {
      return this.chargeable ? this.covered : this.charged;
    },
    get needsApprover() {
      return this.chargeable && this.covered;
    },
  }));

  /* "Dispatches of the day" board on the ops page: just the live clock (the rows are a
     plain scrolling list; each flips in once as the page loads). The board only lists
     today's dispatches, so when the date rolls over at midnight the page reloads and
     yesterday's rows clear themselves. */
  Alpine.data("departures", () => ({
    clock: "",
    init() {
      const day = new Date().toDateString();
      const tick = () => {
        const now = new Date();
        if (now.toDateString() !== day) location.reload();
        this.clock = now.toLocaleTimeString("en-GB", { hour12: false });
      };
      tick();
      setInterval(tick, 1000);
    },
  }));

  /* Ops board (ops.html): flight strips in four bays, left to right. Filters run in the
     page; dragging a strip uses the same rules as the Workshop board (boardDrag). */
  Alpine.data("opsBoard", () => ({
    ...boardDrag("open the strip for its next step"),
    q: "",
    tech: "",
    model: "",
    shows(strip) {
      const d = strip.dataset;
      const words = this.q.toLowerCase().trim().replace(/^#/, "").split(/\s+/).filter(Boolean);
      return (
        words.every((w) => d.search.includes(w)) &&
        (!this.tech || d.tech === this.tech) &&
        (!this.model || d.model === this.model)
      );
    },
    get filtering() {
      return Boolean(this.q.trim() || this.tech || this.model);
    },
    clear() {
      this.q = this.tech = this.model = "";
    },
  }));
});

/* Same rules as core/dates.py calendar_age(): '18 days', '6 months 5 days', '3 years 0 months 24 days'. */
function calendarAge(startIso, endIso) {
  if (!startIso || !endIso) return "";
  const [sy, sm, sd] = startIso.split("-").map(Number);
  const [ey, em, ed] = endIso.split("-").map(Number);
  if ([sy, sm, sd, ey, em, ed].some(Number.isNaN)) return "";
  if (ey * 10000 + em * 100 + ed < sy * 10000 + sm * 100 + sd) return "after the received date — check it";
  // Whole months first (clamping to the end of shorter months), then the days left over.
  const daysIn = (y, m) => new Date(y, m, 0).getDate(); // m is 1-12
  const addMonths = (n) => {
    const idx = sm - 1 + n, y = sy + Math.floor(idx / 12), m = (idx % 12) + 1;
    return new Date(y, m - 1, Math.min(sd, daysIn(y, m)));
  };
  const end = new Date(ey, em - 1, ed);
  let total = (ey - sy) * 12 + (em - sm);
  if (addMonths(total) > end) total -= 1;
  const days = Math.round((end - addMonths(total)) / 86400000);
  const years = Math.floor(total / 12), months = total % 12;
  const unit = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  if (years) return `${unit(years, "year")} ${unit(months, "month")} ${unit(days, "day")}`;
  if (months) return `${unit(months, "month")} ${unit(days, "day")}`;
  return unit(days, "day");
}

/* Collapse/expand the desktop sidebar and remember it in this browser. */
function toggleSidebar() {
  const collapsed = document.documentElement.classList.toggle("sidebar-collapsed");
  try {
    localStorage.setItem("fz-sidebar", collapsed ? "collapsed" : "open");
  } catch (e) {}
}

/* Ctrl/Cmd + K jumps to the search box in the top bar (or opens the search page). */
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    const box = document.getElementById("global-search");
    if (box && box.offsetParent) box.focus();
    else location.href = "/search/";
  }
});

/* After a diagnosis from the Workshop (23 Oct 2026): close the window and refresh the page's
   list in place — same stage, the job moves on — instead of reloading the page. */
document.addEventListener("workshop-refresh", () => {
  closeModal();
  if (window.htmx && document.getElementById("workshop-live")) {
    htmx.ajax("GET", window.location.href, { target: "#workshop-live", select: "#workshop-live", swap: "outerHTML" });
  } else {
    window.location.reload();
  }
});

/* Close the HTMX modal (Escape key or the close button). */
function closeModal() {
  if (document.body.dataset.modalPage) return history.back();
  const modal = document.getElementById("modal");
  if (modal) modal.innerHTML = "";
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeModal();
});

/* A page the browser froze and brought back with Back / Forward (the back-forward cache) is
   reloaded, so its lists and counts are current (19 Oct 2026). Pages are served no-store
   (core.middleware.FreshPagesMiddleware); this covers browsers that keep them anyway. */
window.addEventListener("pageshow", (e) => {
  if (e.persisted) window.location.reload();
});

/* Show a toast when an HTMX request fails, instead of failing silently. */
document.addEventListener("htmx:responseError", (e) => {
  const status = e.detail.xhr.status;
  const message =
    status === 403 ? "You don't have permission for that." : "Something went wrong. Please try again.";
  window.dispatchEvent(new CustomEvent("toast", { detail: { message, level: "error" } }));
});

/* Desk table footer: rows per page. Reloads the table in place from page 1, keeping every
   filter and the sort, and puts the choice in the address bar (table_pager.html). */
function setPageSize(size) {
  const url = new window.URL(location.href);
  url.searchParams.set("per", size);
  url.searchParams.delete("page");
  const target = url.pathname + url.search;
  htmx.ajax("GET", target, { target: "#job-results" });
  history.pushState(null, "", target);
}


/* Drag-and-drop for job boards (Workshop board, Ops board). Each card carries its legal
   moves from the server (data-moves: {targetColumn: {url, mode, confirm?}}); a drop only
   opens that step — a modal, a page, or a confirmed POST — so dragging can never skip the
   workflow. Columns are [data-col]; refused drops explain why. */
function boardDrag(hint) {
  return {
    dragging: null, // { job, from, moves }
    target: null, // column being hovered during a drag
    allowed: false,
    drag(event) {
      const card = event.currentTarget;
      this.dragging = {
        job: card.dataset.job,
        from: card.closest("[data-col]").dataset.col,
        moves: JSON.parse(card.dataset.moves || "{}"),
      };
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", card.dataset.job);
    },
    over(event, column) {
      if (!this.dragging) return;
      if (column === this.dragging.from) {
        this.target = null;
        return;
      }
      this.target = column;
      this.allowed = column in this.dragging.moves;
      if (this.allowed) {
        event.preventDefault(); // lets the drop happen
        event.dataTransfer.dropEffect = "move";
      }
    },
    leave(event, column) {
      if (this.target === column && !event.currentTarget.contains(event.relatedTarget)) this.target = null;
    },
    drop(column) {
      const move = this.dragging && this.dragging.moves[column];
      this.dragging = this.target = null;
      if (!move) return;
      stripTick();
      if (move.mode === "modal") {
        htmx.ajax("GET", move.url, { target: "#modal" });
      } else if (move.mode === "link") {
        location.href = move.url;
      } else if (move.mode === "post" && confirm(move.confirm)) {
        const form = document.createElement("form");
        form.method = "post";
        form.action = move.url;
        const token = document.querySelector("input[name=csrfmiddlewaretoken]");
        for (const [name, value] of [
          ["csrfmiddlewaretoken", token ? token.value : ""],
          ["next", location.pathname + location.search],
        ]) {
          const input = document.createElement("input");
          input.type = "hidden";
          input.name = name;
          input.value = value;
          form.appendChild(input);
        }
        document.body.appendChild(form);
        form.submit();
      }
    },
    end() {
      // Released over a column that isn't a legal next step: say why instead of doing nothing.
      if (this.dragging && this.target && !this.allowed) {
        const message = `${this.dragging.job} can't move there from here — ${hint}.`;
        window.dispatchEvent(new CustomEvent("toast", { detail: { message, level: "error" } }));
      }
      this.dragging = this.target = null;
    },
  };
}

/* A short, quiet "strip placed" tick (Web Audio; silent where audio isn't allowed). */
function stripTick() {
  try {
    const ctx = (stripTick.ctx ||= new (window.AudioContext || window.webkitAudioContext)());
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.value = 1400;
    gain.gain.setValueAtTime(0.05, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.06);
    osc.connect(gain).connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.07);
  } catch (e) {}
}
