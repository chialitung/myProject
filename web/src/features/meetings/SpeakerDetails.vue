<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { apiClient, createUuid } from '../../api/client';
import type { Stakeholder } from '../../api/types';
import { UiButton, UiInput, UiSelect, UiTextarea } from '../../components/ui';
import { useWorkspaceStore } from '../../stores/workspace';
import { connection, type Person } from './recorder';

const props = defineProps<{ id: string; number: number; person?: Person }>();
const emit = defineEmits<{ saved: [person: Person]; cancel: []; saving: [boolean] }>();
const workspace = useWorkspaceStore();
const request = connection();
const draft = ref<Person>(props.person ? {...props.person} : {name:'', role:'', org:'', note:'', stakeholder_id:null});
const busy = ref(false);
const loading = ref(false);
const error = ref('');
const email = ref('');
const create = ref(false);
const contacts = ref<Stakeholder[]>([]);
const options = computed(() => {
  const list = contacts.value.map(s => ({
    value: s.id, selectedLabel: s.name,
    label: [s.name, s.role, s.email, '#' + s.id].filter(Boolean).join(' · '),
  }));
  if (draft.value.stakeholder_id && !list.some(s => s.value === draft.value.stakeholder_id)) {
    const name = draft.value.stakeholder_name || draft.value.name;
    list.unshift({value:draft.value.stakeholder_id, selectedLabel:name, label:name + '（当前列表不可用）'});
  }
  return [{value:0,label:'仅本场使用'}, ...list];
});
async function loadContacts() {
  loading.value = true;
  try { contacts.value = (await apiClient.get<Stakeholder[]>('/stakeholders')).data; }
  catch { error.value = '干系人列表加载失败，可先保存本场资料。'; }
  finally { loading.value = false; }
}
onMounted(loadContacts);
function link(id: number) {
  const s = contacts.value.find(c => c.id === id);
  draft.value.stakeholder_id = s?.id ?? null;
  draft.value.stakeholder_name = s?.name;
  if (s) {
    draft.value.name = s.name;
    draft.value.role = s.role || '';
  }
}
let key = '';
let payload = '';
async function save() {
  if (busy.value) return;
  error.value = '';
  let created = false;
  const p = draft.value;
  if (p.name.length > 100 || p.role.length > 120 || p.org.length > 160 || p.note.length > 1000) {
    error.value = '姓名、角色、单位和备注分别最多 100、120、160 和 1000 字。';
    return;
  }
  if (create.value && !p.name.trim()) { error.value = '新建干系人需要填写姓名。'; return; }
  busy.value = true;
  emit('saving', true);
  try {
    if (create.value) {
      const body = {name:p.name.trim(), role:p.role.trim(), email:email.value.trim(), enabled:true};
      if (payload !== JSON.stringify(body)) {
        payload = JSON.stringify(body);
        key = createUuid();
      }
      const res = await apiClient.post<Stakeholder>('/stakeholders', body, {idempotencyKey:key});
      created = true;
      contacts.value = [...contacts.value.filter(c => c.id !== res.data.id), res.data];
      workspace.stakeholders = contacts.value;
      workspace.applyRevision(res.revision ?? 0);
      link(res.data.id);
      create.value = false;
    }
    const profile = await request<Person>('/'+props.id+'/people/'+props.number, p);
    emit('saved', profile);
  } catch (e) {
    error.value = (created ? '干系人已新建，关联未完成，请重试保存。' : '') + (e instanceof Error ? e.message : '保存失败');
  } finally {
    busy.value = false;
    emit('saving', false);
  }
}
</script>

<template>
  <form @submit.prevent="save">
    <div class="line">
      <h3>说话人 {{ number }} 的资料</h3>
      <UiButton variant="ghost" :disabled="busy" @click="create=!create">{{ create ? '返回选择已有干系人' : '新建干系人' }}</UiButton>
    </div>
    <UiSelect v-if="!create" label="关联干系人" :options="options" :model-value="draft.stakeholder_id || 0" :disabled="busy || loading" @update:model-value="link(Number($event))" />
    <div class="fields">
      <UiInput v-model="draft.name" label="姓名" :disabled="busy" />
      <UiInput v-model="draft.role" label="角色或职务" :disabled="busy" />
      <UiInput v-model="draft.org" label="单位或部门" :disabled="busy" />
      <UiInput v-if="create" v-model="email" label="邮箱（可选）" type="email" :disabled="busy" />
    </div>
    <UiTextarea v-model="draft.note" label="本场备注（随转录稿导出）" :rows="2" :disabled="busy" />
    <small v-if="create">姓名、角色和邮箱会写入项目干系人库。单位和备注仅用于本场会议。</small>
    <small v-else>修改本场资料不会改动项目干系人档案。</small>
    <div v-if="error" role="alert">{{ error }}</div>
    <div class="line">
      <UiButton type="submit" :loading="busy">{{ create ? '新建并关联' : '保存资料' }}</UiButton>
      <UiButton variant="secondary" :disabled="busy" @click="emit('cancel')">取消</UiButton>
    </div>
  </form>
</template>

<style scoped>
form { display:grid; grid-template-columns:minmax(0,1fr); gap:var(--space-3); border-top:1px solid var(--line); padding-top:var(--space-3); }
.line { display:flex; flex-wrap:wrap; align-items:center; gap:var(--space-2); }
h3 { margin:0 auto 0 0; font-size:var(--fs-md); }
.fields { display:grid; gap:var(--space-3); grid-template-columns:repeat(auto-fit,minmax(min(210px,100%),1fr)); }
small { color:var(--secondary); }
[role=alert] { color:var(--danger); }
</style>
