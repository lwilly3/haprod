<script setup lang="ts">
/**
 * Contrôle qualité du montage : les passages où les personnages sont loin, où la voix est faible, où il ne se dit
 * rien. La vidéo source est analysée une fois (job) ; le rapport suit ensuite les coupes. Un clic sur un
 * signalement y pose la tête de lecture.
 */
import { computed, onUnmounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, post } from "../../../lib/api";
import { toast } from "../../../lib/toast";
import { tcd } from "./types";

interface Finding { kind: "far" | "quiet" | "silence"; from: number; to: number; db: number | null }
interface Report {
  analyzed: boolean; pictures: boolean; running: boolean; progress: number; activity: string | null;
  error: string | null; findings: Finding[];
}

const props = defineProps<{ pid: string }>();
const emit = defineEmits<{ seek: [number] }>();
const { t } = useI18n();

const open = ref(false);
const report = ref<Report | null>(null);
const at = ref(-1);
const url = computed(() => `/api/projects/${props.pid}/montage/quality`);
let timer: ReturnType<typeof setTimeout> | undefined;

async function load() {
  clearTimeout(timer);
  try {
    report.value = await api<Report>(url.value);
    // l'analyse tourne : on suit sa progression tant que le panneau est ouvert
    if (report.value.running && open.value) timer = setTimeout(load, 1500);
  } catch (e) {
    toast((e as Error).message, true);
  }
}
onUnmounted(() => clearTimeout(timer));

function toggle() {
  open.value = !open.value;
  if (open.value) {
    at.value = -1;
    load();
  } else clearTimeout(timer);
}

async function analyze() {
  try {
    report.value = await post<Report>(url.value);
    timer = setTimeout(load, 1500);
  } catch (e) {
    toast((e as Error).message, true);
  }
}

function pick(i: number) {
  at.value = i;
  emit("seek", report.value!.findings[i].from);
}

const label = (f: Finding) => (f.db == null ? t(`editing.quality.kinds.${f.kind}`) : t(`editing.quality.kinds.${f.kind}`, { db: Math.abs(f.db) }));
const length = (f: Finding) => t("editing.quality.seconds", { n: Math.round(f.to - f.from) });
</script>

<template>
  <div class="quality">
    <button class="btn sm" :class="{ on: open }" :title="t('editing.quality.title')" @click="toggle">{{ t("editing.quality.button") }}</button>
    <div v-if="open" class="panel">
      <div class="head">
        <span v-if="!report">{{ t("common.loading") }}</span>
        <span v-else-if="report.running"><span class="spinner" /> {{ report.activity ?? t("editing.quality.running") }} · {{ Math.round(report.progress * 100) }} %</span>
        <span v-else-if="report.error" class="err">{{ t("editing.quality.failed", { e: report.error }) }}</span>
        <span v-else-if="!report.analyzed">{{ t("editing.quality.intro") }}</span>
        <span v-else>{{ report.findings.length ? t("editing.quality.count", report.findings.length) : t("editing.quality.none") }}</span>
        <button class="link-btn" @click="toggle">{{ t("common.close") }}</button>
      </div>
      <template v-if="report && !report.running">
        <button v-if="!report.analyzed" class="btn dark go" @click="analyze">{{ t("editing.quality.analyze") }}</button>
        <template v-else>
          <button v-for="(f, i) in report.findings" :key="i" class="hit" :class="{ on: i === at }" @click="pick(i)">
            <span class="mono">{{ tcd(f.from) }}</span>
            <span class="dot" :class="f.kind" />
            <span class="text">{{ label(f) }}</span>
            <span class="mono len">{{ length(f) }}</span>
          </button>
          <span v-if="!report.pictures" class="note">{{ t("editing.quality.noPictures") }}</span>
          <span class="note">{{ t("editing.quality.hint") }} <button class="link-btn" @click="analyze">{{ t("editing.quality.again") }}</button></span>
        </template>
      </template>
    </div>
  </div>
</template>

<style scoped>
.quality { position: relative; }
.btn.sm.on { background: var(--ink); border-color: var(--ink); color: #fff; }
.panel { position: absolute; top: 34px; left: 0; z-index: 30; width: 440px; max-height: 360px; overflow: auto; background: var(--bg, #fff);
  border: 1px solid var(--line, #ccc); border-radius: 6px; box-shadow: 0 6px 24px rgba(0, 0, 0, 0.12); padding: 6px; display: flex; flex-direction: column; }
.head { display: flex; justify-content: space-between; gap: 12px; padding: 2px 6px 6px; font-size: 12px; color: var(--muted, #777); line-height: 1.45; }
.head .link-btn { flex: none; align-self: flex-start; }
.err { color: var(--red-ink); overflow-wrap: anywhere; }
.go { align-self: flex-start; margin: 2px 6px 6px; height: 30px; padding: 0 12px; font-size: 13px; }
.hit { display: grid; grid-template-columns: 62px 8px minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 6px; border: 0; border-radius: 4px; background: none; cursor: pointer; text-align: left; font-size: 13px; }
.hit:hover, .hit.on { background: var(--line-soft, #eee); }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted, #777); }
.dot.far { background: #d9a400; }
.dot.quiet { background: var(--red, #d33); }
.len { font-size: 11.5px; color: var(--muted, #777); }
.note { padding: 6px; font-size: 12px; color: var(--muted, #777); line-height: 1.45; }
</style>
