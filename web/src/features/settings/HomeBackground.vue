<script setup lang="ts">
import { ref, watch } from 'vue';
import { UiButton } from '../../components/ui';
import { useHomeBackground } from './homeBackground';

const { background, src, error, update } = useHomeBackground();
const picker = ref<HTMLInputElement>();
const busy = ref(false);
const previewBlur = ref(background.value.blur);
watch(background, value => { previewBlur.value = value.blur; });

function changeMode(event: Event) {
  const mode = (event.target as HTMLSelectElement).value;
  if (mode === 'plain' || mode === 'earth' || mode === 'berry' || mode === 'custom') update({ mode });
  (event.target as HTMLSelectElement).value = background.value.mode;
}

function saveBlur() {
  update({ blur: previewBlur.value });
  previewBlur.value = background.value.blur;
}

async function selectImage(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!file) return;
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 2 * 1024 * 1024) {
    error.value = '请选择不超过 2 MB 的 JPG、PNG 或 WebP 图片。';
    return;
  }
  busy.value = true;
  try {
    const data = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    const image = new Image();
    image.src = data;
    await image.decode();
    update({ mode: 'custom', custom: data });
  } catch {
    error.value = '无法读取图片，请换一张完整的图片。';
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="surface-card wallpaper" aria-labelledby="wallpaper-title">
    <div class="preview">
      <img v-if="src" :src="src" alt="首页背景预览" :style="{ filter: 'blur(' + previewBlur / 4 + 'px)' }" />
      <span v-else>纯色</span>
    </div>
    <div class="options">
      <h3 id="wallpaper-title">首页背景</h3>
      <div class="choices">
        <select class="background-mode" aria-label="首页背景" :value="background.mode" :disabled="busy"
          @change="changeMode">
          <option value="earth">地球晨光（默认）</option>
          <option value="berry">莓红渐变</option>
          <option value="plain">纯色</option>
          <option v-if="background.custom" value="custom">自定义图片</option>
        </select>
        <input ref="picker" hidden type="file" accept="image/jpeg,image/png,image/webp" @change="selectImage" />
        <UiButton variant="secondary" size="sm" :loading="busy" @click="picker?.click()">选择图片</UiButton>
        <UiButton v-if="background.custom" variant="ghost" size="sm" :disabled="busy"
          @click="update({ mode: background.mode === 'custom' ? 'earth' : background.mode, custom: '' })">移除自定义图片</UiButton>
      </div>
      <label v-if="src" class="blur-control">背景模糊
        <input type="range" min="0" max="16" v-model.number="previewBlur" aria-label="背景模糊"
          @change="saveBlur" />
        <output>{{ previewBlur }} px</output>
      </label>
      <p>自动保存在此浏览器。支持 JPG、PNG、WebP，最大 2 MB。</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
    </div>
  </section>
</template>

<style scoped>
.wallpaper { display: grid; grid-template-columns: 32% 1fr; padding: 18px; gap: 20px; align-items: center; }
.preview { aspect-ratio: 16/9; overflow: hidden; border-radius: 12px; display: grid; place-items: center; background: var(--bg); }
.preview img { width: 100%; height: 100%; min-height: 0; object-fit: cover; }
.options { min-width: 0; display: grid; gap: 10px; }
.options h3 { font-size: var(--fs-lg); }
.options p { font-size: var(--fs-xs); color: var(--secondary); }
.options .error { color: var(--danger); }
.choices, .blur-control { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.wallpaper .choices .background-mode { width: auto; height: 34px; min-height: 34px; padding: 4px 8px; }
.blur-control input { flex: 1; max-width: 200px; }
.blur-control output { font-size: var(--fs-sm); min-width: 42px; }
@media (max-width: 700px) {
  .wallpaper { grid-template-columns: minmax(0,1fr); gap: 12px; }
}
</style>
