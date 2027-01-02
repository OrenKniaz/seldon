// C14/C26: browser(url, async ({page, shot, errors}) => ..., {viewports, deadline, cdpEndpoint}).
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const {randomUUID} = require('node:crypto');
const activity = require('./activity.cjs');
const {bounded, stopTree} = require('./cleanup.cjs');
const watch = require('./watch.cjs');

async function observe(page, attached) {
  const visits = [];
  const requests = new WeakMap();
  let visit;
  const begin = url => {
    visit = {url, console: [], failedRequests: []};
    visits.push(visit);
  };
  if (attached) begin(page.url());
  page.on('request', request => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame() && !request.redirectedFrom()) {
      begin(request.url());
    }
    if (visit) requests.set(request, visit);
  });
  page.on('console', message => {
    if (visit && ['error', 'warning'].includes(message.type())) {
      visit.console.push({level: message.type(), text: message.text(), ...message.location()});
    }
  });
  page.on('pageerror', error => visit?.console.push({level: 'pageerror', text: error.message}));
  page.on('response', response => {
    if (response.status() >= 400) {
      requests.get(response.request())?.failedRequests.push({url: response.url(),
        method: response.request().method(), status: response.status()});
    }
  });
  page.on('requestfailed', request => {
    requests.get(request)?.failedRequests.push({url: request.url(), method: request.method(),
      error: request.failure()?.errorText});
  });
  // Chromium's browser-side resource errors (including implicit icons) can bypass Playwright's page events.
  const session = await page.context().newCDPSession(page);
  session.on('Log.entryAdded', ({entry}) => {
    if (!visit || entry.source !== 'network' || !['error', 'warning'].includes(entry.level)) return;
    visit.console.push({level: entry.level, text: entry.text, url: entry.url});
    const status = Number(entry.text.match(/status of (\d{3})\b/)?.[1]);
    if (status >= 400 && !visit.failedRequests.some(row => row.url === entry.url && row.status === status)) {
      visit.failedRequests.push({url: entry.url, status});
    }
  });
  await session.send('Log.enable');
  return visits;
}

function driver() {
  const bundled = process.env.SELDON_PLAYWRIGHT || path.resolve(__dirname, '../../../playwright/driver/package');
  if (fs.existsSync(path.join(bundled, 'package.json'))) return require(bundled);
  // Standalone copies of the kit can also use a local Node installation.
  const links = path.join(process.env.LOCALAPPDATA || os.homedir(), 'ms-playwright', '.links');
  const roots = ['playwright', 'playwright-core'].flatMap(name =>
    require.resolve.paths(name).map(root => path.join(root, name)));
  if (fs.existsSync(links)) roots.push(...fs.readdirSync(links).sort().map(name =>
    fs.readFileSync(path.join(links, name), 'utf8').trim()));
  const root = roots.find(root => fs.existsSync(path.join(root, 'package.json')));
  if (!root) throw new Error('The Seldon browser driver is unavailable.');
  return require(root);
}

// Even a headless browser confines the person's real mouse when a page locks the pointer.
// Pages under test get a lock that behaves the same but stays inside the page.
function keepMouseFree() {
  let held = null, buttons = 0, real = {x: 0, y: 0}, aim = real;
  const change = target => {
    held = target;
    setTimeout(() => document.dispatchEvent(new Event('pointerlockchange')));
  };
  Object.defineProperty(Document.prototype, 'pointerLockElement', {configurable: true, get: () => held});
  Element.prototype.requestPointerLock = function () { change(this); return Promise.resolve(); };
  Document.prototype.exitPointerLock = () => { if (held) change(null); };
  addEventListener('keydown', event => { if (event.key === 'Escape') document.exitPointerLock(); }, true);
  for (const type of ['mousemove', 'mousedown', 'mouseup', 'click', 'wheel']) {
    addEventListener(type, event => {
      if (event.isTrusted && type !== 'wheel') {
        buttons = event.buttons;
        if (type === 'mousemove') aim = real = {x: event.clientX, y: event.clientY};
      }
      if (!held || event.target === held) return;
      event.stopImmediatePropagation();
      held.dispatchEvent(new event.constructor(type, event));
    }, true);
  }
  // A locked mouse keeps turning past the window edge, where the browser reports no events.
  window.__seldonTurn = (x, y, steps) => {
    if (!held) return false;
    const from = aim;
    aim = {x, y};
    for (let step = 1, left = {x: x - from.x, y: y - from.y}; step <= steps && held; step++) {
      const movementX = Math.round(left.x / (steps - step + 1)), movementY = Math.round(left.y / (steps - step + 1));
      left = {x: left.x - movementX, y: left.y - movementY};
      const detail = {bubbles: true, cancelable: true, composed: true, view: window, buttons,
                      clientX: real.x, clientY: real.y, movementX, movementY};
      held.dispatchEvent(new PointerEvent('pointermove', {...detail, pointerType: 'mouse', isPrimary: true}));
      held?.dispatchEvent(new MouseEvent('mousemove', detail));
    }
    return true;
  };
}

function turnFreely(page) {
  const move = page.mouse.move.bind(page.mouse);
  page.mouse.move = async (x, y, options = {}) => {
    const turned = await page.evaluate(([x, y, steps]) => window.__seldonTurn?.(x, y, steps), [x, y, options.steps ?? 1]);
    if (!turned) await move(x, y, options);
  };
}

async function launch(chromium, timeout) {
  const errors = [];
  for (const channel of ['msedge', 'chrome']) {
    try {
      return await chromium.launchServer({channel, headless: true, host: '127.0.0.1', timeout});
    } catch (error) {
      errors.push(error);
    }
  }
  const message = 'UI checks need a working Microsoft Edge or Google Chrome. Neither could start headlessly.';
  throw Object.assign(new AggregateError(errors, message), {code: 'BROWSER_UNAVAILABLE'});
}

async function close(instance, server) {
  try {
    await bounded(instance?.close(), 'Browser close');
    if (server) await bounded(server.close(), 'Browser close');
  } catch (error) {
    console.error('Browser cleanup:', error.message);
    // A desktop CDP connection borrows the product window and never owns a process.
    if (server) await stopTree(server.process(), true).catch(error => {
      console.error('Browser exit unconfirmed:', error.message);
    });
  }
}

module.exports = async function browser(url, check, {viewports = [{width: 1280, height: 800}],
                                                       deadline = 30000, cdpEndpoint} = {}) {
  const supervised = activity.supervised();
  const timeout = supervised ? 0 : deadline;
  let instance, server, timer, failed = false;
  let operation = 'starting the browser', page;
  let visits = [];
  const errors = [], tracked = new WeakSet();
  const lookFolder = !cdpEndpoint && process.env.SELDON_LOOK_DIR;
  try {
    const {chromium} = driver();
    if (cdpEndpoint) {
      instance = await chromium.connectOverCDP(cdpEndpoint, {timeout, noDefaults: true});
    } else {
      server = await launch(chromium, timeout);
      instance = await chromium.connect(server.wsEndpoint(), {timeout});
    }
    activity.step('@browser-ready');
    const track = view => {
      if (tracked.has(view)) return;
      tracked.add(view);
      view.setDefaultTimeout(timeout);
      view.setDefaultNavigationTimeout(timeout);
      if (activity.active()) view.on('request', request => {
        const {protocol, pathname} = new URL(request.url());
        if (protocol === 'http:' || protocol === 'https:') {
          activity.diagnostic('request', {method: request.method(), path: pathname});
        }
      });
      view.on('pageerror', error => errors.push(error.message));
      view.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
    };
    // Playwright exposes extra roles as separate contexts. Track every page as soon as it opens.
    const create = instance.newContext.bind(instance);
    instance.newContext = async (...args) => {
      const context = await create(...args);
      await context.addInitScript(keepMouseFree);
      context.on('page', turnFreely);
      if (lookFolder) {
        await watch.prepare(context);
        // A lost recording never disturbs the check itself.
        context.on('page', view => watch.start(view, lookFolder).catch(() => {}));
      }
      if (supervised) context.on('page', track);
      return context;
    };
    const proof = async () => {
      if (cdpEndpoint) {
        const pages = instance.contexts().flatMap(context => context.pages())
          .filter(view => !url || view.url() === url);
        if (pages.length !== 1) throw new Error(`Expected one desktop page for ${url || cdpEndpoint}, found ${pages.length}`);
        [page] = pages;
      } else {
        page = await instance.newPage({viewport: viewports[0]});
      }
      track(page);
      visits = await observe(page, cdpEndpoint);
      if (!cdpEndpoint) {
        operation = `navigating to ${url}`;
        await page.goto(url);
      }
      activity.step('@initial-page-loaded');
      operation = 'running the check callback';
      return check({page, shot, errors, step: activity.step});
    };
    const shot = async (name, view = page) => {
      const folder = process.env.SELDON_EVIDENCE_DIR;
      fs.mkdirSync(folder, {recursive: true});
      if (cdpEndpoint) {
        const width = await view.evaluate(() => window.innerWidth);
        return view.screenshot({path: path.join(folder, `${name}-${width}.png`)});
      }
      const original = view.viewportSize();
      for (const viewport of activity.active() && original ? [original] : viewports) {
        await view.setViewportSize(viewport);
        await view.screenshot({path: path.join(folder, `${name}-${viewport.width}.png`)});
      }
      if (original) await view.setViewportSize(original);
    };
    if (supervised) return await proof();
    const deadlineReached = new Promise((_, reject) => {
      timer = setTimeout(() => {
        const pageError = visits.at(-1)?.console.findLast(entry => entry.level === 'pageerror');
        const detail = pageError ? `; last page error: ${pageError.text}` : '';
        const state = `page: ${page?.url() || url}${detail}`;
        reject(new Error(`Browser deadline after ${deadline} ms while ${operation}; ${state}`));
      }, deadline);
    });
    return await Promise.race([proof(), deadlineReached]);
  } catch (error) {
    failed = true;
    throw error;
  } finally {
    clearTimeout(timer);
    try {
      const folder = process.env.SELDON_EVIDENCE_DIR;
      if (folder && visits.length) {
        fs.mkdirSync(folder, {recursive: true});
        fs.writeFileSync(path.join(folder, `browser-visits-${randomUUID()}.json`), JSON.stringify(visits));
      }
    } catch (error) {
      if (!failed) throw error;
      console.error('Browser evidence write failed:', error);
    } finally {
      await close(instance, server);
    }
  }
};
