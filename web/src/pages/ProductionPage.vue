<script setup lang="ts">
/**
 * Le tableau de production (projects/production.py) : les épisodes sans tournage rangés par étape, avec ce
 * qui tourne, ce qui a échoué et ce qui reste à vérifier. Un clic ouvre l'épisode. Les chroniques du soir y sont
 * aussi (chronicles/board.py), avec leurs propres libellés : un clic ouvre la chronique.
 */
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../lib/api";
import { usePolling } from "../lib/composables";
import { close } from "../project/store";

type Stage = "script" | "review" | "voice" | "short" | "publish" | "online";
type Row = { id: string; kind?: "chronicle"; order?: string | null; waiting?: "review" | "video" | null; title: string; series: string; created_at: number | null; stage: Stage;
  running: { what: string; activity: string | null; progress: number } | null;
  error: { what: string; message: string } | null;
  unchecked: number; bare: number; sequences: number; seconds: number | null; target: number };

const STAGES: Stage[] = ["script", "review", "voice", "short", "publish", "online"];
const { t } = useI18n();
const rows = ref<Row[] | null>(null);

onMounted(close);
usePolling(async () => {
  rows.value = await api<Row[]>("/api/projects/production");
  return rows.value.some((r) => r.running) ? 2000 : 10000;
});

/** Une chronique a ses mots à elle (« la vidéo », « déposer ») ; un épisode garde ceux des shorts. */
const words = (r: Row) => (r.kind === "chronicle" ? "series.production.chronicle" : "series.production");
const next = (r: Row) => r.waiting ? t(`series.production.chronicle.waiting.${r.waiting}`)
  : r.kind === "chronicle" && r.order && !["open", "delivered"].includes(r.order) ? t(`series.production.chronicle.closed.${r.order}`)
  : t(`${words(r)}.next.${r.stage}`);
/** Dans une colonne : d'abord ce qui a échoué, puis ce qui attend l'auteur, puis ce qui tourne seul. */
const weight = (r: Row) => (r.error ? 0 : r.running ? 2 : 1);
const columns = computed(() => STAGES.map((stage) => ({
  stage, rows: (rows.value ?? []).filter((r) => r.stage === stage).sort((a, b) => weight(a) - weight(b)),
})));
</script>

<template>
  <div class="page">
    <div class="head">
      <span class="h1">{{ t("series.production.title") }}</span>
      <RouterLink to="/series/propositions" class="btn md">{{ t("series.production.proposals") }}</RouterLink>
    </div>
    <p class="intro muted">{{ t("series.production.intro") }}</p>
    <p v-if="rows && !rows.length" class="notice">{{ t("series.production.empty") }}</p>
    <div v-else-if="rows" class="board">
      <div v-for="c in columns" :key="c.stage" class="col">
        <div class="col-head">
          <span>{{ t(`series.production.stage.${c.stage}`) }}</span><span class="count">{{ c.rows.length }}</span>
        </div>
        <span v-if="!c.rows.length" class="none">{{ t("series.production.none") }}</span>
        <RouterLink v-for="r in c.rows" :key="r.id" :to="r.kind === 'chronicle' ? `/chroniques/${r.id}` : `/p/${r.id}/sans-tournage`" class="card" :class="{ failed: !!r.error, busy: !!r.running }">
          <span class="name">{{ r.title }}</span>
          <span v-if="r.kind === 'chronicle'" class="meta">{{ t("series.production.chronicle.label") }}<template v-if="r.series"> · RadioManager {{ r.series }}</template></span>
          <span v-else-if="r.series" class="meta">{{ r.series }}</span>
          <span v-if="r.running" class="state">
            {{ t(`${words(r)}.running.${r.running.what}`) }}<template v-if="r.kind === 'chronicle' && r.running.activity"> ({{ r.running.activity }})</template> · {{ Math.round(r.running.progress * 100) }} %
          </span>
          <span v-else-if="r.error" class="state bad" :title="r.error.message">{{ t(`${words(r)}.failed.${r.error.what}`) }} : {{ r.error.message }}</span>
          <span v-else class="state next">{{ next(r) }}</span>
          <span v-if="r.unchecked || r.bare || r.seconds" class="tags">
            <span v-if="r.unchecked" class="tag warn">{{ t("series.production.unchecked", { n: r.unchecked }, r.unchecked) }}</span>
            <span v-if="r.bare" class="tag warn">{{ t("series.production.bare", { n: r.bare }, r.bare) }}</span>
            <span v-if="r.seconds" class="tag" :class="{ warn: !!r.target && r.seconds > r.target * 1.3 }">
              {{ t("series.production.seconds", { n: Math.round(r.seconds) }) }}<template v-if="r.target"> · {{ t("series.production.target", { n: r.target }) }}</template>
            </span>
          </span>
        </RouterLink>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page { flex: 1; overflow: auto; padding: 32px 40px 56px; display: flex; flex-direction: column; gap: 18px; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 16px; }
.h1 { font-size: 26px; font-weight: 600; letter-spacing: -0.015em; }
.intro { font-size: 14px; line-height: 1.5; margin: -8px 0 0; }
.notice { border: 1px dashed var(--line); border-radius: 4px; padding: 12px 14px; font-size: 13.5px; max-width: 860px; }
.board { display: grid; grid-template-columns: repeat(6, minmax(170px, 1fr)); gap: 12px; align-items: start; overflow-x: auto; }
.col { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.col-head { display: flex; justify-content: space-between; align-items: baseline; font-size: 13px; font-weight: 600; padding-bottom: 6px; border-bottom: 1px solid var(--line); }
.count { font-family: var(--mono); font-size: 12px; color: var(--faint); font-weight: 400; }
.none { font-size: 12.5px; color: var(--faint); }
.card { display: flex; flex-direction: column; gap: 5px; padding: 10px 12px; border: 1px solid var(--line); border-radius: 4px; text-decoration: none; color: inherit; min-width: 0; }
.card:hover { border-color: var(--ink); }
.card.failed { border-color: var(--red-dark); }
.card.busy { opacity: .75; }
.name { font-size: 14px; font-weight: 600; line-height: 1.3; overflow-wrap: anywhere; }
.meta { font-family: var(--mono); font-size: 11.5px; color: var(--faint); }
.state { font-size: 12.5px; color: var(--muted); line-height: 1.4; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; }
.state.next { color: var(--ink); }
.state.bad { color: var(--red-dark); }
.tags { display: flex; flex-wrap: wrap; gap: 4px; }
.tag { font-size: 11px; padding: 1px 7px; border-radius: 10px; background: var(--line-soft); color: var(--muted); }
.tag.warn { color: var(--red-dark); }
</style>
