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
  // trasforma un <select data-search> in campo con ricerca (anche per i contenuti caricati dopo, es. il dettaglio)
  function makeCombo(sel) {
    if (sel.classList.contains("combo-native")) return;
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
  }
  document.querySelectorAll("select[data-search]").forEach(makeCombo);
  window.addEventListener("resize", closeList);

  // Filtri di Movimenti: chiusi su telefono (il riepilogo mostra quelli attivi), sempre aperti su schermo grande
  const narrow = window.matchMedia("(max-width: 760px)");
  const syncFilters = () => document.querySelectorAll("details[data-mobile-closed]").forEach(d => { d.open = !narrow.matches; });
  syncFilters();
  narrow.addEventListener?.("change", syncFilters);

  // Menu a sinistra (☰) e pannello Impostazioni (⚙). Su schermo grande il menu è fisso e si può nascondere
  // (la scelta resta su questo dispositivo); su telefono si apre sopra la pagina.
  const body = document.body, scrim = document.getElementById("scrim");
  const sidebtn = document.getElementById("sidebtn"), setbtn = document.getElementById("setbtn");
  const settings = document.getElementById("settings");
  const small = window.matchMedia("(max-width: 900px)");
  const store = { get: k => { try { return localStorage.getItem(k); } catch { return null; } },
                  set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* modalità privata */ } } };
  const syncScrim = () => {
    const over = body.classList.contains("side-open") || body.classList.contains("settings-open") || body.classList.contains("tx-open");
    if (scrim) scrim.hidden = !over;
    document.documentElement.classList.toggle("noscroll", over);
  };
  const sideState = () => {
    const shown = small.matches ? body.classList.contains("side-open") : !body.classList.contains("side-collapsed");
    sidebtn?.setAttribute("aria-expanded", shown ? "true" : "false");
  };
  if (store.get("budget.side") === "hidden") body.classList.add("side-collapsed");
  sideState();
  sidebtn?.addEventListener("click", () => {
    if (small.matches) body.classList.toggle("side-open");
    else store.set("budget.side", body.classList.toggle("side-collapsed") ? "hidden" : "shown");
    sideState(); syncScrim();
  });
  const setSettings = open => {
    if (!settings) return;
    settings.hidden = !open; body.classList.toggle("settings-open", open);
    setbtn?.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) settings.querySelector("a, button")?.focus();
    syncScrim();
  };
  setbtn?.addEventListener("click", () => setSettings(settings.hidden));
  document.getElementById("setclose")?.addEventListener("click", () => { setSettings(false); setbtn?.focus(); });
  scrim?.addEventListener("click", () => { body.classList.remove("side-open"); setSettings(false); closeTx(); sideState(); });
  // Dettaglio del movimento: pannello caricato al clic (senza JavaScript il link apre la pagina di dettaglio)
  const txpanel = document.getElementById("txpanel"), txbody = document.getElementById("txbody");
  let txFrom = null;
  function closeTx() {
    if (!txpanel || txpanel.hidden) return;
    txpanel.hidden = true; body.classList.remove("tx-open"); syncScrim();
    txFrom?.focus(); txFrom = null;
  }
  async function openTx(id, from) {
    if (!txpanel) return false;
    const r = await fetch(`/movimenti/${id}?frag=1`, { credentials: "same-origin" });
    if (!r.ok || r.redirected) return false;
    txbody.innerHTML = await r.text();
    const back = txbody.querySelector('input[name="back"]');
    if (back) back.value = location.pathname + location.search + "#tx-" + id;
    txbody.querySelectorAll("select[data-search]").forEach(makeCombo);
    const dsel = txbody.querySelector("select.catsel-d");
    dsel?.addEventListener("change", async () => {
      const ok = txbody.querySelector(".txd-catok");
      const rowSel = window.tracciaCatToSelect ? window.tracciaCatToSelect(dsel.dataset.tx) : null;
      if (rowSel) {            // stessa logica dell'elenco: salva, aggiorna la riga, propone la regola
        rowSel.value = dsel.value; rowSel.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        try { await post(`/movimenti/${dsel.dataset.tx}/categoria`, { category_id: dsel.value }); }
        catch (err) { if (ok) { ok.textContent = "Errore: " + err.message; ok.hidden = false; } return; }
      }
      if (ok) { ok.textContent = "✓ Categoria salvata"; ok.hidden = false; }
      const src = txbody.querySelector(".txd-catsrc"); if (src) src.textContent = "· scelta tua";
    });
    txpanel.hidden = false; body.classList.add("tx-open"); syncScrim();
    txFrom = from; document.getElementById("txclose")?.focus();
    return true;
  }
  document.getElementById("txclose")?.addEventListener("click", closeTx);
  document.addEventListener("click", async e => {
    const a = e.target.closest?.("a[data-txd]");
    if (!a || !txpanel || e.metaKey || e.ctrlKey) return;
    e.preventDefault();
    if (!(await openTx(a.dataset.txd, a))) location.href = a.href;   // se non riesce, apre la pagina di dettaglio
  });
  document.addEventListener("click", e => {
    const tr = e.target.closest?.("table.tx tbody tr");
    if (!tr || e.target.closest("a, button, input, select, textarea, .combo, details")) return;   // non sui controlli
    tr.querySelector("a[data-txd]")?.click();
  });

  // «Mostra altri»: aggiunge le righe successive senza ricaricare la pagina
  document.addEventListener("click", async e => {
    const m = e.target.closest?.("#more");
    if (!m) return;
    e.preventDefault();
    if (m.dataset.busy) return;
    m.dataset.busy = "1";
    const label = m.textContent;
    m.textContent = "Carico…";
    const tbody = document.querySelector("table.tx tbody");
    // in «Da rivedere» le righe sistemate spariscono: si riparte da quelle ancora visibili
    const review = !!document.querySelector("table.tx[data-review]");
    const offset = review ? [...tbody.rows].filter(r => !r.hidden && r.classList.contains("review")).length : m.dataset.offset;
    try {
      const r = await fetch(`${m.dataset.base}&offset=${offset}&frag=rows`, { credentials: "same-origin" });
      if (!r.ok || r.redirected) { location.href = m.href; return; }
      const html = await r.text();
      const known = new Set([...tbody.rows].map(x => x.id));
      const tmp = document.createElement("tbody"); tmp.innerHTML = html;
      [...tmp.rows].forEach(row => { if (!known.has(row.id)) tbody.appendChild(row); });
      const next = r.headers.get("X-Next-Offset"), shown = r.headers.get("X-Shown");
      const sh = document.getElementById("shown"); if (sh && shown) sh.textContent = shown;
      if (next) { m.dataset.offset = next; m.href = `${m.dataset.base}&offset=${next}`; m.textContent = label; }
      else m.parentElement.remove();
    } catch { location.href = m.href; }
    finally { delete m.dataset.busy; }
  });

  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    closeTx();
    if (settings && !settings.hidden) { setSettings(false); setbtn?.focus(); }
    if (body.classList.contains("side-open")) { body.classList.remove("side-open"); sideState(); syncScrim(); }
  });
  small.addEventListener?.("change", () => { body.classList.remove("side-open"); sideState(); syncScrim(); });

  // iPhone: menu del conto (pulsante «⋯ Conto ▾» in alto)
  const accbtn = document.getElementById("accbtn"), accmenu = document.getElementById("accmenu");
  const setAcc = open => { if (!accmenu) return; accmenu.hidden = !open; accbtn?.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) accmenu.querySelector('button[aria-checked="true"]')?.focus(); };
  accbtn?.addEventListener("click", e => { e.stopPropagation(); setAcc(accmenu.hidden); });
  document.addEventListener("click", e => { if (accmenu && !accmenu.hidden && !accmenu.contains(e.target)) setAcc(false); });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && accmenu && !accmenu.hidden) { setAcc(false); accbtn?.focus(); } });

  // iPhone: schede precaricate in sottofondo (cambio scheda immediato) e avvio al primo tocco del dito
  const tabbar = document.querySelector(".tabbar");
  if (tabbar && getComputedStyle(tabbar).display !== "none") {
    const tabs = [...tabbar.querySelectorAll("a.tab")];
    const warm = a => {
      if (a.dataset.warm || a.classList.contains("on")) return;
      a.dataset.warm = "1";
      fetch(a.href, { credentials: "same-origin", headers: { "X-Prefetch": "1" } }).catch(() => { delete a.dataset.warm; });
    };
    const idle = window.requestIdleCallback || (f => setTimeout(f, 1200));
    const warmAll = () => tabs.forEach((a, i) => setTimeout(() => warm(a), 200 + i * 250));
    idle(warmAll);
    // dati cambiati (modifica fatta qui senza ricaricare, o movimenti nuovi dalla banca): le schede puntano
    // alla nuova versione e vengono precaricate di nuovo, così non si vede mai la copia vecchia
    const setVersion = v => {
      if (!v) return;
      tabs.forEach(a => {
        const u = new URL(a.href, location.href);
        if (u.searchParams.get("_v") === v) return;
        u.searchParams.set("_v", v); a.href = u.pathname + u.search; delete a.dataset.warm;
      });
      idle(warmAll);
    };
    const checkVersion = () => fetch("/versione", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(r => r.ok ? r.json() : null).then(j => j && setVersion(j.v)).catch(() => {});
    const nativeFetch = window.fetch.bind(window);
    window.fetch = (input, init) => nativeFetch(input, init).then(r => {
      const m = ((init && init.method) || (input instanceof Request ? input.method : "GET")).toUpperCase();
      if (m !== "GET" && r.ok) checkVersion();          // dopo ogni modifica (categoria, nota, abbinamento…)
      return r;
    });
    document.addEventListener("visibilitychange", () => {   // l'app torna in primo piano: versione e schede aggiornate
      if (document.visibilityState === "visible") { tabs.forEach(a => delete a.dataset.warm); checkVersion(); }
    });
    tabs.forEach(a => a.addEventListener("pointerdown", e => {
      if (e.pointerType === "mouse" || a.classList.contains("on")) return;
      location.href = a.href;          // non aspetta il rilascio del dito
    }));
  }

  // Selettore del conto: cambia subito al cambio di selezione
  document.querySelectorAll("select.autosubmit").forEach(sel => sel.addEventListener("change", () => {
    // Statistiche: «intervallo libero» mostra i due mesi e aspetta «Applica»; cambiando categoria si azzera la sottocategoria
    if (sel.id === "s_periodo" && sel.value === "libero") {
      sel.form.querySelectorAll(".s-range").forEach(el => el.classList.remove("off"));
      return;
    }
    if (sel.name === "s_cat" && sel.form.elements.s_sub) sel.form.elements.s_sub.value = "";
    sel.form.submit();
  }));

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
    // il pannello si apre sotto il pulsante e viene spostato quanto basta per restare dentro lo schermo
    // (su iPhone il pulsante del mese è a sinistra: allineato a destra usciva dal bordo)
    const fitPop = () => {
      const base = mpop.parentElement.offsetWidth - mpop.offsetWidth;   // allineato a destra del pulsante
      mpop.style.right = "auto"; mpop.style.left = base + "px";
      const vw = document.documentElement.clientWidth, m = 8, r = mpop.getBoundingClientRect();
      let shift = 0;
      if (r.right > vw - m) shift = vw - m - r.right;
      if (r.left + shift < m) shift = m - r.left;
      mpop.style.left = (base + shift) + "px";
    };
    window.addEventListener("resize", () => { if (!mpop.hidden) fitPop(); });
    mbtn.addEventListener("click", e => {
      e.stopPropagation();
      if (mpop.hidden) { year = parseInt(cur.slice(0, 4), 10); draw(); mpop.hidden = false; mbtn.setAttribute("aria-expanded", "true"); fitPop(); }
      else close();
    });
    mpop.addEventListener("click", e => e.stopPropagation());
    document.addEventListener("click", close);
    document.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
  }

  // Statistiche: il grafico con molti mesi parte dai più recenti (a destra)
  document.querySelectorAll(".statchart").forEach(el => { el.scrollLeft = el.scrollWidth; });

  // Larghezze delle barre orizzontali (niente stili inline: CSP)
  document.querySelectorAll(".hbar .fill[data-w], .mfill[data-w], .split .seg[data-w]")
    .forEach(el => { el.style.width = el.dataset.w + "%"; });

  // Dettagli (data-tip): al passaggio del mouse; con il dito il primo tocco mostra il dettaglio e il secondo
  // apre il link; con la tastiera al focus. Elementi con data-tip-tap="off" aprono subito il link al tocco.
  const tip = document.getElementById("tip");
  let pointer = "mouse", tipped = null;
  const tipOf = el => el?.closest?.("[data-tip]") || (el?.matches?.("a, [tabindex]") ? el.querySelector("[data-tip]") : null);
  const hideTip = () => { if (tip) tip.hidden = true; tipped = null; };
  const tipNear = (el, text) => {
    if (!tip) return;
    tip.textContent = text; tip.hidden = false;
    const r = el.getBoundingClientRect();
    const x = Math.max(8, Math.min(r.left, window.innerWidth - tip.offsetWidth - 8));
    let y = r.bottom + 8;
    if (y + tip.offsetHeight > window.innerHeight - 8) y = Math.max(8, r.top - tip.offsetHeight - 8);
    tip.style.left = x + "px"; tip.style.top = y + "px";
  };
  document.addEventListener("pointerdown", e => { pointer = e.pointerType || "mouse"; }, true);
  document.addEventListener("mousemove", e => {
    if (pointer !== "mouse" || !tip) return;
    const t = e.target.closest?.("[data-tip]");
    if (!t) { tip.hidden = true; return; }
    tip.textContent = t.dataset.tip;
    tip.hidden = false;
    const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    tip.style.left = x + "px";
    tip.style.top = (e.clientY + 14) + "px";
  });
  document.addEventListener("click", e => {
    if (pointer === "mouse") return;
    const t = e.target.closest?.("[data-tip]");
    if (!t || e.target.closest("[data-tip-tap=off]")) { hideTip(); return; }
    if (tipped !== t) {             // primo tocco: solo il dettaglio
      e.preventDefault(); e.stopImmediatePropagation();
      tipNear(t, t.dataset.tip); tipped = t;
    } else hideTip();               // secondo tocco: prosegue (link)
  }, true);
  // anche lo scorrimento del contenuto interno (su iPhone scorre <main>, non la pagina)
  document.addEventListener("scroll", () => { if (pointer !== "mouse") hideTip(); }, { passive: true, capture: true });
  document.addEventListener("focusin", e => {
    if (pointer === "mouse" && e.target.matches?.(":focus-visible")) { const t = tipOf(e.target); if (t) tipNear(e.target, t.dataset.tip); }
  });
  document.addEventListener("focusout", () => { if (pointer === "mouse" && tip) tip.hidden = true; });

  // Moduli lunghi (banca, import): pulsante disattivato e testo «in corso» al primo invio, niente doppi invii
  document.querySelectorAll("form[data-busy]").forEach(f => f.addEventListener("submit", e => {
    if (f.dataset.sent) { e.preventDefault(); return; }
    f.dataset.sent = "1"; f.setAttribute("aria-busy", "true"); f.classList.add("busy");
    const b = f.querySelector("button:not([type=button])");
    if (b) { b.dataset.label = b.textContent; b.textContent = f.dataset.busy; setTimeout(() => { b.disabled = true; }, 0); }
  }));
  window.addEventListener("pageshow", ev => {   // tornando indietro, il modulo dev'essere di nuovo usabile
    if (!ev.persisted) return;
    document.querySelectorAll("form[data-busy].busy").forEach(f => {
      delete f.dataset.sent; f.removeAttribute("aria-busy"); f.classList.remove("busy");
      const b = f.querySelector("button:not([type=button])");
      if (b) { b.disabled = false; if (b.dataset.label) b.textContent = b.dataset.label; }
    });
  });

  // Budget: dopo il salvataggio si torna alla categoria modificata (anche se è in un riquadro chiuso)
  if (location.hash.startsWith("#cat-")) {
    const el = document.getElementById(location.hash.slice(1));
    const d = el?.closest("details");
    if (d && !d.open) { d.open = true; }
    el?.scrollIntoView({ block: "center" });
  }

  // Menu «⋯» delle righe: uno aperto alla volta, si chiude cliccando fuori o con Esc
  document.addEventListener("click", e => {
    document.querySelectorAll("details.rowmenu[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; });
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") document.querySelectorAll("details.rowmenu[open]").forEach(d => { d.open = false; });
  });

  // «Da confermare»: selezione multipla delle schede con una proposta valida (solo quelle della pagina)
  const selToggle = document.getElementById("rvsel-toggle"), selForm = document.getElementById("rvbulkform");
  if (selToggle && selForm) {
    const picks = () => Array.from(document.querySelectorAll("#rvlist .rvpick input"));
    const go = document.getElementById("rvsel-go"), nEl = document.getElementById("rvsel-n");
    const refresh = () => {
      const on = picks().filter(i => i.checked), mov = on.reduce((a, i) => a + (parseInt(i.dataset.n, 10) || 0), 0);
      picks().forEach(i => i.closest(".rvcard").classList.toggle("picked", i.checked));
      nEl.textContent = String(on.length);
      go.disabled = on.length === 0;
      go.dataset.confirm = "Confermare " + (on.length === 1 ? "la proposta selezionata" : "le " + on.length + " proposte selezionate")
        + "? " + (on.length === 1 ? "1 esercente" : on.length + " esercenti") + ", " + (mov === 1 ? "1 movimento" : mov + " movimenti")
        + " da categorizzare. Potrai annullare per qualche minuto.";
    };
    const setMode = on => {
      selToggle.textContent = on ? "Fine" : "Seleziona";
      selToggle.setAttribute("aria-pressed", String(on));
      document.body.classList.toggle("rvselecting", on);
      document.querySelectorAll(".rvsel-on, #rvlist .rvpick").forEach(el => { el.hidden = !on; });
      selForm.hidden = !on;
      if (!on) picks().forEach(i => { i.checked = false; });
      refresh();
    };
    selToggle.addEventListener("click", () => setMode(selForm.hidden));
    document.getElementById("rvsel-all").addEventListener("click", () => { picks().forEach(i => { i.checked = true; }); refresh(); });
    document.getElementById("rvsel-none").addEventListener("click", () => { picks().forEach(i => { i.checked = false; }); refresh(); });
    document.getElementById("rvlist").addEventListener("change", e => { if (e.target.closest(".rvpick")) refresh(); });
  }

  // Conferme
  document.addEventListener("click", e => {
    const b = e.target.closest?.("[data-confirm]");
    if (b && !confirm(b.dataset.confirm)) e.preventDefault();
  });

  // Cambio categoria + proposta di regola. In «Da rivedere» la riga sistemata sparisce (con Annulla)
  // e il cursore passa alla riga successiva.
  const box = document.getElementById("proposal");
  const reviewMode = !!document.querySelector("table.tx[data-review]");
  const toast = document.getElementById("undo-toast"), counter = document.getElementById("rowcount");
  let pending = null, lastHidden = null, toastTimer = null;
  const setCount = d => { if (counter) counter.textContent = String(Math.max(0, parseInt(counter.textContent, 10) + d)); };
  const focusRow = row => {
    const b = row?.querySelector("a.catbtn");
    if (b) { b.scrollIntoView({ block: "center" }); b.click(); return; }   // crea il campo e ci mette il cursore
    const i = row?.querySelector(".combo-input, select.catsel"); if (i) { i.scrollIntoView({ block: "center" }); i.focus({ preventScroll: true }); } };
  const nextRow = row => { let n = row.nextElementSibling; while (n && n.hidden) n = n.nextElementSibling; return n; };
  // categoria della riga: pulsante leggero → al tocco diventa il campo con ricerca (menu condiviso #catopts)
  const catopts = document.getElementById("catopts");
  const catLabel = id => catopts?.content.querySelector(`option[value="${id}"]`)?.textContent || "";
  function catToSelect(b, focus) {
    const sel = document.createElement("select");
    sel.className = "catsel"; sel.dataset.tx = b.dataset.tx; sel.setAttribute("aria-label", "categoria");
    sel.append(catopts.content.cloneNode(true));
    sel.value = b.dataset.cat;
    b.replaceWith(sel); bindCat(sel); makeCombo(sel);
    if (focus) sel.parentNode.querySelector(".combo-input")?.focus();
    return sel;
  }
  window.tracciaCatToSelect = (id) => {     // usato dal dettaglio: trasforma la riga senza spostare il cursore
    const b = document.querySelector(`a.catbtn[data-tx="${id}"]`);
    return b && catopts ? catToSelect(b, false) : document.querySelector(`select.catsel[data-tx="${id}"]`);
  };
  document.addEventListener("click", e => {
    const b = e.target.closest?.("a.catbtn");
    if (!b || !catopts || e.metaKey || e.ctrlKey) return;
    e.preventDefault(); e.stopPropagation();
    catToSelect(b, true);
  }, true);
  document.querySelectorAll("select.catsel").forEach(bindCat);
  function bindCat(sel) {
    sel.addEventListener("change", async () => {
      sel.disabled = true;
      try {
        const res = await post(`/movimenti/${sel.dataset.tx}/categoria`, { category_id: sel.value });
        if (!res) return;
        const row = document.getElementById("tx-" + sel.dataset.tx);
        row.classList.remove("review");
        row.classList.toggle("xfer", res.kind === "transfer");
        row.classList.add("saved"); setTimeout(() => row.classList.remove("saved"), 1200);
        if (reviewMode && toast) {
          const nxt = nextRow(row);
          row.hidden = true; lastHidden = row; setCount(-1);
          document.getElementById("undo-text").textContent =
            `«${row.querySelector(".desc")?.textContent.trim() || "movimento"}» → ${sel.selectedOptions[0]?.text || ""}`;
          toast.hidden = false;
          clearTimeout(toastTimer); toastTimer = setTimeout(() => { toast.hidden = true; lastHidden = null; }, 8000);
          if (!res.proposal && !document.body.classList.contains("tx-open")) focusRow(nxt);
        }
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
  }
  document.getElementById("undo-btn")?.addEventListener("click", async () => {
    const row = lastHidden;
    if (!row) return;
    try {
      const res = await post(`/movimenti/${row.id.slice(3)}/da-rivedere`, {});
      if (!res) return;
      row.hidden = false; row.classList.add("review"); setCount(1);
      toast.hidden = true; lastHidden = null; focusRow(row);
    } catch (err) { alert("Errore: " + err.message); }
  });

  // Annulla abbinamento PayPal: torna il nome originale e l'abbinamento non viene più proposto
  document.addEventListener("click", async ev => {
    const b = ev.target.closest?.("[data-undo-enrich]");
    if (!b) return;
    if (b.dataset.ask && !confirm(b.dataset.ask)) return;
    b.disabled = true;
    try {
      const res = await post(`/movimenti/${b.dataset.undoEnrich}/annulla-abbinamento`, {});
      if (!res) return;
      const row = document.getElementById("tx-" + b.dataset.undoEnrich);
      const d = row.querySelector(".desc"); if (d) d.textContent = res.description;
      const cb = row.querySelector("a.catbtn");
      if (cb && res.category_id != null) { cb.dataset.cat = res.category_id; cb.textContent = catLabel(res.category_id) || cb.textContent; }
      const sel = row.querySelector("select.catsel");
      if (sel && res.category_id != null) {
        sel.value = String(res.category_id);
        const inp = sel.parentNode.querySelector(".combo-input");
        if (inp) inp.value = sel.selectedOptions[0]?.text || "";
      }
      b.closest(".via").textContent = "Abbinamento annullato: non verrà più proposto.";
    } catch (err) { alert("Errore: " + err.message); b.disabled = false; }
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
