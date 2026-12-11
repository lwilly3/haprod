<script setup lang="ts">
/**
 * La chronique du soir en audio-vidéo : un format à part, séparé des shorts (backend : modules/chronicles).
 * Étape 1 : coller le texte publié, l'adapter à l'oral (l'assistant), relire côte à côte, valider, faire dire.
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { api, del, post, putJson } from "../lib/api";
import { toast } from "../lib/toast";

type Job = { status: string; running: boolean; error: string | null; progress: number; activity: string | null } | null;
type Paragraph = { id: string; text: string };
type AdaptedParagraph = { id: string; source: string; spoken: string; changes: string };
type Flag = { paragraph: string; sentence: string; why: string };
type Chronicle = {
  id: string; source: string; stage: "received" | "adapted" | "approved" | "voiced";
  received: { day: string; title: string; question: string | null; paragraphs: Paragraph[];
    published_parts: { rubric: string; closing: string; hashtags_line: string } };
  adapted: { intro: string; question: string; closing: string; paragraphs: AdaptedParagraph[]; to_verify: Flag[]; removed: Flag[] } | null;
  review: { approved_at?: number };
  voice: { file?: string; seconds?: number; profile?: string; tuning?: { temperature: number; steps: number };
    missing?: { segment: string; passages: string[] }[] };
  stale: string[];
  jobs: { adapt: Job; voice: Job };
};
type Listing = { chronicles: { id: string; day: string; title: string; stage: string }[];
  settings: { voice: string | null; profile: string };
  voices: { id: string; nom: string }[]; profiles: { key: string; temperature: number; steps: number }[] };

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const listing = ref<Listing | null>(null);
const current = ref<Chronicle | null>(null);
const form = reactive({ title: "", day: new Date().toISOString().slice(0, 10), text: "" });
const busy = ref(false);
const audioKey = ref(0);
let timer: number | undefined;

const cid = computed(() => (route.params.cid as string | undefined) || null);
const running = computed(() => !!(current.value?.jobs.adapt?.running || current.value?.jobs.voice?.running));

async function loadList() {
  listing.value = await api<Listing>("/api/chronicles");
}
async function loadCurrent() {
  if (!cid.value) { current.value = null; return; }
  const was = current.value?.jobs.voice?.running;
  current.value = await api<Chronicle>(`/api/chronicles/${cid.value}`);
  if (was && !current.value.jobs.voice?.running) audioKey.value++;
}
async function act(fn: () => Promise<Chronicle>) {
  busy.value = true;
  try { current.value = await fn(); } catch (e) { toast((e as Error).message, true); } finally { busy.value = false; }
}

async function paste() {
  if (!form.text.trim()) return;
  busy.value = true;
  try {
    const made = await post<Chronicle>("/api/chronicles", { ...form });
    form.text = ""; form.title = "";
    await loadList();
    router.push(`/chroniques/${made.id}`);
  } catch (e) { toast((e as Error).message, true); } finally { busy.value = false; }
}
async function saveSettings(values: Record<string, unknown>) {
  try { await putJson("/api/chronicles/settings", values); await loadList(); await loadCurrent(); }
  catch (e) { toast((e as Error).message, true); }
}
const edit = (segment: string, text: string) => act(() => putJson<Chronicle>(`/api/chronicles/${cid.value}/adapted`, { segment, text }));
const approve = () => act(() => post<Chronicle>(`/api/chronicles/${cid.value}/approve`));
const speak = () => act(() => post<Chronicle>(`/api/chronicles/${cid.value}/voice`));
const readapt = () => act(() => post<Chronicle>(`/api/chronicles/${cid.value}/adapt`));
const cancel = () => act(() => post<Chronicle>(`/api/chronicles/${cid.value}/cancel`));
async function remove() {
  if (!window.confirm(t("chronicles.removeConfirm"))) return;
  await del(`/api/chronicles/${cid.value}`);
  await loadList();
  router.push("/chroniques");
}

/** Les lignes à relire : le texte reçu et le texte dit, segment par segment. */
const rows = computed(() => {
  const c = current.value;
  if (!c?.adapted) return [];
  const a = c.adapted;
  const parts = c.received.published_parts;
  return [
    { id: "intro", label: t("chronicles.segments.intro"), source: `${parts.rubric} — ${c.received.title}`, spoken: a.intro, changes: "" },
    ...a.paragraphs.map((p) => ({ id: p.id, label: p.id, source: p.source, spoken: p.spoken, changes: p.changes })),
    ...(c.received.question || a.question ? [{ id: "question", label: t("chronicles.segments.question"), source: c.received.question ?? "", spoken: a.question, changes: "" }] : []),
    { id: "closing", label: t("chronicles.segments.closing"), source: parts.closing, spoken: a.closing, changes: "" },
  ];
});
const flagged = (id: string) => (current.value?.adapted?.to_verify ?? []).some((f) => f.paragraph === id);
const day = (iso?: string) => (iso ? new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : "");

watch(cid, loadCurrent);
onMounted(async () => {
  await loadList();
  await loadCurrent();
  timer = window.setInterval(() => { if (running.value) loadCurrent().then(() => { if (!running.value) loadList(); }); }, 2000);
});
onBeforeUnmount(() => window.clearInterval(timer));
</script>

<template>
  <div class="page">
    <div class="head">
      <span class="h1">{{ t("chronicles.title") }}</span>
      <div v-if="listing" class="head-actions">
        <label class="inline">
          <span class="muted small">{{ t("chronicles.voice") }}</span>
          <select class="input" :value="listing.settings.voice" @change="saveSettings({ voice: ($event.target as HTMLSelectElement).value })">
            <option v-for="v in listing.voices" :key="v.id" :value="v.id">{{ v.nom }}</option>
          </select>
        </label>
        <select class="input" :value="listing.settings.profile" :aria-label="t('chronicles.profile')" @change="saveSettings({ profile: ($event.target as HTMLSelectElement).value })">
          <option v-for="p in listing.profiles" :key="p.key" :value="p.key">{{ t(`chronicles.profiles.${p.key}`) }} · {{ p.temperature }} · {{ p.steps }}</option>
        </select>
      </div>
    </div>
    <p class="intro muted">{{ t("chronicles.intro") }}</p>

    <!-- la liste et le collage -->
    <template v-if="!cid">
      <section class="card">
        <span class="h2">{{ t("chronicles.paste") }}</span>
        <div class="row">
          <input v-model="form.title" class="input" :placeholder="t('chronicles.titlePlaceholder')">
          <input v-model="form.day" class="input day" type="date">
        </div>
        <textarea v-model="form.text" class="input textarea" rows="10" :placeholder="t('chronicles.textPlaceholder')" />
        <span class="hint">{{ t("chronicles.pasteHint") }}</span>
        <div><button class="btn md dark" :disabled="busy || !form.text.trim()" @click="paste">{{ t("chronicles.adapt") }}</button></div>
      </section>
      <section v-if="listing?.chronicles.length" class="list">
        <RouterLink v-for="c in listing.chronicles" :key="c.id" :to="`/chroniques/${c.id}`" class="item">
          <span class="name">{{ c.title }}</span>
          <span class="meta">{{ day(c.day) }} · {{ t(`chronicles.stages.${c.stage}`) }}</span>
        </RouterLink>
      </section>
    </template>

    <!-- une chronique -->
    <template v-else-if="current">
      <div class="top">
        <RouterLink to="/chroniques" class="btn sm">← {{ t("chronicles.all") }}</RouterLink>
        <span class="name">{{ current.received.title }}</span>
        <span class="meta">{{ day(current.received.day) }} · {{ t(`chronicles.stages.${current.stage}`) }}</span>
        <span class="spacer" />
        <button class="btn sm" :disabled="busy || running" @click="readapt">{{ t("chronicles.readapt") }}</button>
        <button class="btn sm" :disabled="busy || running" @click="remove">{{ t("common.remove") }}</button>
      </div>

      <section v-for="(job, kind) in current.jobs" :key="kind">
        <div v-if="job?.running" class="bar">
          <span class="muted">{{ t(`chronicles.running.${kind}`) }} {{ job.activity ? `· ${job.activity}` : "" }}</span>
          <span class="spacer" />
          <button class="btn sm" @click="cancel">{{ t("common.stop") }}</button>
        </div>
        <p v-else-if="job?.error && job.status === 'error'" class="error">{{ t(`chronicles.failed.${kind}`) }} {{ job.error }}</p>
      </section>

      <template v-if="current.adapted">
        <section v-if="current.adapted.to_verify.length" class="card warn">
          <span class="h2">{{ t("chronicles.toVerify") }}</span>
          <p v-for="(f, i) in current.adapted.to_verify" :key="i" class="flag">
            <b>{{ f.paragraph }}</b> « {{ f.sentence }} » — {{ f.why }}
          </p>
        </section>

        <section class="review">
          <div class="rhead"><span>{{ t("chronicles.received") }}</span><span>{{ t("chronicles.spoken") }}</span></div>
          <div v-for="r in rows" :key="r.id" class="rrow" :class="{ flagged: flagged(r.id) }">
            <div class="src"><span class="seg">{{ r.label }}</span>{{ r.source }}</div>
            <div class="dst">
              <textarea class="input textarea" :value="r.spoken" :disabled="busy || running" rows="4"
                        @change="edit(r.id, ($event.target as HTMLTextAreaElement).value)" />
              <span v-if="r.changes" class="hint">{{ r.changes }}</span>
            </div>
          </div>
        </section>

        <section v-if="current.adapted.removed.length" class="card">
          <span class="h2">{{ t("chronicles.removed") }}</span>
          <p v-for="(f, i) in current.adapted.removed" :key="i" class="flag"><b>{{ f.paragraph }}</b> « {{ f.sentence }} » — {{ f.why }}</p>
        </section>

        <div class="bar">
          <button v-if="!current.review.approved_at" class="btn md dark" :disabled="busy || running" @click="approve">{{ t("chronicles.approve") }}</button>
          <span v-else class="muted">✓ {{ t("chronicles.approved") }}</span>
          <button class="btn md dark" :disabled="busy || running || !current.review.approved_at" @click="speak">
            {{ current.voice.file ? t("chronicles.speakAgain") : t("chronicles.speak") }}
          </button>
          <span v-if="!current.review.approved_at" class="hint">{{ t("chronicles.approveFirst") }}</span>
        </div>
      </template>

      <section v-if="current.voice.file" class="card">
        <span class="h2">{{ t("chronicles.voiceTitle") }}</span>
        <span class="meta">{{ t("chronicles.voiceMeta", { s: Math.round(current.voice.seconds ?? 0), profile: t(`chronicles.profiles.${current.voice.profile}`), temp: current.voice.tuning?.temperature, steps: current.voice.tuning?.steps }) }}</span>
        <audio :key="audioKey" controls :src="`/api/chronicles/${current.id}/audio?v=${audioKey}`" />
        <p v-if="current.stale.length" class="hint">{{ t("chronicles.stale", { n: current.stale.length }) }}</p>
        <p v-for="m in current.voice.missing ?? []" :key="m.segment" class="error">{{ t("chronicles.missing", { seg: m.segment, what: m.passages.join(", ") }) }}</p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.page { flex: 1; overflow: auto; padding: 32px 40px 56px; display: flex; flex-direction: column; gap: 18px; }
.page > * { max-width: 1100px; width: 100%; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }
.head-actions, .inline { display: flex; gap: 8px; align-items: center; }
.h1 { font-size: 26px; font-weight: 600; letter-spacing: -0.015em; }
.h2 { font-size: 16px; font-weight: 600; }
.intro { font-size: 14px; line-height: 1.5; margin: -8px 0 0; }
.card { border: 1px solid var(--line); border-radius: 4px; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.card.warn { border-color: #d9a400; background: #fff8e1; }
.row { display: flex; gap: 8px; }
.row .input { flex: 1; }
.row .day { flex: 0 0 170px; }
.textarea { font-size: 14px; line-height: 1.5; }
.hint { font-size: 12.5px; color: var(--faint); }
.list { display: flex; flex-direction: column; gap: 6px; }
.item { display: flex; justify-content: space-between; gap: 12px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 4px; text-decoration: none; color: inherit; }
.item:hover { background: var(--bg-soft); }
.top, .bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.spacer { flex: 1; }
.name { font-size: 17px; font-weight: 600; }
.meta { font-family: var(--mono); font-size: 12px; color: var(--faint); }
.flag { margin: 0; font-size: 13.5px; line-height: 1.5; }
.error { margin: 0; color: #b3261e; font-size: 13.5px; }
.review { display: flex; flex-direction: column; border: 1px solid var(--line); border-radius: 4px; }
.rhead, .rrow { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; padding: 12px 14px; }
.rhead { font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--faint); border-bottom: 1px solid var(--line); }
.rrow + .rrow { border-top: 1px solid var(--line-soft); }
.rrow.flagged { background: #fff8e1; }
.src { font-size: 14px; line-height: 1.55; white-space: pre-wrap; }
.seg { display: inline-block; margin-right: 8px; font-family: var(--mono); font-size: 11.5px; color: var(--faint); }
.dst { display: flex; flex-direction: column; gap: 6px; }
audio { width: 100%; }
</style>
