// Valori ricavati da src/budget/web/static/app.css dell'app (tema chiaro e scuro).
import { Easing, interpolate } from "remotion";

export type Theme = {
  dark: boolean;
  page: string; surface1: string; surface2: string; border: string; borderStrong: string;
  text1: string; text2: string; text3: string; accent: string; link: string;
  ok: string; warn: string; warnFill: string; crit: string; reviewBg: string;
  series1: string; series2: string; cats: string[]; grid: string;
  chromeBg: string; chromeBg2: string; chromeBorder: string; chromeMuted: string; chromeText2: string;
  shadowCard: string;
};

export const LIGHT: Theme = {
  dark: false,
  page: "#f6f6f4", surface1: "#ffffff", surface2: "#f1f1ee", border: "#e5e4df", borderStrong: "#d2d1ca",
  text1: "#141413", text2: "#55544f", text3: "#8b8a84", accent: "#315cff", link: "#315cff",
  ok: "#17803a", warn: "#9a6100", warnFill: "#e3a008", crit: "#c93838", reviewBg: "#fdf7e7",
  series1: "#0a9aa0", series2: "#d97706",
  cats: ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6"], grid: "#ecebe6",
  chromeBg: "#1f2937", chromeBg2: "#2b3646", chromeBorder: "#2e3a4b", chromeMuted: "#9ca3af", chromeText2: "#e5e7eb",
  shadowCard: "0 1px 2px rgba(16,24,40,.06), 0 3px 10px rgba(16,24,40,.08)",
};

export const DARK: Theme = {
  dark: true,
  page: "#0f0f10", surface1: "#161617", surface2: "#1f1f21", border: "#2a2a2d", borderStrong: "#3a3a3e",
  text1: "#ededeb", text2: "#b5b4ae", text3: "#85847f", accent: "#315cff", link: "#7891ff",
  ok: "#3fb25a", warn: "#f0b429", warnFill: "#d99a06", crit: "#ef6b6b", reviewBg: "#241f12",
  series1: "#14a8ad", series2: "#d4860f",
  cats: ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#0ca30c", "#9085e9"], grid: "#232325",
  chromeBg: "#273142", chromeBg2: "#323d50", chromeBorder: "#344055", chromeMuted: "#a3abb8", chromeText2: "#e5e7eb",
  shadowCard: "inset 0 1px 0 rgba(255,255,255,.04), 0 1px 2px rgba(0,0,0,.5), 0 4px 14px rgba(0,0,0,.4)",
};

export const TILE = {
  accent: "linear-gradient(135deg, #2c55f5 0%, #315cff 55%, #4673ff 100%)",
  in: "linear-gradient(135deg, #0b6b6d 0%, #0e7c7e 60%, #11898b 100%)",
  out: "linear-gradient(135deg, #9c4807 0%, #b45309 60%, #c25e0b 100%)",
};
export const NAV_ON = "linear-gradient(90deg, #2c55f5 0%, #315cff 45%, #4a78ff 100%)";
export const FONT = '-apple-system, BlinkMacSystemFont, system-ui, "Segoe UI", sans-serif';
export const WORDMARK = '"Avenir Next", Avenir, "Nunito Sans", system-ui, sans-serif';
export const MONO = 'ui-monospace, "SF Mono", Menlo, monospace';

// ------------------------------------------------------------------ animazione
export const OUT = Easing.bezier(0.16, 1, 0.3, 1); // arrivo morbido (tipo molla smorzata)
export const INOUT = Easing.bezier(0.65, 0, 0.35, 1);
/** interpolazione con arresto ai bordi */
export const tw = (f: number, a: number, b: number, from = 0, to = 1, easing = OUT) =>
  interpolate(f, [a, b], [from, to], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing });
export const mixColor = (a: string, b: string, p: number) => {
  const h = (s: string) => [1, 3, 5].map((i) => parseInt(s.slice(i, i + 2), 16));
  const [x, y] = [h(a), h(b)];
  return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * Math.max(0, Math.min(1, p)))).join(",")})`;
};
