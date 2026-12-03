<script setup lang="ts">
/**
 * Les propositions de contenu depuis des sources (series/proposals.py) : on donne des liens ou un texte collé,
 * une série et des consignes ; l'assistant propose des épisodes, qui se trient un par un.
 */
import { computed, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { api, del, post, putJson } from "../lib/api";
import { usePolling } from "../lib/composables";
import { toast } from "../lib/toast";
import { receive } from "../project/store";
import type { Project } from "../project/types";

type Source = { key: string; url: string; status: "waiting" | "ok" | "failed"; title?: string; chars?: number; error?: string | null;
  published?: string; truncated?: boolean; pasted?: boolean };
type Fact = { text: string; source: string; quote?: string };
type Proposal = { id: string; title: string; promise: string; angle: string; facts: Fact[]; why_now: string; duration: string;
  caution: string; dropped?: number; sources: string[]; status: "new" | "kept" | "dismissed" | "created"; project: string | null };
type Request = { id: string; created_at: number; series: { id: string; name: string }; instructions: string; text: string; text_chars: number;
  /** le mode automatique : le meilleur sujet devient un short (`auto_project`), réglé d'après `montage` */
  auto?: boolean; montage?: string; auto_project?: string | null;
  sources: Source[]; proposals: Proposal[]; dropped?: number; job: { status: string; running: boolean; error: string | null; activity: string | null } | null };
type Series = { id: string; name: string; archived: boolean; no_shoot: boolean };

const { t } = useI18n();
const router = useRouter();
const series = ref<Series[]>([]);
const requests = ref<Request[] | null>(null);
const busy = ref(false);
const form = reactive({ series: "", links: "", text: "", instructions: "", auto: false, montage: "" });
/** Le mode automatique fabrique un short sans tournage : il n'est offert que pour une série qui se fait ainsi. */
const canAuto = computed(() => !!series.value.find((s) => s.id === form.series)?.no_shoot);
const showDismissed = ref(false);

const links = computed(() => form.links.split(/\s+/).map((x) => x.trim()).filter(Boolean));
const canAsk = computed(() => !!form.series && (links.value.length > 0 || form.text.trim().length > 0) && !busy.value);

usePolling(async () => {
  if (!series.value.length) {
    series.value = (await api<Series[]>("/api/series")).filter((s) => !s.archived);
    if (!form.series && series.value.length) form.series = series.value[0].id;
  }
  requests.value = await api<Request[]>("/api/series/proposals");
  return requests.value.some((r) => r.job?.running) ? 1500 : 8000;
});

async function act(call: () => Promise<Request[]>) {
  busy.value = true;
  try {
    requests.value = await call();
    return true;
  } catch (e) {
    toast((e as Error).message, true);
    return false;
  } finally {
    busy.value = false;
  }
}

async function ask() {
  if (!canAsk.value) return;
  const sent = await act(() => post<Request[]>("/api/series/proposals",
    { series: form.series, links: links.value, text: form.text, instructions: form.instructions,
      auto: form.auto && canAuto.value, montage: form.montage }));
  if (sent) Object.assign(form, { links: "", text: "" });
}
const sort = (r: Request, p: Proposal, status: string) => act(() => post<Request[]>(`/api/series/proposals/${r.id}/${p.id}/status`, { status }));
const remove = (r: Request) => act(() => del<Request[]>(`/api/series/proposals/${r.id}`));

/** `auto` : pour une série sans tournage, le script s'écrit dès la création ; la voix et le short attendent sa relecture. */
async function createEpisode(r: Request, p: Proposal, auto = false) {
  busy.value = true;
  try {
    const project = await post<Project>(`/api/series/proposals/${r.id}/${p.id}/episode`, { auto });
    receive(project);
    router.push(`/p/${project.id}/${project.no_shoot ? "sans-tournage" : "angle"}`);
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

/**
 * Le panneau d'une source : son texte lu, à relire ou à remplacer par un collage (`key`), ou une source à
 * ajouter (`key` null). Un seul panneau ouvert à la fois.
 */
const panel = ref<{ rid: string; key: string | null; url: string; title: string; published: string; text: string } | null>(null);
async function openSource(r: Request, key: string) {
  if (panel.value?.rid === r.id && panel.value.key === key) return void (panel.value = null);
  try {
    const s = await api<{ url: string; title: string; published: string; text: string }>(`/api/series/proposals/${r.id}/sources/${key}`);
    panel.value = { rid: r.id, key, url: s.url, title: s.title, published: s.published, text: s.text };
  } catch (e) {
    toast((e as Error).message, true);
  }
}
const newSource = (r: Request) => {
  panel.value = panel.value?.rid === r.id && panel.value.key === null ? null : { rid: r.id, key: null, url: "", title: "", published: "", text: "" };
};
async function saveSource() {
  const p = panel.value;
  if (!p) return;
  const body = { url: p.url, title: p.title, published: p.published, text: p.text };
  const done = await act(() => p.key ? putJson<Request[]>(`/api/series/proposals/${p.rid}/sources/${p.key}`, body)
    : post<Request[]>(`/api/series/proposals/${p.rid}/sources`, body));
  if (done) panel.value = null;
}
const canSave = computed(() => !!panel.value && !busy.value && (panel.value.key ? !!panel.value.text.trim() : !!(panel.value.text.trim() || panel.value.url.trim())));

/** Une proposition corrigée avant d'en faire un épisode : titre, promesse, angle, et les faits qu'on garde. */
const edit = ref<{ rid: string; pid: string; title: string; promise: string; angle: string; keep: boolean[] } | null>(null);
const openEdit = (r: Request, p: Proposal) => {
  edit.value = { rid: r.id, pid: p.id, title: p.title, promise: p.promise, angle: p.angle, keep: p.facts.map(() => true) };
};
const canSaveEdit = computed(() => !!edit.value && !busy.value && !!edit.value.title.trim() && !!edit.value.promise.trim() && edit.value.keep.some(Boolean));
async function saveEdit() {
  const e = edit.value;
  if (!e) return;
  const facts = e.keep.flatMap((kept, i) => (kept ? [i] : []));
  if (await act(() => putJson<Request[]>(`/api/series/proposals/${e.rid}/${e.pid}`, { title: e.title, promise: e.promise, angle: e.angle, facts }))) edit.value = null;
}

/** Relancer une demande : les consignes se changent, les pages déjà lues ne sont pas relues. */
const again = ref<{ rid: string; instructions: string } | null>(null);
async function rerun() {
  const a = again.value;
  if (a && await act(() => post<Request[]>(`/api/series/proposals/${a.rid}/rerun`, { instructions: a.instructions }))) again.value = null;
}

const when = (at: number) => new Date(at * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const sourceName = (r: Request, key: string) => {
  if (key === "T") return t("series.proposals.pasted");
  const s = r.sources.find((x) => x.key === key);
  return s ? s.title || s.url || t("series.proposals.pasted") : key;
};
const noShoot = (r: Request) => !!series.value.find((s) => s.id === r.series.id)?.no_shoot;
const shown = (r: Request) => r.proposals.filter((p) => showDismissed.value || p.status !== "dismissed");
const hidden = (r: Request) => r.proposals.filter((p) => p.status === "dismissed").length;
</script>

<template>
  <div class="page">
    <div class="head">
      <span class="h1">{{ t("series.proposals.title") }}</span>
      <RouterLink to="/series" class="btn md">← {{ t("series.title") }}</RouterLink>
    </div>
    <p class="intro muted">{{ t("series.proposals.intro") }}</p>

    <p v-if="requests && !series.length" class="notice">{{ t("series.proposals.noSeries") }}</p>
    <div v-else class="editor">
      <div class="field">
        <label>{{ t("series.proposals.series") }}</label>
        <select v-model="form.series" class="input pick">
          <option v-for="s in series" :key="s.id" :value="s.id">{{ s.name }}</option>
        </select>
      </div>
      <div class="field">
        <label>{{ t("series.proposals.links") }}</label>
        <span class="hint">{{ t("series.proposals.linksHint") }}</span>
        <textarea v-model="form.links" class="textarea" rows="3" placeholder="https://…" />
      </div>
      <div class="field">
        <label>{{ t("series.proposals.text") }}</label>
        <span class="hint">{{ t("series.proposals.textHint") }}</span>
        <textarea v-model="form.text" class="textarea" rows="4" maxlength="40000" />
      </div>
      <div class="field">
        <label>{{ t("series.proposals.instructions") }}</label>
        <textarea v-model="form.instructions" class="textarea" rows="2" maxlength="2000" :placeholder="t('series.proposals.instructionsPlaceholder')" />
      </div>
      <div class="field">
        <label class="auto">
          <input v-model="form.auto" type="checkbox" :disabled="!canAuto">
          <span>{{ t("series.proposals.auto") }}</span>
        </label>
        <span class="hint">{{ t(canAuto ? "series.proposals.autoHint" : "series.proposals.autoNoShoot") }}</span>
        <textarea v-if="form.auto && canAuto" v-model="form.montage" class="textarea" rows="3" maxlength="2000" :placeholder="t('series.proposals.montagePlaceholder')" />
      </div>
      <div class="bar">
        <button class="btn red lg" :disabled="!canAsk" @click="ask">{{ t(form.auto && canAuto ? "series.proposals.askAuto" : "series.proposals.ask") }}</button>
        <span class="hint">{{ t("series.proposals.rule") }}</span>
      </div>
    </div>

    <template v-for="r in requests ?? []" :key="r.id">
      <div class="request">
        <div class="top">
          <div class="names">
            <span class="name">{{ r.series.name }}</span>
            <span class="meta">{{ when(r.created_at) }}{{ r.instructions ? ` · ${r.instructions}` : "" }}</span>
          </div>
          <button class="btn sm" :disabled="busy" @click="remove(r)">{{ t("common.remove") }}</button>
        </div>
        <p v-if="r.auto" class="auto-line">
          <b>{{ t("series.proposals.autoTag") }}</b>
          <template v-if="r.montage"> · {{ r.montage }}</template>
          <RouterLink v-if="r.auto_project" :to="`/p/${r.auto_project}/sans-tournage`" class="btn sm">{{ t("series.proposals.autoOpen") }}</RouterLink>
          <span v-else-if="r.job?.running" class="muted">{{ t("series.proposals.autoWaiting") }}</span>
        </p>
        <div class="sources">
          <div v-for="s in r.sources" :key="s.key" class="source" :class="s.status">
            <span class="key">{{ s.key }}</span>
            <a v-if="s.url" :href="s.url" target="_blank" rel="noopener">{{ s.title || s.url }}</a>
            <span v-else>{{ s.title || t("series.proposals.pasted") }}</span>
            <span v-if="s.status === 'ok'" class="state">
              {{ t(s.pasted ? "series.proposals.pastedChars" : "series.proposals.read", { n: s.chars }) }}<template v-if="s.published"> · {{ t("series.proposals.published", { date: s.published }) }}</template>
              <span v-if="s.truncated" class="cut"> · {{ t("series.proposals.truncated") }}</span>
            </span>
            <span v-else-if="s.status === 'failed'" class="state">{{ t("series.proposals.unread") }} : {{ s.error }}</span>
            <span v-else class="state">{{ t("series.proposals.waiting") }}</span>
            <button v-if="s.status !== 'waiting' && !r.job?.running" class="btn sm ghost act" :disabled="busy" @click="openSource(r, s.key)">
              {{ t(s.status === "ok" ? "series.proposals.seeText" : "series.proposals.pasteInstead") }}
            </button>
          </div>
          <div v-if="r.text_chars" class="source ok">
            <span class="key">T</span><span>{{ t("series.proposals.pasted") }}</span>
            <span class="state">{{ t("series.proposals.pastedChars", { n: r.text_chars }) }}</span>
            <button v-if="!r.job?.running" class="btn sm ghost act" :disabled="busy" @click="openSource(r, 'T')">{{ t("series.proposals.seeText") }}</button>
          </div>
          <div v-if="panel?.rid === r.id" class="panel">
            <b>{{ panel.key ? t("series.proposals.sourceText", { key: panel.key }) : t("series.proposals.addSource") }}</b>
            <span class="hint">{{ t(panel.key ? "series.proposals.sourceTextHint" : "series.proposals.addSourceHint") }}</span>
            <div v-if="panel.key !== 'T'" class="row">
              <input v-if="!panel.key" v-model="panel.url" class="input" placeholder="https://…">
              <input v-model="panel.title" class="input" maxlength="200" :placeholder="t('series.proposals.sourceTitle')">
              <input v-model="panel.published" type="date" class="input date" :title="t('series.proposals.sourceDate')">
            </div>
            <textarea v-model="panel.text" class="textarea" rows="10" maxlength="40000" :placeholder="t('series.proposals.sourcePaste')" />
            <div class="bar">
              <button class="btn md dark" :disabled="!canSave" @click="saveSource">{{ t(panel.key ? "series.proposals.saveText" : "series.proposals.addSource") }}</button>
              <button class="btn md" @click="panel = null">{{ t("common.cancel") }}</button>
              <span class="hint">{{ panel.text.length }} / 40000</span>
            </div>
          </div>
          <div v-if="!r.job?.running" class="bar tools">
            <button class="btn sm" :disabled="busy" @click="newSource(r)">{{ t("series.proposals.addSource") }}</button>
            <button class="btn sm" :disabled="busy" @click="again = again?.rid === r.id ? null : { rid: r.id, instructions: r.instructions }">{{ t("series.proposals.rerun") }}</button>
          </div>
          <div v-if="again?.rid === r.id" class="panel">
            <b>{{ t("series.proposals.rerun") }}</b>
            <span class="hint">{{ t("series.proposals.rerunHint") }}</span>
            <textarea v-model="again.instructions" class="textarea" rows="2" maxlength="2000" :placeholder="t('series.proposals.instructionsPlaceholder')" />
            <div class="bar">
              <button class="btn md red" :disabled="busy" @click="rerun">{{ t("series.proposals.rerunGo") }}</button>
              <button class="btn md" @click="again = null">{{ t("common.cancel") }}</button>
            </div>
          </div>
        </div>
        <p v-if="r.job?.running" class="muted small">{{ r.job.activity ?? t("series.proposals.queued") }}…</p>
        <p v-else-if="r.job?.status === 'error'" class="warn">{{ r.job.error }}</p>
        <p v-else-if="r.job?.status === 'done' && !r.proposals.length" class="muted small">{{ t("series.proposals.none") }}</p>
        <p v-if="r.dropped && !r.job?.running" class="muted small">{{ t("series.proposals.droppedProposals", { n: r.dropped }, r.dropped) }}</p>

        <div v-for="p in shown(r)" :key="p.id" class="card" :class="p.status">
          <div class="top">
            <div class="names">
              <span class="name">{{ p.title }}</span>
              <span class="meta">{{ p.duration }}<template v-if="p.sources.length === 1"> · {{ t("series.proposals.single") }}</template></span>
            </div>
            <span v-if="p.status !== 'new'" class="tag" :class="p.status">{{ t(`series.proposals.status.${p.status}`) }}</span>
          </div>
          <div v-if="edit?.pid === p.id" class="panel">
            <b>{{ t("series.proposals.editTitle") }}</b>
            <input v-model="edit.title" class="input" maxlength="200" :placeholder="t('series.proposals.editName')">
            <textarea v-model="edit.promise" class="textarea" rows="2" :placeholder="t('series.proposals.editPromise')" />
            <textarea v-model="edit.angle" class="textarea" rows="2" :placeholder="t('series.proposals.editAngle')" />
            <span class="hint">{{ t("series.proposals.editFacts") }}</span>
            <label v-for="(f, i) in p.facts" :key="i" class="fact" :class="{ off: !edit.keep[i] }">
              <input v-model="edit.keep[i]" type="checkbox"><span>{{ f.text }} <span class="from">{{ f.source }}</span></span>
            </label>
            <div class="bar">
              <button class="btn md dark" :disabled="!canSaveEdit" @click="saveEdit">{{ t("common.save") }}</button>
              <button class="btn md" @click="edit = null">{{ t("common.cancel") }}</button>
            </div>
          </div>
          <template v-else>
          <p class="promise">{{ p.promise }}</p>
          <p class="line"><b>{{ t("series.proposals.angle") }}</b> {{ p.angle }}</p>
          <div class="line">
            <b>{{ t("series.proposals.facts") }}</b>
            <ul>
              <li v-for="(f, i) in p.facts" :key="i">
                {{ f.text }} <span class="from" :title="sourceName(r, f.source)">{{ f.source }}</span>
                <span v-if="f.quote" class="quote">« {{ f.quote }} »</span>
              </li>
            </ul>
            <span v-if="p.dropped" class="dropped">{{ t("series.proposals.droppedFacts", { n: p.dropped }, p.dropped) }}</span>
          </div>
          <p v-if="p.why_now" class="line"><b>{{ t("series.proposals.whyNow") }}</b> {{ p.why_now }}</p>
          <p v-if="p.caution" class="line caution"><b>{{ t("series.proposals.caution") }}</b> {{ p.caution }}</p>
          </template>
          <div v-if="edit?.pid !== p.id" class="bar">
            <RouterLink v-if="p.status === 'created' && p.project" :to="`/p/${p.project}`" class="btn md dark">{{ t("series.proposals.open") }}</RouterLink>
            <template v-else>
              <button v-if="noShoot(r)" class="btn md red" :disabled="busy" @click="createEpisode(r, p, true)">{{ t("series.proposals.createAuto") }}</button>
              <button class="btn md dark" :disabled="busy" @click="createEpisode(r, p)">{{ t("series.proposals.create") }}</button>
              <button class="btn md" :disabled="busy" @click="openEdit(r, p)">{{ t("series.proposals.edit") }}</button>
              <button v-if="p.status !== 'kept'" class="btn md" :disabled="busy" @click="sort(r, p, 'kept')">{{ t("series.proposals.keep") }}</button>
              <button v-if="p.status !== 'dismissed'" class="btn md" :disabled="busy" @click="sort(r, p, 'dismissed')">{{ t("series.proposals.dismiss") }}</button>
              <button v-if="p.status !== 'new'" class="btn md" :disabled="busy" @click="sort(r, p, 'new')">{{ t("series.proposals.restore") }}</button>
            </template>
          </div>
        </div>
        <button v-if="hidden(r)" class="btn sm ghost" @click="showDismissed = !showDismissed">
          {{ showDismissed ? t("series.proposals.hideDismissed") : t("series.proposals.showDismissed", { n: hidden(r) }, hidden(r)) }}
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.page { flex: 1; overflow: auto; padding: 32px 40px 56px; display: flex; flex-direction: column; gap: 18px; }
.page > * { max-width: 860px; width: 100%; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 16px; }
.h1 { font-size: 26px; font-weight: 600; letter-spacing: -0.015em; }
.intro { font-size: 14px; line-height: 1.5; margin: -8px 0 0; }
.editor { display: flex; flex-direction: column; gap: 18px; padding-bottom: 18px; border-bottom: 1px solid var(--line); }
.field { display: flex; flex-direction: column; gap: 8px; }
.field label { font-size: 13.5px; font-weight: 600; }
.hint { font-size: 12.5px; color: var(--faint); margin-top: -4px; }
.bar .hint { margin-top: 0; }
.textarea { min-height: 56px; font-size: 14.5px; }
.pick { max-width: 360px; }
.bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.notice { border: 1px dashed var(--line); border-radius: 4px; padding: 12px 14px; font-size: 13.5px; }
.auto { display: flex; align-items: center; gap: 8px; font-weight: 600; }
.auto-line { margin: 0; font-size: 13px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.request { display: flex; flex-direction: column; gap: 12px; padding-bottom: 18px; border-bottom: 1px solid var(--line); }
.top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.names { flex: 1; display: flex; flex-direction: column; gap: 3px; min-width: 200px; }
.name { font-size: 17px; font-weight: 600; }
.meta { font-family: var(--mono); font-size: 12px; color: var(--faint); }
.sources { display: flex; flex-direction: column; gap: 4px; }
.source { display: flex; align-items: baseline; gap: 8px; font-size: 13px; min-width: 0; }
.source a, .source > span:nth-child(2) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; flex: 0 1 auto; }
.key, .from { font-family: var(--mono); font-size: 11px; padding: 1px 5px; border-radius: 3px; background: var(--line-soft); color: var(--muted); flex: none; }
.state { font-size: 12px; color: var(--faint); flex: none; }
.source.failed .state { color: var(--red-dark); white-space: normal; flex: 1 1 auto; }
.source.ok .state { white-space: nowrap; }
.card { border: 1px solid var(--line); border-radius: 4px; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.card.dismissed { opacity: .6; }
.promise { margin: 0; font-size: 14.5px; line-height: 1.5; }
.line { margin: 0; font-size: 13.5px; line-height: 1.5; color: var(--muted); }
.line b { color: var(--ink); font-weight: 600; }
.line ul { margin: 4px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 3px; }
.quote { display: block; font-size: 12.5px; color: var(--faint); font-style: italic; }
.dropped { display: block; margin-top: 4px; font-size: 12.5px; color: var(--faint); }
.cut { color: var(--red-dark); }
.act { flex: none; margin-left: auto; }
.fact { display: flex; align-items: flex-start; gap: 8px; font-size: 13.5px; line-height: 1.45; }
.fact input { margin-top: 3px; flex: none; }
.fact.off > span { color: var(--faint); text-decoration: line-through; }
.tools { margin-top: 4px; }
.panel { display: flex; flex-direction: column; gap: 8px; padding: 12px 14px; margin: 6px 0; border: 1px solid var(--line); border-radius: 4px; }
.panel b { font-size: 13.5px; }
.panel .hint { margin-top: 0; }
.panel .row { display: flex; gap: 8px; flex-wrap: wrap; }
.panel .row .input { flex: 1 1 200px; min-width: 0; }
.panel .row .date { flex: 0 0 160px; }
.panel .textarea { font-size: 13.5px; line-height: 1.5; }
.caution { border-left: 2px solid var(--red); padding-left: 10px; }
.tag { font-size: 11.5px; padding: 2px 8px; border-radius: 10px; background: var(--line-soft); color: var(--muted); }
.tag.created { background: var(--ink); color: #fff; }
.warn { margin: 0; font-size: 13.5px; color: var(--red-dark); }
.small { font-size: 12.5px; margin: 0; }
</style>
