import { posix } from 'node:path';
import { preProcessFile } from 'typescript';
import { expect, it } from 'vitest';

const files = import.meta.glob<string>([
  '/src/{models,stores,components}/**/*.{ts,vue}',
  '!**/__tests__/**', '!**/*.{spec,test}.ts',
], { eager: true, query: '?raw', import: 'default' });

const forbidden: Record<string, string[]> = {
  models: ['api', 'stores', 'features', 'components', 'pages', 'composables'],
  stores: ['features', 'components', 'pages'],
  components: ['features', 'stores', 'pages'],
};

it.each(Object.keys(forbidden))('%s 不反向引用业务界面', (layer) => {
  const inputs = Object.entries(files).filter(([file]) => file.startsWith('/src/' + layer + '/'));
  expect(inputs.length).toBeGreaterThan(0);
  const violations: string[] = [];
  for (const [file, source] of inputs) {
    const code = file.endsWith('.vue')
      ? Array.from(source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g), m => m[1]).join('\n')
      : source;
    for (const { fileName } of preProcessFile(code, true, true).importedFiles) {
      const target = fileName.startsWith('.')
        ? posix.join(posix.dirname(file), fileName)
        : fileName.replace(/^@\//, '/src/');
      if (forbidden[layer].some(dir => target.startsWith('/src/' + dir + '/'))) {
        violations.push(file + ' -> ' + target);
      }
    }
  }
  expect(violations).toEqual([]);
});
