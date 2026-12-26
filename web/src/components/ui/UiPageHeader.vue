<script setup lang="ts">
import UiBackLink from './UiBackLink.vue';

withDefaults(
  defineProps<{
    title?: string;
    mainClass?: string;
    backTo?: string;
    backLabel?: string;
    showBack?: boolean;
  }>(),
  {
    title: '',
    mainClass: '',
    backTo: '/',
    backLabel: undefined,
    showBack: true,
  },
);
</script>

<template>
  <div class="ui-page-header">
    <div class="ui-page-header-main" :class="mainClass">
      <slot name="icon" />
      <slot name="title">
        <h1 class="ui-page-header-title">{{ title }}</h1>
      </slot>
      <slot name="context" />
      <slot name="actions" />
      <slot name="back">
        <UiBackLink v-if="showBack" :to="backTo" :label="backLabel" />
      </slot>
    </div>
    <div v-if="$slots.toolbar" class="ui-page-header-toolbar">
      <slot name="toolbar" />
    </div>
  </div>
</template>
