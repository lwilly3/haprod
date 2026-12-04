<script setup lang="ts">
/**
 * Les profils de mouvement des shorts : chacun a ses valeurs d'usine, que l'auteur règle ici. Un short suit
 * le profil choisi sur sa page ; changer une valeur rend à refaire les shorts qui l'utilisent
 * (animations/motion_presets.py).
 */
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import Seg from "../../components/Seg.vue";
import { api, putJson } from "../../lib/api";
import { toast } from "../../lib/toast";

/** Les valeurs d'un profil : des nombres, et `moves`, la liste des mouvements de caméra. */
type Values = Record<string, number | string[]>;
const num = (v: Values, key: string) => v[key] as number;
const moves = (v: Values) => v.moves as string[];
type Profile = { key: string; label: string; label_en: string; description: string; description_en: string;
  values: Values; defaults: Values; tuned: boolean };
type Field = { key: string; min: number; max: number; step: number };
type Settings = { fields: Field[]; moves: string[]; profiles: Profile[] };

const { t, locale } = useI18n();
const settings = ref<Settings | null>(null);
const current = ref("editorial");
const form = ref<Values | null>(null);
const busy = ref(false);

const french = computed(() => locale.value.startsWith("fr"));
const profile = computed(() => settings.value?.profiles.find((p) => p.key === current.value) ?? null);
const options = computed(() => (settings.value?.profiles ?? []).map((p) => [p.key, french.value ? p.label : p.label_en] as const));
/** L'ampleur de la caméra est une part de l'image : elle se lit en pourcentage. */
const SCALE: Record<string, number> = { travel: 100 };
const shown = (key: string, value: number) => +(value * (SCALE[key] ?? 1)).toFixed(2);
const same = (a: Values, b: Values) => JSON.stringify({ ...a, moves: [...moves(a)].sort() }) === JSON.stringify({ ...b, moves: [...moves(b)].sort() });
const dirty = computed(() => !!form.value && !!profile.value && !same(form.value, profile.value.values));
const factory = computed(() => !!form.value && !!profile.value && same(form.value, profile.value.defaults));
const invalid = computed(() => !form.value || !moves(form.value).length
  || (settings.value?.fields ?? []).some((f) => !(num(form.value!, f.key) >= f.min && num(form.value!, f.key) <= f.max)));

function receive(next: Settings) {
  settings.value = next;
  open(current.value);
}

function open(key: string) {
  current.value = key;
  const found = settings.value?.profiles.find((p) => p.key === key);
  form.value = found ? { ...found.values, moves: [...moves(found.values)] } : null;
}

function setField(key: string, text: string) {
  if (form.value) form.value[key] = Number(text) / (SCALE[key] ?? 1);
}

function toggleMove(move: string, on: boolean) {
  if (form.value) form.value.moves = on ? [...moves(form.value), move] : moves(form.value).filter((m) => m !== move);
}

function restore() {
  if (profile.value) form.value = { ...profile.value.defaults, moves: [...moves(profile.value.defaults)] };
}

async function save() {
  if (!form.value) return;
  busy.value = true;
  try {
    receive(await putJson<Settings>(`/api/settings/motion/${current.value}`, form.value));
    toast(t("settings.motion.saved"));
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

onMounted(async () => {
  try {
    receive(await api<Settings>("/api/settings/motion"));
  } catch (e) {
    toast((e as Error).message, true);
  }
});
</script>

<template>
  <p class="intro muted">{{ t("settings.motion.intro") }}</p>
  <template v-if="settings && profile && form">
    <div class="field">
      <label>{{ t("settings.motion.profile") }}</label>
      <Seg :model-value="current" :options="options" @update:model-value="open($event)" />
      <span class="hint after">{{ french ? profile.description : profile.description_en }}</span>
      <span v-if="dirty" class="hint after warn">{{ t("settings.motion.unsaved") }}</span>
    </div>

    <div class="grid">
      <template v-for="f in settings.fields" :key="f.key">
        <label :for="`motion-${f.key}`">
          {{ t(`settings.motion.fields.${f.key}.label`) }}
          <span class="hint">{{ t(`settings.motion.fields.${f.key}.hint`) }}</span>
        </label>
        <input :id="`motion-${f.key}`" class="input number" type="number" :value="shown(f.key, num(form, f.key))"
          :min="shown(f.key, f.min)" :max="shown(f.key, f.max)" :step="shown(f.key, f.step)" :disabled="busy"
          @input="setField(f.key, ($event.target as HTMLInputElement).value)">
        <span class="default" :class="{ changed: form[f.key] !== profile.defaults[f.key] }">
          {{ t("settings.motion.factory", { value: shown(f.key, num(profile.defaults, f.key)) }) }}
        </span>
      </template>
    </div>

    <div class="field">
      <label>{{ t("settings.motion.moves") }}</label>
      <span class="hint">{{ t("settings.motion.movesHint") }}</span>
      <div class="moves">
        <label v-for="m in settings.moves" :key="m" class="check">
          <input type="checkbox" :checked="moves(form).includes(m)" :disabled="busy"
            @change="toggleMove(m, ($event.target as HTMLInputElement).checked)">
          <span>{{ t(`settings.motion.move.${m}`) }}</span>
        </label>
      </div>
      <span v-if="!moves(form).length" class="hint after warn">{{ t("settings.motion.noMove") }}</span>
    </div>

    <div class="submit">
      <button class="btn lg dark" :disabled="busy || !dirty || invalid" @click="save">{{ t("common.save") }}</button>
      <button class="btn lg" :disabled="busy || factory" @click="restore">{{ t("settings.motion.restore") }}</button>
    </div>
    <span class="hint after">{{ t("settings.motion.effect") }}</span>
  </template>
</template>

<style scoped>
.intro { font-size: 14px; line-height: 1.5; margin: -8px 0 0; }
.field { display: flex; flex-direction: column; gap: 8px; }
.field > label, .grid > label { font-size: 13.5px; font-weight: 600; }
.hint { font-size: 12.5px; color: var(--faint); font-weight: 400; }
.hint.after { margin-top: 0; }
.hint.warn { color: var(--red-dark); }
.grid { display: grid; grid-template-columns: 1fr 110px auto; gap: 14px 14px; align-items: center; }
.grid > label { display: flex; flex-direction: column; gap: 3px; }
.number { min-width: 0; text-align: right; }
.default { font-size: 12.5px; color: var(--faint); white-space: nowrap; }
.default.changed { color: var(--red-dark); }
.moves { display: flex; flex-wrap: wrap; gap: 8px 20px; }
.check { display: inline-flex; align-items: center; gap: 7px; font-size: 13.5px; font-weight: 400; }
.submit { display: flex; gap: 10px; padding-top: 8px; border-top: 1px solid var(--line-soft); }
</style>
