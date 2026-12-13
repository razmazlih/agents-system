// Executed as trusted code by node in a fresh, networkless /workspace.
import { createHash } from 'node:crypto';
import { readFileSync, symlinkSync, writeFileSync, existsSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { resolve, sep } from 'node:path';

const root = '/opt/relay-web';
const modules = root + '/node_modules';
const hash = path => createHash('sha256').update(readFileSync(path)).digest('hex');
if (hash(root + '/package-lock.json') !== process.argv[1]) {
  throw Error('Execution image does not match the approved npm lock');
}
symlinkSync(modules, 'node_modules');
const check = spawnSync(process.execPath, [modules + '/typescript/bin/tsc', '--noEmit', '--pretty', 'false'],
                        { stdio: 'inherit' });
if (check.status !== 0) process.exit(check.status ?? 1);
if (process.argv[2] === 'typecheck') process.exit(0);

const { build } = await import(modules + '/vite/dist/node/index.js');
const source = resolve('src') + sep;
const allowed = new Set(['react', 'react-dom', 'react-dom/client', 'react/jsx-runtime']);
await build({
  configFile: false, envFile: false, publicDir: false, base: './', logLevel: 'warn',
  css: { postcss: { plugins: [] } },
  plugins: [{
    name: 'relay-source-imports', enforce: 'pre',
    resolveId(id, importer) {
      if (!importer?.startsWith(source) || allowed.has(id) || id.startsWith('\0')) return;
      if (!/^\.\.?\/[a-zA-Z0-9_.+@/-]+$/.test(id) ||
          !resolve(importer, '..', id).startsWith(source)) {
        this.error('Use local src modules or approved React imports only: ' + id);
      }
    },
    load(id) {
      if (id.startsWith('/') && !id.startsWith(source) && !id.startsWith(modules + '/') &&
          id !== resolve('index.html')) this.error('Unexpected build input');
    }
  }],
  build: {
    cssCodeSplit: false, modulePreload: false,
    rollupOptions: { output: { inlineDynamicImports: true, entryFileNames: 'app.js', assetFileNames: 'app.[ext]' } }
  }
});
if (!existsSync('dist/app.css')) writeFileSync('dist/app.css', '');
