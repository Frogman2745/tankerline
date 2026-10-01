/* Tankerline UI.
 *
 * Vanilla, no build step. Two rules run through all of it:
 *
 *   1. Never render a number the API did not send. Nothing here computes a figure the
 *      backend could have computed -- a UI that derives its own totals is a second
 *      implementation nobody is testing.
 *   2. Show what was NOT understood as prominently as what was. A rejected constraint and
 *      an infeasible scenario are results, not errors to tuck away.
 *
 * On innerHTML: every interpolated string passes through escapeHtml, and the only
 * unescaped values are numbers that Pydantic has already validated as int or float. A
 * scenario POSTed to the API can carry arbitrary text in an incident name, so escaping is
 * not optional here even though this page only ever requests seeds.
 */

const $ = (id) => document.getElementById(id);
const api = async (path, options) => {
  const response = await fetch(path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `${response.status} ${response.statusText}`);
  return body;
};

const escapeHtml = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );

const empty = (message) => `<p class="empty">${escapeHtml(message)}</p>`;
const round = (n) => (Math.round(Number(n) * 10) / 10).toLocaleString();
//: Local wall clock, which is what the scenario times already are. Deliberately not
//: reformatted through Date(): these are naive local times and a timezone conversion
//: would silently shift every arrival on the page.
const clock = (iso) => (iso ? String(iso).slice(11, 16) : "-");
//: A source and its page, or just the source. MODEL_ASSUMPTION has no page, and
//: rendering "p." with nothing after it reads as a value that failed to load rather
//: than as a source that legitimately has no page to cite.
const cite = (c) =>
  escapeHtml(c.source_id) + (c.page ? ` p.${escapeHtml(c.page)}` : "");

//: The scenarios with a committed situation board in docs/, in the order they were judged.
//: Kept in step with scripts/write_situations.py by a test -- a picker offering a board that
//: does not exist would send a reader to a file they cannot read.
const BOARDS = [
  { seed: 13, label: "13 - 18:00, an hour to cutoff" },
  { seed: 118, label: "118 - protected tanker, no wind report" },
  { seed: 141, label: "141 - six fires, three supervisors" },
  { seed: 109, label: "109 - resource rich, nothing scarce" },
  { seed: 100, label: "100 - judged blind by the SME" },
];

let lastScenario = null;

/* ------------------------------------------------------------------ map */

/* An equirectangular projection with a fixed aspect. Honest about being a schematic:
 * at the scale of one GACC the distortion is small, and pretending otherwise would mean
 * shipping a projection library to draw thirty dots. */
function project(points, width, height, pad = 34) {
  const lats = points.map((p) => p.lat);
  const lons = points.map((p) => p.lon);
  let [minLat, maxLat] = [Math.min(...lats), Math.max(...lats)];
  let [minLon, maxLon] = [Math.min(...lons), Math.max(...lons)];

  // Degenerate extent (everything on one line) would divide by zero.
  if (maxLat - minLat < 1e-6) { minLat -= 0.5; maxLat += 0.5; }
  if (maxLon - minLon < 1e-6) { minLon -= 0.5; maxLon += 0.5; }

  return ({ lat, lon }) => ({
    x: pad + ((lon - minLon) / (maxLon - minLon)) * (width - pad * 2),
    // Latitude increases northward; SVG y increases downward.
    y: pad + ((maxLat - lat) / (maxLat - minLat)) * (height - pad * 2),
  });
}

function renderMap(scenario, result) {
  const W = 800, H = 600;
  const incidents = scenario.incidents.map((i) => ({
    id: i.incident_id, name: i.incident_name, lat: i.latitude, lon: i.longitude,
    priority: i.incident_priority, night: i.night_ops_authorized,
  }));
  const sites = scenario.sites
    .filter((s) => s.latitude !== null && s.longitude !== null)
    .map((s) => ({
      id: s.site_id, name: s.site_name, lat: s.latitude, lon: s.longitude,
      type: s.site_type,
    }));

  const all = [...incidents, ...sites];
  if (!all.length) { $("map").innerHTML = empty("No positioned features."); return; }

  const to = project(all, W, H);
  const byId = Object.fromEntries([...incidents, ...sites].map((f) => [f.id, to(f)]));
  const aircraftHome = {};
  for (const a of scenario.aircraft) aircraftHome[a.aircraft_id] = a.current_location_id || a.home_base_id;

  const optimized = new Set();
  const lines = [];
  for (const a of result.optimized_plan.assignments) {
    optimized.add(`${a.aircraft_id}->${a.incident_id}`);
    lines.push({ ...a, kind: "optimized" });
  }
  for (const a of result.baseline_plan.assignments) {
    if (!optimized.has(`${a.aircraft_id}->${a.incident_id}`)) lines.push({ ...a, kind: "baseline" });
  }

  const svg = [];
  svg.push(`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Allocation schematic">`);

  // Assignment lines first, so markers sit above them.
  for (const line of lines) {
    const from = byId[aircraftHome[line.aircraft_id]];
    const at = byId[line.incident_id];
    if (!from || !at) continue;
    const isOpt = line.kind === "optimized";
    svg.push(
      `<line class="assignment-line" x1="${from.x.toFixed(1)}" y1="${from.y.toFixed(1)}" ` +
      `x2="${at.x.toFixed(1)}" y2="${at.y.toFixed(1)}" ` +
      `stroke="${isOpt ? "#2ec4b6" : "#7a8699"}" stroke-width="${isOpt ? 2 : 1.4}" ` +
      `${isOpt ? "" : 'stroke-dasharray="5 4"'} opacity="${isOpt ? 0.85 : 0.5}">` +
      `<title>${escapeHtml(line.aircraft_id)} to ${escapeHtml(line.incident_id)} ` +
      `(${isOpt ? "optimized" : "baseline only"}), ${round(line.distance_nm)} nm, ` +
      `${line.sorties_in_window} sorties</title></line>`
    );
  }

  for (const s of sites) {
    const p = byId[s.id];
    const support = !s.type.includes("AIRTANKER");
    svg.push(
      `<rect x="${(p.x - 4).toFixed(1)}" y="${(p.y - 4).toFixed(1)}" width="8" height="8" rx="1.5" ` +
      `fill="${support ? "#57806f" : "#4fa3d1"}" opacity="0.9">` +
      `<title>${escapeHtml(s.name)} (${escapeHtml(s.type)})</title></rect>`
    );
  }

  // AIRCRAFT, drawn where they actually are rather than implied by a line. An aircraft
  // already over an incident and one sitting at a base look identical otherwise, and the
  // difference is the whole of the No Divert story.
  const held = new Set(result.optimized_plan.held_aircraft.map((h) => h.aircraft_id));
  const flying = new Set(result.optimized_plan.assignments.map((a) => a.aircraft_id));
  const seen = {};
  for (const a of scenario.aircraft) {
    const anchor = byId[a.current_location_id || a.home_base_id];
    if (!anchor) continue;
    // Fan out aircraft sharing a location so they do not stack into one dot.
    const key = a.current_location_id || a.home_base_id;
    const n = (seen[key] = (seen[key] || 0) + 1) - 1;
    const angle = (n * 2.39996);
    const r = n === 0 ? 0 : 7 + n * 1.4;
    const x = anchor.x + Math.cos(angle) * r;
    const y = anchor.y + Math.sin(angle) * r;
    const state = held.has(a.aircraft_id) ? "held"
      : flying.has(a.aircraft_id) ? "assigned" : "idle";
    const fill = state === "held" ? "#e0a92b" : state === "assigned" ? "#2ec4b6" : "#7a8699";
    svg.push(
      `<path d="M ${(x).toFixed(1)} ${(y - 4).toFixed(1)} L ${(x + 3.6).toFixed(1)} ` +
      `${(y + 3).toFixed(1)} L ${(x - 3.6).toFixed(1)} ${(y + 3).toFixed(1)} Z" ` +
      `fill="${fill}" opacity="${state === "idle" ? 0.55 : 0.95}">` +
      `<title>${escapeHtml(a.aircraft_id)} ${escapeHtml(a.aircraft_category)} - ` +
      `${state}${a.assigned_incident_id ? `, committed to ${escapeHtml(a.assigned_incident_id)}` : ""}` +
      `</title></path>`
    );
  }

  for (const i of incidents) {
    const p = byId[i.id];
    const count = result.optimized_plan.assignments.filter((a) => a.incident_id === i.id).length;
    const fill = i.priority <= 1 ? "#ff3d2e" : "#ff7043";
    svg.push(
      `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${6 + Math.min(count, 5) * 1.6}" ` +
      `fill="${fill}" opacity="0.88">` +
      `<title>${escapeHtml(i.name)} (${escapeHtml(i.id)}) priority ${i.priority}` +
      `${i.night ? ", night ops authorised" : ""} - ${count} aircraft</title></circle>`
    );
    svg.push(
      `<text x="${p.x.toFixed(1)}" y="${(p.y - 13).toFixed(1)}" text-anchor="middle" ` +
      `fill="#e6edf3" font-size="11">${escapeHtml(i.name)}</text>`
    );
  }

  svg.push("</svg>");
  $("map").innerHTML = svg.join("");
}

/* ------------------------------------------------------------------ panels */

function renderSummary(data) {
  const plan = data.result.optimized_plan;
  const base = data.result.baseline_plan;
  const clean = data.result.optimized_validation.violations.length === 0
    && data.result.baseline_validation.violations.length === 0;

  const metrics = [
    ["assignments", plan.assignments.length, ""],
    ["baseline", base.assignments.length, ""],
    ["deviations", data.result.deviations.length, ""],
    ["violations", data.result.optimized_validation.violations.length
      + data.result.baseline_validation.violations.length, clean ? "ok" : "bad"],
    ["solve", `${data.solve_ms} ms`, ""],
  ];

  $("plan-summary").innerHTML =
    `<div class="summary">${metrics.map(([label, value, cls]) =>
      `<div class="metric ${cls}"><span class="value">${escapeHtml(value)}</span>` +
      `<span class="label">${escapeHtml(label)}</span></div>`).join("")}</div>` +
    `<p class="reason"><span class="tag muted">${escapeHtml(data.approval.status)}</span> ` +
    `${escapeHtml(data.approval.note)}</p>`;
}

function renderAssignments(data) {
  const rows = data.result.optimized_plan.assignments;
  if (!rows.length) { $("assignments").innerHTML = empty("No aircraft assigned."); return; }
  $("assignments").innerHTML =
    `<div class="table-scroll"><table><thead><tr><th>Aircraft</th><th>Incident</th><th class="num">nm</th>` +
    `<th>Departs</th><th>On scene</th>` +
    `<th class="num">Sorties</th><th class="num">Gallons</th><th>Reload</th></tr></thead><tbody>` +
    rows.map((a) =>
      `<tr><td class="mono">${escapeHtml(a.aircraft_id)}${a.is_divert ? ' <span class="tag warn">divert</span>' : ""}</td>` +
      `<td class="mono">${escapeHtml(a.incident_id)}</td>` +
      `<td class="num">${round(a.distance_nm)}</td>` +
      `<td class="mono">${escapeHtml(clock(a.estimated_departure_at))}</td>` +
      `<td class="mono">${escapeHtml(clock(a.estimated_arrival_at))}</td>` +
      `<td class="num">${a.sorties_in_window}</td>` +
      `<td class="num">${round(a.deliverable_gallons)}</td>` +
      `<td class="mono">${escapeHtml(a.refill_site_id ?? "-")}</td></tr>`
    ).join("") + "</tbody></table></div>";
}

function renderDeviations(data) {
  const rows = data.result.deviations;
  if (!rows.length) {
    $("deviations").innerHTML = empty("The optimized plan matches standard practice exactly.");
    return;
  }
  $("deviations").innerHTML = rows.map((d) =>
    `<div class="citation"><div class="src">${escapeHtml(d.incident_id)} &mdash; ` +
    `${escapeHtml(d.reason)}</div>` +
    `<div class="text">${escapeHtml(d.explanation)}</div>` +
    `<div class="reason">baseline [${d.baseline_aircraft_ids.map(escapeHtml).join(", ") || "none"}] ` +
    `&rarr; optimized [${d.optimized_aircraft_ids.map(escapeHtml).join(", ") || "none"}]` +
    `${d.delta_gallons ? `, ${round(d.delta_gallons)} gal` : ""}</div></div>`
  ).join("");
}

function renderActions(data) {
  const parts = [];
  const items = data.result.optimized_plan.action_items;
  const unmet = data.result.optimized_plan.unmet_demand;
  const rejections = data.parse ? data.parse.rejections : [];
  const unparsed = data.parse ? data.parse.unparsed : [];

  if (rejections.length || unparsed.length) {
    parts.push(`<h3 class="hint">Not understood</h3>`);
    parts.push(rejections.map((r) =>
      `<div class="citation" style="border-left-color:var(--bad)">` +
      `<div class="src">${escapeHtml(r.reason)}</div>` +
      `<div class="text">${escapeHtml(r.detail)}</div></div>`).join(""));
    parts.push(unparsed.map((u) =>
      `<div class="citation" style="border-left-color:var(--warn)">` +
      `<div class="src">UNPARSED</div><div class="text">${escapeHtml(u)}</div></div>`).join(""));
  }

  if (items.length) {
    parts.push(`<h3 class="hint">Order (never blocks the plan)</h3>`);
    parts.push(items.map((a) =>
      `<div class="citation"><div class="src">${cite(a.citation)}</div>` +
      `<div class="text">${escapeHtml(a.text)}</div></div>`).join(""));
  }

  const short = unmet.filter((u) => u.shortfall_value > 0);
  if (short.length) {
    parts.push(`<h3 class="hint">Unmet demand <span class="hint">triage, not a violation</span></h3>`);
    parts.push(`<div class="table-scroll"><table><thead><tr><th>Incident</th><th class="num">Filled</th>` +
      `<th class="num">Cap</th><th class="num">Short</th></tr></thead><tbody>` +
      short.map((u) =>
        `<tr><td class="mono">${escapeHtml(u.incident_id)}</td>` +
        `<td class="num">${round(u.filled_value)}</td>` +
        `<td class="num">${round(u.demand_cap_value)}</td>` +
        `<td class="num">${round(u.shortfall_value)}</td></tr>`).join("") + "</tbody></table></div>");
  }

  $("actions").innerHTML = parts.join("") || empty("Nothing outstanding.");
}

function renderHeld(data) {
  const rows = data.result.optimized_plan.held_aircraft;
  if (!rows.length) {
    $("held").innerHTML = empty("No aircraft is committed without flying.");
    return;
  }
  $("held").innerHTML = rows.map((h) =>
    `<div class="citation" style="border-left-color:var(--warn)">` +
    `<div class="src">${escapeHtml(h.aircraft_id)} &mdash; ${escapeHtml(h.incident_id)}</div>` +
    `<div class="text">${escapeHtml(h.reason)}</div>` +
    (h.unmet_rule_ids && h.unmet_rule_ids.length
      ? `<div class="reason">blocked by ${h.unmet_rule_ids.map(escapeHtml).join(", ")}</div>`
      : `<div class="reason">no supervision rule is blocking this one</div>`) +
    `</div>`
  ).join("");
}

function renderRules(data) {
  const rows = data.result.optimized_plan.rule_evaluations;
  if (!rows.length) {
    // NOT the same as "all clear". A plan with no evaluations is a plan where supervision
    // was never checked, which is the most dangerous output this system can emit.
    $("rules").innerHTML = empty(
      "No supervision rule was evaluated for this plan. That is not the same as compliant."
    );
    return;
  }
  const fired = rows.filter((r) => r.status !== "NOT_TRIGGERED");
  const body = (fired.length ? fired : rows).map((r) => {
    const cls = r.status === "SATISFIED" ? "ok" : r.status === "NOT_TRIGGERED" ? "muted" : "warn";
    return `<tr><td class="mono">${escapeHtml(r.incident_id)}</td>` +
      `<td class="mono">${escapeHtml(r.rule_id)}</td>` +
      `<td><span class="tag ${cls}">${escapeHtml(r.status)}</span></td>` +
      `<td class="mono">${cite(r.citation)}</td></tr>`;
  }).join("");
  $("rules").innerHTML =
    `<p class="reason">${fired.length} of ${rows.length} evaluations triggered. ` +
    `Every row carries the page it came from.</p>` +
    `<div class="table-scroll"><table><thead><tr><th>Incident</th><th>Rule</th>` +
    `<th>Status</th><th>Source</th></tr></thead><tbody>${body}</tbody></table></div>`;
}

function renderProvenance(data) {
  const p = data.provenance;
  const unverified = p.unverified_sources_cited;
  $("provenance").innerHTML =
    `<div class="summary">` +
    `<div class="metric warn"><span class="value">${p.placeholder_parameters}</span>` +
    `<span class="label">of ${p.total_parameters} parameters unverified</span></div>` +
    `<div class="metric"><span class="value">${p.scenario_is_synthetic ? "synthetic" : "supplied"}</span>` +
    `<span class="label">scenario data</span></div>` +
    `</div>` +
    (unverified.length
      ? `<p class="reason">Cites unverified sources: ${unverified.map(escapeHtml).join(", ")}</p>`
      : `<p class="reason">No unverified sources cited by this scenario.</p>`) +
    `<p class="reason">Every operational figure in this plan is a placeholder awaiting
     subject-matter-expert verification. The plan is arithmetically consistent, not
     operationally sound.</p>`;
}

/* ------------------------------------------------------------------ actions */

async function runPlan() {
  const button = $("plan-btn");
  button.disabled = true;
  $("status").className = "status";
  $("status").textContent = "Solving...";

  try {
    const seed = Number($("seed").value);
    const body = {
      seed,
      use_real_bases: $("real-bases").checked,
    };
    const message = $("message").value.trim();
    if (message) body.dispatcher_message = message;

    const data = await api("/api/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

    lastScenario = await api(`/api/scenario/${seed}?use_real_bases=${body.use_real_bases}`);

    const plan = data.result.optimized_plan;
    if (plan.solver_status === "INFEASIBLE") {
      // Not an error. The scenario genuinely has no lawful plan, and the explanation is
      // the most useful thing the tool can produce.
      $("status").className = "status infeasible";
      $("status").innerHTML =
        `<strong>No lawful plan exists for this scenario.</strong>` +
        `<pre>${escapeHtml(plan.infeasibility_explanation || "")}</pre>`;
    } else {
      $("status").className = "status";
      $("status").innerHTML =
        `<span class="tag ok">${escapeHtml(plan.solver_status)}</span> ` +
        `${plan.assignments.length} assignments, ${data.result.deviations.length} deviations ` +
        `from standard practice, solved in ${data.solve_ms} ms.`;
    }

    renderSummary(data);
    renderAssignments(data);
    renderDeviations(data);
    renderActions(data);
    renderHeld(data);
    renderRules(data);
    renderProvenance(data);
    renderMap(lastScenario, data.result);
  } catch (error) {
    $("status").className = "status error";
    $("status").textContent = `Failed: ${error.message}`;
  } finally {
    button.disabled = false;
  }
}

async function runSopSearch() {
  const query = $("sop-q").value.trim();
  if (!query) return;
  const button = $("sop-btn");
  button.disabled = true;
  $("sop-results").innerHTML = `<p class="empty">Searching...</p>`;

  try {
    const data = await api(`/api/sop/search?q=${encodeURIComponent(query)}&limit=5`);
    if (data.no_answer || !data.results.length) {
      $("sop-results").innerHTML = empty(data.note || "No passage in the indexed documents matches.");
      return;
    }
    $("sop-results").innerHTML = data.results.map((r) =>
      `<div class="citation"><div class="src">${escapeHtml(r.citation)}</div>` +
      `<div class="text">${escapeHtml(r.text.slice(0, 420))}${r.text.length > 420 ? "&hellip;" : ""}</div></div>`
    ).join("");
  } catch (error) {
    // THE CORPUS MAY SIMPLY NOT BE THERE. `scripts/fetch_sources.py` downloads the public
    // PDFs and they are not in the repository, so a fresh clone or a container built
    // without them answers 503 here. Saying "failed" would read as a broken tool; this is
    // a missing input with a one-line fix, and every other panel on the page still works.
    const missing = /not loaded|fetch_sources/i.test(error.message || "");
    $("sop-results").innerHTML = missing
      ? `<div class="citation" style="border-left-color:var(--warn)">` +
        `<div class="src">SOP corpus not loaded</div>` +
        `<div class="text">${escapeHtml(error.message)}</div>` +
        `<div class="reason">Citation lookup is unavailable until the public source ` +
        `documents are fetched. Planning, supervision rules and every other panel on this ` +
        `page are unaffected &mdash; they read the ruleset and parameters, not the PDFs.` +
        `</div></div>`
      : empty(error.message);
  } finally {
    button.disabled = false;
  }
}

function initBoards() {
  const select = $("board");
  select.innerHTML =
    `<option value="">custom seed</option>` +
    BOARDS.map((b) => `<option value="${b.seed}">${escapeHtml(b.label)}</option>`).join("");
  select.value = String(BOARDS[0].seed);
  $("seed").value = String(BOARDS[0].seed);
  select.addEventListener("change", () => {
    if (!select.value) return;
    $("seed").value = select.value;
    runPlan();
  });
  // Typing a seed by hand drops the picker back to "custom", so the two never disagree.
  $("seed").addEventListener("input", () => {
    const match = BOARDS.some((b) => String(b.seed) === $("seed").value);
    select.value = match ? $("seed").value : "";
  });
}

initBoards();
$("plan-btn").addEventListener("click", runPlan);
$("sop-btn").addEventListener("click", runSopSearch);
$("message").addEventListener("keydown", (e) => { if (e.key === "Enter") runPlan(); });
$("sop-q").addEventListener("keydown", (e) => { if (e.key === "Enter") runSopSearch(); });
$("seed").addEventListener("keydown", (e) => { if (e.key === "Enter") runPlan(); });

runPlan();
