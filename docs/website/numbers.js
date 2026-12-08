/* Fills <span class="num" data-k="..."> on Home and Process from the same data files
   the Monitor uses, so the text updates whenever Final Notebook 04 is rerun. */
(async function () {
  const base = document.currentScript ? document.currentScript.src.replace(/numbers\.js.*$/, "") : "website/";
  try {
    const [city, zones] = await Promise.all([
      fetch(base + "data/city.json").then((r) => r.json()),
      fetch(base + "data/zones.geojson").then((r) => r.json())
    ]);
    const ys = city.years, d0 = ys[0], l = ys[ys.length - 1];
    const f = city.trend_start && ys.includes(city.trend_start) ? city.trend_start : d0;   // growth baseline
    const by = Object.fromEntries(city.yearly.map((r) => [r.year, r]));
    const top = zones.features.map((x) => x.properties).sort((a, b) => a.rank - b.rank);
    const r1 = (v) => (Math.round(v * 10) / 10).toFixed(1);
    const pct = (a, b) => `${b >= a ? "+" : "−"}${Math.abs(Math.round((100 * (b - a)) / a))}%`;
    const N = {
      first: f, last: l, data_first: d0, nyears: ys.length,
      bu_data_first: Math.round(by[d0].builtup_km2),
      flood_nrsc: Math.round(city.flood_nrsc_km2), flood_any: Math.round(city.flood_any_km2),
      bf_first: r1(by[f].builtup_on_flood_km2), bf_last: r1(by[l].builtup_on_flood_km2),
      bf_pct: pct(by[f].builtup_on_flood_km2, by[l].builtup_on_flood_km2),
      bu_first: Math.round(by[f].builtup_km2), bu_last: Math.round(by[l].builtup_km2),
      bu_pct: pct(by[f].builtup_km2, by[l].builtup_km2),
      new_flood: r1(city.whole_period.new_on_flood_km2), ratio: city.whole_period.ratio.toFixed(2),
      periods: city.periods.map((p) => `${p.period.replace("-", "–")}: ${p.ratio.toFixed(2)}`).join(" · "),
      top1: top[0].label, top1_ha: Math.round(top[0].flood_builtup_change_km2 * 100),
      top2: top[1].label, top3: top[2].label, nwards: top.length
    };
    document.querySelectorAll(".num[data-k]").forEach((el) => { if (N[el.dataset.k] !== undefined) el.textContent = N[el.dataset.k]; });
  } catch (e) { /* the static fallback text in each span stays visible */ }
})();
