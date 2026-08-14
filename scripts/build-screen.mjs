import { build } from 'esbuild';

await build({
  entryPoints: ['client/screen/index.jsx'],
  bundle: true,
  minify: true,
  jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"production"' },
  format: 'esm',
  target: ['es2022'],
  outfile: 'public/screen-bundle.js'
});
