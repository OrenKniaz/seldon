// C18/C26: foreground checkpoints shared by the live and replay runners.
const fs = require('node:fs');

// The host runner and the candidate's kit can be loaded from different directories.
const shared = Symbol.for('seldon.walk.activity');
const state = process[shared] ??= {check: null};

function emit(kind, fields = {}) {
  const file = process.env.SELDON_WALK_ACTIVITY;
  if (file && state.check) {
    fs.appendFileSync(file + '.jsonl', JSON.stringify({kind, pid: process.pid, check: state.check, ...fields}) + '\n');
  }
}

function expect(story, expected) {
  emit('expect', {story, expected});
}

function step(id, expected) {
  if (typeof id !== 'string' || !id.trim()) return;
  emit('step', {id, expected});
}

function diagnostic(event, fields) {
  emit('diagnostic', {event, ...fields});
}

async function run(check, expected, callback) {
  state.check = check;
  emit('start', {expected});
  try {
    return await callback();
  } finally {
    emit('finish');
    state.check = null;
  }
}

const active = () => Boolean(process.env.SELDON_WALK_ACTIVITY && state.check);
// W3 supervises its scripts through the findings ledger, outside activity.run.
const supervised = () => active() || Boolean(process.env.SELDON_WALK_CHECKLIST);

module.exports = {expect, step, diagnostic, run, active, supervised};
