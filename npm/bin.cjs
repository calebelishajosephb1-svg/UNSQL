#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { spawnSync } = require('node:child_process');
const { createHash } = require('node:crypto');
const { Readable } = require('node:stream');
const { pipeline } = require('node:stream/promises');
const { version, homepage } = require('./package.json');
const manifest = require('./checksums.json');
const windows = process.platform === 'win32';
const target = process.platform + '-' + process.arch;
const name = 'unsql-' + version + '-' + target + '.tar.gz';
const digest = manifest[name];

function execute(file, args, options = {}) {
  const result = spawnSync(file, args, { stdio: 'inherit', ...options });
  if (result.error) throw result.error;
  if (result.signal) return 128 + (os.constants.signals[result.signal] || 1);
  return result.status;
}

async function install() {
  if (!/^[a-f0-9]{64}$/.test(digest || '')) {
    throw new Error('No verified build for ' + target + '. See ' + homepage + '#platforms');
  }
  if (process.platform === 'linux' && !process.report.getReport().header.glibcVersionRuntime) {
    throw new Error('Use a glibc Linux environment to run UNSQL.');
  }
  const base = path.join(os.homedir(), '.unsql', 'runtimes');
  const location = path.join(base, version + '-' + target + '-' + digest.slice(0, 16));
  const ready = path.join(location, 'ready');
  if (fs.existsSync(ready) && fs.readFileSync(ready, 'utf8') === digest) return location;

  fs.mkdirSync(base, {recursive:true, mode:0o700});
  const stage = fs.mkdtempSync(path.join(base, '.install-'));
  try {
    const archive = path.join(stage, 'runtime.tar.gz');
    if (process.env.UNSQL_LOCAL_ARCHIVE) {
      fs.copyFileSync(process.env.UNSQL_LOCAL_ARCHIVE, archive);
    } else {
      console.error('Getting UNSQL ' + version + ' for ' + target + '…');
      const url = homepage + '/releases/download/v' + version + '/' + name;
      const response = await fetch(url, {signal: AbortSignal.timeout(240000)});
      if (!response.ok) throw new Error('Download returned HTTP ' + response.status + ' for ' + url);
      await pipeline(Readable.fromWeb(response.body), fs.createWriteStream(archive, {flags:'wx'}));
    }
    const hash = createHash('sha256');
    for await (const data of fs.createReadStream(archive)) hash.update(data);
    if (hash.digest('hex') !== digest) throw new Error('Checksum mismatch for ' + name + '. Retry the download.');
    const tar = windows ? path.join(process.env.SystemRoot, 'System32', 'tar.exe') : '/usr/bin/tar';
    const status = execute(tar, ['-xzf', archive, '-C', stage], {env:{...process.env,TAR_OPTIONS:''}});
    if (status !== 0) throw new Error('Extraction failed. Check tar and available disk space.');
    fs.unlinkSync(archive);
    fs.writeFileSync(path.join(stage,'ready'), digest);
    // The only visible installation is a complete one, even on concurrent npx launches.
    try { fs.renameSync(stage, location); }
    catch (error) {
      if (!fs.existsSync(ready) || fs.readFileSync(ready,'utf8') !== digest) throw error;
    }
    return location;
  } finally {
    fs.rmSync(stage, {recursive:true,force:true});
  }
}

async function main() {
  const app = path.join(await install(),'app');
  const python = path.join(app,'runtime',windows ? 'python.exe' : 'bin/python3.13');
  const entry = path.join(app,'entry.py');
  const client = path.join(app,windows ? 'unsql-tui.exe' : 'unsql-tui');
  const args = process.argv.slice(2);
  const env = {...process.env, UNSQL_CORE_PYTHON:python, UNSQL_BUNDLED_ENTRY:entry};
  delete env.UNSQL_CORE;
  if (args[0] === 'ui') args.shift();
  const interactive = !args.length || ['--db','--color','--color=false','--color=true'].includes(args[0]);
  process.exitCode = interactive
    ? execute(client, args, {env})
    : execute(python, ['-I','-S','-B',entry,...args], {env});
}

main().catch(error => {
  console.error('UNSQL: ' + error.message);
  process.exitCode = 1;
});
