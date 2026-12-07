/* Planning what-if. The simulation half is a line-for-line copy of em.plan.sim: one Mulberry32
   stream shared by all trials in order, per week the done index then the add index, integer
   nearest-rank percentiles. Change both together; tests/test_plan_whatif_js.py checks parity. */

function mulberry32(a) {
  return function () {
    a |= 0; a = a + 0x6D2B79F5 | 0;
    var t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}

function randint(r, n) { return Math.floor(r() * n); }

function simWeek(r, done, adds, ratios, w, growth) {
  var ratio = w < ratios.length ? ratios[w] : 1.0;
  var d = done[randint(r, done.length)] * ratio;
  var a = adds[randint(r, adds.length)] * growth;
  return [d, a];
}

function simulateScope(remaining, done, add, ratios, trials, seed, horizon, growth) {
  if (!done.length) throw new Error("done_samples must not be empty");
  if (growth === undefined) growth = 1.0;
  var adds = add.length ? add : [0.0];
  var r = mulberry32(seed), finishes = [], addedTotal = 0.0;
  for (var t = 0; t < trials; t++) {
    if (remaining <= 0) { finishes.push(0); continue; }
    var rem = remaining, finish = null;
    for (var w = 0; w < horizon; w++) {
      var da = simWeek(r, done, adds, ratios, w, growth);
      addedTotal += da[1];
      rem = rem - da[0] + da[1];
      if (rem <= 0) { finish = w + 1; break; }
    }
    finishes.push(finish);
  }
  return { finishWeeks: finishes, addedMean: trials ? addedTotal / trials : 0.0 };
}

function chanceWithin(sim, weeks) {
  var f = sim.finishWeeks;
  if (!f.length) return 0.0;
  var hit = 0;
  for (var i = 0; i < f.length; i++) if (f[i] !== null && f[i] <= weeks) hit++;
  return hit / f.length;
}

function rank(n, pct) { return Math.min(Math.max(Math.floor((pct * n + 99) / 100), 1), n) - 1; }

function finishPercentiles(sim) {
  if (!sim.finishWeeks.length) return [null, null, null];
  var o = sim.finishWeeks.slice().sort(function (x, y) {
    return ((x === null) - (y === null)) || ((x === null ? 0 : x) - (y === null ? 0 : y));
  });
  var n = o.length;
  return [o[rank(n, 50)], o[rank(n, 85)], o[rank(n, 95)]];
}

function simulateByDate(initial, done, add, ratios, weeks, trials, seed, growth) {
  if (!done.length) throw new Error("done_samples must not be empty");
  if (growth === undefined) growth = 1.0;
  var adds = add.length ? add : [0.0];
  var r = mulberry32(seed), dones = [], growths = [];
  for (var t = 0; t < trials; t++) {
    var doneSum = 0.0, addedSum = 0.0;
    for (var w = 0; w < weeks; w++) {
      var da = simWeek(r, done, adds, ratios, w, growth);
      doneSum += da[0];
      addedSum += da[1];
    }
    dones.push(doneSum);
    growths.push(initial > 0 ? addedSum / initial : 0.0);
  }
  return { done: dones, growth: growths };
}

function cumulative(sizes) {
  var out = [], total = 0.0;
  for (var i = 0; i < sizes.length; i++) { total += sizes[i]; out.push(total); }
  return out;
}

function chanceAt(sim, cum) {
  if (!sim.done.length) return 0.0;
  var hit = 0;
  for (var i = 0; i < sim.done.length; i++) if (sim.done[i] >= cum * (1 + sim.growth[i])) hit++;
  return hit / sim.done.length;
}

function itemChances(sim, sizes) { return cumulative(sizes).map(function (c) { return chanceAt(sim, c); }); }

function cutChance(sim, sizes, n) {
  if (n <= 0) return 1.0;
  return chanceAt(sim, cumulative(sizes)[n - 1]);
}

function amountPercentiles(sim) {
  if (!sim.done.length) return [0.0, 0.0];
  var o = sim.done.slice().sort(function (x, y) { return x - y; });
  return [o[rank(o.length, 15)], o[rank(o.length, 50)]];
}

function band(c, high, low) { return c >= high ? "will" : c >= low ? "coin" : "wont"; }

/* ---- the forecast around the simulation (em.plan.forecasts / em.plan.sprint) ---- */

function dayNum(iso) { var p = iso.split("-"); return Date.UTC(+p[0], +p[1] - 1, +p[2]) / 86400000; }
function weeksUntil(today, d) { return Math.max(0, Math.ceil((dayNum(d) - dayNum(today)) / 7)); }
function addWeeks(iso, w) { return new Date((dayNum(iso) + 7 * w) * 86400000).toISOString().slice(0, 10); }

/* week_ratios: each week's person-days less the days out (spread evenly) over the typical week. */
function ratiosFor(weekDays, typical, n, outDays) {
  var out = [];
  if (n <= 0) return out;
  var extra = outDays / n;
  for (var i = 0; i < n; i++) out.push(typical === 0 ? 1.0 : Math.max(0.0, weekDays[i] - extra) / typical);
  return out;
}

/* final_week_fraction (Ruling Q14): working days in [final week start, target] over those in the
   whole final week; 1.0 when that week has none. Day 0 (1970-01-01) was a Thursday. */
function finalFraction(today, target, holidays) {
  var n = weeksUntil(today, target);
  if (n <= 0) return 1.0;
  var off = {}, start = dayNum(today) + 7 * (n - 1), end = dayNum(target), total = 0, upto = 0;
  (holidays || []).forEach(function (h) { off[dayNum(h)] = true; });
  for (var i = 0; i < 7; i++) {
    var d = start + i, wd = (d + 4) % 7;
    if (wd === 0 || wd === 6 || off[d]) continue;
    total++;
    if (d <= end) upto++;
  }
  return total === 0 ? 1.0 : upto / total;
}

function chanceFor(sim, remaining, today, target) {
  if (remaining <= 0) return 1.0;
  if (!target) return null;
  if (dayNum(target) < dayNum(today)) return 0.0;
  return chanceWithin(sim, weeksUntil(today, target));
}

/* forecast_project with a target override, extra days out and a growth multiplier. A target past
   the weeks the page carries capacity for has no chance: the finish range is shown as without one. */
function projectWhatIf(inp, ctl) {
  var target = ctl.target || null;
  var n = target ? weeksUntil(inp.today, target) : inp.horizon;
  var beyond = !!target && n > inp.week_days.length;
  if (beyond) { target = null; n = inp.horizon; }
  var ratios = ratiosFor(inp.week_days, inp.typical, n, ctl.outDays);
  if (target && n > 0) ratios[n - 1] *= finalFraction(inp.today, target, inp.holidays);
  var scope = simulateScope(inp.remaining, inp.done_samples, inp.add_samples, ratios, inp.trials, inp.seed,
                            inp.horizon, ctl.growth);
  var res = { ratios: ratios, scope: scope, beyondHorizon: beyond,
              chance: beyond ? null : chanceFor(scope, inp.remaining, inp.today, target),
              finish: finishPercentiles(scope), mvpChance: null, byDate: null, items: [] };
  if (inp.mvp && !beyond) {
    var m = simulateScope(inp.mvp.remaining, inp.done_samples, inp.mvp.add_samples, ratios, inp.trials,
                          inp.seed, inp.horizon, ctl.growth);
    res.mvpChance = chanceFor(m, inp.mvp.remaining, inp.today, target);
    res.mvpFinish = finishPercentiles(m);
  }
  if (target) {
    res.byDate = simulateByDate(inp.remaining, inp.done_samples, inp.add_samples, ratios, n, inp.trials,
                                inp.seed, ctl.growth);
    res.items = itemChances(res.byDate, inp.sizes);
    if (inp.mvp && inp.mvp.prefix && !beyond) {  // MVP-only prefix: the MVP's own growth (unified_ranked)
      var mBy = simulateByDate(inp.mvp.remaining, inp.done_samples, inp.mvp.add_samples, ratios, n, inp.trials,
                               inp.seed, ctl.growth);
      var mItems = itemChances(mBy, inp.mvp.sizes);
      for (var k = 0; k < Math.min(inp.mvp.prefix, mItems.length, res.items.length); k++) res.items[k] = mItems[k];
    }
  }
  return res;
}

/* plan_sprint with other extra days out. */
function sprintWhatIf(inp, outDays) {
  if (!inp.done_samples.length) return { low: null, high: null, status: "no_history" }; // Ruling S10
  var ratios = ratiosFor(inp.week_days, inp.typical, inp.weeks, outDays);
  if (inp.final_fraction !== undefined) ratios[inp.weeks - 1] *= inp.final_fraction; // the current sprint's days left
  var sim = simulateByDate(inp.remaining, inp.done_samples, inp.add_samples, ratios, inp.weeks, inp.trials,
                           inp.seed, 1.0);
  var lh = amountPercentiles(sim);
  var status = !inp.sizes.length ? "no_candidates" : inp.remaining > lh[1] ? "over"
    : inp.remaining > lh[0] ? "stretch" : "comfortable";
  return { low: lh[0], high: lh[1], status: status };
}

/* ---- page wiring (browser only) ---- */

var BAND_TEXT = { will: "will make it", coin: "uncertain", wont: "won't make it" };
var FINISH_ALL_BEYOND = "Finish: beyond 2 years in every trial";
var BEYOND_TARGET = "target beyond the forecast horizon";
var SPRINT_TEXT = { comfortable: "comfortable", stretch: "stretch", over: "over-committed",
                    no_candidates: "no candidates yet", no_history: "no history yet" };

function pct(x) {
  if (x === null || x === undefined) return "—";
  var v = x * 100, r = Math.round(v);
  if (Math.abs(v - Math.trunc(v)) === 0.5 && r % 2) r -= 1; // Python rounds halves to even
  return r + "%";
}
/* em.render.round_display: whole items and points, else 3 significant figures, as the headline shows. */
function roundDisplay(x, unit) {
  if (unit === "items" || unit === "points" || Math.abs(x) >= 1000) {
    var r = Math.round(x);
    if (Math.abs(x - Math.trunc(x)) === 0.5 && r % 2) r -= 1;  // Python rounds halves to even
    return String(r);
  }
  return String(+x.toPrecision(3));
}

function histogram(sim, today, target) {
  var counts = {}, max = 0, beyond = 0, hi = 0;
  sim.finishWeeks.forEach(function (w) {
    if (w === null) { beyond++; return; }
    counts[w] = (counts[w] || 0) + 1; if (w > hi) hi = w;
  });
  if (!hi) return '<p class="meta">No trial finishes within 2 years, so there are no finish weeks to draw. ' +
    'Try the Fixed date view to see which items fit, or set scope growth to none.</p>';
  var bins = hi + (beyond ? 1 : 0), W = 320, H = 80, bw = W / bins, bars = "";
  for (var w = 1; w <= bins; w++) {
    var c = w > hi ? beyond : (counts[w] || 0);
    if (c > max) max = c;
  }
  for (w = 1; w <= bins; w++) {
    c = w > hi ? beyond : (counts[w] || 0);
    if (!c) continue;
    var h = c / max * (H - 4);
    bars += '<rect class="' + (w > hi ? "beyond" : "bar") + '" x="' + ((w - 1) * bw).toFixed(1) + '" y="' +
      (H - h).toFixed(1) + '" width="' + Math.max(bw - 1, 0.5).toFixed(1) + '" height="' + h.toFixed(1) + '"/>';
  }
  var mark = "";
  if (target) {
    var tw = weeksUntil(today, target);
    if (tw >= 1 && tw <= hi) mark = '<line class="target" x1="' + (tw * bw).toFixed(1) + '" x2="' +
      (tw * bw).toFixed(1) + '" y1="0" y2="' + H + '"/>';
  }
  var span = addWeeks(today, 1) + " to " + addWeeks(today, hi);
  var label = "Finish week of each trial, " + span + (beyond ? ", last bar beyond 2 years" : "") +
    (mark ? ", line at the target" : "");
  return '<svg class="hist" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + label + '">' + bars +
    mark + "</svg>" + '<span class="axis">' + span +
    (beyond ? " · last bar: beyond 2 years" : "") + (mark ? " · line: target" : "") + "</span>";
}

/* All three finish percentiles past 2 years: say so once. */
function finishAllBeyond(finish) { return finish.every(function (w) { return w === null; }); }
/* The chosen date as yyyy-mm-dd beside the locale-formatted date input. */
function isoEcho(target) { return target ? "ISO " + target : "no date"; }

function setText(box, sel, text) { var e = box.querySelector(sel); if (e) e.textContent = text; }

function outDaysControl(box, onChange) {
  var state = { days: 0 };
  box.querySelectorAll("[data-out]").forEach(function (b) {
    b.addEventListener("click", function () {
      state.days = Math.max(0, state.days + Number(b.getAttribute("data-out")));
      setText(box, "[data-o=out]", String(state.days));
      onChange();
    });
  });
  return state;
}

/* ---- what-if state in the URL: "#wi-0=t:2027-01-11,o:2,g:1.5,v:date,c:4&wi-sprint=o:3" ----
   Only values that differ from the page's own are kept, so the plain URL is the plain page. */

function parseHash(hash) {
  var out = {};
  String(hash || "").replace(/^#/, "").split("&").forEach(function (part) {
    var i = part.indexOf("=");
    if (i <= 0) return;
    var st = {};
    decodeURIComponent(part.slice(i + 1)).split(",").forEach(function (kv) {
      var j = kv.indexOf(":");
      if (j > 0) st[kv.slice(0, j)] = kv.slice(j + 1);
    });
    out[decodeURIComponent(part.slice(0, i))] = st;
  });
  return out;
}

function formatHash(all) {
  return Object.keys(all).sort().filter(function (id) { return Object.keys(all[id]).length; })
    .map(function (id) {
      var st = all[id];
      return encodeURIComponent(id) + "=" + Object.keys(st).sort().map(function (k) { return k + ":" + st[k]; })
        .join(",");
    }).join("&");
}

/* Safe readers for a hand-edited URL: anything malformed is ignored, never thrown. */
function hashDays(v) { return /^\d{1,3}$/.test(String(v)) && Number(v) <= 365 ? Number(v) : null; }
function hashDate(v, max) { return /^\d{4}-\d{2}-\d{2}$/.test(v || "") && (!max || v <= max) ? v : null; }
function hashGrowth(v) {
  if (v === "none") return "none";
  var g = Number(v);
  return v !== undefined && v !== "" && g >= 0 ? g : null;
}

function saveState(id, st) {
  if (typeof location === "undefined" || typeof history === "undefined" || !history.replaceState) return;
  var all = parseHash(location.hash);
  all[id] = st;
  var h = formatHash(all);
  history.replaceState(null, "", h ? "#" + h : location.pathname + location.search);
}

function loadState(id) {
  return typeof location === "undefined" ? {} : (parseHash(location.hash)[id] || {});
}

function setupSprint(box, s) {
  var inp = s.inputs;
  if (!inp || !inp.done_samples) return;
  function render() {
    var r = sprintWhatIf(inp, out.days);
    setText(box, "[data-o=verb]", r.status === "no_candidates" ? "Room for" : "Commit");
    setText(box, "[data-o=range]", r.low === null ? SPRINT_TEXT.no_history : roundDisplay(r.low, s.unit) + " to " + roundDisplay(r.high, s.unit));
    setText(box, "[data-o=status]", SPRINT_TEXT[r.status]);
    box.querySelector(".wi").hidden = out.days === 0;
    saveState(box.id, out.days ? { o: out.days } : {});
  }
  var out = outDaysControl(box, render);
  var reset = box.querySelector("button[data-reset-all]");
  if (reset) reset.addEventListener("click", function () {
    out.days = 0;
    setText(box, "[data-o=out]", "0");
    render();
  });
  var saved = hashDays(loadState(box.id).o);
  if (saved) {
    out.days = saved;
    setText(box, "[data-o=out]", String(saved));
    render();
    box.open = true;
  }
}

function setupProject(box, p) {
  var inp = p.inputs;
  if (!inp || !inp.done_samples) return;
  var q = function (sel) { return box.querySelector(sel); };
  var list = q("ol.ranked"), cutLi = q("li.cut"), cut = q(".cut-handle"), targetIn = q("input[type=date]");
  var growthSel = q("select"), customIn = q("input[type=number]");
  var items = list ? Array.prototype.slice.call(list.querySelectorAll("li.item")) : [];
  var base = { target: p.target || "", mode: cut ? cut.getAttribute("data-mode") : "top",
               n: cut ? Number(cut.getAttribute("aria-valuenow")) : 0 };
  var st = { mode: base.mode, n: base.n, res: null, growth: 1.0 };
  targetIn.max = addWeeks(inp.today, inp.week_days.length);

  var baseView = box.getAttribute("data-view");
  function setView(v) {
    box.setAttribute("data-view", v);
    box.querySelectorAll("input[type=radio]").forEach(function (r) { r.checked = r.value === v; });
  }
  function save() {
    var o = {};
    if (targetIn.value !== base.target) o.t = targetIn.value;
    if (out.days) o.o = out.days;
    if (growthSel.value === "none") o.g = "none";
    if (growthSel.value === "custom") o.g = st.growth;
    if (box.getAttribute("data-view") !== baseView) o.v = box.getAttribute("data-view");
    if (st.mode === "drag") o.c = st.n;
    saveState(box.id, o);
  }
  box.querySelectorAll("input[type=radio]").forEach(function (r) {
    r.addEventListener("change", function () { setView(r.value); save(); });
  });

  function growth() {
    if (growthSel.value === "none") return 0.0;
    if (growthSel.value === "custom") return st.growth;
    return 1.0;
  }
  function controlsChanged() {
    return targetIn.value !== base.target || out.days !== 0 || growthSel.value !== "learned";
  }
  function cutValue() {
    if (st.mode === "mvp") return st.res ? st.res.mvpChance : p.mvp.chance;
    if (st.res) return !st.res.byDate ? null : st.n === 0 ? 1.0 : st.res.items[st.n - 1];
    if (!p.ranked.length) return null;
    return st.n === 0 ? 1.0 : p.ranked[st.n - 1].chance;
  }
  function renderCut() {
    if (!cut) return;
    var focused = cut.ownerDocument.activeElement === cut;
    list.insertBefore(cutLi, items[st.n] || null);
    if (focused && cut.ownerDocument.activeElement !== cut) cut.focus();
    cut.setAttribute("aria-valuenow", String(st.n));
    items.forEach(function (li, i) {
      li.classList.toggle("sel", st.mode === "mvp" ? li.hasAttribute("data-mvp") : i < st.n);
    });
    var label = st.mode === "mvp" ? "MVP milestone" : st.mode === "will" ? "will make it (top " + st.n + ")"
      : "what-if cut: top " + st.n;
    setText(cut, ".cut-label", label);
    setText(box, "[data-o=cut-what]", st.mode === "mvp" ? "Chance for the MVP items" : "Chance for the items above the cut");
    var chance = pct(cutValue());
    setText(box, "[data-o=cut]", chance);
    cut.setAttribute("aria-valuetext", label + ", chance " + chance);
    var moved = st.mode !== base.mode || st.n !== base.n;
    var note = q("[data-o=cut-moved]");
    if (note) {  // the fixed-scope view does not list the items: say where the cut is and offer the reset
      note.hidden = !moved;
      setText(note, "[data-o=cut-moved-text]", "Cut line moved: " + label + ", chance " + chance + ".");
    }
    if (st.res) save();
    q(".wi-cut").hidden = !(st.res && controlsChanged()) && st.mode === base.mode && st.n === base.n;
  }
  function recompute() {
    var target = targetIn.value || null;
    st.res = projectWhatIf(inp, { target: target, outDays: out.days, growth: growth() });
    var r = st.res, wi = controlsChanged();
    setText(box, "[data-o=chance]", r.beyondHorizon ? BEYOND_TARGET : pct(r.chance));
    setText(box, "[data-o=target]", target || "no target date");
    var names = ["p50", "p85", "p95"];
    var allBeyond = finishAllBeyond(r.finish);
    var fa = q("[data-o=finish-all]"), fp = q("[data-o=finish-parts]");
    if (fa) { fa.textContent = FINISH_ALL_BEYOND; fa.hidden = !allBeyond; }
    if (fp) fp.hidden = allBeyond;
    setText(box, "[data-o=target-iso]", isoEcho(target));
    r.finish.forEach(function (w, i) {
      setText(box, "[data-o=" + names[i] + "]", w === null ? "beyond 2 years" : "by " + addWeeks(inp.today, w));
    });
    q("[data-o=hist]").innerHTML = histogram(r.scope, inp.today, target);
    items.forEach(function (li, i) {
      var c = r.items.length ? r.items[i] : null, b = c === null ? "" : band(c, inp.band_high, inp.band_low);
      li.className = "item " + b + (li.classList.contains("sel") ? " sel" : "");
      setText(li, ".pc", pct(c));
      setText(li, ".band", b ? BAND_TEXT[b] : "");
    });
    box.querySelectorAll(".wi-scope").forEach(function (e) { e.hidden = !wi; });
    renderCut();
    save();
  }
  var out = outDaysControl(box, recompute);
  targetIn.addEventListener("change", recompute);
  growthSel.addEventListener("change", function () { customIn.hidden = growthSel.value !== "custom"; recompute(); });
  var growthErr = q(".err");
  customIn.addEventListener("change", function () {
    var g = customIn.value === "" ? NaN : Number(customIn.value);
    var bad = !(g >= 0);
    customIn.setAttribute("aria-invalid", bad ? "true" : "false");
    if (growthErr) growthErr.hidden = !bad;
    if (bad) return;  // keep the last valid multiplier rather than silently using another one
    st.growth = g;
    recompute();
  });
  box.addEventListener("toggle", function () { if (box.open && !st.res) recompute(); });
  var resetAll = q("button[data-reset-all]");
  if (resetAll) resetAll.addEventListener("click", function () {
    targetIn.value = base.target;
    out.days = 0;
    setText(box, "[data-o=out]", "0");
    growthSel.value = "learned";
    customIn.hidden = true;
    customIn.value = "1";
    st.growth = 1.0;
    customIn.setAttribute("aria-invalid", "false");
    if (growthErr) growthErr.hidden = true;
    st.mode = base.mode;
    st.n = base.n;
    setView(baseView);
    recompute();
  });

  if (cut) {
    var moveTo = function (n) {
      st.n = Math.max(0, Math.min(items.length, n));
      st.mode = "drag";
      renderCut();
    };
    box.querySelectorAll("button[data-reset]").forEach(function (reset) {
      reset.addEventListener("click", function () { st.mode = base.mode; st.n = base.n; renderCut(); });
    });
    cut.addEventListener("pointerdown", function (e) { cut.setPointerCapture(e.pointerId); e.preventDefault(); });
    cut.addEventListener("pointermove", function (e) {
      if (!cut.hasPointerCapture(e.pointerId)) return;
      var n = 0;
      items.forEach(function (li) { var b = li.getBoundingClientRect(); if ((b.top + b.bottom) / 2 < e.clientY) n++; });
      if (n !== st.n || st.mode !== "drag") moveTo(n);
    });
    cut.addEventListener("keydown", function (e) {
      if (e.key === "ArrowUp") { moveTo(st.n - 1); e.preventDefault(); }
      if (e.key === "ArrowDown") { moveTo(st.n + 1); e.preventDefault(); }
      if (e.key === "Home") { moveTo(0); e.preventDefault(); }
      if (e.key === "End") { moveTo(items.length); e.preventDefault(); }
    });
  }

  var saved = loadState(box.id);  // a shared or reloaded what-if: apply it and open the panel
  if (Object.keys(saved).length) {
    var t = hashDate(saved.t, targetIn.max);
    if (t) targetIn.value = t;
    out.days = hashDays(saved.o) || 0;
    setText(box, "[data-o=out]", String(out.days));
    var g = hashGrowth(saved.g);
    if (g === "none") growthSel.value = "none";
    else if (g !== null) { growthSel.value = "custom"; st.growth = g; customIn.value = String(g); customIn.hidden = false; }
    if (saved.v === "scope" || saved.v === "date") setView(saved.v);
    var c = hashDays(saved.c);
    if (cut && c !== null) { st.n = Math.min(c, items.length); st.mode = "drag"; }
    recompute();
    box.open = true;
  }
}

function initPage(doc) {
  var el = doc.getElementById("plan-data");
  if (!el) return;
  var data = JSON.parse(el.textContent);
  doc.querySelectorAll("a[data-open]").forEach(function (a) {
    a.addEventListener("click", function () { var d = doc.getElementById(a.getAttribute("data-open")); if (d) d.open = true; });
  });
  var sprint = doc.getElementById("wi-sprint");
  if (sprint) setupSprint(sprint, data.sprint);
  doc.querySelectorAll("details[data-project]").forEach(function (box) {
    setupProject(box, data.projects[Number(box.getAttribute("data-project"))]);
  });
}

if (typeof document !== "undefined") initPage(document);

if (typeof module !== "undefined") module.exports = {
  mulberry32: mulberry32, simulateScope: simulateScope, simulateByDate: simulateByDate,
  chanceWithin: chanceWithin, finishPercentiles: finishPercentiles, itemChances: itemChances,
  cutChance: cutChance, amountPercentiles: amountPercentiles, band: band, weeksUntil: weeksUntil,
  finalFraction: finalFraction, finishAllBeyond: finishAllBeyond, isoEcho: isoEcho,
  FINISH_ALL_BEYOND: FINISH_ALL_BEYOND,
  addWeeks: addWeeks, histogram: histogram, roundDisplay: roundDisplay, parseHash: parseHash, formatHash: formatHash,
  hashDays: hashDays, hashDate: hashDate, hashGrowth: hashGrowth, ratiosFor: ratiosFor, projectWhatIf: projectWhatIf, sprintWhatIf: sprintWhatIf
};
