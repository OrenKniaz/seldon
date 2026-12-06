// Exercise the app through primitive operations supplied by its adapter.
const assert = require('node:assert/strict');
const check = require('./checker-assert.cjs');
const { isDeepStrictEqual: same } = require('node:util');

const policies = {
  stale: ['preserve', 'warn', 'preserve-or-warn'],
  repeat: ['single-write'],
  blank: ['reject'],
  reload: ['preserve-draft', 'discard-draft'],
  back: ['no-resubmit'],
};

const countRead = (value) => Number.isInteger(value) && value >= 0;

module.exports = async function run(item, policy, app, activity) {
  const step = (name) => activity.step(name);
  const { record, initial, first: draft, second: competing } = await app.fixture();
  const first = await app.open(record);
  const second = item === 'stale' ? await app.open(record) : null;
  const editing = item === 'stale' || item === 'reload';
  const baseline = editing ? initial : await app.count(record);
  let ready = false;
  await check('setup', async () => {
    assert.ok(record != null && first != null);
    if (editing) {
      assert.ok(initial != null && draft != null && !same(initial, draft));
      assert.deepEqual(await app.read(first), initial);
    } else {
      assert.ok(countRead(baseline), 'Read the starting durable action count.');
    }
    if (item === 'stale') {
      assert.ok(second != null && first !== second, 'Open two independent sessions.');
      assert.deepEqual(await app.read(second), initial);
      assert.ok(competing != null && !same(draft, competing) && !same(initial, competing));
    }
    ready = true;
  });
  if (!ready) return;
  step('setup verified');
  let honored;
  let observed;
  switch (item) {
    case 'stale': {
      await app.edit(first, draft);
      await app.edit(second, competing);
      await app.save(first);
      if (!same(await app.persisted(record), draft)) return;
      step('first save verified');
      const feedback = await app.save(second);
      const saved = await app.persisted(record);
      const preserved = same(saved, draft);
      const warned = feedback === 'conflict';
      honored = policy === 'preserve' ? preserved : policy === 'warn' ? warned : preserved || warned;
      observed = {saved, feedback};
      break;
    }
    case 'repeat': {
      if (draft != null) await app.edit(first, draft);
      // Start both submissions before awaiting either receipt.
      const feedback = await Promise.all([app.save(first), app.save(first)]);
      const count = await app.count(record);
      if (!countRead(count)) return;
      honored = count === baseline + 1;
      observed = {baseline, count, feedback};
      break;
    }
    case 'blank': {
      const attempts = [];
      for (const input of ['', '   ']) {
        await app.edit(first, input);
        if (!same(await app.read(first), input)) return;
        const feedback = await app.save(first);
        const count = await app.count(record);
        if (!countRead(count)) return;
        attempts.push({input, feedback, count});
        step(input ? 'whitespace submitted' : 'blank submitted');
      }
      honored = attempts.every(({count}) => count === baseline);
      observed = {baseline, attempts};
      break;
    }
    case 'reload': {
      await app.edit(first, draft);
      if (!same(await app.read(first), draft)) return;
      const reloaded = await app.reload(first);
      observed = {draft: await app.read(reloaded), saved: await app.persisted(record)};
      honored = same(observed.saved, initial) &&
        same(observed.draft, policy === 'preserve-draft' ? draft : initial);
      break;
    }
    case 'back': {
      if (draft != null) await app.edit(first, draft);
      await app.save(first);
      const before = await app.count(record);
      if (before !== baseline + 1) return;
      step('confirmed submission verified');
      await app.back(first);
      const count = await app.count(record);
      if (!countRead(count)) return;
      honored = count === before;
      observed = {before, count};
      break;
    }
  }
  step('result read');
  const frame = process.env.SELDON_WALK_REPLAY_FRAME;
  if (frame) {
    const receipt = JSON.stringify({assertion: 'observed', outcome: 'passed', diagnostic: JSON.stringify(observed)});
    process.stderr.write(`\x1e${frame}${receipt}\x1f`);
  }
  if (policies[item].includes(policy)) {
    await check('result', () => assert.ok(honored, JSON.stringify(observed)));
  }
};
