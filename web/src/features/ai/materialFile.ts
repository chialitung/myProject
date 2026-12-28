import { unzipSync } from 'fflate';
import * as CFB from 'cfb';

const invalid = '无法读取文档，请检查文件是否损坏或加密，或另存为 DOCX';
const limit = 16 * 1024 * 1024;

// Word 97–2003 stores body fragments in a piece table (FibRgFcLcb97.fcClx).
function binaryWord(bytes: Uint8Array) {
  const file = CFB.read(bytes, { type: 'array' });
  function stream(name: string) {
    const data = CFB.find(file, name)?.content;
    if (!data) throw new Error(invalid);
    return new DataView(Uint8Array.from(data).buffer);
  }
  const doc = stream('WordDocument');
  const flags = doc.getUint16(10, true);
  if (doc.getUint16(0, true) !== 0xa5ec || flags & 0x100) throw new Error(invalid);
  const table = stream(flags & 0x200 ? '1Table' : '0Table');
  const end = doc.getUint32(76, true);
  let pos = doc.getUint32(418, true);
  while (table.getUint8(pos) === 1) pos += 3 + table.getUint16(pos + 1, true);
  if (table.getUint8(pos) !== 2 || end > limit) throw new Error(invalid);
  const count = (table.getUint32(pos + 1, true) - 4) / 12;
  if (!Number.isInteger(count) || count > 100000) throw new Error(invalid);
  pos += 5;
  const pieces = [];
  let cp = 0;
  for (let i = 0; i < count && cp < end; i++) {
    const next = Math.min(end, table.getUint32(pos + 4 * (i + 1), true));
    const fc = table.getUint32(pos + 4 * (count + 1) + i * 8 + 2, true);
    const single = Boolean(fc & 0x40000000);
    const start = (fc & 0x3fffffff) / (single ? 2 : 1);
    const chunk = new Uint8Array(doc.buffer, start, (next - cp) * (single ? 1 : 2));
    pieces.push(new TextDecoder(single ? 'windows-1252' : 'utf-16le').decode(chunk));
    cp = next;
  }
  return pieces.join('').replace(/[\r\x07\x0b]/g, '\n').replace(/[\x00-\x08\x0c-\x1f]/g, '');
}

export async function readMaterialFile(file: File) {
  if (file.size > limit) throw new Error('请选择 16 MB 以内的文件');
  const ext = file.name.split('.').pop()?.toLowerCase();
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = '';
  if (ext === 'docx' || ext === 'doc') {
    try {
      if (ext === 'doc') text = binaryWord(bytes);
      else {
        const name = 'word/document.xml';
        const xml = unzipSync(bytes, { filter: e => e.name === name && e.originalSize <= limit })[name];
        if (!xml) throw new Error(invalid);
        const doc = new DOMParser().parseFromString(new TextDecoder().decode(xml), 'application/xml');
        if (doc.querySelector('parsererror')) throw new Error(invalid);
        text = Array.from(doc.getElementsByTagNameNS('*', 'p'), p =>
          Array.from(p.getElementsByTagNameNS('*', 't'), t => t.textContent).join('')).join('\n');
      }
    } catch { throw new Error(invalid); }
  } else if (ext === 'txt' || ext === 'md') {
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes); }
    catch { text = new TextDecoder('gb18030').decode(bytes); }
    if (text.includes('\0')) throw new Error('请选择纯文本文件');
  } else throw new Error('支持 TXT、Word 和 Markdown 文件');
  if (!text.trim()) throw new Error('没有可分析的正文，请粘贴文字或换一个文件');
  return text;
}
