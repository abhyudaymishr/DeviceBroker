"use strict";
const $ = (id) => document.getElementById(id);
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const paths = {
  overview:
    '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  inventory: '<path d="m3 7 9-5 9 5-9 5z M3 12l9 5 9-5 M3 17l9 5 9-5"/>',
  leases:
    '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6 M9 12h6 M9 16h4"/>',
  chip: '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 3v3m6-3v3m-6 12v3m6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3"/>',
  fabric:
    '<rect x="8" y="2" width="8" height="6" rx="1"/><rect x="2" y="16" width="7" height="5" rx="1"/><rect x="15" y="16" width="7" height="5" rx="1"/><path d="M12 8v4H5.5v4m6.5-4h6.5v4"/>',
  right: '<path d="M5 12h14m-5-5 5 5-5 5"/>',
  arrow: '<path d="M6 18 18 6M7 6h11v11"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  pulse: '<path d="M2 13h5l2-7 4 13 3-9 2 3h4"/>',
  task: '<path d="m6 8 4 4-4 4m7 0h5"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.7 9a2.4 2.4 0 0 1 4.7.5c0 2-2.4 2-2.4 4m0 3h.01"/>',
};
const icon = (key) =>
  '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24">' +
  paths[key] +
  "</svg>";
const titles = {
  overview: "Overview",
  inventory: "Resource inventory",
  leases: "Lease ledger",
};
const pill = (phase) =>
  '<span class="pill ' +
  esc(phase) +
  '">' +
  esc(phase.charAt(0).toUpperCase() + phase.slice(1)) +
  "</span>";
const code = (s) => '<span class="mono">' + esc(s) + "</span>";
const demo =
  typeof createWebDemo === "function" ? createWebDemo(snapshot) : null;
const readOnly = !!snapshot && !demo;
let launchToken = "";
if (!snapshot) {
  if (location.hash.startsWith("#access=")) {
    launchToken = location.hash.slice(8);
    sessionStorage.setItem("devicebroker-session", launchToken);
    history.replaceState(null, "", location.pathname + "#overview");
  } else launchToken = sessionStorage.getItem("devicebroker-session") || "";
}
let state,
  pageKey,
  modal = null,
  search = "",
  filter = "all",
  pending = false,
  fetching = false,
  offline = false;
let toastTimer,
  lastFocus,
  stateRevision = 0;

function route() {
  pageKey = location.hash.slice(1);
  if (!Object.prototype.hasOwnProperty.call(titles, pageKey)) pageKey = "overview";
  $("crumb").textContent = titles[pageKey];
  $("nav").innerHTML = Object.entries(titles)
    .map(
      ([key, name]) =>
        '<a href="#' +
        key +
        '" class="navlink ' +
        (pageKey === key ? "on" : "") +
        '" ' +
        (pageKey === key ? 'aria-current="page"' : "") +
        ">" +
        icon(key) +
        name +
        "</a>",
    )
    .join("");
  if (state) render();
}
function notice(text) {
  $("notice").textContent = text;
}
function toast(text) {
  $("toast").textContent = text;
  $("toast").className = "show";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").className = ""), 3500);
}
function currentForm() {
  return document.querySelector("#dialog form");
}
async function refresh() {
  if (snapshot) {
    const next = demo ? demo.read() : snapshot;
    if (JSON.stringify(next) === JSON.stringify(state)) return;
    state = next;
    render();
    maybeStartGuide();
    if (
      demo &&
      modal?.type === "job" &&
      !currentForm() &&
      !pending &&
      !modal.confirm
    )
      renderJob();
    return;
  }
  if (!launchToken) {
    notice("Open the private dashboard link printed by the broker to view live leases.");
    $("view").innerHTML = "<h1>Broker sign-in required</h1>";
    return;
  }
  if (fetching) return;
  fetching = true;
  const revision = stateRevision;
  try {
    const resp = await fetch("/api/state", {
      cache: "no-store",
      headers: { "X-Console-Token": launchToken },
    });
    const next = await resp.json();
    if (!resp.ok) throw Error(next.error || "Unable to read broker.");
    if (revision !== stateRevision) return;
    const comparable = (o) => JSON.stringify({ ...o, updated: "" });
    const changed = !state || comparable(next) !== comparable(state) || offline;
    state = next;
    offline = false;
    notice(state.ownerError ? "Owner polling failed. " + state.ownerError : "");
    if (changed) {
      render();
      maybeStartGuide();
      if (modal?.type === "job" && !currentForm() && !pending && !modal.confirm)
        renderJob();
      if (modal?.type === "pool") openDialog("pool", { name: modal.name });
    } else setFooter();
  } catch (e) {
    offline = true;
    notice("Connection interrupted. Reconnecting… " + e.message);
    if (!state) $("view").innerHTML = "<h1>Broker unavailable</h1>";
  } finally {
    fetching = false;
  }
}
function head(title, desc, action = "") {
  return (
    '<div class="page-head"><div><h1>' +
    title +
    "</h1><p>" +
    desc +
    "</p></div>" +
    action +
    "</div>"
  );
}
const newLease = () =>
  '<button class="btn primary" data-action="new">' +
  icon("plus") +
  "Request lease</button>";
const viewLink = (href, label) =>
  '<a class="text-btn" href="#' + href + '">' + label + icon("right") + "</a>";
function section(title, inside, extra = "") {
  return (
    '<section class="section"><div class="section-head"><h2>' +
    title +
    "</h2>" +
    extra +
    "</div>" +
    inside +
    "</section>"
  );
}
function render() {
  $("environment").textContent = demo
    ? "Interactive demo"
    : readOnly
      ? "Design preview"
      : state.demo
        ? "Demo workspace"
        : state.brokerHosted ? "Broker-hosted console" : "Local broker";
  $("operatorRole").textContent = demo ? "Demo borrower" : state.brokerHosted ? "Broker operator" : "Local operator";
  $("actor").textContent = state.actor;
  $("avatar").textContent = state.actor.slice(0, 1).toUpperCase();
  if (pageKey === "inventory") inventory();
  else if (pageKey === "leases") ledger();
  else overview();
  setFooter();
}
function setFooter() {
  let f = $("sync");
  if (f)
    f.textContent = demo
      ? "Simulated resources · Session only"
      : readOnly
        ? "Snapshot of the demo broker"
        : "Last synced " + new Date(state.updated).toLocaleTimeString();
}
function overview() {
  const owners = new Set(state.atoms.map((a) => a.owner)),
    free = state.atoms.filter((a) => a.online !== 0 && !a.lease).length;
  const metrics = [
    [state.jobs.filter((j) => j.phase === "active").length, "Active leases"],
    [free, "Free slices"],
    [state.jobs.filter((j) => j.phase === "queued").length, "Queued requests"],
  ];
  const hero =
    '<div class="hero"><div class="hero-copy"><div class="hero-label micro">' +
    icon("pulse") +
    'Broker status</div><div class="stats">' +
    metrics
      .map(
        ([n, label]) =>
          '<div class="stat"><strong>' +
          n +
          "</strong><span>" +
          label +
          "</span></div>",
      )
      .join("") +
    '</div><div class="hero-foot">' +
    owners.size +
    " lenders &nbsp;/&nbsp; " +
    state.pools.length +
    " pools &nbsp;/&nbsp; " +
    state.atoms.filter((a) => a.online !== 0).length +
    ' online slices</div></div><div class="art" aria-hidden="true"><canvas id="art"></canvas></div></div>';
  $("view").innerHTML =
    head(
      "Broker overview",
      "Monitor resource allocation and manage borrower leases.",
      newLease(),
    ) +
    hero +
    section(
      "Resource pools",
      poolCards(state.pools.slice(0, 3)),
      viewLink("inventory", "View inventory"),
    ) +
    section(
      "Recent leases",
      table(state.jobs.slice(0, 5)),
      viewLink("leases", "View ledger"),
    ) +
    '<div class="footer" id="sync"></div>';
  drawChip();
}
// Isometric processor illustration. All coordinates are decorative and carry no telemetry.
function drawChip() {
  const canvas = $("art");
  if (!canvas || !canvas.clientWidth) return;
  const w = canvas.clientWidth,
    h = canvas.clientHeight,
    ratio = Math.min(devicePixelRatio || 1, 2);
  canvas.width = w * ratio;
  canvas.height = h * ratio;
  const c = canvas.getContext("2d");
  if (!c) return;
  c.scale(ratio, ratio);
  c.translate(w * 0.54, h * 0.58);
  const scale = Math.min(w / 238, h / 164);
  c.scale(scale, scale);
  const pt = (x, y, z = 0) => [(x - y) * 0.95, (x + y) * 0.44 - z];
  function shape(points, fill, line, width = 0.9) {
    c.beginPath();
    points.forEach(([x, y, z], i) => {
      const p = pt(x, y, z);
      if (i) c.lineTo(...p);
      else c.moveTo(...p);
    });
    if (fill) {
      c.closePath();
      c.fillStyle = fill;
      c.fill();
    }
    if (line) {
      c.lineWidth = width;
      c.strokeStyle = line;
      c.stroke();
    }
  }
  for (let i = -3; i <= 3; i++) {
    for (const sign of [-1, 1]) {
      const a = sign * 42,
        b = sign * (56 + Math.abs(i) * 3),
        d = sign * (85 + Math.abs(i) * 5),
        k = i * 9;
      for (const swap of [false, true]) {
        let pts = [
          [a, k, 0],
          [b, k, 0],
          [b + sign * 7, k + 5, 0],
          [d, k + 5, 0],
        ];
        if (swap) pts = pts.map(([x, y, z]) => [y, x, z]);
        shape(pts, null, i % 3 === 0 ? "#bd8158" : "#687b63");
        const p = pt(...pts[3]);
        c.fillStyle = i % 3 === 0 ? "#eca465" : "#84917a";
        c.beginPath();
        c.arc(...p, 1.5, 0, Math.PI * 2);
        c.fill();
      }
    }
  }
  function slab(s, z, t, top, front, side, edge) {
    shape(
      [
        [-s, s, z],
        [s, s, z],
        [s, s, z - t],
        [-s, s, z - t],
      ],
      front,
      edge,
    );
    shape(
      [
        [s, -s, z],
        [s, s, z],
        [s, s, z - t],
        [s, -s, z - t],
      ],
      side,
      edge,
    );
    shape(
      [
        [-s, -s, z],
        [s, -s, z],
        [s, s, z],
        [-s, s, z],
      ],
      top,
      edge,
    );
  }
  slab(45, 2, 6, "#39473a", "#28362d", "#314035", "#86917c");
  slab(39, 12, 6, "#4c5845", "#2e3b30", "#40503f", "#98a68a");
  slab(31, 23, 7, "#f59a61", "#9f5638", "#c37248", "#f9b480");
  slab(24, 27, 3, "#303c30", "#495043", "#4c5344", "#e6a578");
  for (let i = -2; i <= 2; i++)
    for (let j = -2; j <= 2; j++) {
      const x = i * 7,
        y = j * 7;
      shape(
        [
          [x - 2.5, y - 2.5, 27],
          [x + 2.5, y - 2.5, 27],
          [x + 2.5, y + 2.5, 27],
          [x - 2.5, y + 2.5, 27],
        ],
        (i + j) % 3 === 0 ? "#f19c69" : "#a3815c",
        null,
      );
    }
}
function poolCards(pools) {
  if (!pools.length)
    return '<div class="empty">No pools in this inventory.</div>';
  return (
    '<div class="cards pools">' +
    pools
      .map((p) => {
        const n = Math.min(p.cap, 24),
          used = p.cap ? Math.round((p.used / p.cap) * n) : 0,
          shared =
            new Set(
              state.atoms
                .filter((a) => p.atoms.includes(a.name))
                .map((a) => a.owner),
            ).size > 1;
        return (
          '<button class="pool" data-action="pool" data-name="' +
          esc(p.name) +
          '"><span class="pool-top"><span class="pool-icon ' +
          (shared ? "fabric" : "") +
          '">' +
          icon(shared ? "fabric" : "chip") +
          "</span>" +
          icon("arrow") +
          '</span><span class="pool-title" style="display:block">' +
          esc(p.name) +
          '</span><span class="segments" aria-hidden="true">' +
          Array.from(
            { length: n },
            (_, i) => '<i class="' + (i < used ? "used" : "") + '"></i>',
          ).join("") +
          '</span><span class="pool-bottom"><span><b>' +
          p.used +
          " / " +
          p.cap +
          "</b> units held</span><span>" +
          (p.cap ? Math.round((100 * p.used) / p.cap) + "%" : "Offline") +
          "</span></span></button>"
        );
      })
      .join("") +
    "</div>"
  );
}
function table(jobs) {
  const body = jobs
    .map(
      (j) =>
        '<tr><td><button class="task-link" data-action="job" data-id="' +
        j.id +
        '"><span class="task-icon">' +
        icon("task") +
        "</span>" +
        esc(j.task) +
        "</button></td><td>" +
        pill(j.phase) +
        '</td><td class="code">' +
        esc(j.p) +
        '</td><td class="code">' +
        esc(j.selector) +
        '</td><td class="code">#' +
        j.id +
        "</td></tr>",
    )
    .join("");
  return (
    '<div class="ledger scroll"><table><thead><tr><th>Task</th><th>Phase</th><th>Sponsor</th><th>Selector</th><th>Lease</th></tr></thead><tbody>' +
    body +
    "</tbody></table>" +
    (!jobs.length ? '<p class="empty">No matching leases.</p>' : "") +
    "</div>"
  );
}
function ledger() {
  const focus = document.activeElement?.id,
    cursor = $("search")?.selectionStart;
  $("view").innerHTML =
    head(
      "Lease ledger",
      "Inspect attempts, run a kernel or close a lease.",
      newLease(),
    ) +
    '<div class="toolbar"><label><span class="sr">Search tasks and sponsors</span><input type="search" id="search" placeholder="Search task, sponsor or lease…" value="' +
    esc(search) +
    '"></label><label><span class="sr">Filter by phase</span><select id="phase">' +
    ["all", "queued", "active", "closing", "published", "cancelled"]
      .map(
        (p) =>
          "<option " +
          (p === filter ? "selected" : "") +
          ' value="' +
          p +
          '">' +
          (p === "all"
            ? "All phases"
            : p.charAt(0).toUpperCase() + p.slice(1)) +
          "</option>",
      )
      .join("") +
    '</select></label></div><div id="rows"></div><div class="footer" id="sync"></div>';
  ledgerRows();
  if (focus === "search") {
    $("search").focus();
    $("search").setSelectionRange(cursor, cursor);
  }
}
function ledgerRows() {
  const q = search.toLowerCase().trim();
  $("rows").innerHTML = table(
    state.jobs.filter(
      (j) =>
        (filter === "all" || j.phase === filter) &&
        [j.task, j.p, j.selector, j.actor, "#" + j.id].some((v) =>
          v.toLowerCase().includes(q),
        ),
    ),
  );
}
function inventory() {
  const owners = [...new Set(state.atoms.map((a) => a.owner))];
  const cards = owners
    .map(
      (o) =>
        '<article class="inventory-card"><h3>' +
        icon("chip") +
        esc(o) +
        "</h3>" +
        state.atoms
          .filter((a) => a.owner === o)
          .map(
            (a) =>
              '<div class="in-row"><span>' +
              code(a.name) +
              (a.cpu != null ? " · CPU " + a.cpu : "") +
              "</span>" +
              (a.lease
                ? '<button class="small-btn" data-action="job" data-id="' +
                  a.lease +
                  '">Lease #' +
                  a.lease +
                  "</button>"
                : a.online === 0
                  ? '<span class="pill">Offline</span>'
                  : '<span class="pill">Free</span>') +
              "</div>",
          )
          .join("") +
        "</article>",
    )
    .join("");
  $("view").innerHTML =
    head(
      "Resource inventory",
      "Inspect pool charges, lender slices and named bundles.",
      newLease(),
    ) +
    section("Resource pools", poolCards(state.pools)) +
    section("Lenders", '<div class="cards">' + cards + "</div>") +
    section(
      "Named bundles",
      '<div class="inventory-card">' +
        (state.bundles
          .map(
            (b) =>
              '<div class="pool-row">' +
              code("@" + b.name) +
              "<span>" +
              esc(b.atoms.split(",").join(", ")) +
              "</span></div>",
          )
          .join("") || "No bundles configured.") +
        "</div>",
    ) +
    '<div class="footer" id="sync"></div>';
}
function dialogHead(title, subtitle = "") {
  return (
    '<div class="detail-head"><div><h2 class="dialog-title" id="modalTitle">' +
    esc(title) +
    "</h2>" +
    (subtitle ? '<p class="subtle">' + esc(subtitle) + "</p>" : "") +
    '</div><button aria-label="Close dialog" class="close" data-action="close">' +
    icon("close") +
    "</button></div>"
  );
}
function openDialog(type, values = {}) {
  if (!$("dialog").open) lastFocus = document.activeElement;
  modal = { type, ...values };
  $("dialog").setAttribute("aria-labelledby", "modalTitle");
  if (type === "new") requestForm();
  if (type === "job") renderJob();
  if (type === "pool") {
    const p = state.pools.find((p) => p.name === modal.name),
      atoms = state.atoms.filter((a) => p.atoms.includes(a.name));
    $("dialogBody").innerHTML =
      dialogHead(p.name, "Pool capacity") +
      "<p>" +
      p.used +
      " of " +
      p.cap +
      ' units held. Closing leases retain their charges until owners acknowledge release.</p><div class="detail-section"><h3>Charged slices</h3>' +
      atoms
        .map(
          (a) =>
            '<div class="in-row">' +
            code(a.name) +
            (a.lease
              ? '<button class="small-btn" data-action="job" data-id="' +
                a.lease +
                '">Lease #' +
                a.lease +
                "</button>"
              : a.online === 0
                ? '<span class="pill">Offline</span>'
                : '<span class="pill">Free</span>') +
            "</div>",
        )
        .join("") +
      "</div>";
  }
  if (type === "guide") renderGuide();
  if (!$("dialog").open) $("dialog").showModal();
  if (type === "guide") $("modalTitle").focus();
}
const guideKey = "devicebroker-walkthrough-v1";
let guideChecked = false;

function maybeStartGuide() {
  if (guideChecked) return;
  guideChecked = true;
  try {
    if (localStorage.getItem(guideKey)) return;
    // The loopback launcher can choose a different port on every run.
    if (!snapshot && document.cookie.split("; ").includes(guideKey + "=seen"))
      return;
  } catch {}
  openDialog("guide", { step: 0 });
}

function rememberGuide() {
  try {
    localStorage.setItem(guideKey, "seen");
    if (!snapshot)
      document.cookie =
        guideKey + "=seen; Path=/; Max-Age=31536000; SameSite=Strict";
  } catch {}
}

function guideSteps() {
  return [
    {
      title: "Start with the overview",
      detail: demo
        ? "This interactive demo runs in your browser with simulated lenders. The overview shows active leases, free slices and queued requests."
        : "The overview shows active leases, free slices and queued requests. Use it to check availability before requesting a resource.",
      page: "overview",
      action: "Open overview",
    },
    {
      title: "Inspect the resource inventory",
      detail:
        "Open a pool to see its capacity and which slices are held. Lenders may offer multiple CPU slices, so separate borrowers can lease different slices on the same lender.",
      page: "inventory",
      action: "Open inventory",
    },
    {
      title: "Request a lease",
      detail: readOnly
        ? "Open the request form to see the available sponsors and selectors. Launch the local console to submit a real request."
        : "Name a task and choose a sponsor. Select One slice to let the broker choose an eligible CPU. Your request queues if those slices are busy.",
      page: "request",
      action: "Open request form",
    },
    {
      title: "Follow a lease to its result",
      detail:
        "Open an active task in the ledger. Run a kernel, seal the lease once its stages finish, then read the result after publication.",
      page: "leases",
      action: "Open lease ledger",
    },
  ];
}

function renderGuide() {
  const steps = guideSteps();
  const index = modal.step;
  const step = steps[index];
  $("dialogBody").innerHTML =
    dialogHead(
      step.title,
      "Walkthrough · " + (index + 1) + " of " + steps.length,
    ) +
    '<p class="guide-detail">' +
    esc(step.detail) +
    "</p>" +
    '<button class="text-btn guide-link" data-action="guide-go">' +
    esc(step.action) +
    icon("right") +
    "</button>" +
    '<div class="actions"><button class="btn" data-action="close">' +
    (index === steps.length - 1 ? "Finish" : "Skip") +
    "</button>" +
    (index > 0
      ? '<button class="btn" data-action="guide-back">Back</button>'
      : "") +
    (index < steps.length - 1
      ? '<button class="btn primary" data-action="guide-next">Next</button>'
      : "") +
    "</div>";
  $("modalTitle").tabIndex = -1;
  if ($("dialog").open) $("modalTitle").focus();
}

function endDialog() {
  if (!pending) $("dialog").close();
}
function selectors(p) {
  const permitted = new Set(
      state.permits.filter((a) => a.p === p).map((a) => a.atom),
    ),
    opts = [];
  for (const b of state.bundles) {
    const atoms = b.atoms.split(",");
    if (b.sponsors?.includes(p) || atoms.some((a) => permitted.has(a)))
      opts.push(["any@" + b.name, "One slice · " + b.name]);
    if (b.atoms && atoms.length <= 64 && atoms.every((a) => permitted.has(a)))
      opts.push(["@" + b.name, "Whole bundle · " + b.name]);
  }
  for (const a of state.atoms)
    if (a.online !== 0 && permitted.has(a.name))
      opts.push([a.name, "Exact slice · " + a.name]);
  return opts;
}
function setSelectors() {
  const opts = selectors($("sponsor").value);
  if (opts.length) opts.push(["custom", "Custom combination…"]);
  $("selector").innerHTML = opts
    .map(([v, l]) => '<option value="' + esc(v) + '">' + esc(l) + "</option>")
    .join("");
  $("submitLease").disabled = !opts.length || readOnly;
  $("customSelector").hidden = true;
  $("customValue").required = false;
  $("selectionHelp").textContent = opts.length
    ? "Busy resources queue automatically."
    : "This sponsor has no permitted slices.";
}
function requestForm() {
  let sponsors = Object.keys(state.rights)
    .filter((p) => state.rights[p].includes("s"))
    .sort((a, b) => Number(b.startsWith("u.")) - Number(a.startsWith("u.")));
  modal.key =
    "ui-" + (globalThis.crypto?.randomUUID?.() || Date.now().toString(36));
  $("dialogBody").innerHTML =
    dialogHead("Request lease", "Reserve resources for a named task.") +
    '<form id="request" class="form-grid"><label class="field">Task name<input name="task" required maxlength="80" pattern="[A-Za-z0-9_.\\-]+" placeholder="e.g. vector-analysis" autocomplete="off"></label><label class="field">Sponsor<select id="sponsor" name="sponsor">' +
    sponsors.map((p) => "<option>" + esc(p) + "</option>").join("") +
    '</select></label><label class="field">Resource selector<select name="selector" id="selector" required></select><span class="help" id="selectionHelp"></span></label><label class="field" id="customSelector" hidden>Exact slices or bundles<input name="custom" id="customValue" placeholder="east.cpu.0,east.cpu.1"></label><label class="field">Predecessors (optional)<input name="deps" placeholder="Comma-separated task names"></label><div class="message" id="formError" role="alert"></div>' +
    (readOnly
      ? '<p class="preview-info">Open the local console to submit this request.</p>'
      : "") +
    '<div class="actions"><button type="button" data-action="close" class="btn">Close</button><button class="btn primary" id="submitLease">Submit request</button></div></form>';
  setSelectors();
}
function renderJob() {
  const j = state.jobs.find((j) => j.id === modal.id);
  if (!j) {
    endDialog();
    return;
  }
  const done = j.stages.length > 0 && j.stages.every((s) => s.stage === "done");
  const info = [
    ["Borrower", j.actor],
    ["Sponsor", j.p],
    ["Selector", j.selector],
    ["Predecessors", j.deps === "-" ? "None" : j.deps],
    ["Kernel", j.kind || "Unassigned"],
  ];
  if (j.reason) info.push(["Closure", j.reason]);
  const btn = (a, t, css = "") =>
    '<button class="btn ' +
    css +
    '" data-action="' +
    a +
    '">' +
    t +
    "</button>";
  let actions = "";
  if (!readOnly) {
    if (j.phase === "active" && j.rights.includes("e")) {
      if (!j.op) actions += btn("kernel", "Run kernel", "primary");
      else if (done) actions += btn("seal", "Seal lease", "primary");
    }
    if (j.phase === "published" && j.rights.includes("i"))
      actions += btn("result", "Read result", "primary");
    if (["active", "queued"].includes(j.phase) && j.rights.includes("c"))
      actions += btn(
        "confirm",
        j.phase === "queued" ? "Withdraw request" : "Cancel lease",
        "danger",
      );
  }
  const actionBlock = modal.confirm
    ? "<p>Confirm " +
      (j.phase === "queued"
        ? "withdrawal of this request"
        : "cancellation of this lease") +
      '?</p><div class="actions">' +
      btn("back", "Keep lease") +
      btn(j.phase === "queued" ? "withdraw" : "cancel", "Confirm", "danger") +
      "</div>"
    : '<div class="actions">' + actions + "</div>";
  $("dialogBody").innerHTML =
    dialogHead(j.task, "Lease #" + j.id) +
    pill(j.phase) +
    '<dl class="detail-list">' +
    info.map(([k, v]) => "<dt>" + k + "</dt><dd>" + esc(v) + "</dd>").join("") +
    '</dl><div class="detail-section"><h3>Execution stages</h3>' +
    (j.stages
      .map(
        (s) => '<div class="in-row">' + code(s.atom) + code(s.stage) + "</div>",
      )
      .join("") || '<p class="subtle">Slice assignment is pending.</p>') +
    "</div>" +
    actionBlock +
    '<div class="message" id="formError" role="alert"></div><p class="action-result" role="status">' +
    esc(modal.result || "") +
    "</p>";
}
function kernelForm() {
  $("dialogBody").innerHTML =
    dialogHead("Run kernel", "One operation per lease attempt.") +
    '<form id="kernelForm" class="form-grid"><label class="field">Kernel<select id="kind"><option value="dot">Dot product</option><option value="run">Atom-name fold</option></select></label><div class="form-grid" id="inputs"></div><p class="help">Inputs are integers from 0 through 1,000,000,006.</p><div class="message" id="formError" role="alert"></div><div class="actions"><button type="button" class="btn" data-action="back">Back</button><button class="btn primary">Run kernel</button></div></form>';
  kernelInputs();
}
function kernelInputs() {
  $("inputs").innerHTML =
    $("kind").value === "run"
      ? '<label class="field">Initial seed<input name="seed" value="0" required inputmode="numeric" pattern="[0-9]+"></label>'
      : '<label class="field">Vector X<input name="x" value="1,2,3,4" required></label><label class="field">Vector Y<input name="y" value="5,6,7,8" required></label>';
}
async function sendToBroker(request) {
  const res = await fetch("/api/action", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Console-Token": launchToken,
    },
    body: JSON.stringify(request),
  });
  const payload = await res.json();
  if (!res.ok) throw Error(payload.error || "Command failed.");
  return payload;
}

async function send(action, data = {}) {
  if (readOnly || pending) return;
  pending = true;
  stateRevision++;
  const err = $("formError");
  if (err) err.textContent = "";
  $("dialogBody")
    .querySelectorAll("button,select,input")
    .forEach((b) => (b.disabled = true));
  let success = false;
  try {
    const request = { action, id: modal.id, ...data };
    const payload = demo ? demo.act(request) : await sendToBroker(request);
    if (action === "submit")
      modal = { type: "job", id: Number(payload.message.split(" ")[1]) };
    modal.result = action === "result" ? "Published " + payload.message : "";
    modal.confirm = false;
    success = true;
    toast(action === "submit" ? "Lease request recorded" : payload.message);
  } catch (e) {
    if (err) err.textContent = e.message;
  } finally {
    pending = false;
    $("dialogBody")
      .querySelectorAll("button,select,input")
      .forEach((b) => (b.disabled = false));
    if (success) {
      // Wait for any in-flight refresh before requesting the committed state.
      while (fetching) await new Promise((r) => setTimeout(r, 25));
      await refresh();
      if (state.jobs.some((j) => j.id === modal?.id)) renderJob();
      else endDialog();
    }
  }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-action]");
  if (!b || pending) return;
  const a = b.dataset.action;
  if (a === "close") endDialog();
  else if (a === "new") openDialog(a);
  else if (a === "guide" && state) openDialog("guide", { step: 0 });
  else if (a === "guide-next" || a === "guide-back") {
    modal.step += a === "guide-next" ? 1 : -1;
    renderGuide();
  } else if (a === "guide-go") {
    const dest = guideSteps()[modal.step].page;
    rememberGuide();
    if (dest === "request") openDialog("new");
    else {
      endDialog();
      location.hash = dest;
    }
  } else if (a === "job") openDialog(a, { id: Number(b.dataset.id) });
  else if (a === "pool") openDialog(a, { name: b.dataset.name });
  else if (a === "confirm" || a === "back") {
    modal.confirm = a === "confirm";
    renderJob();
  } else if (a === "kernel") kernelForm();
  else if (["seal", "cancel", "withdraw", "result"].includes(a)) send(a);
});
document.addEventListener("input", (e) => {
  if (e.target.id === "search") {
    search = e.target.value;
    ledgerRows();
  }
});
document.addEventListener("change", (e) => {
  if (e.target.id === "phase") {
    filter = e.target.value;
    ledgerRows();
  }
  if (e.target.id === "sponsor") setSelectors();
  if (e.target.id === "selector") {
    const custom = e.target.value === "custom";
    $("customSelector").hidden = !custom;
    $("customValue").required = custom;
  }
  if (e.target.id === "kind") kernelInputs();
});
document.addEventListener("submit", (e) => {
  if (!["request", "kernelForm"].includes(e.target.id)) return;
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  if (data.selector === "custom") data.selector = data.custom;
  delete data.custom;
  for (const key of ["deps", "x", "y", "selector"])
    if (data[key])
      data[key] = data[key]
        .split(",")
        .map((s) => s.trim())
        .join(",");
  if (e.target.id === "request") send("submit", { ...data, key: modal.key });
  else send($("kind").value, data);
});
$("dialog").addEventListener("cancel", (e) => {
  if (pending) e.preventDefault();
});
$("dialog").addEventListener("close", () => {
  if (modal?.type === "guide") rememberGuide();
  modal = null;
  if (lastFocus?.isConnected) lastFocus.focus();
  else document.querySelector(".navlink.on")?.focus();
});
window.addEventListener("hashchange", route);
window.addEventListener("resize", drawChip);
route();
refresh();
if (!readOnly)
  setInterval(() => {
    if (!document.hidden && !pending) refresh();
  }, 2500);
