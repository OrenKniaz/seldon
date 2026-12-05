const { AssertionError } = require('node:assert/strict');
const { setTimeout: pause } = require('node:timers/promises');

// Keep the scope beside the assertion in the saved test.
module.exports = async function assertion(id, tupleIds, verify) {
  if (typeof tupleIds === 'function') {
    verify = tupleIds;
    tupleIds = [];
  }
  const frame = process.env.SELDON_WALK_REPLAY_FRAME;
  if (!frame) return verify();
  const record = (outcome, diagnostic = '') => process.stderr.write(
    `\x1e${frame}${JSON.stringify({assertion: id, tupleIds, outcome, diagnostic})}\x1f`
  );
  record('started');
  let outcome = 'passed';
  let diagnostic = '';
  try {
    await verify();
  } catch (error) {
    if (error.code !== 'ERR_ASSERTION') throw error;
    outcome = 'failed';
    diagnostic = String(error.message);
  }
  record(outcome, diagnostic);
};

module.exports.waitFor = async function waitFor(condition, timeout) {
  let stopped = false;
  let timer;
  const expires = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new AssertionError({
      message: `Condition did not hold within ${timeout} ms`,
    })), timeout);
  });
  async function poll() {
    while (!stopped) {
      const value = await condition();
      if (value) return value;
      if (!stopped) await pause(50);
    }
  }
  try {
    return await Promise.race([poll(), expires]);
  } finally {
    stopped = true;
    clearTimeout(timer);
  }
};
