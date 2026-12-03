import { build } from 'esbuild';
import { existsSync } from 'node:fs';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';

const packages = new Set();
for (const [entry, options] of [
  ['src/bridge.js', { outfile: 'plugin/bridge.bundle.js', platform: 'browser', format: 'iife' }],
  ['src/mcp.mjs', { outfile: 'plugin/server.cjs', platform: 'node', format: 'cjs', target: 'node22' }]
]) {
  const result = await build({ entryPoints: [entry], ...options, bundle: true, minify: true, metafile: true });
  for (const input of Object.keys(result.metafile.inputs)) {
    if (!input.startsWith('node_modules/')) continue;
    let dir=dirname(input);
    while (dir !== 'node_modules') {
      if (existsSync(join(dir,'package.json')) && (await readdir(dir)).some(n=>/^licen[cs]e(\.|$)/i.test(n))) {
        packages.add(dir);
        break;
      }
      dir=dirname(dir);
    }
  }
}
const notices=[];
for (const dir of [...packages].sort()) {
  const pkg=JSON.parse(await readFile(join(dir,'package.json'),'utf8'));
  notices.push(pkg.name+' '+pkg.version);
  for(const file of (await readdir(dir)).filter(n=>/^(licen[cs]e|notice|copyright)(\.|$)/i.test(n))) {
    notices.push(await readFile(join(dir,file),'utf8'));
  }
}
await writeFile('plugin/THIRD_PARTY_NOTICES.txt',notices.join('\n\n')+'\n');
