// Which moments of a recorded visit are worth showing. Each becomes one strip of timed frames: the
// untouched start, a freeze, a second try, a sudden change, the longest wait, or the first use of a
// control. Plain rules, no meaning.
const FRAMES = 12, MOST = 8, OPENING = 4000, BIG = 6;
const USE = [-400, 3200], CUT = [-1500, 1700], WAIT = 3000;

function change(a, b) {
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += Math.abs(a[i] - b[i]);
  return sum / a.length;
}

function strip(frames, from, to) {
  const picked = new Set();
  for (let i = 0; i < FRAMES; i++) {
    const time = from + (to - from) * i / (FRAMES - 1);
    picked.add(frames.findLast(frame => frame.at <= time) ?? frames[0]);
  }
  return [...picked];
}

function longestWait(frames, uses) {
  const marks = [frames[0].at, ...uses.map(use => use.at), frames.at(-1).at];
  const waits = marks.slice(1).map((to, index) => ({from: marks[index], to})).filter(({from, to}) => to - from >= WAIT);
  return waits.sort((a, b) => (b.to - b.from) - (a.to - a.from))[0];
}

// Every control once, newest first because the late ones are the rare ones, and the first time
// somebody corrects what they typed and presses the same control again.
function firstAndSecondTries(uses, known) {
  const first = new Map(), again = new Map();
  let typed = -Infinity;
  for (const {at, control, typing} of uses) {
    if (typing) typed = at;
    if (!first.has(control)) first.set(control, at);
    else if (!typing && !control.startsWith('key') && !again.has(control) && typed > first.get(control)) again.set(control, at);
  }
  return {first: [...first].filter(([control]) => !known.has(control)).map(([, at]) => at).reverse(), again: [...again.values()].reverse()};
}

function bigChanges(frames) {
  const jumps = frames.slice(1).map((frame, index) => ({at: frame.at, size: change(frame.grey, frames[index].grey)}))
    .filter(({size}) => size >= BIG).sort((a, b) => b.size - a.size);
  const kept = [];
  for (const jump of jumps) if (kept.every(other => Math.abs(other.at - jump.at) > 1500)) kept.push(jump);
  return kept.slice(0, 3).map(({at}) => at);
}

function choose(frames, reports, known = new Set()) {
  const uses = reports.filter(({stall}) => !stall), stalls = reports.filter(({stall}) => stall);
  const moments = [], first = frames[0].at, last = Math.max(frames.at(-1).at, ...reports.map(({at}) => at));
  const add = (from, to, why, stall = 0) => {
    from = Math.max(first, from);
    to = Math.min(last, to);
    // Two things that happen together are one moment.
    const covered = moments.some(other => other.why !== 'wait'
      && Math.min(to, other.to) - Math.max(from, other.from) > 0.6 * (to - from));
    if (moments.length < MOST && to > from && !covered) moments.push({from, to, why, stall});
  };
  add(first, Math.min(first + OPENING, uses[0]?.at ?? Infinity), 'start');
  for (const {at, stall} of stalls.sort((a, b) => b.stall - a.stall).slice(0, 2)) add(at - stall - 700, at + 1200, 'freeze', stall);
  const {first: tries, again} = firstAndSecondTries(uses, known);
  for (const at of again.slice(0, 2)) add(at + USE[0], at + USE[1], 'again');
  for (const at of bigChanges(frames)) add(at + CUT[0], at + CUT[1], 'change');
  const wait = longestWait(frames, uses);
  if (wait) add(wait.from + 300, wait.to, 'wait');
  for (const at of tries) add(at + USE[0], at + USE[1], 'use');
  return moments.sort((a, b) => a.from - b.from).map(moment => ({...moment, frames: strip(frames, moment.from, moment.to)}));
}

module.exports = {choose, change, BIG};
