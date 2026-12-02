<script setup lang="ts">
/**
 * La voix traitée : le son de l'A-roll débruité, dé-essé, compressé, égalisé et mis à niveau par le serveur, dans
 * une copie de chaque média (backend projects/voice.py). L'aperçu et le rendu lisent cette copie. Les réglages
 * partent d'un coup, au bouton : chaque changement refait les copies.
 */
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import Modal from "../../../components/Modal.vue";
import type { VoiceSettings, VoiceState } from "./types";

const props = defineProps<{ voice: VoiceState }>();
const emit = defineEmits<{ change: [VoiceSettings] }>();
const { t } = useI18n();
const open = ref(false);
const draft = ref<VoiceSettings>({ ...props.voice.settings });
// à l'ouverture, les réglages du serveur
watch(open, (o) => { if (o) draft.value = { ...props.voice.settings }; });

const AMOUNTS = ["denoise", "deess", "compress"] as const;
const changed = computed(() => JSON.stringify(draft.value) !== JSON.stringify(props.voice.settings));
const pct = computed(() => Math.round(props.voice.progress * 100));
const label = computed(() => props.voice.status === "pending" ? t("editing.voice.pending", { pct: pct.value }) : t(`editing.voice.${props.voice.status}`));
</script>

<template>
  <button class="btn sm" :class="voice.status" :title="t('editing.voice.title')" @click="open = true">
    {{ t("editing.voice.label") }} · {{ label }}
  </button>
  <Modal v-if="open" :title="t('editing.voice.title')" width="520px" height="620px" @close="open = false">
    <p class="hint">{{ t("editing.voice.hint") }}</p>
    <label class="check"><input v-model="draft.on" type="checkbox"> {{ t("editing.voice.on") }}</label>
    <fieldset :disabled="!draft.on">
      <label v-for="k in AMOUNTS" :key="k" class="f">
        <span>{{ t(`editing.voice.${k}`) }} <b class="mono">{{ draft[k] ? `${draft[k]} %` : t("editing.voice.none") }}</b></span>
        <input v-model.number="draft[k]" type="range" min="0" max="100" step="5">
        <small>{{ t(`editing.voice.${k}Hint`) }}</small>
      </label>
      <label class="check"><input v-model="draft.eq" type="checkbox"> {{ t("editing.voice.eq") }}</label>
      <label class="check"><input v-model="draft.level" type="checkbox"> {{ t("editing.voice.level") }}</label>
    </fieldset>
    <div class="foot">
      <span class="status mono" :class="voice.status">
        <template v-if="voice.status === 'error'">{{ voice.error }}</template>
        <template v-else>{{ label }}</template>
      </span>
      <button v-if="voice.status === 'error' && !changed" class="btn sm" @click="emit('change', { ...draft })">{{ t("editing.voice.retry") }}</button>
      <button class="btn dark" :disabled="!changed" @click="emit('change', { ...draft })">{{ t("editing.voice.apply") }}</button>
    </div>
    <div v-if="voice.status === 'pending'" class="bar"><i :style="{ width: `${pct}%` }" /></div>
  </Modal>
</template>

<style scoped>
.btn.pending { border-color: #7C5CE0; color: #7C5CE0; }
.btn.ready { border-color: var(--ink); color: var(--ink); }
.btn.error { border-color: #D64545; color: #D64545; }
.hint { margin: 0 0 14px; font-size: 13px; color: var(--muted); line-height: 1.5; }
fieldset { border: none; margin: 10px 0 0; padding: 0; display: flex; flex-direction: column; gap: 12px; }
fieldset:disabled { opacity: 0.45; }
.check { display: flex; align-items: center; gap: 8px; font-size: 13px; cursor: pointer; }
.f { display: flex; flex-direction: column; gap: 4px; font-size: 13px; }
.f span { display: flex; justify-content: space-between; }
.f small { font-size: 11.5px; color: var(--muted); }
.foot { display: flex; align-items: center; gap: 10px; margin-top: 18px; }
.status { flex: 1; font-size: 11.5px; color: var(--muted); }
.status.error { color: #D64545; }
.bar { height: 3px; margin-top: 10px; background: var(--line); border-radius: 2px; overflow: hidden; }
.bar i { display: block; height: 100%; background: #7C5CE0; transition: width 0.4s; }
</style>
