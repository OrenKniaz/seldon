// Resolve retained project kit files to the installed kit during Seldon checks.
const Module = require('node:module');
const path = require('node:path');
const fs = require('node:fs');
const {fileURLToPath, pathToFileURL} = require('node:url');

function current(file, parent) {
  if (file.startsWith('file:')) file = fileURLToPath(file);
  else if (!path.isAbsolute(file)) {
    if (!parent || !/^\.{1,2}[\\/]/.test(file)) return null;
    file = path.resolve(path.dirname(parent), file);
  }
  const match = /[\\/]checks[\\/]kit[\\/]([^\\/]+\.cjs)$/i.exec(file);
  const replacement = match && path.join(__dirname, 'kit', match[1]);
  return replacement && fs.existsSync(replacement) ? replacement : null;
}

if (Module.registerHooks) {
  Module.registerHooks({resolve(specifier, context, nextResolve) {
    const parent = context.parentURL?.startsWith('file:') ? fileURLToPath(context.parentURL) : null;
    const file = current(specifier, parent);
    if (file) return {url: pathToFileURL(file).href, format: 'commonjs', shortCircuit: true};
    const result = nextResolve(specifier, context);
    const resolved = current(result.url);
    return resolved ? {...result, url: pathToFileURL(resolved).href} : result;
  }});
} else {
  const resolve = Module._resolveFilename;
  Module._resolveFilename = function (specifier, parent, ...args) {
    const file = resolve.call(this, current(specifier, parent?.filename) || specifier, parent, ...args);
    return current(file) || file;
  };
}
