import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

describe('全局测试环境横幅层级令牌约束', () => {
  it('横幅层级低于抽屉/弹窗/Toast 且高于普通下拉，避免遮挡弹层头部', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/App.vue'), 'utf-8');
    const m = src.match(/\.global-test-banner\s*\{[^}]*z-index:\s*(\d+)/);
    expect(m).toBeTruthy();
    const z = Number(m![1]);
    expect(z).toBeGreaterThan(1000);
    expect(z).toBeLessThan(1100);
  });
});
