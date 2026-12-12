/* One revision-bound picture. With no callbacks it is a read-only inspector. */
function storyMap(parent, map, {focus = [], choose, correct, receipt, direction, question, openStory} = {}) {
  const add = (parent, tag, text, cls = "") => {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    parent.append(el);
    return el;
  };
  const root = add(parent, "section", "", "story-map");
  root.setAttribute("aria-label", "Story map");
  add(root, "style", `
    .story-map{container-type:inline-size;min-width:0;overflow-wrap:anywhere;--line:var(--sd-line,currentColor);
      --mark:var(--sd-accent,currentColor);font-size:.9rem;line-height:1.4}
    .story-map h3{margin:.8em 0 .35em;font-size:1em;font-weight:600}
    .story-map small,.story-map p{display:block;margin:.25em 0;color:var(--sd-secondary,inherit)}
    .story-map button{font:inherit;text-align:left;color:inherit;background:none;cursor:pointer;
      border:1px solid var(--line);border-radius:8px;padding:8px;min-height:44px;overflow-wrap:anywhere}
    .story-map button:is(:hover,:focus-visible,[aria-expanded=true],[aria-pressed=true]){border-color:var(--mark);color:var(--mark)}
    .story-map .sm-grid{display:grid;gap:8px;grid-template-columns:minmax(0,.8fr) repeat(var(--cols),minmax(0,1fr));margin-top:14px}
    .sm-role,.sm-col,.sm-caption{font-weight:600;align-self:start}.sm-role{padding-top:10px}
    .sm-col,.sm-caption{font-size:.8rem;color:var(--sd-muted,inherit)}
    .sm-caption{display:none}
    .sm-cell{min-width:0;display:grid;align-content:start;gap:6px}
    .sm-cell:empty{border-top:1px dotted var(--line)}
    .sm-step{min-width:0}
    .story-map .sm-tile{width:100%;background:var(--sd-raised,transparent);font-weight:600}
    .story-map .sm-idea{border:1px dashed var(--mark);background:transparent}
    .story-map .sm-focus{box-shadow:inset 3px 0 var(--mark)}
    .story-map .sm-badge{color:var(--mark);font-weight:500}
    .sm-tile svg{width:16px;height:16px;vertical-align:-3px;margin-right:6px;color:var(--mark)}
    .story-map .sm-wave{display:inline-block;margin-left:6px;background:hsl(var(--hue) 65% 57% / 22%);border-radius:4px;padding:2px 6px}
    .sm-tools,.sm-edge,.sm-counts{display:flex;gap:5px;flex-wrap:wrap;align-items:center}
    .sm-counts{gap:6px 16px;margin:.5em 0}
    .story-map .sm-tools button{border:0;font-size:.82rem;min-width:44px;text-align:center;padding:5px;color:var(--mark)}
    .story-map .sm-tools [aria-pressed=true]{box-shadow:inset 0 0 0 1px}
    .sm-edge{border-top:1px solid var(--line);padding-top:10px;margin-top:12px}
    .sm-edge .sm-step{max-width:100%}
    .sm-detail:not(:empty){padding:10px 0;font-size:.88rem}
    @container (max-width:570px){
      .story-map .sm-grid{grid-template-columns:repeat(auto-fit,minmax(min(138px,100%),1fr))}
      .sm-role{grid-column:1/-1;border-top:1px solid var(--line);padding-top:10px}
      .sm-col,.sm-cell:empty{display:none}.sm-caption{display:block}
    }`);
  add(root, "h2", "Story map");
  const totals = add(root, "div", "", "sm-counts");
  add(totals, "strong", "Stories");
  for (const [key, label] of Object.entries({in:"In", later:"Later", out:"Out", open:"Open", ideas:"Ideas"})) {
    if (map.counts[key] || key === "in") add(totals, "span", label + " " + map.counts[key]);
  }
  const change = (kind, id) => map.changes.find(c => c.kind === kind && c.id === id);
  const labels = {new:"+ New", changed:"↻ Changed", included:"+ Included", dropped:"− Dropped"};
  const focused = row => [row.id, row.idea, row.group, ...(row.stories || [])].some(id => focus.includes(id));
  const symbols = {
    setup:"M4 7h16M4 17h16M9 4v6M15 14v6", normal:"M4 12h16m-6-6 6 6-6 6",
    failure:"M4 18V7m0 0h16l-5-5m5 5-5 5", growth:"M3 18l7-7 4 4 7-9m-7 0h7v7",
    idea:"M12 4v16M4 12h16", gap:"M8 8a4 4 0 1 1 6 3.5q-2 1-2 4M12 19v1"
  };
  function tile(parent, row, context, kind = "tiles") {
    const gap = kind === "gaps", ghost = row.pending;
    const stories = (row.stories || []).map(id => map.stories[id]);
    const delta = change(kind, row.id) || stories.map(s => change("stories", s.id)).find(Boolean);
    const box = add(parent, "div", "", "sm-step");
    const btn = add(box, "button", "", "sm-tile" + (ghost ? " sm-idea" : "") + (focused(row) ? " sm-focus" : ""));
    btn.dataset.mapId = (gap ? "gap:" : kind === "tiles" ? "tile:" : kind + ":") + row.id;
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.setAttribute("viewBox", "0 0 24 24");
    icon.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(icon.namespaceURI, "path");
    path.setAttribute("d", symbols[gap ? "gap" : ghost ? "idea" : row.moment] || symbols.normal);
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "2");
    path.setAttribute("fill", "none");
    icon.append(path);
    btn.append(icon, row.label);
    const state = gap ? (row.receipt ? "Answered" : "? Open") : ghost ? "+ Idea" : row.scope === "open" ? "Open" : "";
    const tranche = row.scope === "in" && (ghost || row.ownerSource) ? "Now" : "";
    const badge = [tranche, state, labels[delta?.change]].filter(Boolean).join(" · ");
    if (badge) add(btn, "small", badge, "sm-badge");
    if (kind === "unplaced") add(box, "small", row.why);
    if (map.plan) for (const wave of new Set(stories.map(s => s.wave))) {
      const number = Number.isInteger(wave);
      add(btn, "small", number ? "W" + wave : wave, "sm-wave").style.setProperty("--hue", (number ? wave * 137 : 0) + "deg");
    }
    btn.setAttribute("aria-label", [context, row.label, badge, ...Array.from(btn.querySelectorAll(".sm-wave"),
      el => el.textContent)].filter(Boolean).join(" · "));
    if (ghost && choose) {
      const tools = add(box, "div", "", "sm-tools");
      for (const [id, name] of [["accept","Add"], ["pass","Pass"], ["other","Other"]]) {
        const action = add(tools, "button", name);
        if (!choose(action, row.idea, id)) action.remove();
      }
    }
    const detail = add(box, "div", "", "sm-detail");
    btn.setAttribute("aria-expanded", "false");
    btn.onclick = () => {
      if (gap && row.group && question) return question(row.group);
      if (gap && row.receipt && receipt) return receipt(row.receipt);
      const close = detail.childElementCount;
      detail.replaceChildren();
      btn.setAttribute("aria-expanded", String(!close));
      if (close) return;
      for (const line of [row.feature, row.confidence, kind !== "unplaced" && row.why, row.story,
                           delta?.before && "Previously · " + delta.before.label]) if (line) add(detail, "p", line);
      for (const story of stories) {
        add(detail, "p", story.story);
        if (openStory) add(detail, "button", story.label).onclick = () => openStory(story.id);
      }
      for (const link of map.links) if ([link.source, link.target].includes(row.id)) add(detail, "p", "↳ " + link.label);
      if (receipt && row.receipt) add(detail, "button", "Earlier reply").onclick = () => receipt(row.receipt);
      if (direction && row.ownerSource && row.ownerSource !== row.receipt)
        add(detail, "button", "Owner direction").onclick = () => direction(row.ownerSource);
      if (correct) add(detail, "button", "Correct this step").onclick = () => correct(row);
      if (!detail.childElementCount) add(detail, "p", context);
    };
  }
  const main = map.tiles.filter(t => !["later","out"].includes(t.scope));
  const surfaces = new Map(map.surfaces.map(s => [s.id, s]));
  const surface = t => surfaces.has(t.surface) ? t.surface : "";
  if (!surfaces.size || main.some(t => !surface(t))) surfaces.set("", {});
  for (const [key, area] of surfaces) {
    if (area.label) add(root, "h3", area.label);
    if (area.outcome) add(root, "p", area.outcome);
    const rows = main.filter(t => surface(t) === key);
    const gaps = key === surfaces.keys().next().value ? map.gaps : [];
    const moments = map.moments.filter(m => [...rows, ...gaps].some(t => t.moment === m.id));
    const grid = add(root, "div", "", "sm-grid");
    grid.style.setProperty("--cols", Math.max(1, moments.length));
    add(grid, "span", "Who", "sm-col");
    for (const m of moments) add(grid, "span", m.label, "sm-col");
    for (const role of map.roles) {
      add(grid, "div", role.label, "sm-role");
      if (!moments.length) add(grid, "div", "Walk still open");
      for (const m of moments) {
        const cell = add(grid, "div", "", "sm-cell");
        const here = t => t.role === role.id && t.moment === m.id;
        const context = role.label + " · " + m.label;
        const steps = rows.filter(here), questions = gaps.filter(here);
        if (steps.length || questions.length) add(cell, "span", m.label, "sm-caption");
        // Fold only consecutive unchanged siblings. A ghost keeps its position when it becomes a story.
        const foldable = t => t.feature && !focused(t) && !t.pending && !change("tiles", t.id) &&
          !t.stories.some(id => change("stories", id));
        let start = 0;
        while (start < steps.length) {
          const first = steps[start];
          let end = start + 1;
          if (foldable(first)) {
            while (end < steps.length && steps[end].feature === first.feature && foldable(steps[end])) end++;
          }
          const items = steps.slice(start, end);
          const box = items.length > 1 ? add(cell, "details", "") : cell;
          if (box !== cell) {
            const count = new Set(items.flatMap(t => t.stories)).size;
            add(box, "summary", first.feature + " · " + count + (count === 1 ? " story" : " stories"));
          }
          for (const t of items) tile(box, t, context);
          start = end;
        }
        for (const g of questions) tile(cell, g, context, "gaps");
      }
    }
  }
  for (const [key, label] of [["later","Later"], ["out","Out"], ["unplaced","Needs placement"]]) {
    const rows = key === "unplaced" ? map.unplaced : map.tiles.filter(t => t.scope === key);
    const outside = key === "out" ? map.outOfScope : [];
    if (!rows.length && !outside.length) continue;
    const edge = add(root, "div", "", "sm-edge");
    add(edge, "strong", label);
    for (const row of rows) tile(edge, row, label, key === "unplaced" ? key : "tiles");
    for (const row of outside) tile(edge, row, label, "outOfScope");
  }
  for (const c of map.changes.filter(c => c.change === "dropped")) {
    const row = add(root, "details", "", "sm-edge");
    add(add(row, "summary", c.kind === "outOfScope" ? "− Dropped exclusion · " : "− Dropped · "), "s", c.label);
    add(row, "p", [c.kind === "outOfScope" ? "Previously out" : c.before.scope, c.before.story, c.before.why,
                   ...((c.before.stories || []).map(id => map.stories[id]?.story))].filter(Boolean).join(" · ") || c.label);
  }
}
