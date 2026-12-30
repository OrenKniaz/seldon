const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s).replace(/[&<>"]/g, c => (
  {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const still = matchMedia("(prefers-reduced-motion: reduce)");
const easing = "cubic-bezier(.22,1,.36,1)";
const tau = 2 * Math.PI;
const stories = groups => groups.flatMap(g => g.stories);
const count = (list, state) => list.filter(s => s.state === state).length;
const marks = {working:"✓",broken:"!",tried:"●"};
const mark = s => `<i aria-hidden="true" class="mk ${s.state}"
  data-dot="${esc(s.id)}">${marks[s.state] || ""}</i>`;
function tally(list) {
  const n = list.length, works = count(list,"working"), open = count(list,"tried");
  if (list.every(s => s.state==="planned")) return [n,"planned"];
  if (!works && open) return [`${open}<i>of</i>${n}`,"tried"];
  return [`${works}<i>of</i>${n}`,"work"];
}
function partState(list) {
  const n = list.length, has = state => count(list,state);
  if (has("broken")) return ["broken","Needs fixing"];
  if (has("building")) return ["building","Being built"];
  const open = has("tried"), works = has("working");
  if (open && works) {
    const checked = works===1 ? "1 works" : `${works} work`;
    return ["tried",`${checked} · ${open} ${open===1?"needs a check":"need checks"}`];
  }
  if (open) {
    const rest = ["built","planned"].filter(has).map(state=>`${has(state)} ${state}`);
    return ["tried",[`${open} tried`,...rest].join(" · ")];
  }
  if (works) return ["working",`${works} of ${n} work`];
  return has("built") ? ["built",`${has("built")} of ${n} built`] : ["planned",`${n} planned`];
}
// One clockwise slot per story, shared by the project list, map and proof.
function dial(list, large = false, seed = "") {
  const n = list.length, [number, label] = tally(list);
  const point = (angle,r) => [50+r*Math.sin(angle),50-r*Math.cos(angle)].map(x=>x.toFixed(2)).join(" ");
  const pitch = tau / (n || 1), gap = Math.min(.04, pitch * .08);
  const arcs = list.map((s,i) => {
    const a = pitch*i+gap, b = pitch*(i+1)-gap;
    return `<path data-arc="${esc(s.id)}" class="${s.state}"
      d="M${point(a,42.5)} A42.5 42.5 0 ${b-a>Math.PI?1:0} 1 ${point(b,42.5)}"/>`;
  }).join("");
  const score = n ? `<div>${number}</div><span>stories </span>${label}` : esc(seed);
  return `<div class="dial${large?" large":""}"><svg viewBox="0 0 100 100" aria-hidden="true">
    ${n ? `<g>${arcs}</g>` : '<circle cx="50" cy="50" r="42.5"/>'}</svg>
    ${large ? `<div class="score">${score}</div>` : '<i class="light"></i>'}</div>`;
}
// Use the selected offer's parts, but take evidence from this frame.
function ringView({view,list,groups},zoom) {
  const max = 6;
  const tree = view?.map.tree || [];
  if (tree.length>max || tree.some(a=>a.parts.length>max)) return null;
  const byId = new Map(list.map(s=>[s.id,s]));
  const areas = [];
  for (const area of tree) {
    const parts = [];
    for (const part of area.parts) {
      const rows = part.children.filter(c=>c.kind==="story" && byId.has(c.id))
        .map(c=>({...byId.get(c.id),waiting:!!c.gaps.length}));
      if (rows.length) parts.push({id:JSON.stringify(part.id),title:part.label,stories:rows,
        waiting:!!part.gaps.length || rows.some(s=>s.waiting)});
    }
    if (parts.length) areas.push({id:area.id,title:area.label,parts,stories:stories(parts),
      waiting:parts.some(p=>p.waiting)});
  }
  // During planning a new revision can precede its first saved offer.
  if (stories(areas).length!==list.length) return groups.length<=max ? groups : null;
  const parts = areas.flatMap(a=>a.parts);
  if (parts.length<=max) return parts;
  if (areas.some(a=>!a.title || !a.id)) return null;
  return areas.find(a=>a.id===zoom)?.parts || areas;
}

function ringState(group) {
  const [state,label] = partState(group.stories);
  return group.waiting && state!=="broken" ? ["question","Needs your answer"] : [state,label];
}

function ringBox(group) {
  const [state,label] = ringState(group);
  const action = group.parts ? `data-zoom="${esc(group.id)}"` : 'aria-haspopup="dialog"';
  const urgent = s=>s.waiting || s.state==="broken";
  const rows = group.parts || [...group.stories].sort((a,b)=>urgent(b)-urgent(a));
  const shown = !group.parts && rows.length>5 ? rows.slice(0,3) : rows;
  const names = shown.map(row=>{
    const waiting = row.waiting && row.state!=="broken";
    const state = group.parts ? ringState(row)[0] : waiting ? "question" : row.state;
    return `<span class="story ${state}">${mark({id:row.id,state})}${esc(row.title)}</span>`;
  }).join("");
  const more = rows.length>shown.length ? `<span class="more">+ ${rows.length-shown.length} more</span>` : "";
  return `<button class="node ${state}" data-group="${esc(group.id)}" ${action}
    data-slots="${group.stories.length}"><b>${esc(group.title)}</b>
    <span class="state">${label}</span><span class="names">${names}${more}</span></button>`;
}

// Stars and connections are painted once per layout. Only the light moves.
class Living {
  constructor(map) {
    this.map = map;
    this.canvas = document.createElement("canvas");
    this.canvas.className = "sky";
    this.canvas.setAttribute("aria-hidden","true");
    this.ctx = this.canvas.getContext("2d");
    this.visibility = new IntersectionObserver(([entry]) => {
      this.visible = entry.isIntersecting;
      if (!still.matches) this.run();
    });
    this.visibility.observe(map.host);
    this.run = this.run.bind(this);
    document.addEventListener("visibilitychange", this.run);
    still.addEventListener("change", this.run);
  }
  destroy() {
    cancelAnimationFrame(this.frame);
    this.visibility.disconnect();
    document.removeEventListener("visibilitychange", this.run);
    still.removeEventListener("change", this.run);
  }
  run() {
    cancelAnimationFrame(this.frame);
    const m = this.map;
    if (!m.dial || !m.host.isConnected || document.hidden) return;
    if (still.matches) {
      m.event = null;
      m.host.getAnimations({subtree:true}).forEach(a=>a.finish());
      this.draw(0,true);
      return;
    }
    if (!this.visible || document.querySelector(".sheet[open]")) return;
    const interval = 1000/30;
    let previous = -1;
    const tick = now => {
      const frame = Math.floor(now / interval);
      if (frame !== previous) {
        previous = frame;
        this.draw(now);
      }
      this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }
  glow(x,y,r,alpha) {
    const g = this.ctx, f = g.createRadialGradient(x,y,0,x,y,r);
    f.addColorStop(0,"#fff6dc"); f.addColorStop(.18,"#f5e8c8aa");
    f.addColorStop(.5,"#b39a6238"); f.addColorStop(1,"#b39a6200");
    g.globalAlpha = alpha; g.fillStyle = f; g.fillRect(x-r,y-r,2*r,2*r); g.globalAlpha = 1;
  }
  draw(now,calm=false) {
    const m = this.map, g = this.ctx, {x,y,r} = m;
    g.clearRect(0,0,x*2,m.height);
    const t = now/5200, off = 1-m.progress;
    // Each orbit flattens and turns independently, converging on one circle.
    for(let i=0;i<(off?3:1);i++) {
      const phase = i*tau/3, tilt = Math.cbrt(off)*(.99+.27*Math.sin(t+phase));
      g.beginPath();
      g.ellipse(x,y,r*.78,r*.78*Math.cos(tilt),phase+.4+.38*Math.sin(t*.72+phase),0,tau);
      g.strokeStyle = ["#f5e8c89c","#cdb47c91","#b39a6280"][i];
      g.lineWidth = off ? 1.25 : 1.8;
      g.stroke();
    }
    if (calm) return;
    if (m.event) {
      const p = (now-m.start)/2400;
      if (p<1) { m.arrival(Math.max(0,p)); return; }
      m.event = null;
    }
    const slot = (now/9000%1)*m.n;
    if (m.won[Math.floor(slot)]) {
      const a = m.rotation+slot*tau/m.n-Math.PI/2;
      this.glow(x+r*Math.cos(a),y+r*Math.sin(a),r*.24,.8*Math.sin(Math.PI*(slot%1))**.6);
    }
    const p = now/3400%1;
    if (p>.72) return;
    for (const b of m.nodes) if (b.line && b.classList.contains("building")) {
      const u = 1-(1-p/.72)**2, fade = Math.sin(Math.PI*p/.72);
      for (let i=0;i<7;i++) this.glow(...b.line(Math.max(0,u-i*.024)),13*(1-i/8),fade*(1-i/7));
    }
  }
}
class Radiant {
  constructor(host) {
    this.host = host;
    this.progress = 0; this.living = new Living(this);
    this.observer = new ResizeObserver(() => this.fit());
    this.observer.observe(host);
  }
  destroy() {
    this.observer.disconnect();
    this.living.destroy();
  }
  set({groups,complete}, seed, event) {
    const list = stories(groups);
    const nodes = this.host.id==="homeMap" ? [] : groups;
    this.groups = groups;
    this.host.innerHTML = `<canvas aria-hidden="true"></canvas>${dial(list,true,seed)}` +
      nodes.map(ringBox).join("");
    this.host.prepend(this.living.canvas);
    this.won = list.map(s => s.state==="working");
    const light = this.won.filter(Boolean).length + .75*count(list,"tried");
    this.progress = complete ? 1 : Math.min(.94, light / (list.length || 1));
    this.nodes = Array.from(this.host.querySelectorAll(".node"));
    this.dial = $(".dial",this.host);
    this.canvas = $("canvas:not(.sky)",this.host);
    this.ctx = this.canvas.getContext("2d");
    this.event = null;
    this.n = list.length;
    this.fit();
    if (!event || still.matches || document.hidden || (event==="finish" && this.progress!==1)) return;
    this.event = event;
    const finish = event==="finish";
    this.node = this.nodes.find(b => groups.some(g => g.id===b.dataset.group &&
      g.stories.some(s => s.id===event)));
    this.arc = list.findIndex(s=>s.id===event);
    if (!finish && this.arc<0) { this.event = null; return; }
    const target = finish ? this.dial : this.dial.querySelectorAll("path")[this.arc];
    if (finish) target.animate([{transform:"scale(1)"},{transform:"scale(1.065)",offset:.32},
      {transform:"scale(1)"}],{duration:2200,easing});
    else target.animate([{opacity:.15},{opacity:1,strokeWidth:6},{strokeWidth:3.4}],
      {duration:900,delay:920,easing,fill:"backwards"});
    this.start = performance.now();
  }
  // Lay out the groups clockwise. Measure wrapped labels before sizing the sky.
  place(w) {
    const pane = w < 800, n = this.nodes.length;
    const split = Math.ceil(n/2);
    const width = pane ? Math.min(224,w/2-12) : Math.min(324,w*.295);
    for (const b of this.nodes) b.style.width = width+"px";
    const size = pane ? Math.min(w*.49,230) : Math.min(w*.354,410);
    const height = row => Math.max(...row.map(b => b.offsetHeight));
    const bands = side => {
      const rows = [];
      if (pane && side.length%2) rows.push([side.splice(Math.floor(side.length/2),1)[0]]);
      while (side.length) rows.push(side.splice(0,pane ? 2 : 1));
      return rows;
    };
    const upper = this.nodes.slice(0,split), lower = this.nodes.slice(split).reverse();
    const rightEnd = 1 + Math.floor(n/2);
    const sides = pane ? [bands(upper),bands(lower)] : [
      bands(this.nodes.slice(0,1).concat(this.nodes.slice(rightEnd).reverse())),
      bands(this.nodes.slice(1,rightEnd))
    ];
    const length = rows => rows.reduce((sum,row)=>sum+height(row)+16,0);
    const [a,b] = sides.map(length);
    const room = pane ? a+b+size+18 : Math.max(a,b,n===5 ? 536 : 0);
    this.host.style.minHeight = n ? room+"px" : "";
    const h = this.host.clientHeight;
    sides.forEach((rows,side) => {
      if (!rows.length) return;
      const gap = pane ? 16 : Math.max(16,(h-length(rows))/rows.length+16);
      let y = pane ? 8 : gap/2;
      for (const row of rows) {
        row.forEach((node,col) => {
          node.style.left = w*(pane ? (col+.5)/row.length : side ? .842 : .158)+"px";
          const mid = y+height(row)/2;
          node.style.top = (pane && side ? h-mid : mid)+"px";
        });
        y += height(row)+gap;
      }
    });
    return {h, pane, size:n ? Math.min(size,h*.88) : Math.min(w,h)*.95,
            shift:pane ? (a-b)/2 : 0};
  }
  fit() {
    const w = this.host.clientWidth;
    if (!w) return;
    const {h,pane,size,shift} = this.place(w);
    const d = Math.min(devicePixelRatio,2);
    this.canvas.width = w*d; this.canvas.height = h*d;
    this.ctx.setTransform(d,0,0,d,0,0);
    const sky = this.living.canvas; sky.width = w*d; sky.height = h*d;
    this.living.ctx.setTransform(d,0,0,d,0,0);
    const n = this.nodes.length, x=w/2, y=h/2+shift;
    Object.assign(this,{x,y,r:size*.425,height:h});
    this.dial.style.top = (y-h/2)+"px";
    this.dial.style.setProperty("--shine",.09+this.progress*.12);
    this.dial.style.width = size+"px";
    const angle = n===2 ? (pane?0:-90)-144 : n===5 ? (pane?-122:-57) : -108;
    this.rotation = angle * Math.PI/180;
    $("svg g",this.dial)?.setAttribute("transform",`rotate(${angle} 50 50)`);
    let firstSlot=0;
    this.nodes.forEach((b,i) => {
      const slots = Number(b.dataset.slots);
      // Join the nearest actual story in this part, never the gap between parts.
      const bearing = Array.from({length:slots},(_,k)=>this.rotation+tau*(firstSlot+k+.5)/this.n-Math.PI/2);
      firstSlot+=slots;
      const target = Math.atan2(b.offsetTop-y,b.offsetLeft-x);
      b.sector = bearing.reduce((a,v)=>Math.cos(v-target)>Math.cos(a-target) ? v : a);
      if (!b.offsetWidth) { b.line = null; return; }
      const dx=this.r*Math.cos(b.sector), dy=this.r*Math.sin(b.sector);
      const vx=b.offsetLeft-x-dx, vy=b.offsetTop-y-dy;
      const edge = 1-Math.min(b.offsetWidth/2/Math.abs(vx),b.offsetHeight/2/Math.abs(vy));
      b.line = f => [x+dx+vx*f*edge,y+dy+vy*f*edge];
    });
    const g=this.ctx;
    const random = i => {const v=Math.sin(i*127.1)*43758.5453; return v-Math.floor(v)};
    for(let i=0;i<w*h/3000;i++) {
      const x=random(i*3)*w,y=random(i*3+1)*h,z=random(i*3+2);
      g.globalAlpha = (.2+z*.6)*Math.min(1,x/50,(w-x)/50,y/40,(h-y)/40);
      g.fillStyle = i%3?"#c9cad6":"#f5e8c8";
      g.beginPath(); g.arc(x,y,.35+z*.65,0,tau); g.fill();
    }
    g.globalAlpha=1;
    for (const b of this.nodes) {
      if (!b.line) continue;
      g.beginPath(); g.moveTo(...b.line(0)); g.lineTo(...b.line(1));
      g.strokeStyle = b.matches(".working,.building,.tried")?"#b39a62bf":"#50505c"; g.stroke();
    }
    this.living.run();
  }
  arrival(p) {
    const {x,y,r} = this, g = this.living.ctx;
    const finish = this.event==="finish";
    if (this.node?.line) {
      const {sector:a,line} = this.node;
      if (p<.52) {
        const angle = this.rotation + (this.arc+.5)*tau/this.n - Math.PI/2;
        const turn = Math.atan2(Math.sin(angle-a),Math.cos(angle-a));
        for(let i=0;i<20;i++) {
          const f = Math.max(0,p-i*.004);
          const u = 1-Math.min(1,f*4);
          const t = a + turn*Math.min(1,Math.max(0,(f-.25)*5.5));
          const at = f<.25 ? line(u) : [x+r*Math.cos(t),y+r*Math.sin(t)];
          this.living.glow(...at,26*(1-i/21),(1-i/20)*Math.min(1,(.52-p)*10));
        }
      }
    }

    const arrival = finish ? 0 : .43;
    const age = Math.max(0,(p-arrival)/(1-arrival));
    if (!age) return;
    const t = 1-(1-age)**3;
    const a = this.rotation + (this.arc+.5)*tau/this.n - Math.PI/2;
    const cx = finish ? x : x+r*Math.cos(a);
    const cy = finish ? y : y+r*Math.sin(a);
    const radius = finish ? r+t*(Math.hypot(x,y)-r) : 12+t*125;
    g.beginPath(); g.arc(cx,cy,radius,0,tau);
    g.strokeStyle=`rgba(245,232,200,${.85*(1-age)**2})`; g.stroke();
    if (finish) {
      for(let i=0;i<72;i++) {
        const angle = i*tau/72, d = r+(radius-r)*(.66+.34*Math.sin(i*27)**2);
        this.living.glow(cx+d*Math.sin(angle),cy+d*Math.cos(angle),i%6?5:13,(1-age)**2);
      }
    }
    this.living.glow(cx,cy,finish?Math.min(x,y,r*2.4):radius,.42*(1-age)**3);
  }
}
