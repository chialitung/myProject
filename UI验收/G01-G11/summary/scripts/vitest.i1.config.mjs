import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const dir = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(dir, '../../web');
const requireFromWeb = createRequire(path.join(root, 'package.json'));
const vuePluginPath = requireFromWeb.resolve('@vitejs/plugin-vue');
const { default: vue } = await import(pathToFileURL(vuePluginPath).href);

export default {
  root,
  plugins: [vue()],
  resolve: {
    alias: {
      '@': path.join(root, 'src'),
      '@vue/test-utils': requireFromWeb.resolve('@vue/test-utils'),
    },
    dedupe: ['vue'],
  },
  test: {
    environment: 'happy-dom',
    setupFiles: [path.join(root, 'src/test/setup.ts')],
    include: [path.join(dir, 'r_i1.spec.ts')],
    restoreMocks: true,
    server: { fs: { allow: [path.resolve(dir, '../..'), root] } },
  },
};
