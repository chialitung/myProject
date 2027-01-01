import { computed, reactive, ref } from 'vue';

export interface AiBusyInfo {
  title: string;
  description?: string;
  detail?: string;
}

interface AiBusyRecord {
  info: AiBusyInfo;
  seq: number;
}

const tasks = reactive(new Map<symbol, AiBusyRecord>());
let seqCounter = 0;
let showTimer: ReturnType<typeof setTimeout> | null = null;
let elapsedTimer: ReturnType<typeof setInterval> | null = null;
let visibleSince = 0;
let delayMs = 350;

export const aiBusyVisible = ref(false);
export const aiBusyElapsedSeconds = ref(0);

export const aiBusyCurrentInfo = computed<AiBusyInfo>(() => {
  let latest: AiBusyRecord | null = null;
  for (const record of tasks.values()) {
    if (!latest || record.seq >= latest.seq) latest = record;
  }
  return latest?.info ?? { title: '模型正在处理中', description: '请稍候，处理完成后自动继续' };
});

function stopElapsedTimer() {
  if (elapsedTimer !== null) {
    clearInterval(elapsedTimer);
    elapsedTimer = null;
  }
}

function startElapsedTimer() {
  stopElapsedTimer();
  visibleSince = Date.now();
  aiBusyElapsedSeconds.value = 0;
  elapsedTimer = setInterval(() => {
    aiBusyElapsedSeconds.value = Math.max(0, Math.floor((Date.now() - visibleSince) / 1000));
  }, 1000);
}

function scheduleShow() {
  if (aiBusyVisible.value || showTimer !== null || tasks.size === 0) return;
  if (delayMs <= 0) {
    aiBusyVisible.value = true;
    startElapsedTimer();
    return;
  }
  showTimer = setTimeout(() => {
    showTimer = null;
    if (tasks.size > 0 && !aiBusyVisible.value) {
      aiBusyVisible.value = true;
      startElapsedTimer();
    }
  }, delayMs);
}

export function setAiBusyDelayMs(ms: number): void {
  delayMs = Math.max(0, ms);
}

export function startAiBusy(info: AiBusyInfo): symbol {
  const token = Symbol('ai-busy');
  tasks.set(token, { info: { ...info }, seq: ++seqCounter });
  scheduleShow();
  return token;
}

export function updateAiBusy(token: symbol, patch: Partial<AiBusyInfo>): void {
  const record = tasks.get(token);
  if (!record) return;
  record.info = { ...record.info, ...patch };
  record.seq = ++seqCounter;
}

export function endAiBusy(token: symbol): void {
  tasks.delete(token);
  if (tasks.size === 0) {
    if (showTimer !== null) {
      clearTimeout(showTimer);
      showTimer = null;
    }
    stopElapsedTimer();
    aiBusyVisible.value = false;
    aiBusyElapsedSeconds.value = 0;
  }
}

export async function withAiBusy<T>(
  info: AiBusyInfo,
  run: (update: (patch: Partial<AiBusyInfo>) => void) => Promise<T>,
): Promise<T> {
  const token = startAiBusy(info);
  try {
    return await run((patch) => updateAiBusy(token, patch));
  } finally {
    endAiBusy(token);
  }
}

export function clearAllAiBusyTasks(): void {
  tasks.clear();
  if (showTimer !== null) {
    clearTimeout(showTimer);
    showTimer = null;
  }
  stopElapsedTimer();
  aiBusyVisible.value = false;
  aiBusyElapsedSeconds.value = 0;
}

export function resetAiBusyOverlayForTests(): void {
  tasks.clear();
  if (showTimer !== null) {
    clearTimeout(showTimer);
    showTimer = null;
  }
  stopElapsedTimer();
  aiBusyVisible.value = false;
  aiBusyElapsedSeconds.value = 0;
  delayMs = 350;
}
