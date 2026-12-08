/* After the Flood · Chennai Flood-Growth Monitor
   Reads the files written by Final Notebook 04 (website/data/) and draws the map,
   year slider, city charts, ward watchlist and ward trend. No build step needed. */
(async function () {
  const $ = (id) => document.getElementById(id);
  const DATA = "data/";
  const BOUNDS = [[80.05, 12.82], [80.33, 13.24]];
  const BASE_STYLE = "https://tiles.openfreemap.org/styles/positron";
  const FALLBACK_STYLE = {
    version: 8,
    sources: { osm: { type: "raster", tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], tileSize: 256,
      attribution: "© OpenStreetMap contributors" } },
    layers: [{ id: "osm", type: "raster", source: "osm", paint: { "raster-saturation": -0.8, "raster-opacity": 0.75 } }]
  };
  const fmt1 = (v) => (Math.round(v * 10) / 10).toLocaleString("en-IN", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "") + fmt1(Math.abs(v));

  let city, zones;
  try {
    [city, zones] = await Promise.all([
      fetch(DATA + "city.json").then((r) => r.json()),
      fetch(DATA + "zones.geojson").then((r) => r.json())
    ]);
  } catch (e) {
    $("loading").textContent = "Could not load the data files (website/data). Run Final Notebook 04, then rebuild the site.";
    return;
  }
  const years = city.years;
  const first = years[0];                                   // first year on the slider (context)
  const T0 = city.trend_start && years.includes(city.trend_start) ? city.trend_start : first;   // growth baseline
  const t0i = years.indexOf(T0);
  let yi = years.length - 1;
  const Y = () => years[yi];
  const byYear = Object.fromEntries(city.yearly.map((r) => [r.year, r]));
  const wards = zones.features.map((f) => f.properties).sort((a, b) => a.rank - b.rank);
  const wardById = Object.fromEntries(zones.features.map((f) => [f.properties.zone_id, f]));
  let selected = null;

  /* ---------- slider ---------- */
  const slider = $("year");
  slider.max = years.length - 1;
  slider.value = yi;
  $("ticks").innerHTML = years.map((y) => `<span>${String(y).slice(2)}</span>`).join("");

  /* ---------- small SVG charts ---------- */
  function lineChart(el, xs, ys, opts) {
    const W = 360, H = 120, L = 38, R = 10, T = 10, B = 22;
    const lo = Math.min(...ys), hi = Math.max(...ys);
    const pad = (hi - lo) * 0.15 || 1;
    const y0 = Math.max(0, lo - pad), y1 = hi + pad;
    const sx = (i) => L + (i * (W - L - R)) / (xs.length - 1);
    const sy = (v) => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);
    const pts = ys.map((v, i) => `${sx(i)},${sy(v)}`).join(" ");
    const mark = opts.mark;
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${opts.label}">`;
    [y0, (y0 + y1) / 2, y1].forEach((v) => {
      s += `<line x1="${L}" x2="${W - R}" y1="${sy(v)}" y2="${sy(v)}" stroke="#EEF0F3"/>`;
      s += `<text x="${L - 4}" y="${sy(v) + 4}" font-size="10" text-anchor="end" fill="#5A6475">${opts.fmt(v)}</text>`;
    });
    if (opts.start > 0) {   // years before the growth baseline: shaded, context only
      const xe = (sx(opts.start - 1) + sx(opts.start)) / 2;
      s += `<rect x="${L}" y="${T}" width="${xe - L}" height="${H - T - B}" fill="#EEF0F3"><title>Before ${xs[opts.start]}: context only</title></rect>`;
      s += `<line x1="${xe}" x2="${xe}" y1="${T}" y2="${H - B}" stroke="#8A94A3" stroke-dasharray="3 3"/>`;
      s += `<text x="${xe + 4}" y="${T + 9}" font-size="9" fill="#5A6475">trend from ${xs[opts.start]}</text>`;
    }
    xs.forEach((x, i) => { s += `<text x="${sx(i)}" y="${H - 6}" font-size="10" text-anchor="middle" fill="#5A6475">${String(x).slice(2)}</text>`; });
    s += `<polyline points="${pts}" fill="none" stroke="${opts.color}" stroke-width="2.5"/>`;
    ys.forEach((v, i) => {
      const on = i === mark;
      s += `<circle cx="${sx(i)}" cy="${sy(v)}" r="${on ? 5.5 : 3}" fill="${on ? opts.color : "#fff"}" stroke="${opts.color}" stroke-width="2"><title>${xs[i]}: ${opts.fmt(v)}</title></circle>`;
    });
    el.innerHTML = s + "</svg>";
  }

  function periodChart(el, periods) {
    if (!periods || !periods.length) { el.innerHTML = '<div class="n">Needs several years of building data.</div>'; return; }
    const W = 360, H = 130, L = 30, R = 10, T = 14, B = 26;
    const hi = Math.max(1.4, ...periods.map((p) => p.ratio)) * 1.1;
    const bw = (W - L - R) / periods.length;
    const sy = (v) => T + (1 - v / hi) * (H - T - B);
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Ratio of new construction on flood land by period">`;
    periods.forEach((p, i) => {
      const x = L + i * bw + bw * 0.18, w = bw * 0.64;
      const col = p.ratio > 1 ? "#C8321F" : "#2B5C8F";
      s += `<rect x="${x}" y="${sy(p.ratio)}" width="${w}" height="${sy(0) - sy(p.ratio)}" fill="${col}" rx="3"><title>${p.period}: ratio ${p.ratio}, ${p.new_on_flood_km2_per_year} km²/yr on flood land</title></rect>`;
      s += `<text x="${x + w / 2}" y="${sy(p.ratio) - 4}" font-size="11" font-weight="700" text-anchor="middle" fill="#0F2942">${p.ratio.toFixed(2)}</text>`;
      s += `<text x="${x + w / 2}" y="${H - 8}" font-size="10" text-anchor="middle" fill="#5A6475">${p.period.replace("-", "–")}</text>`;
    });
    s += `<line x1="${L}" x2="${W - R}" y1="${sy(1)}" y2="${sy(1)}" stroke="#0F2942" stroke-dasharray="4 3"/>`;
    s += `<text x="${L - 4}" y="${sy(1) + 4}" font-size="10" text-anchor="end" fill="#5A6475">1.0</text>`;
    el.innerHTML = s + "</svg>";
  }

  /* ---------- side panel ---------- */
  function updateCity() {
    const r = byYear[Y()], r0 = byYear[T0];
    $("yearlabel").textContent = Y();
    $("s-flood").textContent = fmt1(r.builtup_on_flood_km2) + " km²";
    $("s-flood-l").textContent = `built-up on 2015 flood land, ${Y()}`;
    const d = r.builtup_on_flood_km2 - r0.builtup_on_flood_km2;
    const pct = (100 * d) / r0.builtup_on_flood_km2;
    const allPct = (100 * (r.builtup_km2 - r0.builtup_km2)) / r0.builtup_km2;
    if (Y() <= T0) {
      $("s-change").textContent = "–";
      $("s-change-l").textContent = Y() < T0 ? `${Y()} is shown for context; growth is measured from ${T0}` : `growth is measured from ${T0}: pick a later year`;
    } else {
      $("s-change").textContent = `${sign(d)} km²`;
      $("s-change-l").textContent = `since ${T0} (${pct >= 0 ? "+" : ""}${pct.toFixed(0)}%; whole area ${allPct >= 0 ? "+" : ""}${allPct.toFixed(0)}%)`;
    }
    lineChart($("c-city"), years, years.map((y) => byYear[y].builtup_on_flood_km2), { mark: yi, start: t0i, color: "#C8321F", fmt: (v) => v.toFixed(0), label: "Built-up area on 2015 flood land by year" });
  }
  periodChart($("c-periods"), city.periods);

  // Explain the two baselines when the trend starts after the first slider year
  if (T0 > first) {
    const jump = (100 * (byYear[T0].builtup_km2 - byYear[first].builtup_km2)) / byYear[first].builtup_km2;
    $("warn2016").innerHTML = `<div class="warn"><b>${first} is shown for context.</b> Trends are measured from ${T0}, the first year of consistent building data. Built-up area jumps ${jump.toFixed(0)}% from ${first} to ${T0} across the whole city, which points to a data effect rather than post-flood rebuilding. The December 2015 flood remains the hazard baseline. <a href="appendix.html#two-baselines-why-the-trend-starts-in-2017">Why</a></div>`;
  } else if (years.length > 1) {   // no trend start given: flag a suspicious first-year jump
    const jump = byYear[years[1]].index_all - 100;
    const later = years.length > 2 ? (byYear[last()].index_all / byYear[years[1]].index_all - 1) * 100 / (years.length - 2) : 0;
    if (jump > 3 * Math.max(later, 0.5)) {
      $("warn2016").innerHTML = `<div class="warn"><b>Read ${first} with care.</b> Built-up area jumps ${jump.toFixed(0)}% from ${first} to ${years[1]}, then grows about ${later.toFixed(1)}% a year. Changes measured from ${first} are likely overstated. <a href="appendix.html">Details</a></div>`;
    }
  }
  function last() { return years[years.length - 1]; }

  function renderWatchlist() {
    const rows = wards.slice(0, 60).map((w) => {
      const ha = w.flood_builtup_change_km2 * 100;
      const pct = w.flood_builtup_change_pct;
      return `<tr class="row${selected === w.zone_id ? " sel" : ""}" data-id="${w.zone_id}"><td>${w.rank}</td><td>${w.label}</td><td class="r">${sign(ha)}</td><td class="r">${pct == null ? "–" : (pct >= 0 ? "+" : "") + pct.toFixed(0)}</td></tr>`;
    });
    $("watch-body").innerHTML = rows.join("");
    $("watch-body").querySelectorAll("tr.row").forEach((tr) => tr.addEventListener("click", () => selectWard(+tr.dataset.id, true)));
  }

  function updateWard() {
    if (selected == null) return;
    const p = wardById[selected].properties;
    const vals = years.map((y) => (p[`builtup_flood_${y}_km2`] || 0) * 100);
    $("ward-detail").style.display = "block";
    $("wd-title").textContent = `${p.label} · #${p.rank} of ${wards.length}`;
    $("wd-change").textContent = yi > t0i ? `${sign(vals[yi] - vals[t0i])} ha` : "–";
    $("wd-change-l").textContent = yi > t0i ? `change in built-up on flood land, ${T0}–${Y()}` : `growth is measured from ${T0}`;
    $("wd-flood").textContent = `${Math.round((100 * p.flood_land_km2) / p.land_km2)}%`;
    lineChart($("c-ward"), years, vals, { mark: yi, start: t0i, color: "#C8321F", fmt: (v) => v.toFixed(0), label: `Built-up area on 2015 flood land in ${p.label}` });
  }

  function bboxOf(geom) {
    let b = [180, 90, -180, -90];
    const walk = (c) => { if (typeof c[0] === "number") { b = [Math.min(b[0], c[0]), Math.min(b[1], c[1]), Math.max(b[2], c[0]), Math.max(b[3], c[1])]; } else c.forEach(walk); };
    walk(geom.coordinates);
    return [[b[0], b[1]], [b[2], b[3]]];
  }

  function selectWard(id, fly) {
    selected = id;
    if (map.getLayer("wards-hi")) map.setFilter("wards-hi", ["==", ["get", "zone_id"], id]);
    renderWatchlist();
    updateWard();
    if (fly) map.fitBounds(bboxOf(wardById[id].geometry), { padding: 80, maxZoom: 14.5, duration: 900 });
    const tr = document.querySelector(`#watch-body tr[data-id="${id}"]`);
    if (tr) tr.scrollIntoView({ block: "nearest" });
  }
  $("wd-close").addEventListener("click", () => {
    selected = null; $("ward-detail").style.display = "none";
    if (map.getLayer("wards-hi")) map.setFilter("wards-hi", ["==", ["get", "zone_id"], -1]);
    renderWatchlist();
  });

  /* ---------- map ---------- */
  const map = new maplibregl.Map({ container: "fgm-map", style: BASE_STYLE, bounds: BOUNDS, fitBoundsOptions: { padding: 20 }, attributionControl: { compact: true } });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");
  let usedFallback = false;
  const useFallback = () => { if (!usedFallback && !map.isStyleLoaded()) { usedFallback = true; map.setStyle(FALLBACK_STYLE); } };
  map.on("error", (e) => { if (!map.isStyleLoaded()) useFallback(); });
  setTimeout(useFallback, 8000);

  const METRICS = {
    growth: {
      value: () => ["-", ["get", `bf_${Y()}`], ["get", `bf_${T0}`]], min: 0.02,
      stops: [[0.02, "#FEE8C8"], [0.25, "#FDBB84"], [0.75, "#FC8D59"], [1.5, "#D7301F"], [3, "#7F0000"]],
      title: () => `Growth in built-up area on 2015 flood land, ${T0}–${Y()}`, unit: "ha per 250 m cell"
    },
    flood: {
      value: () => ["get", `bf_${Y()}`], min: 0.05,
      stops: [[0.05, "#FDE0DD"], [1, "#FA9FB5"], [2.5, "#DD3497"], [5, "#7A0177"]],
      title: () => `Built-up area on 2015 flood land, ${Y()}`, unit: "ha per 250 m cell (max 6.25)"
    },
    all: {
      value: () => ["get", `bu_${Y()}`], min: 0.05,
      stops: [[0.05, "#E3E3E3"], [1, "#BDBDBD"], [2.5, "#737373"], [5, "#252525"]],
      title: () => `All built-up area, ${Y()}`, unit: "ha per 250 m cell (max 6.25)"
    }
  };
  // Before the trend start there is no growth to show: fall back to built-up on flood land
  const metric = () => ($("metric").value === "growth" && Y() <= T0) ? Object.assign({}, METRICS.flood, { note: `Growth is measured from ${T0}; showing built-up area on flood land for ${Y()}.` }) : METRICS[$("metric").value];

  function paintCells() {
    if (!map.getLayer("cells")) return;
    const m = metric(), v = m.value();
    const ramp = ["interpolate", ["linear"], v];
    m.stops.forEach(([s, c]) => ramp.push(s, c));
    map.setPaintProperty("cells", "fill-color", ramp);
    map.setFilter("cells", [">", v, m.min]);
    const grad = m.stops.map(([, c]) => c).join(",");
    $("legend").innerHTML = `<b>${m.title()}</b><div class="bar" style="background:linear-gradient(90deg,${grad})"></div><div class="ends"><span>${m.stops[0][0]}</span><span>${m.stops[m.stops.length - 1][0]}+</span></div><div style="color:#5A6475">${m.unit}</div>${m.note ? `<div style="color:#5A6475;margin-top:0.2rem"><i>${m.note}</i></div>` : ""}`;
  }

  function addLayers() {
    if (map.getSource("cells")) return;
    map.addSource("nrsc", { type: "geojson", data: DATA + "flood_nrsc_2015.geojson" });
    map.addSource("cells", { type: "geojson", data: DATA + "cells_250m.geojson" });
    map.addSource("streets", { type: "geojson", data: DATA + "flood_streets_2015.geojson" });
    map.addSource("gcc", { type: "geojson", data: DATA + "gcc_reports_2015.geojson" });
    map.addSource("wards", { type: "geojson", data: zones });
    map.addLayer({ id: "nrsc", type: "fill", source: "nrsc", paint: { "fill-color": "#6BAED6", "fill-opacity": 0.45 } });
    map.addLayer({ id: "cells", type: "fill", source: "cells", paint: { "fill-color": "#ccc", "fill-opacity": 0.82 } });
    map.addLayer({ id: "streets", type: "line", source: "streets", layout: { visibility: "none" }, paint: { "line-color": "#D94801", "line-width": 1.3 } });
    map.addLayer({ id: "wards-fill", type: "fill", source: "wards", paint: { "fill-color": "#000", "fill-opacity": 0 } });
    map.addLayer({ id: "wards", type: "line", source: "wards", paint: { "line-color": "#0F2942", "line-width": 0.7, "line-opacity": 0.55 } });
    map.addLayer({ id: "wards-hi", type: "line", source: "wards", filter: ["==", ["get", "zone_id"], selected ?? -1], paint: { "line-color": "#F5B942", "line-width": 4 } });
    map.addLayer({ id: "gcc", type: "circle", source: "gcc", layout: { visibility: "none" }, paint: { "circle-radius": 2.6, "circle-color": "#0F2942", "circle-stroke-color": "#fff", "circle-stroke-width": 0.6 } });
    paintCells();
    applyToggles();
  }

  function applyToggles() {
    const vis = (on) => (on ? "visible" : "none");
    [["t-cells", "cells"], ["t-nrsc", "nrsc"], ["t-streets", "streets"], ["t-gcc", "gcc"], ["t-wards", "wards"]].forEach(([cb, layer]) => {
      if (map.getLayer(layer)) map.setLayoutProperty(layer, "visibility", vis($(cb).checked));
    });
  }

  map.on("load", addLayers);
  map.on("styledata", () => { if (map.isStyleLoaded()) addLayers(); });
  map.on("sourcedata", (e) => { if (e.sourceId === "cells" && e.isSourceLoaded) $("loading").style.display = "none"; });

  map.on("click", (e) => {
    const w = map.queryRenderedFeatures(e.point, { layers: ["wards-fill"] })[0];
    const c = map.getLayer("cells") ? map.queryRenderedFeatures(e.point, { layers: ["cells"] })[0] : null;
    if (w) selectWard(w.properties.zone_id, false);
    if (c) {
      const p = c.properties, y = Y();
      const wardTxt = p.zone ? `Ward ${p.zone}` : "Outside GCC wards";
      new maplibregl.Popup({ maxWidth: "260px" }).setLngLat(e.lngLat).setHTML(
        `<b>250 m cell · ${wardTxt}</b><br>2015 flood extent (NRSC): <b>${Math.round(100 * p.flood_nrsc)}%</b> of cell` +
        `<br>Built-up on flood land: <b>${fmt1(p[`bf_${T0}`])} → ${fmt1(p[`bf_${y}`])} ha</b> (${T0}–${y})` +
        `<br>All built-up, ${y}: <b>${fmt1(p[`bu_${y}`])} ha</b>` +
        `<br>GCC flood reports in cell: <b>${p.gcc_reports ?? 0}</b> · elevation ${Math.round(p.elev_m)} m`).addTo(map);
    }
  });
  map.on("mouseenter", "wards-fill", () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", "wards-fill", () => (map.getCanvas().style.cursor = ""));

  /* ---------- controls ---------- */
  function setYear(i) { yi = i; slider.value = i; paintCells(); updateCity(); updateWard(); }
  slider.addEventListener("input", () => setYear(+slider.value));
  $("metric").addEventListener("change", paintCells);
  ["t-cells", "t-nrsc", "t-streets", "t-gcc", "t-wards"].forEach((id) => $(id).addEventListener("change", applyToggles));
  let timer = null;
  $("play").addEventListener("click", () => {
    if (timer) { clearInterval(timer); timer = null; $("play").textContent = "▶"; return; }
    $("play").textContent = "❚❚";
    if (yi === years.length - 1) setYear(0);
    timer = setInterval(() => {
      if (yi >= years.length - 1) { clearInterval(timer); timer = null; $("play").textContent = "▶"; return; }
      setYear(yi + 1);
    }, 1100);
  });

  updateCity();
  renderWatchlist();
})();
