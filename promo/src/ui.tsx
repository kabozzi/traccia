// Mattoni dell'interfaccia di traccia, ricostruiti dai template e dal CSS dell'app.
import React from "react";
import { ALL_ACCOUNTS } from "../demo-data";
import { ICONS } from "./icons";
import { FONT, NAV_ON, Theme, WORDMARK } from "./theme";

export const MAC = { w: 1280, h: 800 };
export const PHONE = { w: 393, h: 852 };

export const Icon: React.FC<{ name: string; size?: number; color?: string }> = ({ name, size = 20, color = "currentColor" }) => (
  <svg viewBox={ICONS[name].vb} width={size} height={size} style={{ flex: "none", fill: color, display: "block" }}
       dangerouslySetInnerHTML={{ __html: ICONS[name].body }} />
);

/** marchio dell'app: stesso disegno di static/traccia-icon.svg */
export const Logo: React.FC<{ size: number }> = ({ size }) => (
  <svg viewBox="0 0 100 100" width={size} height={size} style={{ display: "block", flex: "none" }}>
    <rect width="100" height="100" rx="27" fill="#315cff" />
    <polyline points="24.6,64.7 42.5,45.5 56.3,55.7 76,33.5" fill="none" stroke="#fff" strokeWidth="6.6" strokeLinecap="round" strokeLinejoin="round" />
    <g fill="#fff"><circle cx="24.6" cy="64.7" r="4.4" /><circle cx="42.5" cy="45.5" r="4" /><circle cx="56.3" cy="55.7" r="4" /><circle cx="76" cy="33.5" r="6.8" /></g>
  </svg>
);

export const Card: React.FC<{ t: Theme; style?: React.CSSProperties; children: React.ReactNode }> = ({ t, style, children }) => (
  <section style={{ background: t.surface1, border: `1px solid ${t.border}`, borderRadius: 10, padding: "16px 18px",
    boxShadow: t.shadowCard, marginBottom: 16, ...style }}>{children}</section>
);
export const H2: React.FC<{ children: React.ReactNode; style?: React.CSSProperties }> = ({ children, style }) => (
  <h2 style={{ fontSize: 16, fontWeight: 600, margin: 0, letterSpacing: "-.01em", ...style }}>{children}</h2>
);

const NAV = [["Panoramica", "dashboard"], ["Movimenti", "receipt-long"], ["Contanti", "payments"], ["Budget", "savings"],
             ["Da rivedere", "fact-check"], ["Report", "bar-chart"]] as const;

/** versione Mac: barra in alto e menu a sinistra in «ardesia», contenuto a destra */
export const MacShell: React.FC<{ t: Theme; active: string; children: React.ReactNode }> = ({ t, active, children }) => (
  <div style={{ width: MAC.w, height: MAC.h, background: t.page, color: t.text1, font: `14px/1.45 ${FONT}`,
    fontVariantNumeric: "tabular-nums", position: "relative", overflow: "hidden", WebkitFontSmoothing: "antialiased" }}>
    <div style={{ position: "absolute", inset: "0 0 auto 0", height: 52, background: t.chromeBg, display: "flex", alignItems: "center",
      gap: 8, padding: "0 12px", boxShadow: "0 2px 12px rgba(0,0,0,.55)", zIndex: 3, borderBottom: `1px solid ${t.chromeBorder}` }}>
      <span style={{ color: t.chromeText2, padding: 6 }}><Icon name="menu" size={22} /></span>
      <span style={{ display: "inline-flex", alignItems: "center", gap: 9, color: "#fff" }}>
        <Logo size={26} /><span style={{ fontFamily: WORDMARK, fontWeight: 700, fontSize: 20, letterSpacing: "-.01em", lineHeight: 1 }}>traccia</span>
      </span>
      <span style={{ display: "flex", alignItems: "center", gap: 6, marginLeft: 16, padding: "0 10px", height: 34, borderRadius: 8,
        background: t.chromeBg2, border: `1px solid ${t.chromeBorder}` }}>
        <span style={{ color: t.chromeMuted, fontSize: 11, fontWeight: 600, textTransform: "uppercase", letterSpacing: ".05em" }}>Conto</span>
        <span style={{ color: "#fff", fontWeight: 650, minWidth: 140 }}>{ALL_ACCOUNTS}</span>
        <Chevron color={t.chromeMuted} />
      </span>
      <span style={{ marginLeft: "auto", color: t.chromeText2, padding: 6 }}><Icon name="settings" size={22} /></span>
    </div>
    <div style={{ position: "absolute", top: 52, left: 0, bottom: 0, width: 216, background: t.chromeBg, padding: "16px 12px",
      boxShadow: "4px 0 14px rgba(0,0,0,.35)", zIndex: 2, borderRight: `1px solid ${t.chromeBorder}` }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        {NAV.map(([label, icon]) => {
          const on = label === active;
          return (
            <div key={label} style={{ display: "flex", alignItems: "center", gap: 10, padding: "7px 10px 7px 22px", margin: "0 -6px 0 -12px",
              color: on ? "#fff" : t.chromeText2, fontWeight: 500, background: on ? NAV_ON : "transparent" }}>
              <Icon name={icon} color={on ? "#fff" : t.chromeMuted} />{label}
            </div>
          );
        })}
      </div>
    </div>
    <div style={{ position: "absolute", top: 52, left: 216, right: 0, bottom: 0, padding: 24, overflow: "hidden" }}>{children}</div>
  </div>
);

export const Chevron: React.FC<{ color: string; size?: number }> = ({ color, size = 12 }) => (
  <svg viewBox="0 0 12 12" width={size} height={size}><path d="M3 4.5l3 3 3-3" fill="none" stroke={color} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
);

const TABS = [["Panoramica", "dashboard"], ["Movimenti", "receipt-long"], ["Contanti", "payments"], ["Budget", "savings"], ["Report", "bar-chart"]] as const;

/** versione iPhone: pastiglia del conto, ingranaggio, barra a schede in vetro */
export const PhoneShell: React.FC<{ t: Theme; active: string; title: React.ReactNode; badge?: number; overlay?: React.ReactNode;
  children: React.ReactNode }> = ({ t, active, title, badge, overlay, children }) => (
  <div style={{ width: PHONE.w, height: PHONE.h, background: t.page, color: t.text1, font: `16px/1.4 ${FONT}`,
    fontVariantNumeric: "tabular-nums", position: "relative", overflow: "hidden", WebkitFontSmoothing: "antialiased" }}>
    {/* barra di stato generica */}
    <div style={{ position: "absolute", top: 16, left: 30, right: 28, display: "flex", justifyContent: "space-between", alignItems: "center",
      fontSize: 15, fontWeight: 600, zIndex: 5 }}>
      <span>10:24</span>
      <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <svg width="18" height="12" viewBox="0 0 18 12">{[0, 1, 2, 3].map((i) => <rect key={i} x={i * 4.6} y={9 - i * 3} width="3" height={3 + i * 3} rx="1" fill={t.text1} />)}</svg>
        <span style={{ width: 25, height: 12, borderRadius: 4, border: `1.5px solid ${t.text2}`, padding: 1.5, boxSizing: "border-box", display: "block" }}>
          <span style={{ display: "block", width: "78%", height: "100%", background: t.text1, borderRadius: 1.5 }} /></span>
      </span>
    </div>
    <div style={{ position: "absolute", top: 54, left: 16, right: 16, display: "flex", justifyContent: "space-between", alignItems: "center", zIndex: 4 }}>
      <span style={{ display: "inline-flex", alignItems: "center", gap: 8, height: 40, padding: "0 14px", borderRadius: 20, background: t.surface1,
        border: `1px solid ${t.border}`, fontWeight: 600, fontSize: 15, boxShadow: "0 1px 2px rgba(16,24,40,.08), 0 2px 8px rgba(16,24,40,.06)" }}>
        <span style={{ color: t.text3, letterSpacing: 1 }}>⋯</span>{ALL_ACCOUNTS}<Chevron color={t.text3} size={10} /></span>
      <span style={{ width: 40, height: 40, borderRadius: 20, background: t.surface1, border: `1px solid ${t.border}`, display: "grid", placeItems: "center", color: t.text2 }}>
        <Icon name="settings" size={21} /></span>
    </div>
    <div style={{ position: "absolute", top: 108, left: 0, right: 0, bottom: 0, padding: "0 16px", overflow: "hidden" }}>
      <h1 style={{ fontSize: 28, fontWeight: 700, letterSpacing: "-.02em", margin: "0 0 12px", lineHeight: 1.2 }}>{title}</h1>
      {children}
    </div>
    {/* barra a schede: vetro */}
    <div style={{ position: "absolute", left: 12, right: 12, bottom: 18, height: 62, borderRadius: 31, display: "flex", alignItems: "center",
      padding: "0 6px", zIndex: 6,
      background: t.dark ? "linear-gradient(170deg, rgba(255,255,255,.12) 0%, rgba(255,255,255,.03) 50%, rgba(255,255,255,.07) 100%)"
                         : "linear-gradient(170deg, rgba(255,255,255,.24) 0%, rgba(255,255,255,.06) 50%, rgba(255,255,255,.14) 100%)",
      backdropFilter: "blur(5px) saturate(2) contrast(1.05)", border: `1px solid ${t.dark ? "rgba(255,255,255,.2)" : "rgba(255,255,255,.65)"}`,
      boxShadow: t.dark ? "inset 0 1px 0 rgba(255,255,255,.3), 0 8px 24px rgba(0,0,0,.5)" : "inset 0 1px 0 rgba(255,255,255,.95), 0 8px 24px rgba(15,23,42,.16)" }}>
      {TABS.map(([label, icon]) => {
        const on = label === active;
        return (
          <div key={label} style={{ flex: 1, height: 50, borderRadius: 25, display: "flex", flexDirection: "column", alignItems: "center",
            justifyContent: "center", gap: 2, fontSize: 10.5, fontWeight: 600, position: "relative",
            color: on ? (t.dark ? "#9db0ff" : t.accent) : t.text1, background: on ? "rgba(49,92,255,.22)" : "transparent",
            textShadow: t.dark ? "0 0 3px rgba(0,0,0,.9)" : "0 0 3px rgba(255,255,255,.9)" }}>
            <Icon name={icon} size={22} />{label}
            {label === "Movimenti" && badge ? <span style={{ position: "absolute", top: 2, right: 14, minWidth: 16, height: 16, borderRadius: 8,
              background: "#e5484d", color: "#fff", fontSize: 10, fontWeight: 700, display: "grid", placeItems: "center", textShadow: "none" }}>{badge}</span> : null}
          </div>
        );
      })}
    </div>
    {overlay}
  </div>
);

/** campo, selettore e pulsante come nell'app (altezza 34 su Mac; testo 16 su telefono) */
export const fieldStyle = (t: Theme, focus = false, mobile = false): React.CSSProperties => ({
  height: mobile ? 44 : 34, borderRadius: 8, border: `1px solid ${focus ? t.accent : t.borderStrong}`, background: t.surface1,
  padding: "0 10px", display: "flex", alignItems: "center", fontSize: mobile ? 16 : 14, boxSizing: "border-box",
  boxShadow: focus ? `0 0 0 3px ${t.dark ? "rgba(120,145,255,.45)" : "rgba(49,92,255,.30)"}` : "none", color: t.text1,
});
export const Primary: React.FC<{ t: Theme; children: React.ReactNode; pressed?: number; mobile?: boolean; style?: React.CSSProperties }> =
  ({ children, pressed = 0, mobile, style }) => (
  <span style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", height: mobile ? 44 : 34, padding: "0 12px", borderRadius: 8,
    background: "#315cff", color: "#fff", fontWeight: 500, fontSize: mobile ? 16 : 14, scale: String(1 - 0.04 * pressed),
    filter: `brightness(${1 - 0.12 * pressed})`, ...style }}>{children}</span>
);
export const Caret: React.FC<{ on: boolean; color: string; h?: number }> = ({ on, color, h = 18 }) => (
  <span style={{ display: "inline-block", width: 2, height: h, background: color, marginLeft: 1, opacity: on ? 1 : 0, borderRadius: 1 }} />
);
