// Runs the web app's own tests (test/*.test.ts) in Node: each is bundled with esbuild, then run
// with Node's test runner. Node has the same WebCrypto as browsers.
import { build } from 'esbuild';
import { readdir, rm } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';

const files = (await readdir('test')).filter((f) => f.endsWith('.test.ts'));
await rm('.test-build', { recursive: true, force: true });
await build({
  entryPoints: files.map((f) => `test/${f}`),
  bundle: true, platform: 'node', format: 'esm', target: 'node20', outdir: '.test-build',
  outExtension: { '.js': '.mjs' }, logLevel: 'warning',
});
const run = spawnSync(process.execPath, ['--test', ...files.map((f) => `.test-build/${f.replace(/\.ts$/, '.mjs')}`)], { stdio: 'inherit' });
process.exit(run.status ?? 1);
