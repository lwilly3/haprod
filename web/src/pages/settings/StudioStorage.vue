<script setup lang="ts">
/**
 * La place que prennent les projets, et ce qui n'y sert plus (projects/cleanup.py) : rendus de motions retirés,
 * rushes retirés, vidéo d'un short avant son habillage, sortie d'un short déjà déposé. Rien n'est supprimé sans
 * le bouton ; la purge de tous les projets fait ce que fait celle de la page de chaque projet.
 */
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, post } from "../../lib/api";
import { bytes } from "../../lib/format";
import { toast } from "../../lib/toast";

interface Row { id: string; title: string; no_shoot: boolean; size: number; unused: number; categories: { key: string; count: number; bytes: number }[] }
interface Overview { total: number; unused: number; free: number; projects: Row[] }

const { t } = useI18n();
const overview = ref<Overview | null>(null);
const failed = ref("");
const purging = ref(false);
const confirming = ref(false);

/** Ce qui ne sert plus, toutes catégories des projets réunies. */
const categories = computed(() => {
  const sums = new Map<string, { count: number; bytes: number }>();
  for (const p of overview.value?.projects ?? []) {
    for (const c of p.categories) {
      const s = sums.get(c.key) ?? { count: 0, bytes: 0 };
      sums.set(c.key, { count: s.count + c.count, bytes: s.bytes + c.bytes });
    }
  }
  return [...sums].map(([key, s]) => ({ key, ...s })).sort((a, b) => b.bytes - a.bytes);
});

async function load() {
  try {
    overview.value = await api<Overview>("/api/settings/storage");
    failed.value = "";
  } catch (e) {
    failed.value = (e as Error).message;
  }
}

async function purge() {
  purging.value = true;
  try {
    const r = await post<Overview & { freed: number }>("/api/settings/storage/purge");
    overview.value = r;
    confirming.value = false;
    toast(t("overview.purged", { size: bytes(r.freed) }));
  } catch (e) {
    toast(t("overview.purgeFailed", { error: (e as Error).message }), true);
  } finally {
    purging.value = false;
  }
}

onMounted(load);
</script>

<template>
  <p v-if="failed" class="state err">{{ failed }}</p>
  <div v-else-if="overview" class="storage">
    <span class="hint">{{ t("settings.storage.intro") }}</span>
    <div class="total">
      <span class="big">{{ bytes(overview.total) }}</span>
      <span class="state">{{ t("settings.storage.projects", overview.projects.length) }} {{ t("overview.free", { size: bytes(overview.free) }) }}</span>
    </div>

    <div class="block">
      <div class="line head">
        <b>{{ t("overview.unused") }}</b>
        <span class="mono">{{ overview.unused ? bytes(overview.unused) : t("overview.unusedNone") }}</span>
      </div>
      <div v-for="c in categories" :key="c.key" class="line">
        <span>{{ t(`overview.unusedCategories.${c.key}`) }}</span><span class="mono">{{ c.count }} · {{ bytes(c.bytes) }}</span>
      </div>
      <template v-if="overview.unused">
        <button v-if="!confirming" class="btn sm" @click="confirming = true">{{ t("settings.storage.purgeAll", { size: bytes(overview.unused) }) }}</button>
        <div v-else class="confirm">
          <span>{{ t("settings.storage.confirm", { size: bytes(overview.unused) }) }}</span>
          <button class="btn sm" :disabled="purging" @click="confirming = false">{{ t("overview.cancel") }}</button>
          <button class="btn sm dark" :disabled="purging" @click="purge">{{ t("overview.purge") }}</button>
        </div>
      </template>
    </div>

    <div class="block">
      <div class="line head"><b>{{ t("settings.storage.byProject") }}</b><span class="mono">{{ t("settings.storage.columns") }}</span></div>
      <div v-for="p in overview.projects" :key="p.id" class="line">
        <RouterLink :to="`/p/${p.id}`">{{ p.title || p.id }}</RouterLink>
        <span class="mono">{{ bytes(p.size) }} · <span :class="{ none: !p.unused }">{{ p.unused ? bytes(p.unused) : "—" }}</span></span>
      </div>
    </div>
  </div>
  <span v-else class="mono">{{ t("common.loading") }}</span>
</template>

<style scoped>
.storage { display: flex; flex-direction: column; gap: 18px; }
.hint { font-size: 12.5px; color: var(--faint); }
.total { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.big { font-size: 28px; font-weight: 600; }
.state { font-size: 12.5px; color: var(--muted); }
.err { color: var(--red-dark); }
.block { display: flex; flex-direction: column; gap: 6px; align-items: stretch; }
.block .btn { align-self: flex-start; margin-top: 6px; }
.line { display: flex; justify-content: space-between; gap: 16px; font-size: 13px; }
.line.head { padding-bottom: 6px; border-bottom: 1px solid var(--line, rgba(0, 0, 0, .1)); }
.line a { color: inherit; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.line .mono { white-space: nowrap; }
.none { color: var(--faint); }
.confirm { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; margin-top: 6px; }
</style>
