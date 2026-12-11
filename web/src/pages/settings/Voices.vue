<script setup lang="ts">
/**
 * Les voix de synthèse du studio : les écouter, les exporter en archive (sauvegarde, autre poste), en
 * importer depuis une archive ou depuis la prise et sa fiche (settings/voices.py).
 */
import { onMounted, onUnmounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import ConfirmX from "../../components/ConfirmX.vue";
import { api, del, putJson } from "../../lib/api";
import { say, speaking, speechActivity, stopSpeech, type SpeechStatus } from "../../lib/speech";
import { toast } from "../../lib/toast";
import { droppedFiles, upload } from "../../lib/upload";

type Tuning = { temperature: number; steps: number; preset: string };
type Voice = { id: string; nom: string; duree_s?: number; accord_de: string; quand?: string; prise?: string; tuning: Tuning };
type Presets = { presets: { key: string; label: string; temperature: number; steps: number }[]; temperatures: number[]; steps: number[] };
type Imported = { imported: string[]; replaced: string[]; voices: Voice[] };

const { t, locale } = useI18n();
const voices = ref<Voice[] | null>(null);
const busy = ref(false);
const over = ref(false);
const input = ref<HTMLInputElement>();
/** Les préréglages de génération (atelier radio, haprod d'origine) et les valeurs proposées. */
const presets = ref<Presets | null>(null);

/** Le moteur de voix : quelle voix est prête, laquelle sert par défaut. */
const speech = ref<SpeechStatus | null>(null);
const prepared = (v: Voice) => !!speech.value?.voices.find((s) => s.id === v.id)?.prepared;
onUnmounted(stopSpeech);

async function refreshSpeech() {
  try {
    speech.value = await api<SpeechStatus>("/api/settings/speech");
  } catch {
    speech.value = null;
  }
}

onMounted(async () => {
  try {
    voices.value = await api<Voice[]>("/api/settings/voices");
  } catch (e) {
    toast((e as Error).message, true);
  }
  refreshSpeech();
  try {
    presets.value = await api<Presets>("/api/settings/voices/tuning");
  } catch {
    presets.value = null;
  }
});

/** Change les réglages d'une voix : un préréglage, ou une température et des étapes. */
async function tune(v: Voice, values: Record<string, unknown>) {
  try {
    voices.value = await putJson<Voice[]>(`/api/settings/voices/${v.id}/tuning`, values);
    toast(t("settings.voices.tuned", { name: v.nom }));
  } catch (e) {
    toast((e as Error).message, true);
  }
}

/** Faire dire une phrase d'essai : la première fois, la voix se prépare (et le modèle se télécharge). */
async function tryVoice(v: Voice) {
  await say(`voice-${v.id}`, t("settings.voices.sample"), { voice: v.id });
  refreshSpeech();
}

async function makeDefault(v: Voice) {
  try {
    speech.value = await putJson<SpeechStatus>("/api/settings/voices/default", { id: v.id });
  } catch (e) {
    toast((e as Error).message, true);
  }
}

async function send(files: File[]) {
  if (!files.length || busy.value) return;
  busy.value = true;
  try {
    const r = await upload<Imported>("/api/settings/voices/import", files);
    voices.value = r.voices;
    refreshSpeech();
    const parts = [];
    if (r.imported.length) parts.push(t("settings.voices.imported", { names: r.imported.join(", ") }, r.imported.length));
    if (r.replaced.length) parts.push(t("settings.voices.replaced", { names: r.replaced.join(", ") }, r.replaced.length));
    toast(parts.join(" · "));
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

function picked(e: Event) {
  const el = e.target as HTMLInputElement;
  send(Array.from(el.files ?? []));
  el.value = "";
}

function dropped(e: DragEvent) {
  over.value = false;
  send(droppedFiles(e));
}

async function remove(v: Voice) {
  try {
    voices.value = await del<Voice[]>(`/api/settings/voices/${v.id}`);
    refreshSpeech();
    toast(t("settings.voices.removed", { name: v.nom }));
  } catch (e) {
    toast((e as Error).message, true);
  }
}

const day = (iso?: string) => (iso ? new Date(iso).toLocaleDateString(locale.value, { day: "numeric", month: "long", year: "numeric" }) : "");
</script>

<template>
  <template v-if="voices !== null">
    <p class="intro muted">{{ t("settings.voices.intro") }}</p>

    <div class="field">
      <label>{{ t("settings.voices.list") }}</label>
      <p v-if="!voices.length" class="empty muted">{{ t("settings.voices.empty") }}</p>
      <div v-for="v in voices" :key="v.id" class="voice">
        <div class="head">
          <span class="name">{{ v.nom }}</span>
          <span class="meta muted">
            {{ [v.duree_s ? t("settings.voices.seconds", { n: Math.round(v.duree_s) }) : "", day(v.quand)].filter(Boolean).join(" · ") }}
          </span>
          <span v-if="speech?.default === v.id" class="tag">{{ t("settings.voices.default") }}</span>
          <button v-else-if="speech && voices.length > 1" class="btn sm" @click="makeDefault(v)">{{ t("settings.voices.makeDefault") }}</button>
          <a class="btn sm" :href="`/api/settings/voices/${v.id}/export`" download>{{ t("settings.voices.export") }}</a>
          <ConfirmX :title="t('settings.voices.remove')" @confirm="remove(v)" />
        </div>
        <span class="consent muted">{{ t("settings.voices.consent", { who: v.accord_de }) }}</span>
        <audio controls preload="none" :src="`/api/settings/voices/${v.id}/audio`" />
        <div v-if="presets" class="tuning">
          <span class="muted small">{{ t("settings.voices.tuning") }}</span>
          <select :value="v.tuning.preset" @change="tune(v, { preset: ($event.target as HTMLSelectElement).value })">
            <option v-for="p in presets.presets" :key="p.key" :value="p.key">
              {{ t(`settings.voices.presets.${p.key}`) }} · {{ t("settings.voices.values", { temp: p.temperature, steps: p.steps }) }}
            </option>
            <option v-if="v.tuning.preset === 'custom'" value="custom" disabled>{{ t("settings.voices.presets.custom") }}</option>
          </select>
          <select :value="v.tuning.temperature" :aria-label="t('settings.voices.temperature')" :title="t('settings.voices.temperatureHint')"
                  @change="tune(v, { temperature: Number(($event.target as HTMLSelectElement).value), steps: v.tuning.steps })">
            <option v-for="x in presets.temperatures" :key="x" :value="x">{{ t("settings.voices.temperatureValue", { n: x }) }}</option>
          </select>
          <select :value="v.tuning.steps" :aria-label="t('settings.voices.steps')" :title="t('settings.voices.stepsHint')"
                  @change="tune(v, { temperature: v.tuning.temperature, steps: Number(($event.target as HTMLSelectElement).value) })">
            <option v-for="x in presets.steps" :key="x" :value="x">{{ t("settings.voices.stepsValue", { n: x }, x) }}</option>
          </select>
        </div>
        <div v-if="speech?.installed && speech.model" class="try">
          <button class="btn sm" @click="tryVoice(v)">
            {{ speaking === `voice-${v.id}` ? `■ ${t("common.stop")}` : `▶ ${t("settings.voices.try")}` }}
          </button>
          <span class="muted small">
            {{ speaking === `voice-${v.id}` && speechActivity ? speechActivity : prepared(v) ? t("settings.voices.prepared") : t("settings.voices.notPrepared") }}
          </span>
        </div>
      </div>
    </div>

    <div class="field">
      <label>{{ t("settings.voices.import") }}</label>
      <span class="hint">{{ t("settings.voices.importHint") }}</span>
      <div class="drop" :class="{ over }" @dragover.prevent="over = true" @dragleave="over = false" @drop.prevent="dropped">
        <input ref="input" type="file" multiple accept=".zip,.wav,.json" hidden @change="picked">
        <button class="btn md" :disabled="busy" @click="input?.click()">
          {{ busy ? t("settings.voices.importing") : t("settings.voices.choose") }}
        </button>
        <span class="muted">{{ t("settings.voices.orDrop") }}</span>
      </div>
      <span class="hint">{{ t("settings.voices.consentRule") }}</span>
    </div>
  </template>
</template>

<style scoped>
.intro { font-size: 14px; line-height: 1.5; margin: -8px 0 0; }
.field { display: flex; flex-direction: column; gap: 8px; }
.field label { font-size: 13.5px; font-weight: 600; }
.hint { font-size: 12.5px; color: var(--faint); margin-top: -4px; }
.empty { margin: 0; font-size: 13.5px; }
.voice { display: flex; flex-direction: column; gap: 6px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 4px; }
.head { display: flex; align-items: center; gap: 10px; }
.name { font-size: 14.5px; font-weight: 600; }
.meta { flex: 1; font-size: 12.5px; }
.consent { font-size: 12.5px; }
.voice audio { width: 100%; height: 34px; margin-top: 2px; }
.try, .tuning { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.small { font-size: 12.5px; }
.tag { font-size: 11.5px; padding: 1px 7px; border: 1px solid var(--dash); border-radius: 999px; color: var(--muted); }
a.btn { text-decoration: none; display: inline-flex; align-items: center; }
.drop { display: flex; align-items: center; gap: 12px; padding: 16px; border: 1px dashed var(--dash); border-radius: 4px; font-size: 13px; }
.drop.over { background: var(--bg-soft); border-color: var(--faint); }
.drop + .hint { margin-top: 0; }
</style>
