import { effectScope, ref } from 'vue';
import { describe, expect, it } from 'vitest';
import { enhancementSummary, useEnhancement } from '../enhancement';
import type { connection, Meeting } from '../recorder';

describe('meeting enhancement summary', () => {
  it('separates inline filler cleanup from whole-turn folding counts', () => {
    expect(enhancementSummary(0, 0)).toBe('未发现可删除的口头语，已保留原稿');
    expect(enhancementSummary(3, 0)).toBe('已清理 3 段发言中的口头语');
    expect(enhancementSummary(2, 2)).toBe('折叠 2 段无意义短句');
    expect(enhancementSummary(5, 2)).toBe('已清理 3 段发言中的口头语，折叠 2 段无意义短句');
  });

  it('derives droppedCount from empty-string edits returned by the status API', async () => {
    const request = (async () => ({
      state: 'idle', audio: false, edits: { '0': '接口明天上线。', '12000': '' },
    })) as unknown as ReturnType<typeof connection>;
    const meeting = ref({ id: 'm1', finished: true } as Meeting);
    const scope = effectScope();
    const enhanced = scope.run(() => useEnhancement(meeting, request))!;
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(enhanced.count).toBe(2);
    expect(enhanced.droppedCount).toBe(1);
    scope.stop();
  });
});
