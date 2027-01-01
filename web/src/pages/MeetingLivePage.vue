<template>
  <div class="meeting-desk">
    <aside class="meeting-rail" aria-label="录制操作">
      <slot name="live" />
      <slot name="marks" />
    </aside>
    <section class="meeting-paper" aria-label="会中记录">
      <slot name="transcript" />
    </section>
  </div>
</template>
