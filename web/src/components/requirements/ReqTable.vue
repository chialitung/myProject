<script setup lang="ts">
import type { RequirementItem } from '../../api/requirements';

const props = defineProps<{
  rows: RequirementItem[];
  selectedIds: Set<string>;
  moduleName: (id: number | null | undefined) => string;
  statusLabel: (status: string) => string;
}>();

const emit = defineEmits<{
  open: [item: RequirementItem];
  toggle: [id: string];
}>();
</script>

<template>
  <table>
    <thead>
      <tr><th>需求标题</th><th>所属模块</th><th>状态</th><th>目标版本</th><th>提出人</th><th>提出日期</th></tr>
    </thead>
    <tbody>
      <tr v-for="it in rows" :key="it.id" class="req-item" :data-id="it.id" :data-req-id="it.id" @click="emit('open', it)">
        <td>
          <div class="item-title">
            <input
              type="checkbox"
              data-select="true"
              :checked="props.selectedIds.has(it.id)"
              :aria-label="'选择需求 ' + it.title"
              @click.stop
              @change="emit('toggle', it.id)"
            >
            <button type="button" class="req-title-btn" @click.stop="emit('open', it)">{{ it.title }}</button>
          </div>
        </td>
        <td>{{ moduleName(it.module_id) }}</td>
        <td><span class="badge" :class="it.status">{{ statusLabel(it.status) }}</span></td>
        <td>{{ it.version || '—' }}</td>
        <td>{{ it.requester || '—' }}</td>
        <td>{{ (it.proposed_at || '').slice(0, 10) }}</td>
      </tr>
    </tbody>
  </table>
</template>
