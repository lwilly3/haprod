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
type MontageBlock = "lower-third" | "kinetic-type" | "photo-push" | "waveform";
type PhotoPlacement = "full" | "framed";
type PhotoFraming = { "16x9": PhotoPlacement; "9x16": PhotoPlacement; reason: string };
type CreativeDirection = { motif: "comparison" | "documentary" | "phrase" | "headline"; unit?: string | null; intent: string; reason: string };
type CreativeReview = { status: "reviewed" | "unavailable"; summary: string; notes: string[] };
type Chronicle = {
  id: string; source: string; stage: "received" | "adapted" | "approved" | "voiced" | "rendered";
  received: { day: string; title: string; question: string | null; paragraphs: Paragraph[];
    published_parts: { rubric: string; closing: string; hashtags_line: string } };
  adapted: { intro: string; question: string; closing: string; paragraphs: AdaptedParagraph[]; to_verify: Flag[]; removed: Flag[] } | null;
  review: { approved_at?: number };
  voice: { file?: string; seconds?: number; profile?: string; tuning?: { temperature: number; steps: number };
    missing?: { segment: string; passages: string[] }[] };
  stale: string[];
  render_stale: boolean;
  design?: { identity?: "onde" | "atlas" | "repere" | "cahier"; identity_reason?: string;
    base: string; thumbnail: string; cover: string; reasons: string; slides: { topic: string; template: string }[] };
  render?: { at: number; seconds: number; files: Record<string, { file: string; bytes: number }> };
  design_detail?: {
    creative?: CreativeDirection;
    creative_review?: CreativeReview;
    units?: { id: string; label?: string; block?: MontageBlock | null; block_reason?: string | null;
      image_framing?: PhotoFraming | null }[];
    images?: Record<string, { why: string; images: { url: string; page: string; credit: string; license: string; illustration: boolean; shows: string }[] }>;
  };
  jobs: { adapt: Job; voice: Job; render: Job };
  /** Une chronique reçue du serveur : sa commande, ce qu'elle attend d'une personne, son dépôt. */
  order?: { id: number; deadline: string | null; trial: boolean; state: "open" | "delivered" | "refused" | "withdrawn" | "lost";
    waiting: "review" | "video" | null;
    rework?: { rewrite: boolean; instructions: string; remarks: { id: number; type: string; topic: string | null; paragraph: string | null; thumbnail: boolean; text: string }[] } };
  gate: "review" | "video" | null;
  delivery?: { approved_at: number; render_at: number };
  deposit?: { short_id: number; at: number; warnings: string[] };
};
type Listing = { chronicles: { id: string; day: string; title: string; stage: string; order: { id: number; state: string; waiting: string | null } | null }[];
  settings: { voice: string | null; profile: string; bed: string; images: string }; beds: string[]; image_modes: string[];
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
const running = computed(() => !!(current.value?.jobs.adapt?.running || current.value?.jobs.voice?.running || current.value?.jobs.render?.running));
const montageBlocks = computed(() => (current.value?.design_detail?.units ?? []).flatMap((unit, index) => {
  if (!unit.block) return [];
  return [{
    id: unit.id,
    name: t(`chronicles.montage.blocks.${unit.block}`),
    subject: unit.label || t("chronicles.montage.subject", { n: index + 1 }),
    reason: unit.block_reason,
  }];
}));
const photoFramings = computed(() => (current.value?.design_detail?.units ?? []).flatMap((unit, index) => {
  const framing = unit.image_framing;
  if (!framing) return [];
  const horizontal = t(`chronicles.photoFraming.modes.${framing["16x9"]}`);
  const vertical = t(`chronicles.photoFraming.modes.${framing["9x16"]}`);
  return [{
    id: unit.id,
    subject: unit.label || t("chronicles.montage.subject", { n: index + 1 }),
    placement: framing["16x9"] === framing["9x16"] ? horizontal : t("chronicles.photoFraming.byFormat", { horizontal, vertical }),
    reason: framing.reason,
  }];
}));
const creative = computed(() => current.value?.design_detail?.creative);
const creativeTopic = computed(() => current.value?.design_detail?.units?.find(unit => unit.id === creative.value?.unit)?.label);
const creativeReview = computed(() => current.value?.design_detail?.creative_review);

async function loadList() {
  listing.value = await api<Listing>("/api/chronicles");
}
async function loadCurrent() {
  if (!cid.value) { current.value = null; return; }
  const was = current.value?.jobs.voice?.running || current.value?.jobs.render?.running;
  current.value = await api<Chronicle>(`/api/chronicles/${cid.value}`);
  if (was && !current.value.jobs.voice?.running && !current.value.jobs.render?.running) audioKey.value++;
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
const deliver = () => act(() => post<Chronicle>(`/api/chronicles/${cid.value}/deliver`));
const renderVideo = () => act(() => post<Chronicle>(`/api/chronicles/${cid.value}/render`));
const fileUrl = (name: string) => `/api/chronicles/${cid.value}/files/${name}?v=${audioKey.value}`;
const megabytes = (n: number) => `${(n / 1024 / 1024).toFixed(1).replace(".", ",")} Mo`;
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
const moment = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
/** Une commande ouverte avance sans qu'on touche à la page : le studio y travaille de son côté. */
const followed = computed(() => current.value?.order?.state === "open");
const day = (iso?: string) => (iso ? new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : "");

watch(cid, loadCurrent);
onMounted(async () => {
  await loadList();
  await loadCurrent();
  timer = window.setInterval(() => { if (running.value || followed.value) loadCurrent().then(() => { if (!running.value) loadList(); }); }, 2000);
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
        <select class="input" :value="listing.settings.images" :aria-label="t('chronicles.imagesSetting')" :title="t('chronicles.imagesHint')" @change="saveSettings({ images: ($event.target as HTMLSelectElement).value })">
          <option v-for="m in listing.image_modes" :key="m" :value="m">{{ t(`chronicles.imageModes.${m}`) }}</option>
        </select>
        <select class="input" :value="listing.settings.bed" :aria-label="t('chronicles.bed')" :title="t('chronicles.bedHint')" @change="saveSettings({ bed: ($event.target as HTMLSelectElement).value })">
          <option v-for="b in listing.beds" :key="b" :value="b">{{ t(`chronicles.beds.${b}`) }}</option>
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
          <span class="meta">
            <template v-if="c.order">{{ t("chronicles.order.fromServer") }} n° {{ c.order.id }} · </template>{{ day(c.day) }} ·
            {{ c.order?.state === "open" && c.order.waiting ? t(`chronicles.order.waiting.${c.order.waiting}`) : t(`chronicles.stages.${c.stage}`) }}
          </span>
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

      <section v-if="current.order" class="card" :class="{ warn: current.order.state === 'open' && !!current.gate }">
        <p class="flag">
          <b>{{ t("chronicles.order.open", { id: current.order.id }) }}</b>
          <template v-if="current.order.trial"> {{ t("chronicles.order.trial") }}</template>
          <template v-if="current.order.state === 'open' && current.order.deadline"> {{ t("chronicles.order.deadline", { when: moment(current.order.deadline) }) }}</template>
        </p>
        <p v-if="current.order.state === 'open'" class="flag">
          {{ current.gate ? t(`chronicles.order.${current.gate}`) : current.delivery && current.stage === "rendered" ? t("chronicles.order.delivering") : t("chronicles.order.working") }}
        </p>
        <p v-else-if="current.order.state === 'delivered'" class="flag">{{ t("chronicles.order.delivered", { id: current.deposit?.short_id }) }}</p>
        <p v-else class="flag">{{ t(`chronicles.order.${current.order.state}`) }}</p>
        <p v-for="(w, i) in current.deposit?.warnings ?? []" :key="i" class="hint">{{ w }}</p>
      </section>

      <section v-if="current.order?.rework && current.order.state === 'open'" class="card warn">
        <span class="h2">{{ t("chronicles.rework.title") }}</span>
        <p v-if="current.order.rework.rewrite" class="flag">{{ t("chronicles.rework.rewrite") }}</p>
        <p v-if="current.order.rework.instructions" class="flag">{{ current.order.rework.instructions }}</p>
        <p v-for="r in current.order.rework.remarks" :key="r.id" class="flag">
          <b>{{ r.thumbnail ? t("chronicles.rework.thumbnail") : r.paragraph || r.topic }}</b> · {{ t(`chronicles.rework.types.${r.type}`) }} — {{ r.text }}
        </p>
        <span class="hint">{{ t("chronicles.rework.hint") }}</span>
      </section>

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

      <section v-if="current.stage === 'voiced' || current.stage === 'rendered'" class="card">
        <div class="bar">
          <span class="h2">{{ t("chronicles.videoTitle") }}</span>
          <span class="spacer" />
          <button class="btn md dark" :disabled="busy || running" @click="renderVideo">
            {{ current.render?.files ? t("chronicles.renderAgain") : t("chronicles.render") }}
          </button>
        </div>
        <span class="hint">{{ t("chronicles.renderHint") }}</span>
        <p v-if="current.render_stale" class="hint">{{ t("chronicles.renderStale") }}</p>
        <div v-if="current.gate === 'video'" class="bar">
          <button class="btn md dark" :disabled="busy || running" @click="deliver">{{ t("chronicles.order.deliver") }}</button>
          <span class="hint">{{ t("chronicles.order.video") }}</span>
        </div>
        <template v-if="current.render?.files && current.design">
          <p class="flag">
            <b>{{ t("chronicles.visualIdentity", { name: t(`chronicles.identities.${current.design.identity ?? 'onde'}`) }) }}</b>
            {{ current.design.identity_reason }}
          </p>
          <p class="flag"><b>{{ t("chronicles.choices", { base: current.design.base, thumb: current.design.thumbnail }) }}</b> {{ current.design.reasons }}</p>
          <section v-if="creative" class="creative-notes">
            <h3 class="h2">{{ t("chronicles.creative.title") }}</h3>
            <p class="flag">
              <b>{{ t("chronicles.creative.motifs." + creative.motif) }}</b><template v-if="creativeTopic"> · {{ creativeTopic }}</template>
            </p>
            <p v-if="creative.intent" class="flag">{{ creative.intent }}</p>
            <p v-if="creative.reason" class="flag muted">{{ creative.reason }}</p>
          </section>
          <section v-if="montageBlocks.length" class="montage-blocks">
            <h3 class="h2">{{ t("chronicles.montage.title") }}</h3>
            <ul>
              <li v-for="block in montageBlocks" :key="block.id" class="flag">
                <b>{{ block.name }}</b> · {{ block.subject }}<span v-if="block.reason" class="muted"> · {{ block.reason }}</span>
              </li>
            </ul>
          </section>
          <section v-if="photoFramings.length" class="montage-blocks">
            <h3 class="h2">{{ t("chronicles.photoFraming.title") }}</h3>
            <ul>
              <li v-for="photo in photoFramings" :key="photo.id" class="flag">
                <b>{{ photo.subject }}</b> · {{ photo.placement }}<span v-if="photo.reason" class="muted"> · {{ photo.reason }}</span>
              </li>
            </ul>
          </section>
          <div class="media">
            <div v-if="current.render.files.video_16x9" class="m16">
              <video :key="`a${audioKey}`" controls :src="fileUrl('video_16x9')" />
              <a class="btn sm" :href="fileUrl('video_16x9')" download>16:9 · {{ megabytes(current.render.files.video_16x9.bytes) }}</a>
            </div>
            <div v-if="current.render.files.video_9x16" class="m9">
              <video :key="`b${audioKey}`" controls :src="fileUrl('video_9x16')" />
              <a class="btn sm" :href="fileUrl('video_9x16')" download>9:16 · {{ megabytes(current.render.files.video_9x16.bytes) }}</a>
            </div>
          </div>
          <div v-if="Object.keys(current.design_detail?.images ?? {}).length" class="found">
            <span class="h2">{{ t("chronicles.webImages") }}</span>
            <span class="hint">{{ t("chronicles.webImagesHint") }}</span>
            <div v-for="(r, uid) in current.design_detail!.images" :key="uid" class="found-row">
              <b>{{ uid }}</b>
              <template v-if="r.images.length">
                <a v-for="(img, i) in r.images" :key="i" :href="img.page" target="_blank" rel="noopener" class="found-img">
                  <img :src="img.url.replace('/commons/', '/commons/thumb/').replace(/\/([^/]+)$/, '/$1/320px-$1')" :alt="img.shows">
                  <span>{{ img.shows }}<template v-if="img.illustration"> · {{ t("chronicles.illustration") }}</template></span>
                  <span class="meta">{{ img.credit }}</span>
                </a>
              </template>
              <span v-else class="muted small">{{ r.why || t("chronicles.noImage") }}</span>
            </div>
          </div>
          <div class="media">
            <div v-if="current.render.files.thumbnail_16x9" class="m16">
              <img :src="fileUrl('thumbnail_16x9')" :alt="t('chronicles.thumbnail')">
              <a class="btn sm" :href="fileUrl('thumbnail_16x9')" download>{{ t("chronicles.thumbnail") }} · {{ current.design.thumbnail }}</a>
            </div>
            <div v-if="current.render.files.cover_9x16" class="m9">
              <img :src="fileUrl('cover_9x16')" :alt="t('chronicles.cover')">
              <a class="btn sm" :href="fileUrl('cover_9x16')" download>{{ t("chronicles.cover") }}</a>
            </div>
          </div>
          <section v-if="creativeReview" class="creative-notes">
            <h3 class="h2">{{ t("chronicles.creative.reviewTitle") }}</h3>
            <template v-if="creativeReview.status === 'reviewed'">
              <p class="hint">{{ t("chronicles.creative.reviewScope") }}</p>
              <p v-if="creativeReview.summary" class="flag">{{ creativeReview.summary }}</p>
              <ul v-if="creativeReview.notes.length">
                <li v-for="(note, index) in creativeReview.notes" :key="index" class="flag">{{ note }}</li>
              </ul>
            </template>
            <template v-else>
              <p class="flag muted">{{ t("chronicles.creative.reviewUnavailable") }}</p>
              <p v-if="creativeReview.summary" class="flag muted">{{ creativeReview.summary }}</p>
            </template>
          </section>
        </template>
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
.montage-blocks h3 { margin: 0; }
.montage-blocks ul { margin: 4px 0 0; padding-inline-start: 20px; }
.creative-notes { display: flex; flex-direction: column; gap: 4px; padding-block-start: 10px; border-block-start: 1px solid var(--line-soft); }
.creative-notes h3, .creative-notes p, .creative-notes ul { margin: 0; }
.creative-notes ul { padding-inline-start: 20px; }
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
.found { display: flex; flex-direction: column; gap: 8px; }
.found-row { display: flex; gap: 12px; align-items: flex-start; flex-wrap: wrap; font-size: 13px; }
.found-img { display: flex; flex-direction: column; gap: 3px; width: 200px; text-decoration: none; color: inherit; }
.found-img img { width: 200px; height: 112px; object-fit: cover; border-radius: 4px; background: #ddd; }
.media { display: flex; gap: 16px; align-items: flex-start; flex-wrap: wrap; }
.media > div { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; }
.m16 video, .m16 img { width: 560px; max-width: 100%; aspect-ratio: 16 / 9; background: #000; border-radius: 4px; }
.m9 video, .m9 img { width: 220px; aspect-ratio: 9 / 16; background: #000; border-radius: 4px; object-fit: cover; }
</style>
