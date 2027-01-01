import { ref, shallowRef } from 'vue';
import { connection, type Meeting, type Turn } from './recorder';

const rate = 16000;
const maxBytes = 256 * 1024 * 1024;
const blockSamples = 1024 * 1024;

export const importStorageKey = 'meeting-import-incomplete';

export function percent(samples: number, total: number) {
  return total ? Math.min(100, Math.floor(samples * 100 / total)) : 0;
}

type Progress = { offset: number; recognized: number; finished: boolean; turns: Turn[] };

async function decode(file: File) {
  // Offline decoding resamples without opening an output device or a microphone.
  const context = new OfflineAudioContext(1, 1, rate);
  const bytes = await file.arrayBuffer();
  let buffer: AudioBuffer;
  try {
    buffer = await context.decodeAudioData(bytes);
  } catch {
    throw Error('无法读取这份录音。请检查文件是否损坏，或转换为 WAV、MP3 后重试。');
  }
  if (!buffer.length || !buffer.numberOfChannels) throw Error('录音没有可用的音频。');
  if (buffer.duration > 4 * 3600) throw Error('录音超过 4 小时，请分段后导入。');
  return buffer;
}

function pcm(buffer: AudioBuffer, offset: number) {
  const size = Math.min(buffer.length - offset, blockSamples);
  const channels = Array.from({length:buffer.numberOfChannels}, (_, i) => buffer.getChannelData(i));
  const output = new DataView(new ArrayBuffer(size * 2));
  for (let i=0; i<size; i++) {
    let value=0;
    for (const channel of channels) value+=channel[offset+i];
    const sample = Math.round(value / channels.length * 32768);
    output.setInt16(i*2, Math.max(-32768, Math.min(32767, sample)), true);
  }
  return output.buffer;
}

export function useAudioImport(request: ReturnType<typeof connection>) {
  const file = shallowRef<File>();
  const name = ref('');
  const date = ref('');
  const phase = ref<'decode'|'model'|'upload'|'transcribe'>('decode');
  const total = ref(0);
  const offset = ref(0);
  const confirmed = ref(0);
  const paused = ref(false);
  const lastText = ref('');
  const key = ref('');
  const fileError = ref('');

  function select(event: Event) {
    const input = event.target as HTMLInputElement;
    const selected = input.files?.[0];
    if (!selected) return;
    input.value='';
    fileError.value = !selected.size ? '录音文件为空，请重新选择。'
      : selected.size>maxBytes ? '文件超过 256 MiB，请压缩或分段后导入。' : '';
    file.value = fileError.value ? undefined : selected;
    name.value = selected.name.replace(/\.[^.]+$/, '').trim().slice(0,120) || '未命名会议';
  }

  function reset() {
    file.value=undefined;
    fileError.value=name.value=date.value='';
  }

  async function transfer(source: File, ensureModel: () => Promise<void>) {
    const created = date.value ? new Date(date.value).getTime() : null;
    if (created!==null && (!Number.isFinite(created) || created<0)) throw Error('请检查会议时间。');
    const buffer = await decode(source);
    if (paused.value) return;
    total.value=buffer.length;
    phase.value='model';
    await ensureModel();
    if (paused.value) return;
    phase.value='upload';
    const job = await request<{id:string}>('/import',{title:name.value, samples:buffer.length, created});
    while (offset.value<buffer.length && !paused.value) {
      const data=pcm(buffer,offset.value);
      // Only the final block can publish a meeting, even if its response is lost.
      if (offset.value + data.byteLength/2 === total.value) {
        key.value=job.id;
        sessionStorage.setItem(importStorageKey, job.id);
      }
      const result=await request<{offset:number}>('/'+job.id+'/upload?offset='+offset.value,data);
      if (result.offset!==offset.value+data.byteLength/2) throw Error('音频上传位置不一致，请重试。');
      offset.value=result.offset;
    }
  }

  async function run(ensureModel: () => Promise<void>, existing?: Meeting) {
    key.value=existing?.id || '';
    total.value=existing?.length || 0;
    confirmed.value=existing?.recognized || 0;
    offset.value=0;
    lastText.value='';
    paused.value=false;
    phase.value=existing ? 'model' : 'decode';
    if (existing) {
      sessionStorage.setItem(importStorageKey, existing.id);
      await ensureModel();
    }
    else if (file.value) await transfer(file.value, ensureModel);
    else throw Error('请选择音频文件。');
    if (paused.value) return;
    offset.value=existing?.recognized || 0;
    phase.value='transcribe';
    const path='/'+key.value+'/transcribe';
    confirmed.value=offset.value=(await request<{offset:number}>(path,{})).offset;
    while (!paused.value) {
      const result=await request<Progress>(path+'?offset='+offset.value,{});
      offset.value=result.offset;
      confirmed.value=result.recognized;
      if (result.turns.length) lastText.value=result.turns[result.turns.length-1].text;
      if (result.finished) break;
    }
  }

  return {file, name, date, select, reset, run, key, fileError, phase, total, offset, confirmed, paused, lastText};
}
