import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {setTimeout as wait} from 'node:timers/promises';

const pkg = JSON.parse(readFileSync('npm/package.json'));
const archive = './dist/' + pkg.name + '-' + pkg.version + '.tgz';
const integrity = 'sha512-' + createHash('sha512').update(readFileSync(archive)).digest('base64');
const endpoint = 'https://registry.npmjs.org/' + pkg.name + '/' + pkg.version;
if (process.env.GITHUB_REF !== 'refs/tags/v' + pkg.version) throw Error('Wrong version tag');

async function published() {
  const res = await fetch(endpoint);
  if (res.status === 404) return false;
  if (!res.ok) throw Error('npm verification failed: '+res.status);
  const metadata = await res.json();
  if (metadata.dist.integrity !== integrity) throw Error('Registry bytes differ. Refusing to replace an existing package.');
  console.log('Verified npm integrity for ' + pkg.name + '@' + pkg.version);
  return true;
}

if (!await published()) {
  execFileSync('npm',['publish',archive,'--access','public','--provenance','--ignore-scripts'],{stdio:'inherit'});
  for (let i=0;i<10;i++) {
    await wait(6000);
    if (await published()) process.exit(0);
  }
  throw Error('Package has not reached the public registry yet. Retry this job.');
}
