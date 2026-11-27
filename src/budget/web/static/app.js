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

  // ------------------------------------------------------------------ ricerca nelle categorie
  // Ogni <select data-search> diventa un campo in cui si scrive e l'elenco si filtra man mano.
  // Il <select> originale resta nella pagina (nascosto) e riceve il valore: i moduli e gli eventi
  // "change" esistenti continuano a funzionare. Senza JavaScript resta il menu normale.
  const norm = t => (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  let list = null, active = null;          // un solo elenco condiviso, creato al primo uso
  const closeList = () => { if (list) list.hidden = true; if (active) active.inp.setAttribute("aria-expanded", "false"); active = null; };
  function openList(sel, inp, query) {
    if (!list) {
      list = document.createElement("ul");
      list.className = "combo-list"; list.id = "combo-list"; list.setAttribute("role", "listbox");
      document.body.appendChild(list);
      list.addEventListener("pointerdown", e => e.preventDefault());           // non perdere il fuoco
      list.addEventListener("click", e => { const li = e.target.closest("li[data-i]"); if (li && active) choose(active, +li.dataset.i); });
    }
    active = { sel, inp, idx: 0 };
    const words = norm(query).split(/\s+/).filter(Boolean);
    list.replaceChildren();
    let shown = 0;
    Array.from(sel.options).forEach((o, i) => {
      const txt = norm(o.text);
      if (words.length && !words.every(w => txt.includes(w))) return;
      const li = document.createElement("li");
      li.dataset.i = i; li.setAttribute("role", "option"); li.id = "combo-opt-" + shown;
      li.textContent = o.text;
      if (o.selected) li.classList.add("cur");
      list.appendChild(li); shown++;
    });
    if (!shown) { const li = document.createElement("li"); li.className = "none"; li.textContent = "Nessuna categoria trovata"; list.appendChild(li); }
    const r = inp.getBoundingClientRect();
    list.style.left = (r.left + window.scrollX) + "px";
    list.style.top = (r.bottom + window.scrollY + 2) + "px";
    list.style.minWidth = Math.max(r.width, 220) + "px";
    list.hidden = false;
    inp.setAttribute("aria-expanded", "true");
    highlight(0);
  }
  function highlight(n) {
    const items = list.querySelectorAll("li[data-i]");
    if (!items.length || !active) return;
    active.idx = (n + items.length) % items.length;
    items.forEach((li, k) => li.classList.toggle("hl", k === active.idx));
    const li = items[active.idx];
    li.scrollIntoView({ block: "nearest" });
    active.inp.setAttribute("aria-activedescendant", li.id);
  }
  function choose(a, optionIndex) {
    const o = a.sel.options[optionIndex];
    a.inp.value = o.text;
    if (a.sel.selectedIndex !== optionIndex) {
      a.sel.selectedIndex = optionIndex;
      a.sel.dispatchEvent(new Event("change", { bubbles: true }));
    }
    closeList();
    a.inp.blur();
  }
  document.querySelectorAll("select[data-search]").forEach(sel => {
    const wrap = document.createElement("span");
    wrap.className = "combo";
    const inp = document.createElement("input");
    inp.type = "text"; inp.className = "combo-input"; inp.autocomplete = "off"; inp.spellcheck = false;
    inp.placeholder = "Scrivi per cercare…";
    inp.setAttribute("role", "combobox"); inp.setAttribute("aria-autocomplete", "list");
    inp.setAttribute("aria-expanded", "false"); inp.setAttribute("aria-controls", "combo-list");
    inp.setAttribute("aria-label", sel.getAttribute("aria-label") || "categoria");
    inp.value = sel.selectedOptions[0] ? sel.selectedOptions[0].text : "";
    sel.parentNode.insertBefore(wrap, sel);
    wrap.append(inp, sel);
    sel.classList.add("combo-native"); sel.tabIndex = -1; sel.setAttribute("aria-hidden", "true");
    sel.addEventListener("change", () => { inp.value = sel.selectedOptions[0] ? sel.selectedOptions[0].text : ""; });
    inp.addEventListener("focus", () => { inp.select(); openList(sel, inp, ""); });
    inp.addEventListener("input", () => openList(sel, inp, inp.value));
    inp.addEventListener("keydown", e => {
      if (!active || active.inp !== inp) { if (e.key === "ArrowDown") openList(sel, inp, ""); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); highlight(active.idx + 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); highlight(active.idx - 1); }
      else if (e.key === "Enter") {
        e.preventDefault();
        const li = list.querySelectorAll("li[data-i]")[active.idx];
        if (li) choose(active, +li.dataset.i);
      } else if (e.key === "Escape") { inp.value = sel.selectedOptions[0] ? sel.selectedOptions[0].text : ""; closeList(); inp.blur(); }
    });
    inp.addEventListener("blur", () => setTimeout(() => {
      if (document.activeElement === inp) return;
      inp.value = sel.selectedOptions[0] ? sel.selectedOptions[0].text : "";   // niente scelta = resta com'era
      if (active && active.inp === inp) closeList();
    }, 120));
  });
  window.addEventListener("resize", closeList);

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
