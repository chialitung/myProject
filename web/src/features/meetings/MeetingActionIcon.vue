<script setup lang="ts">
const paths = {
  denoise: 'M3 10v4m4-8v12m5-15v18m5-13v8m4-6v4',
  transcribe: 'M4 5h9M4 10h7M4 15h4m3 5 1-4L19 9l3 3-7 7-4 1Zm6-9 3 3',
  project: 'M3 9V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-1M2 13h12m-4-4 4 4-4 4',
  export: 'M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-4M9 10h2m-2 5h4m2-12h6v6m0-6-8 8',
  download: 'M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
  analysis: 'M6 3h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM8 8h8M8 16v-2m4 2v-5m4 5v-3',
};
defineProps<{ name: keyof typeof paths }>();
</script>

<template>
  <svg class="meeting-action-icon" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"
    fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
    <path :d="paths[name]" />
  </svg>
</template>
