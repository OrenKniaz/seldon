const mockSize = new ResizeObserver(entries => {
  for (const {target, contentRect} of entries) {
    const frame = target.firstElementChild;
    frame.style.transform = "scale(" + contentRect.width / frame.width + ")";
  }
});

function mockItem(look, screen) {
  const card = document.createElement("div");
  card.className = "mock-item";
  const title = document.createElement("h4");
  title.textContent = look.label;
  if (!screen.html && !screen.image) {
    const note = document.createElement("p");
    note.className = "mock-missing"; note.textContent = "Screen not drawn";
    card.append(title, note);
    return card;
  }
  const name = screen === look ? look.label : look.label + " · " + screen.label;
  const frame = document.createElement(screen.image ? "img" : "iframe");
  if (screen.image) { frame.src = screen.image; frame.alt = name; }
  else { frame.setAttribute("sandbox", ""); frame.srcdoc = screen.html; frame.title = name; }
  frame.width = screen.width || 1440;
  frame.height = screen.height || 900;
  // Serialize the sandboxed element, never the planner's document at top level.
  const html = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>${esc(name)}</title><style>body{margin:0;display:grid;place-items:center;min-height:100vh;
    width:max-content;min-width:100%;background:#09090b}
    iframe,img{display:block;border:0;object-fit:contain}</style>
    ${frame.outerHTML}`;
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([html], {type:"text/html;charset=utf-8"}));
  link.target = "_blank"; link.rel = "noopener";
  link.style.maxWidth = frame.width + "px";
  link.setAttribute("aria-label", "Open full size " + name);
  link.innerHTML = '<div class="mock-line"><span class="mock-open">Full size ↗</span></div>';
  link.firstChild.prepend(title);
  const box = document.createElement("div");
  box.className = "mock-frame";
  box.style.aspectRatio = frame.width + "/" + frame.height;
  frame.tabIndex = -1; frame.inert = true;
  box.append(frame); link.append(box); card.append(link);
  mockSize.observe(box);
  if (look.means) {
    const detail = document.createElement("p");
    detail.textContent = look.means; card.append(detail);
  }
  return card;
}

function showMocks(mocks) {
  const container = $("#mockOptions");
  const surfaces = new Map(), filters = document.createElement("div");
  filters.className = "mock-filter";
  if (mocks.length > 2) container.append(filters);
  for (const look of mocks) {
    const items = [];
    for (const screen of look.screens?.length ? look.screens : [look]) {
      const id = screen === look ? "" : screen.id;
      if (!surfaces.has(id)) {
        const gallery = document.createElement("section");
        gallery.className = "mock-gallery";
        const label = screen === look ? "Preview" : screen.label;
        gallery.innerHTML = `<div class="mock-line"><h3>${esc(label)}</h3>
          <small>${esc(screen.width || 1440)} × ${esc(screen.height || 900)}</small></div>
          <div class="mock-row"></div>`;
        container.append(gallery);
        surfaces.set(id, gallery.lastElementChild);
      }
      const item = mockItem(look, screen);
      surfaces.get(id).append(item);
      items.push(item);
    }
    if (mocks.length > 2) {
      const label = document.createElement("label"), toggle = document.createElement("input");
      toggle.type = "checkbox"; toggle.checked = true;
      toggle.onchange = () => {
        if (!filters.querySelector(":checked")) toggle.checked = true;
        for (const item of items) item.hidden = !toggle.checked;
      };
      label.append(toggle, " " + look.label); filters.append(label);
    }
  }
}
