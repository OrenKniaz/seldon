// After a walk: turn the recorded visits into a few strips, one per moment, named by visit.
// node strips.cjs RECORDED_FOLDER OUTPUT_FOLDER writes the pictures and strips.json.
const fs = require('node:fs');
const path = require('node:path');
const browser = require('./browser.cjs');
const {choose, change, BIG} = require('./moments.cjs');

const CELLS = 32, PART = 60;

function visit(folder) {
  const frames = fs.readdirSync(folder).filter(name => /^\d+\.jpg$/.test(name))
    .map(name => ({at: Number(path.parse(name).name), file: path.join(folder, name)})).sort((a, b) => a.at - b.at);
  const log = path.join(folder, 'uses.jsonl');
  const uses = fs.existsSync(log) ? fs.readFileSync(log, 'utf8').trim().split('\n').map(line => JSON.parse(line)) : [];
  return {frames, uses};
}

const data = frame => fs.readFileSync(frame.file).toString('base64');

// A small grey picture per frame is enough to see how much changed.
async function outline(page, frames) {
  for (let from = 0; from < frames.length; from += PART) {
    const part = frames.slice(from, from + PART);
    const greys = await page.evaluate(([images, cells]) => Promise.all(images.map(async image => {
      const bitmap = await createImageBitmap(await (await fetch(`data:image/jpeg;base64,${image}`)).blob());
      const canvas = new OffscreenCanvas(cells, cells).getContext('2d');
      canvas.drawImage(bitmap, 0, 0, cells, cells);
      const {data: rgba} = canvas.getImageData(0, 0, cells, cells);
      return Array.from({length: cells * cells}, (_, i) => Math.round((rgba[4 * i] + rgba[4 * i + 1] + rgba[4 * i + 2]) / 3));
    })), [part.map(data), CELLS]);
    part.forEach((frame, index) => { frame.grey = greys[index]; });
  }
}

async function draw(page, moment) {
  const shown = moment.frames.map(frame => ({image: data(frame), label: `${((frame.at - moment.from) / 1000).toFixed(1)} s`}));
  return Buffer.from(await page.evaluate(async frames => {
    const wide = 640, high = 360, gap = 4;
    const canvas = new OffscreenCanvas(3 * (wide + gap), Math.ceil(frames.length / 3) * (high + gap));
    const pen = canvas.getContext('2d');
    pen.fillRect(0, 0, canvas.width, canvas.height);
    pen.font = '24px Arial';
    for (const [index, {image, label}] of frames.entries()) {
      const bitmap = await createImageBitmap(await (await fetch(`data:image/jpeg;base64,${image}`)).blob());
      const scale = Math.min(wide / bitmap.width, high / bitmap.height);
      const x = index % 3 * (wide + gap), y = Math.floor(index / 3) * (high + gap);
      pen.drawImage(bitmap, x, y, bitmap.width * scale, bitmap.height * scale);
      pen.fillStyle = 'black'; pen.fillRect(x, y, 92, 34);
      pen.fillStyle = 'white'; pen.fillText(label, x + 8, y + 25);
    }
    const bytes = new Uint8Array(await (await canvas.convertToBlob({type: 'image/jpeg', quality: 0.86})).arrayBuffer());
    let text = '';
    for (const byte of bytes) text += String.fromCharCode(byte);
    return btoa(text);
  }, shown), 'base64');
}

// Testers open the same page again and again. The same moment is shown once.
function repeated(moment, kept) {
  const same = (a, b) => change(a.grey, b.grey) < BIG / 2;
  return moment.why !== 'freeze' && kept.some(({frames}) => same(frames[0], moment.frames[0]) && same(frames.at(-1), moment.frames.at(-1)));
}

async function strips(from, to) {
  fs.mkdirSync(to, {recursive: true});
  const shown = [], used = new Set(), index = [];
  delete process.env.SELDON_LOOK_DIR;
  await browser('about:blank', async ({page}) => {
    for (const name of fs.readdirSync(from).sort()) {
      const {frames, uses} = visit(path.join(from, name));
      if (frames.length < 2) continue;
      await outline(page, frames);
      const fresh = choose(frames, uses, used).filter(moment => !repeated(moment, shown));
      for (const use of uses) used.add(use.control);
      for (const [number, moment] of fresh.entries()) {
        const file = `${name}-${number}.jpg`;
        fs.writeFileSync(path.join(to, file), await draw(page, moment));
        index.push({visit: name, file, why: moment.why, stall: moment.stall});
      }
      shown.push(...fresh);
    }
  }, {deadline: 120000});
  fs.writeFileSync(path.join(to, 'strips.json'), JSON.stringify(index));
}

strips(process.argv[2], process.argv[3]).catch(error => { console.error(error); process.exitCode = 1; });
