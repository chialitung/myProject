<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import type { Editor as TiptapEditor } from '@tiptap/core';
import { apiClient } from '../../api/client';
import { useHomeBoardStore } from '../../stores/homeBoard';
import {
  looksLikeMarkdown, markdownFromDoc, toEditorHtml, type MdDocNode,
} from '../../components/record/richTextUtils';
import {
  buildMentionInsertText, extractMentionToken, filterMentionCandidates, findMentionSpans,
  mentionButtonInsertText, sortedMentionNames, type MentionPerson,
} from './mentions';

const props = withDefaults(defineProps<{
  id: string;
  label: string;
  modelValue?: string | null;
  kind?: 'title' | 'markdown' | 'contact';
  rows?: number;
  placeholder?: string;
  required?: boolean;
  ai?: string;
  canRestore?: boolean;
  error?: string;
  errorKey?: string;
  toolbar?: boolean;
}>(), {
  modelValue: '',
  kind: 'markdown',
  rows: 6,
  placeholder: '',
  required: false,
  ai: '',
  canRestore: false,
  error: '',
  errorKey: '',
  toolbar: true,
});

const emit = defineEmits<{
  'update:modelValue': [value: string];
  aiClick: [field: string];
  restore: [];
}>();

const store = useHomeBoardStore();
const taRef = ref<HTMLTextAreaElement | null>(null);
const editorHostRef = ref<HTMLElement | null>(null);
const mentionListRef = ref<HTMLElement | null>(null);
const editorInstance = shallowRef<TiptapEditor | null>(null);
const editorVersion = ref(0);
const mdLoadError = ref('');
const contactOpen = ref(false);

const mentionOpen = ref(false);
const mentionItems = ref<MentionPerson[]>([]);
const mentionIndex = ref(-1);
const mentionStatus = ref<'loading' | 'ready' | 'error'>('ready');
const mentionPeople = ref<MentionPerson[] | null>(null);
const extraHighlightPeople = ref<MentionPerson[]>([]);
const mentionListId = computed(() => `${props.id}-mentions`);
const mentionEmptyText = computed(() => {
  if (mentionStatus.value === 'error') return '名单读取失败，请重新输入 @ 重试';
  if (mentionStatus.value === 'loading' || !mentionPeople.value) return '正在载入…';
  if (!mentionPeople.value.length) return '名单为空，可先填写姓名';
  return '没有匹配项，请在配置中心维护联系人';
});
const highlightNames = computed(() => sortedMentionNames([
  ...(store.board?.stakeholders || []),
  ...extraHighlightPeople.value,
]));

let mentionTrigger: { start: number; end: number; query: string } | null = null;
let insertingMention = false;
let composing = false;

const editorRows = computed(() => Math.min(Math.max(1, props.rows), 5));
const errorId = computed(() => `${props.id}-err`);
const contactOptions = computed(() => {
  const q = (props.modelValue || '').trim().toLowerCase();
  return (store.board?.stakeholders || [])
    .filter((p) => p.active !== false && p.enabled !== 0)
    .filter((p) => !q || p.name.toLowerCase().includes(q) || (p.role || '').toLowerCase().includes(q))
    .slice(0, 12);
});

const isBold = computed(() => { void editorVersion.value; return editorInstance.value?.isActive('bold') ?? false; });
const isBullet = computed(() => { void editorVersion.value; return editorInstance.value?.isActive('bulletList') ?? false; });
const isOrdered = computed(() => { void editorVersion.value; return editorInstance.value?.isActive('orderedList') ?? false; });

let disposed = false;
let lastEmitted = props.modelValue || '';
let baseDocJson = '';
let baseMarkdown = props.modelValue || '';

function onInput(e: Event) {
  emit('update:modelValue', (e.target as HTMLTextAreaElement | HTMLInputElement).value);
}

function onContactBlur() {
  setTimeout(() => { contactOpen.value = false; }, 120);
}

function flushMd() {
  const editor = editorInstance.value;
  if (!editor) return;
  const docJson = JSON.stringify(editor.getJSON());
  const value = docJson === baseDocJson ? baseMarkdown : (editor.isEmpty ? '' : markdownFromDoc(editor.getJSON() as MdDocNode));
  lastEmitted = value;
  baseDocJson = docJson;
  baseMarkdown = value;
  emit('update:modelValue', value);
}

function syncMentionAria() {
  const editor = editorInstance.value;
  if (!editor) return;
  const dom = editor.view.dom;
  dom.setAttribute('aria-controls', mentionListId.value);
  dom.setAttribute('aria-autocomplete', 'list');
  dom.setAttribute('aria-expanded', mentionOpen.value ? 'true' : 'false');
  if (mentionOpen.value && mentionIndex.value >= 0 && mentionItems.value[mentionIndex.value]) {
    dom.setAttribute('aria-activedescendant', `${mentionListId.value}-${mentionIndex.value}`);
  } else {
    dom.removeAttribute('aria-activedescendant');
  }
}

function syncEditorAttrs() {
  const editor = editorInstance.value;
  if (!editor) return;
  const dom = editor.view.dom;
  dom.id = props.id;
  dom.setAttribute('aria-label', props.label);
  dom.setAttribute('aria-required', props.required ? 'true' : 'false');
  dom.setAttribute('aria-invalid', props.error ? 'true' : 'false');
  if (props.error) dom.setAttribute('aria-describedby', errorId.value);
  else dom.removeAttribute('aria-describedby');
  dom.setAttribute('data-placeholder', props.placeholder);
  dom.style.setProperty('--editor-rows', String(editorRows.value));
  dom.classList.toggle('empty', editor.isEmpty);
  syncMentionAria();
}

function closeMention() {
  mentionOpen.value = false;
  mentionIndex.value = -1;
  mentionItems.value = [];
  mentionPeople.value = null;
  mentionTrigger = null;
  syncMentionAria();
}

function selectMentionOption(index: number) {
  mentionIndex.value = index;
  syncMentionAria();
  nextTick(() => {
    mentionListRef.value?.querySelector(`#${CSS.escape(`${mentionListId.value}-${index}`)}`)?.scrollIntoView({ block: 'nearest' });
  });
}

function refreshMentionMatches() {
  const matches = filterMentionCandidates(mentionPeople.value, mentionTrigger?.query || '');
  mentionItems.value = matches;
  mentionOpen.value = true;
  if (matches.length) selectMentionOption(0);
  else {
    mentionIndex.value = -1;
    syncMentionAria();
  }
}

function currentMentionToken() {
  const editor = editorInstance.value;
  if (!editor) return null;
  const { selection } = editor.state;
  if (!selection.empty) return null;
  const $from = selection.$from;
  if ($from.parent.type.spec.code || $from.marks().some((m) => m.type.name === 'code')) return null;
  const before = $from.parent.textBetween(0, $from.parentOffset, '\n', '\n');
  const token = extractMentionToken(before);
  if (!token) return null;
  return { start: selection.from - token.length, end: selection.from, query: token.query };
}

function refreshMentionDecorations() {
  const editor = editorInstance.value;
  if (editor) editor.view.dispatch(editor.state.tr.setMeta('mentionRefresh', true));
}

async function loadMentionPeople() {
  mentionStatus.value = 'loading';
  mentionPeople.value = null;
  refreshMentionMatches();
  try {
    const res = await apiClient.get<MentionPerson[]>('/stakeholders');
    const list = Array.isArray(res.data) ? res.data : [];
    mentionPeople.value = list;
    extraHighlightPeople.value = list;
    mentionStatus.value = 'ready';
    refreshMentionDecorations();
    if (mentionOpen.value && mentionTrigger) refreshMentionMatches();
  } catch {
    mentionPeople.value = null;
    mentionStatus.value = 'error';
    if (mentionOpen.value) {
      mentionItems.value = [];
      mentionIndex.value = -1;
      syncMentionAria();
    }
  }
}

function openFreshMention(token: { start: number; end: number; query: string }) {
  mentionTrigger = token;
  mentionOpen.value = true;
  mentionIndex.value = -1;
  mentionItems.value = [];
  void loadMentionPeople();
  syncMentionAria();
}

function suggestMention(inputData = '') {
  if (insertingMention || composing) return;
  const next = currentMentionToken();
  if (!next) {
    if (mentionOpen.value) closeMention();
    return;
  }
  if (mentionOpen.value) {
    if (mentionTrigger && mentionTrigger.start !== next.start) openFreshMention(next);
    else {
      mentionTrigger = next;
      refreshMentionMatches();
    }
    return;
  }
  if (!next.query || /[@＠]/.test(inputData)) openFreshMention(next);
}

function chooseMention(person: MentionPerson) {
  const editor = editorInstance.value;
  if (!editor) return;
  const current = currentMentionToken();
  if (!current || !mentionTrigger || current.start !== mentionTrigger.start || current.end !== mentionTrigger.end) {
    closeMention();
    return;
  }
  const { $from } = editor.state.selection;
  const suffix = $from.parent.textBetween($from.parentOffset, $from.parent.content.size);
  const text = buildMentionInsertText(person.name, suffix);
  closeMention();
  insertingMention = true;
  try {
    editor.view.focus();
    editor.view.dispatch(editor.state.tr.insertText(text, current.start, current.end));
  } finally {
    insertingMention = false;
  }
}

function insertMarkdownAtSelection(view: { state: { selection: { from: number; to: number } }; posAtDOM(node: Node, offset: number): number }, text: string): boolean {
  const editor = editorInstance.value;
  if (!editor) return false;
  let from = view.state.selection.from;
  let to = view.state.selection.to;
  let coversAll = false;
  const domSel = window.getSelection();
  if (domSel && domSel.rangeCount > 0 && domSel.anchorNode && editor.view.dom.contains(domSel.anchorNode)) {
    const selText = domSel.toString().replace(/\s+/g, '');
    if (selText && selText === editor.state.doc.textContent.replace(/\s+/g, '')) {
      coversAll = true;
    }
    if (!domSel.isCollapsed) {
      try {
        const range = domSel.getRangeAt(0);
        const a = view.posAtDOM(range.startContainer, range.startOffset);
        const b = view.posAtDOM(range.endContainer, range.endOffset);
        from = Math.min(a, b);
        to = Math.max(a, b);
      } catch {
        // fall back to editor selection
      }
    }
  }
  const html = toEditorHtml(text, 'markdown');
  if (coversAll || (from <= 1 && to >= editor.state.doc.content.size - 1)) {
    editor.commands.setContent(html, true);
    return true;
  }
  editor.chain().deleteRange({ from, to }).insertContent(html).run();
  return true;
}

onMounted(async () => {
  if (props.kind !== 'markdown') return;
  try {
    const [{ Editor, Extension }, starterKitMod, linkMod, pmState, pmView] = await Promise.all([
      import('@tiptap/vue-3'),
      import('@tiptap/starter-kit'),
      import('@tiptap/extension-link'),
      import('@tiptap/pm/state'),
      import('@tiptap/pm/view'),
    ]);
    if (disposed || !editorHostRef.value) return;
    const StarterKit = starterKitMod.default ?? starterKitMod.StarterKit;
    const Link = linkMod.default ?? linkMod.Link;

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const buildMentionDecorations = (state: any) => {
      const names = highlightNames.value;
      if (!names.length) return pmView.DecorationSet.empty;
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const decos: any[] = [];
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      state.doc.descendants((node: any, pos: number) => {
        if (!node.isText || !node.text || !node.text.includes('@')) return;
        if (state.doc.resolve(pos).parent.type.spec.code) return;
        if (node.marks?.some((m: { type: { name: string } }) => m.type.name === 'code' || m.type.name === 'link')) return;
        for (const span of findMentionSpans(node.text, names)) {
          decos.push(pmView.Decoration.inline(pos + span.start, pos + span.end, { class: 'stakeholder-mention' }));
        }
      });
      return pmView.DecorationSet.create(state.doc, decos);
    };

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const mentionPlugin: any = new pmState.Plugin({
      state: {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        init: (_cfg: unknown, state: any) => buildMentionDecorations(state),
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        apply: (tr: any, value: unknown, _old: unknown, newState: any) =>
          (tr.docChanged || tr.getMeta('mentionRefresh')) ? buildMentionDecorations(newState) : value,
      },
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      props: {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        decorations(state: any) { return mentionPlugin.getState(state); },
      },
    });
    const mentionExtension = Extension.create({
      name: 'boardMentionHighlight',
      addProseMirrorPlugins() { return [mentionPlugin]; },
    });

    const instance = new Editor({
      element: editorHostRef.value,
      injectCSS: false,
      extensions: [StarterKit, Link.configure({ openOnClick: false }), mentionExtension],
      content: toEditorHtml(props.modelValue || '', 'markdown'),
      editorProps: {
        attributes: {
          id: props.id,
          class: 'md-content rich-input v1-md-prose',
          role: 'textbox',
          'aria-label': props.label,
          'aria-multiline': 'true',
          'aria-description': '输入 @ 提及联系人，用上下键选择，回车插入，Esc 关闭',
        },
        handleDOMEvents: {
          beforeinput(view, event) {
            const inputEvent = event as InputEvent;
            if (view.composing || inputEvent.isComposing || inputEvent.inputType !== 'insertText') return false;
            const text = inputEvent.data || '';
            if (!looksLikeMarkdown(text)) return false;
            event.preventDefault();
            return insertMarkdownAtSelection(view, text);
          },
          click() {
            closeMention();
            return false;
          },
          blur() {
            closeMention();
            return false;
          },
          compositionstart() {
            composing = true;
            closeMention();
            return false;
          },
          compositionend() {
            composing = false;
            return false;
          },
        },
        handleKeyDown(_view, event) {
          if (event.isComposing || event.keyCode === 229 || !mentionOpen.value) return false;
          if (!['Escape', 'Enter', 'ArrowDown', 'ArrowUp'].includes(event.key)) return false;
          if (event.key !== 'Escape' && !mentionItems.value.length) {
            closeMention();
            return false;
          }
          event.preventDefault();
          if (event.key === 'Escape') {
            event.stopPropagation();
            closeMention();
            return true;
          }
          const len = mentionItems.value.length;
          if (event.key === 'Enter') {
            const person = mentionItems.value[Math.max(0, mentionIndex.value)];
            if (person) chooseMention(person);
            return true;
          }
          selectMentionOption(event.key === 'ArrowDown'
            ? (mentionIndex.value + 1) % len
            : (mentionIndex.value <= 0 ? len - 1 : mentionIndex.value - 1));
          return true;
        },
        handlePaste: (_view, event) => {
          const plain = event.clipboardData?.getData('text/plain') || '';
          if (!looksLikeMarkdown(plain)) return false;
          const editor = editorInstance.value;
          if (!editor) return false;
          event.preventDefault();
          editor.chain().focus().insertContent(toEditorHtml(plain, 'markdown')).run();
          return true;
        },
      },
      onTransaction: () => {
        editorVersion.value += 1;
        syncEditorAttrs();
      },
      onUpdate: ({ transaction }) => {
        flushMd();
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const inputData = transaction.steps.map((step: any) => step.slice?.content.textBetween(0, step.slice.content.size) || '').join('');
        suggestMention(inputData);
      },
      onSelectionUpdate: () => {
        const editor = editorInstance.value;
        if (!editor || !mentionOpen.value || !mentionTrigger) return;
        const { selection } = editor.state;
        if (!selection.empty || selection.from < mentionTrigger.start || selection.from > mentionTrigger.end + 1) closeMention();
      },
    });
    baseDocJson = JSON.stringify(instance.getJSON());
    baseMarkdown = props.modelValue || '';
    lastEmitted = baseMarkdown;
    editorInstance.value = instance;
    syncEditorAttrs();
  } catch {
    mdLoadError.value = '编辑器加载失败';
  }
});

watch(
  () => props.modelValue,
  (next) => {
    const editor = editorInstance.value;
    const value = next || '';
    if (!editor || value === lastEmitted) return;
    const html = toEditorHtml(value, 'markdown');
    if (html !== editor.getHTML()) editor.commands.setContent(html, false);
    baseDocJson = JSON.stringify(editor.getJSON());
    baseMarkdown = value;
    lastEmitted = value;
    syncEditorAttrs();
  },
);

watch([editorRows, () => props.id, () => props.label, () => props.required, () => props.error, () => props.placeholder], syncEditorAttrs);

onBeforeUnmount(() => {
  disposed = true;
  editorInstance.value?.destroy();
  editorInstance.value = null;
});

function focusEditor() {
  editorInstance.value?.commands.focus();
}

function formatRich(action: 'mention' | 'bold' | 'bullet' | 'ordered') {
  const editor = editorInstance.value;
  if (!editor) return;
  if (action === 'mention') {
    const sel = editor.state.selection;
    const beforeChar = editor.state.doc.textBetween(Math.max(0, sel.from - 1), sel.from);
    const insert = mentionButtonInsertText(beforeChar);
    editor.view.focus();
    editor.view.dispatch(editor.state.tr.insertText(insert, sel.from, sel.to));
    suggestMention(insert);
    return;
  }
  const chain = editor.chain().focus();
  if (action === 'bold') chain.toggleBold().run();
  else if (action === 'bullet') chain.toggleBulletList().run();
  else chain.toggleOrderedList().run();
}
</script>

<template>
  <div v-if="kind === 'title'" class="field md-field" data-md-title>
    <div v-if="ai" class="md-field-head">
      <label :for="id">{{ label }}<template v-if="required"> <b class="req">*</b></template></label>
      <span class="md-field-ai">
        <button type="button" class="ai-wand" data-ai-tip="AI优化与审查" :data-ai-field="ai" :data-ai-label="label" :aria-label="'AI优化与审查' + label + '，发送至 DeepSeek，按量计费'" @click="emit('aiClick', ai)"></button>
        <button v-if="canRestore" type="button" class="ai-restore-btn" :data-ai-restore="ai" :title="'恢复原文：' + label" :aria-label="'恢复原文：' + label" @click="emit('restore')">↶</button>
      </span>
    </div>
    <label v-else :for="id">{{ label }}<template v-if="required"> <b class="req">*</b></template></label>
    <textarea
      :id="id"
      ref="taRef"
      class="rich-input md-content"
      :value="modelValue || ''"
      :placeholder="placeholder"
      rows="1"
      :aria-required="required ? 'true' : undefined"
      :aria-invalid="error ? 'true' : undefined"
      :aria-describedby="error ? errorId : undefined"
      :style="{ '--editor-rows': 1 }"
      @input="onInput"
    ></textarea>
    <div v-if="error" :id="errorId" class="field-err" role="alert" :data-record-error="errorKey || id">{{ error }}</div>
  </div>

  <div v-else-if="kind === 'contact'" class="field md-field" data-md-contact>
    <label :for="id">{{ label }}<template v-if="required"> <b class="req">*</b></template></label>
    <input
      type="text"
      :id="id"
      :value="modelValue || ''"
      placeholder="搜索英文姓名或职责"
      role="combobox"
      autocomplete="off"
      aria-autocomplete="list"
      :aria-expanded="contactOpen && contactOptions.length > 0"
      :aria-controls="id + '-people'"
      :aria-required="required ? 'true' : undefined"
      :aria-invalid="error ? 'true' : undefined"
      :aria-describedby="error ? errorId : undefined"
      @input="onInput($event); contactOpen = true"
      @focus="contactOpen = true"
      @blur="onContactBlur"
    />
    <div class="contact-options" role="listbox" aria-label="项目联系人" :id="id + '-people'" v-show="contactOpen && contactOptions.length > 0">
      <div v-for="p in contactOptions" :key="p.name" role="option" aria-selected="false" @mousedown.prevent="emit('update:modelValue', p.name); contactOpen = false">
        <span>{{ p.name }}</span><small v-if="p.role">{{ p.role }}</small>
      </div>
    </div>
    <div v-if="error" :id="errorId" class="field-err" role="alert" :data-record-error="errorKey || id">{{ error }}</div>
  </div>

  <div v-else class="field md-field v1-md-field" data-md-field>
    <div v-if="ai" class="md-field-head">
      <label :for="id" @click.prevent="focusEditor">{{ label }}<template v-if="required"> <b class="req">*</b></template></label>
      <span class="md-field-ai">
        <button type="button" class="ai-wand" data-ai-tip="AI优化与审查" :data-ai-field="ai" :data-ai-label="label" :aria-label="'AI优化与审查' + label + '，发送至 DeepSeek，按量计费'" @click="emit('aiClick', ai)"></button>
        <button v-if="canRestore" type="button" class="ai-restore-btn" :data-ai-restore="ai" :title="'恢复原文：' + label" :aria-label="'恢复原文：' + label" @click="emit('restore')">↶</button>
      </span>
    </div>
    <label v-else :for="id" @click.prevent="focusEditor">{{ label }}<template v-if="required"> <b class="req">*</b></template></label>
    <div ref="editorHostRef" class="v1-md-editor-host"></div>
    <div v-if="mentionOpen" :id="mentionListId" ref="mentionListRef" class="contact-options mention-options" role="listbox" aria-label="提及项目联系人">
      <template v-if="mentionItems.length">
        <div v-for="(p, i) in mentionItems" :key="`${p.id ?? p.name}-${i}`" :id="`${mentionListId}-${i}`" role="option" :aria-selected="i === mentionIndex" @mousedown.prevent @click="chooseMention(p)">
          <strong>{{ p.name }}</strong><small>{{ p.role || '' }}</small>
        </div>
      </template>
      <div v-else class="mention-empty">{{ mentionEmptyText }}</div>
    </div>
    <div v-if="toolbar" class="rich-tools" role="group" :aria-label="label + '格式'">
      <button type="button" title="提及联系人" aria-label="提及联系人" data-mention-add :disabled="!editorInstance" @mousedown.prevent @click="formatRich('mention')">@</button>
      <button type="button" data-md="bold" title="加粗（Ctrl / ⌘ + B）" aria-label="加粗" :aria-pressed="isBold" :disabled="!editorInstance" @mousedown.prevent @click="formatRich('bold')">B</button>
      <button type="button" data-md="bullet" title="项目符号列表" aria-label="项目符号列表" :aria-pressed="isBullet" :disabled="!editorInstance" @mousedown.prevent @click="formatRich('bullet')">• 列表</button>
      <button type="button" data-md="ordered" title="编号列表" aria-label="编号列表" :aria-pressed="isOrdered" :disabled="!editorInstance" @mousedown.prevent @click="formatRich('ordered')">1. 列表</button>
    </div>
    <div v-if="mdLoadError" class="field-err" role="alert">{{ mdLoadError }}</div>
    <div v-if="error" :id="errorId" class="field-err" role="alert" :data-record-error="errorKey || id">{{ error }}</div>
  </div>
</template>

<style scoped>
.ai-restore-btn {
  min-width: 28px; height: 28px; padding: 0; border: 1px solid var(--line); border-radius: 6px;
  background: transparent; color: var(--primary); cursor: pointer; font-size: 15px; line-height: 1;
}
.ai-restore-btn:hover { background: var(--theme-accent-soft, rgba(0, 0, 0, 0.04)); }
.v1-md-editor-host :deep(.ProseMirror) { white-space: pre-wrap; }
.v1-md-editor-host :deep(.ProseMirror.empty::before) {
  content: attr(data-placeholder);
  float: left;
  height: 0;
  color: var(--text-3, var(--muted, #8a94a6));
  pointer-events: none;
}
.v1-md-editor-host :deep(.ProseMirror p) { margin: .45em 0; }
.v1-md-editor-host :deep(.ProseMirror > :first-child) { margin-top: 0; }
.v1-md-editor-host :deep(.ProseMirror > :last-child) { margin-bottom: 0; }
.mention-empty { padding: 7px 9px; color: var(--text-2, var(--muted)); }
</style>
