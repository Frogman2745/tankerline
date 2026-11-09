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
//: A horizontal bar for a magnitude against a cap. Returns the number BESIDE the bar,
//: never instead of it: a bar communicates proportion and cannot be read off to a figure,
//: and the figure is what a dispatcher writes down.
//:
//: `over` is its own colour because exceeding a fire's stated capacity is not "more of a
//: good thing" -- it is the unpriced-overshoot defect the README names, and it should look
//: different from filling the cap exactly.
const bar = (value, cap) => {
  const n = Number(value) || 0;
  const c = Number(cap) || 0;
  const pct = c > 0 ? Math.min(100, (n / c) * 100) : (n > 0 ? 100 : 0);
  const over = c > 0 && n > c;
  return (
    `<span class="bar"><span class="track">` +
    `<span class="fill${over ? " over" : ""}" style="width:${pct.toFixed(1)}%"></span>` +
    `</span><span class="n">${round(n)}</span></span>`
  );
};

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
//: The last solved result, kept so the schematic's view toggle can redraw without
//: asking the solver for the same answer again.
let lastResult = null;
let mapView = "both";

/* ------------------------------------------------------------------ map */

/* An equirectangular projection with a fixed aspect. Honest about being a schematic:
 * at the scale of one GACC the distortion is small, and pretending otherwise would mean
 * shipping a projection library to draw thirty dots. */
/* ------------------------------------------------------------------- projection */

/* An equirectangular projection with a cosine-of-latitude correction on longitude.
 *
 * The previous version stretched each axis independently to fill the box, which meant the
 * aspect ratio changed with every scenario and no distance on screen could be compared
 * with any other. Here one nautical mile is the same number of pixels everywhere, so the
 * scale bar below is honest and two legs that look equal are equal.
 */
function makeProjection(points, width, height, pad) {
  const lats = points.map((p) => p.lat);
  const lons = points.map((p) => p.lon);
  let [minLat, maxLat] = [Math.min(...lats), Math.max(...lats)];
  let [minLon, maxLon] = [Math.min(...lons), Math.max(...lons)];

  // Degenerate extent (everything on one line) would divide by zero.
  if (maxLat - minLat < 1e-6) { minLat -= 0.4; maxLat += 0.4; }
  if (maxLon - minLon < 1e-6) { minLon -= 0.4; maxLon += 0.4; }

  // Breathing room so marks near the edge are not clipped by their own radius.
  const padLat = (maxLat - minLat) * 0.12;
  const padLon = (maxLon - minLon) * 0.12;
  minLat -= padLat; maxLat += padLat;
  minLon -= padLon; maxLon += padLon;

  const midLat = (minLat + maxLat) / 2;
  const kx = Math.cos((midLat * Math.PI) / 180);   // a degree of longitude is shorter here

  const spanX = (maxLon - minLon) * kx;
  const spanY = maxLat - minLat;
  // ONE scale for both axes. This is what keeps the picture undistorted.
  const scale = Math.min((width - pad * 2) / spanX, (height - pad * 2) / spanY);

  const originX = pad + ((width - pad * 2) - spanX * scale) / 2;
  const originY = pad + ((height - pad * 2) - spanY * scale) / 2;

  const project = ({ lat, lon }) => ({
    x: originX + (lon - minLon) * kx * scale,
    // Latitude increases northward; SVG y increases downward.
    y: originY + (maxLat - lat) * scale,
  });
  // 1 degree of latitude is 60 nautical miles, by definition.
  project.pxPerNm = scale / 60;
  project.bounds = { minLat, maxLat, minLon, maxLon };
  return project;
}

/* ------------------------------------------------------------------------ glyphs */

/* SHAPE CARRIES CATEGORY, COLOUR CARRIES STATE. They are independent facts -- a helicopter
 * can be held and so can a VLAT -- so encoding both in one channel would make one of them
 * unreadable. Shape is also the channel that survives colour-vision deficiency and a
 * greyscale print.
 */
function aircraftGlyph(category, x, y) {
  const c = String(category || "");
  if (c === "HELICOPTER") {
    // Rotor disc with a hub: unmistakable against the fixed-wing darts at 10px.
    return (
      `<g><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="5" fill="none" ` +
      `stroke="currentColor" stroke-width="1.4" opacity="0.85"/>` +
      `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="1.8" fill="currentColor"/></g>`
    );
  }
  if (c === "SINGLE_ENGINE_AIRTANKER") {
    return `<path d="M ${x} ${y - 4} L ${x + 3.2} ${y + 2.8} L ${x - 3.2} ${y + 2.8} Z" fill="currentColor"/>`;
  }
  if (c === "VLAT" || c === "MAFFS") {
    // The heavies, drawn larger and swept: a reader should see the big iron at a glance.
    return (
      `<path d="M ${x} ${y - 6.4} L ${x + 5.6} ${y + 4.2} L ${x} ${y + 1.8} ` +
      `L ${x - 5.6} ${y + 4.2} Z" fill="currentColor"/>`
    );
  }
  if (c === "WATER_SCOOPER") {
    return (
      `<path d="M ${x} ${y - 5} L ${x + 4.6} ${y + 3.4} L ${x - 4.6} ${y + 3.4} Z" ` +
      `fill="none" stroke="currentColor" stroke-width="1.6"/>`
    );
  }
  // MULTI_ENGINE_AIRTANKER and anything new: the default dart.
  return (
    `<path d="M ${x} ${y - 5.2} L ${x + 4.4} ${y + 3.6} L ${x} ${y + 1.4} ` +
    `L ${x - 4.4} ${y + 3.6} Z" fill="currentColor"/>`
  );
}

/* ------------------------------------------------------------------------- the map */

function renderMap(scenario, result, view) {
  const W = 780, H = 660, PAD = 30;
  // Which plan everything on the schematic is derived from. "baseline" is a view of
  // standard practice ON ITS OWN -- the aircraft states, the coverage arcs and the
  // counts inside each incident all follow it, because a half-switched view that drew
  // baseline routes under optimized coverage would be a picture of neither plan.
  const plan = view === "baseline" ? result.baseline_plan : result.optimized_plan;

  const incidents = scenario.incidents.map((i) => ({
    id: i.incident_id, name: i.incident_name, lat: i.latitude, lon: i.longitude,
    priority: i.incident_priority, night: i.night_ops_authorized,
    wind: i.sustained_wind_knots,
    cap: i.explicit_scenario_cap ? i.explicit_scenario_cap.value : null,
  }));
  const sites = scenario.sites
    .filter((s) => s.latitude !== null && s.longitude !== null)
    .map((s) => ({ id: s.site_id, name: s.site_name, lat: s.latitude, lon: s.longitude, type: s.site_type }));

  const all = [...incidents, ...sites];
  if (!all.length) { $("map").innerHTML = empty("No positioned features."); return; }

  const to = makeProjection(all, W, H, PAD);
  const byId = Object.fromEntries(all.map((f) => [f.id, to(f)]));
  const where = {};
  for (const a of scenario.aircraft) where[a.aircraft_id] = a.current_location_id || a.home_base_id;

  const filled = {};
  for (const u of plan.unmet_demand) filled[u.incident_id] = u.filled_value;

  const svg = [];
  svg.push(
    `<svg viewBox="0 0 ${W} ${H}" role="img" ` +
    `aria-label="Schematic of aircraft assigned to incidents, with the California coastline for reference">`
  );

  /* --- defs ----------------------------------------------------------------------- */
  // Glow is applied to a GROUP, not to each element: one filter region per colour instead
  // of one per line, which keeps a board of nine routes and six fires cheap to paint.
  // The filter region has to be enlarged or the blur is clipped at each element's own box.
  svg.push(
    `<defs>` +
    `<filter id="g-opt" x="-60%" y="-60%" width="220%" height="220%">` +
    `<feGaussianBlur stdDeviation="2.6" result="b"/>` +
    `<feMerge><feMergeNode in="b"/><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>` +
    `</filter>` +
    `<filter id="g-fire" x="-80%" y="-80%" width="260%" height="260%">` +
    `<feGaussianBlur stdDeviation="4" result="b"/>` +
    `<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>` +
    `</filter>` +
    `<filter id="g-coast" x="-20%" y="-20%" width="140%" height="140%">` +
    `<feGaussianBlur stdDeviation="3.5" result="b"/>` +
    `<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>` +
    `</filter>` +
    // The fire's fill falls off from the centre, so a large incident does not read as a
    // flat disc the size of a county.
    `<radialGradient id="fire-fill">` +
    `<stop offset="0%" stop-color="#ff8a5c" stop-opacity="0.5"/>` +
    `<stop offset="100%" stop-color="#e8663a" stop-opacity="0.08"/>` +
    `</radialGradient>` +
    `</defs>`
  );

  /* --- the ground ----------------------------------------------------------------- */
  // California, from the US Census boundary (see scripts/fetch_basemap.py). It is here so
  // a reader can tell at a glance where in the state these fires are; it is not a basemap
  // and carries no terrain, no roads and no airspace.
  if (typeof BASEMAP !== "undefined") {
    for (const ring of BASEMAP.rings) {
      const d = ring.map(([lon, lat], i) => {
        const p = to({ lat, lon });
        return `${i ? "L" : "M"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`;
      }).join(" ");
      // Glowed, because the silhouette was a 1.2px line one shade off the background and
      // a reader could not actually find the coast on it.
      svg.push(
        `<path d="${d} Z" fill="#141c27" stroke="#38506e" stroke-width="1.3" ` +
        `filter="url(#g-coast)"/>`
      );
    }
  }

  /* --- graticule, labelled in degrees --------------------------------------------- */
  const b = to.bounds;
  const step = (b.maxLat - b.minLat) > 5 ? 2 : 1;
  for (let lat = Math.ceil(b.minLat / step) * step; lat <= b.maxLat; lat += step) {
    const y = to({ lat, lon: b.minLon }).y;
    svg.push(`<line class="grid-line" x1="0" y1="${y.toFixed(1)}" x2="${W}" y2="${y.toFixed(1)}"/>`);
    svg.push(`<text class="grat" x="5" y="${(y - 3).toFixed(1)}">${lat}&#176;N</text>`);
  }
  for (let lon = Math.ceil(b.minLon / step) * step; lon <= b.maxLon; lon += step) {
    const x = to({ lat: b.minLat, lon }).x;
    svg.push(`<line class="grid-line" x1="${x.toFixed(1)}" y1="0" x2="${x.toFixed(1)}" y2="${H}"/>`);
    svg.push(`<text class="grat" x="${(x + 4).toFixed(1)}" y="${H - 6}">${Math.abs(lon)}&#176;W</text>`);
  }

  /* --- routes --------------------------------------------------------------------- */
  const optimizedKeys = new Set(
    result.optimized_plan.assignments.map((a) => `${a.aircraft_id}->${a.incident_id}`)
  );
  let routes;
  if (view === "baseline") {
    // Every baseline assignment, in the recessive grey that means standard practice
    // everywhere else on the page -- not promoted to the optimized colour just because
    // it is the only thing on screen.
    routes = result.baseline_plan.assignments.map((a) => ({ ...a, kind: "baseline" }));
  } else if (view === "optimized") {
    routes = result.optimized_plan.assignments.map((a) => ({ ...a, kind: "optimized" }));
  } else {
    routes = [
      ...result.optimized_plan.assignments.map((a) => ({ ...a, kind: "optimized" })),
      ...result.baseline_plan.assignments
        .filter((a) => !optimizedKeys.has(`${a.aircraft_id}->${a.incident_id}`))
        .map((a) => ({ ...a, kind: "baseline" })),
    ];
  }
  // The baseline routes go down first and unglowed: they are the comparison, not the
  // finding, and a recessive dashed grey is the whole point of drawing them.
  const flow = [];
  svg.push(`<g>`);
  for (const route of routes) {
    const from = byId[where[route.aircraft_id]];
    const at = byId[route.incident_id];
    if (!from || !at) continue;
    const isOpt = route.kind === "optimized";
    const x1 = from.x.toFixed(1), y1 = from.y.toFixed(1);
    const x2 = at.x.toFixed(1), y2 = at.y.toFixed(1);
    svg.push(
      `<line class="assignment-line" data-ac="${escapeHtml(route.aircraft_id)}" ` +
      `x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" ` +
      `stroke="${isOpt ? "#2bb892" : "#8b95a6"}" stroke-width="${isOpt ? 2 : 1.1}" ` +
      `${isOpt ? "" : 'stroke-dasharray="5 5"'} opacity="${isOpt ? 0.85 : 0.34}">` +
      `<title>${escapeHtml(route.aircraft_id)} to ${escapeHtml(route.incident_id)} ` +
      `(${isOpt ? "optimized" : "baseline only"}), ${round(route.distance_nm)} nm, ` +
      `${route.sorties_in_window} sortie(s), ${round(route.deliverable_gallons)} gal</title></line>`
    );
    // A short dash travelling from the origin toward the fire. It is decoration with a
    // direction: a static line says these two points are related, this says which way the
    // aircraft goes. Purely an emphasis layer -- the solid line above already carries the
    // assignment, so the stylesheet can drop this entirely under reduced motion.
    if (isOpt) {
      flow.push(
        `<line class="flow" data-ac="${escapeHtml(route.aircraft_id)}" ` +
        `x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" ` +
        `stroke="#7df4d0" stroke-width="2.4" stroke-linecap="round" ` +
        `stroke-dasharray="1 15"/>`
      );
    }
  }
  svg.push(`</g><g filter="url(#g-opt)" aria-hidden="true">${flow.join("")}</g>`);

  /* --- supervision ---------------------------------------------------------------- */
  // Half the model and it was not on the map at all. A fire with aircraft over it and no
  // supervisor looks identical to one with a supervisor unless this is drawn.
  const supPos = {};
  for (const s of scenario.supervision_resources || []) {
    const anchor = byId[s.current_location_id];
    if (anchor) supPos[s.supervision_resource_id] = anchor;
  }
  for (const s of plan.supervision_assignments || []) {
    const from = supPos[s.supervision_resource_id];
    const at = byId[s.incident_id];
    if (!from || !at) continue;
    svg.push(
      `<line x1="${from.x.toFixed(1)}" y1="${from.y.toFixed(1)}" x2="${at.x.toFixed(1)}" ` +
      `y2="${at.y.toFixed(1)}" stroke="#9085e9" stroke-width="1.3" stroke-dasharray="2 4" ` +
      `opacity="0.75"><title>${escapeHtml(s.supervision_resource_id)} supervising ` +
      `${escapeHtml(s.incident_id)}</title></line>`
    );
  }

  /* --- sites ---------------------------------------------------------------------- */
  for (const s of sites) {
    const p = byId[s.id];
    const support = !s.type.includes("AIRTANKER");
    svg.push(
      `<rect x="${(p.x - 3.5).toFixed(1)}" y="${(p.y - 3.5).toFixed(1)}" width="7" height="7" ` +
      `rx="1.5" fill="${support ? "#4c6b7a" : "#3987e5"}" opacity="0.95">` +
      `<title>${escapeHtml(s.name)} (${escapeHtml(s.type)})</title></rect>`
    );
  }

  /* --- aircraft ------------------------------------------------------------------- */
  const held = new Set(plan.held_aircraft.map((h) => h.aircraft_id));
  const flying = new Set(plan.assignments.map((a) => a.aircraft_id));
  const seen = {};
  for (const a of scenario.aircraft) {
    const anchor = byId[where[a.aircraft_id]];
    if (!anchor) continue;
    const key = where[a.aircraft_id];
    const n = (seen[key] = (seen[key] || 0) + 1) - 1;
    const angle = n * 2.39996;            // golden angle: even spread, no clumping
    const r = n === 0 ? 0 : 10 + n * 1.6;
    const x = anchor.x + Math.cos(angle) * r;
    const y = anchor.y + Math.sin(angle) * r;
    const state = held.has(a.aircraft_id) ? "held" : flying.has(a.aircraft_id) ? "assigned" : "idle";
    const colour = state === "held" ? "#c98500" : state === "assigned" ? "#2bb892" : "#6c7b8f";
    svg.push(
      `<g class="ac" data-ac="${escapeHtml(a.aircraft_id)}" color="${colour}" ` +
      `opacity="${state === "idle" ? 0.55 : 1}">${aircraftGlyph(a.aircraft_category, x, y)}` +
      `<title>${escapeHtml(a.aircraft_id)} &middot; ${escapeHtml(a.aircraft_category)} &middot; ` +
      `${round(a.nominal_payload_gallons || 0)} gal &middot; ${state}` +
      `${a.assigned_incident_id ? ` &middot; committed to ${escapeHtml(a.assigned_incident_id)}` : ""}` +
      `</title></g>`
    );
  }

  /* --- supervisor marks ----------------------------------------------------------- */
  for (const s of scenario.supervision_resources || []) {
    const p = supPos[s.supervision_resource_id];
    if (!p) continue;
    svg.push(
      `<path d="M ${(p.x).toFixed(1)} ${(p.y - 9).toFixed(1)} l 4 4 l -4 4 l -4 -4 Z" ` +
      `fill="#9085e9" opacity="0.9"><title>${escapeHtml(s.supervision_resource_id)} ` +
      `&middot; ${escapeHtml(s.supervision_role)}</title></path>`
    );
  }

  /* --- incidents, last and largest ------------------------------------------------ */
  const caps = incidents.map((i) => i.cap || 0).filter(Boolean);
  const maxCap = caps.length ? Math.max(...caps) : 1;
  for (const i of incidents) {
    const p = byId[i.id];
    const here = plan.assignments.filter((a) => a.incident_id === i.id);
    // sqrt so AREA is proportional to demand, which is how a circle is actually read.
    // Radius carries DEMAND, not priority: priority is an ordering, and mapping a rank to
    // an area would invent a magnitude the data does not have. Priority rides on the ring.
    const r = 8 + 15 * Math.sqrt((i.cap || 0) / maxCap);
    const urgent = i.priority <= 2;
    // A soft halo beneath the disc. A fire on a dark field should look like a source of
    // something; a flat 0.22-opacity circle looked like a selection marquee.
    svg.push(
      `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${(r * 2.1).toFixed(1)}" ` +
      `fill="#e8663a" fill-opacity="${here.length ? 0.1 : 0.05}" ` +
      `filter="url(#g-fire)" aria-hidden="true"/>`
    );
    svg.push(
      `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r.toFixed(1)}" ` +
      `fill="url(#fire-fill)" fill-opacity="${here.length ? 1 : 0.55}" ` +
      `stroke="${urgent ? "#ff7a4d" : "#a8572f"}" stroke-width="${urgent ? 2 : 1.1}">` +
      `<title>${escapeHtml(i.name)} (${escapeHtml(i.id)}) &middot; priority ${i.priority} &middot; ` +
      `${i.cap ? round(i.cap) + " gal capacity" : "no stated cap"} &middot; ` +
      `${i.wind === null ? "wind NOT REPORTED" : round(i.wind) + " kt"}` +
      `${i.night ? " &middot; night ops authorised" : ""} &middot; ` +
      `${here.length} aircraft, ${round(filled[i.id] || 0)} gal</title></circle>`
    );

    // How much of the cap this plan actually fills, as an arc on the rim. A number in the
    // table says the same thing; on the map it is the difference between a fire that is
    // covered and one that merely has aircraft pointed at it.
    const share = i.cap ? Math.min(1, (filled[i.id] || 0) / i.cap) : 0;
    if (share > 0) {
      const a0 = -Math.PI / 2;
      const a1 = a0 + share * Math.PI * 2;
      const large = share > 0.5 ? 1 : 0;
      const x0 = p.x + r * Math.cos(a0), y0 = p.y + r * Math.sin(a0);
      const x1 = p.x + r * Math.cos(a1), y1 = p.y + r * Math.sin(a1);
      svg.push(
        `<g filter="url(#g-opt)">` +
        (share >= 0.999
          ? `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r.toFixed(1)}" ` +
            `fill="none" stroke="#2bb892" stroke-width="2.8"/>`
          : `<path d="M ${x0.toFixed(1)} ${y0.toFixed(1)} A ${r.toFixed(1)} ${r.toFixed(1)} 0 ` +
            `${large} 1 ${x1.toFixed(1)} ${y1.toFixed(1)}" fill="none" stroke="#2bb892" ` +
            `stroke-width="2.8" stroke-linecap="round"/>`) +
        `</g>`
      );
    }

    // Wind above the single-engine limit is the most common reason an aircraft cannot go,
    // and an unreported figure is the thing the model is loudest about. Both belong here.
    const flag = i.wind === null ? "no wind" : i.wind >= 25 ? `${Math.round(i.wind)} kt` : null;
    if (flag) {
      svg.push(
        `<text class="map-flag" x="${p.x.toFixed(1)}" y="${(p.y + r + 13).toFixed(1)}" ` +
        `text-anchor="middle">${flag}</text>`
      );
    }
    if (here.length) {
      svg.push(
        `<text class="map-count" x="${p.x.toFixed(1)}" y="${(p.y + 4).toFixed(1)}" ` +
        `text-anchor="middle">${here.length}</text>`
      );
    }
    svg.push(
      `<text class="map-label" x="${p.x.toFixed(1)}" y="${(p.y - r - 6).toFixed(1)}" ` +
      `text-anchor="middle">${escapeHtml(i.id.replace("SYN-", ""))}</text>`
    );
  }

  /* --- scale bar and north arrow -------------------------------------------------- */
  // An honest scale is only possible because both axes share one projection scale.
  const targets = [10, 20, 25, 50, 100, 200];
  const nm = targets.find((n) => n * to.pxPerNm > 70) || targets[targets.length - 1];
  const barPx = nm * to.pxPerNm;
  const bx = W - barPx - 18, by = H - 20;
  svg.push(
    `<g opacity="0.85">` +
    `<line x1="${bx.toFixed(1)}" y1="${by}" x2="${(bx + barPx).toFixed(1)}" y2="${by}" ` +
    `stroke="#aab7c7" stroke-width="2"/>` +
    `<line x1="${bx.toFixed(1)}" y1="${by - 4}" x2="${bx.toFixed(1)}" y2="${by + 4}" stroke="#aab7c7" stroke-width="2"/>` +
    `<line x1="${(bx + barPx).toFixed(1)}" y1="${by - 4}" x2="${(bx + barPx).toFixed(1)}" y2="${by + 4}" ` +
    `stroke="#aab7c7" stroke-width="2"/>` +
    `<text class="grat" x="${(bx + barPx / 2).toFixed(1)}" y="${by - 7}" text-anchor="middle">${nm} nm</text></g>`
  );
  svg.push(
    `<g opacity="0.75" transform="translate(${W - 26}, 30)">` +
    `<path d="M 0 -12 L 4.5 6 L 0 2.5 L -4.5 6 Z" fill="#aab7c7"/>` +
    `<text class="grat" x="0" y="18" text-anchor="middle">N</text></g>`
  );

  /* --- inset locator -------------------------------------------------------------- */
  // The main view is fitted to the scenario, which means it shows a FRAGMENT of
  // California -- measured at 722x839 against a 780x660 viewport on seed 100. A fragment
  // of a coastline is not recognisable, so the outline was decoration rather than
  // orientation. This draws the whole state small, with a box marking what the main view
  // is showing: the standard cartographic answer, and the cheapest one, since it reuses
  // the same ring at a different scale.
  if (typeof BASEMAP !== "undefined" && BASEMAP.rings.length) {
    const IW = 86, IH = 112, IX = 12, IY = H - IH - 12;
    const pts = BASEMAP.rings[0];
    const lons = pts.map((q) => q[0]), lats = pts.map((q) => q[1]);
    const [lo0, lo1] = [Math.min(...lons), Math.max(...lons)];
    const [la0, la1] = [Math.min(...lats), Math.max(...lats)];
    const k = Math.cos(((la0 + la1) / 2 * Math.PI) / 180);
    const s = Math.min((IW - 10) / ((lo1 - lo0) * k), (IH - 10) / (la1 - la0));
    const ox = IX + (IW - (lo1 - lo0) * k * s) / 2;
    const oy = IY + (IH - (la1 - la0) * s) / 2;
    const at = (lon, lat) => [ox + (lon - lo0) * k * s, oy + (la1 - lat) * s];

    const d = pts.map(([lon, lat], i) => {
      const [x, y] = at(lon, lat);
      return `${i ? "L" : "M"} ${x.toFixed(1)} ${y.toFixed(1)}`;
    }).join(" ");

    const [vx0, vy0] = at(b.minLon, b.maxLat);
    const [vx1, vy1] = at(b.maxLon, b.minLat);

    svg.push(
      `<g opacity="0.92" aria-hidden="true">` +
      `<rect x="${IX - 4}" y="${IY - 4}" width="${IW + 8}" height="${IH + 8}" rx="4" ` +
      `fill="#0b0e13" fill-opacity="0.85" stroke="#2a3340" stroke-width="1"/>` +
      `<path d="${d} Z" fill="#161c25" stroke="#3a4859" stroke-width="1"/>` +
      `<rect x="${vx0.toFixed(1)}" y="${vy0.toFixed(1)}" ` +
      `width="${Math.max(3, vx1 - vx0).toFixed(1)}" height="${Math.max(3, vy1 - vy0).toFixed(1)}" ` +
      `fill="#e8663a" fill-opacity="0.22" stroke="#e8663a" stroke-width="1.3"/>` +
      `<text class="grat" x="${IX + IW / 2}" y="${IY + IH + 9}" text-anchor="middle">this view</text>` +
      `</g>`
    );
  }

  /* --- frame ---------------------------------------------------------------------- */
  // Corner ticks. They do no work beyond saying this rectangle is an instrument and its
  // edges are deliberate, which on a near-black field is worth four paths.
  const K = 18, M = 9;
  svg.push(
    `<g class="frame" fill="none" stroke="#33415480" stroke-width="1.5" aria-hidden="true">` +
    `<path d="M ${M} ${M + K} L ${M} ${M} L ${M + K} ${M}"/>` +
    `<path d="M ${W - M - K} ${M} L ${W - M} ${M} L ${W - M} ${M + K}"/>` +
    `<path d="M ${W - M} ${H - M - K} L ${W - M} ${H - M} L ${W - M - K} ${H - M}"/>` +
    `<path d="M ${M + K} ${H - M} L ${M} ${H - M} L ${M} ${H - M - K}"/>` +
    `</g>`
  );

  svg.push("</svg>");
  $("map").innerHTML = svg.join("");

  // Hovering an aircraft dims every route that is not its own, so a single tail can be
  // followed through a board with nine of them.
  const root = $("map");
  root.querySelectorAll(".ac").forEach((g) => {
    const id = g.getAttribute("data-ac");
    g.addEventListener("mouseenter", () => {
      root.querySelectorAll(".assignment-line, .flow").forEach((l) => {
        l.style.opacity = l.getAttribute("data-ac") === id ? "1" : "0.06";
      });
    });
    g.addEventListener("mouseleave", () => {
      root.querySelectorAll(".assignment-line, .flow").forEach((l) => { l.style.opacity = ""; });
    });
  });
}

/* ------------------------------------------------------------------ panels */

//: Plain words for the approval state. The code stays available as the tooltip.
const APPROVAL_LABEL = { PENDING_HUMAN_APPROVAL: "Awaiting human approval" };

/* Demand met: gallons delivered to each fire, CAPPED at what that fire can use, over the
 * sum of the caps.
 *
 * NOT RAW GALLONS, and the difference is the headline's whole point. On board 100 the
 * optimizer flies 7% fewer gallons than standard practice and meets 70% of usable demand
 * against standard practice's 54%: it stops pouring retardant on fires that are already
 * at capacity. A raw-gallons headline would have read -7% on the first board a visitor
 * sees, and been wrong about which plan is better.
 *
 * Returns null when any fire's cap is not in gallons -- the plans are then not
 * comparable on this measure, and the tile says so rather than inventing a number.
 */
function demandMet(plan, scenario) {
  let met = 0;
  let cap = 0;
  for (const incident of scenario.incidents) {
    const c = incident.explicit_scenario_cap;
    if (!c || c.unit !== "GALLONS") return null;
    const delivered = plan.assignments
      .filter((a) => a.incident_id === incident.incident_id)
      .reduce((sum, a) => sum + a.deliverable_gallons, 0);
    met += Math.min(delivered, c.value);
    cap += c.value;
  }
  return cap ? { met, cap, share: met / cap } : null;
}

function tile(label, value, sub, cls = "", id = "") {
  return (
    `<div class="metric ${cls}"${id ? ` id="${id}"` : ""}>` +
    `<span class="label">${escapeHtml(label)}</span>` +
    `<span class="value">${value}</span>` +
    `<span class="sub">${sub}</span></div>`
  );
}

/* The headline answers what a first-time reader asks, in order: is the solver's plan
 * better than standard practice, does an expert agree with it, can it explain itself,
 * and does it break any rules. Every value is computed here from the API's data and
 * escaped; the only markup is this file's own.
 */
function renderSummary(data, scenario) {
  const plan = data.result.optimized_plan;
  const base = data.result.baseline_plan;
  const pct = (x) => `${Math.round(x * 100)}<span class="unit">%</span>`;

  const mine = scenario ? demandMet(plan, scenario) : null;
  const theirs = scenario ? demandMet(base, scenario) : null;
  const demandTile = mine && theirs
    ? tile(
        "Demand met",
        pct(mine.share),
        `vs ${Math.round(theirs.share * 100)}% standard practice`,
        mine.met > theirs.met ? "ok" : mine.met < theirs.met ? "warn" : "",
        "kpi-demand",
      )
    : tile("Demand met", "&mdash;", "fires' caps are not all in gallons", "", "kpi-demand");

  const deviations = data.result.deviations;
  const explained = deviations.filter((d) => d.reason !== "UNEXPLAINED").length;
  const violations = data.result.optimized_validation.violations.length;
  const baseViolations = data.result.baseline_validation.violations.length;

  $("plan-summary").innerHTML =
    `<div class="summary">` +
    demandTile +
    // Filled in by renderReplay, which owns the recorded judgments.
    tile("Expert agreement", "&mdash;", "loading the recorded judgments", "", "kpi-expert") +
    tile(
      "Deviations explained",
      deviations.length ? `${explained}<span class="unit">/${deviations.length}</span>` : "0",
      deviations.length ? "every departure from standard practice" : "the plans are identical",
    ) +
    tile(
      "Rule violations",
      String(violations),
      `standard practice: ${baseViolations}`,
      violations === 0 ? "ok" : "bad",
    ) +
    tile(
      "Aircraft assigned",
      String(plan.assignments.length),
      `standard practice: ${base.assignments.length}`,
    ) +
    `</div>`;
}

function renderAssignments(data) {
  const rows = data.result.optimized_plan.assignments;
  // The cap each assignment is contributing toward, so the bar has a denominator that
  // means something rather than scaling to the largest row on screen.
  const capFor = {};
  for (const u of data.result.optimized_plan.unmet_demand) {
    capFor[u.incident_id] = u.demand_cap_value;
  }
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
      `<td>${bar(a.deliverable_gallons, capFor[a.incident_id])}</td>` +
      `<td class="mono">${escapeHtml(a.refill_site_id ?? "-")}</td></tr>`
    ).join("") + "</tbody></table></div>";
}

//: Every DeviationReason in plain words. The code stays on the element as data-reason and
//: in the tooltip. tests/test_api.py asserts this covers the enum exactly, so a new reason
//: cannot quietly render as a bare code.
const REASON_LABEL = {
  HIGHER_VALUE_AT_RISK_ELSEWHERE: "Higher value at risk elsewhere",
  SUPERVISION_UNAVAILABLE: "Supervision unavailable",
  RELOAD_INCOMPATIBLE: "No compatible reload base",
  NO_DIVERT_PROTECTED: "Protected by a No Divert",
  DUTY_OR_DAYLIGHT_LIMIT: "Duty or daylight limit",
  DEMAND_CAP_REACHED: "Fire already at capacity",
  ORDER_TYPE_MATCH: "Better match for the order",
  REDEPLOYED_ACROSS_INCIDENTS: "Moved to another fire",
  DISPATCHER_CONSTRAINT: "Dispatcher's instruction",
  UNEXPLAINED: "No single cause found",
};

function renderDeviations(data) {
  const rows = data.result.deviations;
  if (!rows.length) {
    $("deviations").innerHTML = empty("The optimized plan matches standard practice exactly.");
    return;
  }
  const tails = (ids) =>
    ids.length
      ? ids.map((id) => `<span class="tail">${escapeHtml(id)}</span>`).join("")
      : `<span class="tail none">none</span>`;

  $("deviations").innerHTML = rows.map((d, n) =>
    `<article class="dev">` +
    `<div class="dev-head">` +
    `<span class="rank">${n + 1}</span>` +
    `<span class="dev-where mono">${escapeHtml(d.incident_id)}</span>` +
    `<span class="dev-why" data-reason="${escapeHtml(d.reason)}" title="${escapeHtml(d.reason)}">` +
    `${escapeHtml(REASON_LABEL[d.reason] || d.reason)}</span>` +
    // The delta is set in ordinary ink with an explicit sign, NOT in a status colour.
    // Fewer gallons at one incident is not a fault -- it is usually the reallocation
    // working -- and tinting it red would state a verdict the number does not carry.
    (d.delta_gallons
      ? `<span class="dev-delta">${d.delta_gallons > 0 ? "+" : ""}${round(d.delta_gallons)}` +
        `<span class="u">gal</span></span>`
      : "") +
    `</div>` +
    `<p class="dev-text">${escapeHtml(d.explanation)}</p>` +
    `<div class="swap">` +
    `<span class="side"><span class="side-label">baseline</span>` +
    `${tails(d.baseline_aircraft_ids)}</span>` +
    `<span class="arrow" aria-hidden="true">&rarr;</span>` +
    `<span class="side opt"><span class="side-label">optimized</span>` +
    `${tails(d.optimized_aircraft_ids)}</span>` +
    `</div></article>`
  ).join("");
}

function renderActions(data) {
  const parts = [];
  const items = data.result.optimized_plan.action_items;
  const unmet = data.result.optimized_plan.unmet_demand;
  const rejections = data.parse ? data.parse.rejections : [];
  const unparsed = data.parse ? data.parse.unparsed : [];

  if (rejections.length || unparsed.length) {
    parts.push(`<h4 class="hint">Not understood</h4>`);
    parts.push(rejections.map((r) =>
      `<div class="citation bad">` +
      `<div class="src">${escapeHtml(r.reason)}</div>` +
      `<div class="text">${escapeHtml(r.detail)}</div></div>`).join(""));
    parts.push(unparsed.map((u) =>
      `<div class="citation warn">` +
      `<div class="src">UNPARSED</div><div class="text">${escapeHtml(u)}</div></div>`).join(""));
  }

  if (items.length) {
    parts.push(`<h4 class="hint">Order (never blocks the plan)</h4>`);
    parts.push(items.map((a) =>
      `<div class="citation"><div class="src">${cite(a.citation)}</div>` +
      `<div class="text">${escapeHtml(a.text)}</div></div>`).join(""));
  }

  const short = unmet.filter((u) => u.shortfall_value > 0);
  if (short.length) {
    parts.push(`<h4 class="hint">Unmet demand <span class="hint">triage, not a violation</span></h4>`);
    parts.push(`<div class="table-scroll"><table><thead><tr><th>Incident</th><th class="num">Filled</th>` +
      `<th class="num">Cap</th><th class="num">Short</th></tr></thead><tbody>` +
      short.map((u) =>
        `<tr><td class="mono">${escapeHtml(u.incident_id)}</td>` +
        `<td>${bar(u.filled_value, u.demand_cap_value)}</td>` +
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
    `<div class="citation warn">` +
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

/* -------------------------------------------------------------- decision window */

//: Minutes between two ISO timestamps.
function minutesBetween(a, b) {
  return (new Date(b).getTime() - new Date(a).getTime()) / 60000;
}

function clockLabel(iso) {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/* The schedule the plan implies, against the clock it has to fit inside.
 *
 * WHAT IS MEASURED AND WHAT IS DRAWN. The departure and the arrival are the model's own
 * estimates. The sortie blocks are NOT individually scheduled by the solver -- it counts
 * how many cycles fit in the window -- so they are drawn as that count laid end to end at
 * the modelled cycle time, starting from the arrival. The panel heading says so. Drawing
 * them as though each had a planned start would be inventing a schedule the model never
 * produced.
 */
function renderTimeline(scenario, result) {
  const rows = result.optimized_plan.assignments;
  if (!rows.length || !scenario) {
    $("timeline").innerHTML = empty("No assignments to schedule.");
    return;
  }

  const start = scenario.decision_time;
  // The cutoff is per base; the latest one bounds the picture. Falling back to the
  // evaluation window keeps the axis honest when no light times were supplied.
  const cutoffs = (scenario.official_light_times || []).map((l) => l.cutoff).filter(Boolean);
  const windowEnd = new Date(
    new Date(start).getTime() + (scenario.evaluation_window_minutes || 240) * 60000
  ).toISOString();
  const axisEnd = cutoffs.length
    ? cutoffs.reduce((a, b) => (new Date(b) > new Date(a) ? b : a))
    : windowEnd;

  const span = Math.max(60, minutesBetween(start, axisEnd));
  const LABEL = 86, PAD_R = 14, ROW = 22, TOP = 26;
  // THE VIEWBOX IS THE RENDERED WIDTH, not a fixed 1000 units. A fixed viewBox scales
  // everything inside it to fit the container, which is fine for a schematic made of
  // shapes and ruinous for one made of labels: at a 375px phone width a 1000-unit box
  // renders 10px type at about 3px. Drawing at the container's own width keeps every
  // font size the size it says it is, and below MIN the panel scrolls instead -- the
  // same answer the wide tables already use.
  const MIN = 560;
  const W = Math.max(MIN, Math.round($("timeline").clientWidth) || MIN);
  const H = TOP + rows.length * ROW + 26;
  const plotW = W - LABEL - PAD_R;
  const at = (iso) => LABEL + (minutesBetween(start, iso) / span) * plotW;

  const svg = [
    `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" ` +
    `aria-label="Transit and sorties for each assigned aircraft against the decision ` +
    `window and the cutoff">`,
  ];

  // Hourly gridlines, labelled on the hour.
  const first = new Date(start);
  first.setMinutes(0, 0, 0);
  for (let tick = first.getTime(); tick <= new Date(axisEnd).getTime(); tick += 3600000) {
    const iso = new Date(tick).toISOString();
    if (minutesBetween(start, iso) < 0) continue;
    const x = at(iso).toFixed(1);
    svg.push(`<line class="grid-line" x1="${x}" y1="${TOP - 8}" x2="${x}" y2="${H - 22}"/>`);
    svg.push(`<text class="grat" x="${x}" y="${TOP - 12}" text-anchor="middle">${clockLabel(iso)}</text>`);
  }

  // The window end and the cutoff are different facts and are drawn differently: one is
  // how far ahead the model scored, the other is when flying stops.
  if (minutesBetween(start, windowEnd) < span) {
    const x = at(windowEnd).toFixed(1);
    svg.push(
      `<line x1="${x}" y1="${TOP - 8}" x2="${x}" y2="${H - 22}" stroke="#2bb892" ` +
      `stroke-width="1.3" stroke-dasharray="3 3" opacity="0.75"/>` +
      `<text class="grat" x="${x}" y="${H - 8}" text-anchor="middle" fill="#2bb892">window</text>`
    );
  }
  const cutX = at(axisEnd).toFixed(1);
  svg.push(
    `<line x1="${cutX}" y1="${TOP - 8}" x2="${cutX}" y2="${H - 22}" stroke="#fab219" stroke-width="1.5"/>` +
    `<text class="grat" x="${cutX}" y="${H - 8}" text-anchor="end" fill="#fab219">cutoff</text>`
  );

  rows.forEach((a, i) => {
    const y = TOP + i * ROW;
    const depart = a.estimated_departure_at;
    const arrive = a.estimated_arrival_at;
    svg.push(
      `<text class="tl-tail" x="0" y="${y + 11}">${escapeHtml(a.aircraft_id.replace("SYN-", ""))}</text>`
    );

    // Transit: recessive, because it is cost rather than work.
    svg.push(
      `<rect x="${at(depart).toFixed(1)}" y="${y + 4}" ` +
      `width="${Math.max(1, at(arrive) - at(depart)).toFixed(1)}" height="9" rx="2" ` +
      `fill="#3b4858"><title>${escapeHtml(a.aircraft_id)} transit ${clockLabel(depart)}` +
      `&ndash;${clockLabel(arrive)}, ${round(a.distance_nm)} nm</title></rect>`
    );

    const cycle = a.cycle_time_minutes || 0;
    for (let s = 0; s < a.sorties_in_window; s += 1) {
      const from = new Date(new Date(arrive).getTime() + s * cycle * 60000).toISOString();
      const to = new Date(new Date(arrive).getTime() + (s + 1) * cycle * 60000).toISOString();
      const x0 = at(from), x1 = Math.min(at(to), LABEL + plotW);
      if (x0 >= LABEL + plotW) break;
      svg.push(
        `<rect class="tl-sortie" x="${x0.toFixed(1)}" y="${y + 2}" ` +
        `width="${Math.max(2, x1 - x0 - 1.5).toFixed(1)}" height="13" rx="2">` +
        `<title>${escapeHtml(a.aircraft_id)} sortie ${s + 1} of ${a.sorties_in_window}, ` +
        `cycle ${round(cycle)} min, reload ${escapeHtml(a.refill_site_id || "n/a")}</title></rect>`
      );
    }
  });

  svg.push("</svg>");
  $("timeline").innerHTML = `<div class="table-scroll">${svg.join("")}</div>`;
}

/* ---------------------------------------------------------------- expert replay */

//: Outcome -> the tag class that carries it. DISAGREED is deliberately not styled as an
//: error: a disagreement is a finding about the model, not a fault in the page, and
//: colouring it like a failure would push a reader toward discounting it.
const OUTCOME_TAG = {
  AGREED: "ok",
  DISAGREED: "warn",
  UNSCOREABLE: "bad",
  SCOPE_AMBIGUOUS: "muted",
};

function renderReplay(data, messageApplied) {
  const root = $("replay");
  const judgments = data.cases.flatMap((c) => c.judgments);
  const own = judgments.filter((j) => j.counts_toward_headline);
  const decided = own.filter((j) => j.outcome === "AGREED" || j.outcome === "DISAGREED");
  const agreed = decided.filter((j) => j.outcome === "AGREED").length;

  // The headline tile belongs to this panel's data, so this panel fills it.
  const kpi = document.getElementById("kpi-expert");
  if (kpi) {
    const value = kpi.querySelector(".value");
    const sub = kpi.querySelector(".sub");
    if (!data.cases.length) {
      value.innerHTML = "&mdash;";
      sub.textContent = "no recorded judgments for this board";
    } else if (!decided.length) {
      value.innerHTML = "&mdash;";
      sub.textContent = "only assisted judgments on this board";
    } else {
      value.innerHTML = `${agreed}<span class="unit">/${decided.length}</span>`;
      sub.textContent = "of the author's own blind calls" + (messageApplied ? ", unmodified board" : "");
    }
  }

  if (!data.cases.length) {
    const others = data.judged_seeds.join(", ");
    root.innerHTML = empty(
      `No human judgment has been recorded for this board.` +
      (others ? ` Boards with judgments: ${escapeHtml(others)}.` : "")
    );
    return;
  }

  const parts = [];
  parts.push(
    `<p class="replay-lede">${escapeHtml(data.headline_note)}</p>`
  );

  // The judgments were recorded against the unmodified board. Saying so is not a detail:
  // scoring them against a board a dispatcher instruction has changed would report the
  // instruction's effect as expert disagreement.
  if (messageApplied) {
    parts.push(
      `<div class="citation warn"><div class="src">SCORED AGAINST THE UNMODIFIED BOARD</div>` +
      `<div class="text">These judgments were recorded for board ${data.seed} with no dispatcher
       instruction applied, so they are scored against that board rather than the one above.</div></div>`
    );
  }

  /* FEATURED: the expert's own calls, side by side with what the solver did. These are the
   * only judgments that feed the headline, and they used to look exactly like the eleven
   * assistant-drafted ones beneath them -- the strongest evidence on the page, given no
   * more weight than a footnote.
   */
  if (own.length) {
    parts.push(`<div class="featured">` + own.map((j) =>
      `<article class="judgment featured-card o-${escapeHtml(j.outcome.toLowerCase())}">` +
      `<div class="j-head"><span class="tag ${OUTCOME_TAG[j.outcome] || "muted"}">` +
      `${escapeHtml(j.outcome)}</span><span class="chip counts">the author's own call</span></div>` +
      `<p class="j-subject">${escapeHtml(j.subject)}</p>` +
      `<div class="versus">` +
      `<div><span class="j-label">Expert said</span><p>${escapeHtml(j.sme_quote || j.rationale)}</p></div>` +
      `<div><span class="j-label">Solver did</span><p>${escapeHtml(j.observed)}</p></div>` +
      `</div></article>`
    ).join("") + `</div>`);
  }

  /* EVERYTHING ELSE, folded. Shown in the expert's own words where they exist; the
   * encoding note -- written for whoever audits the eval, not for a first-time reader --
   * sits one level further down. Open by default when there is nothing featured above it,
   * so a board with only engineer-derived judgments does not render as an empty panel.
   */
  const rest = judgments.filter((j) => !j.counts_toward_headline);
  if (rest.length) {
    const restAgreed = rest.filter((j) => j.outcome === "AGREED").length;
    parts.push(
      `<details class="more"${own.length ? "" : " open"}><summary>` +
      `${rest.length} more judgment${rest.length === 1 ? "" : "s"} ` +
      `<span class="hint">drafted with assistance or derived by the engineer &middot; ` +
      `${restAgreed} of ${rest.length} agree &middot; excluded from the headline</span></summary>` +
      rest.map((j) => {
        const words = j.sme_quote || j.rationale;
        const note = j.sme_quote && j.rationale !== j.sme_quote
          ? `<details class="note"><summary>encoding note</summary><p>${escapeHtml(j.rationale)}</p></details>`
          : "";
        return (
          `<article class="judgment compact o-${escapeHtml(j.outcome.toLowerCase())}">` +
          `<div class="j-head"><span class="tag ${OUTCOME_TAG[j.outcome] || "muted"}">` +
          `${escapeHtml(j.outcome)}</span><span class="j-subject">${escapeHtml(j.subject)}</span></div>` +
          `<p class="j-said">${escapeHtml(words)}</p>` +
          `<p class="j-did"><span class="j-label">Solver</span>${escapeHtml(j.observed)}</p>` +
          `<div class="j-prov"><span class="chip">${escapeHtml(j.author.replace(/_/g, " ").toLowerCase())}</span>` +
          `<span class="chip">${escapeHtml(j.drafting_method.toLowerCase().replace(/_/g, " "))}</span>` +
          (j.sme_quote_relayed ? `<span class="chip">quote relayed, not composed</span>` : "") +
          `</div>${note}</article>`
        );
      }).join("") +
      `</details>`
    );
  }

  // What the expert was looking at. The case id stays in the markup for tooling and tests,
  // out of the reader's way.
  for (const c of data.cases) {
    parts.push(
      `<details class="situation-box" data-case-id="${escapeHtml(c.case_id)}">` +
      `<summary>What the expert was looking at</summary>` +
      `<p class="situation">${escapeHtml(c.situation)}</p></details>`
    );
  }

  root.innerHTML = parts.join("");
}

/* ------------------------------------------------------------------ actions */

/* The scenario and the replay for a board never change while the page is open: both are
 * pure functions of (seed, real bases) on a deployed build. Fetching them again on every
 * plan tripled the requests a visitor spends against the per-client rate limit -- three
 * try-it clicks cost nine -- and in CI it pushed the browser suite, which runs as a
 * single client, past 60/min: a 429 on the page's own plan request. The plan itself is
 * never cached; it depends on the instruction. A failed fetch is dropped, so it retries.
 */
const getOnceCache = new Map();
async function getOnce(path) {
  if (!getOnceCache.has(path)) getOnceCache.set(path, api(path));
  try {
    return await getOnceCache.get(path);
  } catch (error) {
    getOnceCache.delete(path);
    throw error;
  }
}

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

    lastScenario = await getOnce(`/api/scenario/${seed}?use_real_bases=${body.use_real_bases}`);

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
      // The approval state rides on the status line in plain words, with the API's own
      // code and note in the tooltip. It used to be a separate line under the headline,
      // printing PENDING_HUMAN_APPROVAL verbatim to a reader who had no reason to know it.
      const approval = data.approval || {};
      $("status").innerHTML =
        `<span class="tag ok">${escapeHtml(plan.solver_status)}</span> ` +
        // Counts of assignments and deviations live in the tiles directly below; here, only
        // what the tiles do not say -- the solver's verdict and how long it took.
        `<span class="status-text">solved in ${data.solve_ms} ms</span>` +
        `<span class="tag muted approval" title="${escapeHtml(`${approval.status}: ${approval.note}`)}">` +
        `${escapeHtml(APPROVAL_LABEL[approval.status] || approval.status || "")}</span>`;
    }

    renderSummary(data, lastScenario);
    renderAssignments(data);
    renderDeviations(data);
    renderActions(data);
    renderHeld(data);
    renderRules(data);
    renderProvenance(data);
    lastResult = data.result;
    renderMap(lastScenario, lastResult, mapView);
    renderTimeline(lastScenario, lastResult);

    // Fetched separately and allowed to fail on its own. The replay is commentary on the
    // plan, not part of it, and a plan a reader can see should not disappear because the
    // judgment set behind it could not be loaded.
    try {
      const replay = await getOnce(
        `/api/replay/${seed}?use_real_bases=${body.use_real_bases}`
      );
      renderReplay(replay, Boolean(message));
    } catch (error) {
      $("replay").innerHTML = empty(`Could not load the recorded judgments: ${escapeHtml(error.message)}`);
    }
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
      ? `<div class="citation warn">` +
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
  // SEED 100, NOT 13. The page used to open on seed 13, which produces two assignments,
  // zero deviations, an empty deviations panel and a nearly empty map -- a first
  // impression of a tool that does nothing. Seed 100 is the board an SME judged blind:
  // nine assignments, four explained deviations, a held aircraft, an action item and a
  // populated schematic. Same code, same solver; the difference is entirely which board
  // a visitor lands on.
  const opening = BOARDS.find((b) => b.seed === 100) || BOARDS[0];
  select.value = String(opening.seed);
  $("seed").value = String(opening.seed);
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
// The schematic's view toggle. It redraws from the result already in hand rather than
// re-solving: the two plans both came back from the same request, so asking the solver
// again to look at the other one would be a round trip for data already on the page.
document.querySelectorAll(".seg button").forEach((button) => {
  button.addEventListener("click", () => {
    mapView = button.dataset.view;
    document.querySelectorAll(".seg button").forEach((other) => {
      const on = other === button;
      other.classList.toggle("on", on);
      other.setAttribute("aria-pressed", String(on));
    });
    if (lastScenario && lastResult) renderMap(lastScenario, lastResult, mapView);
  });
});

// The try-it chips. Each fills in the board and the instruction and runs the plan exactly
// as typing them would -- no shortcut path, so what a visitor sees from a chip is what the
// tool really does with that instruction.
document.querySelectorAll(".try-chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    const board = chip.dataset.board;
    if (board) {
      $("board").value = board;
      $("seed").value = board;
    }
    $("message").value = chip.dataset.message || "";
    document.querySelectorAll(".try-chip").forEach((other) => {
      other.classList.toggle("on", other === chip && !other.classList.contains("quiet"));
    });
    runPlan();
  });
});

$("plan-btn").addEventListener("click", runPlan);
$("sop-btn").addEventListener("click", runSopSearch);
$("message").addEventListener("keydown", (e) => { if (e.key === "Enter") runPlan(); });
$("sop-q").addEventListener("keydown", (e) => { if (e.key === "Enter") runSopSearch(); });
$("seed").addEventListener("keydown", (e) => { if (e.key === "Enter") runPlan(); });

runPlan();
