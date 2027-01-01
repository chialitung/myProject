<template>
  <section class="preparation" aria-label="会议准备">
    <slot name="prepare" />
  </section>
</template>
<style scoped>
.preparation {
  margin:clamp(12px, 7dvh, 88px) auto;
  width:min(100%, 600px);
  padding:var(--space-9);
  border-radius:var(--radius-card);
  background:var(--surface);
  border:1px solid var(--line);
}
@media(max-width:600px){ .preparation { padding:var(--space-6); margin:0 auto; } }
</style>
