import{M as b,s as m}from"./index-p6lO7uWT.js";function y(t){if(!t)return null;let r=t.trim();return r?(/^[\w.-]+\.[a-z]{2,}(?:[/:?#]|$)/i.test(r)&&!r.includes("://")&&(r=`https://${r}`),/^(?:https?:|mailto:|#)/i.test(r)?r:null):null}function h(t){return t?{type:"strong",raw:t[0],text:t[1],tokens:this.lexer.inlineTokens(t[1])}:!1}const k=new b({gfm:!0,breaks:!0});k.use({tokenizer:{emStrong(t){return h.call(this,new RegExp("^\\*\\*([^\\s*`\\\\][^*`\\\\\\n]*?\\p{P})\\*\\*(?=[\\p{L}\\p{N}])","u").exec(t))},escape(t){return h.call(this,/^\\\*\\\*([^\s*`\\][^*`\\\n]*?[：:])\\\*\\\*/u.exec(t))}}});function x(t,r="html"){if(t==null||t==="")return"";if(r==="markdown"){const c=k.parse(String(t),{async:!1});return m(c)}return m(String(t))}function $(t){return typeof t.text=="string"?t.text:(t.content??[]).map($).join("")}function p(t=[]){var c;const r=[];for(const s of t){if(s.type==="hardBreak"){r.push(`  
`);continue}if(s.type!=="text"&&!s.text){s.content&&r.push(p(s.content));continue}const e=s.marks??[],i=o=>e.some(u=>u.type===o);let n=s.text??"";if(i("code")){const o=n.includes("`")?"``":"`";n=`${o}${n}${o}`}else n=n.replace(/\\/g,"\\\\").replace(/\*/g,"\\*").replace(/`/g,"\\`"),i("bold")&&(n=`**${n}**`),i("italic")&&(n=`*${n}*`),i("strike")&&(n=`~~${n}~~`);const l=e.find(o=>o.type==="link");if(l){const o=y((c=l.attrs)!=null&&c.href?String(l.attrs.href):null);o&&(n=`[${n}](${o})`)}r.push(n)}return r.join("")}function j(t){return/^(?:#{1,6}|[-+>])/.test(t)&&/^(?:#{1,6}|[-+>])\s/.test(t)?t.replace(/^([#\-+>])/,"\\$1"):t.replace(/^(\d+)\.(?=\s)/,"$1\\.")}function g(t,r){var o,u;const c=" ".repeat(r.length),s=t.content??[],e=s.map(f).filter(a=>a.length>0);if(!e.length)return r.trimEnd();let i=e[0];for(let a=1;a<e.length;a+=1){const d=((o=s[a])==null?void 0:o.type)==="bulletList"||((u=s[a])==null?void 0:u.type)==="orderedList";i+=(d?`
`:`

`)+e[a]}const n=i.split(`
`),l=n.slice(1).map(a=>a?c+a:"").join(`
`);return r+n[0]+(l?`
${l}`:"")}function f(t){var r,c,s;switch(t.type){case"paragraph":return j(p(t.content));case"heading":{const e=Number(((r=t.attrs)==null?void 0:r.level)??1),i=Number.isFinite(e)?Math.min(6,Math.max(1,Math.trunc(e))):1,n="#".repeat(i),l=p(t.content);return l?`${n} ${l}`:n}case"bulletList":return(t.content??[]).map(e=>g(e,"- ")).join(`
`);case"orderedList":{const e=Number(((c=t.attrs)==null?void 0:c.start)??1),i=Number.isFinite(e)&&e>=1?Math.trunc(e):1;return(t.content??[]).map((n,l)=>g(n,`${i+l}. `)).join(`
`)}case"blockquote":{const e=(t.content??[]).map(f).filter(Boolean).join(`

`);return e?e.split(`
`).map(i=>i?`> ${i}`:">").join(`
`):""}case"codeBlock":{const e=$(t).replace(/\n+$/,""),i=String(((s=t.attrs)==null?void 0:s.language)??"").replace(/[`\s]+/g,""),n=e.includes("````")?"`````":e.includes("```")?"````":"```";return`${n}${i}
${e}
${n}`}case"horizontalRule":return"---";default:return t.content?t.content.map(f).filter(Boolean).join(`

`):""}}function L(t){return t?(t.type==="doc"?t.content??[]:[t]).map(f).filter(c=>c.length>0).join(`

`).trim():""}function M(t){return t?/(?:^|\n)(?:#{1,6}|[-+*>]|\d+\.) |\*\*[^*\n]+\*\*|~~[^~\n]+~~|\[[^\]]+\]\([^)]+\)|`[^`\n]+`/.test(t):!1}export{M as l,L as m,y as n,x as t};
