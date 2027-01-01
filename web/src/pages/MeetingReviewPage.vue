<template>
  <div class="meeting-desk">
    <aside class="meeting-rail review-rail" aria-label="会后操作">
      <slot name="tools" />
      <slot name="marks" />
    </aside>
    <section class="meeting-paper" aria-label="会后处理">
      <slot name="reading" />
      <slot name="transcript" />
    </section>
  </div>
</template>
