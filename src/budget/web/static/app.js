"use strict";
(() => {
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";

  async function post(url, body) {
    const r = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf, "X-Requested-With": "fetch" },
      body: JSON.stringify(body),
    });
    if (r.status === 401) { location.href = "/login"; return null; }
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || data.detail || "errore");
    return data;
  }

  // Copia della chiave 2FA (per inserirla a mano nell'app di autenticazione)
  document.getElementById("copy-secret")?.addEventListener("click", async (e) => {
    const b = e.currentTarget;
    try { await navigator.clipboard.writeText(b.dataset.secret); b.textContent = "Copiata ✓"; }
    catch { b.textContent = b.dataset.secret; }
  });

  // Menu su telefono
  const menubtn = document.getElementById("menubtn"), navwrap = document.getElementById("navwrap");
  menubtn?.addEventListener("click", () => {
    const open = navwrap.classList.toggle("open");
    menubtn.setAttribute("aria-expanded", open ? "true" : "false");
    menubtn.textContent = open ? "✕" : "☰";
  });

  // Selettore del conto: cambia subito al cambio di selezione
  document.querySelectorAll("select.autosubmit").forEach(sel => sel.addEventListener("change", () => sel.form.submit()));

  // Selettore del mese: pannello con anno e 12 mesi
  const mbtn = document.getElementById("monthbtn"), mpop = document.getElementById("monthpop");
  if (mbtn && mpop) {
    const NAMES = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"];
    const cur = mpop.dataset.current, today = mpop.dataset.today;
    const has = new Set((mpop.dataset.months || "").split(",").filter(Boolean));
    let year = parseInt(cur.slice(0, 4), 10);
    const minYear = Math.min(year, ...[...has].map(m => parseInt(m.slice(0, 4), 10)));
    const maxYear = parseInt(today.slice(0, 4), 10);
    const grid = mpop.querySelector(".mgrid"), ylab = mpop.querySelector(".year");
    const draw = () => {
      ylab.textContent = year;
      grid.replaceChildren();
      NAMES.forEach((n, i) => {
        const ym = `${year}-${String(i + 1).padStart(2, "0")}`;
        let el;
        if (ym > today) { el = document.createElement("span"); el.className = "off"; }
        else {
          el = document.createElement("a");
          el.href = mpop.dataset.base + ym;
          if (has.has(ym)) el.classList.add("has");
          if (ym === cur) el.classList.add("cur");
          el.title = has.has(ym) ? "ci sono movimenti" : "nessun movimento";
        }
        el.textContent = n;
        grid.appendChild(el);
      });
      mpop.querySelector('[data-step="-1"]').disabled = year <= minYear - 1;
      mpop.querySelector('[data-step="1"]').disabled = year >= maxYear;
    };
    mpop.querySelectorAll("[data-step]").forEach(b => b.addEventListener("click", e => {
      e.stopPropagation(); year += parseInt(b.dataset.step, 10); draw();
    }));
    const close = () => { mpop.hidden = true; mbtn.setAttribute("aria-expanded", "false"); };
    mbtn.addEventListener("click", e => {
      e.stopPropagation();
      if (mpop.hidden) { year = parseInt(cur.slice(0, 4), 10); draw(); mpop.hidden = false; mbtn.setAttribute("aria-expanded", "true"); }
      else close();
    });
    mpop.addEventListener("click", e => e.stopPropagation());
    document.addEventListener("click", close);
    document.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
  }

  // Larghezze delle barre orizzontali (niente stili inline: CSP)
  document.querySelectorAll(".hbar .fill[data-w], .mfill[data-w], .split .seg[data-w]")
    .forEach(el => { el.style.width = el.dataset.w + "%"; });

  // Tooltip per grafici e barre
  const tip = document.getElementById("tip");
  document.addEventListener("mousemove", e => {
    const t = e.target.closest?.("[data-tip]");
    if (!t || !tip) { if (tip) tip.hidden = true; return; }
    tip.textContent = t.dataset.tip;
    tip.hidden = false;
    const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    tip.style.left = x + "px";
    tip.style.top = (e.clientY + 14) + "px";
  });

  // Conferme
  document.addEventListener("click", e => {
    const b = e.target.closest?.("[data-confirm]");
    if (b && !confirm(b.dataset.confirm)) e.preventDefault();
  });

  // Cambio categoria + proposta di regola
  const box = document.getElementById("proposal");
  let pending = null;
  document.querySelectorAll("select.catsel").forEach(sel => {
    sel.addEventListener("change", async () => {
      sel.disabled = true;
      try {
        const res = await post(`/movimenti/${sel.dataset.tx}/categoria`, { category_id: sel.value });
        if (!res) return;
        const row = document.getElementById("tx-" + sel.dataset.tx);
        row.classList.remove("review");
        row.classList.toggle("xfer", res.kind === "transfer");
        if (res.proposal && box) {
          pending = res.proposal;
          const p = res.proposal;
          const fieldName = { merchant: "esercente", counterparty: "controparte" }[p.field] || p.field;
          document.getElementById("proposal-text").textContent =
            `Creo una regola? Quando ${fieldName} è «${p.pattern}» → ${p.category_name}` +
            (p.other_matches ? ` (si applica subito ad altri ${p.other_matches} movimenti)` : "");
          box.hidden = false;
        }
      } catch (err) { alert("Errore: " + err.message); }
      finally { sel.disabled = false; }
    });
  });
  document.getElementById("proposal-no")?.addEventListener("click", () => { box.hidden = true; pending = null; });
  document.getElementById("proposal-yes")?.addEventListener("click", async () => {
    if (!pending) return;
    try {
      const res = await post("/regole/da-proposta", pending);
      box.hidden = true;
      if (res && res.applied) location.reload();
    } catch (err) { alert("Errore: " + err.message); }
  });
})();
