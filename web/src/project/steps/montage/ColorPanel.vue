<script setup lang="ts">
/**
 * Les réglages de couleur d'un plan (un clip de l'A-roll, un B-roll) : luminosité, contraste, saturation,
 * température, teinte. Un réglage à sa valeur sans effet disparaît ; double-clic sur un curseur l'y remet.
 */
import { useI18n } from "vue-i18n";
import { COLOR_FIELDS, type Color } from "./types";

const props = defineProps<{ color?: Color }>();
const emit = defineEmits<{ update: [Color | undefined] }>();
const { t: tr } = useI18n();

function set(key: keyof Color, v: number, neutral: number) {
  const next: Color = { ...props.color };
  if (v === neutral) delete next[key];
  else next[key] = v;
  emit("update", Object.keys(next).length ? next : undefined);
}
const shown = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(2)}`;
</script>

<template>
  <div class="color">
    <div class="head">
      <span class="sub">{{ tr("editing.color.title") }}</span>
      <button v-if="color" class="link-btn" @click="emit('update', undefined)">{{ tr("editing.color.reset") }}</button>
      <slot />
    </div>
    <label v-for="f in COLOR_FIELDS" :key="f.key" class="f">
      {{ tr(`editing.color.${f.key}`) }} <b class="mono">{{ f.neutral === 1 ? (color?.[f.key] ?? 1).toFixed(2) : shown(color?.[f.key] ?? 0) }}</b>
      <input type="range" :min="f.min" :max="f.max" step="0.01" :value="color?.[f.key] ?? f.neutral"
        @input="set(f.key, Number(($event.target as HTMLInputElement).value), f.neutral)" @dblclick="set(f.key, f.neutral, f.neutral)">
    </label>
  </div>
</template>

<style scoped>
.color { display: flex; flex-direction: column; gap: 10px; }
.head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.sub { font-size: 12px; color: var(--muted); }
.f { display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; color: var(--muted); }
.f b { font-weight: 500; color: var(--ink); }
.f input[type="range"] { accent-color: var(--ink); }
</style>
