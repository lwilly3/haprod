<script setup lang="ts">
/**
 * La veille de l'ordinateur pendant que le studio attend les commandes du serveur (core/power.py) : rester
 * éveillé, ou dormir et se réveiller à intervalles pour joindre le serveur. Rien n'est touché tant qu'un des
 * deux n'est pas choisi ici.
 */
import { onMounted, onUnmounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, putJson } from "../../lib/api";
import { shortDate } from "../../lib/format";
import { toast } from "../../lib/toast";

interface Power {
  mode: "off" | "awake" | "wake"; every: number; from: string; to: string; modes: string[];
  state: { held: boolean; next: number | null; woke: number | null; supported: boolean | null; timers: "on" | "important" | "off" | null };
}

const { t } = useI18n();
const power = ref<Power | null>(null);
const busy = ref(false);
const RHYTHMS = [5, 10, 15, 30, 60, 120, 240];
let timer: number | undefined;

async function load() {
  try {
    power.value = await api<Power>("/api/settings/power");
  } catch { /* le prochain tour réessaie */ }
}

async function save(values: Record<string, unknown>) {
  busy.value = true;
  try {
    power.value = await putJson<Power>("/api/settings/power", values);
  } catch (e) {
    toast((e as Error).message, true);
    await load();
  } finally {
    busy.value = false;
  }
}

/** Une plage n'existe qu'avec ses deux heures : on n'enregistre que la paire complète, ou la paire vide. */
function hours(key: "from" | "to", event: Event) {
  const value = (event.target as HTMLInputElement).value;
  const pair = { from: power.value?.from ?? "", to: power.value?.to ?? "", [key]: value };
  if (power.value) Object.assign(power.value, pair);
  if (!!pair.from === !!pair.to) save(pair);
}

onMounted(() => {
  load();
  timer = window.setInterval(() => { if (!busy.value) load(); }, 15000);
});
onUnmounted(() => window.clearInterval(timer));
</script>

<template>
  <div v-if="power && power.modes.length > 1" class="power">
    <b>{{ t("settings.power.title") }}</b>
    <span class="hint">{{ t("settings.power.hint") }}</span>
    <label v-for="m in power.modes" :key="m" class="choice">
      <input type="radio" name="power-mode" :value="m" :checked="power.mode === m" :disabled="busy" @change="save({ mode: m })">
      <span><b>{{ t(`settings.power.modes.${m}.name`) }}</b> {{ t(`settings.power.modes.${m}.what`) }}</span>
    </label>
    <template v-if="power.mode === 'wake'">
      <div class="row">
        <label class="inline">
          <span>{{ t("settings.power.every") }}</span>
          <select class="input" :value="power.every" :disabled="busy" @change="save({ every: Number(($event.target as HTMLSelectElement).value) })">
            <option v-for="r in RHYTHMS" :key="r" :value="r">{{ t("settings.power.minutes", { n: r }) }}</option>
          </select>
        </label>
        <label class="inline">
          <span>{{ t("settings.power.from") }}</span>
          <input class="input" type="time" :value="power.from" :disabled="busy" @change="hours('from', $event)">
        </label>
        <label class="inline">
          <span>{{ t("settings.power.to") }}</span>
          <input class="input" type="time" :value="power.to" :disabled="busy" @change="hours('to', $event)">
        </label>
        <button v-if="power.from || power.to" class="link-btn small" :disabled="busy" @click="save({ from: '', to: '' })">{{ t("settings.power.allDay") }}</button>
      </div>
      <span class="hint">{{ t("settings.power.hoursHint") }}</span>
      <p v-if="power.state.timers === 'off' || power.state.timers === 'important'" class="state warn">{{ t("settings.power.timersOff") }}</p>
      <p v-else-if="power.state.supported === false" class="state warn">{{ t("settings.power.unsupported") }}</p>
      <p v-if="power.state.next" class="state">{{ t("settings.power.next", { at: shortDate(power.state.next) }) }}</p>
      <p v-if="power.state.woke" class="state">{{ t("settings.power.woke", { at: shortDate(power.state.woke) }) }}</p>
      <p class="state">{{ t("settings.power.toTry") }}</p>
    </template>
    <p v-if="power.mode !== 'off' && power.state.held" class="state">{{ t("settings.power.held") }}</p>
  </div>
</template>

<style scoped>
.power { display: flex; flex-direction: column; gap: 8px; padding-top: 12px; border-top: 1px solid var(--line-soft); }
.power > b { font-size: 13px; }
.power p { margin: 0; }
.hint { font-size: 12.5px; color: var(--faint); margin-top: -4px; }
.choice { display: flex; align-items: baseline; gap: 8px; font-size: 13px; }
.choice b { font-weight: 600; }
.row { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.inline { display: flex; align-items: center; gap: 6px; font-size: 13px; }
.inline .input { height: 34px; }
.state { font-size: 12.5px; color: var(--muted); }
.warn { color: var(--ink); background: var(--amber-soft, rgba(240, 180, 0, .14)); border-radius: 6px; padding: 6px 8px; }
.small { font-size: 12.5px; }
</style>
