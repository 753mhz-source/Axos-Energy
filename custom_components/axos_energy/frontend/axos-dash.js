/*
 * AXOS Energy – korten som den fullständiga dashboarden byggs av.
 *
 *   custom:axos-tile-card   ruta med egen HTML (rubriker, nyckeltal, flikar, menyn, jämförelsen …)
 *   custom:axos-style-card  ett av Home Assistants egna kort med AXOS utseende (ramen, bakgrunden, färgerna)
 *   custom:axos-graph-card  diagram över tid (historik, statistik, planen, elpriset)
 *
 * Inget behöver installeras: korten följer med integrationen. Diagrammen ritas med ApexCharts 3.54.1
 * (MIT-licens, se vendor/apexcharts.LICENSE), som laddas först när ett diagram visas.
 *
 * Copyright (C) 2026 Joakim Höökvide. AGPL-3.0.
 */

/* ------------------------------------------------------------------------------------------------ hjälp */

const TPL_RE = /^\s*\[\[\[([\s\S]*)\]\]\]\s*$/;
const compiled = new Map();

function isTemplate(value) {
  return typeof value === "string" && TPL_RE.test(value);
}

function compile(code) {
  let fn = compiled.get(code);
  if (!fn) {
    // Samma namn som mallarna alltid har fått: states, entity, user, hass, variables, html, helpers.
    fn = new Function("states", "entity", "user", "hass", "variables", "html", "helpers", `'use strict'; ${code}`);
    compiled.set(code, fn);
  }
  return fn;
}

// Ett taggat mallsträngsanrop (html`...`) blir vanlig text: korten skriver HTML som text.
function htmlTag(strings, ...values) {
  return strings.reduce((out, s, i) => out + s + (i < values.length ? values[i] ?? "" : ""), "");
}

function styleList(list) {
  // [{a: 1}, {b: 2}] (eller ett objekt) → {a: 1, b: 2}; senare värden vinner.
  const out = {};
  if (Array.isArray(list)) list.forEach((item) => item && typeof item === "object" && Object.assign(out, item));
  else if (list && typeof list === "object") Object.assign(out, list);
  return out;
}

function cssText(styles) {
  return Object.entries(styles)
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `${k}:${v};`)
    .join("");
}

function fire(node, type, detail) {
  node.dispatchEvent(new CustomEvent(type, { detail, bubbles: true, composed: true }));
}

function navigate(path) {
  history.pushState(null, "", path);
  window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
}

/* ------------------------------------------------------------------------------------------- axos-tile-card */

const TILE_CSS = `
  :host { position: relative; display: block; }
  ha-card { cursor: pointer; overflow: hidden; box-sizing: border-box; position: relative; display: flex;
    justify-content: center; align-items: center; line-height: normal;
    -webkit-touch-callout: none; -webkit-user-select: none; user-select: none; }
  ha-card.disabled { pointer-events: none; cursor: default; }
  :not(ha-state-icon) ha-icon, ha-state-icon { display: inline-block; margin: auto; --mdc-icon-size: 100%;
    --iron-icon-width: 100%; --iron-icon-height: 100%; }
  ha-card.tile-main { padding: 4% 0px; text-transform: none; font-weight: 400; font-size: 1.2rem; align-items: center;
    text-align: center; letter-spacing: normal; width: 100%; }
  .ellipsis { text-overflow: ellipsis; white-space: nowrap; overflow: hidden; }
  #container { display: grid; width: 100%; height: 100%; text-align: center; align-items: center; }
`;

class AxosTileCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._watched = new Set();
    this._fields = {};
  }

  setConfig(config) {
    if (!config) throw new Error("Ingen inställning");
    this._config = config;
    this._built = false;
    this._watched = new Set();
    if (this._hass) this._render();
  }

  set hass(hass) {
    const old = this._hass;
    this._hass = hass;
    if (!this._config) return;
    if (!this._built || !old) { this._render(); return; }
    for (const id of this._watched) {
      if (old.states[id] !== hass.states[id]) { this._render(); return; }
    }
  }

  get hass() {
    return this._hass;
  }

  getCardSize() {
    return this._config?.card_size || 3;
  }

  // Läser states via en mellanhand så att rutan vet vilka entiteter den visar och ritas om bara när de ändras.
  _states() {
    const card = this;
    return new Proxy({}, {
      get: (_t, prop) => {
        if (typeof prop !== "string") return undefined;
        if (prop.includes(".")) card._watched.add(prop);
        return card._hass?.states?.[prop];
      },
      has: (_t, prop) => typeof prop === "string" && !!card._hass?.states?.[prop],
      ownKeys: () => Object.keys(card._hass?.states || {}),
      getOwnPropertyDescriptor: (_t, prop) => ({ value: card._hass?.states?.[prop], enumerable: true, configurable: true }),
    });
  }

  _eval(value, ctx) {
    if (!isTemplate(value)) return value;
    try {
      return compile(value.match(TPL_RE)[1]).call(this, ctx.states, ctx.entity, ctx.user, ctx.hass, ctx.variables, htmlTag, ctx.helpers);
    } catch (e) {
      console.error("AXOS-ruta: mallen gick inte att köra", e);
      return "";
    }
  }

  _context() {
    const states = this._states();
    const hass = { ...this._hass, states };
    const id = this._config.entity;
    if (id) this._watched.add(id);
    const ctx = { states, hass, entity: id ? this._hass.states[id] : undefined, user: this._hass.user, helpers: {}, variables: {} };
    // Variabler kan själva vara mallar som läser tidigare variabler.
    for (const [k, v] of Object.entries(this._config.variables || {})) ctx.variables[k] = this._eval(v, ctx);
    return ctx;
  }

  _action() {
    const a = this._config.tap_action;
    return a && a.action && a.action !== "none" ? a : null;
  }

  _render() {
    if (!this._hass || !this._config) return;
    const cfg = this._config;
    const ctx = this._context();
    const styles = cfg.styles || {};
    const evalStyles = (list) => {
      const out = styleList(list);
      for (const k of Object.keys(out)) out[k] = this._eval(out[k], ctx);
      return out;
    };
    const root = this.shadowRoot;
    if (!this._built) {
      root.innerHTML = `<style>${TILE_CSS}</style><style id="extra"></style>
        <div id="aspect-ratio" style="display:inline;"><ha-card id="card" class="tile-main"><div id="container"
        class="vertical no-icon no-name no-state no-label"></div><ha-ripple aria-hidden="true"></ha-ripple></ha-card></div>`;
      this._fields = {};
      const card = root.getElementById("card");
      card.addEventListener("click", (ev) => this._tap(ev));
      this._built = true;
    }
    const extra = cfg.extra_styles ? [].concat(cfg.extra_styles).map((s) => this._eval(s, ctx) || "").join("\n").trim() : "";
    const extraEl = root.getElementById("extra");
    if (extraEl.textContent !== extra) extraEl.textContent = extra;
    const card = root.getElementById("card");
    const action = this._action();
    card.classList.toggle("disabled", !action);
    const ripple = root.querySelector("ha-ripple");
    if (ripple) ripple.disabled = !action;
    const cardCss = cssText(evalStyles(styles.card));
    if (card.getAttribute("style") !== cardCss) card.setAttribute("style", cardCss);
    const container = root.getElementById("container");
    const gridCss = cssText(evalStyles(styles.grid));
    if (container.getAttribute("style") !== gridCss) container.setAttribute("style", gridCss);
    const fieldStyles = styles.custom_fields || {};
    for (const [name, value] of Object.entries(cfg.custom_fields || {})) {
      let el = this._fields[name];
      if (!el) {
        el = document.createElement("div");
        el.className = "ellipsis";
        el.id = name;
        container.appendChild(el);
        this._fields[name] = el;
      }
      const css = cssText({ ...evalStyles(fieldStyles[name]), "grid-area": name });
      if (el.getAttribute("style") !== css) el.setAttribute("style", css);
      let out = this._eval(value, ctx);
      out = out === undefined || out === null ? "" : String(out);
      if (el.__axosHtml !== out) { el.innerHTML = out; el.__axosHtml = out; }
    }
  }

  _tap(ev) {
    const a = this._action();
    if (!a) return;
    const hass = this._hass;
    switch (a.action) {
      case "more-info": {
        const id = a.entity || this._config.entity;
        if (id) fire(this, "hass-more-info", { entityId: id });
        break;
      }
      case "navigate":
        if (a.navigation_path) navigate(a.navigation_path);
        break;
      case "url":
        if (a.url_path) window.open(a.url_path, a.new_tab === false ? "_self" : "_blank");
        break;
      case "javascript":
        this._eval(a.javascript, this._context());
        break;
      case "toggle":
        if (this._config.entity) hass.callService("homeassistant", "toggle", { entity_id: this._config.entity });
        break;
      case "call-service":
      case "perform-action": {
        const [domain, service] = String(a.perform_action || a.service || "").split(".");
        if (domain && service) hass.callService(domain, service, a.data || a.service_data || {}, a.target);
        break;
      }
      default:
        break;
    }
  }
}

/* ------------------------------------------------------------------------------------------ axos-style-card */

// Ett av Home Assistants egna kort (markdown, entities …) med AXOS ram och färger. style: CSS som läggs i kortets
// skuggträd, till exempel "ha-card { background: … }".
class AxosStyleCard extends HTMLElement {
  setConfig(config) {
    if (!config || !config.card) throw new Error("card saknas");
    this._config = config;
    this._make();
  }

  async _make() {
    const helpers = await window.loadCardHelpers();
    const el = helpers.createCardElement(this._config.card);
    el.addEventListener("ll-rebuild", (ev) => { ev.stopPropagation(); this._make(); });
    if (this._hass) el.hass = this._hass;
    this.replaceChildren(el);
    this._card = el;
    this._dress();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._card) this._card.hass = hass;
    this._dress();
  }

  getCardSize() {
    return this._card?.getCardSize ? this._card.getCardSize() : 3;
  }

  getGridOptions() {
    return this._card?.getGridOptions ? this._card.getGridOptions() : undefined;
  }

  // Lägger stilen i varje skuggträd som har ett ha-card, också i kort som kortet själv skapar (entity-filter).
  _dress(tries = 0) {
    const css = this._config?.style;
    if (!css || !this._card) return;
    let found = false;
    const walk = (node) => {
      const root = node.shadowRoot;
      if (root) {
        if (root.querySelector("ha-card")) {
          found = true;
          let tag = root.querySelector("style[data-axos]");
          if (!tag) { tag = document.createElement("style"); tag.dataset.axos = "1"; root.appendChild(tag); }
          if (tag.textContent !== css) tag.textContent = css;
        }
        root.querySelectorAll("*").forEach((child) => child.shadowRoot && walk(child));
      }
      node.querySelectorAll?.("*").forEach((child) => child.shadowRoot && walk(child));
    };
    walk(this._card);
    // Kortet ritas lite senare: försök igen tills stilen sitter.
    if (tries < 20) setTimeout(() => this._dress(tries + 1), found ? 400 : 100);
  }
}

customElements.get("axos-tile-card") || customElements.define("axos-tile-card", AxosTileCard);
customElements.get("axos-style-card") || customElements.define("axos-style-card", AxosStyleCard);

/* ------------------------------------------------------------------------------------------ axos-graph-card */

const BASE = new URL(".", import.meta.url).href;
let apexPromise;

// ApexCharts 3.54.1 (MIT) laddas en gång, utan att lägga något globalt: andra kort kan ha en annan version.
function loadApex() {
  if (!apexPromise) {
    apexPromise = Promise.all([
      fetch(`${BASE}vendor/apexcharts.min.js`).then((r) => r.text()),
      fetch(`${BASE}vendor/apexcharts-locales.json`).then((r) => r.json()),
    ]).then(([code, locales]) => {
      const module = { exports: {} };
      new Function("module", "exports", code)(module, module.exports);
      return { ApexCharts: module.exports, locales };
    });
  }
  return apexPromise;
}

const UNITS = { ms: 1, s: 1000, sec: 1000, second: 1000, m: 60000, min: 60000, minute: 60000, h: 3600000, hr: 3600000,
  hour: 3600000, d: 86400000, day: 86400000, w: 604800000, week: 604800000, y: 31557600000, year: 31557600000 };

// "24h", "5min", "-1d", "1h30m" → millisekunder.
function duration(text) {
  if (typeof text === "number") return text;
  const s = String(text || "").trim();
  const sign = s.startsWith("-") ? -1 : 1;
  let total = 0, found = false;
  s.replace(/^[+-]/, "").replace(/(\d+(?:\.\d+)?)\s*([a-zA-Z]+)/g, (_, n, u) => {
    const unit = UNITS[u.toLowerCase()] ?? UNITS[u.toLowerCase().replace(/s$/, "")];
    if (unit) { total += parseFloat(n) * unit; found = true; }
    return "";
  });
  return found ? sign * total : undefined;
}

function isObj(v) {
  return v && typeof v === "object";
}

// Sammanfogning av diagraminställningar: listor läggs efter varandra (så som diagrammen alltid har fungerat).
function mergeApex(target, source) {
  if (!isObj(target) || !isObj(source)) return source;
  for (const key of Object.keys(source)) {
    const t = target[key], s = source[key];
    if (Array.isArray(t) && Array.isArray(s)) target[key] = t.concat(s);
    else if (isObj(t) && isObj(s) && !Array.isArray(t) && !Array.isArray(s)) target[key] = mergeApex({ ...t }, s);
    else target[key] = s;
  }
  return target;
}

// Sammanfogning av kortinställningar (mallar, all_series_config): listor slås ihop plats för plats.
function mergeConfig(target, source) {
  if (!isObj(target) || !isObj(source)) return source;
  for (const key of Object.keys(source)) {
    const t = target[key], s = source[key];
    if (Array.isArray(t) && Array.isArray(s)) target[key] = mergeConfig(t, s);
    else if (isObj(t) && isObj(s)) target[key] = mergeConfig(Array.isArray(t) ? [...t] : { ...t }, s);
    else target[key] = s;
  }
  return target;
}

function evalApexConfig(conf) {
  for (const key of Object.keys(conf)) {
    const v = conf[key];
    if (typeof v === "string" && v.trim().startsWith("EVAL:")) {
      // eslint-disable-next-line no-eval
      conf[key] = (0, eval)(`(${v.trim().slice(5)})`);
    } else if (isObj(v)) {
      conf[key] = evalApexConfig(v);
    }
  }
  return conf;
}

const colorCtx = document.createElement("canvas").getContext("2d");
function hexColor(color) {
  let c = String(color || "").trim();
  if (c.startsWith("var(")) c = getComputedStyle(document.documentElement).getPropertyValue(c.slice(4, -1)).trim();
  colorCtx.fillStyle = "#000000";
  colorCtx.fillStyle = c;
  const out = colorCtx.fillStyle;
  if (out.startsWith("#")) return out;
  const m = out.match(/rgba?\(([^)]+)\)/);
  if (!m) return out;
  const [r, g, b] = m[1].split(",").map((x) => parseFloat(x));
  return "#" + [r, g, b].map((x) => Math.round(x).toString(16).padStart(2, "0")).join("");
}
function textColorFor(hex) {
  const n = parseInt(hex.slice(1), 16);
  const lum = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => {
    v /= 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * lum[0] + 0.7152 * lum[1] + 0.0722 * lum[2] > 0.5 ? "#000" : "#fff";
}

function numberLocale(hass) {
  const loc = hass?.locale || {};
  switch (loc.number_format) {
    case "comma_decimal": return ["en-US", {}];
    case "decimal_comma": return ["de", {}];
    case "space_comma": return ["fr", {}];
    case "system": return [undefined, {}];
    case "none": return [loc.language || hass?.language, { useGrouping: false }];
    default: return [loc.language || hass?.language, {}];
  }
}
function formatNumber(value, hass, precision = 1) {
  if (value === undefined || value === null) return null;
  let v = value;
  if (typeof v === "string") { v = parseFloat(v); if (Number.isNaN(v)) return value; }
  const [lang, extra] = numberLocale(hass);
  try {
    return new Intl.NumberFormat(lang, { maximumFractionDigits: precision, ...extra }).format(v);
  } catch (e) {
    return String(v);
  }
}
function is12Hour(hass) {
  const fmt = (lang) => !(new Date(2021, 1, 1, 15).toLocaleTimeString(lang).indexOf("15") > -1);
  const loc = hass?.locale;
  if (loc?.time_format === "language") return fmt(loc.language);
  if (loc?.time_format === "system") return fmt(navigator.language);
  if (loc?.time_format) return loc.time_format === "12";
  return fmt(hass?.language || "en");
}

const SERIES_DEFAULTS = { in_legend: true, legend_value: true, in_header: true, in_chart: true, name_in_header: true, offset_in_name: true };
const DEFAULT_COLORS = ["var(--accent-color)", "#3498db", "#e74c3c", "#9b59b6", "#f1c40f", "#2ecc71", "#1abc9c", "#34495e",
  "#e67e22", "#7f8c8d", "#27ae60", "#2980b9", "#8e44ad"];
const AREA_OPACITY = 0.7;

function startOf(date, unit) {
  const d = new Date(date);
  switch (unit) {
    case "year": d.setMonth(0, 1); d.setHours(0, 0, 0, 0); break;
    case "month": d.setDate(1); d.setHours(0, 0, 0, 0); break;
    case "isoWeek": case "week": { const wd = (d.getDay() + 6) % 7; d.setDate(d.getDate() - wd); d.setHours(0, 0, 0, 0); break; }
    case "day": d.setHours(0, 0, 0, 0); break;
    case "hour": d.setMinutes(0, 0, 0); break;
    case "minute": d.setSeconds(0, 0); break;
    default: break;
  }
  return d;
}
function endOf(date, unit) {
  const s = startOf(date, unit);
  const e = new Date(s);
  switch (unit) {
    case "year": e.setFullYear(e.getFullYear() + 1); break;
    case "month": e.setMonth(e.getMonth() + 1); break;
    case "isoWeek": case "week": e.setDate(e.getDate() + 7); break;
    case "day": e.setDate(e.getDate() + 1); break;
    case "hour": e.setHours(e.getHours() + 1); break;
    case "minute": e.setMinutes(e.getMinutes() + 1); break;
    default: break;
  }
  return new Date(e.getTime() - 1);
}

const AGG = {
  avg: (items) => { const n = items.filter((i) => i[1] !== null); return n.length ? n.reduce((s, i) => s + i[1], 0) / n.length : null; },
  max: (items) => items.reduce((m, i) => (i[1] === null ? m : m === null ? i[1] : Math.max(m, i[1])), null),
  min: (items) => items.reduce((m, i) => (i[1] === null ? m : m === null ? i[1] : Math.min(m, i[1])), null),
  first: (items) => (items.length ? items[0][1] : null),
  last: (items) => (items.length ? items[items.length - 1][1] : null),
  sum: (items) => { let last = 0; return items.reduce((s, e, i) => { if (e[1] === null) return s + items[last][1]; last = i; return s + e[1]; }, 0); },
  median: (items) => {
    const v = items.filter((i) => i[1] !== null).map((i) => i[1]).sort((a, b) => a - b);
    if (!v.length) return null;
    const mid = Math.floor((v.length - 1) / 2);
    return v.length % 2 ? v[mid] : (v[mid] + v[mid + 1]) / 2;
  },
  delta: (items) => { const a = AGG.max(items), b = AGG.min(items); return a === null || b === null ? null : a - b; },
  diff: (items) => { const n = items.filter((i) => i[1] !== null); return n.length ? n[n.length - 1][1] - n[0][1] : null; },
};

// En serie: hämtar historik, statistik eller genererad data och grupperar den.
class GraphSeries {
  constructor(serie, graphSpan) {
    this.serie = serie;
    this.span = graphSpan;
    this.groupMs = duration(serie.group_by.duration);
    this.history = [];
  }

  get lastState() {
    return this.history.length ? this.history[this.history.length - 1][1] : null;
  }

  minMaxForYAxis(start, end) {
    const h = this.history;
    if (!h.length) return undefined;
    let from = start;
    const idx = h.findIndex((p) => p[0] >= start) - 1;
    if (idx >= 0) from = h[idx][0];
    if (h.length === 1) return { min: h[0][1], max: h[0][1] };
    let min = null, max = null;
    for (const p of h) {
      if (p[1] === null || p[0] > end || p[0] < from) continue;
      if (max === null || max < p[1]) max = p[1];
      if (min === null || min > p[1]) min = p[1];
    }
    return { min, max };
  }

  async update(hass, start, end) {
    const s = this.serie;
    const state = hass.states[s.entity];
    if (!state) return;
    let startHistory = new Date(start);
    if (s.group_by.func !== "raw") {
      const range = end - start;
      const buckets = Math.floor(range / this.groupMs) + (range % this.groupMs > 0 ? 1 : 0);
      startHistory = new Date(end.getTime() - (buckets + 1) * this.groupMs);
    }
    let data = [];
    if (s.data_generator) {
      const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
      const fn = new AsyncFunction("entity", "start", "end", "hass", "moment", `'use strict'; ${s.data_generator}`);
      data = (await fn(state, start, end, hass, undefined)) || [];
    } else if (s.statistics) {
      const fetchStart = new Date(startHistory.getTime() + (s.group_by.func !== "raw" ? 0 : -1));
      const res = await hass.callWS({ type: "recorder/statistics_during_period", start_time: fetchStart.toISOString(),
        end_time: end.toISOString(), statistic_ids: [s.entity], period: s.statistics.period || "hour" });
      let last = null;
      const type = s.statistics.type || "mean";
      const half = { "5minute": 150000, hour: 1800000, day: 43200000, week: 259200000 };
      data = (res?.[s.entity] || []).map((item) => {
        let v;
        [last, v] = this._fill(item[type], last);
        const st = new Date(item.start).getTime();
        let t;
        if (!s.statistics.align || s.statistics.align === "middle") t = st + (half[s.statistics.period || "hour"] ?? 1296000000);
        else if (s.statistics.align === "start") t = st;
        else t = new Date(item.end).getTime();
        return [t, Number.isNaN(v) ? null : v];
      });
    } else {
      const fetchStart = new Date(startHistory.getTime() + (s.group_by.func !== "raw" ? 0 : -1));
      const url = `history/period/${fetchStart.toISOString()}?filter_entity_id=${s.entity}&end_time=${end.toISOString()}&significant_changes_only=0`;
      const res = await hass.callApi("GET", url);
      let last = null;
      data = (res?.[0] || []).map((item) => {
        let raw = s.attribute ? item.attributes?.[s.attribute] ?? null : item.state;
        let v;
        [last, v] = this._fill(raw, last);
        const t = new Date(s.attribute ? item.last_updated : item.last_changed).getTime();
        return [t, Number.isNaN(v) ? null : v];
      });
    }
    if (!data.length) { this.history = []; return; }
    if (s.group_by.func !== "raw") {
      const res = this._bucket(data, startHistory.getTime(), end.getTime()).map((b) => [b.t, AGG[s.group_by.func](b.data)]);
      if ([undefined, "line", "area"].includes(s.type)) while (res.length && res[0][1] === null) res.shift();
      this.history = res;
    } else {
      this.history = data;
    }
  }

  _fill(raw, last) {
    let v = parseFloat(raw);
    v = Number.isNaN(v) ? null : v;
    if (v === null) {
      if (this.serie.fill_raw === "zero") v = 0;
      else if (this.serie.fill_raw === "last") v = last;
    } else {
      last = v;
    }
    return [last, v];
  }

  _bucket(data, start, end) {
    const step = this.groupMs;
    const times = [];
    for (let t = end; t >= start; t -= step) times.push(t);
    times.reverse();
    const buckets = times.map((t) => ({ t, data: [] }));
    for (const entry of data) {
      for (let i = 1; i < buckets.length; i++) {
        if (buckets[i].t > entry[0]) {
          if (entry[0] >= buckets[i - 1].t) buckets[i - 1].data.push(entry);
          break;
        }
      }
    }
    let lastVal = null;
    const now = Date.now();
    const fill = this.serie.group_by.fill;
    buckets.forEach((b) => {
      if (!b.data.length) {
        if (fill === "last" && (b.t <= now || this.serie.data_generator)) b.data[0] = [b.t, lastVal];
        else if (fill === "zero" && (b.t <= now || this.serie.data_generator)) b.data[0] = [b.t, 0];
        else if (fill === "null") b.data[0] = [b.t, null];
      } else {
        lastVal = b.data[b.data.length - 1][1];
      }
    });
    buckets.shift();
    buckets.pop();
    while (buckets.length && (!buckets[buckets.length - 1].data.length ||
      (buckets[buckets.length - 1].data.length === 1 && buckets[buckets.length - 1].data[0][1] === null))) buckets.pop();
    return buckets;
  }
}

const GRAPH_CSS = `
  :host { display: block; }
  ha-card { overflow: hidden; position: relative; }
  .wrapper { display: grid; grid-template-areas: 'header' 'graph'; grid-template-columns: 1fr; grid-template-rows: min-content 1fr; }
  #graph-wrapper { height: 100%; grid-area: graph; }
  svg:not(:root) { overflow: visible !important; }
  #header { padding: 8px 16px 0px; grid-area: header; }
  #header__title { position: relative; color: var(--secondary-text-color); font-size: 16px; font-weight: 500; overflow: hidden;
    white-space: nowrap; text-overflow: ellipsis; padding-bottom: 5px; }
  #header__title.disabled { pointer-events: none; }
`;


// Diagrammens CSS, samma regler som apexcharts-card 2.1.2 använder (ApexCharts egen CSS anpassad till Home Assistant).
// Från apexcharts-card, MIT-licens, Copyright (c) 2020 Jérôme Wiedemann. Se vendor/apexcharts-card.LICENSE.
const APEX_CSS = `
  /* Apex Charts Default CSS */
  .apexcharts-canvas {
    position: relative;
    user-select: none;
    /* cannot give overflow: hidden as it will crop tooltips which overflow outside chart area */
  }

  /* scrollbar is not visible by default for legend, hence forcing the visibility */
  .apexcharts-canvas ::-webkit-scrollbar {
    -webkit-appearance: none;
    width: 6px;
  }

  .apexcharts-canvas ::-webkit-scrollbar-thumb {
    border-radius: 4px;
    background-color: rgba(0, 0, 0, 0.5);
    box-shadow: 0 0 1px rgba(255, 255, 255, 0.5);
    -webkit-box-shadow: 0 0 1px rgba(255, 255, 255, 0.5);
  }

  .apexcharts-inner {
    position: relative;
  }

  .apexcharts-text tspan {
    font-family: inherit;
  }

  .legend-mouseover-inactive {
    transition: 0.15s ease all;
    opacity: 0.2;
  }

  .apexcharts-series-collapsed {
    opacity: 0;
  }

  .apexcharts-tooltip {
    border-radius: 5px;
    box-shadow: 2px 2px 6px -4px #999;
    cursor: default;
    font-size: 14px;
    left: 62px;
    opacity: 0;
    pointer-events: none;
    position: absolute;
    top: 20px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    white-space: nowrap;
    z-index: 12;
    transition: 0.15s ease all;
  }

  .apexcharts-tooltip.apexcharts-active {
    opacity: 0.96;
    transition: 0.15s ease all;
  }

  .apexcharts-tooltip.apexcharts-theme-light {
    border: 1px solid #e3e3e3;
    background: var(--card-background-color);
  }

  .apexcharts-tooltip.apexcharts-theme-dark {
    color: #fff;
    background: rgba(30, 30, 30, 0.8);
  }

  .apexcharts-tooltip * {
    font-family: inherit;
  }

  .apexcharts-tooltip-title {
    padding: 6px;
    font-size: 15px;
    margin-bottom: 4px;
  }

  .apexcharts-tooltip.apexcharts-theme-light .apexcharts-tooltip-title {
    background: var(--primary-background-color);
    border-bottom: 1px solid #ddd;
  }

  .apexcharts-tooltip.apexcharts-theme-dark .apexcharts-tooltip-title {
    background: rgba(0, 0, 0, 0.7);
    border-bottom: 1px solid #333;
  }

  .apexcharts-tooltip-text-value,
  .apexcharts-tooltip-text-z-value {
    display: inline-block;
    font-weight: 600;
    margin-left: 5px;
  }

  .apexcharts-tooltip-text-z-label:empty,
  .apexcharts-tooltip-text-z-value:empty {
    display: none;
  }

  .apexcharts-tooltip-text-value,
  .apexcharts-tooltip-text-z-value {
    font-weight: 600;
  }

  .apexcharts-tooltip-marker {
    width: 12px;
    height: 12px;
    position: relative;
    top: 0px;
    margin-right: 10px;
    border-radius: 50%;
  }

  .apexcharts-tooltip-series-group {
    padding: 0 10px;
    display: none;
    text-align: left;
    justify-content: left;
    align-items: center;
  }

  .apexcharts-tooltip-series-group.apexcharts-active .apexcharts-tooltip-marker {
    opacity: 1;
  }

  .apexcharts-tooltip-series-group.apexcharts-active,
  .apexcharts-tooltip-series-group:last-child {
    padding-bottom: 4px;
  }

  .apexcharts-tooltip-series-group-hidden {
    opacity: 0;
    height: 0;
    line-height: 0;
    padding: 0 !important;
  }

  .apexcharts-tooltip-y-group {
    padding: 6px 0 5px;
  }

  .apexcharts-tooltip-candlestick {
    padding: 4px 8px;
  }

  .apexcharts-tooltip-candlestick > div {
    margin: 4px 0;
  }

  .apexcharts-tooltip-candlestick span.value {
    font-weight: bold;
  }

  .apexcharts-tooltip-rangebar {
    padding: 5px 8px;
  }

  .apexcharts-tooltip-rangebar .category {
    font-weight: 600;
    color: #777;
  }

  .apexcharts-tooltip-rangebar .series-name {
    font-weight: bold;
    display: block;
    margin-bottom: 5px;
  }

  .apexcharts-xaxistooltip {
    opacity: 0;
    padding: 9px 10px;
    pointer-events: none;
    color: var(--primary-text-color);
    font-size: 13px;
    text-align: center;
    border-radius: 2px;
    position: absolute;
    z-index: 10;
    background: var(--card-background-color);
    border: 1px solid #90a4ae;
    transition: 0.15s ease all;
  }

  .apexcharts-xaxistooltip.apexcharts-theme-dark {
    background: rgba(0, 0, 0, 0.7);
    border: 1px solid rgba(0, 0, 0, 0.5);
    color: #fff;
  }

  .apexcharts-xaxistooltip:after,
  .apexcharts-xaxistooltip:before {
    left: 50%;
    border: solid transparent;
    content: ' ';
    height: 0;
    width: 0;
    position: absolute;
    pointer-events: none;
  }

  .apexcharts-xaxistooltip:after {
    border-color: rgba(236, 239, 241, 0);
    border-width: 6px;
    margin-left: -6px;
  }

  .apexcharts-xaxistooltip:before {
    border-color: rgba(144, 164, 174, 0);
    border-width: 7px;
    margin-left: -7px;
  }

  .apexcharts-xaxistooltip-bottom:after,
  .apexcharts-xaxistooltip-bottom:before {
    bottom: 100%;
  }

  .apexcharts-xaxistooltip-top:after,
  .apexcharts-xaxistooltip-top:before {
    top: 100%;
  }

  .apexcharts-xaxistooltip-bottom:after {
    border-bottom-color: #eceff1;
  }

  .apexcharts-xaxistooltip-bottom:before {
    border-bottom-color: #90a4ae;
  }

  .apexcharts-xaxistooltip-bottom.apexcharts-theme-dark:after {
    border-bottom-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-xaxistooltip-bottom.apexcharts-theme-dark:before {
    border-bottom-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-xaxistooltip-top:after {
    border-top-color: #eceff1;
  }

  .apexcharts-xaxistooltip-top:before {
    border-top-color: #90a4ae;
  }

  .apexcharts-xaxistooltip-top.apexcharts-theme-dark:after {
    border-top-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-xaxistooltip-top.apexcharts-theme-dark:before {
    border-top-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-xaxistooltip.apexcharts-active {
    opacity: 1;
    transition: 0.15s ease all;
  }

  .apexcharts-yaxistooltip {
    opacity: 0;
    padding: 4px 10px;
    pointer-events: none;
    color: var(--primary-text-color);
    font-size: 13px;
    text-align: center;
    border-radius: 2px;
    position: absolute;
    z-index: 10;
    background: var(--card-background-color);
    border: 1px solid #90a4ae;
  }

  .apexcharts-yaxistooltip.apexcharts-theme-dark {
    background: rgba(0, 0, 0, 0.7);
    border: 1px solid rgba(0, 0, 0, 0.5);
    color: #fff;
  }

  .apexcharts-yaxistooltip:after,
  .apexcharts-yaxistooltip:before {
    top: 50%;
    border: solid transparent;
    content: ' ';
    height: 0;
    width: 0;
    position: absolute;
    pointer-events: none;
  }

  .apexcharts-yaxistooltip:after {
    border-color: rgba(236, 239, 241, 0);
    border-width: 6px;
    margin-top: -6px;
  }

  .apexcharts-yaxistooltip:before {
    border-color: rgba(144, 164, 174, 0);
    border-width: 7px;
    margin-top: -7px;
  }

  .apexcharts-yaxistooltip-left:after,
  .apexcharts-yaxistooltip-left:before {
    left: 100%;
  }

  .apexcharts-yaxistooltip-right:after,
  .apexcharts-yaxistooltip-right:before {
    right: 100%;
  }

  .apexcharts-yaxistooltip-left:after {
    border-left-color: #eceff1;
  }

  .apexcharts-yaxistooltip-left:before {
    border-left-color: #90a4ae;
  }

  .apexcharts-yaxistooltip-left.apexcharts-theme-dark:after {
    border-left-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-yaxistooltip-left.apexcharts-theme-dark:before {
    border-left-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-yaxistooltip-right:after {
    border-right-color: #eceff1;
  }

  .apexcharts-yaxistooltip-right:before {
    border-right-color: #90a4ae;
  }

  .apexcharts-yaxistooltip-right.apexcharts-theme-dark:after {
    border-right-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-yaxistooltip-right.apexcharts-theme-dark:before {
    border-right-color: rgba(0, 0, 0, 0.5);
  }

  .apexcharts-yaxistooltip.apexcharts-active {
    opacity: 1;
  }

  .apexcharts-yaxistooltip-hidden {
    display: none;
  }

  .apexcharts-xcrosshairs,
  .apexcharts-ycrosshairs {
    pointer-events: none;
    opacity: 0;
    transition: 0.15s ease all;
  }

  .apexcharts-xcrosshairs.apexcharts-active,
  .apexcharts-ycrosshairs.apexcharts-active {
    opacity: 1;
    transition: 0.15s ease all;
  }

  .apexcharts-ycrosshairs-hidden {
    opacity: 0;
  }

  .apexcharts-selection-rect {
    cursor: move;
  }

  .svg_select_boundingRect,
  .svg_select_points_rot {
    pointer-events: none;
    opacity: 0;
    visibility: hidden;
  }
  .apexcharts-selection-rect + g .svg_select_boundingRect,
  .apexcharts-selection-rect + g .svg_select_points_rot {
    opacity: 0;
    visibility: hidden;
  }

  .apexcharts-selection-rect + g .svg_select_points_l,
  .apexcharts-selection-rect + g .svg_select_points_r {
    cursor: ew-resize;
    opacity: 1;
    visibility: visible;
  }

  .svg_select_points {
    fill: #efefef;
    stroke: #333;
    rx: 2;
  }

  .apexcharts-svg.apexcharts-zoomable.hovering-zoom {
    cursor: crosshair;
  }

  .apexcharts-svg.apexcharts-zoomable.hovering-pan {
    cursor: move;
  }

  .apexcharts-zoom-icon,
  .apexcharts-zoomin-icon,
  .apexcharts-zoomout-icon,
  .apexcharts-reset-icon,
  .apexcharts-pan-icon,
  .apexcharts-selection-icon,
  .apexcharts-menu-icon,
  .apexcharts-toolbar-custom-icon {
    cursor: pointer;
    width: 20px;
    height: 20px;
    line-height: 24px;
    color: var(--primary-text-color);
    text-align: center;
  }

  .apexcharts-zoom-icon svg,
  .apexcharts-zoomin-icon svg,
  .apexcharts-zoomout-icon svg,
  .apexcharts-reset-icon svg,
  .apexcharts-menu-icon svg {
    fill: var(--primary-text-color);
  }

  .apexcharts-selection-icon svg {
    fill: #444;
    transform: scale(0.76);
  }

  .apexcharts-theme-dark .apexcharts-zoom-icon svg,
  .apexcharts-theme-dark .apexcharts-zoomin-icon svg,
  .apexcharts-theme-dark .apexcharts-zoomout-icon svg,
  .apexcharts-theme-dark .apexcharts-reset-icon svg,
  .apexcharts-theme-dark .apexcharts-pan-icon svg,
  .apexcharts-theme-dark .apexcharts-selection-icon svg,
  .apexcharts-theme-dark .apexcharts-menu-icon svg,
  .apexcharts-theme-dark .apexcharts-toolbar-custom-icon svg {
    fill: #f3f4f5;
  }

  .apexcharts-canvas .apexcharts-zoom-icon.apexcharts-selected svg,
  .apexcharts-canvas .apexcharts-selection-icon.apexcharts-selected svg,
  .apexcharts-canvas .apexcharts-reset-zoom-icon.apexcharts-selected svg {
    fill: var(--primary-color);
  }

  .apexcharts-theme-light .apexcharts-selection-icon:not(.apexcharts-selected):hover svg,
  .apexcharts-theme-light .apexcharts-zoom-icon:not(.apexcharts-selected):hover svg,
  .apexcharts-theme-light .apexcharts-zoomin-icon:hover svg,
  .apexcharts-theme-light .apexcharts-zoomout-icon:hover svg,
  .apexcharts-theme-light .apexcharts-reset-icon:hover svg,
  .apexcharts-theme-light .apexcharts-menu-icon:hover svg {
    fill: var(--primary-color);
  }

  .apexcharts-selection-icon,
  .apexcharts-menu-icon {
    position: relative;
  }

  .apexcharts-reset-icon {
    margin-left: 5px;
  }

  .apexcharts-zoom-icon,
  .apexcharts-reset-icon,
  .apexcharts-menu-icon {
    transform: scale(0.85);
  }

  .apexcharts-zoomin-icon,
  .apexcharts-zoomout-icon {
    transform: scale(0.7);
  }

  .apexcharts-zoomout-icon {
    margin-right: 3px;
  }

  .apexcharts-pan-icon {
    transform: scale(0.62);
    position: relative;
    left: 1px;
    top: 0px;
  }

  .apexcharts-pan-icon svg {
    fill: var(--primary-text-color);
    stroke: rgba(0, 0, 0, 0);
    stroke-width: 2;
  }

  .apexcharts-pan-icon.apexcharts-selected svg {
    fill: var(--primary-color);
  }

  .apexcharts-pan-icon:not(.apexcharts-selected):hover svg {
    stroke: var(--primary-color);
  }

  .apexcharts-toolbar {
    position: absolute;
    z-index: 11;
    max-width: 176px;
    text-align: right;
    border-radius: 3px;
    padding: 0px 6px 2px 6px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    opacity: 0.5;
  }

  .apexcharts-menu {
    background: var(--primary-background-color);
    position: absolute;
    top: 100%;
    border: 1px solid #ddd;
    border-radius: 3px;
    padding: 3px;
    right: 10px;
    opacity: 0;
    min-width: 110px;
    transition: 0.15s ease all;
    pointer-events: none;
  }

  .apexcharts-menu.apexcharts-menu-open {
    opacity: 1;
    pointer-events: all;
    transition: 0.15s ease all;
  }

  .apexcharts-menu-item {
    padding: 6px 7px;
    font-size: 12px;
    cursor: pointer;
  }

  .apexcharts-theme-light .apexcharts-menu-item:hover {
    background: var(--primary-color);
  }

  .apexcharts-theme-dark .apexcharts-menu {
    background: rgba(0, 0, 0, 0.7);
    color: #fff;
  }

  @media screen and (min-width: 768px) {
    .apexcharts-canvas:hover .apexcharts-toolbar {
      opacity: 1;
    }
  }

  .apexcharts-datalabel.apexcharts-element-hidden {
    opacity: 0;
  }

  .apexcharts-pie-label,
  .apexcharts-datalabels,
  .apexcharts-datalabel,
  .apexcharts-datalabel-label,
  .apexcharts-datalabel-value {
    cursor: default;
    pointer-events: none;
  }

  .apexcharts-pie-label-delay {
    opacity: 0;
    animation-name: opaque;
    animation-duration: 0.3s;
    animation-fill-mode: forwards;
    animation-timing-function: ease;
  }

  .apexcharts-canvas .apexcharts-element-hidden {
    opacity: 0;
  }

  .apexcharts-hide .apexcharts-series-points {
    opacity: 0;
  }

  .apexcharts-gridline,
  .apexcharts-annotation-rect,
  .apexcharts-tooltip .apexcharts-marker,
  .apexcharts-area-series .apexcharts-area,
  .apexcharts-line,
  .apexcharts-zoom-rect,
  .apexcharts-toolbar svg,
  .apexcharts-area-series .apexcharts-series-markers .apexcharts-marker.no-pointer-events,
  .apexcharts-line-series .apexcharts-series-markers .apexcharts-marker.no-pointer-events,
  .apexcharts-radar-series path,
  .apexcharts-radar-series polygon {
    pointer-events: none;
  }

  /* markers */

  .apexcharts-marker {
    transition: 0.15s ease all;
  }

  @keyframes opaque {
    0% {
      opacity: 0;
    }
    100% {
      opacity: 1;
    }
  }

  /* Resize generated styles */

  @keyframes resizeanim {
    from {
      opacity: 0;
    }
    to {
      opacity: 0;
    }
  }

  .resize-triggers {
    animation: 1ms resizeanim;
    visibility: hidden;
    opacity: 0;
  }

  .resize-triggers,
  .resize-triggers > div,
  .contract-trigger:before {
    content: ' ';
    display: block;
    position: absolute;
    top: 0;
    left: 0;
    height: 100%;
    width: 100%;
    overflow: hidden;
  }

  .resize-triggers > div {
    background: #eee;
    overflow: auto;
  }

  .contract-trigger:before {
    width: 200%;
    height: 200%;
  }

  /* spinner */
  #spinner-wrapper {
    position: absolute;
    top: 5px;
    right: 5px;
    height: 20px;
    width: 20px;
    opacity: 0.5;
  }

  #spinner {
    position: relative;
  }

  .lds-ring,
  .lds-ring div {
    box-sizing: border-box;
  }
  .lds-ring {
    display: inline-block;
    position: relative;
    width: 20px;
    height: 20px;
  }
  .lds-ring div {
    box-sizing: border-box;
    display: block;
    position: absolute;
    width: 16px;
    height: 16px;
    margin: 2px;
    border: 2px solid var(--primary-text-color);
    border-radius: 50%;
    animation: lds-ring 1.2s cubic-bezier(0.5, 0, 0.5, 1) infinite;
    border-color: var(--primary-text-color) transparent transparent transparent;
  }
  .lds-ring div:nth-child(1) {
    animation-delay: -0.45s;
  }
  .lds-ring div:nth-child(2) {
    animation-delay: -0.3s;
  }
  .lds-ring div:nth-child(3) {
    animation-delay: -0.15s;
  }
  @keyframes lds-ring {
    0% {
      transform: rotate(0deg);
    }
    100% {
      transform: rotate(360deg);
    }
  }

`;

class AxosGraphCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }

  setConfig(external) {
    let c = JSON.parse(JSON.stringify(external));
    if (c.all_series_config) {
      c.series = (c.series || []).map((serie) => mergeConfig(JSON.parse(JSON.stringify(c.all_series_config)), serie));
    }
    this._interval = c.update_interval ? duration(c.update_interval) : undefined;
    this._graphSpan = c.graph_span ? duration(c.graph_span) : 86400000;
    this._offset = c.span?.offset ? duration(c.span.offset) : 0;
    this._updateDelay = c.update_delay ? duration(c.update_delay) : 1500;
    c = mergeApex({ graph_span: "24h", show: { loading: true } }, c);
    const headerColors = [];
    c.series.forEach((serie, i) => {
      serie.index = i;
      headerColors[i] = serie.color || DEFAULT_COLORS[i % DEFAULT_COLORS.length];
      serie.fill_raw = serie.fill_raw || "null";
      serie.extend_to = serie.extend_to !== undefined ? serie.extend_to : "end";
      serie.type = c.chart_type ? undefined : serie.type || "line";
      serie.group_by = { duration: "1h", func: "raw", fill: "last", ...(serie.group_by || {}) };
      const show = serie.show || {};
      serie.show = { ...SERIES_DEFAULTS, ...show };
      if (show.in_header === undefined) serie.show.in_header = !serie.show.in_chart && show.in_brush ? false : true;
    });
    this._series = c.series.map((serie) => (serie.entity ? new GraphSeries(serie, this._graphSpan) : undefined));
    c.series_in_graph = c.series.filter((s) => s.show.in_chart);
    this._colors = c.series.filter((s) => s.show.in_chart).map((s) => headerColors[s.index]);
    this._yaxis = undefined;
    if (c.yaxis) {
      const ya = this._yAxisConfig(c);
      c.apex_config = c.apex_config || {};
      c.apex_config.yaxis = ya;
    }
    this._config = c;
    this._reset();
  }

  _yAxisConfig(c) {
    const burned = [];
    this._yaxis = JSON.parse(JSON.stringify(c.yaxis));
    const minMax = (v) => {
      if (typeof v === "number") return [v, "fixed"];
      if (v === undefined || v === "auto") return [undefined, "auto"];
      const m = String(v).match(/[+-]?\d+(\.\d+)?/g);
      const f = m ? parseFloat(m[0]) : undefined;
      if (String(v).startsWith("~")) return [f, "soft"];
      if (String(v).startsWith("|") && String(v).endsWith("|")) return [f, "absolute"];
      return [undefined, "auto"];
    };
    const out = c.series_in_graph.map((serie, si) => {
      const idx = c.yaxis.length !== 1 ? c.yaxis.findIndex((y) => y.id === serie.yaxis_id) : 0;
      const src = c.yaxis[idx];
      let y = JSON.parse(JSON.stringify(src));
      delete y.apex_config;
      delete y.decimals;
      y.decimalsInFloat = src.decimals === undefined ? 1 : src.decimals;
      (this._yaxis[idx].series_id = this._yaxis[idx].series_id || []).push(si);
      if (src.apex_config) { y = mergeApex(y, JSON.parse(JSON.stringify(src.apex_config))); delete y.apex_config; }
      if (typeof y.min !== "number") delete y.min;
      if (typeof y.max !== "number") delete y.max;
      if (burned[idx]) y.show = false;
      else { y.show = src.show === undefined ? true : src.show; burned[idx] = true; }
      delete y.id;
      return y;
    });
    this._yaxis.forEach((y) => { [y.min, y.min_type] = minMax(y.min); [y.max, y.max_type] = minMax(y.max); });
    return out;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    let changed = false;
    this._config.series.forEach((serie, i) => {
      const st = hass.states[serie.entity];
      if (st && this._entities?.[i] !== st) { (this._entities = this._entities || [])[i] = st; changed = true; }
    });
    if (!this._chart && this.isConnected) this._initialLoad();
    if (changed && this._chart && !this._updating && !this._interval) {
      if (!this._dataLoaded) this._firstData();
      else { this._updating = true; setTimeout(() => this._updateData(), this._updateDelay); }
    }
  }

  connectedCallback() {
    if (this._config && this._hass && !this._chart) this._initialLoad();
    if (this._interval) {
      clearInterval(this._timer);
      this._timer = setInterval(() => this._tick(), this._interval);
      requestAnimationFrame(() => this._tick());
    }
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    this._updating = false;
  }

  getCardSize() {
    return 3;
  }

  _tick() {
    if (!this._updating && this._hass && this._chart) { this._updating = true; this._updateData(); }
  }

  _reset() {
    if (this._chart) { this._chart.destroy(); this._chart = undefined; }
    this._dataLoaded = false;
    this._updating = false;
    this._render();
    if (this._hass && this.isConnected) this._initialLoad();
  }

  _render() {
    const c = this._config;
    const h = c.header || {};
    const title = h.show && (h.show_states || !h.standard_format) && !h.standard_format && h.title
      ? `<div id="header"><div id="header__title" class="disabled"><span></span></div></div>` : (h.show ? `<div id="header"></div>` : "");
    this.shadowRoot.innerHTML = `<style>${GRAPH_CSS}${APEX_CSS}</style><style id="mod"></style>
      <ha-card><div id="spinner-wrapper"><div id="spinner"><div></div><div></div><div></div><div></div></div></div>
      <div class="wrapper with-header">${title}<div id="graph-wrapper"><div id="graph"></div></div></div></ha-card>`;
    const span = this.shadowRoot.querySelector("#header__title span");
    if (span) span.textContent = h.title;
    if (h.standard_format && h.title) this.shadowRoot.querySelector("ha-card").setAttribute("header", h.title);
    this.shadowRoot.getElementById("mod").textContent = c.style || "";
  }

  _spinner(on) {
    const el = this.shadowRoot.getElementById("spinner");
    if (el) el.className = this._config.show?.loading && on ? "lds-ring" : "";
  }

  async _initialLoad() {
    if (this._loading || this._chart) return;
    this._loading = true;
    this._spinner(true);
    const { ApexCharts, locales } = await loadApex();
    this._loading = false;
    const graph = this.shadowRoot.getElementById("graph");
    if (!graph || this._chart) return;
    this._chart = new ApexCharts(graph, this._layout(locales));
    this._chart.render();
    this._firstData();
  }

  _firstData() {
    if (this._updating || this._dataLoaded || !this._chart || !this._hass) return;
    this._dataLoaded = true;
    this._updating = true;
    this._updateData();
  }

  _name(serie) {
    const st = this._hass?.states[serie.entity];
    return (serie.name || st?.attributes?.friendly_name || serie.entity || "") +
      (serie.show?.offset_in_name && serie.offset ? ` (${serie.offset})` : "");
  }

  _uom(serie) {
    return serie.unit || this._hass?.states[serie.entity]?.attributes?.unit_of_measurement || "";
  }

  _layout(locales) {
    const c = this._config;
    const hass = this._hass;
    const series = c.series_in_graph;
    const lang = c.locale || hass?.language;
    const timeseries = [undefined, "line", "scatter"].includes(c.chart_type);
    const h12 = is12Hour(hass);
    const card = this;
    const def = {
      chart: {
        locales: [(c.locale && locales[c.locale]) || (hass?.language && locales[hass.language]) || locales.en],
        defaultLocale: (c.locale && locales[c.locale] && c.locale) || (hass?.language && locales[hass.language] && hass.language) || "en",
        type: c.chart_type || "line",
        stacked: c.stacked,
        foreColor: "var(--primary-text-color)",
        width: "100%",
        zoom: { enabled: false },
        toolbar: { show: false },
      },
      grid: { strokeDashArray: 3 },
      fill: {
        opacity: series.map((s) => (s.opacity !== undefined ? s.opacity : s.type === "area" ? AREA_OPACITY : 1)),
        type: c.apex_config?.fill?.type || "solid",
      },
      series: timeseries ? series.map((s) => ({ name: this._name(s), group: c.stacked && s.type === "column" ? s.stack_group : undefined, type: s.type, data: [] })) : [],
      labels: timeseries ? [] : series.map((s) => this._name(s)),
      xaxis: timeseries ? {
        type: "datetime",
        labels: { datetimeUTC: false, datetimeFormatter: { year: "yyyy", month: "MMM 'yy", day: "dd MMM",
          hour: h12 ? "hh:mm tt" : "HH:mm", minute: h12 ? "hh:mm:ss tt" : "HH:mm:ss" } },
      } : {},
      yaxis: Array.isArray(c.apex_config?.yaxis) || c.yaxis ? undefined : { decimalsInFloat: 1 },
      tooltip: {
        x: { formatter: c.apex_config?.tooltip?.x?.format ? undefined : (val) => {
          const withDate = !(this._graphSpan < 86400000 && !c.span?.offset);
          return new Intl.DateTimeFormat(lang || "en", { ...(withDate ? { year: "numeric", month: "short", day: "numeric" } : {}),
            hour: "numeric", minute: "numeric", second: "numeric", ...(h12 ? { hour12: true } : { hourCycle: "h23" }) }).format(val);
        } },
        y: { formatter: (value, opts) => {
          const s = series[opts.seriesIndex];
          let v = s?.invert && value ? -value : value;
          v = formatNumber(v, card._hass, s.float_precision);
          return [`<strong>${v} ${card._uom(s)}</strong>`];
        } },
      },
      dataLabels: {
        enabled: !timeseries || series.some((s) => s.show.datalabels),
        enabledOnSeries: series.flatMap((s, i) => (s.show.datalabels ? [i] : [])),
        formatter: (value, opts) => {
          const s = series[opts.seriesIndex];
          if (s.show.datalabels === "total") return formatNumber(opts.w.globals.stackedSeriesTotals[opts.dataPointIndex], card._hass, s.float_precision);
          if (value === null) return undefined;
          return formatNumber(s.invert && value ? -value : value, card._hass, s.float_precision);
        },
      },
      plotOptions: { radialBar: {} },
      legend: {
        position: "bottom",
        show: true,
        formatter: (_n, opts) => {
          const s = series[opts.seriesIndex];
          const name = card._name(s);
          if (!s.show.in_legend) return [];
          if (!s.show.legend_value) return [name];
          let value = timeseries ? opts.w.globals.series[opts.seriesIndex].slice(-1)[0] : opts.w.globals.series[opts.seriesIndex];
          if (s.invert && value) value = -value;
          value = formatNumber(value, card._hass, s.float_precision);
          const uom = card._uom(s);
          return [name + ":", value === undefined || value === null ? `<strong>N/A ${uom}</strong>` : `<strong>${value} ${uom}</strong>`];
        },
        markers: { size: series.map((s) => (s.show.in_legend ? 6 : 0)) },
      },
      stroke: {
        curve: series.map((s) => s.curve || "smooth"),
        lineCap: c.chart_type === "radialBar" ? "round" : "butt",
        colors: c.chart_type === "pie" || c.chart_type === "donut" ? ["var(--card-background-color)"] : undefined,
        width: c.chart_type !== undefined && c.chart_type !== "line"
          ? (c.apex_config?.stroke?.width === undefined ? 3 : c.apex_config.stroke.width)
          : series.map((s) => (s.stroke_width !== undefined ? s.stroke_width : [undefined, "line", "area"].includes(s.type) ? 5 : 0)),
        dashArray: series.map((s) => s.stroke_dash),
      },
      markers: { showNullDataPoints: false },
      noData: { text: "Loading..." },
    };
    return c.apex_config ? mergeApex(def, evalApexConfig(c.apex_config)) : def;
  }

  _spanDates() {
    let end = new Date();
    let start = new Date(end.getTime() - this._graphSpan + 1);
    const span = this._config.span;
    if (span?.start) {
      start = startOf(new Date(), span.start);
      end = new Date(start.getTime() + this._graphSpan);
    } else if (span?.end) {
      end = new Date(endOf(new Date(), span.end).getTime() + 1);
      start = new Date(end.getTime() - this._graphSpan + 1);
    }
    if (this._offset) {
      end = new Date(end.getTime() + this._offset);
      start = new Date(start.getTime() + this._offset);
    }
    return { start, end };
  }

  _endOfChart(end) {
    const series = this._config.series_in_graph;
    const onlyGroup = series.length > 0 && series.every((s) => s.group_by.func !== "raw");
    let off = 0;
    if (onlyGroup) off = Math.min(...series.map((s) => duration(s.group_by.duration)));
    return end.getTime() - off;
  }

  async _updateData() {
    const c = this._config;
    if (!c || !this._chart || !this._series) { this._updating = false; return; }
    this._spinner(true);
    const { start, end } = this._spanDates();
    const now = new Date();
    try {
      await Promise.all(this._series.map((g) => g && g.update(this._hass, start, end)));
      const data = { series: [] };
      this._series.forEach((g, i) => {
        if (!g) return;
        const serie = c.series[i];
        if (!serie.show.in_chart) return;
        if (!g.history.length) { data.series.push({ data: [] }); return; }
        let points = [...g.history];
        if (serie.type !== "column" && serie.extend_to) {
          const last = points[points.length - 1];
          if (serie.extend_to === "end" && last[0] < end.getTime()) points.push([end.getTime(), last[1]]);
          else if (serie.extend_to === "now" && last[0] < now.getTime()) points.push([now.getTime(), last[1]]);
        }
        if (serie.invert) points = points.map((p) => (p[1] === null ? p : [p[0], -p[1]]));
        data.series.push({ data: points });
      });
      data.annotations = this._annotations(now);
      if (this._yaxis) data.yaxis = this._autoMinMax(start, end);
      data.xaxis = { min: start.getTime(), max: this._endOfChart(end) };
      data.colors = this._colors.map(hexColor);
      this._chart.updateOptions(data, false, false);
    } catch (e) {
      console.error("AXOS-diagram:", e);
    }
    this._spinner(false);
    this._updating = false;
  }

  _annotations(now) {
    const n = this._config.now;
    if (!n?.show) return {};
    const color = hexColor(n.color || "var(--primary-color)");
    return { xaxis: [{ x: now.getTime(), strokeDashArray: 3, label: { text: n.label, borderColor: color,
      style: { color: textColorFor(color), background: color } }, borderColor: color }] };
  }

  _autoMinMax(start, end) {
    const c = this._config;
    this._yaxis.forEach((y) => {
      if (y.min_type === "fixed" && y.max_type === "fixed") return;
      let min = null, max = null;
      (y.series_id || []).forEach((sid) => {
        const g = this._series[c.series_in_graph[sid].index];
        const mm = g?.minMaxForYAxis(start.getTime(), end.getTime());
        if (!mm) return;
        let { min: lo, max: hi } = mm;
        if (c.series_in_graph[sid].invert) { const a = lo; lo = hi === null ? lo : -hi; hi = a === null ? hi : -a; }
        if (min === null || (lo !== null && min > lo)) min = min === null ? lo : lo;
        if (max === null || (hi !== null && max < hi)) max = max === null ? hi : hi;
      });
      if (y.align_to !== undefined) {
        if (min !== null && y.min_type !== "fixed" && min % y.align_to !== 0) min = min >= 0 ? min - (min % y.align_to) : -(y.align_to + (min % y.align_to) - min);
        if (max !== null && y.max_type !== "fixed" && max % y.align_to !== 0) max = max >= 0 ? y.align_to - (max % y.align_to) + max : (max % y.align_to) - max;
      }
      const pick = (isMin, v, conf, type) => {
        if (type === "soft") return (isMin && v > conf) || (!isMin && v < conf) ? conf : v;
        if (type === "absolute") return v + conf;
        return v;
      };
      (y.series_id || []).forEach((sid) => {
        if (min !== null && y.min_type !== "fixed") c.apex_config.yaxis[sid].min = pick(true, min, y.min, y.min_type);
        if (max !== null && y.max_type !== "fixed") c.apex_config.yaxis[sid].max = pick(false, max, y.max, y.max_type);
      });
    });
    return c.apex_config.yaxis;
  }
}

customElements.get("axos-graph-card") || customElements.define("axos-graph-card", AxosGraphCard);
