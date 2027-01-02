(() => {
  'use strict';
  const D = window.FAMILY_DATA;
  if (!D) return;
  const peopleById = new Map((D.people || []).map(p => [p.id, p]));
  const sourcesById = new Map((D.sources || []).map(s => [s.id, s]));
  const rels = D.relationships || [];
  const worlds = (D.config && D.config.worlds) || [];

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const title = (D.config && D.config.archive && D.config.archive.title) || 'The Family Ledger';
  const subtitle = (D.config && D.config.archive && D.config.archive.subtitle) || '';
  document.title = subtitle ? `${title} · ${subtitle}` : title;
  document.getElementById('archive-title').textContent = title;
  document.getElementById('archive-subtitle').textContent = subtitle;

  const statsEl = document.getElementById('stats-bar');
  const st = D.stats || {};
  statsEl.innerHTML = [
    `${st.people ?? D.people.length} people`,
    `${st.relationships ?? rels.length} links`,
    `${st.sources ?? D.sources.length} sources`,
    st.coverage_entries ? `${st.coverage_entries} coverage sweeps` : null,
    D.living_redacted ? 'Living redacted' : 'Owner-local view',
    D.updated ? `Updated ${D.updated}` : null,
  ].filter(Boolean).map(t => `<span class="stat-pill">${esc(t)}</span>`).join('');

  const parentsOf = new Map();
  const childrenOf = new Map();
  const spousesOf = new Map();
  const peopleBySource = new Map();
  for (const p of D.people || []) {
    for (const sid of p.sources || []) {
      if (!peopleBySource.has(sid)) peopleBySource.set(sid, new Set());
      peopleBySource.get(sid).add(p.id);
    }
    for (const e of p.events || []) {
      const evSids = [...(e.sources || []), ...(e.source ? [e.source] : [])];
      for (const sid of evSids) {
        if (!peopleBySource.has(sid)) peopleBySource.set(sid, new Set());
        peopleBySource.get(sid).add(p.id);
      }
    }
  }
  for (const r of rels) {
    const relSids = [...(r.sources || []), ...(r.source ? [r.source] : [])];
    const relPeople = [r.parent, r.child, r.person1, r.person2].filter(Boolean);
    for (const sid of relSids) {
      if (!peopleBySource.has(sid)) peopleBySource.set(sid, new Set());
      for (const pid of relPeople) peopleBySource.get(sid).add(pid);
    }
    if (r.type === 'parent') {
      if (!parentsOf.has(r.child)) parentsOf.set(r.child, []);
      parentsOf.get(r.child).push(r);
      if (!childrenOf.has(r.parent)) childrenOf.set(r.parent, []);
      childrenOf.get(r.parent).push(r);
    } else if (r.type === 'spouse' || r.type === 'partner') {
      if (!spousesOf.has(r.person1)) spousesOf.set(r.person1, []);
      if (!spousesOf.has(r.person2)) spousesOf.set(r.person2, []);
      spousesOf.get(r.person1).push({ other: r.person2, rel: r });
      spousesOf.get(r.person2).push({ other: r.person1, rel: r });
    }
  }

  const ancestorsOf = seeds => {
    const out = new Set();
    const q = [...seeds];
    while (q.length) {
      const id = q.shift();
      if (out.has(id)) continue;
      out.add(id);
      for (const r of parentsOf.get(id) || []) q.push(r.parent);
    }
    return out;
  };
  const worldMembers = new Map(worlds.map(w => [w.id, ancestorsOf(w.anchors || [])]));

  const extractYear = txt => {
    const m = String(txt || '').match(/\b(1[4-9]\d{2}|20[0-2]\d)\b/);
    return m ? parseInt(m[1], 10) : null;
  };
  const personYears = p => {
    let b = extractYear(p.birth), d = extractYear(p.death);
    for (const e of p.events || []) {
      const y = extractYear(e.date);
      if (!y) continue;
      if ((e.type === 'birth' || e.type === 'baptism') && (b === null || y < b)) b = y;
      if ((e.type === 'death' || e.type === 'burial') && (d === null || y > d)) d = y;
    }
    return { birth: b, death: d };
  };
  const personPlaceKey = p => {
    for (const e of p.events || []) {
      if (e.place) {
        const parts = String(e.place).split(',').map(x => x.trim()).filter(Boolean);
        return parts[parts.length - 1] || parts[0];
      }
    }
    return 'Unspecified';
  };
  const PALETTE = ['#d6b277', '#4fa3eb', '#42c478', '#e88a5a', '#b185f5', '#e8688a', '#5ec4c4', '#c4c45e'];
  const placeColor = (() => {
    const map = new Map();
    return key => {
      if (key === 'Unspecified') return '#2c353d';
      if (!map.has(key)) map.set(key, PALETTE[map.size % PALETTE.length]);
      return map.get(key);
    };
  })();

  let activeView = 'people';
  let activeWorld = 'all';
  let selectedId = D.root || (D.people[0] && D.people[0].id) || null;
  let query = '';

  const filteredPeople = () => {
    const q = query.trim().toLowerCase();
    const members = activeWorld === 'all' ? null : worldMembers.get(activeWorld);
    return (D.people || []).filter(p => {
      if (members && !members.has(p.id)) return false;
      if (!q) return true;
      const srcTitles = (p.sources || []).map(sid => (sourcesById.get(sid) || {}).title || '').join(' ');
      const hay = `${p.id} ${p.name} ${(p.events || []).map(e => `${e.date || ''} ${e.place || ''}`).join(' ')} ${srcTitles}`.toLowerCase();
      return hay.includes(q);
    });
  };

  const jumpToPerson = pid => {
    selectedId = pid;
    setView('people');
    renderList();
    renderDetail(pid);
  };

  const worldsBar = document.getElementById('worlds-bar');
  const renderWorlds = () => {
    if (!worlds.length) { worldsBar.innerHTML = ''; return; }
    const pills = [
      `<button class="world-btn ${activeWorld === 'all' ? 'active' : ''}" data-world="all">All families</button>`,
      ...worlds.map(w =>
        `<button class="world-btn ${activeWorld === w.id ? 'active' : ''}" data-world="${esc(w.id)}">` +
        `<span class="world-dot" style="background:${esc(w.color || '#d6b277')}"></span>${esc(w.short || w.name)}</button>`
      )
    ];
    worldsBar.innerHTML = pills.join('');
    worldsBar.querySelectorAll('.world-btn').forEach(btn => {
      btn.addEventListener('click', () => { activeWorld = btn.dataset.world; renderWorlds(); renderActiveView(); });
    });
  };

  const renderDetail = pid => {
    const p = peopleById.get(pid);
    const panel = document.getElementById('detail-panel');
    if (!p) { panel.innerHTML = '<h2>Select a person</h2>'; return; }
    const pars = (parentsOf.get(pid) || []).map(r => {
      const par = peopleById.get(r.parent);
      const srcBadges = (r.sources || []).map(sid => `<span class="badge">${esc(sid)}</span>`).join('');
      return `<div class="rel-row"><strong>Parent:</strong> <a class="person-link" data-pid="${esc(r.parent)}">${esc(par ? par.name : r.parent)}</a>` +
        `<span class="badge ${esc(r.status || '')}">${esc(r.status || 'unspecified')}</span>` +
        (r.identity_basis ? `<span class="badge">${esc(r.identity_basis)}</span>` : '') +
        (r.parent_kind && r.parent_kind !== 'biological' ? `<span class="badge">${esc(r.parent_kind)}</span>` : '') +
        srcBadges +
        (r.note ? `<div class="muted">${esc(r.note)}</div>` : '') + `</div>`;
    }).join('') || '<p class="muted">No parents recorded yet (open frontier).</p>';
    const spList = (spousesOf.get(pid) || []).map(({ other, rel }) => {
      const sp = peopleById.get(other);
      return `<div class="rel-row"><strong>Spouse:</strong> <a class="person-link" data-pid="${esc(other)}">${esc(sp ? sp.name : other)}</a>` +
        (rel.status ? `<span class="badge ${esc(rel.status)}">${esc(rel.status)}</span>` : '') +
        (rel.note ? `<div class="muted">${esc(rel.note)}</div>` : '') + `</div>`;
    }).join('');
    const kids = (childrenOf.get(pid) || []).map(r => {
      const ch = peopleById.get(r.child);
      return `<div class="rel-row"><strong>Child:</strong> <a class="person-link" data-pid="${esc(r.child)}">${esc(ch ? ch.name : r.child)}</a>` +
        (r.parent_kind && r.parent_kind !== 'biological' ? `<span class="badge">${esc(r.parent_kind)}</span>` : '') + `</div>`;
    }).join('');
    const evs = (p.events || []).map(e =>
      `<div class="ev-row"><strong>${esc(e.type)}</strong>: ${esc(e.date || 'undated')}` +
      (e.place ? ` · ${esc(e.place)}` : '') +
      (e.status ? `<span class="badge ${esc(e.status)}">${esc(e.status)}</span>` : '') +
      (e.source ? `<span class="badge">${esc(e.source)}</span>` : '') +
      (e.note ? `<div class="muted">${esc(e.note)}</div>` : '') + `</div>`
    ).join('') || '<p class="muted">No dated events yet.</p>';
    const srcs = (p.sources || []).map(sid => {
      const s = sourcesById.get(sid);
      return `<div class="src-row"><strong>${esc(sid)}</strong> — ${esc(s ? s.title : sid)}` +
        (s && s.type ? ` <span class="badge">${esc(s.type)}</span>` : '') +
        (s && s.review ? `<div class="muted">${esc(s.review)}</div>` : '') + `</div>`;
    }).join('') || '<p class="muted">No linked sources.</p>';

    panel.innerHTML =
      `<h2>${esc(p.name)} <span class="muted">(${esc(p.id)})</span></h2>` +
      (p.summary ? `<p>${esc(p.summary)}</p>` : '') +
      `<h3>Events</h3>${evs}<h3>Parents</h3>${pars}` +
      (spList ? `<h3>Spouses</h3>${spList}` : '') +
      (kids ? `<h3>Children</h3>${kids}` : '') +
      `<h3>Sources</h3>${srcs}`;
    panel.querySelectorAll('.person-link').forEach(a => {
      a.addEventListener('click', () => jumpToPerson(a.dataset.pid));
    });
  };

  const renderList = () => {
    const ul = document.getElementById('people-list');
    const rows = filteredPeople();
    ul.innerHTML = rows.map(p => {
      const b = (p.events || []).find(e => e.type === 'birth' || e.type === 'baptism');
      return `<li class="${p.id === selectedId ? 'selected' : ''}" data-pid="${esc(p.id)}">` +
        `<div>${esc(p.name)}</div>` +
        `<div class="muted">${esc(b ? [b.date, b.place].filter(Boolean).join(' · ') : p.id)}</div></li>`;
    }).join('') || '<li class="muted">No matches</li>';
    ul.querySelectorAll('li[data-pid]').forEach(li => {
      li.addEventListener('click', () => { selectedId = li.dataset.pid; renderList(); renderDetail(selectedId); });
    });
  };

  const renderFan = () => {
    const host = document.getElementById('view-fan');
    const rootId = selectedId || D.root || (D.people[0] && D.people[0].id);
    if (!rootId || !peopleById.has(rootId)) { host.innerHTML = '<p class="muted">No focal person available.</p>'; return; }
    const maxGen = 4; // 5 rings: root (0) + 4 ancestor rings
    const slots = new Map(); // ahnentafel -> {pid, rel, childId}
    slots.set(1, { pid: rootId, rel: null, childId: null });
    for (let k = 1; k < (1 << maxGen); k++) {
      const slot = slots.get(k);
      if (!slot || !slot.pid) continue;
      const pars = (parentsOf.get(slot.pid) || []).filter(r => !['adoptive', 'legal', 'foster'].includes(String(r.parent_kind || '').toLowerCase()) && r.status !== 'disputed');
      let father = null, mother = null;
      for (const r of pars) {
        const pp = peopleById.get(r.parent);
        const sx = (pp && pp.sex || '').toUpperCase();
        if (sx === 'M' && !father) father = r;
        else if (sx === 'F' && !mother) mother = r;
      }
      for (const r of pars) {
        if (r === father || r === mother) continue;
        const pp = peopleById.get(r.parent);
        const sx = (pp && pp.sex || '').toUpperCase();
        if (sx !== 'F' && !father) father = r;
        else if (sx !== 'M' && !mother) mother = r;
      }
      if (father) slots.set(2 * k, { pid: father.parent, rel: father, childId: slot.pid });
      if (mother) slots.set(2 * k + 1, { pid: mother.parent, rel: mother, childId: slot.pid });
    }
    const cx = 390, cy = 410, rStep = 74;
    const polar = (r, deg) => {
      const rad = (deg - 180) * Math.PI / 180;
      return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
    };
    const usedPlaces = new Set();
    let paths = '';
    for (let gen = 1; gen <= maxGen; gen++) {
      const count = 1 << gen;
      const span = 180 / count;
      const rIn = 46 + (gen - 1) * rStep;
      const rOut = rIn + rStep - 3;
      for (let i = 0; i < count; i++) {
        const k = count + i;
        const a0 = i * span + 0.4;
        const a1 = (i + 1) * span - 0.4;
        const [x0, y0] = polar(rIn, a0);
        const [x1, y1] = polar(rOut, a0);
        const [x2, y2] = polar(rOut, a1);
        const [x3, y3] = polar(rIn, a1);
        const dPath = `M${x0.toFixed(1)},${y0.toFixed(1)} L${x1.toFixed(1)},${y1.toFixed(1)} A${rOut},${rOut} 0 0,1 ${x2.toFixed(1)},${y2.toFixed(1)} L${x3.toFixed(1)},${y3.toFixed(1)} A${rIn},${rIn} 0 0,0 ${x0.toFixed(1)},${y0.toFixed(1)} Z`;
        const slot = slots.get(k);
        const parentSlot = slots.get(Math.floor(k / 2));
        if (slot && peopleById.has(slot.pid)) {
          const p = peopleById.get(slot.pid);
          const pk = personPlaceKey(p);
          usedPlaces.add(pk);
          const col = placeColor(pk);
          const uncertain = slot.rel && !['verified', 'documented'].includes(String(slot.rel.status || '').toLowerCase());
          const [tx, ty] = polar((rIn + rOut) / 2, (a0 + a1) / 2);
          const pName = String(p.name || p.id || 'Unnamed');
          const label = pName.length > 16 ? pName.slice(0, 15) + '…' : pName;
          paths += `<g class="fan-cell" data-pid="${esc(p.id)}"><title>${esc(pName)} (${esc(pk)}) · ${esc((slot.rel && slot.rel.status) || '')}</title>` +
            `<path d="${dPath}" fill="${esc(col)}" fill-opacity="${uncertain ? '0.45' : '0.82'}" stroke="#0f1214" stroke-width="1.2"/>` +
            (uncertain ? `<path d="${dPath}" fill="url(#uncertainHatch)" stroke="#0f1214" stroke-width="1.2"/>` : '') +
            (gen <= 3 ? `<text x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="middle" fill="#0f1214" font-size="${gen === 1 ? 11 : 9.5}" font-weight="600">${esc(label)}</text>` : '') +
            `</g>`;
        } else if (parentSlot && parentSlot.pid) {
          paths += `<g class="fan-cell" data-pid="${esc(parentSlot.pid)}"><title>Open ancestor slot for ${esc((peopleById.get(parentSlot.pid) || {}).name || parentSlot.pid)} — click to inspect frontier</title>` +
            `<path d="${dPath}" fill="#14191e" stroke="#2a343d" stroke-dasharray="3 3" stroke-width="1"/></g>`;
        }
      }
    }
    const rootPerson = peopleById.get(rootId);
    const rootLabel = String((rootPerson && rootPerson.name) || rootId);
    const legend = [...usedPlaces].slice(0, 10).map(pk =>
      `<span><span class="world-dot" style="background:${esc(placeColor(pk))}"></span> ${esc(pk)}</span>`
    ).join('') + `<span><span class="world-dot" style="background:#888;opacity:.45"></span> Hatched = candidate/likely</span>`;
    host.innerHTML =
      `<h2>Place-Colored Fan Chart — ${esc(rootLabel)}</h2>` +
      `<div class="fan-wrap"><svg class="fan-svg" viewBox="0 0 780 430" role="img" aria-label="Ancestor fan chart">` +
      `<defs><pattern id="uncertainHatch" width="6" height="6" patternTransform="rotate(45)" patternUnits="userSpaceOnUse"><line x1="0" y1="0" x2="0" y2="6" stroke="#0f1214" stroke-width="2" stroke-opacity="0.55"/></pattern></defs>` +
      paths +
      `<circle cx="${cx}" cy="${cy}" r="42" fill="#212830" stroke="#d6b277" stroke-width="1.5"/>` +
      `<text x="${cx}" y="${cy + 4}" text-anchor="middle" fill="#ece7dc" font-size="11" font-weight="600">${esc(rootLabel.slice(0, 14))}</text>` +
      `</svg><div class="fan-legend">${legend}</div><p class="muted">Click any colored ancestor or dashed empty frontier slot to open their dossier.</p></div>`;
    host.querySelectorAll('.fan-cell[data-pid]').forEach(g => {
      g.addEventListener('click', () => jumpToPerson(g.dataset.pid));
    });
  };

  const renderLifelines = () => {
    const host = document.getElementById('view-lifelines');
    const items = filteredPeople()
      .map(p => ({ p, ...personYears(p) }))
      .filter(x => x.birth !== null || x.death !== null)
      .sort((a, b) => (a.birth ?? (a.death - 65)) - (b.birth ?? (b.death - 65)));
    if (!items.length) { host.innerHTML = '<h2>Lifelines</h2><p class="muted">No dated lifespans in this filter.</p>'; return; }
    const minY = Math.min(...items.map(x => x.birth ?? (x.death - 60)));
    const maxY = Math.max(...items.map(x => x.death ?? Math.min(new Date().getFullYear(), x.birth + 75)));
    const span = Math.max(10, maxY - minY);
    const rows = items.slice(0, 150).map(x => {
      const y0 = x.birth ?? (x.death - 50);
      const y1 = x.death ?? Math.min(maxY, y0 + 70);
      const left = ((y0 - minY) / span) * 100;
      const width = Math.max(1.5, ((Math.max(y1, y0 + 2) - y0) / span) * 100);
      return `<div class="lifeline-row"><a class="person-link" data-pid="${esc(x.p.id)}">${esc(x.p.name)}</a>` +
        `<div class="lifeline-track"><div class="lifeline-bar" style="left:${left.toFixed(2)}%;width:${width.toFixed(2)}%"></div></div>` +
        `<span class="muted">${esc(x.birth ?? '?')}–${esc(x.death ?? (x.p.living ? 'now' : '?'))}</span></div>`;
    }).join('');
    host.innerHTML = `<h2>Lifelines (${minY}–${maxY}, showing ${Math.min(items.length, 150)} of ${items.length})</h2>${rows}`;
    host.querySelectorAll('.person-link').forEach(a => a.addEventListener('click', () => jumpToPerson(a.dataset.pid)));
  };

  const renderMysteries = () => {
    const host = document.getElementById('view-mysteries');
    const visible = new Set(filteredPeople().map(p => p.id));
    const weakLinks = [];
    for (const r of rels) {
      if (r.type !== 'parent' || !visible.has(r.child)) continue;
      const stLow = String(r.status || '').toLowerCase();
      if (['verified', 'documented'].includes(stLow) && !['inferred_same_person', 'unlinked_name'].includes(String(r.identity_basis || '').toLowerCase())) continue;
      const behind = ancestorsOf([r.parent]).size;
      weakLinks.push({ rel: r, behind });
    }
    weakLinks.sort((a, b) => b.behind - a.behind);
    const frontier = filteredPeople().filter(p => (parentsOf.get(p.id) || []).length < 2 && !p.living).slice(0, 30);
    const weakCards = weakLinks.slice(0, 24).map(({ rel, behind }) => {
      const ch = peopleById.get(rel.child) || { name: rel.child };
      const par = peopleById.get(rel.parent) || { name: rel.parent };
      return `<div class="mini-card"><h3><a class="person-link" data-pid="${esc(rel.child)}">${esc(ch.name)}</a> → <a class="person-link" data-pid="${esc(rel.parent)}">${esc(par.name)}</a></h3>` +
        `<div><span class="badge ${esc(rel.status || '')}">${esc(rel.status || 'unspecified')}</span><span class="badge risk">Blast radius: ${behind}</span></div>` +
        (rel.note ? `<p class="muted" style="margin-top:.4rem">${esc(rel.note)}</p>` : '') + `</div>`;
    }).join('') || '<p class="muted">No weak parent links in current filter.</p>';
    const openCards = frontier.map(p => {
      const nPar = (parentsOf.get(p.id) || []).length;
      return `<div class="mini-card"><h3><a class="person-link" data-pid="${esc(p.id)}">${esc(p.name)}</a></h3>` +
        `<div class="muted">${nPar === 0 ? 'Both parents unknown' : '1 parent still missing'} · ${esc(personPlaceKey(p))}</div></div>`;
    }).join('') || '<p class="muted">No open frontier ancestors in current filter.</p>';
    host.innerHTML = `<h2>Unsolved Mysteries & Blast-Radius Risks</h2>` +
      `<h3>Weak Links Ranked by Upstream Ancestors (${weakLinks.length})</h3><div class="mystery-grid">${weakCards}</div>` +
      `<h3 style="margin-top:1.25rem">Open Parent Frontiers (${frontier.length})</h3><div class="mystery-grid">${openCards}</div>`;
    host.querySelectorAll('.person-link').forEach(a => a.addEventListener('click', () => jumpToPerson(a.dataset.pid)));
  };

  const renderRecords = () => {
    const host = document.getElementById('view-records');
    const q = query.trim().toLowerCase();
    const rows = (D.sources || []).filter(s => {
      if (!q) return true;
      return `${s.id} ${s.title || ''} ${s.type || ''} ${s.review || ''}`.toLowerCase().includes(q);
    });
    const cards = rows.slice(0, 120).map(s => {
      const linked = [...(peopleBySource.get(s.id) || [])].slice(0, 6).map(pid => {
        const p = peopleById.get(pid);
        return `<a class="person-link" data-pid="${esc(pid)}">${esc(p ? p.name : pid)}</a>`;
      }).join(', ');
      return `<div class="mini-card"><h3>${esc(s.id)} — ${esc(s.title || s.id)}</h3>` +
        (s.type ? `<span class="badge">${esc(s.type)}</span>` : '') +
        (s.source_grade ? `<span class="badge">${esc(s.source_grade)}</span>` : '') +
        (s.review ? `<p class="muted" style="margin-top:.4rem">${esc(s.review)}</p>` : '') +
        (linked ? `<div class="muted" style="margin-top:.35rem">People: ${linked}</div>` : '') + `</div>`;
    }).join('') || '<p class="muted">No matching records.</p>';
    host.innerHTML = `<h2>Records Gallery (${rows.length})</h2><div class="records-grid">${cards}</div>`;
    host.querySelectorAll('.person-link').forEach(a => a.addEventListener('click', () => jumpToPerson(a.dataset.pid)));
  };

  const renderActiveView = () => {
    if (activeView === 'people') { renderList(); if (selectedId) renderDetail(selectedId); }
    else if (activeView === 'fan') renderFan();
    else if (activeView === 'lifelines') renderLifelines();
    else if (activeView === 'mysteries') renderMysteries();
    else if (activeView === 'records') renderRecords();
  };

  const setView = name => {
    activeView = name;
    document.querySelectorAll('.tab-btn').forEach(b => {
      const on = b.dataset.view === name;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    document.querySelectorAll('.view-pane').forEach(el => {
      el.classList.toggle('hidden', el.id !== `view-${name}`);
    });
    renderActiveView();
  };

  document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => setView(btn.dataset.view));
  });
  document.getElementById('search-input').addEventListener('input', e => { query = e.target.value; renderActiveView(); });
  renderWorlds();
  setView('people');
})();
