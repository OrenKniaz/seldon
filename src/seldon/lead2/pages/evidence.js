// Each frame owns its catalog and delivery progress. Only the live frame can use current evidence.
const words = {working:"works",tried:"needs a check",building:"being built",
  built:"built",planned:"planned",broken:"does not work"};
const paragraphs = items => items.filter(Boolean).map(text=>`<p>${esc(text)}</p>`).join("");
const section = (label,body) => body ? `<h3>${esc(label)}</h3>${body}` : "";
const fold = (id,label,body) => body ?
  `<details id="${id}"><summary>${esc(label)}</summary><div class="in">${body}</div></details>` : "";
const matches = (row,proof) => row?.candidate===proof.candidate && row.revision===proof.revision;
const passed = check => check?.status==="passed" && check.receipt;

function project(data,index=data.frames.length-1) {
  const frame = data.frames[index], live = index===data.frames.length-1;
  const view = data.views[frame.view], trace = data.trace[frame.revision] || [];
  const proof = live && data.proof?.current && data.proof.revision===frame.revision ? data.proof : null;
  const notes = proof && matches(data.releaseNotes,proof) ? data.releaseNotes : null;
  const waiting = live && data.waiting;
  const ask = waiting && (proof?.choice?.question || data.waiting.title);
  const groups = new Map((view?.map.surfaces || []).map(s=>[s.id,{id:s.id,title:s.label,stories:[]}]));
  const unplaced = {id:"",title:"Not yet placed",stories:[]};
  const byStory = new Map();
  for (const row of trace) for (const story of row.stories) {
    if (!byStory.has(story.id)) byStory.set(story.id,[]);
    byStory.get(story.id).push(row);
  }
  for (const story of data.stories[frame.revision] || []) {
    const rows = byStory.get(story.id) || [];
    const delivery = rows.map(row=>frame.deliveryTrace?.[row.promise]);
    const status = frame.storyStates?.[story.id];
    const observed = proof?.stories[story.id];
    let state = "planned";
    if (delivery.includes("building")) state = "building";
    else if (delivery.length && delivery.every(item=>item==="built")) state = "built";
    if ((!live && status==="failed") || observed?.status==="failed") state = "broken";
    else if (status==="partly evidenced" || status==="passed") {
      if (!live || observed?.walked) state = "tried";
      if (status==="passed" && observed?.status==="passed" && observed.promises.length &&
          observed.promises.every(id=>passed(proof.checks[id]))) state = "working";
    }
    const group = groups.get(story.surface) || unplaced;
    group.stories.push({...story,title:story.label,state,rows});
  }
  const placed = [...groups.values(),unplaced].filter(g=>g.stories.length);
  const list = stories(placed);
  const complete = Boolean(notes?.recommendAccept && list.length && list.every(s=>s.state==="working") &&
    !proof.gaps.length && !notes.gaps.length && Object.keys(notes.requiredPromises || {}).length &&
    Object.keys(notes.requiredPromises).every(id=>passed(proof.checks[id])) &&
    !Object.keys(notes.ownerFieldChecks).length && !Object.keys(notes.deliveryExclusions).length);
  return {groups:placed,list,frame,live,view,proof,notes,ask,complete};
}

function headline({list,complete,proof}) {
  const n = list.length, bad = count(list,"broken"), open = count(list,"tried");
  if (!n) return "No features yet";
  if (bad) return bad===1 ? "One feature does not work yet" : `${bad} features do not work yet`;
  if (complete) return n===1 ? "One feature works" : `All ${n} features work`;
  if (open) return open===1 ? "One feature still needs checks" : `${open} features still need checks`;
  if (proof) return "Checks still open";
  return partState(list)[1];
}

function tryPage(m) {
  const {proof,notes,list} = m, guide = notes?.tryIt;
  const ring = dial(list,true,"Your idea");
  if (!proof) return `<section class="try">${ring}<div><h2>Still taking shape</h2>
    <p>${data.proof ? "The last checks belong to an earlier build." : "No current guide yet."}</p>
    <a class="btn" data-page="map" href="./">See the map →</a></div></section>`;
  const steps = proof.card?.steps.length ? proof.card.steps : guide?.steps.map(s=>s.action) || [];
  const advice = (label,text) => text ? `<div><small>${label}</small>${paragraphs([text])}</div>` : "";
  const fields = rows => Object.values(rows || {}).map(item=>paragraphs(
    typeof item==="string" ? [item] : [item.label,item.observable,item.procedure])).join("");
  const build = encodeURIComponent(proof.candidate);
  const preview = proof.launch && location.hostname==="127.0.0.1";
  const open = preview ? `<form method="post" action="walk-preview/${build}">
    <button class="btn">Open ${esc(data.idea.label)} →</button><p>Uses temporary data.</p></form>` : "";
  return `<section class="try" id="walkHero">${ring}<div>
    <small>${esc(proof.approval || "Try it")}</small>
    <h2>${headline(m)}</h2>${paragraphs([guide?.obstacle || proof.card?.lead[0]])}
    ${open}
    <a class="${preview?"link":"btn"}" href="walk-build/${build}">Download a clean copy ↓</a>
    <div class="advice">${advice("Try this first",steps[0])}
      ${advice("Only you can judge",guide?.owner)}</div>
    </div></section><div class="folds">
    ${fold("steps","Next steps",paragraphs(steps.slice(1)))}
    ${fold("guide","Full guide",proof.guide)}
    ${fold("release","What changed and what remains",paragraphs([guide?.change,guide?.untested])+
      section("For you to check",fields(notes?.ownerFieldChecks))+
      section("Left out",fields(notes?.deliveryExclusions))+evidenceLinks(proof))}
    </div>`;
}

function evidenceLinks(proof) {
  const link = (url,name) => url ? `<p><a href="${esc(url)}">${name} ↗</a></p>` : "";
  return link(proof.evidenceIndex,"Wave evidence")+link(proof.digest,"Walk digest");
}

function receipt(row) {
  if (!row.receipt) return "";
  const id = esc(row.receipt);
  return row.file ? ` <a href="walk-check/${encodeURIComponent(row.receipt)}/">Saved check ${id}</a>` :
    ` <code>${id}</code>`;
}

function shot(row) {
  return row.artifact ? ` <a href="walk-shot/${encodeURIComponent(row.artifact)}">Screenshot ↗</a>` : "";
}

function repairHistory(repair) {
  if (!repair) return "";
  const link = receiptId=>receipt({receipt:receiptId,file:true});
  const attempts = new Set([...repair.attempts,repair.check]);
  return `<details class="repair"><summary>Repair history</summary>
    <p>Failed on ${esc(repair.candidate.slice(0,8))} · ${esc(repair.reason)}
      ${[...attempts].map(link).join(" · ")}</p>
    <p>Verified on ${esc(repair.verifiedCandidate.slice(0,8))} ${link(repair.verified)}</p></details>`;
}

function result(check,story) {
  if (!check) return "<p>No recorded result</p>";
  const steps = Object.values(check.scenarios).filter(step=>!story || step.story===story);
  const modules = check.modules.map(m=>m.url ? `<a href="${esc(m.url)}">${esc(m.path)}</a>` : esc(m.path));
  return `<p><b>${esc(check.status)}</b> · ${esc(check.reason)}${receipt(check)}</p>
    ${steps.map(s=>
      `<p>${esc(s.label)} · ${esc(s.status)}${receipt(s)}</p>${paragraphs([s.reason])}`).join("")}
    ${repairHistory(check.repair)}
    ${check.frames.filter(f=>!story || f.stories.includes(story)).map(shot).join(" ")}
    ${section("Code",modules.join(" · "))}${section("Tests",paragraphs(check.tests))}`;
}

function storyEvidence(s,proof) {
  const story = proof?.stories[s.id];
  const checks = (story?.promises || []).map(id=>{
    const check = proof.checks[id];
    const title = s.rows.find(row=>row.promise===id)?.feature.label || check?.label || id;
    return `<details data-promise="${esc(id)}"><summary>${esc(title)}</summary>
      ${check?.label!==title ? paragraphs([check?.label]) : ""}${result(check,s.id)}</details>`;
  }).join("");
  const rows = proof?.rows.filter(row=>matches(row,proof) &&
    (row.story===s.id || row.stories?.includes(s.id))) || [];
  const observed = rows.map(row=>`<p>${esc(row.reason)}${shot(row)}</p>`).join("");
  return `<div class="ev"><div><small>The feature</small>${paragraphs([s.text])}
    ${section("Checks",checks)}
    ${observed ? `<details><summary>Observed on this build</summary>${observed}</details>` : ""}
    </div></div>`;
}

function records({proof,notes}) {
  if (!proof) return "";
  const history = Object.values(proof.defects).flat().map(row=>
    `<p>${esc(row.candidate.slice(0,8))} · ${esc(row.reason)}${shot(row)}</p>`).join("");
  const items = notes?.items.map(row=>`<p>${esc(row.label || row.section)}
    ${esc(row.candidate?.slice(0,8) || "")}
    ${esc(row.text)}${shot(row)}</p>`).join("") || "";
  const checks = Object.entries(proof.checks).map(([id,row])=>
    `<details data-check="${esc(id)}"><summary>${esc(row.status)} · ${esc(row.label)}</summary>
      ${result(row)}</details>`).join("");
  return `<div class="folds">
    ${fold("gaps","Missing code or test links",paragraphs(proof.gaps))}
    ${fold("checks","Required checks",checks)}
    ${fold("findings","Observations and limits",items)}
    ${fold("history","Defect history",history)}
    ${fold("build","Build and evidence",paragraphs([proof.candidate,proof.approval])+evidenceLinks(proof))}
    </div>`;
}

function proofPage(m) {
  const {proof,list} = m;
  const order = ["broken","building","tried","built","planned","working"];
  const sorted = [...list].sort((a,b)=>order.indexOf(a.state)-order.indexOf(b.state));
  const line = proof?.card?.lead[1] ||
    (data.proof && !proof ? "Earlier evidence is not current." : "");
  return `<section class="proof"><div class="result">${dial(list,true,"Your idea")}
    <div><h2>${headline(m)}</h2>${paragraphs([line])}</div></div>
    <div><div class="rows">${sorted.map(s=>`<details class="${s.state}" data-story="${esc(s.id)}">
      <summary>${mark(s)}<span>${esc(s.title)}</span><em>${words[s.state]}</em></summary>
      ${storyEvidence(s,proof)}</details>`).join("")}</div>${records(m)}</div></section>`;
}

function wireProof(story) {
  const nodes = document.querySelectorAll("[data-arc],[data-story]");
  const highlight = id => nodes.forEach(el=>el.classList.toggle("hot",
    (el.dataset.story || el.dataset.arc)===id));
  const focus = id => {
    const row = $(`[data-story="${CSS.escape(id)}"]`);
    if (!row) return;
    row.open = true;
    $("summary",row).focus({preventScroll:true});
    $("summary",row).scrollIntoView({block:"nearest"});
  };
  for (const el of nodes) {
    const id = el.dataset.story || el.dataset.arc;
    el.onpointerenter = ()=>highlight(id);
    el.addEventListener("focusin",el.onpointerenter);
    el.onpointerleave = ()=>highlight($("[data-story]:focus-within")?.dataset.story);
    el.addEventListener("focusout",e=>highlight(e.relatedTarget?.closest("[data-story]")?.dataset.story));
    if (el.dataset.arc) el.onclick = ()=>focus(id);
  }
  if (story) focus(story);
}
