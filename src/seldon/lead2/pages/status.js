function box(el) {
  const b = el?.getBoundingClientRect();
  if (!b?.width || b.top>innerHeight || b.bottom<56) return null;
  return {x:b.x+b.width/2,y:b.y+b.height/2,d:Math.min(b.width,b.height)};
}
// Animate a single light in viewport coordinates. Navigation is always synchronous.
function pass(from,to) {
  const end = box(to);
  if (!from || !end || still.matches || document.hidden) return;
  const ray = document.createElement("div");
  ray.className = "ray";
  document.body.append(ray);
  const at = b => `translate(${b.x-50}px,${b.y-50}px) scale(${b.d/100})`;
  if (to.matches(".dial") && pageName()==="map" && from.d>35) {
    const move = `translate(${from.x-end.x}px,${from.y-end.y}px) scale(${from.d/end.d})`;
    to.animate([{transform:move},{transform:"none"}],{duration:590,easing});
    $("#map canvas")?.animate([{opacity:0},{opacity:1}],{duration:570,easing});
  }
  const mid = {x:(from.x+end.x)/2,y:(from.y+end.y)/2-26,d:Math.min(100,Math.sqrt(from.d*end.d))};
  flight = ray.animate([
    {transform:at(from),opacity:.85},{transform:at(mid),opacity:1,offset:.32},{transform:at(end),opacity:0}
  ],{duration:590,easing});
  flight.onfinish = flight.oncancel = ()=>ray.remove();
  if (!to.matches(".dial") || from.d<=35 || pageName()!=="map") {
    const scale = Math.min(1.65,2*(document.documentElement.clientWidth-end.x)/end.d,
      Math.max(.24,from.d/end.d));
    to.animate([{scale,opacity:.15},{scale:1,opacity:1}],{duration:520,delay:50,easing,fill:"backwards"});
  }
}
let data, revision, model, map, replay, timer, flight;
const pageName = () => ({"walk":"try","proof":"proof"})[location.pathname.split("/").pop()] || "map";
const sheet = $(".sheet");
const played = new Set();
const shortLine = text => text?.split(/(?<=[.!?])\s/)[0] || "";

function home() {
  document.title = "Your projects · Seldon";
  $(".top nav").hidden = true;
  $("h1").textContent = "Your projects";
  $(".head p").textContent = "To start a project, say your idea in the chat.";
  const visible = new IntersectionObserver(entries=>{
    for (const {target,isIntersecting} of entries) if (isIntersecting) {
      visible.unobserve(target);
      loadCard(target);
    }
  });
  for (const card of document.querySelectorAll(".featured,a.project")) {
    visible.observe(card);
    card.onclick = e=>{
      if (!still.matches && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
        window.sessionStorage.setItem("dial",JSON.stringify(box($(".dial",card))));
      }
    };
  }
}

async function loadCard(card) {
  let state;
  try {
    const response = await fetch(card.href+"overview.json");
    if (!response.ok) throw Error(response.status);
    state = await response.json();
  } catch {
    $("small:last-of-type",card).textContent = "Live status unavailable";
    return;
  }
  const m = project(state);
  const line = shortLine(state.idea.line);
  if (line) $("p",card).textContent = line;
  if (card.matches(".featured")) {
    $(".project-name",card).textContent = state.idea.label;
    $("h2",card).textContent = m.ask || (m.proof ? headline(m) : m.frame.activity);
    if (m.ask) {
      $(".need").textContent = "Your turn";
      $(".need").classList.add("yes");
    }
    map = new Radiant($("#homeMap"));
    map.set(m,"Your idea");
  } else {
    $("h3",card).textContent = state.idea.label;
    $(".mini",card).innerHTML = dial(m.list);
    $(".count",card).textContent = m.list.length ? partState(m.list)[1] : m.frame.activity;
  }
}

function steps(stage) {
  const current = stage<=1 ? 0 : stage<6 ? 1 : stage===6 ? 2 : 3;
  return `<ol class="steps" aria-label="Progress">${["Understand","Plan","Build","Try"].map((name,i)=>
    `<li class="${i<current?"done":""}"${i===current?' aria-current="step"':""}><i></i>${name}</li>`
  ).join("")}</ol>`;
}

function pick(id,feature) {
  const group = map.groups.find(g=>g.id===id);
  const detail = story=>{
    const trace = story.rows.map(row=>{
      const content = [row.feature,...row.checks,...row.walks,...row.modules].map(item=>item.text);
      return `<div data-promise="${esc(row.promise)}">${paragraphs(content)}</div>`;
    }).join("");
    const proof = model.live ? `<a class="link" data-page="proof" data-proof="${esc(story.id)}"
      href="proof#${encodeURIComponent(story.id)}">See on Proof →</a>` : "";
    return `<details name="stories" data-id="${esc(story.id)}"><summary>${mark(story)}
      <span><b>${esc(story.title)}</b><p>${words[story.state]}</p></span></summary>
      <div class="in">${paragraphs([story.text])}${proof}${section("Checks and work",trace)}</div>
    </details>`;
  };
  sheet.innerHTML = `<button class="x" aria-label="Close">×</button>
    <small>${ringState(group)[1]}</small><h2 id="part">${esc(group.title)}</h2>
    ${group.stories.map(detail).join("")}`;
  $(".x",sheet).onclick = ()=>sheet.close();
  if (feature) $(`[data-id="${CSS.escape(feature)}"]`,sheet).open = true;
  sheet.showModal();
  if (feature) $("details[open] summary",sheet).focus();
  map.run();
  sheet.onclose = ()=>{
    if (sheet.open) return; // A previous close event can arrive after another part opens.
    sheet.replaceChildren();
    map?.run?.();
  };
}

function historyPanel() {
  if (data.frames.length<2) return "";
  const seen = new Set();
  const stops = data.frames.map((f,i)=>{
    const key = f.plan || f.request;
    if (i && (!f.view || seen.has(key))) return "";
    seen.add(key);
    const title = !i ? "First words" : f.plan ? "Plan" : data.views[f.view].stage;
    return `<button data-step="${i}">${seen.size} · ${esc(title)}</button>`;
  });
  return fold("timeline","Map history",`<div class="timeline">
    <input type="range" aria-label="Frame" min="0" max="${data.frames.length-1}">
    <div>${stops.join("")}</div><button data-step="${data.frames.length-1}">Live</button></div>`);
}

function planDetails({frame,view,list,live},areas) {
  const waves = data.planWork[frame.plan] || [];
  const work = waves.map(row=>`<li data-wave="${esc(row.id)}"><strong>${esc(row.label)}</strong>
    ${frame.demos?.includes(row.id) ? paragraphs([row.demo]) : ""}
    ${paragraphs([frame.deliveryStates?.[row.id]])}</li>`).join("");
  const priorities = list.map(s=>`<tr data-id="${esc(s.id)}"><th scope="row">${esc(s.label)}</th>
    <td>${esc(s.priority)}
      ${s.plannerPriority ? `<small>Planner · ${esc(s.plannerPriority)}</small>` : ""}</td>
    <td>${esc(s.priorityReason)}</td></tr>`).join("");
  const tiles = new Map(view?.map.tiles.map(t=>[t.id,t.label]));
  const feature = s=>{
    const wave = waves.find(row=>row.stories.includes(s.id));
    const steps = (s.steps || []).map(id=>tiles.get(id)).filter(Boolean);
    return `<details data-id="${esc(s.id)}" id="feature-${esc(s.id)}">
      <summary>${mark(s)}<span>${esc(s.label)}</span><small>${words[s.state]}</small></summary>
      <div class="in">${paragraphs([s.text,wave?.label])}
      ${steps.length ? `<ol>${steps.map(t=>`<li>${esc(t)}</li>`).join("")}</ol>` : ""}</div></details>`;
  };
  const catalog = areas.map(a=>{
    const parts = a.parts.map(p=>`<details id="part-${esc(p.id)}">
      <summary><span>${esc(p.title)}</span><small>${partSummary(p)}</small></summary>
      ${p.stories.map(feature).join("")}</details>`).join("");
    return !a.title ? parts : `<details id="area-${esc(a.id)}">
      <summary><span>${esc(a.title)}</span><small>${amount(a.stories.length,"feature")}</small></summary>
      ${parts}</details>`;
  }).join("");
  let scope = paragraphs([data.idea.text]);
  if (view) {
    const block = (name,items)=>section(name,paragraphs(items));
    scope += block("Who it’s for",view.map.roles.map(r=>r.label))+
      block("What we build",view.scope)+block("Outside this plan",view.uses)+
      block("Out of scope",view.map.outOfScope.map(s=>s.label))+
      block("Changes",view.changes)+block("Settled",view.settled)+
      block("Quality",view.quality)+block("Open risks",view.risks);
    if (!frame.plan) {
      scope += view.passage.map(([label,text])=>block(label,[text])).join("");
      scope += view.issues.map(issue=>
        `<p data-issue="${esc(issue.id)}">${esc(issue.question)}</p>`).join("");
      scope += view.map.ideas.map(i=>block(i.title,[i.status,i.story,i.why,i.cost])).join("");
    }
  }
  return fold("catalog","All features",catalog)+fold("scope","Scope and decisions",scope)+
    fold("wavePlan","Build order",work && `<ul>${work}</ul>`)+
    fold("priorities","Feature priorities",priorities && `<table aria-label="Feature priorities">
      <thead><tr><th>Feature</th><th>Priority</th><th>Reason</th></tr></thead>
      <tbody>${priorities}</tbody></table>`)+(live ? usage(data.timeCost) : "");
}

function usage(cost) {
  const phases = {planning_pre_spec:"Understanding",planning_spec:"Planning",planning_review:"Review",
    preview:"Story previews",build:"Build",walk:"Checks"};
  const rows = Object.entries(cost.phases).map(([key,r])=>{
    const tokens = r.fresh_input_tokens+r.output_tokens;
    const cached = r.cached_input_tokens.toLocaleString();
    const label = r.usageMissing ? " · usage incomplete" : r.approximate ? " · estimate" : "";
    return section(phases[key],paragraphs([
      `${Math.round(r.seconds)} s · ${tokens.toLocaleString()} tokens · ${cached} cached${label}`,
      ...(r.calls || [])]));
  }).join("");
  return fold("usage","Time and usage",rows+section("Last reported",paragraphs(
    Object.entries(cost.routes).map(([key,value])=>key+" · "+value))));
}

let mapChoice;
function planPage() {
  return `<div class="plan"><aside aria-live="polite"></aside>
    <p class="previewNote" role="status" hidden></p>
    <div class="mapHead">
      <div class="seg" role="group" aria-label="Shape of the map">
        <button data-map="ring">Ring</button><button data-map="skeleton">Skeleton</button>
        <button data-map="walk">▶ Play a story</button><button data-map="holds">What it holds</button>
      </div>
    </div>
    <section id="map" aria-label="Map of your app"></section></div>
    <p class="key">Inner rings merge when every feature passes Seldon’s checks.</p>
    <div class="folds"><div id="details"></div>${historyPanel()}<div id="designs"></div></div>`;
}

function drawFrame(index,playing=false,start) {
  clearTimeout(timer);
  const prior = model;
  model = project(data,index);
  const {frame,live,proof,ask,complete,list} = model;
  replay = live ? null : index;
  $(".progress").innerHTML = steps(frame.stage);
  $(".need").textContent = !live ? "Replay" : ask ? "Your turn" : proof && !complete ? "Checks open" : "";
  $(".need").classList.toggle("yes",!!ask);
  const focused = document.activeElement.matches("[data-watch]");
  const watch = live ? "▷ Watch it grow" : !playing || still.matches ? "Next frame →" : "Skip to end";
  const line = ask || frame.activity;
  const replayLabel = `Replay · ${index+1} of ${data.frames.length}`;
  const detail = !live ? [replayLabel,frame.detail || frame.chunk].filter(Boolean).join(" · ") :
    ask ? "Reply in your chat." : frame.detail || frame.chunk;
  $("aside").innerHTML = `<div class="now${ask?" ask":""}"><b>${esc(line)}</b>
    ${detail ? `<span>${esc(detail)}</span>` : ""}
    ${data.frames.length>1 ? `<button class="link" data-watch>${watch}</button>` : ""}</div>`;
  if (focused) $("[data-watch]").focus({preventScroll:true});
  const previous = new Map(prior?.list.map(s=>[s.id,s.state]));
  const changes = list.filter(s=>previous.has(s.id) && previous.get(s.id)!==s.state);
  const changed = changes.find(s=>s.state==="working");
  const event = complete && !played.has(proof.candidate) ? "finish" : changed?.id;
  if (complete) played.add(proof.candidate);
  const areas = mapAreas(model), groups = areas.flatMap(a=>a.parts);
  const large = groups.length>6;
  const preferred = mapChoice || (frame.stage>=6 || frame.stage<=1 && list.length ? "ring" : "skeleton");
  const preview = model.view?.map.preview;
  const note = $(".previewNote");
  note.textContent = preview?.state==="drawing" ? "Drawing your story…" :
    preview?.state==="failed" ? "Couldn’t draw your story. You can still decide in chat." : "";
  note.hidden = !note.textContent;
  const shapes = {skeleton:Skeleton};
  if (!large) shapes.ring = Radiant;
  else if (areas.length<=6 && areas.every(a=>a.title && a.id)) shapes.ring = Sphere;
  $(".mapHead [data-map=ring]").textContent = large ? "Sphere" : "Ring";
  if (preview?.walks?.length) shapes.walk = StoryPlayer;
  if (preview?.holds?.length) shapes.holds = Holds;
  const mode = shapes[preferred] ? preferred : "skeleton";
  $(".mapHead").hidden = Object.keys(shapes).length===1;
  for (const button of document.querySelectorAll(".mapHead [data-map]")) {
    button.hidden = !shapes[button.dataset.map];
    button.setAttribute("aria-pressed",button.dataset.map===mode);
  }
  const host = $("#map");
  if (!(map instanceof shapes[mode])) {
    map?.destroy();
    host.style.minHeight = "";
    host.className = shapes[mode]===Sphere ? "sphere" : mode;
    map = new shapes[mode](host);
  }
  if (map instanceof Sphere) map.set(areas,data.idea.label,changed?.id || changes[0]?.id || event);
  else if (mode==="ring") map.set({groups,complete},"Your idea",event);
  else if (mode==="skeleton") map.set(model,data.idea.label);
  else map.set(preview,JSON.stringify([frame.view,frame.revision,preview.walks.length]),start,list);
  $("aside").hidden = live && (mode==="walk" || mode==="holds");
  $("#map").inert = playing && !live && !still.matches;
  $(".key").hidden = mode!=="ring" || large || !list.length;
  const slider = $("#timeline input");
  if (slider) slider.value = index;
  $("#details").innerHTML = planDetails(model,areas);
  $("#designs").hidden = !live;
  if (playing && !live && !still.matches && !document.hidden) {
    for (const path of document.querySelectorAll("#map path"))
      path.animate([{opacity:.35},{opacity:1}],{duration:410,easing});
    timer = setTimeout(()=>drawFrame(index+1,true),1300);
  } else timer = null;
}

function render() {
  const page = pageName(), i = data.frames.length-1;
  const {idea} = data;
  document.title = idea.label+" · Seldon";
  $("h1").textContent = idea.label;
  $(".head p").textContent = shortLine(idea.line);
  for (const a of document.querySelectorAll(".top nav a")) {
    if (a.dataset.page===page) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  }
  clearTimeout(timer);
  timer = null;
  const refresh = page==="map" && map && !(map instanceof Radiant);
  if (!refresh) {
    map?.destroy();
    map = null;
  }
  replay = null;
  mockSize.disconnect();
  for (const link of document.querySelectorAll(".mock-item a")) URL.revokeObjectURL(link.href);
  const body = $("#body");
  if (page==="map") {
    if (!refresh) body.innerHTML = planPage();
    else {
      $("#timeline")?.remove();
      $("#details").insertAdjacentHTML("afterend",historyPanel());
      $("#designs").replaceChildren();
    }
    drawFrame(i);
    if (data.mockups?.length) {
      $("#designs").innerHTML = fold("looks","Screen designs",'<div id="mockOptions"></div>');
      $("#looks").open = !data.mockups[0].approved;
      showMocks(data.mockups);
    }
    const slider = $("#timeline input");
    if (slider) slider.oninput = ()=>drawFrame(+slider.value);
  } else {
    model = project(data);
    $(".progress").innerHTML = steps(model.frame.stage);
    $(".need").classList.toggle("yes",!!model.ask);
    $(".need").textContent = model.ask ? "Your turn" : model.proof && !model.complete ? "Checks open" : "";
    body.innerHTML = page==="proof" ? proofPage(model) : tryPage(model);
    if (page==="proof") {
      const selected = model.list.find(s=>encodeURIComponent(s.id)===location.hash.slice(1));
      wireProof(selected?.id);
    }
  }
}

function anchor(id) {
  if (id) {
    const dot = $(`[data-dot="${CSS.escape(id)}"]`);
    if (box(dot)) return dot;
  }
  return $(".dial");
}

document.addEventListener("click",e=>{
  const el = e.target.closest("button,a");
  if (!el) return;
  const d = el.dataset;
  if (data && d.page && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
    e.preventDefault();
    const source = box(sheet.open ? $("details[open] .mk",sheet) : anchor(d.proof));
    flight?.cancel();
    sheet.close();
    history.pushState(null,"",el.href);
    scrollTo(0,0);
    $("h1").focus({preventScroll:true});
    render();
    pass(source,anchor(d.proof));
  } else if (d.map) {
    mapChoice = d.map;
    drawFrame(replay ?? data.frames.length-1,false,d.walk);
    if (d.walk) $(".playBtn").focus();
  } else if ("group" in d) pick(d.group);
  else if ("step" in d) drawFrame(+d.step);
  else if ("watch" in d) {
    const next = replay===null ? 0 : timer ? data.frames.length-1 : replay+1;
    drawFrame(next,true);
  }
});

window.onpopstate = ()=>{ if (data) { sheet.close(); render(); } };
still.onchange = ()=>{
  if (still.matches) document.getAnimations().forEach(a=>a.finish());
  if (map && replay!=null) drawFrame(replay,!!timer);
};
document.onvisibilitychange = ()=>{
  if (!timer) return;
  clearTimeout(timer);
  if (!document.hidden) timer = setTimeout(()=>drawFrame(replay+1,true),1300);
};

async function poll() {
  if (document.hidden || sheet.open || replay!=null) return;
  let response, next, version;
  try {
    if (revision) {
      const check = await fetch("revision");
      if (!check.ok) throw Error(check.status);
      version = await check.text();
      if (revision===version) { $("#error").textContent=""; return; }
    }
    response = await fetch("state.json");
    if (!response.ok) throw Error(response.status);
    next = await response.json();
  } catch {
    $("#error").textContent = "Live status unavailable";
    return;
  }
  if (sheet.open || replay!=null) return;
  $("#error").textContent = "";
  const first = !data;
  const open = [...document.querySelectorAll("#body details[open]")].map(el=>el.id
    ? "#"+CSS.escape(el.id) : el.dataset.story ? `[data-story="${CSS.escape(el.dataset.story)}"]` : null);
  const focused = document.activeElement.closest("[data-group],[data-story],details[id]");
  data = next;
  revision = response.headers.get("X-Seldon-Revision") || version;
  render();
  for (const selector of open.filter(Boolean)) {
    const el = $(selector);
    if (el) el.open = true;
  }
  if (first) {
    const origin = sessionStorage.getItem("dial");
    sessionStorage.removeItem("dial");
    if (origin) pass(JSON.parse(origin),$(".dial"));
  } else if (focused) {
    const key = focused.dataset.group ?? focused.dataset.story;
    const target = key===undefined ? document.getElementById(focused.id) :
      $(`[data-group="${CSS.escape(key)}"],[data-story="${CSS.escape(key)}"]`);
    (target?.matches("button") ? target : target?.querySelector("summary"))?.focus({preventScroll:true});
  }
}

if ($("#now")) home();
else {
  async function follow() {
    await poll();
    setTimeout(follow,2000);
  }
  follow();
}
