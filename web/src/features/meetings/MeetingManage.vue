<script setup lang="ts">
import {computed,nextTick,ref} from 'vue';
import {UiButton, UiDialog, UiDropdownMenu, UiInput, UiTextarea, UiTooltip} from '../../components/ui';
import {connection,type Meeting} from './recorder';

const props=defineProps<{item:Meeting; locked:boolean; pending:boolean; playable:boolean}>();
const emit=defineEmits<{updated:[item:Meeting]; removed:[whole:boolean]; recover:[]; busy:[value:boolean]}>();
const request=connection();
type Action='edit'|'audio'|'meeting';
const action=ref<Action>();
const name=ref('');
const note=ref('');
const saving=ref(false);
const error=ref('');
const invalid=computed(()=>!name.value.trim() || name.value.length>120 || note.value.length>4000);
const titles={edit:'编辑会议资料',audio:'仅删除录音',meeting:'删除整场会议'};
const dirty = computed(() => name.value !== props.item.title || note.value !== (props.item.note || ''));
const cancelButton = ref<InstanceType<typeof UiButton>>();
function open(){
  name.value=props.item.title;
  note.value=props.item.note || '';
  action.value='edit';
  error.value='';
}
function changeStep(kind: Action) {
  action.value = kind;
  error.value = '';
  void nextTick(() => cancelButton.value?.focus());
}
function close(){
  if (saving.value) return;
  if (action.value !== 'edit') {
    changeStep('edit');
    return;
  }
  if (dirty.value && !window.confirm('放弃未保存的会议资料？')) return;
  action.value = undefined;
}
function recover(){
  if (dirty.value && !window.confirm('放弃未保存的会议资料并继续转写？')) return;
  action.value = undefined;
  emit('recover');
}
async function submit(){
  if(!action.value || saving.value || props.locked) return;
  saving.value=true;
  emit('busy',true);
  const path='/'+props.item.id;
  const revision=props.item.revision || 0;
  try {
    if(action.value==='edit'){
      const updated=await request<Meeting>(path+'/metadata',{revision,title:name.value,note:note.value});
      emit('updated',updated);
    }else{
      await request(path+'/remove',{revision,scope:action.value,discard_tail:props.pending});
      emit('removed',action.value==='meeting');
      if (action.value==='audio' && dirty.value) {
        changeStep('edit');
        return;
      }
    }
    action.value=undefined;
  }catch(e){error.value=e instanceof Error ? e.message : '操作失败，请重试';}
  finally{saving.value=false;emit('busy',false);}
}
</script>
<template>
  <UiTooltip content="编辑" :disabled="!!action">
    <UiButton variant="ghost" size="sm" class="edit-meeting" aria-label="编辑" :disabled="locked" @click="open">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="m15 5 4 4M4 20l4.5-1L21 6.5a1.5 1.5 0 0 0 0-2l-1.5-1.5a1.5 1.5 0 0 0-2 0L5 15.5Z"/>
      </svg>
    </UiButton>
  </UiTooltip>
  <UiDialog :open="!!action" :title="action && titles[action]" :variant="action==='edit' ? 'default':'alert'" @cancel="close">
    <template v-if="action==='edit'">
      <UiInput v-model="name" label="会议名称" :disabled="saving" :error="invalid && (!name.trim() || name.length>120) ? '请输入 1 至 120 字' : false"/>
      <UiTextarea v-model="note" label="会议备注（仅本地）" :disabled="saving" :error="note.length>4000 ? '最多 4000 字' : false"/>
    </template>
    <template v-else>
      <strong>{{item.title}}</strong> · {{new Date(item.created).toLocaleString('zh-CN')}}
      <p>{{action==='audio' ? '录音将永久删除，不能再回听或复核。保留文字、标记、备注和纪要。':'录音、转写、标记、备注和纪要将永久删除。已导入项目的副本不受影响。'}}</p>
      <p v-if="!item.turns.length && playable">未识别到发言，录音可能是唯一留存的内容。</p>
      <p v-if="pending">尾段尚未转写，删除后无法补转。</p>
    </template>
    <p v-if="error" role="alert">{{error}}</p>
    <template #footer>
      <UiDropdownMenu v-if="action==='edit'" class="ui-footer-start" label="删除…" :disabled="saving" placement="top-start"
        :items="[...(playable ? [{key:'audio',label:'仅删除录音',danger:true}] : []),{key:'meeting',label:'删除整场会议',danger:true}]"
        @select="changeStep($event.key==='audio'?'audio':'meeting')"/>
      <UiButton ref="cancelButton" variant="ghost" :disabled="saving" @click="close">取消</UiButton>
      <UiButton v-if="action==='edit'" :loading="saving" :disabled="invalid" @click="submit">保存资料</UiButton>
      <template v-else>
        <UiButton v-if="pending" :disabled="saving" @click="recover">{{item.source==='import' ? '继续转写' : '立即补转'}}</UiButton>
        <UiButton variant="danger" :loading="saving" @click="submit">{{pending?'放弃补转并':'确认'}}删除{{action==='audio'?'录音':'整场会议'}}</UiButton>
      </template>
    </template>
  </UiDialog>
</template>
<style scoped>
.edit-meeting {width:28px;padding:0;color:var(--secondary)}
.ui-footer-start :deep(.ui-btn) {color:var(--danger)}
strong,p{overflow-wrap:anywhere}
[role=alert]{color:var(--danger)}
</style>
