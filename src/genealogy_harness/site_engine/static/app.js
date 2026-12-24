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

  // Ancestor reachability per world for filtering
  const parentsOf = new Map();
  const childrenOf = new Map();
  const spousesOf = new Map();
  for (const r of rels) {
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

  let activeWorld = 'all';
  let selectedId = D.root || (D.people[0] && D.people[0].id) || null;
  let query = '';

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
      btn.addEventListener('click', () => { activeWorld = btn.dataset.world; renderWorlds(); renderList(); });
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
      a.addEventListener('click', () => { selectedId = a.dataset.pid; renderList(); renderDetail(selectedId); });
    });
  };

  const renderList = () => {
    const ul = document.getElementById('people-list');
    const q = query.trim().toLowerCase();
    const members = activeWorld === 'all' ? null : worldMembers.get(activeWorld);
    const rows = (D.people || []).filter(p => {
      if (members && !members.has(p.id)) return false;
      if (!q) return true;
      const srcTitles = (p.sources || []).map(sid => (sourcesById.get(sid) || {}).title || '').join(' ');
      const hay = `${p.id} ${p.name} ${(p.events || []).map(e => `${e.date || ''} ${e.place || ''}`).join(' ')} ${srcTitles}`.toLowerCase();
      return hay.includes(q);
    });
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

  document.getElementById('search-input').addEventListener('input', e => { query = e.target.value; renderList(); });
  renderWorlds();
  renderList();
  if (selectedId) renderDetail(selectedId);
})();
