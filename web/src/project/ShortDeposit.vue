<script setup lang="ts">
/**
 * Le dépôt du short auprès du serveur RadioManager, qui le fait valider puis le publie sur ses comptes
 * (projects/voiceover_deposit.py). La page parente lance le dépôt et relit l'état ; ce bloc les montre.
 */
import { useI18n } from "vue-i18n";
import { shortDate } from "../lib/format";

export interface Deposit {
  /** le serveur est-il configuré dans les Réglages */
  server: boolean;
  job: { status: string; running: boolean; error: string | null; progress: number; activity: string | null } | null;
  done: {
    short_id: number; at: number; warnings: string[]; images_reviewed: boolean; stale: boolean;
    remote: { status: string; review_comment: string | null; superseded_by: number | null; at: number;
      results: { platform: string; account: string; status: string; url: string | null }[] } | null;
  } | null;
}

/** `seconds` : la durée du short rendu ; au-delà de 3 minutes, YouTube ne le classe plus en Short. */
defineProps<{ deposit: Deposit; ready: boolean; toReview: number; seconds: number }>();
defineEmits<{ go: []; refresh: [] }>();

const { t, te } = useI18n();
/** Un état que cette version ne connaît pas s'affiche tel que le serveur le donne. */
const label = (group: "status" | "result", key: string) => te(`voiceover.deposit.${group}.${key}`) ? t(`voiceover.deposit.${group}.${key}`) : key;
</script>

<template>
  <div class="deposit">
    <b>{{ t("voiceover.deposit.title") }}</b>
    <p v-if="!deposit.server" class="hint">
      {{ t("voiceover.deposit.noServer") }} <RouterLink to="/settings/services">{{ t("voiceover.deposit.settings") }}</RouterLink>
    </p>
    <template v-else>
      <p class="hint">{{ t("voiceover.deposit.hint") }}</p>
      <div class="bar">
        <button class="btn lg dark" :disabled="!ready || !!deposit.job?.running" @click="$emit('go')">
          {{ deposit.done ? t("voiceover.deposit.again") : t("voiceover.deposit.go") }}
        </button>
        <span v-if="deposit.job?.running" class="muted small">
          {{ deposit.job.activity ?? t("voiceover.queued") }} · {{ Math.round(deposit.job.progress * 100) }} %
        </span>
        <span v-else-if="deposit.done?.stale" class="muted small">{{ t("voiceover.deposit.stale") }}</span>
      </div>
      <p v-if="seconds > 180" class="warn">{{ t("voiceover.deposit.tooLong") }}</p>
      <p v-if="toReview && !deposit.job?.running" class="warn">{{ t("voiceover.deposit.unreviewed", { n: toReview }) }}</p>
      <p v-if="deposit.job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: deposit.job.error }) }}</p>
      <template v-if="deposit.done">
        <p class="state">
          {{ t("voiceover.deposit.sent", { date: shortDate(deposit.done.at), id: deposit.done.short_id }) }}
          <template v-if="deposit.done.remote"> · <b>{{ label("status", deposit.done.remote.status) }}</b></template>
          <button class="link-btn small" @click="$emit('refresh')">{{ t("voiceover.deposit.refresh") }}</button>
        </p>
        <p v-if="deposit.done.remote?.review_comment" class="state">{{ t("voiceover.deposit.comment", { text: deposit.done.remote.review_comment }) }}</p>
        <p v-for="w in deposit.done.warnings" :key="w" class="warn">{{ w }}</p>
        <p v-for="r in deposit.done.remote?.results ?? []" :key="r.platform + r.account" class="state">
          {{ [r.platform, r.account].filter(Boolean).join(" · ") }} : {{ label("result", r.status) }}
          <a v-if="r.url" :href="r.url" target="_blank" rel="noopener">{{ t("voiceover.deposit.open") }}</a>
        </p>
      </template>
    </template>
  </div>
</template>

<style scoped>
.deposit { display: flex; flex-direction: column; gap: 8px; padding-top: 12px; border-top: 1px solid var(--line); }
.deposit > b { font-size: 14px; }
.deposit p { margin: 0; }
.hint { font-size: 12.5px; color: var(--faint); }
.bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.small { font-size: 12.5px; }
.state { font-size: 13px; color: var(--muted); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.state b { color: var(--ink); }
.warn { font-size: 12.5px; color: var(--red-dark); }
</style>
