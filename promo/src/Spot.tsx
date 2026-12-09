// Spot di traccia: un unico «palco» con portatile e telefono, una camera che si sposta tra i due,
// le schermate che cambiano nel tempo e i testi sopra. Stesse scene per 16:9 e 9:16.
import React from "react";
import { Audio } from "@remotion/media";
import { AbsoluteFill, Sequence, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { CASH_POS, MacBudget, MacDashboard, MacMovimenti, MacReview, MacRicorrenze, PhoneContanti, PhoneDashboard, RV } from "./screens";
import { DARK, FONT, INOUT, LIGHT, WORDMARK, tw } from "./theme";
import { EV, S } from "./timeline";
import { Logo, MAC, PHONE } from "./ui";

export type SpotProps = { layout: "wide" | "tall"; music: boolean; phoneTheme: "light" | "dark" };

const GEO = {
  wide: { lap: { x: 322, y: 196, s: 0.8 }, ph: { x: 1352, y: 372, s: 0.68 }, logoY: 52, logo: 84, cap: 62, capBottom: 64, hook: 124 },
  tall: { lap: { x: 60, y: 310, s: 0.75 }, ph: { x: 343, y: 800, s: 1 }, logoY: 120, logo: 96, cap: 70, capBottom: 96, hook: 112 },
};

// ------------------------------------------------------------------ cornici generiche (nessun marchio)
const Laptop: React.FC<{ x: number; y: number; s: number; children: React.ReactNode }> = ({ x, y, s, children }) => {
  const w = MAC.w * s, h = MAC.h * s, b = 13;
  return (
    <div style={{ position: "absolute", left: x - b, top: y - b }}>
      <div style={{ position: "absolute", left: -70, right: -70, top: h + b * 2 + 6, height: 60, borderRadius: "50%", background: "rgba(0,0,0,.55)", filter: "blur(26px)" }} />
      <div style={{ width: w, height: h, padding: b, background: "#0b0d12", borderRadius: 18, border: "1px solid #343a46", boxShadow: "0 30px 80px rgba(0,0,0,.5)" }}>
        <div style={{ width: w, height: h, borderRadius: 5, overflow: "hidden", position: "relative", background: "#000" }}>
          <div style={{ width: MAC.w, height: MAC.h, transform: `scale(${s})`, transformOrigin: "0 0", position: "relative" }}>{children}</div>
        </div>
      </div>
      <div style={{ position: "absolute", left: "50%", top: 5, width: 6, height: 6, marginLeft: -3, borderRadius: 3, background: "#262b36" }} />
      <div style={{ position: "relative", width: w + b * 2 + 150, height: 17, marginLeft: -75, marginTop: -1, borderRadius: "3px 3px 16px 16px",
        background: "linear-gradient(#d3d7de 0%, #a7adb8 45%, #7c828d 100%)" }}>
        <div style={{ position: "absolute", left: "50%", top: 0, width: 130, height: 6, marginLeft: -65, borderRadius: "0 0 8px 8px", background: "#8a909b" }} />
      </div>
    </div>
  );
};

const Phone: React.FC<{ x: number; y: number; s: number; children: React.ReactNode }> = ({ x, y, s, children }) => {
  const w = PHONE.w * s, h = PHONE.h * s, b = 10 * s;
  return (
    <div style={{ position: "absolute", left: x - b, top: y - b }}>
      <div style={{ position: "absolute", left: -10, right: -10, top: h + b * 2 - 10, height: 46, borderRadius: "50%", background: "rgba(0,0,0,.6)", filter: "blur(22px)" }} />
      <div style={{ width: w, height: h, padding: b, background: "#0b0d12", borderRadius: 54 * s, boxShadow: "0 0 0 1.5px #3c424e, 0 30px 70px rgba(0,0,0,.55)", position: "relative" }}>
        <div style={{ width: w, height: h, borderRadius: 45 * s, overflow: "hidden", position: "relative", background: "#000" }}>
          <div style={{ width: PHONE.w, height: PHONE.h, transform: `scale(${s})`, transformOrigin: "0 0", position: "relative" }}>{children}</div>
        </div>
        <div style={{ position: "absolute", left: "50%", top: b + 13 * s, width: 11 * s, height: 11 * s, marginLeft: -5.5 * s, borderRadius: "50%", background: "#0b0d12", boxShadow: "inset 0 0 0 1px #1c2030" }} />
      </div>
    </div>
  );
};

/** schermate nel tempo, con una breve dissolvenza al cambio pagina */
const Screens: React.FC<{ f: number; items: { from: number; render: () => React.ReactNode }[] }> = ({ f, items }) => {
  let i = 0;
  items.forEach((it, k) => { if (f >= it.from) i = k; });
  const a = i > 0 ? tw(f, items[i].from, items[i].from + 8) : 1;
  return (
    <>
      {a < 1 ? <div style={{ position: "absolute", inset: 0 }}>{items[i - 1].render()}</div> : null}
      <div style={{ position: "absolute", inset: 0, opacity: a }}>{items[i].render()}</div>
    </>
  );
};

// ------------------------------------------------------------------ cursore (Mac) e tocco (telefono)
const CURSOR: { f: number; x: number; y: number }[] = [
  { f: S.merchant + 4, x: 840, y: 590 }, { f: EV.mClickName - 2, ...RV.name }, { f: EV.mTypeB + 2, ...RV.name },
  { f: EV.mClickSel - 2, ...RV.select }, { f: EV.mClickSel + 5, ...RV.select }, { f: EV.mClickOpt - 2, ...RV.option },
  { f: EV.mClickOpt + 4, ...RV.option }, { f: EV.mClickSave - 2, ...RV.save }, { f: EV.mToMov + 10, x: RV.save.x + 30, y: RV.save.y + 40 },
];
const CLICKS = [EV.mClickName, EV.mClickSel, EV.mClickOpt, EV.mClickSave];

const Cursor: React.FC<{ f: number }> = ({ f }) => {
  if (f < CURSOR[0].f - 6 || f > CURSOR[CURSOR.length - 1].f + 8) return null;
  let x = CURSOR[0].x, y = CURSOR[0].y;
  for (let i = 1; i < CURSOR.length; i++) {
    const p = tw(f, CURSOR[i - 1].f, CURSOR[i].f, 0, 1, INOUT);
    x += (CURSOR[i].x - CURSOR[i - 1].x) * p; y += (CURSOR[i].y - CURSOR[i - 1].y) * p;
  }
  const o = tw(f, CURSOR[0].f - 6, CURSOR[0].f) * (1 - tw(f, CURSOR[CURSOR.length - 1].f, CURSOR[CURSOR.length - 1].f + 8));
  return (
    <div style={{ position: "absolute", left: x, top: y, opacity: o, zIndex: 50 }}>
      {CLICKS.map((c) => {
        const p = tw(f, c, c + 13);
        return p > 0 && p < 1 ? <span key={c} style={{ position: "absolute", left: -18 * p - 2, top: -18 * p - 2, width: 36 * p + 4, height: 36 * p + 4, borderRadius: "50%",
          border: "2px solid #315cff", opacity: 1 - p, boxSizing: "border-box" }} /> : null;
      })}
      <svg width="20" height="24" viewBox="0 0 20 24" style={{ display: "block", scale: String(1 - 0.12 * Math.max(...CLICKS.map((c) => tw(f, c - 2, c + 1) * (1 - tw(f, c + 1, c + 6))))) }}>
        <path d="M2 1.5v18l4.6-4.3 3 7 2.9-1.3-3-6.8h6.3z" fill="#111" stroke="#fff" strokeWidth="1.6" strokeLinejoin="round" />
      </svg>
    </div>
  );
};

const TAPS = [{ f: EV.cashTapInput, ...CASH_POS.input }, { f: EV.cashTapBtn, ...CASH_POS.button }];
const Taps: React.FC<{ f: number; dark: boolean }> = ({ f, dark }) => (
  <>
    {TAPS.map((t) => {
      const dot = tw(f, t.f - 7, t.f - 1) * (1 - tw(f, t.f + 5, t.f + 13)), p = tw(f, t.f, t.f + 16);
      return dot > 0 || (p > 0 && p < 1) ? (
        <div key={t.f} style={{ position: "absolute", left: t.x, top: t.y, zIndex: 50 }}>
          {p > 0 && p < 1 ? <span style={{ position: "absolute", left: -12 - 30 * p, top: -12 - 30 * p, width: 24 + 60 * p, height: 24 + 60 * p, borderRadius: "50%",
            background: dark ? "rgba(255,255,255,.32)" : "rgba(49,92,255,.28)", opacity: 1 - p }} /> : null}
          <span style={{ position: "absolute", left: -13, top: -13, width: 26, height: 26, borderRadius: "50%", background: dark ? "rgba(255,255,255,.55)" : "rgba(49,92,255,.35)",
            border: `1.5px solid ${dark ? "rgba(255,255,255,.9)" : "rgba(49,92,255,.8)"}`, opacity: dot, scale: String(1.25 - 0.25 * dot), boxSizing: "border-box" }} />
        </div>) : null;
    })}
  </>
);

// ------------------------------------------------------------------ testi
const Words: React.FC<{ text: string; size: number; accent?: string; stagger?: number; start?: number }> = ({ text, size, accent, stagger = 3, start = 0 }) => {
  const f = useCurrentFrame();
  return (
    <span style={{ display: "inline-flex", flexWrap: "wrap", justifyContent: "center", gap: `0 ${size * 0.26}px` }}>
      {text.split(" ").map((w, i) => {
        const p = tw(f, start + i * stagger, start + i * stagger + 14);
        return <span key={i} style={{ display: "inline-block", opacity: Math.min(1, p * 1.5), translate: `0px ${(1 - p) * size * 0.55}px`,
          color: accent && w.replace(/[?.,]/g, "") === accent ? "#7891ff" : "#fff" }}>{w}</span>;
      })}
    </span>
  );
};

const Caption: React.FC<{ text: string; from: number; to: number; size: number; bottom: number }> = ({ text, from, to, size, bottom }) => (
  <Sequence from={from} durationInFrames={to - from} name={`Testo: ${text}`} layout="none">
    <CaptionInner text={text} len={to - from} size={size} bottom={bottom} />
  </Sequence>
);
const CaptionInner: React.FC<{ text: string; len: number; size: number; bottom: number }> = ({ text, len, size, bottom }) => {
  const f = useCurrentFrame();
  const o = tw(f, 0, 8) * (1 - tw(f, len - 9, len - 1));
  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      <div style={{ position: "absolute", left: 0, right: 0, bottom: 0, height: bottom + size * 3.4, opacity: o,
        background: "linear-gradient(to top, rgba(9,12,19,.94) 0%, rgba(9,12,19,.78) 45%, rgba(9,12,19,0) 100%)" }} />
      <div style={{ position: "absolute", left: 80, right: 80, bottom, textAlign: "center", font: `700 ${size}px/1.12 ${FONT}`, letterSpacing: "-.025em",
        opacity: o, textShadow: "0 2px 18px rgba(0,0,0,.5)" }}><Words text={text} size={size} /></div>
    </AbsoluteFill>
  );
};

const Hook: React.FC<{ size: number }> = ({ size }) => {
  const f = useCurrentFrame();
  const out = tw(f, 76, 90, 0, 1, INOUT);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", opacity: 1 - out, translate: `0px ${-out * 80}px` }}>
      <div style={{ font: `800 ${size}px/1.08 ${FONT}`, letterSpacing: "-.035em", textAlign: "center", display: "flex", flexDirection: "column", alignItems: "center" }}>
        <Words text="Sai davvero" size={size} start={4} stagger={6} />
        <Words text="dove finiscono" size={size} start={26} stagger={6} />
        <Words text="i tuoi soldi?" size={size} start={48} stagger={5} accent="soldi" />
      </div>
    </AbsoluteFill>
  );
};

const Brand: React.FC<{ y: number; size: number; len: number }> = ({ y, size, len }) => {
  const f = useCurrentFrame();
  const p = tw(f, 0, 22), o = Math.min(1, p * 1.6) * (1 - tw(f, len - 12, len - 1));
  return (
    <div style={{ position: "absolute", left: 0, right: 0, top: y, display: "flex", justifyContent: "center", alignItems: "center", gap: size * 0.3, opacity: o,
      translate: `0px ${(1 - p) * -30}px` }}>
      <div style={{ scale: String(0.6 + 0.4 * p) }}><Logo size={size} /></div>
      <span style={{ fontFamily: WORDMARK, fontWeight: 700, fontSize: size * 1.02, letterSpacing: "-.01em", color: "#fff", lineHeight: 1 }}>traccia</span>
    </div>
  );
};

// ------------------------------------------------------------------ palco e camera
export const Spot: React.FC<SpotProps> = ({ layout, music, phoneTheme }) => {
  const PT = phoneTheme === "dark" ? DARK : LIGHT;
  const f = useCurrentFrame();
  const { width: W, height: H } = useVideoConfig();
  const g = GEO[layout], wide = layout === "wide";
  const L = g.lap, P = g.ph;
  const lap = (x: number, y: number) => ({ cx: L.x + x * L.s, cy: L.y + y * L.s });
  const fit = (o: { x: number; y: number; s: number }, x: number, y: number, w: number, h: number, m = 0.94) =>
    ({ cx: o.x + (x + w / 2) * o.s, cy: o.y + (y + h / 2) * o.s, s: Math.min(W / (w * o.s), H / (h * o.s)) * m });
  /** inquadratura sul portatile: in verticale il contenuto sta un po' più in alto, sopra telefono e testo */
  const fitL = (x: number, y: number, w: number, h: number, m = 0.94) => {
    const r = fit(L, x, y, w, h, m);
    return wide ? r : { ...r, cy: r.cy + 170 / r.s };
  };
  const all = { cx: W / 2, cy: H / 2, s: 1 };
  const KF: { at: number; d: number; cx: number; cy: number; s: number }[] = [
    { at: 0, d: 1, ...all },
    { at: S.cash + 18, d: 18, ...fit(P, -30, -30, 453, 800, wide ? 0.95 : 0.8) },                    // telefono: contanti
    { at: EV.cashOnMac - 2, d: 22, ...(wide ? fitL(216, 52, 1064, 430) : fitL(216, 52, 660, 430)) },                                 // Mac: la riga compare
    { at: S.merchant + 18, d: 18, ...fitL(216, 140, 560, 410, wide ? 0.92 : 0.9) },               // Mac: scheda esercente
    { at: EV.mCascadeA, d: 16, ...(wide ? fitL(216, 52, 1064, 470, 0.97) : fitL(216, 52, 720, 470, 0.97)) },                              // Mac: righe a cascata
    { at: S.overview + 16, d: 18, ...(wide ? fitL(0, 0, 1280, 800, 0.9) : fitL(216, 52, 700, 560, 0.98)) },                  // Mac: panoramica
    { at: EV.oPhone + 18, d: 18, ...fit(P, 0, 90, 393, 720, wide ? 0.95 : 0.8) },                   // telefono: grafico a 6 mesi
    { at: EV.oForecast + 18, d: 18, ...lap(985, 190), s: wide ? 2.7 : 1.9 },                        // Mac: previsione
    { at: S.budget + 18, d: 18, ...(wide ? fitL(216, 52, 1064, 380, 0.96) : fitL(216, 52, 640, 380, 0.96)) },                              // Mac: budget
    { at: S.bills + 18, d: 18, ...(wide ? fitL(216, 52, 1064, 400, 0.96) : fitL(216, 52, 760, 300, 0.96)) },                               // Mac: ricorrenze
    { at: EV.rNotif + 4, d: 22, ...(wide ? { cx: P.x + 134 - 150, cy: P.y + 150, s: 1.85 } : { cx: W / 2, cy: P.y + 330, s: 1.45 }) },  // telefono: avviso
    { at: S.end + 22, d: 24, ...(wide ? { cx: W / 2, cy: 585, s: 0.92 } : { cx: W / 2, cy: H / 2 + 20, s: 0.96 }) },                   // chiusura
  ];
  let cam = { ...all };
  for (const k of KF.slice(1)) {
    const p = tw(f, k.at - k.d, k.at, 0, 1, INOUT);
    cam = { cx: cam.cx + (k.cx - cam.cx) * p, cy: cam.cy + (k.cy - cam.cy) * p, s: cam.s + (k.s - cam.s) * p };
  }
  cam.s *= 1 + 0.03 * tw(f, S.end + 20, S.total, 0, 1, (x) => x) + 0.02 * tw(f, S.enter + 60, S.cash, 0, 1, (x) => x) * (f < S.cash ? 1 : 0);
  const tx = W / 2 - cam.cx * cam.s, ty = H / 2 - cam.cy * cam.s;

  const lapIn = tw(f, S.enter + 2, S.enter + 44), phIn = tw(f, S.enter + 30, S.enter + 72);
  const stage = f >= S.enter - 2;

  return (
    <AbsoluteFill style={{ background: "#141a25", fontFamily: FONT, color: "#fff", overflow: "hidden" }}>
      {/* sfondo con parallasse leggero */}
      <AbsoluteFill style={{ translate: `${(tx - (W / 2 - W / 2)) * 0.12}px ${ty * 0.12}px`, scale: "1.3",
        background: "radial-gradient(60% 55% at 50% 42%, #33415a 0%, #1f2937 45%, #121722 100%)" }} />
      <AbsoluteFill style={{ translate: `${tx * 0.25}px ${ty * 0.25}px`, opacity: 0.5 }}>
        <div style={{ position: "absolute", left: W * 0.08, top: H * 0.12, width: W * 0.34, height: W * 0.34, borderRadius: "50%", background: "#315cff", filter: "blur(170px)", opacity: 0.32 }} />
        <div style={{ position: "absolute", right: W * 0.02, bottom: H * 0.05, width: W * 0.3, height: W * 0.3, borderRadius: "50%", background: "#0a9aa0", filter: "blur(180px)", opacity: 0.22 }} />
      </AbsoluteFill>

      {stage ? (
        <div style={{ position: "absolute", left: 0, top: 0, width: W, height: H, transformOrigin: "0 0", transform: `translate(${tx}px, ${ty}px) scale(${cam.s})` }}>
          <div style={{ position: "absolute", inset: 0, translate: `0px ${(1 - lapIn) * H * 0.75}px`, opacity: Math.min(1, lapIn * 3) }}>
            <Laptop x={L.x} y={L.y} s={L.s}>
              <Screens f={f} items={[
                { from: 0, render: () => <MacDashboard t={LIGHT} f={f} /> },
                { from: EV.cashAdded + 8, render: () => <MacMovimenti t={LIGHT} f={f} mode="mese" /> },
                { from: S.merchant - 6, render: () => <MacReview t={LIGHT} f={f} /> },
                { from: EV.mToMov, render: () => <MacMovimenti t={LIGHT} f={f} mode="esercente" /> },
                { from: S.overview - 6, render: () => <MacDashboard t={LIGHT} f={f} /> },
                { from: S.budget - 6, render: () => <MacBudget t={LIGHT} f={f} /> },
                { from: S.bills - 6, render: () => <MacRicorrenze t={LIGHT} f={f} /> },
                { from: S.end - 2, render: () => <MacDashboard t={LIGHT} f={f} /> },
              ]} />
              <Cursor f={f} />
            </Laptop>
          </div>
          <div style={{ position: "absolute", inset: 0, translate: `${(1 - phIn) * W * 0.5}px ${(1 - phIn) * 40}px`, opacity: Math.min(1, phIn * 3) }}>
            <Phone x={P.x} y={P.y} s={P.s}>
              <Screens f={f} items={[
                { from: 0, render: () => <PhoneDashboard t={PT} f={f} /> },
                { from: S.cash + 2, render: () => <PhoneContanti t={PT} f={f} /> },
                { from: S.overview - 6, render: () => <PhoneDashboard t={PT} f={f} /> },
              ]} />
              <Taps f={f} dark={PT.dark} />
            </Phone>
          </div>
        </div>
      ) : null}

      <Sequence durationInFrames={S.enter} name="1 · Hook" layout="none"><Hook size={g.hook} /></Sequence>
      <Sequence from={S.enter + 58} durationInFrames={S.cash + 6 - (S.enter + 58)} name="2 · Logo" layout="none"><Brand y={g.logoY} size={g.logo} len={S.cash + 6 - (S.enter + 58)} /></Sequence>
      <Caption text="Una spesa. Due secondi." from={EV.cashAdded + 4} to={S.merchant - 2} size={g.cap} bottom={g.capBottom} />
      <Caption text="Lo nomini una volta. Vale per sempre." from={EV.mToMov + 2} to={S.overview - 2} size={g.cap} bottom={g.capBottom} />
      <Caption text="Sai già come chiuderai il mese." from={EV.oForecast - 8} to={S.budget - 2} size={g.cap} bottom={g.capBottom} />
      <Caption text="Ti avvisa prima di sforare." from={S.budget + 24} to={S.bills - 2} size={g.cap} bottom={g.capBottom} />
      <Caption text="Niente sorprese a fine mese." from={S.bills + 24} to={S.end - 2} size={g.cap} bottom={g.capBottom} />
      <Sequence from={S.end + 14} name="8 · Chiusura" layout="none">
        <Brand y={g.logoY} size={g.logo} len={9999} />
      </Sequence>
      <Caption text="Tutto il tuo budget, ovunque." from={S.end + 26} to={S.total + 30} size={g.cap * 1.12} bottom={g.capBottom} />

      {/* musica: public/music.mp3, già tagliata a 38 s, a 120 BPM e con le dissolvenze (vedi README); senza file lo spot resta muto */}
      {music ? <Audio src={staticFile("music.mp3")} /> : null}
    </AbsoluteFill>
  );
};
