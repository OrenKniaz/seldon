// Keep what a person would have seen during a check, small and cheap, so somebody who knows no rules
// can look at it later. Everything goes to disk at once: a tester may end its browser at any moment.
// Records pictures and which control was used, never readable text that was typed.
const fs = require('node:fs');
const path = require('node:path');
const {randomUUID} = require('node:crypto');

const WIDTH = 640, HEIGHT = 400, MOST = 900;
const CALM = 250, CLOSE = 70, NEAR = 1500;

// Runs in the page. Each control gets a mark made from its place and name, never readable text or values.
function notice() {
  const report = use => window.__seldonUsed?.({at: Date.now(), ...use}).catch(() => {});
  const mark = text => {
    let hash = 0;
    for (const letter of text) hash = (hash * 31 + letter.charCodeAt(0)) | 0;
    return hash.toString(36);
  };
  const field = 'input,textarea,select,[contenteditable]';
  const name = target => {
    const element = target?.closest?.(`button,a,canvas,[role],${field}`);
    if (!element) return 'page';
    const own = element.id || element.getAttribute('name') || element.getAttribute('aria-label') || '';
    const place = element.matches(field) ? [...document.querySelectorAll(field)].indexOf(element) : element.textContent;
    return `${element.tagName} ${mark(`${own}|${place}`)}`;
  };
  addEventListener('pointerdown', event => report({control: `press ${name(event.target)} ${event.button}`}), true);
  addEventListener('submit', event => report({control: `submit ${name(event.target)}`}), true);
  addEventListener('keydown', event => {
    if (event.repeat) return;
    const typing = event.key.length === 1 && event.target?.matches?.(field);
    report(typing ? {control: `type ${name(event.target)}`, typing} : {control: `key ${event.code}`});
  }, true);
  // Pictures cannot tell a frozen page from a quiet one. A late timer can.
  let last = Date.now();
  setInterval(() => {
    const now = Date.now();
    if (now - last > 1000) report({stall: now - last});
    last = now;
  }, 100);
}

async function prepare(context) {
  await context.exposeBinding('__seldonUsed', ({page}, used) => page.__seldonWatch?.use(used));
  await context.addInitScript(notice);
}

async function start(page, folder) {
  const visit = path.join(folder, `${Date.now()}-${randomUUID().slice(0, 8)}`);
  fs.mkdirSync(visit, {recursive: true});
  let frames = [], lastUse = 0;
  page.__seldonWatch = {use({at, control = '', typing = false, stall = 0}) {
    lastUse = Number(at);
    const line = {at: lastUse, control: String(control), typing: !!typing, stall: Number(stall)};
    fs.appendFileSync(path.join(visit, 'uses.jsonl'), JSON.stringify(line) + '\n');
  }};
  const file = at => path.join(visit, `${Math.round(at)}.jpg`);
  const session = await page.context().newCDPSession(page);
  session.on('Page.screencastFrame', ({data, metadata, sessionId}) => {
    session.send('Page.screencastFrameAck', {sessionId}).catch(() => {});
    const at = metadata.timestamp * 1000;
    if (at - (frames.at(-1) ?? 0) < (at - lastUse < NEAR ? CLOSE : CALM)) return;
    fs.writeFile(file(at), Buffer.from(data, 'base64'), () => {});
    frames.push(at);
    if (frames.length <= MOST) return;
    // A very long visit keeps every second picture.
    for (const old of frames.filter((_, index) => index % 2)) fs.unlink(file(old), () => {});
    frames = frames.filter((_, index) => index % 2 === 0);
  });
  await session.send('Page.startScreencast', {format: 'jpeg', quality: 60, maxWidth: WIDTH, maxHeight: HEIGHT});
}

module.exports = {prepare, start};
