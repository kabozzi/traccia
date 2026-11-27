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

  // Selettore del conto: cambia subito al cambio di selezione
  document.querySelectorAll("select.autosubmit").forEach(sel => sel.addEventListener("change", () => sel.form.submit()));

  // Larghezze delle barre orizzontali (niente stili inline: CSP)
  document.querySelectorAll(".hbar .fill[data-w]").forEach(el => { el.style.width = el.dataset.w + "%"; });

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
