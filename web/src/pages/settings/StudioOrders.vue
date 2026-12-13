<script setup lang="ts">
/**
 * Les commandes de shorts du serveur RadioManager (series/orders.py) : le studio lit la file à intervalles,
 * fabrique chaque commande avec le mode automatique d'une série sans tournage, puis dépose le short.
 * Rien ne se lance tant que la réception n'est pas activée ici.
 * Les chroniques du soir se reçoivent à part (chronicles/received.py) : leur réception, et les deux moments où
 * une personne valide dans le studio.
 */
import { onMounted, onUnmounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, post, putJson } from "../../lib/api";
import { shortDate } from "../../lib/format";
import { toast } from "../../lib/toast";

interface Entry { order_id: number; subject: string; requested_by: string; at: number; status: "delivered" | "refused" | "withdrawn" | "lost"; kind?: "chronicle"; short_id?: number; reason?: string; detail?: string; seconds?: number }
/** La réception des chroniques du soir, et celles qui attendent une personne dans le studio. */
interface Chronicles { receive: boolean; review: string; deposit: string; reviews: string[]; deposits: string[];
  waiting: { id: string; title: string; waiting: "review" | "video"; order_id: number }[] }
/** Ce que la rédaction a réglé pour ce studio dans RadioManager, au dernier contact. */
interface Server { contact: boolean; pause: { scope: "installation" | "all"; by: string; since: string; reason: string } | null; trial: boolean; emergency: boolean }
interface Orders {
  enabled: boolean; series: string | null; name: string; choices: { id: string; name: string }[]; log: Entry[]; server: Server; chronicles: Chronicles;
  job: { running: boolean; status: string; error: string | null; progress: number; activity: string | null; subject: string | null } | null;
}

const { t, te } = useI18n();
const orders = ref<Orders | null>(null);
const busy = ref(false);
let timer: number | undefined;

const reason = (key: string) => te(`settings.orders.reasons.${key}`) ? t(`settings.orders.reasons.${key}`) : key;

async function load() {
  try {
    orders.value = await api<Orders>("/api/settings/radiomanager/orders");
  } catch { /* le prochain tour réessaie */ }
}

async function act(run: () => Promise<Orders>) {
  busy.value = true;
  try {
    orders.value = await run();
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

const save = (values: { enabled?: boolean; series?: string; name?: string }) => act(() => putJson<Orders>("/api/settings/radiomanager/orders",
  { enabled: values.enabled ?? orders.value?.enabled ?? false, series: values.series ?? orders.value?.series ?? null, name: values.name ?? null }));
function rename(event: Event) {
  const name = (event.target as HTMLInputElement).value.trim();
  if (name !== (orders.value?.name ?? "")) save({ name });
}
/** Les réglages de la chronique sont les siens : ils ne touchent pas ceux des shorts. */
async function saveChronicles(values: Record<string, unknown>) {
  busy.value = true;
  try {
    await putJson("/api/chronicles/settings", values);
    await load();
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}
/** La file se lit en une seconde : sans un mot, on ne sait pas si elle était vide ou si rien ne s'est passé. */
const checkNow = () => act(async () => {
  const r = await post<Orders & { taken: string | null }>("/api/settings/radiomanager/orders/check");
  if (r.taken !== null) toast(t("settings.orders.taken", { subject: r.taken }));
  else toast(t(r.server.pause ? "settings.orders.emptyPaused" : "settings.orders.empty"));
  return r;
});

onMounted(() => {
  load();
  timer = window.setInterval(load, 5000);
});
onUnmounted(() => window.clearInterval(timer));
</script>

<template>
  <div v-if="orders" class="orders">
    <b>{{ t("settings.orders.title") }}</b>
    <span class="hint">{{ t("settings.orders.hint") }}</span>
    <p v-if="!orders.choices.length" class="state err">{{ t("settings.orders.noSeries") }}</p>
    <div v-else class="row">
      <select class="input" :value="orders.series ?? ''" :disabled="busy" @change="save({ series: ($event.target as HTMLSelectElement).value })">
        <option value="" disabled>{{ t("settings.orders.pickSeries") }}</option>
        <option v-for="s in orders.choices" :key="s.id" :value="s.id">{{ s.name }}</option>
      </select>
      <label class="check">
        <input type="checkbox" :checked="orders.enabled" :disabled="busy || !orders.series"
          @change="save({ enabled: ($event.target as HTMLInputElement).checked })">
        <span>{{ t("settings.orders.enabled") }}</span>
      </label>
      <button v-if="orders.enabled || orders.chronicles.receive" class="link-btn small" :disabled="busy || !!orders.job?.running" @click="checkNow">{{ t("settings.orders.check") }}</button>
    </div>
    <div class="chronicles">
      <b>{{ t("settings.orders.chronicles.title") }}</b>
      <span class="hint">{{ t("settings.orders.chronicles.hint") }}</span>
      <div class="row">
        <label class="check">
          <input type="checkbox" :checked="orders.chronicles.receive" :disabled="busy"
            @change="saveChronicles({ receive: ($event.target as HTMLInputElement).checked })">
          <span>{{ t("settings.orders.chronicles.receive") }}</span>
        </label>
        <select class="input" :value="orders.chronicles.review" :disabled="busy" :aria-label="t('settings.orders.chronicles.reviewLabel')"
          @change="saveChronicles({ review: ($event.target as HTMLSelectElement).value })">
          <option v-for="r in orders.chronicles.reviews" :key="r" :value="r">{{ t(`settings.orders.chronicles.review.${r}`) }}</option>
        </select>
        <select class="input" :value="orders.chronicles.deposit" :disabled="busy" :aria-label="t('settings.orders.chronicles.depositLabel')"
          @change="saveChronicles({ deposit: ($event.target as HTMLSelectElement).value })">
          <option v-for="d in orders.chronicles.deposits" :key="d" :value="d">{{ t(`settings.orders.chronicles.deposit.${d}`) }}</option>
        </select>
      </div>
      <p v-for="c in orders.chronicles.waiting" :key="c.id" class="state warn">
        {{ t(`settings.orders.chronicles.waiting.${c.waiting}`, { id: c.order_id, title: c.title }) }}
        <RouterLink :to="`/chroniques/${c.id}`">{{ t("settings.orders.chronicles.open") }}</RouterLink>
      </p>
    </div>
    <label class="name">
      <span>{{ t("settings.orders.name") }}</span>
      <input class="input" type="text" maxlength="120" :value="orders.name" :placeholder="t('settings.orders.namePlaceholder')" :disabled="busy"
        @change="rename">
    </label>
    <p v-if="orders.server.pause" class="state warn">
      {{ t(orders.server.pause.scope === "all" ? "settings.orders.pausedAll" : "settings.orders.pausedHere", { by: orders.server.pause.by || t("settings.orders.newsroom") }) }}
      <template v-if="orders.server.pause.reason"> {{ t("settings.orders.pauseReason", { reason: orders.server.pause.reason }) }}</template>
      {{ t("settings.orders.pauseEffect") }}
    </p>
    <p v-if="orders.server.trial" class="state warn">{{ t("settings.orders.trial") }}</p>
    <p v-if="orders.server.emergency" class="state">{{ t("settings.orders.emergency") }}</p>
    <p v-if="orders.job?.running" class="state">
      <span class="spinner" /> {{ t("settings.orders.running", { subject: orders.job.subject ?? "" }) }}
      <template v-if="orders.job.activity"> · {{ orders.job.activity }}</template> · {{ Math.round(orders.job.progress * 100) }} %
    </p>
    <p v-else-if="orders.job?.status === 'error'" class="state err">{{ t("settings.orders.failed", { error: orders.job.error }) }}</p>
    <p v-for="e in orders.log.slice(0, 8)" :key="`${e.order_id}-${e.at}`" class="state">
      {{ shortDate(e.at) }} · n° {{ e.order_id }} · {{ e.subject }} :
      <b v-if="e.status === 'delivered'">{{ t(e.kind === "chronicle" ? "settings.orders.deliveredChronicle" : "settings.orders.delivered", { id: e.short_id, min: Math.max(1, Math.round((e.seconds ?? 0) / 60)) }) }}</b>
      <span v-else-if="e.status === 'withdrawn' || e.status === 'lost'">{{ t(`settings.orders.${e.status}`) }}</span>
      <span v-else class="err">{{ t("settings.orders.refused", { reason: reason(e.reason ?? "other") }) }}<template v-if="e.detail"> ({{ e.detail }})</template></span>
    </p>
  </div>
</template>

<style scoped>
.orders { display: flex; flex-direction: column; gap: 8px; padding-top: 4px; }
.orders > b { font-size: 13px; }
.orders p { margin: 0; }
.hint { font-size: 12.5px; color: var(--faint); margin-top: -4px; }
.row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.row .input { height: 36px; min-width: 220px; }
.check { display: flex; align-items: center; gap: 6px; font-size: 13px; }
.state { font-size: 12.5px; color: var(--muted); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.state b { color: var(--ink); }
.err { color: var(--red-dark); }
.warn { color: var(--ink); background: var(--amber-soft, rgba(240, 180, 0, .14)); border-radius: 6px; padding: 6px 8px; }
.chronicles { display: flex; flex-direction: column; gap: 8px; padding-top: 8px; border-top: 1px solid var(--line-soft); }
.chronicles > b { font-size: 13px; }
.name { display: flex; align-items: center; gap: 8px; font-size: 13px; flex-wrap: wrap; }
.name .input { height: 32px; min-width: 220px; }
.small { font-size: 12.5px; }
</style>
