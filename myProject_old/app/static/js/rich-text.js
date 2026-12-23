// The form control owns the Markdown draft. Only user edits serialize the document.
// Loading a field and saving another must leave the original Markdown byte-for-byte intact.
window.BoardText = (() => {
  const {Editor, Extension, Node, Markdown, MarkdownManager, StarterKit, TaskList, TaskItem,
    TableKit, Plugin, Decoration, DecorationSet, generateHTML, generateText} = BoardTiptap;
  const safeLink = url => /^(https?:\/\/|mailto:)/i.test(url);
  const kit = StarterKit.configure({
    trailingNode:false, underline:false,
    link:{openOnClick:false, autolink:false, linkOnPaste:false, markdownLinks:true, isAllowedUri:safeLink}
  });
  // Keep existing and pasted Markdown readable without creating headings as users type.
  const drawerKit = kit.extend({
    addExtensions() {
      return this.parent().map(ext=>{
        if (ext.name==='heading') return ext.extend({addInputRules:()=>[],addKeyboardShortcuts:()=>({})});
        if (ext.name==='paragraph') return ext.extend({
          // A literal "# text" must still be a paragraph when the draft is reopened.
          renderMarkdown(...args) {
            return this.parent(...args).replace(/^( {0,3})(#{1,6})(?=[ \t]|$)/gm,'$1\\$2');
          }
        });
        return ext;
      });
    }
  });
  const extraExtensions = [
    TableKit, TaskList, TaskItem.configure({nested:true}),
    // Preserve image references without loading external resources in the editor.
    Node.create({
      name:'image', group:'inline', inline:true, atom:true,
      addAttributes:()=>({src:{default:''},alt:{default:''},title:{default:''}}),
      parseMarkdown:t=>({type:'image',attrs:{src:t.href,alt:t.text,title:t.title}}),
      renderMarkdown:n=>'!['+n.attrs.alt+']('+n.attrs.src+(n.attrs.title?' "'+n.attrs.title+'"':'')+')',
      renderHTML:({node})=>['span',{'class':'md-image'},node.attrs.alt || '图片'],
      renderText:({node})=>node.attrs.alt || '图片'
    })
  ];
  const extensions = [kit,...extraExtensions];
  const manager = new MarkdownManager({extensions,markedOptions:{breaks:true,gfm:true}});
  // Marked normally treats punctuation before ** followed by a word as literal text.
  // Chinese labels commonly run straight into their value, e.g. **可能影响：**延期.
  function strongLabel(lexer, match) {
    if (!match) return false;
    return {type:'strong',raw:match[0],text:match[1],tokens:lexer.inlineTokens(match[1])};
  }
  const labelTokenizer = {
    emStrong(src) {
      return strongLabel(this.lexer, /^\*\*([^\s*`\\][^*`\\\n]*?\p{P})\*\*(?=[\p{L}\p{N}])/u.exec(src));
    },
    // Older drafts may have escaped both pairs of stars. Only recover colon labels.
    escape(src) {
      return strongLabel(this.lexer, /^\\\*\\\*([^\s*`\\][^*`\\\n]*?[：:])\\\*\\\*/u.exec(src));
    }
  };
  // Board Markdown treats embedded HTML as text, including HTML pasted from untrusted sources.
  manager.instance.use({tokenizer:{...labelTokenizer,html(){},tag(){}}});
  function parse(text) {
    const doc = manager.parse(String(text ?? ''));
    if (!doc.content.length) doc.content.push({type:'paragraph'});
    return doc;
  }
  function render(text, inline=false) {
    const doc = parse(text);
    if (!inline) return generateHTML(doc, extensions);
    const el = document.createElement('div');
    el.innerHTML = generateHTML(doc,extensions);
    for (const tag of [...el.querySelectorAll('*')].reverse()) {
      if (!tag.matches('strong,em,code,s')) tag.replaceWith(...tag.childNodes, ' ');
    }
    return el.innerHTML.trim();
  }
  function plain(text) {
    return generateText(parse(text),extensions,{blockSeparator:' '}).trim();
  }
  const mounted = new Set();
  let contacts = [];
  const mentions = Extension.create({
    name:'boardMentions',
    addProseMirrorPlugins:()=>[new Plugin({props:{
      decorations(state) {
        if (!contacts.length) return null;
        const marks = [];
        state.doc.descendants((node,pos,parent)=>{
          if (!node.isText || parent.type.spec.code || node.marks.some(m=>['code','link'].includes(m.type.name))) return;
          for (const match of node.text.matchAll(/(?<![\w.+@/-])@(?=[A-Za-z])/g)) {
            const raw = node.text.slice(match.index+1).toLowerCase();
            const name = contacts.find(n=>raw.startsWith(n) && !/[\w]/.test(raw.charAt(n.length)));
            if (name) marks.push(Decoration.inline(pos+match.index,pos+match.index+name.length+1,{class:'stakeholder-mention'}));
          }
        });
        return DecorationSet.create(state.doc,marks);
      }
    }})]
  });
  function setContacts(names) {
    contacts = names.map(n=>n.toLowerCase());
    for (const editor of mounted) editor.view.dispatch(editor.state.tr.setMeta('contacts',true));
  }

  // A parent drawer remains editable after returning from a nested record.
  customElements.define('board-text', class extends HTMLElement {
    disconnectedCallback() {
      queueMicrotask(()=>{
        if (!this.isConnected && !this.closest('.ws-page')) this.dispose();
      });
    }
    dispose() {
      if (!this.editor) return;
      mounted.delete(this.editor);
      this.watch.disconnect();
      this.editor.destroy();
      this.editor=null;
    }
  });

  function mount(source, {single=source.tagName==='INPUT', people=false, headingShortcuts=true}={}) {
    if (source.rich) return source.rich;
    const box = document.createElement('board-text');
    source.after(box);
    const control = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(source),'value');
    const label = source.labels?.[0];
    const name = source.getAttribute('aria-label') || label?.firstChild?.textContent.trim() || source.placeholder;
    const key = source.id || source.name;
    let original = source.value, originalDoc, syncing=false;
    function insertMarkdown(text) {
      const doc=parse(single ? text.replace(/[\r\n]+/g,' ') : text);
      if (doc.content.length===1 && doc.content[0].type==='paragraph') {
        editor.commands.insertContent(doc.content[0].content || []);
      } else {
        editor.commands.insertContent(doc.content);
      }
      return true;
    }
    const editor = new Editor({
      element:box, injectCSS:false, content:parse(original),
      extensions:[headingShortcuts ? kit : drawerKit,...extraExtensions,Markdown,...(people?[mentions]:[])],
      editorProps:{
        attributes:{class:'md-content rich-input',role:'textbox',tabindex:'0','aria-label':name,
          'aria-multiline':String(!single),'data-editor':key,'data-placeholder':source.placeholder || ''},
        // Let the enclosing drawer or dialog own Escape after the mention list closes.
        handleDOMEvents:{
          keydown:(_view,event)=>event.key==='Escape',
          beforeinput(view,event) {
            if (event.inputType!=='insertText' || !event.cancelable || event.isComposing ||
                !/[\r\n]/.test(event.data || '') || view.state.selection.$from.parent.type.spec.code) return false;
            event.preventDefault();
            return insertMarkdown(event.data);
          }
        },
        handleKeyDown(view,event) {
          if (single && event.key==='Enter' && !event.isComposing && event.keyCode!==229) {
            if (source.form && source.id==='module-name') source.form.requestSubmit();
            return true;
          }
          return false;
        },
        handleTextInput(view,from,to,text) {
          // Bulk input from dictation, replacement text or a keyboard paste.
          if (!headingShortcuts && /^#{1,6} /.test(text)) return false;
          if (view.composing || view.state.selection.$from.parent.type.spec.code || text.length<2 ||
              !/(?:^|\n)(?:#{1,6}|[-+*>]|\d+\.) |\*\*.+?\*\*|~~.+?~~|\[.+?\]\(.+?\)|`[^`]+`/.test(text)) return false;
          return insertMarkdown(text);
        },
        handlePaste(view,event) {
          const raw = event.clipboardData?.getData('text/plain');
          if (!raw) return true;
          const text = single ? raw.replace(/[\r\n]+/g,' ') : raw;
          if (view.state.selection.$from.parent.type.spec.code) {
            view.dispatch(view.state.tr.insertText(text));
            return true;
          }
          if (!single && event.clipboardData.getData('text/html').includes('data-pm-slice')) return false;
          return insertMarkdown(text);
        }
      },
      onUpdate({editor,transaction}) {
        if (syncing) return;
        const {doc,schema}=editor.state;
        let value = original;
        if (!doc.eq(originalDoc)) {
          value=editor.isEmpty ? '' : editor.getMarkdown();
          // Avoid adding entities or escapes to plain names, identifiers and mail subjects.
          if (doc.childCount===1 && doc.firstChild.type.name==='paragraph' && /[&\\]/.test(value)) {
            const raw=doc.textContent;
            if (schema.nodeFromJSON(parse(raw)).eq(doc)) value=raw;
          }
        }
        if (single) value = value.replace(/[\r\n]+/g,' ');
        control.set.call(source,value);
        refresh();
        const data=transaction.steps.map(step=>step.slice?.content.textBetween(0,step.slice.content.size)).join('');
        source.dispatchEvent(new InputEvent('input',{bubbles:true,data,isComposing:editor.view.composing}));
      }
    });
    box.editor=editor;
    originalDoc=editor.state.doc;
    if (people) mounted.add(editor);
    const input=editor.view.dom;
    input.id=key+'-editor';
    input.sourceField=source;
    if (!single) {
      const tools=document.createElement('div');
      tools.className='rich-tools';
      tools.setAttribute('role','group');
      tools.setAttribute('aria-label',name+'格式');
      function addButton(caption,title,action) {
        const button=document.createElement('button');
        button.type='button';
        button.textContent=caption;
        button.title=title;
        button.setAttribute('aria-label',title);
        button.onmousedown=e=>e.preventDefault();
        button.onclick=action;
        tools.append(button);
        return button;
      }
      if (people) {
        const mention=addButton('@','提及联系人',()=>{
          const {$from}=editor.state.selection;
          insert(/[\w.+@/-]$/.test($from.parent.textBetween(0,$from.parentOffset))?' @':'@');
        });
        mention.dataset.mentionAdd='';
      }
      for (const [caption,title,command,mark,key] of [
        ['B','加粗','toggleBold','bold','bold'], ['• 列表','项目符号列表','toggleBulletList','bulletList','bullet'],
        ['1. 列表','编号列表','toggleOrderedList','orderedList','ordered']
      ]) {
        const button=addButton(caption,title,()=>editor.chain().focus()[command]().run());
        button.dataset.md=key;
        if (key==='bold') button.title='加粗（Ctrl / ⌘ + B）';
        const sync=()=>button.setAttribute('aria-pressed',String(editor.isActive(mark)));
        editor.on('transaction',sync);
        sync();
      }
      box.append(tools);
    }
    box.style.setProperty('--editor-rows',single ? 1 : Math.min(source.rows,5));
    source.hidden=true;
    source.tabIndex=-1;
    source.focus=opts=>input.focus(opts);
    if (label) label.addEventListener('click',event=>{
      if (event.target===label) { event.preventDefault(); input.focus(); }
    });
    function refresh() {
      input.classList.toggle('empty',editor.isEmpty);
      const disabled=source.matches(':disabled') || source.readOnly;
      if (editor.isEditable===disabled) editor.setEditable(!disabled,false);
      for (const attr of ['aria-required','aria-invalid','aria-describedby']) {
        if (source.hasAttribute(attr)) input.setAttribute(attr,source.getAttribute(attr));
        else input.removeAttribute(attr);
      }
      if (source.required) input.setAttribute('aria-required','true');
      const over=source.maxLength>=0 && source.value.length>source.maxLength;
      if (over) {
        box.dataset.error='内容超过 '+source.maxLength+' 字，请缩短后再保存。';
        source.setCustomValidity(box.dataset.error);
      } else if (box.over) source.setCustomValidity('');
      box.over=over;
      if (source.validity.valid) box.removeAttribute('data-error');
    }
    source.addEventListener('invalid',e=>{
      e.preventDefault(); box.dataset.error=source.validationMessage; input.focus();
    });
    box.watch=new MutationObserver(refresh);
    box.watch.observe(source,{attributes:true,attributeFilter:['disabled','required','readonly','aria-required','aria-invalid','aria-describedby']});
    const group = source.closest('fieldset');
    if (group) box.watch.observe(group,{attributes:true,attributeFilter:['disabled']});
    Object.defineProperty(source,'value',{
      configurable:true, get(){return control.get.call(this);},
      set(next) {
        control.set.call(this,next);
        original=control.get.call(this);
        syncing=true;
        try {
          editor.commands.setContent(parse(original),{emitUpdate:false});
          originalDoc=editor.state.doc;
          // Programmatic replacements (other records, AI, restore) must not leak undo history.
          editor.view.updateState(editor.state.constructor.create({
            doc:originalDoc,plugins:editor.state.plugins
          }));
        } finally { syncing=false; }
        refresh();
      }
    });
    refresh();
    const insert = (text,from=editor.state.selection.from,to=editor.state.selection.to)=>{
      editor.view.focus();
      editor.view.dispatch(editor.state.tr.insertText(text,from,to).scrollIntoView());
    };
    const selectText = text=>{
      let found=false;
      editor.state.doc.descendants((node,pos)=>{
        if (found || !node.isText) return;
        const i=node.text.indexOf(text);
        if (i<0) return;
        found=true;
        editor.chain().focus().setTextSelection({from:pos+i,to:pos+i+text.length}).scrollIntoView().run();
      });
    };
    const requireValue=message=>{
      if (!box.over) source.setCustomValidity(source.value.trim() ? '' : message);
    };
    return source.rich={editor,input,insert,selectText,requireValue};
  }
  return {mount,render,plain,setContacts,labelTokenizer};
})();
