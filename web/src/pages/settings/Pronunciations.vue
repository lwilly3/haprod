<script setup lang="ts">
/**
 * Le lexique de prononciation : pour un mot que la voix de synthèse dit mal, l'écriture à lui donner.
 * L'écran garde le mot tel qu'il s'écrit ; seul le texte envoyé à la voix change (settings/pronunciation.py).
 */
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api, post, putJson } from "../../lib/api";
import { toast } from "../../lib/toast";

type Entry = { written: string; spoken: string; note: string };
type Spoken = { text: string; applied: string[] };

const { t } = useI18n();
const entries = ref<Entry[]>([]);
const saved = ref<string | null>(null);
const busy = ref(false);

/** Une ligne à moitié remplie ne compte pas : elle n'est ni enregistrée ni signalée comme modification. */
const complete = computed(() => entries.value.filter((e) => e.written.trim() && e.spoken.trim()));
const dirty = computed(() => saved.value !== null && JSON.stringify(complete.value) !== saved.value);
const duplicate = computed(() => {
  const seen = new Set<string>();
  for (const e of complete.value) {
    const key = e.written.trim().toLowerCase();
    if (seen.has(key)) return e.written.trim();
    seen.add(key);
  }
  return null;
});

function receive(list: Entry[]) {
  entries.value = list.map((e) => ({ ...e }));
  saved.value = JSON.stringify(list);
}

onMounted(async () => {
  try {
    receive(await api<Entry[]>("/api/settings/pronunciations"));
  } catch (e) {
    toast((e as Error).message, true);
  }
});

const add = () => entries.value.push({ written: "", spoken: "", note: "" });
const remove = (i: number) => entries.value.splice(i, 1);

async function save() {
  busy.value = true;
  try {
    receive(await putJson<Entry[]>("/api/settings/pronunciations", complete.value));
    toast(t("settings.saved"));
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

/** L'essai : la phrase telle que la voix la recevrait, avec le lexique en cours de saisie. */
const sample = ref("");
const spoken = ref<Spoken | null>(null);
let timer: number | undefined;
watch([sample, complete], () => {
  window.clearTimeout(timer);
  if (!sample.value.trim() || duplicate.value) {
    spoken.value = null;
    return;
  }
  timer = window.setTimeout(async () => {
    try {
      spoken.value = await post<Spoken>("/api/settings/pronunciations/try", { text: sample.value, entries: complete.value });
    } catch {
      spoken.value = null;
    }
  }, 250);
}, { deep: true });
</script>

<template>
  <template v-if="saved !== null">
    <p class="intro muted">{{ t("settings.pronunciation.intro") }}</p>

    <div class="field">
      <label>{{ t("settings.pronunciation.words") }}</label>
      <span class="hint">{{ t("settings.pronunciation.wordsHint") }}</span>
      <div v-if="entries.length" class="grid">
        <span class="eyebrow">{{ t("settings.pronunciation.written") }}</span>
        <span class="eyebrow">{{ t("settings.pronunciation.spoken") }}</span>
        <span class="eyebrow">{{ t("settings.pronunciation.note") }}</span>
        <span />
        <template v-for="(e, i) in entries" :key="i">
          <input v-model="e.written" class="input" :placeholder="t('settings.pronunciation.writtenPlaceholder')" maxlength="80">
          <input v-model="e.spoken" class="input" :placeholder="t('settings.pronunciation.spokenPlaceholder')" maxlength="80">
          <input v-model="e.note" class="input" :placeholder="t('settings.pronunciation.notePlaceholder')" maxlength="200">
          <button class="btn sm" :title="t('common.remove')" :aria-label="t('common.remove')" @click="remove(i)">✕</button>
        </template>
      </div>
      <p v-else class="empty muted">{{ t("settings.pronunciation.empty") }}</p>
      <div><button class="btn md dashed" @click="add">+ {{ t("settings.pronunciation.add") }}</button></div>
      <span v-if="duplicate" class="error">{{ t("settings.pronunciation.duplicate", { word: duplicate }) }}</span>
    </div>

    <div class="field">
      <label>{{ t("settings.pronunciation.try") }}</label>
      <span class="hint">{{ t("settings.pronunciation.tryHint") }}</span>
      <textarea v-model="sample" class="textarea" rows="2" :placeholder="t('settings.pronunciation.tryPlaceholder')" />
      <div v-if="spoken" class="result">
        <span class="eyebrow">{{ t("settings.pronunciation.voiceGets") }}</span>
        <p>{{ spoken.text }}</p>
        <span class="hint">
          {{ spoken.applied.length ? t("settings.pronunciation.applied", { words: spoken.applied.join(", ") }) : t("settings.pronunciation.noneApplied") }}
        </span>
      </div>
    </div>

    <div class="submit">
      <button class="btn xl" :class="dirty ? 'red' : 'off'" :disabled="busy || !dirty || !!duplicate" @click="save">
        {{ busy ? t("common.saving") : dirty ? t("common.save") : t("settings.savedState") }}
      </button>
    </div>
  </template>
</template>

<style scoped>
.intro { font-size: 14px; line-height: 1.5; margin: -8px 0 0; }
.field { display: flex; flex-direction: column; gap: 8px; }
.field label { font-size: 13.5px; font-weight: 600; }
.hint { font-size: 12.5px; color: var(--faint); margin-top: -4px; }
.grid { display: grid; grid-template-columns: 1fr 1fr 1.3fr auto; gap: 6px 8px; align-items: center; }
.grid .input { min-width: 0; }
.grid .btn { height: 38px; }
.empty { margin: 0; font-size: 13.5px; }
.error { font-size: 12.5px; color: var(--red-dark); }
.result { display: flex; flex-direction: column; gap: 6px; padding: 12px 14px; background: var(--bg-soft); border: 1px dashed var(--dash); border-radius: 4px; }
.result p { margin: 0; font-size: 14.5px; line-height: 1.5; }
.result .hint { margin-top: 0; }
.submit { display: flex; gap: 10px; padding-top: 8px; border-top: 1px solid var(--line-soft); }
.btn.off { background: var(--toggle-off); border-color: var(--toggle-off); color: #fff; }
</style>
