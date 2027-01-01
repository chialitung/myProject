<script setup lang="ts">
import { UiButton } from '../../components/ui';
import { clock, type Turn } from './recorder';

const props = defineProps<{
  refs: number[];
  turns: Turn[];
  label: (n: number) => string;
}>();
defineEmits<{ replay: [turn: Turn] }>();

function turnOf(id: number): Turn | undefined {
  return props.turns[id - 1];
}
</script>

<template>
  <details class="mv2-ev" :data-refs="refs.join(',')">
    <summary>原话依据 · {{ refs.length }} 段</summary>
    <p v-if="!refs.length" class="mv2-ev-empty">手工添加或尚未绑定原话依据，请人工核对。</p>
    <blockquote v-for="id in refs" :key="id" class="mv2-ev-item">
      <template v-if="turnOf(id)">
        <div class="mv2-ev-head">
          <small>第 {{ id }} 段 · {{ clock(turnOf(id)!.start) }} · {{ label(turnOf(id)!.speaker) }}</small>
          <UiButton
            v-if="turnOf(id)!.start >= 0"
            size="sm"
            variant="ghost"
            :data-replay-id="id"
            @click="$emit('replay', turnOf(id)!)"
          >回听</UiButton>
        </div>
        <p>{{ turnOf(id)!.text }}</p>
      </template>
      <small v-else>第 {{ id }} 段原话已不在当前转录中</small>
    </blockquote>
  </details>
</template>

<style scoped>
.mv2-ev { margin-top: var(--space-2); }
.mv2-ev summary { cursor: pointer; color: var(--primary); font-size: var(--fs-sm); width: fit-content; }
.mv2-ev-item { margin: var(--space-2) 0 0; padding: var(--space-3); background: var(--bg); border-radius: var(--radius-sm); border-left: 3px solid var(--line); }
.mv2-ev-item p { margin: var(--space-1) 0 0; font-size: var(--fs-sm); line-height: 1.65; }
.mv2-ev-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); }
.mv2-ev-head small, .mv2-ev-empty { color: var(--secondary); font-size: var(--fs-sm); }
</style>
