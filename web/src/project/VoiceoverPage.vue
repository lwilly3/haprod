<script setup lang="ts">
/**
 * L'épisode sans tournage : le script du projet est dit par une voix de synthèse, séquence par séquence, puis
 * devient un short vertical (projects/voiceover.py). Trois temps : le texte, la voix écoutée, le short.
 */
import { computed, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { api, del, post, putJson } from "../lib/api";
import { usePolling } from "../lib/composables";
import { duration as fmtDuration } from "../lib/format";
import { toast } from "../lib/toast";
import { upload } from "../lib/upload";
import { open, store } from "./store";

interface Sequence { id: string; title: string; text: string; words: number; status: "todo" | "ready" | "stale"; seconds: number | null; warnings: string[]; at: number | null }
interface Job { id: string; status: string; running: boolean; error: string | null; progress: number; activity: string | null; current: string | null }
interface Render { at: number; seconds: number; missing: string[]; redone: string[]; shown: string[]; shown_error: string | null; stale: boolean }
interface View {
  settings: { voice: string | null; title: string; kicker: string; numbers: boolean; music: string | null };
  speech: { installed: boolean; model: string | null; voices: { id: string; nom: string; prepared: boolean }[] };
  sequences: Sequence[]; seconds: number; voice_job: Job | null; render_job: Job | null; render: Render | null;
}

const { t } = useI18n();
const route = useRoute();
const pid = computed(() => String(route.params.pid));
const base = computed(() => `/api/projects/${pid.value}/voiceover`);
const view = ref<View | null>(null);
const title = ref("");
const kicker = ref("");
const musicInput = ref<HTMLInputElement>();

const voiceJob = computed(() => (view.value?.voice_job?.running ? view.value.voice_job : null));
const renderJob = computed(() => (view.value?.render_job?.running ? view.value.render_job : null));
const busy = computed(() => !!voiceJob.value || !!renderJob.value);
const waiting = computed(() => view.value?.sequences.filter((s) => s.status !== "ready") ?? []);
const canSpeak = computed(() => !!view.value?.speech.installed && !!view.value.speech.model && !!view.value.settings.voice);

function receive(v: View) {
  const first = !view.value;
  view.value = v;
  // les champs en cours de saisie ne sont pas écrasés par le rafraîchissement
  if (first || document.activeElement?.id !== "vo-title") title.value = v.settings.title;
  if (first || document.activeElement?.id !== "vo-kicker") kicker.value = v.settings.kicker;
}

watch(pid, async (id) => {
  view.value = null;
  if (store.project?.id !== id) await open(id);
}, { immediate: true });

usePolling(async () => {
  receive(await api<View>(base.value));
  return busy.value ? 1000 : 5000;
});

async function act(run: () => Promise<View>) {
  try {
    receive(await run());
  } catch (e) {
    toast((e as Error).message, true);
  }
}

const save = (values: Record<string, unknown>) => act(() => putJson<View>(base.value, values));
const speak = (ids?: string[]) => { stop(); return act(() => post<View>(`${base.value}/voice`, { sequences: ids ?? null })); };
const render = () => act(() => post<View>(`${base.value}/render`));
const cancel = () => act(() => post<View>(`${base.value}/cancel`));

function pickMusic(e: Event) {
  const el = e.target as HTMLInputElement;
  const file = el.files?.[0];
  el.value = "";
  if (file) act(() => upload<View>(`${base.value}/music`, [file], "file"));
}
const removeMusic = () => act(() => del<View>(`${base.value}/music`));

/** L'écoute d'une séquence : une à la fois. */
const playing = ref<string | null>(null);
let player: HTMLAudioElement | null = null;
function stop() {
  player?.pause();
  player = null;
  playing.value = null;
}
function listen(s: Sequence) {
  if (playing.value === s.id) return stop();
  stop();
  player = new Audio(`${base.value}/audio/${s.id}?v=${s.at}`);
  player.onended = stop;
  playing.value = s.id;
  player.play().catch(stop);
}
onUnmounted(stop);

const statusLabel = (s: Sequence) => (voiceJob.value?.current === s.id ? t("voiceover.speaking")
  : s.status === "ready" ? fmtDuration(s.seconds ?? 0) : s.status === "stale" ? t("voiceover.stale") : t("voiceover.todo"));
const when = (at: number) => new Date(at * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
</script>

<template>
  <div class="page">
    <div class="titles">
      <span class="eyebrow">{{ store.project?.title }}</span>
      <span class="h1">{{ t("voiceover.title") }}</span>
      <p class="intro muted">{{ t("voiceover.intro") }}</p>
    </div>

    <template v-if="view">
      <p v-if="!view.speech.installed" class="notice">{{ t("voiceover.notInstalled") }}</p>
      <p v-else-if="!view.speech.model" class="notice">{{ t("voiceover.noModel") }}</p>
      <p v-else-if="!view.speech.voices.length" class="notice">
        {{ t("voiceover.noVoice") }} <RouterLink to="/settings/voices">{{ t("voiceover.openVoices") }}</RouterLink>
      </p>

      <section class="block">
        <div class="block-head">
          <span class="step-n">1</span>
          <span class="h2">{{ t("voiceover.text") }}</span>
          <span class="spacer" />
          <RouterLink class="btn sm" :to="`/p/${pid}/script`">{{ t("voiceover.editScript") }}</RouterLink>
        </div>
        <p v-if="!view.sequences.length" class="empty muted">{{ t("voiceover.empty") }}</p>
        <template v-else>
          <div class="bar">
            <label class="inline">
              <span class="muted">{{ t("voiceover.voice") }}</span>
              <select class="input" :value="view.settings.voice" :disabled="busy" @change="save({ voice: ($event.target as HTMLSelectElement).value })">
                <option v-for="v in view.speech.voices" :key="v.id" :value="v.id">{{ v.nom }}</option>
              </select>
            </label>
            <span class="spacer" />
            <span v-if="voiceJob" class="muted small">{{ t("voiceover.speakingAll", { pct: Math.round(voiceJob.progress * 100) }) }}</span>
            <button v-if="voiceJob" class="btn md" @click="cancel">{{ t("common.stop") }}</button>
            <button v-else class="btn md dark" :disabled="busy || !canSpeak || !waiting.length" @click="speak()">
              {{ waiting.length ? t("voiceover.speakWaiting", { n: waiting.length }, waiting.length) : t("voiceover.allSpoken") }}
            </button>
          </div>
          <div v-for="s in view.sequences" :key="s.id" class="seq" :class="s.status">
            <div class="seq-head">
              <span class="seq-title">{{ s.title || t("voiceover.untitled") }}</span>
              <span class="tag" :class="s.status">{{ statusLabel(s) }}</span>
              <span class="spacer" />
              <button class="btn sm" :disabled="s.status === 'todo'" @click="listen(s)">
                {{ playing === s.id ? `■ ${t("common.stop")}` : `▶ ${t("common.play")}` }}
              </button>
              <button class="btn sm" :disabled="busy || !canSpeak" @click="speak([s.id])">
                {{ s.status === "todo" ? t("voiceover.speak") : t("voiceover.speakAgain") }}
              </button>
            </div>
            <p class="seq-text">{{ s.text }}</p>
            <p v-for="w in s.warnings" :key="w" class="warn">{{ w }}</p>
          </div>
          <p v-if="view.voice_job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.voice_job.error }) }}</p>
          <span class="hint">{{ t("voiceover.textHint") }} <RouterLink to="/settings/pronunciation">{{ t("voiceover.openLexicon") }}</RouterLink></span>
        </template>
      </section>

      <section v-if="view.sequences.length" class="block">
        <div class="block-head">
          <span class="step-n">2</span>
          <span class="h2">{{ t("voiceover.short") }}</span>
        </div>
        <div class="fields">
          <label class="fld">
            <span>{{ t("voiceover.kicker") }}</span>
            <input id="vo-kicker" v-model="kicker" class="input" maxlength="120" :disabled="busy" @change="save({ kicker })">
          </label>
          <label class="fld wide">
            <span>{{ t("voiceover.slideTitle") }}</span>
            <input id="vo-title" v-model="title" class="input" maxlength="120" :disabled="busy" :placeholder="t('voiceover.noSlide')" @change="save({ title })">
          </label>
        </div>
        <label class="check">
          <input type="checkbox" :checked="view.settings.numbers" :disabled="busy" @change="save({ numbers: ($event.target as HTMLInputElement).checked })">
          <span>{{ t("voiceover.numbers") }}</span>
        </label>
        <div class="bar">
          <span class="muted">{{ t("voiceover.music") }}</span>
          <span>{{ view.settings.music ?? t("voiceover.musicPad") }}</span>
          <input ref="musicInput" type="file" accept="audio/*,.mp3,.wav,.m4a,.ogg,.flac" hidden @change="pickMusic">
          <button class="btn sm" :disabled="busy" @click="musicInput?.click()">{{ t("voiceover.musicChoose") }}</button>
          <button v-if="view.settings.music" class="btn sm" :disabled="busy" @click="removeMusic">{{ t("common.remove") }}</button>
        </div>
        <div class="bar">
          <button v-if="renderJob" class="btn lg" @click="cancel">{{ t("common.stop") }}</button>
          <button v-else class="btn lg red" :disabled="busy || !!waiting.length" @click="render">
            {{ view.render ? t("voiceover.renderAgain") : t("voiceover.render") }}
          </button>
          <span v-if="renderJob" class="muted small">{{ renderJob.activity ?? t("voiceover.queued") }} · {{ Math.round(renderJob.progress * 100) }} %</span>
          <span v-else-if="waiting.length" class="muted small">{{ t("voiceover.renderNeedsVoice", { n: waiting.length }, waiting.length) }}</span>
          <span v-else class="muted small">{{ t("voiceover.duration", { d: fmtDuration(view.seconds) }) }}</span>
        </div>
        <p v-if="view.render_job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.render_job.error }) }}</p>
      </section>

      <section v-if="view.render" class="block">
        <div class="block-head">
          <span class="step-n">3</span>
          <span class="h2">{{ t("voiceover.result") }}</span>
          <span class="muted small">{{ when(view.render.at) }} · {{ fmtDuration(view.render.seconds) }}</span>
          <span class="spacer" />
          <a class="btn sm" :href="`${base}/video`" :download="`${store.project?.title ?? 'short'}.mp4`">{{ t("voiceover.download") }}</a>
        </div>
        <p v-if="view.render.stale" class="warn">{{ t("voiceover.renderStale") }}</p>
        <div class="result">
          <video :key="view.render.at" class="video" controls preload="metadata" :src="`${base}/video?v=${view.render.at}`" />
          <div class="notes">
            <p v-if="view.render.missing.length" class="warn">{{ t("voiceover.missing") }}</p>
            <ul v-if="view.render.missing.length"><li v-for="m in view.render.missing" :key="m">{{ m }}</li></ul>
            <p v-else class="ok">{{ t("voiceover.allSaid") }}</p>
            <p v-if="view.render.redone.length" class="muted">{{ t("voiceover.redone", { names: view.render.redone.join(", ") }) }}</p>
            <p v-if="view.render.shown.length" class="muted">{{ t("voiceover.shown", { changes: view.render.shown.join(" · ") }) }}</p>
            <p v-if="view.render.shown_error" class="warn">{{ t("voiceover.shownError", { error: view.render.shown_error }) }}</p>
            <p class="hint">{{ t("voiceover.listenRule") }}</p>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.page { flex: 1; overflow: auto; padding: 32px 40px 56px; display: flex; flex-direction: column; gap: 20px; }
.page > * { max-width: 900px; width: 100%; }
.titles { display: flex; flex-direction: column; gap: 4px; }
.intro { margin: 6px 0 0; font-size: 14px; line-height: 1.5; }
.notice { margin: 0; padding: 10px 14px; border: 1px dashed var(--dash); border-radius: 4px; font-size: 13.5px; }
.block { display: flex; flex-direction: column; gap: 10px; padding: 16px 18px; border: 1px solid var(--line); border-radius: 6px; }
.block-head { display: flex; align-items: center; gap: 10px; }
.step-n { width: 22px; height: 22px; border-radius: 999px; background: var(--ink); color: #fff; font-size: 12px; font-weight: 600; display: inline-flex; align-items: center; justify-content: center; }
.h2 { font-size: 16px; font-weight: 600; }
.spacer { flex: 1; }
.small { font-size: 12.5px; }
.empty { margin: 0; font-size: 13.5px; }
.bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 13.5px; }
.inline { display: inline-flex; align-items: center; gap: 8px; }
.inline .input { width: 220px; }
.seq { display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; border: 1px solid var(--line-soft); border-radius: 4px; }
.seq.stale { border-style: dashed; border-color: var(--dash); }
.seq-head { display: flex; align-items: center; gap: 8px; }
.seq-title { font-size: 14px; font-weight: 600; }
.seq-text { margin: 0; font-size: 13.5px; line-height: 1.5; white-space: pre-line; color: var(--muted); }
.tag { font-size: 11.5px; padding: 1px 7px; border: 1px solid var(--dash); border-radius: 999px; color: var(--muted); }
.tag.ready { border-color: var(--line-strong); color: var(--ink); }
.tag.stale { color: var(--red-dark); border-color: var(--red-dark); }
.warn { margin: 0; font-size: 12.5px; color: var(--red-dark); }
.ok { margin: 0; font-size: 13px; }
.hint { font-size: 12.5px; color: var(--faint); }
.fields { display: flex; gap: 12px; flex-wrap: wrap; }
.fld { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; color: var(--muted); flex: 1; min-width: 200px; }
.fld.wide { flex: 2; }
.check { display: flex; align-items: center; gap: 8px; font-size: 13.5px; }
.result { display: flex; gap: 18px; align-items: flex-start; }
.video { width: 225px; aspect-ratio: 9 / 16; background: #000; border-radius: 4px; flex: none; }
.notes { display: flex; flex-direction: column; gap: 8px; font-size: 13px; line-height: 1.5; }
.notes p, .notes ul { margin: 0; }
.notes ul { padding-left: 18px; color: var(--red-dark); }
a.btn { text-decoration: none; display: inline-flex; align-items: center; }
</style>
