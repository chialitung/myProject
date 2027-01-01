<script setup lang="ts">
import { computed, ref } from 'vue';
import { UiButton, UiPopover, UiSelect } from '../../components/ui';

export type SummaryTierOption = {
  key: string;
  label: string;
  model: string;
  target: string;
  external: boolean;
  available: boolean;
  hint: string;
};

const props = defineProps<{
  external: boolean;
  disabled: boolean;
  repeat?: boolean;
  active?: boolean;
  tiers?: SummaryTierOption[];
  hideTierSelect?: boolean;
}>();
const selectedTier = defineModel<string>('tier', { default: '' });
const emit = defineEmits<{ confirm: [] }>();
const popup = ref<InstanceType<typeof UiPopover>>();

const activeOption = computed(() => {
  if (!props.tiers?.length) return undefined;
  return (
    props.tiers.find(t => t.key === selectedTier.value)
    || props.tiers.find(t => t.available)
    || props.tiers[0]
  );
});
const tierOptions = computed(() => (props.tiers || []).map(t => ({
  value: t.key,
  label: t.available ? t.label : `${t.label}（不可用）`,
  disabled: !t.available,
})));
const isExternal = computed(() => (activeOption.value ? activeOption.value.external : props.external));
const confirmDisabled = computed(() => props.disabled || (activeOption.value ? !activeOption.value.available : false));

function confirm() {
  popup.value?.close();
  emit('confirm');
}
</script>

<template>
  <div class="tier-confirm">
    <UiSelect
      v-if="tiers?.length && !hideTierSelect"
      v-model="selectedTier"
      label="总结档位"
      :options="tierOptions"
      :disabled="disabled"
      class="tier-select"
    />
    <UiPopover ref="popup" placement="bottom" :title="repeat ? '重新生成会议纪要与分析？' : '生成会议纪要与分析？'">
      <template #reference>
        <UiButton variant="secondary" :aria-pressed="repeat ? undefined : !!active" :disabled="disabled">
          <slot />{{ repeat ? '重新分析' : '会议纪要与分析' }}
        </UiButton>
      </template>
      <p v-if="activeOption" class="tier-hint">{{ activeOption.hint }}</p>
      <div class="confirm-actions">
        <UiButton size="sm" variant="secondary" @click="popup?.toggle()">取消</UiButton>
        <UiButton size="sm" :disabled="confirmDisabled" @click="confirm">{{ isExternal ? '同意外发并生成' : '确认生成' }}</UiButton>
      </div>
    </UiPopover>
  </div>
</template>

<style scoped>
.tier-confirm { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-2); }
.tier-select { min-width:132px; }
.tier-hint { margin:0 0 var(--space-3); color:var(--secondary); font-size:var(--fs-sm); line-height:1.6; }
.confirm-actions { display:flex; justify-content:flex-end; gap:var(--space-3); margin-top:var(--space-4); }
</style>
