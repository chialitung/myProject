<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Component } from 'vue';
import type { Editor as TiptapEditor } from '@tiptap/core';
import { UiButton, UiSkeleton } from '../ui';
import { looksLikeMarkdown, markdownFromDoc, normalizeLinkHref, toEditorHtml, type MdDocNode } from './richTextUtils';

const props = withDefaults(
  defineProps<{
    modelValue: string;
    readonly?: boolean;
    format?: 'html' | 'markdown';
    label?: string;
    id?: string;
    error?: string;
    errorId?: string;
  }>(),
  { readonly: false, format: 'html', label: '详情正文', id: undefined, error: '', errorId: undefined },
);

const emit = defineEmits<{ 'update:modelValue': [value: string] }>();

const editorInstance = shallowRef<TiptapEditor | null>(null);
const editorContentComp = shallowRef<Component | null>(null);
const editorVersion = ref(0);
const loadError = ref('');
const linkInputOpen = ref(false);
const linkDraft = ref('');
const linkError = ref('');
const linkInputRef = ref<HTMLInputElement | null>(null);

let lastEmitted = props.modelValue;
let baseDocJson = '';
let baseMarkdown = props.modelValue;

const isBold = computed(() => {
  void editorVersion.value;
  return editorInstance.value?.isActive('bold') ?? false;
});
const isItalic = computed(() => {
  void editorVersion.value;
  return editorInstance.value?.isActive('italic') ?? false;
});
const isBulletList = computed(() => {
  void editorVersion.value;
  return editorInstance.value?.isActive('bulletList') ?? false;
});

function serializeValue(editor: TiptapEditor): string {
  if (props.format !== 'markdown') return editor.getHTML();
  return editor.isEmpty ? '' : markdownFromDoc(editor.getJSON() as MdDocNode);
}

function flushEmit() {
  const editor = editorInstance.value;
  if (!editor || props.readonly) return;
  const docJson = JSON.stringify(editor.getJSON());
  const value = props.format === 'markdown' && baseDocJson && docJson === baseDocJson ? baseMarkdown : serializeValue(editor);
  lastEmitted = value;
  baseDocJson = docJson;
  baseMarkdown = value;
  emit('update:modelValue', value);
}

function insertMarkdownAtSelection(view: { state: { selection: { from: number; to: number } }; posAtDOM(node: Node, offset: number): number }, text: string): boolean {
  const editor = editorInstance.value;
  if (!editor || props.format !== 'markdown') return false;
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
  try {
    const [{ Editor, EditorContent }, starterKitMod, linkMod] = await Promise.all([
      import('@tiptap/vue-3'),
      import('@tiptap/starter-kit'),
      import('@tiptap/extension-link'),
    ]);
    const StarterKit = starterKitMod.default ?? starterKitMod.StarterKit;
    const Link = linkMod.default ?? linkMod.Link;
    editorContentComp.value = EditorContent as unknown as Component;
    const instance = new Editor({
      extensions: [StarterKit, Link.configure({ openOnClick: false })],
      content: toEditorHtml(props.modelValue, props.format),
      editable: !props.readonly,
      editorProps: {
        attributes: { 'aria-label': props.label, role: 'textbox', 'aria-multiline': 'true', tabindex: '0' },
        handleDOMEvents: {
          beforeinput(view, event) {
            const inputEvent = event as InputEvent;
            if (view.composing || inputEvent.isComposing || inputEvent.inputType !== 'insertText') return false;
            const text = inputEvent.data || '';
            if (!looksLikeMarkdown(text)) return false;
            event.preventDefault();
            return insertMarkdownAtSelection(view, text);
          },
        },
        handlePaste: (_view, event) => {
          if (props.format !== 'markdown') return false;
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
      },
      onUpdate: () => {
        flushEmit();
      },
      onBlur: () => {
        flushEmit();
      },
    });
    baseDocJson = JSON.stringify(instance.getJSON());
    baseMarkdown = props.modelValue;
    lastEmitted = props.modelValue;
    editorInstance.value = instance;
    syncEditorA11y();
  } catch {
    loadError.value = '编辑器加载失败';
  }
});

function syncEditorA11y() {
  const dom = editorInstance.value?.view.dom as HTMLElement | undefined;
  if (!dom) return;
  dom.setAttribute('role', 'textbox');
  dom.setAttribute('aria-multiline', 'true');
  dom.setAttribute('aria-label', props.label);
  if (props.id) dom.id = props.id;
  if (props.error) {
    dom.setAttribute('aria-invalid', 'true');
    if (props.errorId) dom.setAttribute('aria-describedby', props.errorId);
    else dom.removeAttribute('aria-describedby');
  } else {
    dom.removeAttribute('aria-invalid');
    dom.removeAttribute('aria-describedby');
  }
}

watch(
  () => [props.label, props.id, props.error, props.errorId] as const,
  () => syncEditorA11y(),
);

watch(
  () => props.modelValue,
  (next) => {
    const editor = editorInstance.value;
    const value = next ?? '';
    if (!editor || value === lastEmitted) return;
    const html = toEditorHtml(value, props.format);
    if (html !== editor.getHTML()) {
      editor.commands.setContent(html, false);
    }
    baseDocJson = JSON.stringify(editor.getJSON());
    baseMarkdown = value;
    lastEmitted = value;
  },
);

watch(
  () => props.readonly,
  (value) => {
    editorInstance.value?.setEditable(!value);
  },
);

function runCommand(fn: (editor: TiptapEditor) => void) {
  const editor = editorInstance.value;
  if (!editor || props.readonly) return;
  fn(editor);
  editorVersion.value += 1;
}

async function openLinkInput() {
  const editor = editorInstance.value;
  if (!editor || props.readonly) return;
  linkDraft.value = (editor.getAttributes('link').href as string | undefined) ?? '';
  linkError.value = '';
  linkInputOpen.value = true;
  await nextTick();
  linkInputRef.value?.focus();
}

function applyLink() {
  const editor = editorInstance.value;
  if (!editor) return;
  const trimmed = linkDraft.value.trim();
  if (!trimmed) {
    editor.chain().focus().unsetLink().run();
    linkInputOpen.value = false;
    return;
  }
  const href = normalizeLinkHref(trimmed);
  if (!href) {
    linkError.value = '链接格式无效';
    return;
  }
  editor.chain().focus().setLink({ href }).run();
  linkInputOpen.value = false;
}

onBeforeUnmount(() => {
  flushEmit();
  editorInstance.value?.destroy();
  editorInstance.value = null;
});

defineExpose({
  focus: () => {
    if (editorInstance.value) {
      editorInstance.value.commands.focus();
      (editorInstance.value.view.dom as HTMLElement).focus({ preventScroll: true });
    }
  },
  flush: flushEmit,
});
</script>

<template>
  <div class="rich-text-editor surface-card" :class="{ 'is-readonly': readonly, 'is-invalid': Boolean(error) }" data-testid="rich-text-editor">
    <div v-if="!readonly" class="rte-toolbar" role="toolbar" aria-label="富文本格式">
      <UiButton size="sm" variant="ghost" :aria-pressed="isBold" :disabled="!editorInstance" @click="runCommand((e) => e.chain().focus().toggleBold().run())">加粗</UiButton>
      <UiButton size="sm" variant="ghost" :aria-pressed="isItalic" :disabled="!editorInstance" @click="runCommand((e) => e.chain().focus().toggleItalic().run())">斜体</UiButton>
      <UiButton size="sm" variant="ghost" :aria-pressed="isBulletList" :disabled="!editorInstance" @click="runCommand((e) => e.chain().focus().toggleBulletList().run())">列表</UiButton>
      <UiButton size="sm" variant="ghost" :disabled="!editorInstance" @click="openLinkInput">链接</UiButton>
    </div>
    <div v-if="linkInputOpen && !readonly" class="rte-link-row">
      <input
        ref="linkInputRef"
        v-model="linkDraft"
        type="text"
        class="rte-link-input"
        aria-label="链接地址"
        placeholder="https://"
        @keyup.enter.prevent="applyLink"
        @keyup.esc.stop="linkInputOpen = false"
      />
      <UiButton size="sm" variant="primary" @click="applyLink">确定</UiButton>
      <UiButton size="sm" variant="ghost" @click="linkInputOpen = false">取消</UiButton>
      <span v-if="linkError" class="ui-field-error" role="alert">{{ linkError }}</span>
    </div>
    <p v-if="loadError" class="ui-field-error" role="alert">{{ loadError }}</p>
    <UiSkeleton v-else-if="!editorInstance" :lines="3" />
    <component
      :is="editorContentComp"
      v-else
      :editor="editorInstance"
      class="rte-body"
    />
  </div>
</template>

<style scoped>
.rich-text-editor { overflow: hidden; background-color: var(--surface); }
.rich-text-editor.is-invalid { border-color: var(--danger); }
.rte-toolbar { display: flex; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-2) var(--space-3); border-bottom: 1px solid var(--line); }
.rte-toolbar :deep(.ui-btn[aria-pressed="true"]) { background-color: var(--accent-soft); color: var(--primary); }
.rte-link-row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); padding: var(--space-3) var(--space-3); border-bottom: 1px solid var(--line); }
.rte-link-input { flex: 1; min-width: 180px; height: 30px; padding: 0 var(--space-4); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); }
.rte-link-input:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.rte-body { padding: var(--space-4) var(--space-5); min-height: 140px; }
.rich-text-editor :deep(.ProseMirror) { min-height: 120px; outline: none; color: var(--text); }
.rich-text-editor :deep(.ProseMirror a) { color: var(--primary); text-decoration: underline; }
</style>
