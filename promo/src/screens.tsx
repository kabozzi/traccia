// Schermate di traccia ricostruite dai template dell'app, popolate SOLO con demo-data.ts.
// Ogni schermata riceve il fotogramma assoluto «f» e anima da sé i propri dettagli.
import React from "react";
import {
  BANK, BANK_AVAILABLE, BUDGETS, CASH_BALANCE, CONSENT_NOTICE, CRYPTIC, CRYPTIC_CATEGORY, CRYPTIC_NAME, MONTH, NEW_CASH, NEW_CASH_TEXT,
  PREV_MONTH, RECURRING, TRANSACTIONS, Tx, UPCOMING, byCategory, dateIt, eur, forecast, monthLabel, monthSeries, totals,
} from "../demo-data";
import { EV, S } from "./timeline";
import { MONO, Theme, TILE, mixColor, tw } from "./theme";
import { Card, Caret, Chevron, H2, Logo, MacShell, PhoneShell, Primary, fieldStyle } from "./ui";

const sorted = (rows: Tx[]) => [...rows].sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : b.id - a.id));
const blink = (f: number) => Math.floor(f / 15) % 2 === 0;
/** i movimenti come sono «in quel momento»: dopo la scena 4 l'esercente ha nome e categoria */
const txAt = (f: number): Tx[] => (f >= EV.mToMov ? TRANSACTIONS.map((x) => (x.raw === CRYPTIC ? { ...x, name: CRYPTIC_NAME, category: CRYPTIC_CATEGORY } : x)) : TRANSACTIONS);

// ------------------------------------------------------------------ grafico entrate/uscite (barre affiancate)
const Bars: React.FC<{ t: Theme; months: number; w: number; h: number; p: number }> = ({ t, months, w, h, p }) => {
  const data = monthSeries().slice(-months);
  const max = 220000, padL = 44, padB = 22, top = 6;
  const ch = h - padB - top, gw = (w - padL) / data.length, bw = Math.min(18, gw * 0.3);
  return (
    <svg width={w} height={h} style={{ display: "block" }}>
      {[0, 100000, 200000].map((v) => {
        const y = top + ch - (v / max) * ch;
        return <g key={v}><line x1={padL} x2={w} y1={y} y2={y} stroke={t.grid} />
          <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="11" fill={t.text3}>{v ? `${v / 100000}.000` : "0"}</text></g>;
      })}
      {data.map((d, i) => {
        const g = Math.max(0, Math.min(1, p * 1.7 - (i / data.length) * 0.7));
        const e = 1 - Math.pow(1 - g, 3);
        const x = padL + gw * i + gw / 2;
        const hi = (d.income / max) * ch * e, he = (d.expense / max) * ch * e;
        return <g key={d.month}>
          <rect x={x - bw - 1.5} y={top + ch - hi} width={bw} height={hi} rx="3" fill={t.series1} />
          <rect x={x + 1.5} y={top + ch - he} width={bw} height={he} rx="3" fill={t.series2} />
          <text x={x} y={h - 5} textAnchor="middle" fontSize="11" fill={t.text3}>{monthLabel(d.month).slice(0, 3)}</text>
        </g>;
      })}
    </svg>
  );
};
const Legend: React.FC<{ t: Theme }> = ({ t }) => (
  <span style={{ display: "flex", gap: 14, fontSize: 12, color: t.text2 }}>
    {[["Entrate", t.series1], ["Uscite", t.series2]].map(([l, c]) => (
      <span key={l} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><i style={{ width: 9, height: 9, borderRadius: 2, background: c }} />{l}</span>))}
  </span>
);

// ------------------------------------------------------------------ Panoramica
type TileP = { t: Theme; lbl: string; big: string; sub?: React.ReactNode; bg?: string; hero?: boolean; grow?: number; glow?: number; mobile?: boolean };
const Tile: React.FC<TileP> = ({ t, lbl, big, sub, bg, hero, grow = 1, glow = 0, mobile }) => (
  <div style={{ flex: `${grow} 1 0`, minWidth: 0, borderRadius: 10, padding: "14px 16px", display: "flex", flexDirection: "column", gap: 3,
    background: bg ?? t.surface1, border: `1px solid ${bg ? "transparent" : t.border}`, color: bg ? "#fff" : t.text1,
    boxShadow: glow ? `0 0 0 ${3 * glow}px rgba(49,92,255,${0.9 * glow}), 0 10px 30px rgba(49,92,255,${0.35 * glow})` : t.shadowCard,
    scale: String(1 + 0.06 * glow), position: "relative", zIndex: glow ? 2 : 0 }}>
    <span style={{ fontSize: 12, fontWeight: 500, color: bg ? "rgba(255,255,255,.86)" : t.text3, whiteSpace: "nowrap" }}>{lbl}</span>
    <span style={{ fontSize: hero ? (mobile ? 28 : 29) : mobile ? 20 : 22, fontWeight: 600, letterSpacing: "-.02em", lineHeight: 1.2, whiteSpace: "nowrap" }}>{big}</span>
    {sub ? <span style={{ fontSize: 12, lineHeight: 1.35, color: bg ? "rgba(255,255,255,.86)" : t.text3 }}>{sub}</span> : null}
  </div>
);
const Delta: React.FC<{ pct: number; goodUp: boolean }> = ({ pct, goodUp }) => (
  <span style={{ background: "#fff", color: (pct >= 0) === goodUp ? "#15803d" : "#b91c1c", padding: "0 6px", borderRadius: 4, fontWeight: 600, marginRight: 5 }}>
    {pct >= 0 ? "▲" : "▼"} {Math.abs(pct)}%</span>
);

function dashNumbers(f: number) {
  // nella scena 5 i numeri «contano» fino al valore; altrove sono fermi
  const p = f >= S.overview && f < S.budget ? tw(f, EV.oCountA, EV.oCountA + 34) : 1;
  const cur = totals(MONTH), prev = totals(PREV_MONTH);
  const cash = f >= EV.cashAdded ? CASH_BALANCE + NEW_CASH.cents : CASH_BALANCE;
  const extra = f >= EV.cashAdded ? -NEW_CASH.cents : 0;
  return {
    p, total: (BANK_AVAILABLE + cash) * p, income: cur.income * p, expense: (cur.expense + extra) * p, net: (cur.net - extra) * p,
    forecast: (forecast() + cash) * p, dIn: Math.round((cur.income / prev.income - 1) * 100), dOut: Math.round(((cur.expense + extra) / prev.expense - 1) * 100),
    cash, review: txAt(f).filter((x) => !x.category).length,
  };
}

export const MacDashboard: React.FC<{ t: Theme; f: number }> = ({ t, f }) => {
  const n = dashNumbers(f);
  const chartP = f >= S.overview && f < S.budget ? tw(f, EV.oCountA + 4, EV.oCountB + 10, 0, 1, (x) => x) : 1;
  const glow = tw(f, EV.oForecast + 14, EV.oForecast + 30) * (1 - tw(f, S.budget - 8, S.budget));
  const cats = byCategory(MONTH, txAt(f)), prev = new Map(byCategory(PREV_MONTH, txAt(f)).map((c) => [c.name, c.cents]));
  const max = cats[0].cents;
  return (
    <MacShell t={t} active="Panoramica">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.015em", margin: 0 }}>Panoramica<span style={{ color: t.text3, fontWeight: 500 }}> · tutti i conti</span></h1>
        <MonthNav t={t} />
      </div>
      <div style={{ display: "flex", gap: 12, marginBottom: 16 }}>
        <Tile t={t} hero grow={1.7} bg={TILE.accent} lbl="Disponibile totale" big={eur(n.total)} sub={`${BANK} ${eur(BANK_AVAILABLE)} · Contanti ${eur(n.cash)}`} />
        <Tile t={t} bg={TILE.in} lbl={`Entrate ${monthLabel(MONTH)}`} big={eur(n.income)} sub={<><Delta pct={n.dIn} goodUp />vs {monthLabel(PREV_MONTH)}</>} />
        <Tile t={t} bg={TILE.out} lbl={`Uscite ${monthLabel(MONTH)}`} big={eur(n.expense)} sub={<><Delta pct={n.dOut} goodUp={false} />vs {monthLabel(PREV_MONTH)}</>} />
        <Tile t={t} lbl="Risparmio del mese" big={eur(n.net, true)} sub="entrate meno uscite" />
        <Tile t={t} lbl="Previsione fine mese" big={eur(n.forecast)} sub="stima al 30/11" glow={glow} />
        <Tile t={t} lbl="Da rivedere" big={String(n.review)} sub="movimenti" grow={0.7} />
      </div>
      <Card t={t}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <H2>Entrate e uscite, ultimi 12 mesi</H2><Legend t={t} /></div>
        <Bars t={t} months={12} w={978} h={196} p={chartP} />
      </Card>
      <Card t={t}>
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}><H2>Spesa per categoria · {monthLabel(MONTH)}</H2></div>
        <div style={{ display: "grid", gridTemplateColumns: "170px 1fr 110px 76px", gap: 10, padding: "0 6px 4px", fontSize: 12, color: t.text3 }}>
          <span>Categoria</span><span /><span style={{ textAlign: "right" }}>Importo</span><span style={{ textAlign: "right" }}>vs {monthLabel(PREV_MONTH)}</span></div>
        {cats.slice(0, 5).map((c, i) => {
          const d = prev.get(c.name) ? Math.round((c.cents / (prev.get(c.name) as number) - 1) * 100) : null;
          const bp = tw(chartP, 0.25 + i * 0.08, 0.75 + i * 0.05);
          return (
            <div key={c.name} style={{ display: "grid", gridTemplateColumns: "170px 1fr 110px 76px", gap: 10, alignItems: "center", padding: "5px 6px" }}>
              <span>{c.name}</span>
              <span style={{ height: 8, background: t.surface2, borderRadius: 4, overflow: "hidden" }}>
                <i style={{ display: "block", height: 8, width: `${(c.cents / max) * 100 * bp}%`, background: t.cats[i % 7], borderRadius: "0 4px 4px 0" }} /></span>
              <span style={{ textAlign: "right" }}>{eur(c.cents * n.p)}</span>
              <span style={{ textAlign: "right", fontSize: 12, color: d === null ? t.text3 : d > 0 ? t.crit : t.ok }}>{d === null ? "nuova" : `${d > 0 ? "+" : ""}${d}%`}</span>
            </div>);
        })}
      </Card>
    </MacShell>
  );
};

const MonthNav: React.FC<{ t: Theme }> = ({ t }) => (
  <span style={{ display: "inline-flex", alignItems: "center", gap: 4, color: t.text2 }}>
    <span style={{ padding: "0 8px", fontSize: 18 }}>‹</span>
    <span style={{ ...fieldStyle(t), fontWeight: 500, gap: 6 }}>{monthLabel(MONTH)} <Chevron color={t.text3} /></span>
    <span style={{ padding: "0 8px", fontSize: 18, opacity: 0.35 }}>›</span>
  </span>
);

export const PhoneDashboard: React.FC<{ t: Theme; f: number }> = ({ t, f }) => {
  const n = dashNumbers(f);
  const chartP = f >= S.overview && f < S.budget ? tw(f, EV.oPhone + 12, EV.oPhone + 50, 0, 1, (x) => x) : 1;
  const np = tw(f, EV.rNotif, EV.rNotif + 18) * (1 - tw(f, S.end - 12, S.end));
  const overlay = f >= S.bills && np > 0 ? (
    <div style={{ position: "absolute", left: 10, right: 10, top: 12, translate: `0px ${(np - 1) * 150}px`, opacity: Math.min(1, np * 2), zIndex: 20,
      borderRadius: 24, padding: "12px 14px", display: "flex", gap: 11, background: t.dark ? "rgba(44,48,58,.92)" : "rgba(250,250,252,.94)", backdropFilter: "blur(20px)",
      border: `1px solid ${t.dark ? "rgba(255,255,255,.14)" : "rgba(0,0,0,.08)"}`, boxShadow: t.dark ? "0 14px 40px rgba(0,0,0,.6)" : "0 14px 40px rgba(15,23,42,.28)" }}>
      <Logo size={40} />
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, color: t.text3 }}><span>traccia</span><span>ora</span></div>
        <div style={{ fontSize: 15, fontWeight: 650, color: t.text1, lineHeight: 1.25, margin: "1px 0 2px" }}>{CONSENT_NOTICE.title}</div>
        <div style={{ fontSize: 13.5, color: t.text2, lineHeight: 1.3 }}>Rinnovalo dal link per non interrompere la sincronizzazione.</div>
      </div>
    </div>) : null;
  return (
    <PhoneShell t={t} active="Panoramica" title="Panoramica" badge={n.review} overlay={overlay}>
      <div style={{ display: "flex", flexDirection: "column", gap: 10, marginBottom: 12 }}>
        <div style={{ display: "flex" }}><Tile mobile t={t} hero bg={TILE.accent} lbl="Disponibile totale" big={eur(n.total)} sub={`${BANK} ${eur(BANK_AVAILABLE)} · Contanti ${eur(n.cash)}`} /></div>
        <div style={{ display: "flex", gap: 10 }}>
          <Tile mobile t={t} bg={TILE.in} lbl={`Entrate ${monthLabel(MONTH)}`} big={eur(n.income)} />
          <Tile mobile t={t} bg={TILE.out} lbl={`Uscite ${monthLabel(MONTH)}`} big={eur(n.expense)} /></div>
        <div style={{ display: "flex", gap: 10 }}>
          <Tile mobile t={t} lbl="Risparmio del mese" big={eur(n.net, true)} />
          <Tile mobile t={t} lbl="Previsione fine mese" big={eur(n.forecast)} /></div>
      </div>
      <Card t={t} style={{ padding: "14px 14px" }}>
        <H2 style={{ fontSize: 15 }}>Entrate e uscite, ultimi 6 mesi</H2>
        <div style={{ margin: "8px 0 6px" }}><Legend t={t} /></div>
        <Bars t={t} months={6} w={331} h={176} p={chartP} />
      </Card>
    </PhoneShell>
  );
};

// ------------------------------------------------------------------ Movimenti (Mac)
const ROW = 46;
const CatBtn: React.FC<{ t: Theme; label: string | null }> = ({ t, label }) => (
  <span style={{ display: "inline-flex", alignItems: "center", height: 28, padding: "0 10px", borderRadius: 8, fontSize: 13, whiteSpace: "nowrap",
    border: `1px solid ${label ? t.border : t.warnFill}`, color: label ? t.text1 : t.warn, background: label ? "transparent" : t.reviewBg, fontWeight: label ? 400 : 600 }}>
    {label ?? "Da categorizzare"}</span>
);

/** una riga: «flip» da 0 a 1 trasforma ragione sociale e categoria nel nome del negozio */
const TxRow: React.FC<{ t: Theme; x: Tx; flip?: number; appear?: number }> = ({ t, x, flip = -1, appear = 1 }) => {
  const renamed = flip > 0.5, tint = flip >= 0 ? Math.sin(Math.PI * Math.min(1, flip)) : 0;
  const name = renamed ? CRYPTIC_NAME : x.name, cat = renamed ? CRYPTIC_CATEGORY : x.category;
  const sw = flip >= 0 && flip < 1 ? Math.abs(flip - 0.5) * 2 : 1; // esce e rientra
  const review = !cat;
  const bg = appear < 1 || tint > 0 ? mixColor(t.surface1, t.dark ? "#26335f" : "#dbe4ff", Math.max(tint * 0.9, (1 - appear) * 0.9)) : review ? t.reviewBg : t.surface1;
  return (
    <div style={{ display: "grid", gridTemplateColumns: "96px 110px 1fr 300px 110px", alignItems: "center", height: ROW * Math.min(1, appear * 1.4),
      opacity: Math.min(1, appear * 1.6), overflow: "hidden", borderBottom: `1px solid ${t.grid}`, background: bg, padding: "0 10px", boxSizing: "border-box" }}>
      <span>{dateIt(x.date)}</span>
      <span style={{ color: t.text2 }}>{x.account === "banca" ? BANK : "Contanti"}</span>
      <span style={{ minWidth: 0, opacity: sw, translate: `0px ${(1 - sw) * (renamed ? 7 : -7)}px` }}>
        <span style={{ display: "block", color: t.link, fontWeight: 500, lineHeight: 1.25 }}>{name}</span>
        <span style={{ display: "block", fontSize: 12, color: t.text3, lineHeight: 1.25 }}>{renamed ? `${x.sub} · dalla banca: ${x.raw}` : x.sub}</span></span>
      <span style={{ opacity: sw }}><CatBtn t={t} label={cat} /></span>
      <span style={{ textAlign: "right", color: x.cents > 0 ? t.ok : t.text1 }}>{eur(x.cents)}</span>
    </div>
  );
};

export const MacMovimenti: React.FC<{ t: Theme; f: number; mode: "mese" | "esercente" }> = ({ t, f, mode }) => {
  // «mese»: novembre, con la spesa in contanti appena registrata dal telefono.
  // «esercente»: tutti i mesi, filtrati sull'esercente appena nominato: le righe cambiano una dopo l'altra.
  const month = mode === "mese";
  const rows = month ? [NEW_CASH, ...sorted(TRANSACTIONS.filter((x) => x.date.startsWith(MONTH)))] : sorted(TRANSACTIONS.filter((x) => x.raw === CRYPTIC));
  const count = rows.length - (month && f < EV.cashOnMac ? 1 : 0);
  const step = (EV.mCascadeB - EV.mCascadeA - 14) / (rows.length - 1);
  return (
    <MacShell t={t} active="Movimenti">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.015em", margin: 0 }}>Movimenti{month ? ` ${monthLabel(MONTH)}` : ""}
          <span style={{ color: t.text3, fontWeight: 500 }}> · tutti i conti</span></h1>
        <span style={{ display: "flex", gap: 8, alignItems: "center", color: t.text2 }}>{month ? <MonthNav t={t} /> : <span style={{ ...fieldStyle(t), fontWeight: 500, gap: 6 }}>Tutti i mesi <Chevron color={t.text3} /></span>}
          <span>CSV</span><span>Excel</span></span>
      </div>
      <div style={{ ...fieldStyle(t), height: 38, justifyContent: "space-between", marginBottom: 10, color: t.text2 }}>
        <span><b style={{ color: t.text1, fontWeight: 600 }}>▸ Filtri</b>&nbsp;&nbsp;{month ? "nessuno" : `«${CRYPTIC}»`}</span>
        <span style={{ color: month ? t.text3 : t.text1 }}>{month ? "Cerca (anche note e causale)…" : CRYPTIC}</span></div>
      <p style={{ margin: "0 0 8px", color: t.text3 }}>{count} movimenti{month ? "" : " · ottobre e novembre"}</p>
      <div style={{ background: t.surface1, borderRadius: 10, border: `1px solid ${t.border}`, boxShadow: t.shadowCard, overflow: "hidden" }}>
        <div style={{ display: "grid", gridTemplateColumns: "96px 110px 1fr 300px 110px", padding: "8px 10px", fontSize: 12, color: t.text3, fontWeight: 500,
          borderBottom: `1px solid ${t.border}` }}><span>Data ▼</span><span>Conto</span><span>Descrizione</span><span>Categoria</span><span style={{ textAlign: "right" }}>Importo</span></div>
        <div style={{ height: (month ? 12 : rows.length) * ROW, overflow: "hidden" }}>
          {rows.map((x, i) => {
            if (x.id === NEW_CASH.id) {
              const a = tw(f, EV.cashOnMac, EV.cashOnMac + 16);
              return a > 0 ? <TxRow key={x.id} t={t} x={x} appear={a} /> : null;
            }
            return <TxRow key={x.id} t={t} x={x} flip={month ? -1 : tw(f, EV.mCascadeA + i * step, EV.mCascadeA + i * step + 14, 0, 1, (v) => v)} />;
          })}
        </div>
      </div>
    </MacShell>
  );
};

// ------------------------------------------------------------------ Da rivedere › Per esercente (Mac)
/** posizioni (px logici dello schermo Mac) usate anche dal cursore */
export const RV = { cardX: 240, cardY: 195, w: 330, name: { x: 300, y: 420 }, select: { x: 470, y: 361 }, option: { x: 420, y: 458 }, save: { x: 352, y: 465 } };
const OPTIONS = ["Bollette e utenze › Rifiuti (TARI)", "Spesa alimentare › Supermercato", CRYPTIC_CATEGORY, "Bar e ristoranti › Bar e caffè", "Bar e ristoranti › Ristoranti"];

const ReviewCard: React.FC<{ t: Theme; k: string; f: number; live?: boolean }> = ({ t, k, f, live }) => {
  const txs = sorted(TRANSACTIONS.filter((x) => x.raw === k));
  const total = txs.reduce((s, x) => s + x.cents, 0);
  const typed = live ? CRYPTIC_NAME.slice(0, Math.round(tw(f, EV.mTypeA, EV.mTypeB, 0, CRYPTIC_NAME.length, (x) => x))) : "";
  const nameFocus = live && f >= EV.mClickName && f < EV.mClickSel, selOpen = live && f >= EV.mClickSel && f < EV.mClickOpt, chosen = live && f >= EV.mClickOpt;
  const pressed = live ? tw(f, EV.mClickSave, EV.mClickSave + 4) * (1 - tw(f, EV.mClickSave + 4, EV.mClickSave + 9)) : 0;
  const abs = (top: number, h: number): React.CSSProperties => ({ position: "absolute", left: 18, right: 18, top, height: h });
  return (
    <div style={{ position: "relative", width: RV.w, height: 330, background: t.surface1, border: `1px solid ${t.border}`, borderRadius: 10, boxShadow: t.shadowCard, flex: "none" }}>
      <h2 style={{ ...abs(16, 24), fontSize: 16, fontWeight: 600, margin: 0 }}>{k}</h2>
      <p style={{ ...abs(42, 18), margin: 0, fontSize: 12, color: t.text3, whiteSpace: "nowrap" }}>{txs.length} {txs.length === 1 ? "movimento" : "movimenti"} · {eur(total)} · {dateIt(txs[txs.length - 1].date)}{txs.length > 1 ? ` – ${dateIt(txs[0].date)}` : ""}</p>
      <p style={{ ...abs(64, 20), margin: 0, fontSize: 12 }}>Esercente (dalla banca): <b>{k}</b></p>
      <p style={{ ...abs(88, 34), margin: 0, fontFamily: MONO, fontSize: 11.5, color: t.text2, lineHeight: 1.4 }}>{txs[0].sub.toUpperCase()} · {k} · CARTA ****0000</p>
      <span style={{ ...abs(130, 16), fontSize: 12, color: t.text2 }}>Categoria</span>
      <div style={{ ...abs(148, 34), ...fieldStyle(t, selOpen), justifyContent: "space-between" }}>
        <span style={{ color: chosen ? t.text1 : t.text3 }}>{chosen ? CRYPTIC_CATEGORY : "— scegli —"}</span><Chevron color={t.text3} /></div>
      <span style={{ ...abs(190, 16), fontSize: 12, color: t.text2 }}>Nome del negozio (facoltativo)</span>
      <div style={{ ...abs(208, 34), ...fieldStyle(t, nameFocus) }}>
        {typed ? <span>{typed}</span> : <span style={{ color: t.text3 }}>{nameFocus ? "" : "es. Forno, Bar Centrale…"}</span>}<Caret on={!!nameFocus && blink(f)} color={t.text1} /></div>
      <div style={{ ...abs(252, 34) }}><Primary t={t} pressed={pressed}>Salva per tutti i movimenti</Primary></div>
      <p style={{ ...abs(296, 18), margin: 0, fontSize: 12, color: t.link }}>Cerca su Google ↗ <span style={{ color: t.text3 }}>·</span> Vedi i movimenti</p>
      {selOpen ? (
        <div style={{ position: "absolute", left: 18, right: 18, top: 184, background: t.surface1, border: `1px solid ${t.border}`, borderRadius: 8, padding: 4, zIndex: 5,
          boxShadow: "0 6px 20px rgba(0,0,0,.14), 0 1px 3px rgba(0,0,0,.08)", opacity: tw(f, EV.mClickSel, EV.mClickSel + 5), translate: `0px ${(1 - tw(f, EV.mClickSel, EV.mClickSel + 6)) * -6}px` }}>
          {OPTIONS.map((o, i) => <div key={o} style={{ height: 30, display: "flex", alignItems: "center", padding: "0 8px", borderRadius: 6, fontSize: 13.5,
            background: i === 2 && f >= EV.mClickOpt - 9 ? t.surface2 : "transparent" }}>{o}</div>)}
        </div>) : null}
    </div>
  );
};

export const MacReview: React.FC<{ t: Theme; f: number }> = ({ t, f }) => {
  const keys = [CRYPTIC, "GAMMA SERVIZI 4471", "RETE UNO 8820"];
  const saved = tw(f, EV.mClickSave + 3, EV.mToMov);
  return (
    <MacShell t={t} active="Da rivedere">
      <h1 style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.015em", margin: "0 0 16px", height: 25 }}>Da rivedere<span style={{ color: t.text3, fontWeight: 500 }}> · tutti i conti</span></h1>
      <div style={{ display: "flex", gap: 8, height: 34, marginBottom: 8 }}>
        <span style={{ padding: "6px 12px", borderRadius: 999, background: t.accent, color: "#fff", border: `1px solid ${t.accent}` }}>Per esercente <span style={{ opacity: 0.8 }}>({keys.length})</span></span>
        <span style={{ padding: "6px 12px", borderRadius: 999, color: t.text2, border: `1px solid ${t.border}` }}>Per movimento <span style={{ color: t.text3 }}>({TRANSACTIONS.filter((x) => !x.category).length})</span></span>
      </div>
      <p style={{ margin: "0 0 16px", color: t.text3, height: 20, whiteSpace: "nowrap" }}>Una scheda per esercente: decidi una volta e vale per tutti i suoi movimenti, anche i prossimi.</p>
      <div style={{ display: "flex", gap: 12 }}>
        <div style={{ opacity: 1 - saved, scale: String(1 - 0.04 * saved) }}><ReviewCard t={t} k={keys[0]} f={f} live /></div>
        <ReviewCard t={t} k={keys[1]} f={f} /><ReviewCard t={t} k={keys[2]} f={f} />
      </div>
    </MacShell>
  );
};

// ------------------------------------------------------------------ Budget (Mac)
export const BUDGET_ROW = { x: 240, y: 172, w: 1016, h: 44 };
export const MacBudget: React.FC<{ t: Theme; f: number }> = ({ t, f }) => (
  <MacShell t={t} active="Budget">
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
      <h1 style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.015em", margin: 0 }}>Budget · {monthLabel(MONTH)}<span style={{ color: t.text3, fontWeight: 500 }}> · tutti i conti</span></h1>
      <MonthNav t={t} /></div>
    <Card t={t}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
        <H2>Andamento per categoria</H2><span style={{ color: t.text3, fontSize: 12 }}>avviso all'80% e al 100%</span></div>
      {BUDGETS.map((b) => {
        // la categoria «scripted» si riempie: 60% → 80% (avviso) → 104% (superato)
        const pct = b.scripted ? 60 + tw(f, EV.bFill1A, EV.bFill1B, 0, 20, (x) => x) + tw(f, EV.bFill2A, EV.bFill2B, 0, 24, (x) => x) : (b.spent / b.limit) * 100;
        const spent = (b.limit * pct) / 100, shown = Math.floor(pct);
        const level = shown >= 100 ? "over" : shown >= 80 ? "warn" : "ok";
        const warnMix = b.scripted ? tw(f, EV.bFill1B - 4, EV.bFill1B + 6) : level === "ok" ? 0 : 1;
        const overMix = b.scripted ? tw(f, EV.bFill2B - 6, EV.bFill2B + 6) : 0;
        const fill = overMix > 0 ? mixColor(t.warnFill, t.crit, overMix) : mixColor(t.accent, t.warnFill, warnMix);
        const pulse = b.scripted ? Math.max(tw(f, EV.bFill1B, EV.bFill1B + 8) * (1 - tw(f, EV.bFill1B + 8, EV.bFill1B + 22)), tw(f, EV.bFill2B, EV.bFill2B + 8) * (1 - tw(f, EV.bFill2B + 8, EV.bFill2B + 22))) : 0;
        return (
          <div key={b.category} style={{ display: "grid", gridTemplateColumns: "190px 1fr 190px 170px", gap: 12, alignItems: "center", height: 44,
            borderTop: `1px solid ${t.grid}`, padding: "0 6px", borderRadius: 6, background: b.scripted ? `rgba(49,92,255,${0.05 + pulse * 0.05})` : "transparent" }}>
            <span style={{ fontWeight: b.scripted ? 600 : 400 }}>{b.category}</span>
            <span style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span style={{ flex: 1, height: 8, borderRadius: 4, overflow: "hidden", background: t.dark ? "#1b2140" : "#e3e9ff" }}>
                <i style={{ display: "block", height: 8, width: `${Math.min(100, pct)}%`, background: fill, borderRadius: "0 4px 4px 0" }} /></span>
              <span style={{ minWidth: 88, fontSize: 12, scale: String(1 + pulse * 0.18), transformOrigin: "left center",
                color: level === "over" ? t.crit : level === "warn" ? t.warn : t.text3, fontWeight: level === "over" ? 700 : level === "warn" ? 600 : 400 }}>
                {level === "over" ? "✕ superato" : level === "warn" ? `⚠ ${shown}%` : `✓ ${shown}%`}</span></span>
            <span style={{ textAlign: "right" }}>{eur(spent)} / {eur(b.limit)}</span>
            <span style={{ textAlign: "right", color: spent > b.limit ? t.crit : t.text2 }}>{spent <= b.limit ? `restano ${eur(b.limit - spent)}` : `oltre di ${eur(spent - b.limit)}`}</span>
          </div>);
      })}
    </Card>
  </MacShell>
);

// ------------------------------------------------------------------ Ricorrenze (Mac)
export const MacRicorrenze: React.FC<{ t: Theme; f: number }> = ({ t, f }) => {
  const cols = "130px 200px 130px 130px 1fr";
  return (
    <MacShell t={t} active="">
      <h1 style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.015em", margin: "0 0 16px" }}>Ricorrenze<span style={{ color: t.text3, fontWeight: 500 }}> · tutti i conti</span></h1>
      <Card t={t}>
        <H2 style={{ marginBottom: 8 }}>In arrivo entro fine mese</H2>
        {UPCOMING.map((u, i) => {
          const a = tw(f, EV.rRows + i * 9, EV.rRows + i * 9 + 16);
          return (
            <div key={u.name} style={{ display: "grid", gridTemplateColumns: cols, alignItems: "center", height: 44, padding: "0 10px", borderTop: i ? `1px solid ${t.grid}` : "none",
              opacity: a, translate: `${(1 - a) * 24}px 0px`, fontSize: 15 }}>
              <span>{dateIt(u.date)}</span><span style={{ fontWeight: 600 }}>{u.name}</span><span style={{ color: t.text3 }}>{u.state}</span>
              <span style={{ textAlign: "right", fontWeight: 600 }}>{eur(u.cents)}</span><span /></div>);
        })}
      </Card>
      <Card t={t}>
        <H2 style={{ marginBottom: 8 }}>Confermate ({RECURRING.length + UPCOMING.length})</H2>
        <div style={{ display: "grid", gridTemplateColumns: "1.3fr 110px 100px 1.6fr 100px 100px 110px", padding: "6px 10px", fontSize: 12, color: t.text3, borderBottom: `1px solid ${t.border}` }}>
          <span>Nome</span><span>Conto</span><span>Frequenza</span><span>Categoria</span><span>Ultima</span><span>Prossima</span><span style={{ textAlign: "right" }}>Importo</span></div>
        {RECURRING.map((r) => (
          <div key={r.name} style={{ display: "grid", gridTemplateColumns: "1.3fr 110px 100px 1.6fr 100px 100px 110px", alignItems: "center", height: 38, padding: "0 10px", borderBottom: `1px solid ${t.grid}` }}>
            <span>{r.name}</span><span style={{ color: t.text2 }}>{BANK}</span><span style={{ color: t.text2 }}>{r.freq}</span><span>{r.category}</span>
            <span>{dateIt(r.last)}</span><span>{dateIt(r.next)}</span><span style={{ textAlign: "right", color: r.cents > 0 ? t.ok : t.text1 }}>{eur(r.cents)}</span></div>))}
      </Card>
    </MacShell>
  );
};

// ------------------------------------------------------------------ Contanti (telefono)
/** posizioni (px logici dello schermo del telefono) per i tocchi */
export const CASH_POS = { input: { x: 190, y: 272 }, button: { x: 80, y: 403 } };
const KEYS = ["qwertyuiop", "asdfghjkl", "zxcvbnm"];

export const PhoneContanti: React.FC<{ t: Theme; f: number }> = ({ t, f }) => {
  const typed = NEW_CASH_TEXT.slice(0, Math.round(tw(f, EV.cashTypeA, EV.cashTypeB, 0, NEW_CASH_TEXT.length, (x) => x)));
  const focus = f >= EV.cashTapInput && f < EV.cashTapBtn + 4;
  const done = f >= EV.cashAdded;
  const kb = tw(f, EV.cashTapInput + 2, EV.cashTapInput + 14) * (1 - tw(f, EV.cashTapBtn + 2, EV.cashTapBtn + 14));
  const pressed = tw(f, EV.cashTapBtn, EV.cashTapBtn + 4) * (1 - tw(f, EV.cashTapBtn + 4, EV.cashTapBtn + 10));
  const appear = tw(f, EV.cashAdded, EV.cashAdded + 16);
  const last = f >= EV.cashTypeA && f < EV.cashTypeB + 2 ? typed.slice(-1).toLowerCase().replace("è", "e") : "";
  const balance = CASH_BALANCE + NEW_CASH.cents * tw(f, EV.cashAdded, EV.cashAdded + 18);
  const rows = sorted(TRANSACTIONS.filter((x) => x.account === "contanti")).slice(0, 4);
  const K = t.dark ? { bg: "#1c1c1f", line: "#2e2e33", key: "#55555c", fn: "#3a3a40", hit: "#8a8a93", ink: "#fff" }
                   : { bg: "#d3d6dc", line: "#c2c5cc", key: "#ffffff", fn: "#adb2bc", hit: "#b9bec8", ink: "#111" };
  const overlay = kb > 0 ? (
    <div style={{ position: "absolute", left: 0, right: 0, bottom: 0, height: 300, translate: `0px ${(1 - kb) * 300}px`, zIndex: 10, padding: "10px 4px 0",
      background: K.bg, borderTop: `1px solid ${K.line}`, boxSizing: "border-box" }}>
      {KEYS.map((row, r) => (
        <div key={row} style={{ display: "flex", justifyContent: "center", gap: 6, marginBottom: 11 }}>
          {r === 2 ? <span style={{ width: 44, height: 43, borderRadius: 6, background: K.fn, marginRight: 6 }} /> : null}
          {row.split("").map((c) => <span key={c} style={{ width: 32.5, height: 43, borderRadius: 6, display: "grid", placeItems: "center", fontSize: 21,
            color: K.ink, background: c === last ? K.hit : K.key }}>{c}</span>)}
          {r === 2 ? <span style={{ width: 44, height: 43, borderRadius: 6, background: K.fn, marginLeft: 6 }} /> : null}
        </div>))}
      <div style={{ display: "flex", justifyContent: "center", gap: 6 }}>
        <span style={{ width: 88, height: 43, borderRadius: 6, background: K.fn, color: K.ink, display: "grid", placeItems: "center", fontSize: 15 }}>123</span>
        <span style={{ width: 186, height: 43, borderRadius: 6, background: last === " " ? K.hit : K.key, color: K.ink, display: "grid", placeItems: "center", fontSize: 15 }}>spazio</span>
        <span style={{ width: 88, height: 43, borderRadius: 6, background: K.fn, color: K.ink, display: "grid", placeItems: "center", fontSize: 15 }}>invio</span>
      </div>
    </div>) : null;
  return (
    <PhoneShell t={t} active="Contanti" title="Contanti" badge={TRANSACTIONS.filter((x) => !x.category).length} overlay={overlay}>
      <p style={{ margin: "-6px 0 12px", color: t.text2, fontSize: 15 }}>Saldo previsto: <b style={{ color: t.text1 }}>{eur(balance)}</b></p>
      <Card t={t} style={{ padding: 14 }}>
        <H2>Aggiungi spesa</H2>
        <div style={{ fontSize: 12, color: t.text2, fontWeight: 500, margin: "10px 0 5px" }}>Cosa e quanto</div>
        <div style={fieldStyle(t, focus, true)}>
          {typed && !done ? <span>{typed}</span> : <span style={{ color: t.text3, whiteSpace: "nowrap", overflow: "hidden" }}>{focus ? "" : "12,50 caffè · 40 benzina ieri"}</span>}
          <Caret on={focus && !done && blink(f)} color={t.text1} h={20} /></div>
        <div style={{ fontSize: 12, color: t.text2, fontWeight: 500, margin: "10px 0 5px" }}>Categoria (facoltativa)</div>
        <div style={{ ...fieldStyle(t, false, true), justifyContent: "space-between", color: t.text2 }}>— decidi tu —<Chevron color={t.text3} /></div>
        <div style={{ marginTop: 12 }}><Primary t={t} mobile pressed={pressed} style={{ padding: "0 18px" }}>Registra</Primary></div>
      </Card>
      <Card t={t} style={{ padding: 14 }}>
        <H2 style={{ marginBottom: 6 }}>Ultimi movimenti in contanti</H2>
        {done ? <CashRow t={t} x={NEW_CASH} appear={appear} /> : null}
        {rows.map((x) => <CashRow key={x.id} t={t} x={x} />)}
      </Card>
    </PhoneShell>
  );
};
const CashRow: React.FC<{ t: Theme; x: Tx; appear?: number }> = ({ t, x, appear = 1 }) => (
  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", height: 50 * Math.min(1, appear * 1.5), overflow: "hidden", opacity: Math.min(1, appear * 1.5),
    borderTop: `1px solid ${t.grid}`, margin: "0 -6px", padding: "0 6px", borderRadius: 6, background: appear < 1 ? `rgba(49,92,255,${0.3 * (1 - appear)})` : "transparent" }}>
    <span><span style={{ display: "block", fontSize: 15, fontWeight: 500, lineHeight: 1.25 }}>{x.name}</span>
      <span style={{ display: "block", fontSize: 12, color: t.text3, lineHeight: 1.25 }}>{dateIt(x.date)} · {x.category}</span></span>
    <span style={{ fontSize: 15 }}>{eur(x.cents)}</span>
  </div>
);
