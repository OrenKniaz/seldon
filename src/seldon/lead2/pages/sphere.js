// C20. Each part has a band of latitude. Keep the projected points for picking the same strokes.
function bands(area,side,width) {
  const total = area.stories.length;
  const rows = Math.min(14,Math.ceil(Math.sqrt(total*2.6)));
  const sizes = area.parts.map(p=>
    Math.min(p.stories.length,Math.max(1,Math.round(rows*p.stories.length/total))));
  const height = sizes.reduce((a,b)=>a+b)+.7*(sizes.length-1);
  let top = 0;
  const lines = [];
  area.parts.forEach((part,k)=>{
    const n = part.stories.length;
    let first = 0;
    for (let row=1;row<=sizes[k];row++) {
      const last = Math.round(n*row/sizes[k]);
      const lat = 1.12-2.24*(top++ + .5)/height;
      const pitch = .86*width/(last-first);
      for (let j=first;j<last;j++) {
        const angle = (side-.43)*width+(j-first+.07)*pitch;
        const points = Array.from({length:9},(_,i)=>angle+.86*pitch*i/8);
        lines.push({side,part,item:part.stories[j],points,y:Math.sin(lat),radius:Math.cos(lat)});
      }
      first = last;
    }
    top += .7;
  });
  return lines;
}

class Sphere {
  constructor(host) {
    this.host = host;
    this.turn = 0;
    this.tilt = -.3;
    this.run = this.run.bind(this);
    this.visibility = new IntersectionObserver(([entry])=>{
      this.visible = entry.isIntersecting;
      this.run();
    });
    this.visibility.observe(host);
    this.resize = new ResizeObserver(()=>this.fit());
    this.resize.observe(host);
    document.addEventListener("visibilitychange",this.run);
    still.addEventListener("change",this.run);
    host.onclick = e=>{
      const b = e.target.closest("[data-side]");
      if (b) this.face(this.target+Number(b.dataset.side));
    };
  }

  destroy() {
    cancelAnimationFrame(this.frame);
    this.visibility.disconnect();
    this.resize.disconnect();
    document.removeEventListener("visibilitychange",this.run);
    still.removeEventListener("change",this.run);
    this.host.onclick = null;
  }

  set(areas,title,event) {
    const focus = document.activeElement;
    const old = this.areas?.[this.side]?.id;
    this.areas = areas;
    this.groups = areas.flatMap(a=>a.parts);
    this.width = tau/areas.length;
    this.lines = areas.flatMap((area,i)=>bands(area,i,this.width));
    this.hot = this.part = this.goal = null;
    this.host.innerHTML = `<div class="globe">
      <canvas tabindex="0" role="img" aria-label="${esc(title)}, ${amount(areas.length,"side")}.
        Turn with arrow keys. Enter for parts."></canvas>
      <p class="tip" hidden></p><p>Drag to turn. Each line is one feature.</p></div>
      <div class="face"><div class="turns" ${areas.length===1?"hidden":""}>
        <button data-side="-1" aria-label="Previous side">‹</button><span></span>
        <button data-side="1" aria-label="Next side">›</button></div>
        <div class="panel" aria-live="polite"></div></div>`;
    this.canvas = $("canvas",this.host);
    this.ctx = this.canvas.getContext("2d");
    this.tip = $(".tip",this.host);
    this.grab();
    this.side = null;
    const previous = areas.findIndex(a=>a.id===old);
    this.target = Math.max(0,previous);
    if (previous<0) this.turn = 0;
    this.r = 0;
    this.change = this.lines.find(l=>l.item.id===event);
    this.flash = this.change || event==="finish" ? performance.now()+2200 : 0;
    if (this.change) {
      this.tilt = -Math.asin(this.change.y)*.6;
      this.face(this.change.side);
    }
    this.fit();
    if (focus.matches("canvas")) this.canvas.focus({preventScroll:true});
    if (focus.dataset.side) $(`[data-side="${focus.dataset.side}"]`,this.host).focus({preventScroll:true});
  }

  fit() {
    const {clientWidth:w,clientHeight:h} = this.canvas;
    if (!w || !h) return;
    const d = Math.min(devicePixelRatio,2);
    this.canvas.width = w*d;
    this.canvas.height = h*d;
    this.r = Math.min(w*.42,h*.44);
    this.ctx.setTransform(d,0,0,d,w*d/2,h*d/2);
    this.run();
  }

  face(index) {
    this.target = (index+this.areas.length)%this.areas.length;
    const angle = -this.target*this.width;
    this.goal = angle+tau*Math.round((this.turn-angle)/tau);
    this.clearTip();
    this.run();
  }

  describe(side) {
    if (side===this.side) return;
    this.side = side;
    const area = this.areas[side];
    $(".turns span",this.host).textContent = `Side ${side+1} of ${this.areas.length}`;
    const panel = $(".panel",this.host);
    panel.innerHTML = `<h3>${esc(area.title)}</h3>
      <p>${amount(area.parts.length,"part")} · ${amount(area.stories.length,"feature")}</p>`+
      area.parts.map(p=>`<button class="onSide" data-group="${esc(p.id)}" aria-haspopup="dialog">
        <b>${esc(p.title)}</b><small>${partSummary(p)}</small>
        ${this.change?.part===p ?
          `<span>${esc(this.change.item.title)} · ${words[this.change.item.state]}</span>` : ""}
        </button>`).join("");
    this.part = null;
    for (const b of panel.querySelectorAll("button")) {
      b.onpointerenter = b.onfocus = ()=>{ this.part = b.dataset.group; this.run(); };
      b.onpointerleave = b.onblur = ()=>{ this.part = null; this.run(); };
    }
  }

  clearTip() {
    this.tip.hidden = true;
    this.hot = null;
  }

  point(e) {
    const b = this.canvas.getBoundingClientRect(), x = e.clientX-b.left, y = e.clientY-b.top;
    let distance = e.pointerType==="touch" ? 22 : 11;
    this.clearTip();
    if (!this.lines[0].screen) return;
    for (const line of this.lines) {
      let prior;
      for (const [px,py,z] of line.screen) {
        if (prior && z>0) {
          const [a,c] = prior, dx = px-a, dy = py-c;
          const t = Math.max(0,Math.min(1,((x-a)*dx+(y-c)*dy)/(dx*dx+dy*dy)));
          const d = Math.hypot(x-a-t*dx,y-c-t*dy);
          if (d<distance) { distance = d; this.hot = line; }
        }
        prior = [px,py];
      }
    }
    if (this.hot) {
      const {item,part} = this.hot;
      this.tip.hidden = false;
      this.tip.innerHTML = `<b>${esc(item.title)}</b>
        <small>${esc(part.title)} · ${words[item.state]}</small>`;
      this.tip.style.left = Math.max(125,Math.min(b.width-125,x))+"px";
      this.tip.style.top = (y<120 ? y+24 : y-this.tip.offsetHeight-12)+"px";
    }
    this.run();
  }

  grab() {
    const c = this.canvas;
    let start, moved;
    const tilt = angle=>this.tilt = Math.max(-1,Math.min(1,angle));
    c.onkeydown = e=>{
      if (e.key==="Enter") $(".onSide",this.host).focus();
      else if (["ArrowLeft","ArrowRight"].includes(e.key))
        this.face(this.target+(e.key==="ArrowLeft"?-1:1));
      else if (["ArrowUp","ArrowDown"].includes(e.key)) {
        tilt(this.tilt+(e.key==="ArrowUp" ? .2 : -.2));
        this.run();
      } else return;
      e.preventDefault();
    };
    c.onpointerdown = e=>{
      c.setPointerCapture(e.pointerId);
      this.goal = null;
      moved = false;
      start = {x:e.clientX,y:e.clientY,turn:this.turn,tilt:this.tilt};
      this.clearTip();
    };
    c.onpointermove = e=>{
      if (!start) return this.point(e);
      const dx = e.clientX-start.x, dy = e.clientY-start.y;
      if (Math.hypot(dx,dy)>5) moved = true;
      this.turn = start.turn+dx/this.r;
      tilt(start.tilt-dy/this.r);
      this.run();
    };
    c.onpointerup = c.onpointercancel = ()=>{ start = null; };
    // Opening on pointerup lets a touch's following click land inside the new dialog.
    c.onclick = e=>{
      if (moved) return;
      this.point(e);
      if (this.hot) pick(this.hot.part.id,this.hot.item.id);
    };
    c.onpointerleave = ()=>{ this.clearTip(); this.run(); };
  }

  run() {
    cancelAnimationFrame(this.frame);
    if (!this.r || this.visible===false || document.hidden || sheet.open) return;
    if (still.matches && this.goal!=null) this.turn = this.goal;
    const tick = now=>{
      if (this.goal!=null) {
        this.turn += (this.goal-this.turn)*.18;
        if (Math.abs(this.goal-this.turn)<.002) {
          this.turn = this.goal;
          this.goal = null;
        }
      }
      const n = this.areas.length, side = (Math.round(-this.turn/this.width)%n+n)%n;
      if (this.goal==null) this.target = side;
      this.describe(side);
      const flash = !still.matches && now<this.flash;
      this.paint(flash);
      if (flash || this.goal!=null) this.frame = requestAnimationFrame(tick);
    };
    tick(performance.now());
  }

  paint(flash) {
    const g = this.ctx, r = this.r, w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    const s = Math.sin(this.tilt), k = Math.cos(this.tilt);
    g.clearRect(-w/2,-h/2,w,h);
    g.lineCap = "round";
    const ink = {working:"#fff4da",tried:"#c9ab6b",built:"#bc9155",building:"#f9d592",broken:"#e499a9"};
    for (const l of this.lines) {
      l.screen = l.points.map(a=>{
        const x = l.radius*Math.sin(a+this.turn), z = l.radius*Math.cos(a+this.turn);
        return [w/2+r*x,h/2-r*(l.y*k+z*s),z*k-l.y*s];
      });
      l.depth = l.screen[4][2];
    }
    this.lines.sort((a,b)=>a.depth-b.depth);
    for (const l of this.lines) {
      const z = l.depth, front = z>0, facing = l.side===this.side;
      const hot = front && (this.hot===l || this.part===l.part.id ||
        flash && (!this.change || this.change===l));
      g.beginPath();
      for (const [x,y] of l.screen) g.lineTo(x-w/2,y-h/2);
      g.strokeStyle = hot ? "#fff6dc" : ink[l.item.state] ||
        (l.item.waiting ? "#f5e8c8" : facing && front ? "#cdb47c" : "#9293a6");
      g.globalAlpha = hot ? 1 : !front ? .12 : facing ? .45+.55*z : .22+.4*z;
      g.lineWidth = (front ? 2.2+3.2*z : 1.3)*r/190+(hot ? 2 : 0);
      g.shadowColor = "#f5e8c8";
      g.shadowBlur = hot ? 10 : 0;
      g.stroke();
    }
  }
}
