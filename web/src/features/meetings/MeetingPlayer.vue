<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { UiButton, UiPopover, UiSelect } from '../../components/ui';
import { clock } from './recorder';

const props = defineProps<{ src: string; length: number; position: number }>();
const emit = defineEmits<{
  loaded: []; position: []; pause: []; seeked: [sample: number]; seek: [];
}>();
const audio = ref<HTMLAudioElement>();
const playing = ref(false);
const ready = ref(false);
const failed = ref(false);
const preview = ref<number>();
const speed = ref(1);
const volume = ref(1);
const muted = ref(false);
const speeds = [0.75, 1, 1.25, 1.5, 2].map(value => ({ value, label: value + '×' }));
const duration = computed(() => props.length / 16000);
const elapsed = computed(() => preview.value ?? props.position / 16000);
const silent = computed(() => muted.value || volume.value === 0);

function time(seconds: number) {
  const stamp = clock(Math.round(seconds * 16000));
  return duration.value >= 3600 ? stamp : stamp.slice(3);
}
function loaded() {
  ready.value = true;
  failed.value = false;
  if (audio.value) audio.value.playbackRate = speed.value;
  emit('loaded');
}
function setSpeed(value: string | number) {
  speed.value = Number(value);
  if (audio.value) audio.value.playbackRate = speed.value;
}
async function toggle() {
  const el = audio.value;
  if (!el) return;
  if (!el.paused) return el.pause();
  try { await el.play(); }
  catch (error) {
    if (!(error instanceof DOMException && error.name === 'AbortError')) failed.value = true;
  }
}
function seek(seconds: number) {
  preview.value = undefined;
  if (!audio.value || !ready.value) return;
  emit('seek');
  audio.value.currentTime = Math.max(0, Math.min(seconds, duration.value));
  emit('position');
}
function setVolume(level: number) {
  if (!audio.value) return;
  audio.value.volume = level;
  audio.value.muted = level === 0;
}
function toggleMute() {
  if (!audio.value) return;
  if (!volume.value) setVolume(1);
  else audio.value.muted = !muted.value;
}
function syncVolume() {
  if (!audio.value) return;
  volume.value = audio.value.volume;
  muted.value = audio.value.muted;
}
function reset() {
  ready.value = playing.value = failed.value = false;
  preview.value = undefined;
}
watch(() => props.src, reset);
defineExpose({ audio });
</script>

<template>
  <div class="playback" role="group" aria-label="会议录音">
    <audio ref="audio" hidden preload="metadata" :src="src" @loadedmetadata="loaded"
      @play="playing=true" @pause="playing=false;emit('pause')" @ended="playing=false"
      @timeupdate="emit('position')" @volumechange="syncVolume" @error="failed=true;playing=false"
      @seeked="emit('seeked', Math.round((audio?.currentTime || 0)*16000))" />
    <input class="timeline" type="range" min="0" :max="duration" step="0.1" :value="elapsed"
      aria-label="播放进度" :aria-valuetext="time(elapsed)+' / '+time(duration)" :disabled="!ready || failed"
      @input="preview=($event.target as HTMLInputElement).valueAsNumber"
      @change="seek(($event.target as HTMLInputElement).valueAsNumber)" @pointercancel="preview=undefined"
      @keydown.left.prevent="seek(elapsed-1)" @keydown.right.prevent="seek(elapsed+1)" />
    <div class="transport">
      <UiButton class="transport-icon" size="sm" :disabled="!ready || failed"
        :aria-label="playing ? '暂停录音' : '播放录音'" :title="playing ? '暂停' : '播放'" @click="toggle">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <path :d="playing ? 'M5 4h5v16H5zm9 0h5v16h-5z' : 'M7 4v16l13-8z'"/>
        </svg>
      </UiButton>
      <span class="time">{{ time(elapsed) }} <span>/ {{ time(duration) }}</span></span>
      <UiPopover title="音量" placement="top">
        <template #reference>
          <UiButton variant="ghost" size="sm" class="transport-icon" aria-label="音量" title="音量">
            <svg width="17" height="17" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M3 9h4l5-4v14l-5-4H3Z"/>
              <path :d="silent ? 'm16 9 6 6m0-6-6 6' : 'M16 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14'"/>
            </svg>
          </UiButton>
        </template>
        <div class="volume-controls">
          <input type="range" aria-label="播放音量" min="0" max="1" step="0.01" :value="silent ? 0 : volume"
            @input="setVolume(($event.target as HTMLInputElement).valueAsNumber)"/>
          <UiButton size="sm" variant="ghost" @click="toggleMute">{{ silent ? '取消静音' : '静音' }}</UiButton>
        </div>
      </UiPopover>
      <UiSelect label="倍速" :model-value="speed" :options="speeds" @update:model-value="setSpeed"/>
    </div>
    <div v-if="failed" role="alert">
      录音无法播放
      <UiButton variant="ghost" size="sm" @click="reset();audio?.load()">重试</UiButton>
    </div>
  </div>
</template>

<style scoped>
.playback {min-width:0; container-type:inline-size}
.timeline,.volume-controls input {margin:0;height:28px;accent-color:var(--primary);cursor:pointer}
.timeline {display:block;width:100%;box-sizing:border-box}
.timeline:disabled {cursor:default}
.timeline:focus-visible,.volume-controls input:focus-visible {outline:2px solid var(--focus-ring);outline-offset:1px}
.transport,.volume-controls {display:flex;align-items:center;gap:var(--space-3)}
.transport .transport-icon {width:30px;height:30px;padding:0;flex:none}
.transport :deep(.ui-popover-reference) {display:flex}
.time {margin-right:auto;white-space:nowrap;font-size:var(--fs-sm);font-variant-numeric:tabular-nums}
.time span {color:var(--secondary)}
.transport :deep(.ui-field-label) {position:absolute;width:1px;height:1px;clip-path:inset(50%);overflow:hidden}
.transport :deep(.ui-select-trigger) {width:70px;min-height:30px;justify-content:space-between;padding-inline:var(--space-3);font-size:var(--fs-sm)}
@container (max-width:285px) {
  .transport {gap:var(--space-2)}
  .time {font-size:var(--fs-xs)}
  .transport :deep(.ui-select-trigger) {width:62px;padding-inline:var(--space-2)}
}
@container (max-width:245px) {
  .transport {gap:0}
  .transport .transport-icon {width:24px}
  .transport :deep(.ui-select-trigger) {width:54px}
}
</style>
