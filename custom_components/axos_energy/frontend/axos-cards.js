/*
 * AXOS egna dashboard-kort. Följer med integrationen: inget att installera från HACS.
 *
 * Korten läser bara AXOS egna sensorer (och de sensorer du själv anger i axos-flow-card). De visar aldrig påhittade
 * siffror: saknas ett värde står det "–".
 *
 *   type: custom:axos-header-card     Logga, flikens namn, styrläge, väder och klocka
 *   type: custom:axos-flow-card       Huset: sol, hus, batteri och elnät just nu
 *   type: custom:axos-now-card        Vad AXOS gör just nu och nästa ändring
 *   type: custom:axos-plan-card       Planen som tidslista
 *   type: custom:axos-chart-card      Elpris, nätladdning och batterinivå i planen
 *   type: custom:axos-comparison-card Jämförelsen mellan system
 *   type: custom:axos-learned-card    Det viktigaste AXOS har lärt sig
 *   type: custom:axos-nav-card        Menyn längst ner
 *   type: custom:axos-kpi-card        Producerat och förbrukat idag, batteri och egen andel (historik)
 *   type: custom:axos-energy-card     Produktion och förbrukning per timme eller dygn, Dag/Vecka/Månad (historik)
 *   type: custom:axos-soc-card        Batterinivån bakåt i tiden (historik)
 *   type: custom:axos-power-card      Effekten de senaste timmarna (historik)
 *   type: custom:axos-feedback-card   Frågor och idéer: öppnar ett färdigt ärende på GitHub
 */
// Versionen kommer från adressen integrationen laddar kortet med (?v=...), så den stämmer alltid med manifest.json.
const AXOS_VERSION = (() => { try { return new URL(import.meta.url).searchParams.get("v") || "okänd"; } catch (e) { return "okänd"; } })();
const AXOS_REPO_URL = "https://github.com/753mhz-source/Axos-Energy";
// Stötta AXOS (Ko-fi). Tom = ingen knapp visas.
const AXOS_COFFEE_URL = "https://ko-fi.com/axosenergy";

const C = {
  bg: "#0a1620", card: "rgba(14,32,46,0.92)", line: "rgba(25,227,255,0.35)", cyan: "#19e3ff", green: "#3dff8f",
  yellow: "#ffd23f", purple: "#c77dff", pink: "#ff6ec7", orange: "#ff9f1c", text: "#e8f6ff", dim: "#8fb3c7", red: "#ff5d5d",
};
const MODES = {
  grid_charge: { label: "Laddar från nätet", color: C.orange },
  self_use: { label: "Self Use", color: C.green },
  hold: { label: "Håller nivån", color: C.yellow },
  feed_in: { label: "Säljer överskott", color: C.purple },
};
const BASE_CSS = `
  :host { display: block; max-width: 760px; margin-left: auto; margin-right: auto; }   /* datorskärm: samma bredd som mobilen, centrerat */
  .card { background: ${C.card}; border: 1px solid ${C.line}; border-radius: 18px; padding: 14px 16px;
          color: ${C.text}; font-family: var(--paper-font-body1_-_font-family, Roboto, "Segoe UI", sans-serif);
          box-shadow: 0 0 18px rgba(25,227,255,0.12), inset 0 0 22px rgba(25,227,255,0.04); }
  h2 { margin: 0 0 10px; font-size: 18px; font-weight: 600; display: flex; align-items: center; gap: 8px; }
  .dim { color: ${C.dim}; }
  .chip { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; border-radius: 999px; font-size: 12px;
          font-weight: 600; letter-spacing: .5px; border: 1px solid currentColor; }
  .chip .dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; box-shadow: 0 0 6px currentColor; }
  .row { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
  .big { font-size: 22px; font-weight: 700; }
  table { width: 100%; border-collapse: collapse; font-size: 14px; }
  td { padding: 5px 2px; border-top: 1px solid rgba(25,227,255,0.12); }
  .empty { color: ${C.dim}; font-style: italic; }
`;


/* ------------------------------------------------------------------------------------------------ språk */
// Korten och AXOS-dashboarden följer språket i Home Assistant-profilen. Flaggan i AXOS-huvudet växlar mellan två
// språk: profilens språk och engelska. Är profilen på engelska blir det andra språket landets språk (Inställningar →
// System → Allmänt → Land), om AXOS har det. Finns inget sådant blir det bara engelska.
// Frasböckerna (svenska → språket) hämtas från integrationen när de behövs: /axos_energy/i18n/<språk>.json.
// Texter som AXOS själv skriver i sensorerna (till exempel varför AXOS gör något) är på svenska.
const AXOS_LANGS = ["af", "ar", "bg", "bn", "bs", "ca", "cs", "cy", "da", "de", "el", "en", "en-GB", "eo", "es",
  "es-419", "et", "eu", "fa", "fi", "fr", "fy", "ga", "gl", "gsw", "he", "hi", "hr", "hu", "hy", "id", "is", "it",
  "ja", "ka", "ko", "lb", "lt", "lv", "mk", "ml", "nb", "nl", "nn", "pl", "pt", "pt-BR", "ro", "ru", "sk", "sl", "sq",
  "sr", "sr-Latn", "sv", "ta", "te", "th", "tr", "uk", "ur", "vi", "zh-Hans", "zh-Hant"];
const AXOS_COUNTRY_LANG = { SE: "sv", NO: "nb", DK: "da", FI: "fi", IS: "is", DE: "de", AT: "de", CH: "de", LI: "de",
  NL: "nl", BE: "nl", FR: "fr", LU: "lb", ES: "es", MX: "es-419", AR: "es-419", CO: "es-419", CL: "es-419", PE: "es-419",
  IT: "it", PT: "pt", BR: "pt-BR", PL: "pl", CZ: "cs", SK: "sk", HU: "hu", RO: "ro", BG: "bg", GR: "el", CY: "el",
  TR: "tr", RU: "ru", UA: "uk", EE: "et", LV: "lv", LT: "lt", SI: "sl", HR: "hr", RS: "sr", BA: "bs", MK: "mk",
  AL: "sq", CN: "zh-Hans", TW: "zh-Hant", HK: "zh-Hant", JP: "ja", KR: "ko", IL: "he", SA: "ar", AE: "ar", EG: "ar",
  MA: "ar", IR: "fa", IN: "hi", BD: "bn", PK: "ur", TH: "th", VN: "vi", ID: "id", GE: "ka", AM: "hy", ZA: "af" };
const AXOS_FLAGS = { sv: "🇸🇪", en: "🇬🇧", "en-GB": "🇬🇧", nb: "🇳🇴", nn: "🇳🇴", da: "🇩🇰", fi: "🇫🇮", is: "🇮🇸",
  de: "🇩🇪", gsw: "🇨🇭", nl: "🇳🇱", fy: "🇳🇱", fr: "🇫🇷", lb: "🇱🇺", es: "🇪🇸", "es-419": "🇲🇽", gl: "🇪🇸",
  it: "🇮🇹", pt: "🇵🇹", "pt-BR": "🇧🇷", pl: "🇵🇱", cs: "🇨🇿", sk: "🇸🇰", hu: "🇭🇺", ro: "🇷🇴", bg: "🇧🇬",
  el: "🇬🇷", tr: "🇹🇷", ru: "🇷🇺", uk: "🇺🇦", et: "🇪🇪", lv: "🇱🇻", lt: "🇱🇹", sl: "🇸🇮", hr: "🇭🇷", sr: "🇷🇸",
  "sr-Latn": "🇷🇸", bs: "🇧🇦", mk: "🇲🇰", sq: "🇦🇱", "zh-Hans": "🇨🇳", "zh-Hant": "🇹🇼", ja: "🇯🇵", ko: "🇰🇷",
  he: "🇮🇱", ar: "🇸🇦", fa: "🇮🇷", hi: "🇮🇳", bn: "🇧🇩", ta: "🇮🇳", te: "🇮🇳", ml: "🇮🇳", ur: "🇵🇰", th: "🇹🇭",
  vi: "🇻🇳", id: "🇮🇩", ka: "🇬🇪", hy: "🇦🇲", af: "🇿🇦", ga: "🇮🇪", cy: "🏴󠁧󠁢󠁷󠁬󠁳󠁿" };
const AXOS_LOCALES = { sv: "sv-SE", en: "en-GB", nb: "nb-NO", nn: "nn-NO", "zh-Hans": "zh-CN", "zh-Hant": "zh-TW",
  "sr-Latn": "sr-Latn-RS", gsw: "de-CH", "es-419": "es-419", "pt-BR": "pt-BR" };
let AXOS_LANG = null;
let AXOS_PAIR = null;
const AXOS_BOOKS = { sv: {} };

function axosNorm(code) {
  if (!code) return null;
  const c = String(code);
  const exact = AXOS_LANGS.find((l) => l.toLowerCase() === c.toLowerCase());
  if (exact) return exact;
  const base = c.split(/[-_]/)[0].toLowerCase();
  if (base === "zh") return /tw|hk|hant/i.test(c) ? "zh-Hant" : "zh-Hans";
  if (base === "no") return "nb";
  return AXOS_LANGS.find((l) => l.toLowerCase() === base) || null;
}
function axosPair(hass) {
  // [förstaspråk, andraspråk eller null]
  const primary = axosNorm(hass?.locale?.language || hass?.language) || "en";
  if (primary === "en" || primary === "en-GB") {
    const country = axosNorm(AXOS_COUNTRY_LANG[String(hass?.config?.country || "").toUpperCase()]);
    return [primary, country && country !== "en" && country !== "en-GB" ? country : null];
  }
  return [primary, "en"];
}
function axosLang(hass) {
  const cur = String(hass?.config?.currency || "").trim().toUpperCase();
  if (/^[A-Z]{3}$/.test(cur)) window.axosCurrency = cur;
  AXOS_PAIR = axosPair(hass);
  let saved = null;
  try { saved = localStorage.getItem("axos_lang"); } catch (e) { /* ingen lagring */ }
  return saved && AXOS_PAIR.includes(saved) ? saved : AXOS_PAIR[0];
}
function axosUseLang(lang) {
  AXOS_LANG = lang;
  window.axosLocale = AXOS_LOCALES[lang] || lang;
  if (!AXOS_BOOKS[lang]) {
    AXOS_BOOKS[lang] = null;                       // hämtas
    fetch(`/axos_energy/i18n/${lang}.json?v=${AXOS_VERSION}`).then((r) => r.ok ? r.json() : {})
      .then((book) => { AXOS_BOOKS[lang] = axosCompile(book); window.dispatchEvent(new CustomEvent("axos-lang")); })
      .catch(() => { AXOS_BOOKS[lang] = axosCompile({}); });
  }
}
function setAxosLang(lang) {
  try { localStorage.setItem("axos_lang", lang); } catch (e) { /* ingen lagring */ }
  axosUseLang(lang);
  window.dispatchEvent(new CustomEvent("axos-lang"));
}
function axosEsc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
function axosCompile(book) {
  // Längsta frasen först, och bara hela ord (så att "Av" aldrig byts inne i "Avdrag").
  const keys = Object.keys(book || {}).filter((k) => book[k]).sort((a, b) => b.length - a.length);
  if (!keys.length) return { re: null, book: {} };
  return { re: new RegExp(`(?<![\\p{L}\\p{N}])(${keys.map(axosEsc).join("|")})(?![\\p{L}\\p{N}])`, "gu"), book };
}
// Engelska finns inbyggt så att korten är rätt direkt, innan frasboken hämtats.
const EN_PHRASES = [];
const EN_WORDS = {};
// Valutan: texterna är skrivna i kronor och öre. Med en annan valuta i Home Assistant byts de mot den valutans
// tecken och mindre enhet (€ och ct, £ och p …). Talen är redan i källans valuta.
const AXOS_MONEY = { EUR: ["€", "ct"], GBP: ["£", "p"], NOK: ["kr", "øre"], DKK: ["kr", "øre"], CHF: ["CHF", "Rp"],
  PLN: ["zł", "gr"], AUD: ["$", "c"], USD: ["$", "¢"], CZK: ["Kč", "hal"], HUF: ["Ft", "f"], ISK: ["kr", "aur"] };
function axosMoney(text) {
  const cur = window.axosCurrency;
  if (!cur || cur === "SEK" || typeof text !== "string") return text;
  const [major, minor] = AXOS_MONEY[cur] || [cur, cur === "EUR" ? "ct" : "1/100 " + cur];
  return text.split(/(<style[\s\S]*?<\/style>|<script[\s\S]*?<\/script>|<[^>]*>)/).map((part) => part.startsWith("<") ? part
    : part.replace(/(?<![\p{L}])öre(?![\p{L}])/gu, minor).replace(/(?<![\p{L}])kr(?![\p{L}])/gu, major)).join("");
}
window.axosMoney = axosMoney;
function translateHtml(html) {
  html = axosMoney(html);
  const lang = AXOS_LANG || "sv";
  if (lang === "sv") return html;
  const c = AXOS_BOOKS[lang];
  if (!c || !c.re) return html;
  return String(html).split(/(<style[\s\S]*?<\/style>|<script[\s\S]*?<\/script>|<[^>]*>)/).map((part) => {
    if (part.startsWith("<") || !part.trim()) return part;
    return part.replace(c.re, (m) => c.book[m] ?? m);
  }).join("");
}
window.axosTr = (html) => {
  if (AXOS_LANG === null) {
    const ha = document.querySelector("home-assistant");
    if (ha && ha.hass) axosUseLang(axosLang(ha.hass));
  }
  return translateHtml(html);
};

function st(hass, id) { return hass && id ? hass.states[id] : undefined; }
function num(v) { const n = parseFloat(v); return Number.isFinite(n) ? n : null; }
function fmt(n, d = 1) { return n === null || n === undefined ? "–" : Number(n).toLocaleString(window.axosLocale || "sv-SE", { minimumFractionDigits: d, maximumFractionDigits: d }); }
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function hhmm(iso) { const d = new Date(iso); return Number.isNaN(d.getTime()) ? "–" : d.toLocaleTimeString("sv-SE", { hour: "2-digit", minute: "2-digit" }); }
function dayLabel(iso) {
  const d = new Date(iso), now = new Date();
  if (Number.isNaN(d.getTime())) return "";
  const days = Math.round((new Date(d.toDateString()) - new Date(now.toDateString())) / 86400000);
  return days === 0 ? "" : days === 1 ? " (imorgon)" : ` (${d.toLocaleDateString("sv-SE")})`;
}

/** Planens kvartar ur sensor.axos_batteriplan: start|läge|effekt|import|export|nivå efter|köppris. */
function slots(hass, entity = "sensor.axos_batteriplan") {
  const raw = st(hass, entity)?.attributes?.slots;
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const s of raw) {
    if (typeof s !== "string") continue;
    const f = s.split("|");
    if (f.length < 6 || Number.isNaN(new Date(f[0]).getTime())) continue;
    out.push({ start: f[0], mode: f[1], kw: num(f[2]), imp: num(f[3]), exp: num(f[4]), soc: num(f[5]), price: num(f[6]) });
  }
  return out;
}

/** Slå ihop kvartar med samma läge till perioder. */
function periods(list) {
  const out = [];
  for (const s of list) {
    const last = out[out.length - 1];
    if (last && last.mode === s.mode) {
      last.soc = s.soc; last.end = s.start; last.n += 1;
      if (s.kw !== null) { last.kwMin = Math.min(last.kwMin ?? s.kw, s.kw); last.kwMax = Math.max(last.kwMax ?? s.kw, s.kw); }
      continue;
    }
    out.push({ mode: s.mode, start: s.start, end: s.start, kw: s.kw, kwMin: s.kw, kwMax: s.kw, soc: s.soc, n: 1 });
  }
  for (const p of out) p.until = new Date(new Date(p.end).getTime() + 15 * 60000).toISOString();
  return out;
}

const POWER_SVG = (size, color) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true">
  <path d="M7.05 6.05a8 8 0 1 0 9.9 0" fill="none" stroke="${color}" stroke-width="3" stroke-linecap="round"/>
  <path d="M12 2.5v8.5" stroke="${color}" stroke-width="3" stroke-linecap="round"/></svg>`;

class AxosBase extends HTMLElement {
  constructor() {
    super(); this.attachShadow({ mode: "open" }); this._sig = "";
    this._onLang = () => { this._sig = ""; this._update(); };
  }
  connectedCallback() { window.addEventListener("axos-lang", this._onLang); }
  disconnectedCallback() { window.removeEventListener("axos-lang", this._onLang); }
  setConfig(config) { this.config = config || {}; this._sig = ""; if (this._hass) this._update(); }
  set hass(hass) { this._hass = hass; this._update(); }
  get hass() { return this._hass; }
  watched() { return []; }
  // Sensorerna kan ha fått nya namn i Home Assistant: dashboarden skickar med de verkliga id:na.
  planId() {
    if (this.config && this.config.plan_entity) return this.config.plan_entity;
    const states = (this._hass && this._hass.states) || {};
    if (states["sensor.axos_batteriplan"]) return "sensor.axos_batteriplan";
    // Omdöpt i Home Assistant och inte angivet i kortet: planen är sensorn med AXOS-kvartarna.
    const found = Object.keys(states).find((id) => id.startsWith("sensor.") && Array.isArray(states[id]?.attributes?.slots)
      && states[id].attributes.slots.some((x) => typeof x === "string" && x.split("|").length >= 6));
    return found || "sensor.axos_batteriplan";
  }
  controlId() { return (this.config && this.config.control_entity) || "switch.axos_styr_batteriet"; }
  // AXOS egna sensorer får olika id beroende på Home Assistants språk (sensor.axos_comparison på engelska,
  // sensor.axos_jamforelse på svenska): använd id:t dashboarden skickar med, annars det svenska, annars leta upp
  // AXOS-sensorn (platform axos_energy) som har rätt innehåll.
  axosId(key, swedish, test) {
    if (this.config && this.config[key]) return this.config[key];
    const states = (this._hass && this._hass.states) || {};
    if (states[swedish]) return swedish;
    const ents = (this._hass && this._hass.entities) || {};
    const found = Object.keys(states).find((id) => id.startsWith("sensor.")
      && (!ents[id] || ents[id].platform === "axos_energy") && test(states[id]?.attributes || {}));
    return found || swedish;
  }
  comparisonId() { return this.axosId("comparison_entity", "sensor.axos_jamforelse", (a) => "other_enabled" in a && "names" in a); }
  learnedId() { return this.axosId("learned_entity", "sensor.axos_inlarda_varden", (a) => "verkningsgrad" in a && "batteri" in a); }
  _update() {
    if (!this._hass || !this.config) return;
    const sig = this.watched().map((id) => { const s = st(this._hass, id); return s ? s.last_updated + s.state : "-"; }).join(";")
      + (this.extraSig ? this.extraSig() : "");
    if (sig === this._sig) return;
    this._sig = sig;
    if (AXOS_LANG === null) axosUseLang(axosLang(this._hass));
    try { this.shadowRoot.innerHTML = `<style>${BASE_CSS}${this.css ? this.css() : ""}</style>${translateHtml(this.render())}`; this.after?.(); }
    catch (err) { this.shadowRoot.innerHTML = `<style>${BASE_CSS}</style><div class="card empty">${translateHtml("AXOS-kortet kunde inte visas:")} ${esc(err.message)}</div>`; }
  }
  getCardSize() { return 3; }
}

/* ------------------------------------------------------------------------------------------------ header */
class AxosHeaderCard extends AxosBase {
  watched() { return [this.controlId(), this.config.weather]; }
  extraSig() { return new Date().getMinutes(); }
  connectedCallback() { super.connectedCallback(); this._timer = setInterval(() => this._update(), 20000); }
  disconnectedCallback() { super.disconnectedCallback(); clearInterval(this._timer); }
  css() {
    return `.head { display:flex; justify-content:space-between; align-items:center; padding: 6px 4px 2px; color:${C.text};
              font-family: Roboto, "Segoe UI", sans-serif; }
      .logo { display:flex; align-items:center; font-size: 34px; font-weight: 800; letter-spacing: 2px; line-height: 1; }
      .logo svg { margin: 0 1px; filter: drop-shadow(0 0 6px ${C.cyan}); }
      .sub { font-size: 9px; letter-spacing: 2.4px; color:${C.dim}; margin-top: 4px; }
      .right { text-align:right; } .temp { font-size: 20px; font-weight:600; } .time { font-size: 18px; color:${C.dim}; }
      .chips { margin-top: 8px; display:flex; gap:8px; flex-wrap: wrap; }
      .flag { cursor:pointer; font-size: 18px; display:inline-block; margin-bottom: 4px; user-select:none; }`;
  }
  after() {
    this.shadowRoot.querySelector(".flag")?.addEventListener("click", () => {
      if (AXOS_PAIR && AXOS_PAIR[1]) setAxosLang(AXOS_LANG === AXOS_PAIR[0] ? AXOS_PAIR[1] : AXOS_PAIR[0]);
    });
  }
  render() {
    const sw = st(this.hass, this.controlId());
    const a = sw?.attributes || {};
    let mode = { t: "SKUGGLÄGE", c: C.yellow };
    if (!sw || sw.state === "unavailable") mode = { t: "AXOS SAKNAS", c: C.red };
    else if (a.gav_upp) mode = { t: `PAUS – FÖRSÖKER ${a.forsoker_igen ? hhmm(a.forsoker_igen) : "SNART"}`, c: C.red };
    else if (sw.state === "on") mode = { t: "STYR LIVE", c: C.green };
    const w = st(this.hass, this.config.weather);
    const temp = w ? num(w.attributes?.temperature) : null;
    return `<div class="head"><div>
        <div class="logo">AX${POWER_SVG(30, C.cyan)}S</div>
        <div class="sub">ADAPTIVE EXTENDED OPERATING SYSTEM</div>
        <div class="chips">${this.config.title ? `<span class="chip" style="color:${C.cyan}"><span class="dot"></span>${esc(this.config.title)}</span>` : ""}
          <span class="chip" style="color:${mode.c}"><span class="dot"></span>${mode.t}</span></div>
      </div><div class="right">${AXOS_PAIR && AXOS_PAIR[1] ? `<span class="flag" title="${AXOS_PAIR.join(" / ")}">${AXOS_FLAGS[AXOS_LANG] || AXOS_LANG}</span>` : ""}${temp !== null ? `<div class="temp">${fmt(temp, 0)}°</div>` : ""}
        <div class="time">${new Date().toLocaleTimeString("sv-SE", { hour: "2-digit", minute: "2-digit" })}</div></div></div>`;
  }
  getCardSize() { return 2; }
}

/* ------------------------------------------------------------------------------------------------ flow (huset) */
class AxosFlowCard extends AxosBase {
  // Ange dina egna sensorer: solar (kW/W), load (kW/W), battery (kW/W, + = urladdning), battery_soc (%), grid (kW/W, + = köp).
  watched() { const c = this.config; return [c.solar, c.load, c.battery, c.battery_soc, c.grid]; }
  kw(id) {
    const s = st(this.hass, id); if (!s) return null;
    const v = num(s.state); if (v === null) return null;
    return String(s.attributes?.unit_of_measurement || "").toLowerCase() === "w" ? v / 1000 : v;
  }
  css() {
    return `.grid { display:grid; grid-template-columns: 1fr 1fr; gap: 10px; position: relative; }
      .tile { border:1.5px solid; border-radius: 14px; padding: 10px; background: rgba(0,0,0,0.25); }
      .tile .lbl { font-size: 13px; color:${C.dim}; } .tile .val { font-size: 22px; font-weight: 700; }
      .house { grid-column: 1 / 3; display:flex; justify-content:center; margin: -4px 0; }
      @keyframes dash { to { stroke-dashoffset: -24; } } .flow { stroke-dasharray: 6 6; animation: dash 1s linear infinite; }`;
  }
  render() {
    const c = this.config;
    const pv = this.kw(c.solar), load = this.kw(c.load), bat = this.kw(c.battery), grid = this.kw(c.grid);
    const soc = num(st(this.hass, c.battery_soc)?.state);
    const batTxt = bat === null ? "" : bat < -0.05 ? "Laddar" : bat > 0.05 ? "Laddar ur" : "Vilar";
    const gridTxt = grid === null ? "" : grid > 0.05 ? "Köper" : grid < -0.05 ? "Säljer" : "";
    const line = (on, color, d) => `<path d="${d}" stroke="${color}" stroke-width="3" fill="none" ${on ? 'class="flow"' : 'opacity="0.25"'}/>`;
    const tile = (label, value, color, extra = "") =>
      `<div class="tile" style="border-color:${color}; box-shadow: 0 0 12px ${color}55"><div class="lbl">${label}</div>
       <div class="val" style="color:${color}">${value}</div>${extra ? `<div class="lbl">${extra}</div>` : ""}</div>`;
    return `<div class="card"><div class="grid">
      ${tile("Solproduktion", `${fmt(pv, 2)} kW`, C.yellow)}
      ${tile("Huset", `${fmt(load, 2)} kW`, C.cyan)}
      <div class="house"><svg width="220" height="96" viewBox="0 0 220 96">
        ${line(pv !== null && pv > 0.05, C.yellow, "M40 0 V30 H85")}
        ${line(load !== null && load > 0.05, C.cyan, "M180 0 V30 H135")}
        ${line(bat !== null && Math.abs(bat) > 0.05, C.green, "M40 96 V66 H85")}
        ${line(grid !== null && Math.abs(grid) > 0.05, C.purple, "M180 96 V66 H135")}
        <path d="M70 46 L110 14 L150 46" stroke="${C.cyan}" stroke-width="3.5" fill="none" stroke-linejoin="round"/>
        <rect x="80" y="44" width="60" height="40" rx="3" fill="rgba(25,227,255,0.08)" stroke="${C.cyan}" stroke-width="2.5"/>
        <path d="M93 27 L127 27 L138 37 L82 37 Z" fill="rgba(25,227,255,0.35)" stroke="${C.cyan}" stroke-width="1.2"/>
        <rect x="90" y="56" width="14" height="12" fill="${C.yellow}" opacity="0.85"/><rect x="117" y="60" width="11" height="24" fill="${C.yellow}" opacity="0.85"/>
      </svg></div>
      ${tile("Batteri", `${fmt(bat === null ? null : Math.abs(bat), 2)} kW`, C.green, `${soc === null ? "–" : fmt(soc, 0)} % ${batTxt}`)}
      ${tile("Elnät", `${fmt(grid === null ? null : Math.abs(grid), 2)} kW`, C.purple, gridTxt)}
    </div></div>`;
  }
  getCardSize() { return 5; }
}

/* ------------------------------------------------------------------------------------------------ AXOS just nu */
class AxosNowCard extends AxosBase {
  watched() { return [this.planId(), this.controlId()]; }
  render() {
    const p = st(this.hass, this.planId()), sw = st(this.hass, this.controlId());
    if (!p) return `<div class="card"><h2>AXOS just nu</h2><div class="empty">Hittar inte ${esc(this.planId())}.</div></div>`;
    const a = p.attributes || {}, swa = sw?.attributes || {};
    const m = MODES[p.state] || { label: p.state, color: C.dim };
    const list = slots(this.hass, this.planId());
    const now = Date.now();
    const cur = list.findIndex((s) => new Date(s.start).getTime() + 15 * 60000 > now);
    let next = null;
    if (cur >= 0) for (let i = cur + 1; i < list.length; i++) if (list[i].mode !== list[cur].mode) { next = list[i]; break; }
    const live = sw && sw.state === "on";
    const status = swa.gav_upp ? { t: "Paus", c: C.red } : live ? { t: "Styr", c: C.green } : { t: "Skuggläge", c: C.yellow };
    const why = live ? swa["varför"] : "AXOS planerar men styr inte (Styr batteriet är av).";
    return `<div class="card">
      <div class="row"><h2>${POWER_SVG(20, C.cyan)} AXOS just nu</h2><span class="chip" style="color:${status.c}"><span class="dot"></span>${status.t}</span></div>
      <div class="big" style="color:${m.color}">${esc(m.label)}${p.state === "grid_charge" && num(a.axos_power_kw) ? ` · ${fmt(num(a.axos_power_kw))} kW` : ""}</div>
      <div class="dim" style="margin:4px 0 10px">${esc(why || "")}</div>
      <table>
        <tr><td class="dim">Elpris nu</td><td style="text-align:right">${fmt(num(a.buy_price_sek_kwh), 2)} kr/kWh</td></tr>
        <tr><td class="dim">Batteri efter kvarten</td><td style="text-align:right">${fmt(num(a.soc_end_pct), 0)} %</td></tr>
        <tr><td class="dim">Nästa ändring</td><td style="text-align:right">${next ? `${esc((MODES[next.mode] || { label: next.mode }).label)} kl ${hhmm(next.start)}${dayLabel(next.start)}` : "–"}</td></tr>
        <tr><td class="dim">Planen räknar med</td><td style="text-align:right">${fmt(num(a.max_power_kw_planning ?? a.max_power_kw_learned))} kW max</td></tr>
      </table></div>`;
  }
}

/* ------------------------------------------------------------------------------------------------ planen */
class AxosPlanCard extends AxosBase {
  watched() { return [this.planId()]; }
  css() { return `.dot { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:8px; box-shadow:0 0 6px currentColor; background: currentColor; }`; }
  render() {
    const rows = periods(slots(this.hass, this.planId())).filter((p) => new Date(p.until).getTime() > Date.now());
    const max = this.config.max_rows || 12;
    if (!rows.length) return `<div class="card"><h2>Planen</h2><div class="empty">Ingen plan än.</div></div>`;
    const body = rows.slice(0, max).map((r) => {
      const m = MODES[r.mode] || { label: r.mode, color: C.dim };
      return `<tr><td style="white-space:nowrap">${hhmm(r.start)}–${hhmm(r.until)}${dayLabel(r.start)}</td>
        <td><span class="dot" style="color:${m.color}"></span>${esc(m.label)}${r.mode === "grid_charge" && r.kwMax ? ` <span class="dim">${
          r.kwMin !== null && Math.abs(r.kwMax - r.kwMin) >= 0.05
            ? `${fmt(r.kwMin, Number.isInteger(r.kwMin) ? 0 : 1)}–${fmt(r.kwMax)}` : fmt(r.kwMax)} kW</span>` : ""}</td>
        <td style="text-align:right">${fmt(r.soc, 0)} %</td></tr>`;
    }).join("");
    return `<div class="card"><div class="row"><h2>Planen</h2><span class="dim">batteri efter</span></div><table>${body}</table>
      ${rows.length > max ? `<div class="dim" style="margin-top:6px">…och ${rows.length - max} perioder till.</div>` : ""}</div>`;
  }
  getCardSize() { return 6; }
}

/* ------------------------------------------------------------------------------------------------ diagram */
class AxosChartCard extends AxosBase {
  watched() { return [this.planId()]; }
  render() {
    const list = slots(this.hass, this.planId()).filter((s) => new Date(s.start).getTime() + 15 * 60000 > Date.now()).slice(0, this.config.slots || 96);
    if (list.length < 2) return `<div class="card"><h2>Elpris och plan</h2><div class="empty">Ingen plan än.</div></div>`;
    const W = 340, H = 170, L = 30, R = 30, T = 10, B = 24, w = W - L - R, h = H - T - B;
    const prices = list.map((s) => s.price).filter((v) => v !== null);
    const pmax = Math.max(0.5, ...prices), pmin = Math.min(0, ...prices);
    const x = (i) => L + (i / (list.length - 1)) * w;
    const yP = (v) => T + h - ((v - pmin) / (pmax - pmin)) * h;
    const yS = (v) => T + h - (v / 100) * h;
    const bars = list.map((s, i) => s.mode === "grid_charge"
      ? `<rect x="${x(i) - w / list.length / 2}" y="${T + h * 0.55}" width="${Math.max(1.5, w / list.length)}" height="${h * 0.45}" fill="${C.orange}" opacity="0.75"/>` : "").join("");
    const priceLine = prices.length === list.length ? list.map((s, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${yP(s.price).toFixed(1)}`).join(" ") : "";
    const socPts = list.map((s, i) => `${x(i).toFixed(1)} ${yS(s.soc ?? 0).toFixed(1)}`);
    const socArea = `M${L} ${T + h} L${socPts.join(" L")} L${x(list.length - 1)} ${T + h} Z`;
    const ticks = list.map((s, i) => ({ i, d: new Date(s.start) })).filter((t) => t.d.getMinutes() === 0 && t.d.getHours() % 6 === 0)
      .map((t) => `<text x="${x(t.i)}" y="${H - 6}" fill="${C.dim}" font-size="10" text-anchor="middle">${hhmm(t.d.toISOString())}</text>`).join("");
    return `<div class="card"><h2>Elpris och plan</h2>
      <svg viewBox="0 0 ${W} ${H}" width="100%">
        <path d="${socArea}" fill="${C.green}" opacity="0.18"/><path d="M${socPts.join(" L")}" stroke="${C.green}" stroke-width="2" fill="none"/>
        ${bars}
        ${priceLine ? `<path d="${priceLine}" stroke="${C.cyan}" stroke-width="2" fill="none"/>` : ""}
        <text x="2" y="${T + 8}" fill="${C.cyan}" font-size="10">${fmt(pmax, 1)}</text><text x="2" y="${T + h}" fill="${C.cyan}" font-size="10">${fmt(pmin, 1)}</text>
        <text x="${W - 2}" y="${T + 8}" fill="${C.green}" font-size="10" text-anchor="end">100%</text><text x="${W - 2}" y="${T + h}" fill="${C.green}" font-size="10" text-anchor="end">0%</text>
        ${ticks}
      </svg>
      ${this.gridStrip(list, x, W)}
      <div class="dim" style="font-size:12px; display:flex; gap:14px; flex-wrap:wrap">
        <span style="color:${C.cyan}">━ Elpris kr/kWh</span><span style="color:${C.orange}">■ Laddar från nätet</span><span style="color:${C.green}">━ Batterinivå</span>
        <span style="color:${C.purple}">▮ Köp från nätet</span><span style="color:${C.pink}">▮ Försäljning</span></div></div>`;
  }
  gridStrip(list, x, W) {
    // Nätflödet i planen: köp uppåt, försäljning nedåt (kW).
    const net = list.map((s) => (s.imp ?? 0) - (s.exp ?? 0));
    const m = Math.max(0.5, ...net.map(Math.abs)), H = 34, mid = H / 2, bw = Math.max(1.5, (W - 60) / list.length);
    const bars = net.map((v, i) => v === 0 ? "" : `<rect x="${(x(i) - bw / 2).toFixed(1)}" y="${(v > 0 ? mid - v / m * (mid - 2) : mid).toFixed(1)}" width="${bw.toFixed(1)}" height="${(Math.abs(v) / m * (mid - 2)).toFixed(1)}" fill="${v > 0 ? C.purple : C.pink}" opacity="0.8"/>`).join("");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%"><text x="2" y="12" fill="${C.purple}" font-size="10">Nät</text>
      <text x="2" y="${H - 3}" fill="${C.dim}" font-size="9">±${fmt(m, 1)} kW</text>
      <line x1="30" x2="${W - 30}" y1="${mid}" y2="${mid}" stroke="${C.line}" stroke-width="1"/>${bars}</svg>`;
  }
  getCardSize() { return 5; }
}

/* ------------------------------------------------------------------------------------------------ jämförelse */
class AxosComparisonCard extends AxosBase {
  constructor() { super(); this._period = "total"; this._ask = false; }
  watched() { return [this.comparisonId()]; }
  extraSig() { return `${this._period}|${this._ask}`; }
  resetId() {
    // Knappen hittas i registret (platform axos_energy), så den fungerar även om entiteten har bytt namn.
    const ents = this.hass?.entities || {};
    const hit = Object.keys(ents).find((id) => id.startsWith("button.") && ents[id]?.platform === "axos_energy");
    return hit || "button.axos_nollstall_jamforelse";
  }
  resetHtml() {
    if (!this._ask) return `<div class="reset"><span class="rlink" data-r="ask">↺ Nollställ jämförelsen</span></div>`;
    return `<div class="confirm"><div style="font-weight:700; margin-bottom:4px">Är du säker?</div>
      <div class="dim" style="font-size:12px">Allt som jämförelsen har samlat raderas och alla system börjar om från batteriets nivå just nu. Det AXOS har lärt sig påverkas inte.</div>
      <div class="btns"><span class="rbtn no" data-r="no">Avbryt</span><span class="rbtn yes" data-r="yes">Ja, nollställ</span></div></div>`;
  }
  css() {
    return `.tabs { display:flex; gap:6px; margin-bottom: 10px; } .tab { padding: 4px 10px; border-radius: 999px; border:1px solid ${C.line};
        font-size: 12px; cursor: pointer; color:${C.dim}; } .tab.on { color:${C.text}; background: rgba(25,227,255,0.18); }
      .sys { margin: 10px 0; } .bar { height: 10px; border-radius: 6px; background: rgba(255,255,255,0.08); margin: 5px 0; overflow:hidden; }
      .fill { height:100%; border-radius: 6px; } .badge { font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 8px; background:${C.green}; color:#002; margin-left: 8px; }
      .reset { text-align:right; margin-top: 10px; } .rlink { font-size: 12px; color:${C.dim}; cursor:pointer; }
      .rlink:hover { color:${C.text}; }
      .confirm { margin-top: 12px; padding: 10px 12px; border-radius: 12px; border: 1px solid ${C.orange}; background: rgba(255,140,40,0.08); }
      .btns { display:flex; justify-content:flex-end; gap: 8px; margin-top: 10px; }
      .rbtn { font-size: 13px; padding: 6px 14px; border-radius: 999px; cursor:pointer; border: 1px solid ${C.line}; }
      .rbtn.yes { border-color:${C.orange}; color:${C.orange}; font-weight:700; }`;
  }
  after() {
    this.shadowRoot.querySelectorAll(".tab").forEach((el) => el.addEventListener("click", () => { this._period = el.dataset.p; this._sig = ""; this._update(); }));
    this.shadowRoot.querySelectorAll("[data-r]").forEach((el) => el.addEventListener("click", async () => {
      const r = el.dataset.r;
      if (r === "yes") {
        try { await this.hass.callService("button", "press", { entity_id: this.resetId() }); }
        catch (e) { console.error("AXOS: kunde inte nollställa jämförelsen", e); }
      }
      this._ask = r === "ask";
      this._sig = ""; this._update();
    }));
  }
  render() {
    const s = st(this.hass, this.comparisonId());
    if (!s) return `<div class="card"><h2>Vilken styrning är billigast?</h2><div class="empty">Hittar inte ${this.comparisonId()}.</div></div>`;
    const a = s.attributes || {}, names = a.names || {}, win = (a.windows || {})[this._period];
    const tabs = [["today", "Idag"], ["7d", "7 dagar"], ["30d", "30 dagar"], ["total", "Sedan start"]]
      .map(([k, l]) => `<span class="tab ${k === this._period ? "on" : ""}" data-p="${k}">${l}</span>`).join("");
    if (!win || !win.systems || !win.hours) {
      return `<div class="card"><h2>Vilken styrning är billigast?</h2><div class="tabs">${tabs}</div><div class="empty">Samlar data än.</div>${this.resetHtml()}</div>`;
    }
    const colors = { axos: C.pink, self_use: C.purple, no_battery: C.dim, other: C.yellow, actual: C.cyan };
    // Verkligt utfall (elmätaren) tävlar inte: den visas sist, som facit för den styrning som faktiskt körs.
    const order = Object.keys(win.systems).filter((k) => k !== "actual")
      .sort((x, y) => win.systems[x].adjusted_net_cost_sek - win.systems[y].adjusted_net_cost_sek);
    if (win.systems.actual) order.push("actual");
    const partial = (k) => k === "actual" && win.systems[k].partial;
    const costs = order.filter((k) => !partial(k)).map((k) => win.systems[k].adjusted_net_cost_sek);
    const hi = Math.max(...costs), lo = Math.min(...costs);
    const selfUse = win.systems.self_use ? win.systems.self_use.adjusted_net_cost_sek : null;
    const body = order.map((k) => {
      const r = win.systems[k], part = partial(k);
      const pct = part ? 0 : hi === lo ? 100 : 25 + 75 * (hi - r.adjusted_net_cost_sek) / (hi - lo);
      const diff = selfUse !== null && k !== "self_use" && !part ? selfUse - r.adjusted_net_cost_sek : null;
      const note = part ? ` · ${fmt(r.hours, 0)}/${fmt(win.hours, 0)} h · inte jämförbart än` : "";
      const facit = k === "actual" ? ' style="border-top:1px dashed rgba(67,229,255,.3); padding-top:10px; margin-top:4px"' : "";
      return `<div class="sys"${facit}><div class="row"><span>${esc(names[k] || k)}${win.cheapest === k ? '<span class="badge">BILLIGAST</span>' : ""}</span>
        <span class="big" style="font-size:18px">${fmt(r.adjusted_net_cost_sek, 2)} kr</span></div>
        <div class="bar"><div class="fill" style="width:${pct.toFixed(0)}%; background:${colors[k] || C.cyan}; box-shadow: 0 0 8px ${colors[k] || C.cyan}"></div></div>
        <div class="dim" style="font-size:12px">Köpt ${fmt(r.buy_sek, 2)} kr${r.sell_sek ? ` · Sålt ${fmt(r.sell_sek, 2)} kr` : ""}${r.deg_sek ? ` · Slitage ${fmt(r.deg_sek, 2)} kr` : ""}${r.soc_pct !== null && r.soc_pct !== undefined ? ` · batteri ${fmt(r.soc_pct, 0)} %` : ""}${diff !== null && Math.abs(diff) >= 0.01 ? ` · ${fmt(Math.abs(diff), 2)} kr ${diff > 0 ? "billigare" : "dyrare"} än Self Use` : ""}${note}</div></div>`;
    }).join("");
    const early = win.hours < 72 ? `<div class="dim" style="font-size:12px">För tidigt för slutsatser: ${fmt(win.hours, 0)} timmar räknade.</div>` : "";
    return `<div class="card"><h2>Vilken styrning är billigast?</h2><div class="tabs">${tabs}</div>
      <div class="dim" style="font-size:12px">Lägre är bättre · justerat för batteriets nivå · samma hus och elpris för alla</div>${body}${early}${this.resetHtml()}</div>`;
  }
  getCardSize() { return 6; }
}

/* ------------------------------------------------------------------------------------------------ inlärt */
class AxosLearnedCard extends AxosBase {
  watched() { return [this.learnedId()]; }
  render() {
    const s = st(this.hass, this.learnedId());
    if (!s) return `<div class="card"><h2>Vad AXOS har lärt sig</h2><div class="empty">Hittar inte ${this.learnedId()}.</div></div>`;
    const a = s.attributes || {}, b = a.batteri || {}, e = a.verkningsgrad || {}, p = a.effekt || {}, sol = a.sol || {}, f = a.forbrukning || {};
    const q = { low: "låg", medium: "medel", high: "hög" };
    const rows = [
      ["Batteriets kapacitet", `${fmt(b.anvands_kwh, 2)} kWh`, `${b.antal_matningar ?? 0} mätningar${b.halsa_pct ? ` · hälsa ${fmt(b.halsa_pct, 0)} %` : ""}`],
      ["Verkningsgrad", e.tur_och_retur_pct ? `${fmt(e.tur_och_retur_pct, 1)} % tur och retur` : `${fmt(e.inskriven_per_hall_pct, 0)} % per håll`,
        e.tur_och_retur_pct ? `${e.antal_matningar} mätningar` : `lär sig: ${e.antal_matningar ?? 0}/${e.kravs_matningar ?? 5} varv`],
      ["Maxeffekt", `${fmt(p.planen_raknar_med_kw ?? p.grans_kw)} kW`, p.hittad ? "uppmätt" : "startvärde, lärs när AXOS styr"],
      ["Solen", q[sol.kvalitet] || sol.kvalitet || "–", sol.korrigering_medel ? `prognosen rättas ×${fmt(sol.korrigering_medel, 2)}` : ""],
      ["Förbrukningen", q[f.kvalitet] || f.kvalitet || "–", f.historik_dagar ? `${f.historik_dagar} dagars historik` : ""],
    ];
    return `<div class="card"><h2>Vad AXOS har lärt sig</h2><table>${rows.map(([l, v, d]) =>
      `<tr><td>${l}<div class="dim" style="font-size:12px">${esc(d)}</div></td><td style="text-align:right; font-weight:600">${esc(v)}</td></tr>`).join("")}</table>
      <div class="dim" style="font-size:12px; margin-top:8px">Varje enskild mätning finns på ${this.learnedId()}.</div></div>`;
  }
  getCardSize() { return 5; }
}

/* ------------------------------------------------------------------------------------------------ frågor och idéer */
/*
 * Öppnar ett nytt ärende på GitHub med rubrik och en mall ifylld. Bara AXOS-version och Home Assistant-version,
 * ingenting annat följer med, aldrig sensornamn, värden eller nycklar. Inget skickas förrän du själv trycker på knappen
 * på GitHub (det kräver ett gratis GitHub-konto).
 */
const FEEDBACK = [
  { kind: "Fråga", icon: "mdi:help-circle-outline", color: C.cyan, label: "Ställ en fråga",
    body: "**Min fråga:**\n\n\n**Vad jag har provat:**\n\n" },
  { kind: "Idé", icon: "mdi:lightbulb-on-outline", color: C.yellow, label: "Föreslå en idé",
    body: "**Min idé:**\n\n\n**Varför den skulle hjälpa:**\n\n" },
  { kind: "Fel", icon: "mdi:bug-outline", color: C.orange, label: "Rapportera ett fel",
    body: "**Vad hände:**\n\n\n**Vad jag väntade mig:**\n\n\n**När (datum och klockslag):**\n\n" },
];
function feedbackUrl(item, hass) {
  const facts = `\n---\nAXOS Energy ${AXOS_VERSION} · Home Assistant ${hass?.config?.version || "?"}\n`;
  const q = new URLSearchParams({ title: `${item.kind}: `, body: item.body + facts });
  return `${AXOS_REPO_URL}/issues/new?${q.toString()}`;
}
class AxosFeedbackCard extends AxosBase {
  watched() { return [this.planId()]; }
  css() {
    return `.row { display:grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
      a.b { display:flex; flex-direction:column; align-items:center; gap:6px; padding: 12px 6px; border-radius: 14px;
            border: 1px solid ${C.line}; text-decoration:none; color:${C.text}; font-size: 13px; text-align:center; }
      a.b:hover { box-shadow: 0 0 10px rgba(25,227,255,0.35); } a.b ha-icon { --mdc-icon-size: 26px; }`;
  }
  render() {
    return `<div class="card"><h2><ha-icon icon="mdi:forum-outline"></ha-icon>${esc(this.config.title || "Frågor och idéer")}</h2>
      <div class="row">${FEEDBACK.map((f) => `<a class="b" href="${esc(feedbackUrl(f, this.hass))}" target="_blank" rel="noopener">
        <ha-icon icon="${f.icon}" style="color:${f.color}"></ha-icon>${f.label}</a>`).join("")}</div>
      <div class="dim" style="font-size:12px; margin-top:8px">Öppnar ett färdigt ärende på GitHub. Bara AXOS-versionen följer med, och inget skickas förrän du själv trycker på knappen där.</div></div>`;
  }
  getCardSize() { return 2; }
}

/* ------------------------------------------------------------------------------------------------ meny */
class AxosNavCard extends AxosBase {
  watched() { return []; }
  extraSig() { return location.pathname; }
  connectedCallback() { super.connectedCallback(); this._onLoc = () => { this._sig = ""; this._update(); }; window.addEventListener("location-changed", this._onLoc); }
  disconnectedCallback() { super.disconnectedCallback(); window.removeEventListener("location-changed", this._onLoc); }
  css() {
    return `.nav { position: fixed; left: 0; right: 0; bottom: 0; z-index: 5; display:grid; background: rgba(6,16,24,0.96);
        border-top: 1px solid ${C.line}; padding: 6px 4px calc(6px + env(safe-area-inset-bottom)); }
      .item { text-align:center; color:${C.dim}; font-size: 11px; letter-spacing: .5px; cursor:pointer; padding: 2px; }
      .item.on { color:${C.cyan}; text-shadow: 0 0 8px ${C.cyan}; } ha-icon { --mdc-icon-size: 24px; display:block; margin: 0 auto 2px; }
      .spacer { height: 64px; } .coffee { text-align:center; font-size: 12px; color:${C.dim}; margin: 18px 0 8px; }
      .coffee a { display:inline-flex; align-items:center; gap:6px; margin-top:10px; padding:9px 20px; border-radius:999px;
        border:1px solid ${C.cyan}; color:${C.cyan}; font-size:14px; font-weight:600; text-decoration:none;
        background: rgba(25,227,255,0.08); box-shadow: 0 0 12px rgba(25,227,255,0.35); }
      .coffee a:hover { background: rgba(25,227,255,0.18); box-shadow: 0 0 18px rgba(25,227,255,0.55); }`;
  }
  after() {
    this.shadowRoot.querySelectorAll(".item").forEach((el) => el.addEventListener("click", () => {
      history.pushState(null, "", el.dataset.path);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
    }));
  }
  render() {
    const items = this.config.items || [];
    const here = location.pathname;
    const coffee = this.config.coffee && AXOS_COFFEE_URL
      ? `<div class="coffee">AXOS är gratis och byggt på fritiden. Gillar du det? Allt som kommer in går raka vägen till min tandläkarräkning.<br><a href="${AXOS_COFFEE_URL}" target="_blank" rel="noopener">🦷 Stötta AXOS</a></div>` : "";
    return `${coffee}<div class="spacer"></div><div class="nav" style="grid-template-columns: repeat(${Math.max(1, items.length)}, 1fr)">
      ${items.map((it) => `<div class="item ${here.endsWith("/" + it.path) ? "on" : ""}" data-path="${esc(it.path.startsWith("/") ? it.path : here.replace(/\/[^/]*$/, "/") + it.path)}">
        <ha-icon icon="${esc(it.icon || "mdi:circle")}"></ha-icon>${esc(it.label || it.path)}</div>`).join("")}</div>`;
  }
  getCardSize() { return 1; }
}


/* ------------------------------------------------------------------------------------------------ historik */
/*
 * Historikkorten hämtar Home Assistants egen långtidsstatistik (samma som energipanelen använder) för de sensorer du
 * anger. Effektsensorer (W eller kW) räknas om till kWh: medeleffekt × tid. Inget hittas på: saknas statistik står det "–".
 */
const _statCache = new Map();
async function stats(hass, ids, start, end, period) {
  ids = ids.filter(Boolean);
  if (!ids.length || !hass?.callWS) return {};
  const key = `${ids.join(",")}|${period}|${start.toISOString().slice(0, 16)}`;
  const hit = _statCache.get(key);
  if (hit && Date.now() - hit.t < 5 * 60000) return hit.v;
  const v = await hass.callWS({ type: "recorder/statistics_during_period", start_time: start.toISOString(),
    end_time: end.toISOString(), statistic_ids: ids, period, types: ["mean"] });
  _statCache.set(key, { t: Date.now(), v: v || {} });
  return v || {};
}
function kwFactor(hass, id) {
  return String(st(hass, id)?.attributes?.unit_of_measurement || "").toLowerCase() === "w" ? 0.001 : 1;
}
function series(res, hass, id) {
  const f = kwFactor(hass, id);
  return (res[id] || []).map((r) => ({ t: typeof r.start === "number" ? r.start : new Date(r.start).getTime(), v: r.mean === null || r.mean === undefined ? null : r.mean * f }));
}
function midnight(d = new Date()) { const m = new Date(d); m.setHours(0, 0, 0, 0); return m; }

class AxosHistoryBase extends AxosBase {
  // Hämtar statistik asynkront och ritar om när den kommit. load() returnerar data som render() använder.
  _update() {
    if (!this._hass || !this.config) return;
    const sig = this.loadKey();
    if (sig !== this._loadSig || Date.now() - (this._loadedAt || 0) > 5 * 60000) {
      this._loadSig = sig; this._loadedAt = Date.now();
      this.load().then((d) => { this._data = d; this._err = null; this._sig = ""; super._update(); })
        .catch((e) => { this._err = e?.message || String(e); this._sig = ""; super._update(); });
    }
    super._update();
  }
  extraSig() { return `${this._loadedAt}|${this._data ? 1 : 0}|${this._err || ""}|${this.loadKey()}`; }
  loading(title) {
    return `<div class="card"><h2>${title}</h2><div class="empty">${this._err ? "Statistiken gick inte att hämta: " + esc(this._err) : "Hämtar statistik…"}</div></div>`;
  }
}

class AxosKpiCard extends AxosHistoryBase {
  // solar, load, grid (+ = köp), battery_soc
  watched() { return [this.config.battery_soc]; }
  loadKey() { return midnight().toISOString() + Math.floor(Date.now() / 300000); }
  async load() {
    const c = this.config, now = new Date();
    const res = await stats(this.hass, [c.solar, c.load, c.grid], midnight(now), now, "5minute");
    const kwh = (id, fn = (v) => v) => series(res, this.hass, id).reduce((a, r) => a + (r.v === null ? 0 : fn(r.v)) * 5 / 60, 0);
    const prod = c.solar ? kwh(c.solar, (v) => Math.max(0, v)) : null;
    const cons = c.load ? kwh(c.load, (v) => Math.max(0, v)) : null;
    const exp = c.grid ? kwh(c.grid, (v) => Math.max(0, -v)) : 0;
    // Egen solandel: hur stor del av husets förbrukning som kom från egen sol (producerat minus sålt).
    // Inte "1 − köpt/förbrukat": nätladdning av batteriet skulle då se ut som låg egen andel fast den sparar pengar.
    return { prod, cons, own: cons && prod !== null ? Math.max(0, Math.min(100, 100 * (prod - exp) / cons)) : null };
  }
  css() {
    return `.kpis { display:grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
      .k { background: rgba(0,0,0,0.25); border:1px solid ${C.line}; border-radius: 12px; padding: 8px 4px; text-align:center; }
      .k .v { font-size: 18px; font-weight: 700; } .k .l { font-size: 11px; color:${C.dim}; }`;
  }
  render() {
    const d = this._data || {};
    const soc = num(st(this.hass, this.config.battery_soc)?.state);
    const k = (v, unit, label, color) => `<div class="k"><div class="v" style="color:${color}">${v}<span style="font-size:11px"> ${unit}</span></div><div class="l">${label}</div></div>`;
    return `<div class="card" style="padding:10px"><div class="kpis">
      ${k(fmt(d.prod, 1), "kWh", "Producerat idag", C.yellow)}${k(fmt(d.cons, 1), "kWh", "Förbrukat idag", C.cyan)}
      ${k(fmt(soc, 0), "%", "Batteri", C.green)}${k(fmt(d.own, 0), "%", "Egen solandel", C.yellow)}</div></div>`;
  }
  getCardSize() { return 2; }
}

class AxosEnergyCard extends AxosHistoryBase {
  // solar, load. Flikar: Dag (per timme), Vecka och Månad (per dygn).
  constructor() { super(); this._range = "dag"; }
  watched() { return []; }
  loadKey() { return this._range + Math.floor(Date.now() / 300000); }
  async load() {
    const c = this.config, now = new Date();
    // Dag = de senaste 24 timmarna (inte bara sedan midnatt, så att grafen aldrig är tom på natten).
    const start = this._range === "dag" ? new Date(Math.floor(now.getTime() / 3600000) * 3600000 - 23 * 3600000)
      : new Date(midnight(now).getTime() - (this._range === "vecka" ? 6 : 29) * 86400000);
    const period = this._range === "dag" ? "hour" : "day";
    const res = await stats(this.hass, [c.solar, c.load], start, now, period);
    const hours = period === "hour" ? 1 : 24;
    const toKwh = (id) => series(res, this.hass, id).map((r) => ({ t: r.t, v: r.v === null ? null : Math.max(0, r.v) * hours }));
    return { solar: c.solar ? toKwh(c.solar) : [], load: c.load ? toKwh(c.load) : [], period };
  }
  css() {
    return `.tabs { display:flex; gap:6px; margin-bottom: 8px; } .tab { padding: 4px 12px; border-radius: 999px; border:1px solid ${C.line};
      font-size: 12px; cursor: pointer; color:${C.dim}; } .tab.on { color:${C.text}; background: rgba(25,227,255,0.18); }`;
  }
  after() {
    this.shadowRoot.querySelectorAll(".tab").forEach((el) => el.addEventListener("click", () => { this._range = el.dataset.r; this._data = null; this._update(); }));
  }
  render() {
    const tabs = [["dag", "Dag"], ["vecka", "Vecka"], ["manad", "Månad"]].map(([k, l]) => `<span class="tab ${k === this._range ? "on" : ""}" data-r="${k}">${l}</span>`).join("");
    if (!this._data) return `<div class="card"><h2>Produktion och förbrukning</h2><div class="tabs">${tabs}</div><div class="empty">${this._err ? "Statistiken gick inte att hämta: " + esc(this._err) : "Hämtar statistik…"}</div></div>`;
    const { solar, load, period } = this._data;
    const n = Math.max(solar.length, load.length);
    if (!n) return `<div class="card"><h2>Produktion och förbrukning</h2><div class="tabs">${tabs}</div><div class="empty">Ingen statistik för sensorerna än.</div></div>`;
    const W = 340, H = 160, L = 26, B = 22, T = 8, w = W - L - 6, h = H - T - B;
    const max = Math.max(0.5, ...solar.map((r) => r.v || 0), ...load.map((r) => r.v || 0));
    const bw = w / n;
    const bar = (r, i, off, color) => r && r.v !== null ? `<rect x="${(L + i * bw + off * bw * 0.45 + bw * 0.05).toFixed(1)}" y="${(T + h - r.v / max * h).toFixed(1)}" width="${(bw * 0.42).toFixed(1)}" height="${(r.v / max * h).toFixed(1)}" fill="${color}" rx="1"/>` : "";
    const ref = (solar.length >= load.length ? solar : load);
    const labels = ref.map((r, i) => {
      const d = new Date(r.t);
      const show = period === "hour" ? d.getHours() % 6 === 0 : n <= 7 || d.getDate() % 5 === 1;
      return show ? `<text x="${(L + i * bw + bw / 2).toFixed(1)}" y="${H - 6}" fill="${C.dim}" font-size="10" text-anchor="middle">${period === "hour" ? String(d.getHours()).padStart(2, "0") + ":00" : d.getDate() + "/" + (d.getMonth() + 1)}</text>` : "";
    }).join("");
    const tot = (arr) => arr.reduce((a, r) => a + (r.v || 0), 0);
    return `<div class="card"><h2>Produktion och förbrukning</h2><div class="tabs">${tabs}</div>
      <svg viewBox="0 0 ${W} ${H}" width="100%">
        <text x="2" y="${T + 8}" fill="${C.dim}" font-size="10">${fmt(max, 1)}</text><text x="2" y="${T + h}" fill="${C.dim}" font-size="10">0</text>
        ${solar.map((r, i) => bar(r, i, 0, C.yellow)).join("")}${load.map((r, i) => bar(r, i, 1, C.cyan)).join("")}${labels}
      </svg>
      <div class="dim" style="font-size:12px; display:flex; gap:14px"><span style="color:${C.yellow}">■ Solproduktion ${fmt(tot(solar), 1)} kWh</span>
        <span style="color:${C.cyan}">■ Förbrukning ${fmt(tot(load), 1)} kWh</span></div></div>`;
  }
  getCardSize() { return 5; }
}

class AxosLineCard extends AxosHistoryBase {
  // Gemensam bas för linjediagram över de senaste timmarna.
  loadKey() { return Math.floor(Date.now() / 300000) + "|" + this.ids().join(","); }
  async load() {
    const now = new Date(), start = new Date(now.getTime() - this.hours() * 3600000);
    const res = await stats(this.hass, this.ids(), start, now, "5minute");
    const out = {};
    for (const id of this.ids()) out[id] = series(res, this.hass, id).filter((r) => r.v !== null);
    return out;
  }
  chart(lines, { min = 0, max = null, unit = "", area = false } = {}) {
    const all = lines.flatMap((l) => l.pts);
    if (all.length < 2) return `<div class="empty">Ingen statistik för sensorn än.</div>`;
    const W = 340, H = 150, L = 30, B = 22, T = 8, w = W - L - 6, h = H - T - B;
    const t0 = Date.now() - this.hours() * 3600000, t1 = Date.now();
    const top = max ?? Math.max(0.5, ...all.map((p) => p.v)) * 1.1;
    const x = (t) => L + (t - t0) / (t1 - t0) * w, y = (v) => T + h - (v - min) / (top - min) * h;
    const paths = lines.map((l) => {
      if (l.pts.length < 2) return "";
      const d = l.pts.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)} ${y(p.v).toFixed(1)}`).join(" ");
      return (area ? `<path d="${d} L${x(l.pts[l.pts.length - 1].t).toFixed(1)} ${T + h} L${x(l.pts[0].t).toFixed(1)} ${T + h} Z" fill="${l.color}" opacity="0.18"/>` : "")
        + `<path d="${d}" stroke="${l.color}" stroke-width="2" fill="none" style="filter: drop-shadow(0 0 3px ${l.color})"/>`;
    }).join("");
    let ticks = "";
    for (let t = Math.ceil(t0 / 3600000) * 3600000; t <= t1; t += 3600000) {
      const d = new Date(t); if (d.getHours() % (this.hours() > 12 ? 6 : 2)) continue;
      ticks += `<text x="${x(t).toFixed(1)}" y="${H - 6}" fill="${C.dim}" font-size="10" text-anchor="middle">${String(d.getHours()).padStart(2, "0")}:00</text>`;
    }
    return `<svg viewBox="0 0 ${W} ${H}" width="100%">
      <text x="2" y="${T + 8}" fill="${C.dim}" font-size="10">${fmt(top, top >= 10 ? 0 : 1)}${unit}</text><text x="2" y="${T + h}" fill="${C.dim}" font-size="10">${fmt(min, 0)}${unit}</text>
      ${paths}${ticks}</svg>`;
  }
}

class AxosSocCard extends AxosLineCard {
  // battery_soc: batterinivån de senaste 24 timmarna (hours: valfritt).
  ids() { return [this.config.battery_soc]; }
  hours() { return this.config.hours || 24; }
  watched() { return [this.config.battery_soc]; }
  render() {
    const now = num(st(this.hass, this.config.battery_soc)?.state);
    const head = `<div class="row"><h2>Batterinivå</h2><span class="chip" style="color:${C.green}"><span class="dot"></span>Nu ${fmt(now, 0)} %</span></div>`;
    if (!this._data) return `<div class="card">${head}<div class="empty">${this._err ? "Statistiken gick inte att hämta: " + esc(this._err) : "Hämtar statistik…"}</div></div>`;
    return `<div class="card">${head}${this.chart([{ pts: this._data[this.config.battery_soc] || [], color: C.green }], { min: 0, max: 100, unit: "%", area: true })}</div>`;
  }
  getCardSize() { return 4; }
}

class AxosPowerCard extends AxosLineCard {
  // load (och valfritt solar): effekten de senaste timmarna (hours: valfritt, standard 8).
  ids() { return [this.config.load, this.config.solar].filter(Boolean); }
  hours() { return this.config.hours || 8; }
  watched() { return [this.config.load]; }
  render() {
    const c = this.config;
    const s = st(this.hass, c.load), raw = s ? num(s.state) : null;
    const now = raw === null || raw === undefined ? null : raw * kwFactor(this.hass, c.load);   // saknas: visa –, inte 0
    const head = `<div class="row"><h2>Effekt just nu</h2><span class="big" style="font-size:18px; color:${C.cyan}">${fmt(now, 2)} kW</span></div>`;
    if (!this._data) return `<div class="card">${head}<div class="empty">${this._err ? "Statistiken gick inte att hämta: " + esc(this._err) : "Hämtar statistik…"}</div></div>`;
    const lines = [{ pts: this._data[c.load] || [], color: C.cyan }];
    if (c.solar) lines.push({ pts: this._data[c.solar] || [], color: C.yellow });
    return `<div class="card">${head}${this.chart(lines, { unit: "", area: true })}
      <div class="dim" style="font-size:12px; display:flex; gap:14px"><span style="color:${C.cyan}">━ Huset kW</span>${c.solar ? `<span style="color:${C.yellow}">━ Sol kW</span>` : ""}</div></div>`;
  }
  getCardSize() { return 4; }
}

const CARDS = [
  ["axos-header-card", AxosHeaderCard, "AXOS: logga och status"],
  ["axos-flow-card", AxosFlowCard, "AXOS: huset just nu"],
  ["axos-now-card", AxosNowCard, "AXOS just nu"],
  ["axos-plan-card", AxosPlanCard, "AXOS: planen"],
  ["axos-chart-card", AxosChartCard, "AXOS: elpris och plan"],
  ["axos-comparison-card", AxosComparisonCard, "AXOS: jämförelse"],
  ["axos-learned-card", AxosLearnedCard, "AXOS: vad AXOS har lärt sig"],
  ["axos-nav-card", AxosNavCard, "AXOS: meny"],
  ["axos-kpi-card", AxosKpiCard, "AXOS: dagens nyckeltal"],
  ["axos-energy-card", AxosEnergyCard, "AXOS: produktion och förbrukning"],
  ["axos-soc-card", AxosSocCard, "AXOS: batterinivå bakåt i tiden"],
  ["axos-power-card", AxosPowerCard, "AXOS: effekt de senaste timmarna"],
  ["axos-feedback-card", AxosFeedbackCard, "AXOS: frågor och idéer"],
];
window.customCards = window.customCards || [];
for (const [tag, cls, name] of CARDS) {
  if (!customElements.get(tag)) customElements.define(tag, cls);
  if (!window.customCards.some((c) => c.type === tag)) window.customCards.push({ type: tag, name, description: "Följer med AXOS Energy." });
}
console.info(`%c AXOS-kort ${AXOS_VERSION} `, `background:${C.bg}; color:${C.cyan}; border:1px solid ${C.cyan}`);

/* Korten som den fullständiga dashboarden byggs av ligger i axos-dash.js. De laddas också härifrån, så att de finns
   även när Home Assistant-appen har en gammal sida sparad som inte känner till axos-dash.js. */
try {
  import(new URL(`./axos-dash.js?v=${AXOS_VERSION}`, import.meta.url).href)
    .catch((e) => console.error("AXOS: kunde inte ladda dashboardkorten", e));
} catch (e) {
  console.error("AXOS: kunde inte ladda dashboardkorten", e);    // filen laddades utan adress (till exempel i ett test)
}
