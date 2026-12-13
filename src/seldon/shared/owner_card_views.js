/* C29: render bound offers. Drafts and inspection never call answer. */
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
  const items = archived ? [] : (view.history || []).filter(item => item.slot !== view.slot);
  const stamp = JSON.stringify(items);
  if (earlier.dataset.stamp !== stamp) {
    earlier.dataset.stamp = stamp;
    earlier.replaceChildren();
    for (const item of items) {
      const section = node("details", "", earlier, "receipt");
      node("summary", view.slots[item.slot] + " · " + (item.receipt ? receiptLabel(item.receipt) : "Build recorded"),
        section);
      node("p", "Read-only · " + item.gate, section);
      if (item.vision) {
        if (item.look) node("p", "Chosen look · " + item.look, section);
        review(section, item.vision.turn);
        storyMap(section, item.vision.mapView);
      } else if (item.summary) showText(section, item.summary);
    }
  }
}

const stageNames = {understand:"Understand", expand:"Expand", lock:"Align", reopen:"Revisit Understand"};
let draftWords;

function ownerBubble(parent, owner, label) {
  const box = node("div", "", parent, "owner-bubble");
  node("strong", label, box, "speaker");
  for (const p of owner.picks) {
    if (p.group === "round" && p.optionId === "other") continue;
    const label = p.group.startsWith("idea:") ? p.question + " · " + p.label : p.label;
    const line = node("p", p.text || label, box);
    if (!p.text && p.group !== "round") node("small", " — " + p.meaning, line);
  }
  if (owner.words) node("p", owner.words, box, "verbatim");
  return box;
}

function earlierTurns(parent, rows) {
  const receipts = new Map();
  const history = node("details", "", parent, "turns");
  history.hidden = !rows?.length;
  node("summary", "Full history", history);
  for (const row of rows || []) {
    const section = node("section", "", history);
    receipts.set(row.receipt, section);
    node("h3", stageNames[row.stage], section);
    if (row.brief) node("p", row.brief, section, "verbatim");
    for (const [label, text] of row.passage) node("p", label ? label + " · " + text : text, section);
    for (const g of row.groups) {
      node("strong", g.question, section);
      for (const o of g.options) node("p", o.label + " — " + o.means, section);
    }
    ownerBubble(section, row, "You · Recorded");
    for (const line of row.result) node("p", line, section);
  }
  return ref => {
    const section = receipts.get(ref);
    if (!section) return;
    history.open = true;
    history.querySelector("summary").focus();
    section.scrollIntoView({block:"center"});
  };
}

function review(parent, turn) {
  node("h3", turn.ambition, parent);
  for (const [title, rows] of [["What we build", turn.inScope], ["What you'll do with it (outside this plan)", turn.uses],
    ["Decisions", turn.settled], ["Quality bar", turn.quality], ["Deferred", turn.deferred], ["Still open", turn.open]]) {
    if (!rows.length) continue;
    node("strong", title, parent, "speaker");
    for (const text of rows) node("p", text, parent);
  }
  if (turn.outstanding.length) node("p", turn.outstanding.at(-1), parent);
}

function conversation(view) {
  const {turn, mapView:map, groups} = card;
  const byId = new Map(groups.map(g => [g.id, g]));
  const ideas = new Set(map.ideas.map(i => i.id));
  const ids = [...turn.visible, ...turn.remaining];
  const selected = new Map(), drafts = new Map();
  const panes = node("div", "", body, "conversation");
  const thread = node("section", "", panes, "exchange");
  const stages = node("div", "", thread, "stages");
  for (const id of ["understand","expand","lock"]) {
    const active = turn.stage === id || (id === "understand" && turn.stage === "reopen");
    node("span", stageNames[id], stages, active ? "current" : "");
  }
  node("div", "Round " + turn.round + " · " + turn.issues.length + " open · " +
    turn.settled.length + " settled", thread, "note");
  if (turn.owner.receipt) node("div", "You · Recorded", thread, "speaker");
  const owner = turn.owner.receipt ? null : ownerBubble(thread, turn.owner, "You said");
  if (owner && turn.owner.words.length > 240) {
    owner.classList.add("short");
    button("Read full message", owner, e => {
      owner.classList.remove("short");
      e.currentTarget.remove();
    });
  }
  for (const [label, text] of card.passage) {
    const line = node("p", "", thread);
    if (label) node("strong", label + " · ", line, "speaker");
    line.append(text);
  }
  showText(thread, card.overview);
  function fold(title, rows) {
    const section = node("details", "", thread);
    node("summary", title + " (" + rows.length + ")", section);
    for (const text of rows) node("p", text, section);
  }
  if (turn.agreed.length) fold("Agreed so far", turn.agreed);
  if (turn.deferred.length) fold("Deferred", turn.deferred);
  if (turn.open.length) fold("Open", turn.open);
  const lock = node("div", "", thread, "reply-actions");
  if (turn.stage === "lock") {
    const vision = node("details", "", thread);
    node("summary", "Review vision and open items", vision);
    review(vision, turn);
    const material = turn.issues.filter(g => g.material);
    if (material.length) node("p", material.length + " material questions will stay open unless answered.",
      thread, "note");
    if (!turn.readiness?.ready) node("p", turn.outstanding.at(-1), thread, "note");
  }
  const earlier = earlierTurns(thread, view.thread);
  const path = map.tiles.filter(t => turn.moves.some(m => m.focus.includes(t.id) || m.focus.includes(t.idea)));
  if (path.length) node("p", path.map(t =>
    map.roles.find(r => r.id === t.role).label + " · " + t.label).join(" → "), thread, "mobile-path");
  if (ids.length) node("p", ids.length + (ids.length === 1 ? " choice" : " choices") +
    " · Blank means unanswered", thread, "note");
  const questions = node("div", "", thread, "questions");
  const settings = node("div", "", thread);
  const reply = node("section", "", thread, "reply");
  reply.id = "reply";
  const summary = node("div", "", reply);
  const caption = node("label", "", reply, "speaker");
  const input = node("textarea", "", reply);
  input.id = "words";
  caption.htmlFor = input.id;
  input.placeholder = "Add a note or tell me what to change…";
  const actions = node("div", "", reply, "reply-actions");
  let editing = "", start = null;
  draftWords = () => [...drafts.values()].filter(Boolean).join("\n");
  function edit(key) {
    editing = key;
    caption.textContent = key ? "Other · " + byId.get(key).question : "Your reply";
    input.value = drafts.get(key) || "";
  }
  edit("");
  input.oninput = () => { drafts.set(editing, input.value); update(); };

  function pick(group, option) {
    const key = group.id;
    if (selected.get(key) === option.id && option.id !== "other") selected.delete(key);
    else selected.set(key, option.id);
    if (option.id === "other") {
      edit(key);
      input.focus();
    } else if (editing === key) edit("");
    update();
  }

  function bind(btn, key, id) {
    const group = byId.get(key), option = group?.options.find(o => o.id === id);
    if (!option) return false;
    btn.dataset.group = key;
    btn.dataset.option = id;
    btn.onclick = () => pick(group, option);
    return true;
  }

  function choices(parent, g) {
    const field = node("fieldset", "", parent);
    field.dataset.question = g.id;
    node("legend", g.question, field);
    const issue = turn.issues.find(i => i.id === g.id);
    if (issue?.why) node("p", (issue.material ? "Material · " : issue.assumed ? "Assumption · " : "") +
      issue.why, field, "note");
    const options = node("div", "", field, "options");
    for (const o of g.options) {
      const choice = node("button", "", options, "option");
      bind(choice, g.id, o.id);
      node("strong", o.label, choice);
      if (o.id === g.recommended) node("span", " · Recommended", choice, "speaker");
      if (o.id !== "other" && o.means) node("small", price(o), choice);
    }
    return field;
  }

  function browse(id) {
    start = Math.floor(ids.indexOf(id) / 3) * 3;
    draw();
    const field = [...questions.querySelectorAll("fieldset")].find(f => f.dataset.question === id);
    field?.querySelector("button").focus();
  }
  function draw() {
    questions.replaceChildren();
    const visible = (start === null ? turn.visible : ids.slice(start, start + 3)).map(id => byId.get(id));
    for (const g of visible) choices(questions, g);
    const product = visible.filter(g => !ideas.has(g.id) && g.recommended !== "other");
    if (product.length > 1) button("Use these recommendations", questions, () => {
      for (const g of product) if (!selected.has(g.id)) selected.set(g.id, g.recommended);
      update();
    });
    if (ids.length > visible.length) {
      const list = node("details", "", questions);
      node("summary", "All open · " + (ids.length - visible.length) + " more", list);
      for (const key of ids) button(byId.get(key).question, list, () => browse(key));
    }
    update();
  }

  const size = byId.get("size");
  if (size || turn.size.chosen) {
    const label = (turn.size.chosen ? "Your size" : "Estimate") + " · " + turn.size.value;
    node("span", label + (turn.size.chosen ? "" : " — " + turn.size.reason), settings, "note");
    if (size) {
      const change = button("Change", settings, () => { field.hidden = !field.hidden; });
      change.className = "text-action";
      const field = choices(settings, size);
      field.hidden = true;
    }
  }

  function update() {
    summary.replaceChildren();
    for (const btn of panes.querySelectorAll("button[data-group]"))
      btn.setAttribute("aria-pressed", selected.get(btn.dataset.group) === btn.dataset.option);
    const picks = [];
    for (const [key, id] of selected) {
      const g = byId.get(key), option = g.options.find(o => o.id === id);
      const text = id === "other" ? drafts.get(key) : undefined;
      picks.push({groupId:key, optionId:id, text});
      const label = g.question + " · " + (text || option.label);
      button(label + " ×", summary, () => {
        selected.delete(key);
        if (editing === key) edit("");
        update();
      }).className = "draft-pick";
    }
    if (editing) button("Add a separate note", summary, () => { edit(""); input.focus(); update(); });
    const words = drafts.get("")?.trim() ? drafts.get("") : undefined;
    const ready = !picks.some(p => p.optionId === "other" && !p.text?.trim());
    const missing = turn.issues.filter(g => !g.assumed && !selected.has(g.id));
    const pending = turn.stage === "understand" && missing.find(g => turn.required.includes(g.id));
    actions.replaceChildren();
    lock.replaceChildren();
    const pass = (start === null ? turn.visible : ids.slice(start, start + 3))
      .filter(k => ideas.has(k) && !selected.has(k));
    if (turn.stage === "lock" && ready && !words && !picks.length) {
      for (const key of ids.filter(key => ideas.has(key))) {
        button("Add and lock · " + byId.get(key).question, actions, () => submit([
          {groupId:key, optionId:"accept"}, {groupId:"round", optionId:"approve"}]));
      }
    }
    if (pass.length > 1) button("Pass these " + pass.length + " · " + pass.map(k => byId.get(k).question).join(", "),
      actions, () => { for (const key of pass) selected.set(key, "pass"); update(); });
    if (pending || words || picks.length) {
      const label = "Send reply" + (missing.length ? " · " + missing.length + " still open" : "");
      button(label, actions, () => submit(picks, words), Boolean(pending)).disabled = !ready || (!picks.length && !words);
    }
    for (const o of byId.get("round").options) {
      if (["other","confirm-note"].includes(o.id) || pending && o.id === "confirm") continue;
      if (turn.stage === "understand" && o.id === "revise") continue;
      if (o.id === "approve" && words || o.id === "approve-note" && !words) continue;
      const id = o.id === "confirm" && words ? "confirm-note" : o.id;
      const adding = picks.some(p => ideas.has(p.groupId) && p.optionId === "accept");
      const label = id === "confirm-note" ? "Confirm and expand with note" :
        id === "approve" && adding ? "Add and lock" : o.label;
      const target = ["approve", "approve-note"].includes(id) ? lock : actions;
      const action = button(label, target, () => submit([...picks, {groupId:"round", optionId:id}], words),
        ["confirm", "review", "approve", "approve-note"].includes(o.id));
      action.disabled = !ready;
      if (o.id === "approve-note") node("p", o.means, lock, "note");
    }
    if (pending)
      button("Answer next", actions, () => browse(pending.id));
  }
  storyMap(panes, map, {focus: turn.moves.flatMap(m => m.focus), choose:bind, receipt:earlier, question:browse,
    direction:earlier,
    correct(key, row) {
      if (!byId.has(key)) {
        const role = map.roles.find(r => r.id === row.role);
        const group = {id:key, question:[role?.label, row.label].filter(Boolean).join(" · "),
          options:[{id:"other", label:"Correct this step"}]};
        byId.set(key, group);
        groups.push(group);
      }
      pick(byId.get(key), byId.get(key).options[0]);
    }});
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
  const list = node("details", "", body, "proposal");
  node("summary", "Story estimates and trade-offs", list);
  for (const item of prices) {
    const row = node("div", "", list, "plan-row");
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
