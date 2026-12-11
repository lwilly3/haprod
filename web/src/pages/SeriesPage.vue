<script setup lang="ts">
/**
 * Les séries : une recette réutilisable (public, ton, structure, plans) dont chaque épisode est un projet.
 * La charte partage ses six champs avec le module de préproduction de RadioManager (series/service.py).
 */
import { computed, onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { api, post, putJson } from "../lib/api";
import { toast } from "../lib/toast";
import { close, receive } from "../project/store";
import type { Project } from "../project/types";

type Section = { title: string; hint: string; seconds: number; done: string };
type Shot = { label: string; kind: string; framing: string };
type Charter = { audience: string; tone: string; avoid: string; typical_duration: string; ending: string; voice_profile: string; sections: Section[]; shots: Shot[] };
type Series = { id: string; name: string; archived: boolean; no_shoot: boolean; charter: Charter; episodes: { id: string; title: string }[] };

const { t } = useI18n();
const router = useRouter();
const list = ref<Series[] | null>(null);
const showArchived = ref(false);
const busy = ref(false);

const active = computed(() => (list.value ?? []).filter((s) => !s.archived));
const archived = computed(() => (list.value ?? []).filter((s) => s.archived));

async function load() {
  list.value = await api<Series[]>("/api/series");
}

onMounted(() => {
  close();
  load().catch((e) => toast((e as Error).message, true));
});

/** La fiche en cours de saisie : `id` vide pour une nouvelle série. */
const empty = (): Charter => ({ audience: "", tone: "", avoid: "", typical_duration: "", ending: "auto", voice_profile: "auto", sections: [], shots: [] });
const form = reactive({ open: false, id: "", name: "", no_shoot: false, charter: empty() });

function edit(s?: Series) {
  form.open = true;
  form.id = s?.id ?? "";
  form.name = s?.name ?? "";
  form.no_shoot = s?.no_shoot ?? false;
  form.charter = s ? JSON.parse(JSON.stringify(s.charter)) : empty();
  episode.id = "";
}

/** La trame du récit : six séquences, chacune avec son intention, sa durée cible et son critère « fait ». */
function useStory() {
  if (form.charter.sections.length && !window.confirm(t("series.storyReplace"))) return;
  form.charter.sections = [5, 8, 10, 15, 8, 5].map((seconds, i) => ({
    title: t(`series.story.${i}.title`), hint: t(`series.story.${i}.hint`), seconds, done: t(`series.story.${i}.done`),
  }));
}
const outlineSeconds = computed(() => form.charter.sections.reduce((n, s) => n + (Number(s.seconds) || 0), 0));

function move<T>(rows: T[], i: number, by: number) {
  const j = i + by;
  if (j < 0 || j >= rows.length) return;
  [rows[i], rows[j]] = [rows[j], rows[i]];
}

async function save() {
  if (!form.name.trim()) return;
  busy.value = true;
  try {
    const body = { name: form.name, charter: form.charter, no_shoot: form.no_shoot };
    await (form.id ? putJson(`/api/series/${form.id}`, body) : post("/api/series", body));
    form.open = false;
    await load();
    toast(t("series.saved"));
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

async function setArchived(s: Series, value: boolean) {
  try {
    await post(`/api/series/${s.id}/archive`, { archived: value });
    await load();
  } catch (e) {
    toast((e as Error).message, true);
  }
}

/** « Nouvel épisode » : le sujet suffit, le reste vient de la série. */
const episode = reactive({ id: "", title: "", idea: "" });

function startEpisode(s: Series) {
  Object.assign(episode, { id: s.id, title: "", idea: "" });
  form.open = false;
}

async function createEpisode() {
  if (!episode.idea.trim() || busy.value) return;
  busy.value = true;
  try {
    const project = await post<Project>(`/api/series/${episode.id}/episodes`, { title: episode.title, idea: episode.idea });
    receive(project);
    router.push(`/p/${project.id}/angle`);
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

const summary = (s: Series) => [
  s.no_shoot ? t("series.noShootTag") : "",
  s.charter.typical_duration,
  s.charter.sections.length ? t("series.sectionsCount", { n: s.charter.sections.length }, s.charter.sections.length) : "",
  t("series.episodesCount", { n: s.episodes.length }, s.episodes.length),
].filter(Boolean).join(" · ");
</script>

<template>
  <div class="page">
    <div class="head">
      <span class="h1">{{ t("series.title") }}</span>
      <span v-if="!form.open" class="head-actions">
        <RouterLink to="/series/propositions" class="btn lg">{{ t("series.proposals.link") }}</RouterLink>
        <button class="btn red lg" @click="edit()">{{ t("series.new") }}</button>
      </span>
    </div>
    <p class="intro muted">{{ t("series.intro") }}</p>

    <div v-if="form.open" class="editor">
      <span class="h2">{{ form.id ? t("series.editTitle") : t("series.newTitle") }}</span>
      <div class="field">
        <label>{{ t("series.name") }}</label>
        <input v-model="form.name" class="input" maxlength="120" :placeholder="t('series.namePlaceholder')">
      </div>
      <div class="field">
        <label>{{ t("series.audience") }}</label>
        <span class="hint">{{ t("series.audienceHint") }}</span>
        <textarea v-model="form.charter.audience" class="textarea" rows="2" />
      </div>
      <div class="field">
        <label>{{ t("series.tone") }}</label>
        <span class="hint">{{ t("series.toneHint") }}</span>
        <textarea v-model="form.charter.tone" class="textarea" rows="2" />
      </div>
      <div class="field">
        <label>{{ t("series.avoid") }}</label>
        <textarea v-model="form.charter.avoid" class="textarea" rows="2" />
      </div>
      <div class="field">
        <label>{{ t("series.duration") }}</label>
        <input v-model="form.charter.typical_duration" class="input" maxlength="100" :placeholder="t('series.durationPlaceholder')">
      </div>
      <div class="field">
        <label>{{ t("series.voiceProfile") }}</label>
        <select v-model="form.charter.voice_profile" class="input">
          <option v-for="p in ['auto', 'info', 'chronique', 'short', 'voice']" :key="p" :value="p">{{ t(`series.voiceProfiles.${p}`) }}</option>
        </select>
        <span class="hint">{{ t(`series.voiceProfileHints.${form.charter.voice_profile || "auto"}`) }}</span>
      </div>
      <div class="field">
        <label>{{ t("series.ending") }}</label>
        <select v-model="form.charter.ending" class="input">
          <option v-for="e in ['auto', 'none', 'question']" :key="e" :value="e">{{ t(`series.endings.${e}`) }}</option>
        </select>
        <span class="hint">{{ t(`series.endingHints.${form.charter.ending || "auto"}`) }}</span>
      </div>
      <div class="field">
        <label>{{ t("series.format") }}</label>
        <label class="check"><input v-model="form.no_shoot" type="checkbox"><span>{{ t("series.noShoot") }}</span></label>
        <span class="hint">{{ t("series.noShootHint") }}</span>
      </div>

      <div class="field">
        <label>{{ t("series.sections") }}</label>
        <span class="hint">{{ t("series.sectionsHint") }}</span>
        <div v-for="(s, i) in form.charter.sections" :key="i" class="row">
          <span class="n">{{ i + 1 }}</span>
          <input v-model="s.title" class="input title" maxlength="200" :placeholder="t('series.sectionTitle')">
          <input v-model="s.hint" class="input" maxlength="1000" :placeholder="t('series.sectionHint')">
          <input v-model.number="s.seconds" class="input secs" type="number" min="0" max="3600" :title="t('series.sectionSeconds')" :placeholder="t('series.sectionSecondsShort')">
          <input v-model="s.done" class="input done" maxlength="500" :placeholder="t('series.sectionDone')">
          <button class="btn sm" :disabled="i === 0" :title="t('series.up')" @click="move(form.charter.sections, i, -1)">↑</button>
          <button class="btn sm" :disabled="i === form.charter.sections.length - 1" :title="t('series.down')" @click="move(form.charter.sections, i, 1)">↓</button>
          <button class="btn sm" :title="t('common.remove')" @click="form.charter.sections.splice(i, 1)">✕</button>
        </div>
        <div><button class="btn md dashed" @click="form.charter.sections.push({ title: '', hint: '', seconds: 0, done: '' })">+ {{ t("series.addSection") }}</button>
          <button class="btn md" @click="useStory">{{ t("series.storyOutline") }}</button>
          <span v-if="outlineSeconds" class="hint">{{ t("series.outlineTotal", { n: outlineSeconds }) }}</span></div>
      </div>

      <div class="field">
        <label>{{ t("series.shots") }}</label>
        <span class="hint">{{ t("series.shotsHint") }}</span>
        <div v-for="(s, i) in form.charter.shots" :key="i" class="row">
          <input v-model="s.label" class="input title" maxlength="200" :placeholder="t('series.shotLabel')">
          <input v-model="s.kind" class="input" maxlength="100" :placeholder="t('series.shotKind')">
          <input v-model="s.framing" class="input" maxlength="200" :placeholder="t('series.shotFraming')">
          <button class="btn sm" :title="t('common.remove')" @click="form.charter.shots.splice(i, 1)">✕</button>
        </div>
        <div><button class="btn md dashed" @click="form.charter.shots.push({ label: '', kind: '', framing: '' })">+ {{ t("series.addShot") }}</button></div>
      </div>

      <span class="hint">{{ t("series.copyRule") }}</span>
      <div class="submit">
        <button class="btn xl red" :disabled="busy || !form.name.trim()" @click="save">{{ busy ? t("common.saving") : t("common.save") }}</button>
        <button class="btn xl" @click="form.open = false">{{ t("common.cancel") }}</button>
      </div>
    </div>

    <template v-else-if="list !== null">
      <div v-if="!list.length" class="dashed-box empty">{{ t("series.empty") }}</div>

      <div v-for="s in active" :key="s.id" class="card">
        <div class="top">
          <div class="names">
            <span class="name">{{ s.name }}</span>
            <span class="meta">{{ summary(s) }}</span>
          </div>
          <button class="btn md dark" @click="startEpisode(s)">{{ t("series.newEpisode") }}</button>
          <button class="btn md" @click="edit(s)">{{ t("series.edit") }}</button>
          <button class="btn md" @click="setArchived(s, true)">{{ t("series.archive") }}</button>
        </div>
        <p v-if="s.charter.audience" class="audience muted">{{ s.charter.audience }}</p>

        <div v-if="episode.id === s.id" class="episode">
          <div class="field">
            <label>{{ t("series.episodeIdea") }}</label>
            <span class="hint">{{ t("series.episodeIdeaHint") }}</span>
            <textarea v-model="episode.idea" class="textarea" rows="3" :placeholder="t('series.episodeIdeaPlaceholder')" />
          </div>
          <div class="field">
            <label>{{ t("series.episodeTitle") }}</label>
            <input v-model="episode.title" class="input" maxlength="120" :placeholder="t('series.episodeTitlePlaceholder')">
          </div>
          <div class="submit">
            <button class="btn lg red" :disabled="busy || !episode.idea.trim()" @click="createEpisode">{{ t("series.createEpisode") }}</button>
            <button class="btn lg" @click="episode.id = ''">{{ t("common.cancel") }}</button>
          </div>
        </div>

        <div v-if="s.episodes.length" class="episodes">
          <RouterLink v-for="e in s.episodes" :key="e.id" :to="`/p/${e.id}`" class="ep">{{ e.title }}</RouterLink>
        </div>
      </div>

      <template v-if="archived.length">
        <button class="btn sm toggle" @click="showArchived = !showArchived">
          {{ showArchived ? t("series.hideArchived") : t("series.showArchived", { n: archived.length }, archived.length) }}
        </button>
        <template v-if="showArchived">
          <div v-for="s in archived" :key="s.id" class="card off">
            <div class="top">
              <div class="names"><span class="name">{{ s.name }}</span><span class="meta">{{ summary(s) }}</span></div>
              <button class="btn md" @click="setArchived(s, false)">{{ t("series.restore") }}</button>
            </div>
          </div>
        </template>
      </template>
    </template>
  </div>
</template>

<style scoped>
.page { flex: 1; overflow: auto; padding: 32px 40px 56px; display: flex; flex-direction: column; gap: 18px; }
.page > * { max-width: 860px; width: 100%; }
.check { display: flex; align-items: center; gap: 8px; font-size: 13.5px; font-weight: 400; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 16px; }
.head-actions { display: flex; gap: 8px; }
.h1 { font-size: 26px; font-weight: 600; letter-spacing: -0.015em; }
.h2 { font-size: 18px; font-weight: 600; }
.intro { font-size: 14px; line-height: 1.5; margin: -8px 0 0; }
.editor { display: flex; flex-direction: column; gap: 22px; }
.field { display: flex; flex-direction: column; gap: 8px; }
.field label { font-size: 13.5px; font-weight: 600; }
.hint { font-size: 12.5px; color: var(--faint); margin-top: -4px; }
.textarea { min-height: 56px; font-size: 14.5px; }
.row { display: flex; gap: 6px; align-items: center; }
.row .input { flex: 1; min-width: 0; }
.row .input.title { flex: 0 0 22%; }
.row .input.secs { flex: 0 0 64px; }
.row .input.done { flex: 0 0 26%; }
.row .btn { height: 38px; }
.row .n { width: 18px; font-family: var(--mono); font-size: 12px; color: var(--faint); text-align: right; }
.submit { display: flex; gap: 10px; padding-top: 8px; border-top: 1px solid var(--line-soft); }
.card { border: 1px solid var(--line); border-radius: 4px; padding: 16px; display: flex; flex-direction: column; gap: 12px; }
.card.off { opacity: .7; }
.top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.names { flex: 1; display: flex; flex-direction: column; gap: 3px; min-width: 200px; }
.name { font-size: 17px; font-weight: 600; }
.meta { font-family: var(--mono); font-size: 12px; color: var(--faint); }
.audience { margin: 0; font-size: 13.5px; line-height: 1.5; }
.episode { display: flex; flex-direction: column; gap: 16px; padding: 14px; background: var(--bg-soft); border: 1px dashed var(--dash); border-radius: 4px; }
.episodes { display: flex; flex-wrap: wrap; gap: 6px; }
.ep { font-size: 12.5px; padding: 4px 10px; border: 1px solid var(--line); border-radius: 999px; color: var(--ink); text-decoration: none; }
.ep:hover { border-color: var(--faint); }
.toggle { align-self: flex-start; width: auto; }
.empty { max-width: 720px; }
</style>
