// C20. Preview a saved plan in place. Only navigation and playback live here.
function shapeBox(container,element) {
  const {left,top} = container.getBoundingClientRect();
  const b = element.getBoundingClientRect();
  return {left:b.left-left,right:b.right-left,top:b.top-top,bottom:b.bottom-top,
    x:b.left-left+b.width/2,y:b.top-top+b.height/2};
}

function pathBetween(a,b,vertical=false) {
  const x = (a.right+b.left)/2, y = (a.bottom+b.top)/2;
  return vertical ? `M${a.x} ${a.bottom}C${a.x} ${y} ${b.x} ${y} ${b.x} ${b.top}` :
    `M${a.right} ${a.y}C${x} ${a.y} ${x} ${b.y} ${b.left} ${b.y}`;
}

class StoryPlayer {
  constructor(host) {
    this.host = host;
    this.resize = new ResizeObserver(()=>this.trace(false));
    this.hide = ()=>{ if (document.hidden) this.pause(); };
    document.addEventListener("visibilitychange",this.hide);
    host.onclick = e=>{
      const action = e.target.closest("[data-w]")?.dataset.w;
      if (!action) return;
      if (action==="play" && !this.timer) return this.play();
      this.pause();
      const [key,index] = action.split(":");
      if (key==="story") this.choose(this.preview.walks[+index]);
      if (key==="step" || key==="chapter") this.step(+index);
      if (key==="if") this.ask(this.answer===+index ? null : +index);
      $(`[data-w="${action}"]`,host)?.focus({preventScroll:true});
    };
  }

  destroy() {
    clearTimeout(this.timer);
    document.removeEventListener("visibilitychange",this.hide);
    this.host.onclick = null;
    this.resize.disconnect();
  }

  set(preview,view,start,list) {
    if (this.preview && this.view===view && !start) return;
    clearTimeout(this.timer);
    this.timer = null;
    this.preview = preview;
    this.view = view;
    this.found = new Map();
    this.titles = new Map(list.map(s=>[s.id,s.title]));
    const choices = preview.walks.map((w,i)=>
      `<button data-w="story:${i}">${esc(w.title)}</button>`).join("");
    this.host.innerHTML = `<div class="wTop"><div class="seg" role="group" aria-label="Stories">
      ${choices}</div><p class="wPart"></p></div>
      <nav class="chapters" aria-label="Chapters"></nav>
      <div class="wStage"></div><p class="wSay" aria-live="polite"></p>
      <div class="wBar"><button class="btn playBtn" data-w="play"></button>
        <div class="ticks"></div><span></span></div>
      <details class="wUses"></details><div class="moments"></div>
      <div class="wIf"></div><div class="wAnswer" aria-live="polite"></div>
      <details class="wFound" hidden><summary></summary><div></div></details>
      ${coverage(preview.walks[0],list)}<p>Ask in chat for another story.</p>`;
    this.resize.disconnect();
    this.stage = $(".wStage",this.host);
    this.resize.observe(this.stage);
    const touches = step=>stepStories(step).includes(start);
    const match = start && preview.walks.find(w=>w.steps.some(touches));
    this.choose(match || preview.walks[0], match ? match.steps.findIndex(touches) : 0);
  }

  choose(walk,index=0) {
    this.walk = walk;
    this.started = false;
    this.chapters = [];
    walk.steps.forEach((step,i)=>{
      if (!i || step.chapter!==walk.steps[i-1].chapter) this.chapters.push(i);
    });
    const nav = $(".chapters",this.host);
    nav.hidden = this.chapters.length<2;
    nav.innerHTML = this.chapters.map((i,n)=>
      `<button data-w="chapter:${i}" aria-label="Chapter ${n+1} ${esc(walk.steps[i].chapter || "")}">
        <i>${n+1}</i><span>${esc(walk.steps[i].chapter || "")}</span></button>`).join("");
    this.start = null;
    this.host.querySelectorAll(".wTop button").forEach((b,i)=>
      b.setAttribute("aria-pressed",walk===this.preview.walks[i]));
    this.step(index);
  }

  pause() {
    clearTimeout(this.timer);
    this.timer = null;
    this.label();
  }

  label() {
    const last = this.index===this.walk.steps.length-1;
    $(".playBtn",this.host).textContent = this.timer ? "❚❚ Pause" : last ? "↻ Play again" : "▶ Play";
  }

  play() {
    const last = this.walk.steps.length-1;
    this.timer = setTimeout(()=>this.index===last ? this.pause() : this.play(),5200);
    this.step(this.index===last ? 0 : this.index+Number(this.started));
    this.started = true;
  }

  step(index) {
    this.index = index;
    const s = this.walk.steps[index];
    const at = $(".wPart",this.host);
    at.innerHTML = esc(s.when)+(s.part ? ` · in <b>${esc(s.part)}</b>` : "");
    $(".wSay",this.host).textContent = s.say;
    const chapter = this.chapters.findLastIndex(i=>i<=index);
    const start = this.chapters[chapter];
    if (this.start!==start) {
      this.start = start;
      const steps = this.walk.steps.slice(start,this.chapters[chapter+1]);
      const moments = (this.walk.moments || []).filter(m=>m.chapter===start);
      const rows = moments.map(m=>{
        const name = this.walk.people.find(p=>p.id===m.person).name;
        return `<p><i title="${esc(name)}">${esc([...name][0])}</i>${esc(m.say)}
          <small>${esc(this.titles.get(m.feature))}</small></p>`;
      }).join("");
      $(".moments",this.host).innerHTML = rows ? `<details class="wMore">
        <summary>${amount(moments.length,"more moment")} in this chapter</summary>${rows}</details>` : "";
      this.size = steps.length;
      this.people = this.walk.people.filter(p=>steps.some(t=>t.from===p.id || t.to===p.id));
      this.changed = new Set(steps.flatMap(t=>Object.keys(t.set)));
      this.host.querySelectorAll(".chapters button").forEach((b,i)=>
        b.setAttribute("aria-current",i===chapter));
      $(".ticks",this.host).innerHTML = steps.map((t,i)=>
        `<button data-w="step:${start+i}" aria-label="Step ${i+1}: ${esc(t.say)}" title="${esc(t.say)}"></button>`).join("");
    }
    const uses = $(".wUses",this.host), ids = stepStories(s);
    uses.hidden = !ids.length;
    uses.innerHTML = `<summary>Uses ${amount(ids.length,"feature")}</summary>`+
      paragraphs(ids.map(id=>this.titles.get(id)).filter(Boolean));
    $(".wBar span",this.host).textContent = `${index-start+1} of ${this.size}`;
    this.host.querySelectorAll(".ticks button").forEach((b,n)=>{
      const i = start+n;
      b.classList.toggle("past",i<index);
      if (index===i) b.setAttribute("aria-current","step");
      else b.removeAttribute("aria-current");
    });
    this.label();
    const people = this.people.map(({id,name,role})=>{
      const hears = id===s.to && s.tell;
      return `<div class="who ${id===s.from?"acts":""} ${hears?"hears":""}">
        <i aria-hidden="true">${esc([...name][0] || "")}</i><div>${esc(name)}<small>${esc(role)}</small></div>
        ${hears ? `<q>${esc(s.tell)}</q>` : ""}</div>`;
    }).join("");
    // Rewind by folding only changes before this step. The prior value is never guessed.
    const before = new Map(this.walk.steps.slice(0,index).flatMap(x=>Object.entries(x.set)));
    const rest = this.preview.holds.filter(h=>!this.changed.has(h.id) && before.has(h.id))
      .map(h=>esc(h.name));
    const holds = this.preview.holds.filter(h=>this.changed.has(h.id)).map(({id,name})=>{
      const changed = Object.hasOwn(s.set,id);
      const prior = before.get(id), value = s.set[id];
      return `<div class="thing ${changed?"changed":prior?"":"empty"}"><small>${esc(name)}</small>
        <b>${esc(value || (prior ? "Last shown · "+prior : "Not shown yet"))}</b>
        ${changed && prior && value!==prior ? `<span class="prior">Last shown · ${esc(prior)}</span>` : ""}</div>`;
    }).join("");
    this.stage.innerHTML = `<svg aria-hidden="true"></svg>
      <div class="wPeople">${people ? "<small>People</small>"+people : ""}</div>
      <div class="wApp">${dial([])}<b>${esc(s.app)}</b>${s.from ? "" : "<small>By itself</small>"}</div>
      <div class="wThings">${holds ? "<small>What the app keeps</small>"+holds : ""}
        ${rest.length ? `<small class="kept">Also seen · ${rest.join(" · ")}</small>` : ""}</div>`;
    const options = s.ifs.map((q,i)=>`<button data-w="if:${i}">${esc(q.q)}</button>`).join("");
    $(".wIf",this.host).innerHTML = options ? `<h3>What if…</h3><div>${options}</div>` : "";
    this.ask(null);
    this.trace(true);
  }

  ask(index) {
    this.answer = index;
    const step = this.walk.steps[this.index];
    const choice = step.ifs[index];
    this.host.querySelectorAll(".wIf button").forEach((b,i)=>b.setAttribute("aria-pressed",index===i));
    this.stage.classList.toggle("uncertain",!!choice?.gap);
    const box = $(".wAnswer",this.host);
    box.classList.toggle("open",!!choice?.gap);
    box.hidden = !step.ifs.length;
    box.innerHTML = choice?.gap ? unresolved([choice.gap]) :
      choice ? `<small>What the plan says</small><b>${esc(choice.answer)}</b>` :
      "Pick a question, or ask your own in chat.";
    if (choice?.gap) {
      this.found.set(choice.gap,this.walk.title+" · "+step.when);
      const log = $(".wFound",this.host);
      log.hidden = false;
      $("summary",log).textContent = amount(this.found.size,"open question")+" found";
      $("div",log).innerHTML = [...this.found].map(([q,where])=>
        `<p>${esc(q)}<small>${esc(where)}</small></p>`).join("");
    }
  }

  trace(move) {
    const stage = this.stage;
    if (!stage?.isConnected) return;
    if (!move && this.width===stage.clientWidth) return;
    this.width = stage.clientWidth;
    const at = el=>shapeBox(stage,el);
    const app = $(".dial",stage), center = at(app);
    const actions = $(".acts",stage), hears = $(".hears",stage);
    const flat = getComputedStyle(stage).gridTemplateColumns.split(" ").length===1;
    const changed = [...stage.querySelectorAll(".changed")];
    const paths = [];
    if (actions) paths.push([pathBetween(at(actions),center,flat),"in",0]);
    const wait = actions ? 750 : 180;
    const base = flat ? at($(".wApp",stage)) : center;
    for (const tile of changed) paths.push([pathBetween(base,at(tile),flat),"keep",wait]);
    if (hears) paths.push([pathBetween(at(hears),center,flat),"out",wait+850]);
    const svg = $("svg",stage);
    svg.innerHTML = paths.map(([d,kind])=>`<path d="${d}" class="${kind}" pathLength="1"/>`).join("");
    if (!move || still.matches) return;
    for (const [d,kind,delay] of paths) {
      const dot = document.createElementNS(svg.namespaceURI,"circle");
      dot.setAttribute("r",4.5);
      dot.style.offsetPath = `path("${d}")`;
      svg.append(dot);
      const direction = kind==="out" ? "reverse" : "normal";
      dot.animate([{offsetDistance:"0%",opacity:1},{offsetDistance:"100%",opacity:1}],
        {duration:730,delay,easing,direction}).onfinish = ()=>dot.remove();
    }
    app.animate([{scale:1},{scale:1.1},{scale:1}],{duration:650,delay:wait-140,easing});
    for (const tile of changed) $("b",tile).animate([{opacity:0},{opacity:1}],
      {duration:380,delay:wait+580,fill:"backwards"});
    $("q",stage)?.animate([{opacity:0,translate:"-8px 0"},{opacity:1,translate:"0 0"}],
      {duration:400,delay:wait+1500,fill:"backwards"});
  }
}

function unresolved(items) {
  return `<small>Nobody decided this yet</small>${items.map(q=>`<b>${esc(q)}</b>`).join("")}
    <p>Tell Seldon in chat.</p>`;
}

// Keep neighbours in adjacent columns so a connection never passes behind a middle card.
function holdColumns({holds,links}) {
  const neighbours = new Map(holds.map(h=>[h.id,new Set()]));
  for (const {from,to} of links) {
    neighbours.get(from).add(to);
    neighbours.get(to).add(from);
  }
  const columns = [[],[],[]], seen = new Set();
  for (const id of neighbours.keys()) {
    if (seen.has(id)) continue;
    let layer = [id], depth = 0;
    while (layer.length) {
      const next = new Set();
      for (const item of layer) {
        seen.add(item);
        columns[depth===0 ? 0 : depth%2 ? 1 : 2].push(item);
        for (const other of neighbours.get(item)) next.add(other);
      }
      layer = [...next].filter(other=>!seen.has(other));
      depth++;
    }
  }
  return columns.filter(col=>col.length);
}

class Holds {
  constructor(host) {
    this.host = host;
    this.resize = new ResizeObserver(()=>this.lines());
    host.onclick = e=>{
      const button = e.target.closest("[data-h]");
      if (!button) return;
      const id = button.dataset.h;
      this.select(this.chosen===id ? null : id);
    };
  }

  destroy() {
    this.host.onclick = null;
    this.resize.disconnect();
  }

  set(preview,view) {
    if (this.preview && this.view===view) return;
    this.preview = preview;
    this.view = view;
    this.holds = new Map(preview.holds.map(h=>[h.id,h]));
    const {holds,links} = preview;
    // Follow only ownership edges. Independent records stay outside the enclosing box.
    const children = new Map(holds.map(h=>[h.id,[]]));
    for (const h of holds) children.get(h.belongs)?.push(h);
    const roots = holds.filter(h=>children.get(h.id).length && !this.holds.has(h.belongs));
    const independent = new Set(holds);
    const item = id=>{
      const h = this.holds.get(id);
      const parent = this.holds.get(h.belongs);
      const part = parent && parent!==h && !roots.includes(parent) ?
        `<small class="parent">Part of ${esc(parent.name)}</small>` : "";
      return `<button data-h="${esc(id)}"><b>${esc(h.name)}</b><small>${esc(h.remembers)}</small>${part}</button>`;
    };
    const group = nodes=>{
      if (!nodes.length) return "";
      const ids = new Set(nodes.map(h=>h.id));
      const links = this.preview.links.filter(l=>ids.has(l.from) && ids.has(l.to));
      const cols = holdColumns({holds:nodes,links}).map(layer=>
        `<div>${layer.map(item).join("")}</div>`).join("");
      return `<div class="hCols">${cols}</div>`;
    };
    const boxes = roots.map(root=>{
      independent.delete(root);
      const nested = children.get(root.id);
      for (const h of nested) {
        independent.delete(h);
        nested.push(...children.get(h.id));
      }
      return `<div class="ownerBox"><button data-h="${esc(root.id)}"><b>${esc(root.name)}</b>
        ${esc(root.remembers)}</button>${group(nested)}</div>`;
    });
    this.host.innerHTML = `<p>${boxes.length ? "Each box holds what belongs to it. " : ""}
      ${links.length && "belongs" in holds[0] ? "Lines show what is used to make what." : ""}
      Pick one to see its connections.</p>
      <div class="hMap"><svg aria-hidden="true"></svg>${boxes.join("")}${group([...independent])}</div>
      <div class="hMore" aria-live="polite"></div>`;
    this.grid = $(".hMap",this.host);
    this.nodes = new Map([...this.grid.querySelectorAll("button")].map(b=>[b.dataset.h,b]));
    this.resize.disconnect();
    this.resize.observe(this.grid);
    this.select(null);
    this.lines(true);
  }

  lines(animate=false) {
    const svg = $("svg",this.grid);
    const at = id=>shapeBox(this.grid,this.nodes.get(id));
    svg.innerHTML = this.preview.links.map(({from,to,many,open},i)=>{
      const a = at(from), b = at(to);
      const group = this.nodes.get(from).closest(".hCols");
      const same = group && group===this.nodes.get(to).closest(".hCols");
      const forward = same && a.right<b.left, reverse = same && a.left>b.right;
      const offset = reverse ? -8 : 8;
      const x = (reverse ? b.right : b.left)-(many ? offset : 0);
      let d;
      if (!same) {
        const lane = -4-(i%3)*3;
        d = `M${a.left} ${a.y}H${lane}V${b.y}H${b.left}`;
      } else if (forward || reverse)
        d = pathBetween({right:forward ? a.right : a.left,y:a.y},{left:x,y:b.y});
      else d = `M${a.left} ${a.y-6}c-18 0 -18 ${b.y-a.y+12} 0 ${b.y-a.y+12}`;
      const grow = animate && !still.matches && !open;
      const fork = many && (forward || reverse) ?
        `<path d="M${x} ${b.y}l${offset} -6M${x} ${b.y}h${offset}M${x} ${b.y}l${offset} 6"/>` : "";
      return `<g class="${open?"open":""}"><path class="${grow?"grows":""}" pathLength="1"
        style="animation-delay:${i*60}ms" d="${d}"/>${fork}</g>`;
    }).join("");
    this.highlight();
  }

  highlight() {
    const links = this.preview.links;
    this.grid.querySelectorAll("g").forEach((el,i)=>
      el.classList.toggle("dim",!!this.chosen && !this.near.includes(links[i])));
  }

  select(id) {
    this.chosen = id;
    this.near = this.preview.links.filter(l=>!id || l.from===id || l.to===id);
    this.highlight();
    const related = new Set(this.near.flatMap(l=>[l.from,l.to]));
    for (const h of this.holds.values()) {
      if (h.id===id) related.add(h.belongs);
      if (h.belongs===id) related.add(h.id);
    }
    for (const [key,el] of this.nodes) {
      el.setAttribute("aria-pressed",id===key);
      el.classList.toggle("dim",!!id && id!==key && !related.has(key));
    }
    const chosen = this.holds.get(id);
    const uses = this.preview.walks.filter(w=>w.steps.some(s=>Object.hasOwn(s.set,id)));
    const unresolvedHolds = (chosen ? [chosen] : this.preview.holds).map(h=>h.open);
    const gaps = [...new Set([...this.near.map(l=>l.open),...unresolvedHolds].filter(Boolean))];
    const info = chosen ? [chosen.remembers,...uses.map(w=>"In “"+w.title+"”")] : [];
    $(".hMore",this.host).innerHTML = `<div><h3>${esc(chosen?.name || "In words")}</h3>
      ${paragraphs(info)}${this.near.map(l=>`<p><small>${esc(this.holds.get(l.from).name)} →
        ${esc(this.holds.get(l.to).name)}</small>${esc(l.says)}</p>`).join("")}</div>
      ${gaps.length ? `<div class="wAnswer open">${unresolved(gaps)}</div>` : ""}`;
  }
}
