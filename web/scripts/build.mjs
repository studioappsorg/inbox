// Builds the web app into dist/, which the Inbox server serves.
//   node scripts/build.mjs           production build (minified)
//   node scripts/build.mjs --watch   rebuild on change; run `inbox serve` alongside
//   --with-parent                    (with --watch) stop when the program that started it stops;
//                                    the server uses this when INBOX_WEB_WATCH=1
import { build, context } from 'esbuild';
import { watch as watchFile } from 'node:fs';
import { copyFile, mkdir, readdir, readFile, writeFile } from 'node:fs/promises';

const watch = process.argv.includes('--watch');
const options = {
  entryPoints: ['src/main.tsx'],
  bundle: true,
  format: 'esm',
  target: 'es2022',
  // The OpenPGP code (only I can read my mail) is its own file, fetched only when it's needed.
  outdir: 'dist',
  entryNames: 'app',
  chunkNames: 'chunks/[name]-[hash]',
  splitting: true,
  jsx: 'automatic',
  jsxImportSource: 'preact',
  sourcemap: true,
  minify: !watch,
  logLevel: 'info',
};

// The one-off My Vault export page for someone who has left (served at /p/vault/export.js): one
// file of its own, since it's reached without signing in, away from the app's other files.
const exportPage = {
  ...options, entryPoints: { 'vault-export': 'src/vault/export-page.ts' }, entryNames: '[name]', splitting: false,
};

// look.js: a copy of StudioHub's /_hub/look.js (each person's look), for Inbox on its own.
const STATIC = [['index.html', 'dist/index.html'], ['src/look.js', 'dist/look.js'],
  // The installed app: its manifest, icons and service worker.
  ...(await readdir('src/pwa')).map((f) => [`src/pwa/${f}`, `dist/${f}`])];
// The shared look (@studioapps/ui) first, then Inbox's own styles on top of it.
const STYLES = ['node_modules/@studioapps/ui/src/ui.css', 'node_modules/@studioapps/ui/src/app.css', 'src/styles.css'];
const styles = async () => writeFile('dist/styles.css', (await Promise.all(STYLES.map((f) => readFile(f, 'utf8')))).join('\n'));

await mkdir('dist', { recursive: true });
for (const [from, to] of STATIC) await copyFile(from, to);
await styles();
if (watch) {
  await (await context(options)).watch();
  await (await context(exportPage)).watch();
  if (process.argv.includes('--with-parent')) {
    // The server holds our stdin open; when it stops, stdin closes and so do we.
    process.stdin.on('close', () => process.exit(0));
    process.stdin.on('end', () => process.exit(0));
    process.stdin.resume();
  }
  // esbuild only watches the code, so copy the page and styles again whenever they change.
  for (const [from, to] of STATIC) {
    watchFile(from, () => copyFile(from, to).then(() => console.log(`[watch] copied ${from}`)).catch(() => {}));
  }
  watchFile('src/styles.css', () => styles().then(() => console.log('[watch] styles')).catch(() => {}));
} else {
  await build(options);
  await build(exportPage);
}
