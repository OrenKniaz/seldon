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
  const providers = Object.entries(setup.catalog);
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
    const auto = node("p", "Copilot chooses the model for each request using this profile.", row, "note");
    if (setup.routes[role]) node("p", "Last reported · " + setup.routes[role], row, "note");
    const mark = (value, recommended) => [value, value + (value === recommended ? " · Recommended" : "")];
    fill(provider, providers.map(([name]) => mark(name, suggested.provider)), initial.provider);
    const setEffort = preferred => {
      const fusion = provider.value === "copilot" && setup.fusion.includes(model.value);
      auto.hidden = !fusion;
      effort.parentElement.hidden = fusion;
      const levels = fusion ? [preferred || "medium"] : setup.catalog[provider.value]?.models[model.value] || [];
      fill(effort, levels.map(e => mark(e, suggested.effort)), preferred);
    };
    const setModels = (preferred, preferredEffort) => {
      const models = new Set(Object.keys(setup.catalog[provider.value]?.models || {}));
      if (provider.value === "copilot") for (const tier of setup.fusion) models.add(tier);
      fill(model, [...models].map(m => mark(m, suggested.model)), preferred);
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

function drawHeader(view, archived, preview, approval) {
  get("title").textContent = view.title;
  get("badge").textContent = archived ? "Read-only" : view.terminal ? "Recorded state" :
    view.needsOwner ? "Needs you" : view.stages[view.stage];
  const seconds = view.elapsedSeconds;
  const elapsed = (seconds < 60 ? seconds + " sec" : seconds < 3600 ? Math.floor(seconds / 60) + " min"
    : Math.floor(seconds / 3600) + " h " + Math.floor(seconds % 3600 / 60) + " min") + " elapsed";
  get("elapsed").textContent = elapsed + (view.disk ? " · " + view.disk : "");
  get("now").textContent = archived ? view.slots[pinned] + " · Earlier card" : view.now;
  if (approval && !archived) get("now").append(" · " + elapsed);
  const repair = get("repair");
  repair.hidden = archived || !view.repairDetails;
  if (repair.hidden) repair.open = false;
  repair.querySelector("pre").textContent = view.repairDetails || "";
  for (const [label, path] of [["Try this build", preview], ["Build checks", view.evidenceIndex]]) {
    if (archived || !path) continue;
    button(label, get("now"), async () => {
      try {
        const {statusPage} = await tool("state", {run: view.run});
        const url = new URL(path, statusPage).href;
        const result = await call("ui/open-link", {url});
        if (!result?.isError) return;
      } catch { /* The host may disable widget calls. */ }
      status.textContent = "Open the Try tab of the status page.";
    });
  }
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
  const models = get("model-controls");
  layout.hidden = !interactive;
  models.hidden = !interactive || archived || !view.offerModels;
  get("chat-actions").hidden = interactive || archived;
  if (!interactive) {
    get("chat-layout").textContent = view.layout === "four" ? "Say: one card" : "Say: four cards";
    get("history").replaceChildren();
    return;
  }
  if (!layout.childElementCount) {
    for (const [mode, label] of [["one", "One card"], ["four", "Four cards"]]) {
      const control = button(label, layout, async () => {
        if (living.layout === mode) return;
        try {
          await tool("card_layout", {run: living.run, layout: mode});
          pinned = mode === "four" ? living.slot : null;
          await refresh();
        } catch { chatOnly(); }
      });
      control.dataset.mode = mode;
    }
  }
  for (const control of layout.children) control.setAttribute("aria-pressed", control.dataset.mode === view.layout);
  if (!models.childElementCount && view.offerModels) {
    const editor = node("div", "", models);
    button("Change models", models, async () => {
      editor.replaceChildren();
      try {
        const setup = await tool("models", {run: living.run});
        if (setup.signIn) return node("p", setup.signIn, editor, "note");
        const selected = modelChoices(setup, setup.choices, editor);
        button("Apply choices", editor, async () => {
          try {
            await tool("models", {run: living.run, choices: selected()});
            editor.replaceChildren();
            status.textContent = "Provider choices saved for the next calls.";
            await refresh();
          } catch { chatOnly(); }
        }, true);
      } catch { chatOnly(); }
    });
  }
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
    const line = node("p", p.optionId === "other" ? p.text : [label, p.text].filter(Boolean).join(" · "), box);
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

function scopeTile(parent, offer) {
  const turn = offer.turn || offer;
  const section = node("section", "", parent, "scope-tile");
  for (const [key, title] of [["inScope", "What we build"], ["uses", "What you'll do with it"]]) {
    const rows = turn[key];
    const label = node("strong", title, section, "speaker");
    if (key === "uses") node("span", " · Outside the build", label, "note");
    node("p", rows[0] || "None yet", section, "glimpse");
  }
  const more = node("details", "", section);
  node("summary", "More", more);
  for (const key of ["inScope", "uses"]) {
    for (const text of turn[key].slice(1)) node("p", (key === "uses" ? "Use · " : "Build · ") + text, more);
  }
  if (!offer.turn) node("p", "Ask for the full card in chat to see the rest of the scope.", more, "note");
  return more;
}

function showChanges(parent, offer) {
  for (const [title, rows] of Object.entries(offer.changes || {})) {
    const section = node("details", "", parent, "proposal");
    node("summary", title + " (" + rows.length + ")", section);
    if (offer.approval && !offer.compact) {
      changeList(section, title, rows);
      continue;
    }
    for (const row of rows) {
      if (row.markdown) {
        const page = node("details", "", section);
        node("summary", row.title, page);
        node("pre", row.text, page);
      } else node("p", row.title + " · " + row.summary, section);
    }
  }
}

function decisionTile(parent, group, open, choose, issue) {
  const day = group.id.startsWith("day:");
  const tile = node("details", "", parent, "decision");
  tile.open = open;
  const title = node("summary", "", tile);
  node("span", group.options.at(-1).code, title, "number");
  node("strong", group.question, title);
  const field = node("fieldset", "", tile);
  field.dataset.question = group.id;
  field.setAttribute("aria-label", group.question);
  const options = node("div", "", field, "options");
  for (const o of group.options) {
    const row = node(choose ? "button" : "div", "", options, "option");
    if (choose) choose(row, group.id, o.id);
    else node("span", "Say " + o.code + (o.note ? " + words" : ""), row, "say");
    node("strong", o.label, row, "choice-name");
    row.classList.toggle("suggested", o.id === group.recommended);
    if (!day && o.id === group.recommended) row.append(" "), node("span", "Recommended", row, "speaker");
    if (day) row.title = price(o);
    else if (o.means && (o.id === group.recommended || !choose))
      node("small", price(o), row, "glimpse");
  }
  if (day) {
    const pick = group.options.find(o => o.id === group.recommended);
    node("p", price(pick), field, "why");
    return tile;
  }
  const more = node("details", "", field);
  node("summary", "More about these choices", more);
  if (issue?.why) node("p", (issue.material ? "Material · " : issue.assumed ? "Assumption · " : "") +
    issue.why, more, "note");
  for (const o of group.options) {
    if (o.id !== "other") node("p", [o.label, price(o)].filter(Boolean).join(" — "), more, "note");
  }
  if (!choose) node("p", "Ask in chat for full details or add + your note to a code.", more, "note");
  return tile;
}

function mapLink(parent, label) {
  const link = button(label, parent, async () => {
    if (mapUrl) {
      try {
        const result = await call("ui/open-link", {url:mapUrl});
        if (!result?.isError) return;
      } catch { /* Some hosts only support links in chat. */ }
    }
    link.textContent = "Ask in chat for the Map link";
  });
  link.className = "map-link";
}

function fold(parent, label, lines) {
  const box = node("details", "", parent, "proposal");
  node("summary", label, box);
  for (const line of lines) node("p", line, box);
  return box;
}

function showNotes(section, notes) {
  section.hidden = !notes;
  section.replaceChildren();
  if (!notes) return;
  node("h3", notes.heading, section);
  for (const row of notes.rows) {
    const note = node("p", "", section);
    node("strong", row.words, note);
    node("br", "", note);
    node("span", row.result, note, "note");
  }
}

function approvalHead(parent, offer) {
  const brief = offer.approval;
  node("h2", brief.title, parent, "ask");
  node("p", brief.summary, parent, "lead");
  if (brief.features.length) {
    node("h3", "You will be able to", parent);
    const list = node("ul", "", parent, "features");
    for (const row of brief.features) {
      const line = node("li", "", list);
      node("span", row.label, line);
      if (row.count) line.dataset.count = row.count;
      const mark = row.count ? row.count + (row.count === 1 ? " feature" : " features")
        : [row.scope, row.change].filter(Boolean).join(" · ");
      if (mark) node("small", mark, line);
    }
  }
  showNotes(node("section", "", parent, "owner-notes"), brief.notes);
  if (brief.later?.length) fold(parent, "Later ideas", brief.later);
  for (const line of brief.risks) node("p", line, parent, "risk");
  for (const row of brief.access) fold(parent, row.summary, [row.text]);
  const notices = offer.notices || [];
  for (const line of offer.storyState ? notices.slice(0,-1) : notices) node("p", line, parent, "risk");
  const questions = node("section", "", parent, "optional");
  node("h3", "Optional questions · My pick comes first", questions);
  const foot = node("div", "", parent, "story-foot");
  function update(value) {
    questions.hidden = !value.groups.some(g => g.id.startsWith("day:"));
    foot.replaceChildren();
    if (value.approval.more) mapLink(foot, "+" + value.approval.more + " more on Map");
    if (value.storyState && value.storyState !== "ready") node("p", value.notices.at(-1), foot, "note");
  }
  update(offer);
  return {questions, update};
}

function approvalDetails(parent, offer) {
  const {excluded, checks} = offer.approval;
  fold(parent, "What I left out", excluded.length ? excluded : ["No exclusions listed."]);
  fold(parent, "How I will check it", checks.length ? checks : ["No checks listed yet."]);
  const all = fold(parent, "Everything in this plan", []);
  all.classList.add("full-plan");
  mapLink(all, "Open Map");
  const details = get("run-details");
  details.append(get("layout"), get("chat-actions"));
  all.append(get("outline"), details);
  return all;
}

function approvalView(offer) {
  const {questions, update} = approvalHead(body, offer);
  const selected = new Map();
  const round = offer.groups.find(g => g.id === "round");
  const extras = offer.groups.filter(g => g !== round && !g.id.startsWith("day:"));
  const draw = groups => {
    if (interactive) return picks(groups, questions, selected);
    for (const group of groups) decisionTile(questions, group, true);
  };
  const read = draw(offer.groups.filter(g => g.id.startsWith("day:")));
  if (interactive) {
    appendQuestions = (rows, incoming) => { draw(rows); update(incoming); };
    actions(round, body, read);
  } else {
    node("p", "Reply in chat with a code or your own words.", body, "note");
    const row = node("div", "", body, "codes");
    for (const action of offer.approval.actions) node("span", action, row);
  }
  const all = approvalDetails(body, offer);
  for (const g of extras) {
    const target = g.id === "acceptance" ? body.insertBefore(node("div"), questions) : all;
    if (interactive) picks([g], target, selected);
    else decisionTile(target, g, g.id === "acceptance");
  }
  if (!interactive) {
    decisionTile(all, round, false);
    for (const line of offer.priorityGuide || []) node("p", line, all, "note");
  }
  for (const pick of offer.retained || []) node("p", pick.text || pick.label || pick.optionId, all);
  if (offer.overview) showText(all, offer.overview);
  if (offer.proposal) showText(all, offer.proposal);
  if (offer.prices) showPrices(offer.prices, all);
  showChanges(all, offer);
  if (offer.turn) review(all, offer.turn);
}

function chatTiles(offer) {
  clearBody();
  if (!offer) return;
  if (offer.approval) return approvalView(offer);
  const thread = node("section", "", body, "exchange");
  const release = offer.kind === "release";
  for (const text of offer.notices || []) node("p", text, thread, release ? "" : "note");
  if (offer.kind === "map") {
    const turn = offer.turn || offer;
    const material = offer.turn ? turn.issues.filter(g => g.material).length : turn.material;
    const open = offer.turn ? turn.issues.length : turn.open;
    node("p", (offer.turn ? turn.settled.length : turn.settled) + " settled · " + open + " open in the vision" +
      (material ? " · " + material + " material" : ""), thread, "note");
    const more = scopeTile(thread, offer);
    if (offer.turn) {
      for (const [label, text] of offer.passage) node("p", [label, text].filter(Boolean).join(" · "), more);
      review(more, turn);
      storyMap(more, offer.mapView);
    }
  } else if (offer.proposal || offer.overview) {
    if (offer.overview) showText(thread, offer.overview);
    else if (offer.gate === "Stack") showText(thread, offer.delta);
    if (offer.proposal) {
      const more = node("details", "", thread);
      node("summary", offer.gate === "scope" ? "Show all changes" : release ? "Details" : "More", more);
      showText(more, offer.proposal);
    }
  }
  showChanges(thread, offer);
  node("p", "Reply in chat · Add + your note to any pick.", thread, "speaker");
  offer.groups.forEach((g, i) => {
    if (g.id.startsWith("frame:")) return;
    const tile = decisionTile(thread, g, i === 0 && g.id !== "priorities");
    if (g.id === "priorities") {
      for (const line of offer.priorityGuide || []) node("p", line, tile, "note");
    }
  });
  node("p", "Ask in chat for the full card.", thread, "note");
}

function conversation(view) {
  const {turn, mapView:map, groups} = card;
  const byId = new Map(groups.map(g => [g.id, g]));
  const ideas = new Map(map.ideas.map(i => [i.id, i]));
  const ids = [...turn.visible, ...turn.remaining];
  const selected = new Map(), drafts = new Map();
  const panes = node("div", "", body, "conversation");
  const thread = node("section", "", panes, "exchange");
  const approval = card.approval && approvalHead(thread, card);
  if (!approval) for (const line of card.notices || []) node("p", line, thread, "note");
  const details = approval ? fold(thread, "More", []) : null;
  node("div", "Vision · Round " + turn.round + " · " + turn.issues.length + " open · " +
    turn.settled.length + " settled", details || thread, "note");
  if (turn.owner.receipt && !approval) node("div", "You · Recorded", thread, "speaker");
  const more = details || scopeTile(thread, card);
  showChanges(approval ? more : thread, card);
  ownerBubble(more, turn.owner, turn.owner.receipt ? "Your reply" : "You said");
  for (const [label, text] of card.passage) {
    const line = node("p", "", more);
    if (label) node("strong", label + " · ", line, "speaker");
    line.append(text);
  }
  for (const [label, rows] of [["Agreed so far", turn.agreed], ["Deferred", turn.deferred], ["Open", turn.open]]) {
    if (rows.length) node("strong", label, more);
    for (const text of rows) node("p", text, more);
  }
  const lock = node("div", "", thread, "reply-actions");
  if (approval) review(more, turn);
  const earlier = earlierTurns(more, view.thread);
  const questions = node("div", "", thread, "questions");
  const settings = node("div", "", details || thread);
  const reply = node("section", "", thread, "reply");
  reply.id = "reply";
  const summary = node("div", "", reply);
  const caption = node("label", "", reply, "speaker");
  const input = node("textarea", "", reply);
  input.id = "words";
  caption.htmlFor = input.id;
  input.placeholder = "Add a note or tell me what to change…";
  const actions = node("div", "", reply, "reply-actions");
  if (approval) {
    const row = node("div", "", thread, "reply-actions");
    reply.before(row);
    row.append(lock);
    reply.hidden = true;
    button("Change something", row, () => {
      reply.hidden = false;
      input.focus();
    });
    approvalDetails(thread, card).append(more);
  }
  let editing = "";
  draftWords = () => [...drafts.values()].filter(Boolean).join("\n");
  function edit(key) {
    editing = key;
    caption.textContent = key ? "Note · " + byId.get(key).question : "Your reply";
    input.value = drafts.get(key) || "";
  }
  edit("");
  input.oninput = () => { drafts.set(editing, input.value); update(); };

  function unpick(key) {
    selected.delete(key);
    drafts.delete(key);
    if (editing === key) edit("");
  }
  function pick(group, option) {
    reply.hidden = false;
    const key = group.id;
    if (selected.get(key) === option.id && option.id !== "other") unpick(key);
    else {
      selected.set(key, option.id);
      edit(key);
      if (option.id === "other") input.focus();
    }
    update();
  }

  function bind(btn, key, id) {
    const group = byId.get(key), option = group?.options.find(o => o.id === id);
    if (!option) return false;
    btn.dataset.group = key;
    btn.dataset.option = id;
    btn.title = price(option);
    btn.onclick = () => pick(group, option);
    return true;
  }

  const tiles = new Map();
  function browse(id) {
    const tile = tiles.get(id);
    if (!tile) return;
    tile.open = true;
    tile.querySelector("button").focus();
  }
  for (const id of ids) {
    const story = approval && id.startsWith("day:");
    tiles.set(id, decisionTile(story ? approval.questions : questions, byId.get(id),
      story || !approval && !tiles.size, bind, ideas.get(id) || turn.issues.find(i => i.id === id)));
  }
  const size = byId.get("size");
  if (size || turn.size.chosen) {
    const label = (turn.size.chosen ? "Your size" : "Estimate") + " · " + turn.size.value;
    node("span", label, settings, "note");
    if (size) decisionTile(settings, size, false, bind, turn.size);
  }

  function update() {
    summary.replaceChildren();
    for (const btn of panes.querySelectorAll("button[data-group]"))
      btn.setAttribute("aria-pressed", selected.get(btn.dataset.group) === btn.dataset.option);
    const picks = [];
    for (const [key, id] of selected) {
      const g = byId.get(key), option = g.options.find(o => o.id === id);
      const text = drafts.get(key) || undefined;
      picks.push({groupId:key, optionId:id, text});
      const label = [g.question, option.label, text].filter(Boolean).join(" · ");
      button(label + " ×", summary, () => { unpick(key); update(); }).className = "draft-pick";
    }
    if (editing) button("Add a separate note", summary, () => { edit(""); input.focus(); update(); });
    const words = drafts.get("")?.trim() ? drafts.get("") : undefined;
    const ready = !picks.some(p => p.optionId === "other" && !p.text?.trim());
    const missing = turn.issues.filter(g => !g.assumed && !selected.has(g.id));
    const pending = turn.stage === "understand" && missing.find(g => turn.required.includes(g.id));
    actions.replaceChildren();
    lock.replaceChildren();
    const visible = ids.filter(id => tiles.get(id).open);
    const pass = visible.filter(k => ideas.has(k) && !selected.has(k));
    const product = visible.filter(id => !ideas.has(id) && byId.get(id).recommended !== "other");
    if (product.length > 1) button("Use these recommendations", actions, () => {
      for (const id of product) if (!selected.has(id)) selected.set(id, byId.get(id).recommended);
      update();
    });
    if (turn.stage === "lock" && ready && !words && !picks.length) {
      for (const key of ids.filter(key => ideas.has(key) && byId.get(key).options.some(o => o.id === "accept"))) {
        const group = byId.get(key), option = group.options.find(o => o.id === "accept");
        button("Add and agree · " + group.question, actions, () => submit([
          {groupId:key, optionId:"accept"}, {groupId:"round", optionId:"approve"}])).title = price(option);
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
      if (["approve", "approve-note"].includes(o.id) && picks.some(p => p.groupId.startsWith("day:"))) continue;
      if (o.id === "approve" && words || o.id === "approve-note" && !words) continue;
      const id = o.id === "confirm" && words ? "confirm-note" : o.id;
      const adding = picks.some(p => ideas.has(p.groupId) && p.optionId === "accept");
      const label = id === "confirm-note" ? "Confirm and expand with note" :
        id === "approve" && adding ? "Add and agree" : o.label;
      const target = ["approve", "approve-note"].includes(id) ? lock : actions;
      const action = button(label, target, () => submit([...picks, {groupId:"round", optionId:id}], words),
        ["confirm", "review", "approve", "approve-note"].includes(o.id));
      action.disabled = !ready;
      if (o.id === "approve-note") node("p", o.means, lock, "note");
    }
    if (pending)
      button("Answer next", actions, () => browse(pending.id));
  }
  for (const tile of tiles.values()) tile.ontoggle = update;
  appendQuestions = (rows, incoming) => {
    approval?.update(incoming);
    for (const g of rows) {
      byId.set(g.id,g);
      ids.push(g.id);
      const tile = decisionTile(approval?.questions || questions,g,true,bind);
      tiles.set(g.id,tile);
      tile.ontoggle = update;
    }
    update();
  };
  const mapPanel = node("details", "", approval ? more.closest(".full-plan") : panes, "map-panel");
  node("summary", "Map and ideas", mapPanel);
  mapPanel.open = !approval && window.innerWidth >= 850;
  storyMap(mapPanel, map, {focus: turn.moves.flatMap(m => m.focus), choose:bind, receipt:showEarlier, question:browse,
    direction:showEarlier,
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
  function showEarlier(ref) {
    if (approval) more.closest(".full-plan").open = true;
    more.open = true;
    earlier(ref);
  }
  update();
}


function filmstrip(frames, parent) {
  const stories = Map.groupBy ? Map.groupBy(frames, frame => frame.story) : new Map();
  if (!Map.groupBy) for (const frame of frames) {
    if (!stories.has(frame.story)) stories.set(frame.story, []);
    stories.get(frame.story).push(frame);
  }
  for (const steps of stories.values()) {
    const row = node("div", "", parent, "proof-row");
    node("strong", steps[0].title, row, "proof-title");
    const strip = node("div", "", row, "frames");
    const editor = node("div", "", parent);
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
        const group = card.groups.find(g => g.id === frame.id);
        const choice = group.options.find(o => o.id === "other");
        const batch = Boolean(card.fixable?.length);
        button(batch ? "Add to fixes" : choice.label, editor, () => {
          if (!input.value.trim()) return;
          if (!batch) return submit([explicit(group, choice, input.value)]);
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

function showPrices(prices, parent = body) {
  const list = node("details", "", parent, "proposal");
  node("summary", "Feature estimates and trade-offs", list);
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
  const note = node("textarea", "", node("label", "Optional note about your choice", editor));
  draftWords = () => note.value;
  let selected = 0;
  const labels = node("span", "");
  button("Previous look", nav, () => choose(selected - 1));
  nav.append(labels);
  button("Next look", nav, () => choose(selected + 1));
  const previews = options.map((option, index) => preview(option, list, () => choose(index)));
  const use = button("Use this look", row, () => {
    if (options[selected]) submit([explicit(group, options[selected], note.value)]);
  }, true);
  for (const option of group.options.filter(option => !(option.id in card.previews))) {
    button(option.label, row, () => {
      if (option.id === "other") {
        if (note.value.trim()) submit([explicit(group, option, note.value)]);
        else note.focus();
      } else submit([explicit(group, option, note.value)]);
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
