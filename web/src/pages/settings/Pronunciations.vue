<script setup lang="ts">
/**
 * Le lexique de prononciation : pour un mot que la voix de synthèse dit mal, l'écriture à lui donner.
 * L'écran garde le mot tel qu'il s'écrit ; seul le texte envoyé à la voix change (settings/pronunciation.py).
 */
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api, post, putJson } from "../../lib/api";
import { usePolling } from "../../lib/composables";
import { say, speaking, speechActivity, stopSpeech, type SpeechStatus } from "../../lib/speech";
import { toast } from "../../lib/toast";

type Entry = { written: string; spoken: string; note: string };
type Spoken = { text: string; applied: string[] };
type Proposal = { written: string; spoken: string; alternatives: string[]; ipa: string; why: string; source: string; sure: boolean };
type Scan = { id: string; status: string; error: string | null; text: string; activity?: string | null; result: { assistant: string; items: Proposal[] } | null };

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

/** L'écoute : possible dès que le moteur est installé et qu'une voix est là. */
const speech = ref<SpeechStatus | null>(null);
const voice = ref<string | null>(null);
const canListen = computed(() => !!speech.value?.installed && !!speech.value.model && !!voice.value);
onUnmounted(stopSpeech);

async function chooseVoice() {
  try {
    speech.value = await putJson<SpeechStatus>("/api/settings/voices/default", { id: voice.value });
  } catch (e) {
    toast((e as Error).message, true);
  }
}

onMounted(async () => {
  try {
    speech.value = await api<SpeechStatus>("/api/settings/speech");
    voice.value = speech.value.default;
  } catch {
    speech.value = null;
  }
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

/** Le repérage : l'assistant lit un texte et propose une écriture pour les mots que la voix dirait mal. */
const scanText = ref("");
const scan = ref<Scan | null>(null);
const scanning = computed(() => !!scan.value && !["done", "error", "cancelled"].includes(scan.value.status));
/** Les propositions pas encore traitées : ni ajoutées au lexique, ni écartées. */
const dismissed = ref<string[]>([]);
const proposals = computed(() => (scan.value?.status === "done" ? scan.value.result?.items ?? [] : []).filter((p) =>
  !dismissed.value.includes(p.written) && !entries.value.some((e) => e.written.trim().toLowerCase() === p.written.toLowerCase())));

usePolling(async () => {
  const fresh = await api<Scan | null>("/api/settings/pronunciations/scan");
  if (fresh?.id !== scan.value?.id) dismissed.value = [];
  scan.value = fresh;
  if (fresh && !scanText.value) scanText.value = fresh.text;
  return scanning.value ? 1500 : 8000;
});

async function startScan() {
  try {
    dismissed.value = [];
    scan.value = await post<Scan>("/api/settings/pronunciations/scan", { text: scanText.value });
  } catch (e) {
    toast((e as Error).message, true);
  }
}

/** Accepter une proposition l'ajoute aux lignes : elle reste à enregistrer, et se corrige avant. */
function accept(p: Proposal, spoken: string) {
  entries.value.push({ written: p.written, spoken, note: [p.ipa && `[${p.ipa}]`, p.why].filter(Boolean).join(" ") });
}

/** La phrase du texte analysé où se trouve le mot : une écriture s'écoute mieux dans sa phrase que seule. */
function sentenceOf(word: string) {
  const lower = word.toLowerCase();
  return scanText.value.split(/(?<=[.!?…])\s+|\n+/).find((part) => part.toLowerCase().includes(lower))?.trim() ?? word;
}

/** Écouter une écriture proposée, sans l'ajouter : elle remplace le mot le temps de l'écoute. */
function hear(p: Proposal, candidate: string) {
  const others = complete.value.filter((e) => e.written.trim().toLowerCase() !== p.written.toLowerCase());
  say(`${p.written}→${candidate}`, sentenceOf(p.written), { voice: voice.value, entries: [...others, { written: p.written, spoken: candidate }] });
}

const host = (url: string) => url.replace(/^https?:\/\/(www\.)?/, "").split("/")[0];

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
        <span />
        <template v-for="(e, i) in entries" :key="i">
          <input v-model="e.written" class="input" :placeholder="t('settings.pronunciation.writtenPlaceholder')" maxlength="80">
          <input v-model="e.spoken" class="input" :placeholder="t('settings.pronunciation.spokenPlaceholder')" maxlength="80">
          <input v-model="e.note" class="input" :placeholder="t('settings.pronunciation.notePlaceholder')" maxlength="200">
          <button class="btn sm" :disabled="!canListen || !e.spoken.trim()" :title="t('settings.pronunciation.listenWord')"
                  :aria-label="t('settings.pronunciation.listenWord')" @click="say(`row-${i}`, e.spoken, { voice, entries: [] })">
            {{ speaking === `row-${i}` ? "■" : "▶" }}
          </button>
          <button class="btn sm" :title="t('common.remove')" :aria-label="t('common.remove')" @click="remove(i)">✕</button>
        </template>
      </div>
      <p v-else class="empty muted">{{ t("settings.pronunciation.empty") }}</p>
      <div><button class="btn md dashed" @click="add">+ {{ t("settings.pronunciation.add") }}</button></div>
      <span v-if="duplicate" class="error">{{ t("settings.pronunciation.duplicate", { word: duplicate }) }}</span>
    </div>

    <div class="field">
      <label>{{ t("settings.pronunciation.scan") }}</label>
      <span class="hint">{{ t("settings.pronunciation.scanHint") }}</span>
      <textarea v-model="scanText" class="textarea" rows="4" :placeholder="t('settings.pronunciation.scanPlaceholder')" />
      <div class="scan-row">
        <button class="btn md dark" :disabled="scanning || !scanText.trim()" @click="startScan">
          {{ scanning ? t("settings.pronunciation.scanning") : t("settings.pronunciation.scanStart") }}
        </button>
        <span v-if="scanning" class="muted small">{{ scan?.activity ?? t("settings.pronunciation.scanWait") }}</span>
        <span v-else-if="scan?.status === 'error'" class="error">{{ scan.error }}</span>
        <span v-else-if="scan?.status === 'done' && !scan.result?.items.length" class="muted small">{{ t("settings.pronunciation.scanNone") }}</span>
        <span v-else-if="scan?.status === 'done' && !proposals.length" class="muted small">{{ t("settings.pronunciation.scanAllDone") }}</span>
      </div>
      <div v-for="p in proposals" :key="p.written" class="proposal">
        <div class="p-head">
          <span class="word">{{ p.written }}</span>
          <span v-if="p.ipa" class="ipa">[{{ p.ipa }}]</span>
          <span v-if="!p.sure" class="unsure">{{ t("settings.pronunciation.unsure") }}</span>
          <span class="spacer" />
          <button class="btn sm" @click="dismissed.push(p.written)">{{ t("common.dismiss") }}</button>
        </div>
        <span class="why muted">
          {{ p.why }}
          <a v-if="p.source" :href="p.source" target="_blank" rel="noopener">{{ host(p.source) }}</a>
        </span>
        <div class="choices">
          <span class="muted small">{{ t("settings.pronunciation.choose") }}</span>
          <span v-for="c in [p.spoken, ...p.alternatives]" :key="c" class="pair">
            <button class="btn sm" :disabled="!canListen" :title="t('settings.pronunciation.listenInSentence')"
                    :aria-label="t('settings.pronunciation.listenInSentence')" @click="hear(p, c)">
              {{ speaking === `${p.written}→${c}` ? "■" : "▶" }}
            </button>
            <button class="btn sm choice" :title="t('settings.pronunciation.keep')" @click="accept(p, c)">{{ c }}</button>
          </span>
        </div>
      </div>
      <span v-if="proposals.length" class="hint after">{{ t("settings.pronunciation.scanRule", { assistant: scan?.result?.assistant }) }}</span>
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
        <div class="scan-row">
          <button class="btn md" :disabled="!canListen" @click="say('sample', sample, { voice, entries: complete })">
            {{ speaking === "sample" ? `■ ${t("common.stop")}` : `▶ ${t("common.play")}` }}
          </button>
          <span v-if="speaking === 'sample' && speechActivity" class="muted small">{{ speechActivity }}</span>
        </div>
      </div>
    </div>

    <div v-if="speech" class="field">
      <label>{{ t("settings.pronunciation.listen") }}</label>
      <span v-if="!speech.installed" class="hint">{{ t("settings.pronunciation.listenNotInstalled") }}</span>
      <span v-else-if="!speech.model" class="hint">{{ t("settings.pronunciation.listenNoModel") }}</span>
      <span v-else-if="!speech.voices.length" class="hint">{{ t("settings.pronunciation.listenNoVoice") }}</span>
      <template v-else>
        <span class="hint">{{ t("settings.pronunciation.listenHint") }}</span>
        <div class="scan-row">
          <select v-model="voice" class="input voice" @change="chooseVoice">
            <option v-for="v in speech.voices" :key="v.id" :value="v.id">{{ v.nom }}</option>
          </select>
          <span v-if="speaking && speechActivity" class="muted small">{{ speechActivity }}</span>
        </div>
      </template>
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
.grid { display: grid; grid-template-columns: 1fr 1fr 1.3fr auto auto; gap: 6px 8px; align-items: center; }
.grid .input { min-width: 0; }
.grid .btn { height: 38px; }
.empty { margin: 0; font-size: 13.5px; }
.error { font-size: 12.5px; color: var(--red-dark); }
.result { display: flex; flex-direction: column; gap: 6px; padding: 12px 14px; background: var(--bg-soft); border: 1px dashed var(--dash); border-radius: 4px; }
.result p { margin: 0; font-size: 14.5px; line-height: 1.5; }
.result .hint { margin-top: 0; }
.scan-row { display: flex; align-items: center; gap: 12px; }
.small { font-size: 12.5px; }
.proposal { display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; background: var(--bg-soft); border: 1px dashed var(--dash); border-radius: 4px; }
.p-head { display: flex; align-items: center; gap: 8px; }
.p-head .spacer { flex: 1; }
.word { font-size: 14.5px; font-weight: 600; }
.ipa { font-family: var(--mono); font-size: 12.5px; color: var(--muted); }
.choices { display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap; margin-top: 2px; }
.pair { display: inline-flex; gap: 3px; }
.voice { width: 260px; }
.choice { font-weight: 600; color: var(--red-dark); }
.why a { margin-left: 4px; }
.unsure { font-size: 11.5px; padding: 1px 7px; border: 1px solid var(--dash); border-radius: 999px; color: var(--muted); }
.why { font-size: 12.5px; line-height: 1.45; }
.hint.after { margin-top: 0; }
.submit { display: flex; gap: 10px; padding-top: 8px; border-top: 1px solid var(--line-soft); }
.btn.off { background: var(--toggle-off); border-color: var(--toggle-off); color: #fff; }
</style>
