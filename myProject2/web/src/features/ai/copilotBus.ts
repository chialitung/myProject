import { ref } from 'vue';

export const copilotOpen = ref(false);
export const copilotMinimized = ref(false);

export function openCopilot() {
  copilotOpen.value = true;
  copilotMinimized.value = false;
}

export function closeCopilot() {
  copilotOpen.value = false;
  copilotMinimized.value = false;
}

export function toggleCopilot() {
  if (copilotOpen.value && !copilotMinimized.value) closeCopilot();
  else openCopilot();
}
