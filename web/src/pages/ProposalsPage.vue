<script setup lang="ts">
/**
 * Les propositions de contenu depuis des sources (series/proposals.py) : on donne des liens ou un texte collé,
 * une série et des consignes ; l'assistant propose des épisodes, qui se trient un par un.
 */
import { computed, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { api, del, post } from "../lib/api";
import { usePolling } from "../lib/composables";
import { toast } from "../lib/toast";
import { receive } from "../project/store";
import type { Project } from "../project/types";

type Source = { key: string; url: string; status: "waiting" | "ok" | "failed"; title?: string; chars?: number; error?: string | null;
  published?: string; truncated?: boolean };
type Fact = { text: string; source: string; quote?: string };
type Proposal = { id: string; title: string; promise: string; angle: string; facts: Fact[]; why_now: string; duration: string;
  caution: string; dropped?: number; sources: string[]; status: "new" | "kept" | "dismissed" | "created"; project: string | null };
type Request = { id: string; created_at: number; series: { id: string; name: string }; instructions: string; text: string; text_chars: number;
  sources: Source[]; proposals: Proposal[]; dropped?: number; job: { status: string; running: boolean; error: string | null; activity: string | null } | null };
type Series = { id: string; name: string; archived: boolean; no_shoot: boolean };

const { t } = useI18n();
const router = useRouter();
const series = ref<Series[]>([]);
const requests = ref<Request[] | null>(null);
const busy = ref(false);
const form = reactive({ series: "", links: "", text: "", instructions: "" });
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
    { series: form.series, links: links.value, text: form.text, instructions: form.instructions }));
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

const when = (at: number) => new Date(at * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const sourceName = (r: Request, key: string) => {
  if (key === "T") return t("series.proposals.pasted");
  const s = r.sources.find((x) => x.key === key);
  return s ? s.title || s.url : key;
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
      <div class="bar">
        <button class="btn red lg" :disabled="!canAsk" @click="ask">{{ t("series.proposals.ask") }}</button>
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
        <div class="sources">
          <div v-for="s in r.sources" :key="s.key" class="source" :class="s.status">
            <span class="key">{{ s.key }}</span>
            <a :href="s.url" target="_blank" rel="noopener">{{ s.title || s.url }}</a>
            <span v-if="s.status === 'ok'" class="state">
              {{ t("series.proposals.read", { n: s.chars }) }}<template v-if="s.published"> · {{ t("series.proposals.published", { date: s.published }) }}</template>
              <span v-if="s.truncated" class="cut"> · {{ t("series.proposals.truncated") }}</span>
            </span>
            <span v-else-if="s.status === 'failed'" class="state">{{ t("series.proposals.unread") }} : {{ s.error }}</span>
            <span v-else class="state">{{ t("series.proposals.waiting") }}</span>
          </div>
          <div v-if="r.text_chars" class="source ok">
            <span class="key">T</span><span>{{ t("series.proposals.pasted") }}</span>
            <span class="state">{{ t("series.proposals.read", { n: r.text_chars }) }}</span>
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
          <div class="bar">
            <RouterLink v-if="p.status === 'created' && p.project" :to="`/p/${p.project}`" class="btn md dark">{{ t("series.proposals.open") }}</RouterLink>
            <template v-else>
              <button v-if="noShoot(r)" class="btn md red" :disabled="busy" @click="createEpisode(r, p, true)">{{ t("series.proposals.createAuto") }}</button>
              <button class="btn md dark" :disabled="busy" @click="createEpisode(r, p)">{{ t("series.proposals.create") }}</button>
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
.caution { border-left: 2px solid var(--red); padding-left: 10px; }
.tag { font-size: 11.5px; padding: 2px 8px; border-radius: 10px; background: var(--line-soft); color: var(--muted); }
.tag.created { background: var(--ink); color: #fff; }
.warn { margin: 0; font-size: 13.5px; color: var(--red-dark); }
.small { font-size: 12.5px; margin: 0; }
</style>
