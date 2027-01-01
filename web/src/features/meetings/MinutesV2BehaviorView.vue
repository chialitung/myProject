<script setup lang="ts">
import { computed } from 'vue';
import { UiButton } from '../../components/ui';
import type { Turn } from './recorder';
import type { DraftV2 } from './minutesV2';

const props = defineProps<{ draft: DraftV2; turns: Turn[]; canReplay: boolean }>();
const emit = defineEmits<{ replay: [turn: Turn] }>();

const report = computed(() => props.draft.behavior!);

function replayTurn(id: number) {
  const t = props.turns[id - 1];
  if (t) emit('replay', t);
}
</script>

<template>
  <div v-if="report" class="bhv" data-testid="mv2-behavior-report">
    <p class="bhv-boundary-top">页面内显示原话供本人核对；导出报告默认脱敏（人名转代号、金额转量级），脱敏映射表请单独下载保存。</p>

    <section class="bhv-card" aria-label="分析头部信息">
      <dl class="bhv-meta">
        <div><dt>分析对象</dt><dd>{{ report.header.target }}</dd></div>
        <div><dt>分析范围</dt><dd>{{ report.header.scope }}</dd></div>
        <div><dt>总时长</dt><dd>{{ report.header.duration }}</dd></div>
        <div><dt>分析维度</dt><dd>{{ report.header.dimensions.join(' / ') }}</dd></div>
        <div><dt>统计参数</dt><dd>{{ report.header.params }}</dd></div>
        <div><dt>证据强度</dt><dd><span class="bhv-tag">{{ report.header.strength }}</span> {{ report.header.strength_reason }}</dd></div>
        <div><dt>统计底稿</dt><dd>{{ report.header.stats_source }}</dd></div>
        <div><dt>数据说明</dt><dd>{{ report.header.data_note }}</dd></div>
      </dl>
    </section>

    <section class="bhv-sec" aria-label="发言比与参与结构">
      <h3>一、发言比与参与结构</h3>
      <div class="mv2-table-wrap">
        <table class="bhv-table">
          <thead><tr><th>发言人</th><th>轮次数</th><th>平均轮长（字）</th><th>发言占比（字符）</th><th>发言占比（词数）</th><th>提问比</th></tr></thead>
          <tbody>
            <tr v-for="r in report.participation_rows" :key="r.speaker" :class="{ 'is-target': r.is_target }">
              <td>{{ r.speaker }}<small v-if="r.is_target"> ★</small></td>
              <td>{{ r.turns }}</td><td>{{ r.avg_turn_chars }}</td>
              <td>{{ r.share_chars.toFixed(3) }}</td><td>{{ r.share_words.toFixed(3) }}</td><td>{{ r.question_ratio.toFixed(3) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="bhv-reading">{{ report.reading_note }}</p>
    </section>

    <section class="bhv-sec" aria-label="行为模式清单">
      <h3>二、行为模式清单</h3>
      <p v-if="!report.patterns.length" class="bhv-muted">本次可核验证据中未提取到满足引用门槛的行为模式（未做补写）。</p>
      <article v-for="p in report.patterns" :key="p.code" class="bhv-pattern">
        <div class="bhv-p-head">
          <h4>模式 {{ p.code }}：{{ p.title }}</h4>
          <span class="bhv-impact">影响等级：{{ p.impact }}</span>
        </div>
        <p class="bhv-muted">出现维度：{{ p.dimension }} · 相关原话 {{ p.related_count }} 段（跨 1 场）</p>
        <div class="bhv-quote">
          <div class="bhv-quote-head">
            <strong>{{ p.timestamp }}</strong>
            <span class="bhv-muted">{{ p.label }}</span>
            <UiButton v-if="canReplay" size="sm" variant="ghost" :data-bhv-replay="p.id" @click="replayTurn(p.id)">回听原话</UiButton>
          </div>
          <blockquote>{{ p.quote }}</blockquote>
        </div>
        <dl class="bhv-3step">
          <div><dt>发生了什么</dt><dd>{{ p.what }}</dd></div>
          <div><dt>为什么重要</dt><dd>判断：{{ p.why }}</dd></div>
          <div class="better"><dt>更好的说法</dt><dd>{{ p.better }}</dd></div>
          <div><dt>验证方式</dt><dd>{{ p.target }}</dd></div>
        </dl>
        <details v-if="p.context_quotes.length" class="bhv-ctx">
          <summary>上下文补充原话（{{ p.context_quotes.length }} 段）</summary>
          <blockquote v-for="cq in p.context_quotes" :key="cq.id">
            <small>{{ cq.timestamp }} · {{ cq.label }}</small> {{ cq.quote }}
          </blockquote>
        </details>
      </article>
    </section>

    <section class="bhv-sec" aria-label="沟通亮点">
      <h3>三、沟通亮点</h3>
      <p v-if="!report.highlights.length" class="bhv-muted">未提取到附充分原话证据的亮点条目。</p>
      <ul v-else class="bhv-ul">
        <li v-for="(h, i) in report.highlights" :key="i">
          <strong>亮点 {{ i + 1 }}</strong>：{{ h.behavior_text }}<template v-if="h.evidence.length">（{{ h.evidence[0].timestamp }} 原话：「{{ h.evidence[0].quote }}」）</template>；判断：{{ h.effect }}
        </li>
      </ul>
    </section>

    <section class="bhv-sec" aria-label="倾听机会清单">
      <h3>四、倾听机会清单</h3>
      <p v-if="!report.listening.length" class="bhv-muted">本次候选样本中未识别出满足条件的倾听缺口。</p>
      <div v-else class="mv2-table-wrap">
        <table class="bhv-table">
          <thead><tr><th>序号</th><th>时间戳</th><th>当时对方说了什么（要点）</th><th>本可采取的倾听动作</th><th>替代句</th></tr></thead>
          <tbody>
            <tr v-for="(l, i) in report.listening" :key="l.ref">
              <td>{{ i + 1 }}</td><td>{{ l.timestamp }}</td><td :title="l.quote">{{ l.heard }}</td><td>{{ l.action }}</td><td>{{ l.alternative }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="bhv-sec" aria-label="关键指标一览">
      <h3>五、关键指标一览</h3>
      <div class="mv2-table-wrap">
        <table class="bhv-table">
          <thead><tr><th>指标</th><th>本次值</th><th>口径</th><th>参考区间</th><th>判定</th></tr></thead>
          <tbody>
            <tr v-for="m in report.key_metrics" :key="m.name">
              <td>{{ m.name }}</td><td><strong>{{ m.value }}</strong></td><td>{{ m.scope }}</td><td>{{ m.ref }}</td><td>{{ m.judgement }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="bhv-sec" aria-label="改进行为">
      <h3>六、改进行为（1–3 项）</h3>
      <p v-if="!report.actions.length" class="bhv-muted">暂无可生成的改进行为（需先有证据充分的行为模式）。</p>
      <ol v-else class="bhv-actions">
        <li v-for="(a, i) in report.actions" :key="i">
          <p><strong>改进行为：{{ a.behavior }}</strong></p>
          <p class="bhv-muted">触发时机：{{ a.trigger }}</p>
          <p class="bhv-better">照念句：「{{ a.script }}」</p>
          <p class="bhv-muted">验证指标与目标值：{{ a.target }}</p>
        </li>
      </ol>
    </section>

    <section class="bhv-sec bhv-boundary" aria-label="使用边界声明">
      <h3>七、使用边界声明</h3>
      <p>{{ report.boundary }}</p>
    </section>
  </div>
</template>

<style scoped>
.bhv { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-5); min-width: 0; }
.bhv-boundary-top { margin: 0; padding: var(--space-3) var(--space-4); background: var(--bg); border-radius: var(--radius-md); color: var(--secondary); font-size: var(--fs-sm); line-height: 1.6; }
.bhv-card { border: 1px solid var(--line); border-radius: var(--radius-md); padding: var(--space-5); background: var(--surface); }
.bhv-meta { margin: 0; display: grid; gap: var(--space-2); }
.bhv-meta div { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: var(--space-3); font-size: var(--fs-sm); }
.bhv-meta dt { color: var(--secondary); }
.bhv-meta dd { margin: 0; line-height: 1.6; overflow-wrap: anywhere; }
.bhv-tag { display: inline-block; background: var(--accent-soft); color: var(--primary); border-radius: var(--radius-sm); padding: 0 6px; font-size: var(--fs-sm); font-weight: 600; }
.bhv-sec { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-3); border-top: 1px solid var(--line); padding-top: var(--space-5); min-width: 0; }
.bhv-sec h3 { margin: 0; font-size: var(--fs-md); }
.bhv-muted { color: var(--secondary); font-size: var(--fs-sm); margin: 0; line-height: 1.6; }
.bhv-reading { margin: 0; font-size: var(--fs-sm); line-height: 1.65; }
.bhv-table { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); min-width: 620px; }
.bhv-table th, .bhv-table td { border-bottom: 1px solid var(--line); border-right: 1px solid var(--line); padding: 7px 10px; text-align: left; vertical-align: top; line-height: 1.55; }
.bhv-table th:last-child, .bhv-table td:last-child { border-right: 0; }
.bhv-table th { background: var(--bg); font-weight: 600; }
.bhv-table tr.is-target td { background: var(--accent-soft); }
.mv2-table-wrap { width: 100%; max-width: 100%; min-width: 0; overflow-x: auto; border: 1px solid var(--line); border-radius: var(--radius-sm); }
.bhv-pattern { border: 1px solid var(--line); border-radius: var(--radius-md); padding: var(--space-4); background: var(--surface); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-3); min-width: 0; }
.bhv-p-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); }
.bhv-p-head h4 { margin: 0; font-size: var(--fs-md); }
.bhv-impact { font-size: var(--fs-sm); color: var(--secondary); }
.bhv-quote { background: var(--bg); border-radius: var(--radius-sm); padding: var(--space-3); }
.bhv-quote-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); margin-bottom: var(--space-2); }
.bhv-quote blockquote { margin: 0; font-size: var(--fs-md); line-height: 1.7; overflow-wrap: anywhere; }
.bhv-3step { margin: 0; display: grid; gap: var(--space-2); }
.bhv-3step div { font-size: var(--fs-md); line-height: 1.65; }
.bhv-3step dt { font-size: var(--fs-sm); color: var(--secondary); font-weight: 600; }
.bhv-3step dd { margin: 0; }
.bhv-3step .better dd { color: var(--primary); font-weight: 600; }
.bhv-ctx summary { cursor: pointer; color: var(--primary); font-size: var(--fs-sm); }
.bhv-ctx blockquote { margin: var(--space-2) 0 0; padding: var(--space-2) var(--space-3); background: var(--bg); border-radius: var(--radius-sm); font-size: var(--fs-sm); }
.bhv-ctx small { color: var(--secondary); margin-right: var(--space-2); }
.bhv-ul, .bhv-actions { margin: 0; padding-left: 20px; display: grid; gap: var(--space-3); line-height: 1.65; font-size: var(--fs-md); }
.bhv-actions p { margin: 0; }
.bhv-better { color: var(--primary); }
.bhv-boundary p { margin: 0; font-size: var(--fs-sm); color: var(--secondary); line-height: 1.65; }
</style>
