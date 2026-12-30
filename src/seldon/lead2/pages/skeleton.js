// C20. The store owns the branches. This view owns only navigation and layout.
const amount = (n, one, many=one+"s") => n+" "+(n===1 ? one : many);
const storyCount = rows => amount(rows.filter(r=>r.kind==="story").length,"feature");
const hint = row => row.change ? `<small class="fresh">${esc(row.change)}</small>` : "";
const questions = row => row.gaps.map(label=>
  `<span class="gap">${esc(label)} · Reply in your chat.</span>`).join("");

const stepStories = step => step.uses || (step.story ? [step.story] : []);

function coverage(walk,list) {
  const used = new Set(walk.steps.flatMap(stepStories));
  const moments = new Set(walk.moments?.map(m=>m.feature));
  const played = list.filter(s=>used.has(s.id)).length;
  const count = list.filter(s=>moments.has(s.id)).length;
  const missing = walk.missing ? list.filter(s=>walk.missing.includes(s.id)) :
    list.filter(s=>!used.has(s.id));
  const note = missing.length ? `<details class="missing">
    <summary>${amount(missing.length,"feature")} still missing from A to Z</summary>
    ${paragraphs(missing.map(s=>s.title))}</details>` : "";
  return `<p class="dayCount">A to Z · ${amount(list.length,"feature")} · ${played} played ·
    ${amount(count,"moment")}</p>${note}`;
}

class Skeleton {
  constructor(host) {
    this.host = host;
    this.closed = new Set();
    this.folded = new Set();
    this.jumped = new Map();
    this.find = "";
    this.resize = new ResizeObserver(()=>{
      if (this.width!==host.clientWidth) this.lines();
    });
    this.resize.observe(host);
    host.onclick = e=>{
      const action = e.target.closest("[data-sk]")?.dataset.sk;
      if (!action) return;
      const [kind,value] = action.split(/:(.*)/s);
      const toggle = key=>this[key] = this[key]===value ? null : value;
      if (kind==="jump") return this.jump(value);
      if (["part","area","depth"].includes(kind)) this.find = "";
      if (kind==="area") {
        if (this.closed.has(value)) this.closed.delete(value);
        else this.closed.add(value);
      }
      if (kind==="part") {
        if (this.depth===1) toggle("single");
        else if (this.folded.has(value)) this.folded.delete(value);
        else this.folded.add(value);
      }
      if (kind==="depth") {
        this.depth = Number(value);
        this.single = null;
        this.folded.clear();
      }
      if (kind==="leaf") toggle("opened");
      if (kind==="role") toggle("role");
      if (kind==="links") this.links = !this.links;
      this.render();
    };
  }

  destroy() {
    this.resize.disconnect();
    this.host.onclick = null;
  }

  set({list,view},title) {
    this.title = title;
    this.list = list;
    const map = view?.map;
    this.playable = new Set(map?.preview?.walks?.flatMap(w=>w.steps.flatMap(stepStories)));
    const first = map?.preview?.walks?.[0];
    this.coverage = first ? coverage(first,list) : "";
    const played = new Set(first?.steps.flatMap(stepStories));
    const moments = new Set(first?.moments?.map(m=>m.feature));
    const states = new Map(list.map(s=>[s.id,s]));
    const tiles = new Map(map?.tiles.map(t=>[t.id,t]));
    this.roles = new Map(map?.roles.map(r=>[r.id,r.label]));
    if (!this.roles.has(this.role)) this.role = "";
    this.feeds = map?.links || [];
    const changes = new Map(map?.changes.filter(c=>c.kind==="tiles").map(c=>[c.id,c.change]));
    this.dropped = map?.changes.filter(c=>c.kind==="tiles" && c.change==="dropped") || [];
    for (const [id,tile] of tiles) tiles.set(id,{...tile,change:changes.get(id),destinations:[]});
    for (const {source,target,label} of this.feeds)
      tiles.get(source).destinations.push(label+" → "+tiles.get(target).label);
    if (!this.feeds.length) this.links = false;
    this.spots = {you:[],broken:[],building:[],new:[],ideas:[]};
    this.areas = map?.tree.map(area=>({...area,parts:area.parts.map(part=>{
      const key = JSON.stringify(part.id);
      const locate = (row,target)=>{
        const place = {area:area.id,part:key,target};
        if (row.gaps.length) this.spots.you.push(place);
        if (row.change==="new") this.spots.new.push(place);
        if (row.ghost) this.spots.ideas.push(place);
        if (["broken","building"].includes(row.state)) this.spots[row.state].push(place);
      };
      locate(part,"part:"+key);
      const rows = part.children.map(child=>{
        const steps = child.steps.map(id=>tiles.get(id));
        const story = child.kind==="story" && states.get(child.id);
        const id = child.kind+":"+child.id;
        const row = {...child,key:id,steps,state:story?.state || "planned",text:story?.text,
          ghost:["idea","what-if"].includes(child.kind),
          roles:story?.people?.length ? story.people : [...new Set(steps.map(t=>t.role))]};
        locate(row,"leaf:"+id);
        return row;
      });
      const stories = rows.filter(r=>r.kind==="story");
      const used = stories.filter(r=>played.has(r.id)).length;
      const more = stories.filter(r=>moments.has(r.id)).length;
      const coverage = !this.coverage || !stories.length ? "" :
        `<small class="coverage">${used} of ${stories.length} played · ${amount(more,"moment")}</small>`;
      return {...part,key,rows,coverage};
    })})) || [];
    const parts = this.areas.flatMap(a=>a.parts);
    this.n = parts.length;
    const rows = parts.flatMap(p=>p.rows);
    this.hasSteps = rows.some(r=>r.kind==="story" && r.steps.length);
    const big = this.n>8 || list.length>24 || (!list.length && rows.length>24);
    if (!this.depth || (big && !this.big)) this.depth = big ? 1 : this.host.clientWidth>900 ? 3 : 2;
    this.big = big;
    if (this.n>16 && !this.collapsed) this.closed = new Set(this.areas.filter(a=>a.label).map(a=>a.id));
    this.collapsed = this.n>16;
    this.render();
  }

  jump(kind) {
    const places = this.spots[kind];
    const next = (places.findIndex(p=>p.target===this.jumped.get(kind))+1)%places.length;
    const {part,area,target} = places[next];
    this.jumped.set(kind,target);
    this.find = this.role = "";
    this.closed.delete(area);
    this.folded.delete(part);
    this.single = part;
    this.opened = target.startsWith("leaf:") ? target.slice(5) : null;
    this.render();
    const el = $(`[data-sk="${CSS.escape(target)}"]`,this.host);
    el.focus({preventScroll:true});
    el.scrollIntoView({block:"center",behavior:still.matches ? "instant" : "smooth"});
    if (!still.matches) el.animate([{boxShadow:"0 0 0 0 #f5e8c8cc"},{boxShadow:"0 0 0 14px #f5e8c800"}],
      {duration:900,iterations:2});
  }

  tools() {
    const segment = (key,items,chosen)=>`<div class="seg">${items.map(([value,label])=>
      `<button data-sk="${key}:${esc(value)}" aria-pressed="${chosen===value}">${esc(label)}</button>`
    ).join("")}</div>`;
    const depths = [[1,"Parts"],[2,this.list.length ? "Features" : "Steps"]];
    if (this.hasSteps) depths.push([3,"Steps"]);
    const roles = [...this.roles];
    const paths = roles.length>2 ? `<select class="path" aria-label="Whose path">
      <option value="">Whose path</option>${roles.map(([id,label])=>
        `<option value="${esc(id)}"${id===this.role?" selected":""}>${esc(label)}</option>`
      ).join("")}</select>`
      : roles.length ? segment("role",roles.map(([id,label])=>[id,label+"’s path"]),this.role) : "";
    const labels = {you:"needs you",broken:"to fix",building:"being built",new:"new",ideas:"ideas"};
    const jumps = Object.entries(this.spots).filter(([,v])=>v.length).map(([k,v])=>{
      const label = k==="ideas" && v.length===1 ? "idea" : labels[k];
      return `<button data-sk="jump:${k}" class="${k}">${v.length} ${label}</button>`;
    }).join("");
    return `<div class="skTools">${segment("depth",depths,Math.min(this.depth,depths.length))}${paths}
      ${this.feeds.length ? segment("links",[[true,"What feeds what"]],!!this.links) : ""}
      <input class="find" type="search" aria-label="Find a word" placeholder="Find a word"
        value="${esc(this.find)}"><div class="jumps">${jumps}</div></div>`;
  }

  style(r) {
    const dim = this.role && !r.roles.includes(this.role);
    return [r.state,r.ghost && "ghost",r.gaps.length && "question",dim && "dim"].filter(Boolean).join(" ");
  }

  leaf(row) {
    const open = this.opened===row.key;
    const show = row.kind==="story" && (this.depth===3 || open || this.query);
    const steps = show ? row.steps.map(t=>{
      const note = [t.scope==="later" && "Later",t.scope==="out" && "Out of scope",
        t.change!==row.change && t.change].filter(Boolean).join(" · ");
      return `<span>${esc(t.label)}${note ? " · "+esc(note) : ""}</span>`;
    }).join("") : "";
    const faces = row.roles.map(id=>{
      const label = this.roles.get(id);
      return label ? `<i title="${esc(label)}" aria-label="${esc(label)}">${esc([...label][0])}</i>` : "";
    }).join("");
    const tag = {"what-if":"What if",idea:"Idea",note:"Unplaced",tile:"Step"}[row.kind];
    const detail = [row.detail];
    if (row.kind==="tile") detail.push(this.roles.get(row.steps[0].role),row.steps[0].feature);
    if (this.links) detail.push(...row.steps.flatMap(t=>t.destinations));
    const sentence = show && row.text && row.text!==row.label ? `<span class="explain">${esc(row.text)}</span>` : "";
    const info = open ? detail.filter(Boolean).map(text=>
      `<span class="explain">${esc(text)}</span>`).join("") : "";
    const badge = [tag,row.scope].filter(Boolean).join(" · ");
    const label = row.kind==="story" ? words[row.state] : tag;
    const play = row.kind==="story" && this.playable.has(row.id) ?
      `<button class="leafPlay" data-map="walk" data-walk="${esc(row.id)}"
        aria-label="Play ${esc(row.label)}">▶ Play</button>` : "";
    return `<li><button class="leaf ${this.style(row)}" data-sk="leaf:${esc(row.key)}"
      data-kind="${row.kind}" data-id="${esc(row.id)}" aria-expanded="${open}"
      title="${esc(label || row.label)}"><b>${mark(row)}${esc(row.label)}</b>
      <span class="faces">${hint(row)}${badge?`<small>${esc(badge)}</small>`:""}${faces}</span>
      ${questions(row)}${sentence}${steps?`<span class="how">${steps}</span>`:""}${info}
      ${open && row.ghost ? '<span class="explain">Reply in your chat.</span>' : ""}</button>${play}</li>`;
  }

  bars(rows,id,key) {
    const bars = rows.filter(r=>r.kind==="story" || r.ghost);
    if (!bars.length) return "";
    const totals = new Map();
    const dots = bars.map(r=>{
      const kind = r.ghost ? "ghost" : r.gaps.length ? "question" : r.change==="new" ? "fresh" : r.state;
      totals.set(kind,(totals.get(kind) || 0)+1);
      const title = [r.label,r.ghost ? "Idea" : words[r.state],r.change,...r.gaps].filter(Boolean);
      return `<i class="${kind}${this.role && !r.roles.includes(this.role)?" dim":""}"
        title="${esc(title.join(" · "))}" aria-hidden="true"></i>`;
    }).join("");
    const labels = {question:"wait for you",broken:"to fix",fresh:"new",ghost:"ideas",
      building:"being built",tried:"tried",working:"working",built:"built",planned:"planned"};
    const tell = Object.entries(labels).filter(([kind])=>totals.has(kind)).map(([kind,label])=>{
      const n = totals.get(kind);
      const one = {question:"waits for you",ghost:"idea"}[kind];
      return `<em class="${kind}">${amount(n,one || label,label)}</em>`;
    }).join(" · ");
    return `<span class="beads" ${key}>${dots}<span class="tell" id="${id}">${tell}</span></span>`;
  }

  branch(part,hit,shut) {
    const open = this.query || (this.depth===1 ? this.single===part.key : !this.folded.has(part.key));
    const rows = hit ? part.rows : part.rows.filter(r=>
      this.matches([r.label,...r.gaps,...r.steps.map(t=>t.label)]));
    if (shut || !hit && !rows.length) return "";
    const stories = rows.filter(r=>r.kind==="story");
    const [state,summary] = stories.length ? partState(stories) : ["",amount(rows.length,"item")];
    const waiting = part.gaps.length || rows.some(r=>r.gaps.length);
    const key = `data-sk="part:${esc(part.key)}"`;
    const id = "bars-"+encodeURIComponent(part.key);
    const lights = open ? "" : this.bars(rows,id,key);
    return `<section class="branch"><button class="limb ${state}${waiting?" question":""}"
      ${key} aria-expanded="${!!open}" ${lights ? `aria-describedby="${id}"` : ""}>
      <b>${esc(part.label)}</b>${hint(part)}
      <small>${waiting?"Needs you":summary}</small> ${part.coverage}${questions(part)}</button>
      ${open ? `<ul>${rows.map(r=>this.leaf(r)).join("")}</ul>` : lights}</section>`;
  }

  matches(fields) {
    return !this.query || fields.some(text=>text?.toLowerCase().includes(this.query));
  }

  area(area) {
    const hit = this.matches([area.label]);
    const shut = area.label && !this.query && this.closed.has(area.id);
    const body = area.parts.map(p=>this.branch(p,hit || this.matches([p.label,...p.gaps]),shut)).join("");
    if (!area.label || this.query && !body) return body;
    const rows = area.parts.flatMap(p=>p.rows);
    return `<button class="area" data-sk="area:${esc(area.id)}" aria-expanded="${!shut}">
      <b>${esc(area.label)}</b>${hint(area)}
      <small>${amount(area.parts.length,"part")} · ${storyCount(rows)}</small>
      </button>${body}`;
  }

  render() {
    const h = this.host;
    const old = new Set([...h.querySelectorAll("[data-sk]")].map(e=>e.dataset.sk));
    const active = document.activeElement;
    const caret = active.matches(".find") && [active.selectionStart,active.selectionEnd];
    this.query = this.find.trim().toLowerCase();
    const body = this.areas.map(a=>this.area(a)).join("");
    const dropped = this.dropped.map(c=>`<p>Dropped · <s>${esc(c.label)}</s></p>`).join("");
    const count = this.list.length ? amount(this.list.length,"feature") : "";
    h.innerHTML = !this.n ? `<div class="seed">${dial(this.list)}<p>${esc(this.title)}</p></div>` :
      `${this.tools()}${this.coverage}
      <div class="tree${this.links?" linked":""}${this.big?" big":""}">
      <svg aria-hidden="true"></svg><div class="core">${dial(this.list)}<b>${esc(this.title)}</b>
        <small>${amount(this.n,"part")}${count ? "<span> · </span><br>"+count : ""}</small></div>
      <div class="branches">${body || "<p>No match. Try another word.</p>"}</div></div>`;
    if ($(".beads",h))
      $(".branches",h).insertAdjacentHTML("afterbegin",'<p class="barKey">Each bar is one feature.</p>');
    h.insertAdjacentHTML("beforeend",dropped);
    if (!this.n) return;
    const find = $(".find",h), path = $(".path",h);
    find.oninput = ()=>{ this.find = find.value; this.render(); };
    if (path) path.onchange = ()=>{ this.role = path.value; this.render(); };
    if (caret) {
      find.focus({preventScroll:true});
      find.setSelectionRange(...caret);
    } else if (active.matches(".path")) path?.focus({preventScroll:true});
    else if (active.dataset.sk) {
      $(`[data-sk="${CSS.escape(active.dataset.sk)}"]`,h)?.focus({preventScroll:true});
    }
    this.lines(old);
    if (still.matches || this.query) return;
    let i = 0;
    for (const el of h.querySelectorAll(".limb,.leaf")) {
      if (!old.has(el.dataset.sk)) el.animate([{opacity:0,translate:"-20px 0"},{opacity:1,translate:"0 0"}],
        {duration:470,delay:Math.min(500,35*i++),easing,fill:"backwards"});
    }
  }

  lines(old) {
    const tree = $(".tree",this.host);
    if (!tree) return;
    this.width = this.host.clientWidth;
    this.host.style.setProperty("--tools",$(".skTools",this.host).offsetHeight+"px");
    const svg = $("svg",tree), rect = tree.getBoundingClientRect();
    const slim = getComputedStyle(tree).getPropertyValue("--slim")==="1";
    const at = el=>{
      const b = el.getBoundingClientRect(), top = b.top-rect.top;
      return {l:b.left-rect.left,r:b.right-rect.left,y:top+b.height/2,b:top+b.height};
    };
    const core = at($(".core .dial",tree));
    if (slim || this.big) core.b = at($(".core",tree)).b;
    const paths = [];
    const connect = (a,el)=>{
      const b = at(el), mid = (a.r+b.l)/2;
      const d = slim || this.big && a===core && b.y>a.b+8
        ? `M${slim?a.l+16:(a.l+a.r)/2} ${a.b}V${b.y-8}q0 8 8 8H${b.l}`
        : `M${a.r} ${a.y}C${mid} ${a.y} ${mid} ${b.y} ${b.l} ${b.y}`;
      const grow = old && !old.has(el.dataset.sk) && !still.matches && !el.matches(".ghost");
      paths.push(`<path pathLength="1" class="line ${el.className.split(" ").slice(1).join(" ")}
        ${grow?"grows":""}" d="${d}"/>`);
      return b;
    };
    for (const part of tree.querySelectorAll(".branch")) {
      const limb = connect(core,$(".limb",part));
      for (const leaf of part.querySelectorAll(".leaf")) connect(limb,leaf);
    }
    if (this.links) paths.push(...this.arrows(tree,at));
    svg.innerHTML = paths.join("");
  }

  arrows(tree,at) {
    const ends = new Map(), drawn = new Set(), paths = [];
    for (const area of this.areas) for (const part of area.parts) {
      const folded = $(`[data-sk="area:${CSS.escape(area.id)}"][aria-expanded=false]`,tree);
      for (const row of part.rows) {
        const key = CSS.escape(row.key);
        const el = folded || $(`[data-sk="leaf:${key}"]`,tree) ||
          $(`[data-sk="part:${CSS.escape(part.key)}"][aria-expanded=false]`,tree);
        if (el) for (const step of row.steps) ends.set(step.id,el);
      }
    }
    for (const link of this.feeds) {
      const x = ends.get(link.source), y = ends.get(link.target);
      if (!x || !y || x===y) continue;
      const p = at(x), q = at(y);
      const edge = Math.max(p.r,q.r), key = p.y+" "+q.y;
      if (drawn.has(key) || p.y===q.y) continue;
      drawn.add(key);
      const bend = 18+Math.min(34,Math.abs(p.y-q.y)/9);
      paths.push(`<path class="feed" d="M${p.r} ${p.y}H${edge}C${edge+bend} ${p.y}
        ${edge+bend} ${q.y} ${q.r+5} ${q.y}"/><path class="tip"
        d="M${q.r+8} ${q.y-4}L${q.r+2} ${q.y}L${q.r+8} ${q.y+4}"/>`);
    }
    return paths;
  }
}
