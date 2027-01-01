<script setup lang="ts">
import {computed, ref} from 'vue';
import {UiButton, UiInput, UiSelect} from '../../components/ui';
import {percent} from './audioImport';
import {clock, type RecordInfo} from './recorder';

const props = defineProps<{items: RecordInfo[]; selected?: string; loading: boolean; error: string; locked: boolean}>();
defineEmits<{choose:[id:string]; refresh:[]}>();
const query = ref('');
const date = ref('');
const order = ref('desc');
const rows = computed(() => props.items.filter(item => {
  const when = new Date(item.created);
  const day = new Date(when.getTime()-when.getTimezoneOffset()*60000).toISOString().slice(0,10);
  return (!date.value || day === date.value) && item.title.toLowerCase().includes(query.value.trim().toLowerCase());
}).sort((a,b) => (order.value === 'desc' ? -1 : 1)*(a.created-b.created)));
function state(item: RecordInfo) {
  const imported=item.source==='import';
  if (item.active) return imported ? '正在转写 '+percent(item.recognized || 0,item.length)+'%' : '正在录制';
  const audio = item.audio_state==='removed' ? '录音已删除' : item.audio_state==='missing' ? '录音缺失' : '';
  const text = item.pending ? (imported ? '待继续转写 '+percent(item.recognized || 0,item.length)+'%' : '尾段待补转') : item.has_turns ? '已有转写' : '未识别到发言';
  const analysis = item.analysis==='running' ? '分析中' : item.analysis==='failed' ? '分析失败'
    : item.analysis==='done' ? '已分析' : item.has_turns ? '未分析' : '';
  return [imported ? '导入录音' : !item.finished && '已中断',audio,text,analysis].filter(Boolean).join(' · ');
}
</script>
<template>
  <aside aria-label="历史会议列表">
    <div class="row"><h2>共 {{rows.length}} 场</h2><UiButton size="sm" variant="ghost" :loading="loading" @click="$emit('refresh')">刷新</UiButton></div>
    <template v-if="items.length">
      <UiInput v-model="query" label="搜索会议" placeholder="输入会议名称" />
      <UiInput v-model="date" type="date" label="会议日期" />
      <UiSelect v-model="order" label="时间排序" :options="[{value:'desc',label:'最新在前'},{value:'asc',label:'最早在前'}]" />
      <UiButton v-if="date || query" size="sm" variant="ghost" @click="date='';query=''">清除筛选</UiButton>
    </template>
    <p v-if="error" role="alert">{{error}} <UiButton variant="secondary" @click="$emit('refresh')">重试</UiButton></p>
    <small v-else-if="loading && !items.length" role="status">正在读取历史会议…</small>
    <small v-else-if="!loading && !rows.length">{{items.length ? '没有符合条件的会议' : '暂无历史会议，录制结束后可在这里查看。'}}</small>
    <small v-if="selected && (date || query) && !rows.some(row=>row.id===selected)">当前会议不在筛选结果中。</small>
    <div class="records">
      <button v-for="item in rows" :key="item.id" type="button" class="record" :aria-current="selected===item.id ? 'true' : undefined"
        :disabled="locked || item.active" @click="$emit('choose',item.id)">
        <b>{{item.title}}</b>
        <small>{{item.time_is_import ? '导入于 ' : ''}}{{new Date(item.created).toLocaleString('zh-CN',{month:'numeric',day:'numeric',year:'numeric',hour:'2-digit',minute:'2-digit'})}} · {{clock(item.length)}}</small>
        <small>{{state(item)}}</small>
      </button>
    </div>
  </aside>
</template>
<style scoped>
aside{display:flex;flex-direction:column;gap:var(--space-5);min-width:0}
.row{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap}
h2{font-size:var(--fs-lg);margin:0}
.records{margin-top:var(--space-3)}
.record{display:grid;gap:4px;width:100%;text-align:left;background:none;cursor:pointer;color:var(--text);border:0;border-top:1px solid var(--line);padding:var(--space-5) var(--space-3);font:inherit;overflow-wrap:anywhere}
.record:hover,.record[aria-current]{background:var(--bg)}
.record[aria-current]{color:var(--primary)}
.record:focus-visible{outline:2px solid var(--primary);outline-offset:-2px}
.record:disabled{cursor:default}
small{font-size:var(--fs-sm);color:var(--secondary)}
p{color:var(--danger)}
</style>
