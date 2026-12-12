/* C29: render bound offers. Drafts and inspection never call answer. */
let fullView = false, displayModes = [], redrawMap;
let marked = new Map();

function heading(title, detail) {
  const row = node("div", "", body, "section-head");
  const text = node("div", "", row);
  node("h2", title, text);
  if (detail) node("p", detail, text, "sub");
}

function price(option) {
  return option.means ? (option.estimated ? "Estimate · " : "") + option.means : "";
}

function modelChoices(setup, defaults, parent) {
  const values = {};
  const providers = Object.entries(setup.catalog).filter(([, row]) => row.installed && row.signedIn);
  const fill = (select, items, preferred) => {
    select.replaceChildren();
    for (const [value, label] of items) {
      const option = node("option", label, select);
      option.value = value;
    }
    if (items.some(([value]) => value === preferred)) select.value = preferred;
  };
  for (const role of ["planner", "builder", "checker"]) {
    const row = node("fieldset", "", parent, "proposal");
    node("legend", role[0].toUpperCase() + role.slice(1), row);
    const suggested = setup.recommended[role] || {};
    const initial = defaults[role] || suggested;
    const menu = (title) => node("select", "", node("label", title + " ", row));
    const provider = menu("Provider"), model = menu("Model"), effort = menu("Effort");
    const mark = (value, recommended) => [value, value + (value === recommended ? " · Recommended" : "")];
    fill(provider, providers.map(([name]) => mark(name, suggested.provider)), initial.provider);
    const setEffort = preferred => fill(effort,
      (setup.catalog[provider.value]?.models[model.value] || []).map(e => mark(e, suggested.effort)), preferred);
    const setModels = (preferred, preferredEffort) => {
      fill(model, Object.keys(setup.catalog[provider.value]?.models || {}).map(m => mark(m, suggested.model)),
        preferred);
      setEffort(preferredEffort);
    };
    provider.onchange = () => setModels(suggested.model, suggested.effort);
    model.onchange = () => setEffort(suggested.effort);
    setModels(initial.model, initial.effort);
    values[role] = () => ({provider: provider.value, model: model.value, effort: effort.value});
  }
  for (const row of Object.values(setup.catalog)) if (row.hint) node("p", row.hint, parent, "note");
  return () => Object.fromEntries(Object.entries(values).map(([role, get]) => [role, get()]));
}

function drawHeader(view, archived) {
  get("title").textContent = view.title;
  get("badge").textContent = archived ? "Read-only" : view.terminal ? "Recorded state" :
    view.needsOwner ? "Needs you" : view.stages[view.stage];
  const seconds = view.elapsedSeconds;
  get("elapsed").textContent = (seconds < 60 ? seconds + " sec" : Math.floor(seconds / 60) + " min") + " elapsed";
  get("now").textContent = archived ? view.slots[pinned] + " · Earlier card" : view.now;
  const rail = document.querySelector(".rail");
  rail.replaceChildren();
  rail.classList.toggle("building", view.stage === 2 && !view.terminal);
  for (const [index, label] of view.stages.entries()) {
    const state = index < view.stage ? "completed" : index === view.stage ? "current" : "upcoming";
    const stop = node("li", "", rail, state === "completed" ? "done" : state);
    stop.setAttribute("aria-label", label + ", " + state);
    if (state === "current") stop.setAttribute("aria-current", "step");
    node("span", state === "completed" ? "✓" : "", stop, "node").setAttribute("aria-hidden", "true");
    stop.append(label);
  }
  const layout = get("layout");
  if (!layout.childElementCount) {
    for (const [mode, label] of [["one", "One card"], ["four", "Four cards"]]) {
      const control = button(label, layout, async () => {
        if (living.layout === mode) return;
        try {
          await tool("card_layout", {run: living.run, layout: mode});
          pinned = mode === "four" ? living.slot : null;
          await refresh();
        } catch { status.textContent = "The layout preference could not be saved."; }
      });
      control.dataset.mode = mode;
    }
  }
  for (const control of layout.children) control.setAttribute("aria-pressed", control.dataset.mode === view.layout);
  const models = get("model-controls");
  if (!models.childElementCount && view.offerModels) {
    const editor = node("div", "", models);
    button("Change models", models, async () => {
      editor.replaceChildren();
      try {
        const setup = await tool("models", {run: living.run});
        const selected = modelChoices(setup, setup.choices, editor);
        button("Apply choices", editor, async () => {
          try {
            await tool("models", {run: living.run, choices: selected()});
            editor.replaceChildren();
            status.textContent = "Provider choices saved for the next calls.";
            await refresh();
          } catch { status.textContent = "Open model setup and check the available choices."; }
        }, true);
      } catch { status.textContent = "Could not read the current provider setup."; }
    });
  }
  models.hidden = archived || !view.offerModels;
  const earlier = get("history");
  const items = archived ? [] : view.history || [];
  const stamp = JSON.stringify(items);
  if (earlier.dataset.stamp !== stamp) {
    earlier.dataset.stamp = stamp;
    earlier.replaceChildren();
    for (const item of items) {
      const section = node("details", "", earlier, "receipt");
      node("summary", view.slots[item.slot] + " · " + (item.receipt ? receiptLabel(item.receipt) : "Build recorded"),
        section);
      node("p", "Read-only · " + item.gate, section);
      if (item.summary) showText(section, item.summary);
    }
  }
}

function viewMap(mapped) {
  const toolbar = node("div", "", body, "map-toolbar");
  const label = node("label", "Role", toolbar);
  const select = node("select", "", label);
  for (const role of mapped.roles) node("option", role.label, select).value = role.id;
  const story = button("Day in the life", toolbar, () => {
    storyboard = !storyboard;
    frame = 0;
    draw();
  });
  let storyboard = false, frame = 0;
  const expand = button("Full map", toolbar, async () => {
    const allowed = ["fullscreen", "pip"].find(mode => displayModes.includes(mode));
    if (!allowed) return;
    try {
      const {mode} = await call("ui/request-display-mode", {mode: fullView ? "inline" : allowed});
      fullView = mode !== "inline";
      draw();
    } catch { status.textContent = "The host kept the map inline."; }
  });
  const panel = node("div", "", body, "map-panel");
  const editor = node("div", "", body);
  const transfers = node("details", "", body, "proposal");
  node("summary", "Hand-offs and shared data", transfers);
  for (const edge of mapped.links) node("p", "↳ " + edge.label, transfers);
  transfers.hidden = !mapped.links.length;
  const scope = node("div", "", body, "shelf");
  if (mapped.outOfScope.length) node("strong", mapped.scopeLabel, scope, "micro");
  for (const item of mapped.outOfScope) node("span", item.label, scope, "pill");

  function inspect(id) {
    if (!hostReady || busy) return;
    const gap = mapped.gaps.find(row => "gap:" + row.id === id);
    const group = card.groups.find(row => row.id === (gap?.sameAs || id));
    if (!group) {
      const item = gap || mapped.tiles.find(row => "tile:" + row.id === id);
      editor.replaceChildren();
      editorFor(editor, item.label, text =>
        submit([{groupId: "round", optionId: "other", text: item.label + " · " + text}]));
      return;
    }
    editor.replaceChildren();
    editor.className = "editor";
    const title = node("h3", group.question, editor);
    title.tabIndex = -1;
    title.focus();
    const row = node("div", "", editor, "editor-actions");
    const words = node("div", "", editor);
    for (const option of group.options) {
      const choice = node("div", "", row);
      button(option.label, choice, () => {
        words.replaceChildren();
        if (["wrong", "missing"].includes(option.id) || option.id === "other") {
          editorFor(words, "Your words", text =>
            submit([explicit(group, option, text)], option.id === "other" ? undefined : text));
        } else submit([explicit(group, option)]);
      }, option.id === group.recommended);
      if (price(option)) node("small", price(option), choice, "note");
    }
  }

  function draw() {
    expand.hidden = !displayModes.some(mode => ["fullscreen", "pip"].includes(mode));
    expand.textContent = fullView ? "Back to inline" : "Full map";
    label.hidden = fullView && !storyboard;
    story.textContent = storyboard ? "Map view" : "Day in the life";
    story.setAttribute("aria-pressed", String(storyboard));
    panel.classList.toggle("single", !fullView || storyboard);
    panel.replaceChildren();
    if (storyboard) {
      const moment = mapped.moments[frame];
      const beat = node("section", "", panel, "editor");
      node("h3", moment.label, beat);
      const cells = [
        ...mapped.tiles.map(row => ["tile:", row]), ...mapped.gaps.map(row => ["gap:", row])
      ].filter(([, row]) => row.role === select.value && row.moment === moment.id);
      for (const [prefix, row] of cells) button(row.label, beat, () => inspect(prefix + row.id));
      if (!cells.length) node("p", "No step mapped for this moment.", beat, "note");
      const controls = node("div", "", beat, "editor-actions");
      button("Previous moment", controls, () => { frame--; draw(); }).disabled = frame === 0;
      node("span", (frame + 1) + " / " + mapped.moments.length, controls, "meta");
      button("Next moment", controls, () => { frame++; draw(); }).disabled = frame + 1 === mapped.moments.length;
    } else {
      panel.innerHTML = fullView ? mapped.grid : mapped.rows[select.value];
      for (const tile of panel.querySelectorAll("[data-map-id]")) {
        tile.setAttribute("tabindex", "0");
        tile.setAttribute("role", "button");
        const selectTile = () => inspect(tile.dataset.mapId);
        tile.addEventListener("click", selectTile);
        tile.addEventListener("keydown", event => {
          if (["Enter", " "].includes(event.key)) { event.preventDefault(); selectTile(); }
        });
      }
    }
  }

  select.addEventListener("change", () => { frame = 0; draw(); });
  redrawMap = draw;
  draw();
}

function filmstrip(frames) {
  const stories = Map.groupBy ? Map.groupBy(frames, frame => frame.story) : new Map();
  if (!Map.groupBy) for (const frame of frames) {
    if (!stories.has(frame.story)) stories.set(frame.story, []);
    stories.get(frame.story).push(frame);
  }
  for (const steps of stories.values()) {
    const row = node("div", "", body, "proof-row");
    node("strong", steps[0].title, row, "proof-title");
    const strip = node("div", "", row, "frames");
    const editor = node("div", "", body);
    for (const frame of steps) {
      const tile = button("", strip, () => {
        if (!hostReady || busy) return;
        editor.replaceChildren();
        editor.className = "editor";
        const figure = node("figure", "", editor, "inspection");
        const large = node("img", "", figure);
        large.alt = frame.caption;
        if (img.hasAttribute("src")) large.src = img.src;
        node("figcaption", frame.caption, figure, "note");
        const label = node("label", "What should change in this frame?", editor);
        const input = node("textarea", "", label);
        input.value = marked.get(frame.id) || "";
        input.focus();
        button("Add to fixes", editor, () => {
          if (!input.value.trim()) return;
          marked.set(frame.id, input.value);
          tile.setAttribute("aria-pressed", "true");
          status.textContent = "Frame marked. Choose Fix these to send it.";
          editor.replaceChildren();
          editor.className = "";
        }, true);
        if (marked.has(frame.id)) button("Remove fix", editor, () => {
          marked.delete(frame.id);
          tile.setAttribute("aria-pressed", "false");
          status.textContent = "";
          editor.replaceChildren();
          editor.className = "";
        });
      });
      tile.className = "frame";
      tile.setAttribute("aria-label", frame.title + " · " + frame.caption);
      tile.setAttribute("aria-pressed", "false");
      const img = node("img", "", tile);
      img.alt = "";
      node("span", frame.caption, tile);
      node("small", frame.citation, tile, "note");
      call("resources/read", {uri: frame.uri}).then(answer => {
        const item = answer.contents[0];
        if (item?.mimeType === "image/png" && item.blob) img.src = "data:image/png;base64," + item.blob;
        else img.hidden = true;
      }).catch(() => { img.hidden = true; });
    }
  }
}

function showPrices(prices) {
  for (const item of prices) {
    const row = node("div", "", body, "plan-row");
    node("span", item.title, row);
    const detail = node("span", "", row);
    node("strong", item.delivery, detail);
    node("small", (item.estimated ? "Estimate · " : "") + item.text, detail);
  }
}

function looks(group) {
  const options = group.options.filter(option => option.id in card.previews);
  const nav = node("div", "", body, "narrow-look-nav editor-actions");
  const list = node("div", "", body, "look-grid");
  const row = node("div", "", body, "actions");
  const editor = node("div", "", body);
  let selected = 0;
  const labels = node("span", "");
  button("Previous look", nav, () => choose(selected - 1));
  nav.append(labels);
  button("Next look", nav, () => choose(selected + 1));
  const previews = options.map((option, index) => preview(option, list, () => choose(index)));
  const use = button("Use this look", row, () => {
    if (options[selected]) submit([explicit(group, options[selected])]);
  }, true);
  for (const option of group.options.filter(option => !(option.id in card.previews))) {
    button(option.label, row, () => {
      if (option.id === "other") {
        editor.replaceChildren();
        editorFor(editor, "Describe the look you want", text => submit([explicit(group, option, text)]));
      } else submit([explicit(group, option)]);
    });
  }
  function choose(index) {
    selected = (index + options.length) % options.length;
    labels.textContent = options.length ? (selected + 1) + " of " + options.length + " · " + options[selected].label : "";
    previews.forEach((box, i) => {
      box.dataset.hidden = String(i !== selected);
      box.setAttribute("aria-pressed", String(i === selected));
    });
    const disabled = !previews[selected]?.ready;
    if (locks.has(use)) locks.set(use, disabled);
    else use.disabled = disabled;
  }
  previews.forEach(box => box.loaded.then(() => choose(selected)));
  choose(0);
}
