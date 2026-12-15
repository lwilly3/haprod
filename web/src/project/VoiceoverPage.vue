<script setup lang="ts">
/**
 * L'épisode sans tournage : le script du projet est dit par une voix de synthèse, séquence par séquence, puis
 * devient un short vertical (projects/voiceover.py). Trois temps : le texte, la voix écoutée, le short.
 */
import { computed, nextTick, onUnmounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { api, del, post, putJson } from "../lib/api";
import { usePolling, usePref } from "../lib/composables";
import { duration as fmtDuration } from "../lib/format";
import { toast } from "../lib/toast";
import { upload } from "../lib/upload";
import { open, refresh, store } from "./store";
import ShortDeposit, { type Deposit } from "./ShortDeposit.vue";

type Backdrop = { mode: "auto" | "manual"; style: string; category: string | null; movement: string;
  direction: "auto" | "manual"; reason?: string };
const SHORT_DESIGNS = {
  classic: ["#1c1b1b", "#f0b03a", "#f4f1ea"],
  editorial: ["#1b2927", "#f5efe3", "#a33e32", "#f8c486"],
} as const;
type ShortDesign = keyof typeof SHORT_DESIGNS;
interface MotionTemplate { key: string; label: string; label_en: string; description: string; description_en: string; max_steps: number }
type PlatformText = { title: string; text: string; tags: string[] };
interface Sequence { id: string; title: string; text: string; words: number; status: "todo" | "ready" | "stale"; seconds: number | null; warnings: string[]; at: number | null; intent: string; target: number; done: string;
  /** les extraits des sources retrouvés pour cette séquence ; null : rien n'a été contrôlé (pas de sources, texte écrit à la main) */
  support: { quotes: { source: string; name: string; quote: string }[]; dropped: number; edited: boolean; plain: boolean } | null }
interface Job { id: string; status: string; running: boolean; error: string | null; progress: number; activity: string | null; current: string | null }
interface Render { at: number; seconds: number; missing: string[]; redone: string[]; shown: string[]; shown_error: string | null; stale: boolean }
interface Publish {
  title: string; desc: string; tags: string[]; vis: "private" | "unlisted" | "public" | "scheduled"; sched: string; connected: boolean;
  upload: { status: string; running: boolean; progress: number; error: string | null; warning: string | null } | null;
  sent: { video_id: string; at: number; current: boolean } | null;
}
interface Proposal { source: "library" | "free"; rel?: string; id?: string; title: string; creator?: string; license?: string; preview?: string; duration: number | null; why: string }
interface View {
  publish: Publish;
  /** les réglages de la voix pour l'épisode : gardés, ou ceux qu'elle prendra au premier mot dit, et d'où ils viennent */
  voice_tuning: { temperature: number; steps: number; kept: boolean; by?: "series" | "assistant" | "voice" | "legacy";
    profile?: string | null; reason?: string };
  settings: { voice: string | null; title: string; kicker: string; design: ShortDesign; design_auto: boolean; design_reason: string; pace: "tight" | "normal" | "calm"; numbers: boolean; music: string | null; music_on: boolean; music_lib: string | null; music_gain: number; music_credit: string | null; background: { name: string; kind: "image" | "video"; v: number } | null; backdrop: Backdrop | null; topic: string | null;
    /** annoncer à l'écran les images d'illustration */
    mentions: boolean; motion_on: boolean; motion_profile: string; motion_profile_shown: string };
  design_colors?: Record<ShortDesign, string[]>;
  motion_profiles: { key: string; label: string; label_en: string; description: string; description_en: string;
    /** les mouvements que le profil autorise : un choix de séquence hors de ces listes n'est pas appliqué */
    enters: string[]; emphases: string[]; ambient: boolean; moves: string[] }[];
  motion: { catalog: MotionTemplate[]; choices: Record<string, string>; job: { running: boolean; status: string; error: string | null } | null;
    options: Record<string, Record<string, string | boolean>>; controls: Record<string, string[]>;
    items: Record<string, { template: string; media: "image" | "motion" | "either"; reason: string; by: "author" | "assistant" | "fallback";
      options?: Record<string, string | boolean> }> };
  topic_job: { status: string; running: boolean; error: string | null } | null;
  backdrops: { styles: string[]; movements: string[]; categories: { key: string; color: string }[] };
  speech: { installed: boolean; model: string | null; voices: { id: string; nom: string; prepared: boolean }[] };
  chain: { status: string; running: boolean; error: string | null; progress: number; stage: string | null; activity: string | null;
    to_check: string[]; wrote: boolean; stopped_after_script: boolean; full: boolean; notes: string[] } | null;
  /** les images de l'épisode : jusqu'à trois par séquence, placées à la main (épinglées) ou par l'assistant */
  visuals: { items: { id: string; name: string; caption: string; credit: string; sequence: string | null; pinned: boolean; v: number;
      /** comment l'image tient dans l'écran vertical ; `illustration` : elle ne montre pas la chose même */
      frame: "auto" | "full" | "framed"; illustration: boolean;
      /** le mouvement de caméra sur l'image ; « auto » : ceux du profil du short, l'un après l'autre */
      move: "auto" | "push" | "pull" | "pan_left" | "pan_right";
      /** trouvée sur internet par l'assistant : d'où, sous quelle licence, pourquoi ; `checked` : gardée par l'auteur */
      found?: { page: string; url: string; license: string; why: string; sequence: string }; checked?: boolean;
      /** posée par le mode automatique : montrée dans le short, mais pas encore gardée par l'auteur */
      review?: boolean }[];
    contact: boolean;
    to_review: number;
    search: {
      job: { status: string; running: boolean; error: string | null; activity: string | null; added: number | null; rejected: number | null; unseen: boolean; timed_out: boolean } | null;
      sequences: Record<string, { status: "found" | "none" | "timeout" | "skipped" | "error" | null; why: string; hint: string; running?: boolean; waiting?: boolean }>;
      default_budget: number;
    };
    job: { status: string; running: boolean; error: string | null } | null };
  /** la carte de chaque séquence qui en porte une : un chiffre, une date ou une citation à l'écran */
  cards: { items: Record<string, { kind: "stat" | "date" | "quote"; big: string; small: string; by?: "author" | "assistant" }>;
    job: { status: string; running: boolean; error: string | null; kept: number | null; dropped: number | null; bare: number | null } | null };
  /** la sortie pour les plateformes : les formats du short et les textes à coller, dans un dossier du projet */
  export: { job: { status: string; running: boolean; error: string | null; progress: number; activity: string | null } | null;
    done: { at: number; folder: string; files: string[]; stale: boolean; texts: Record<string, PlatformText> } | null };
  /** le dépôt du short auprès du serveur RadioManager */
  deposit: Deposit;
  /** le short ouvert dans le monteur ; `stale` : refait depuis */
  edit: { opened: boolean; stale: boolean };
  /** le short présenté : un second rendu, monté plus nerveusement (plans par phrase, zooms, bruitages) */
  presented: { settings: { rhythm: string; sfx_on: boolean }; rhythms: string[]; job: Job | null;
    render: { at: number; seconds: number; stale: boolean; missing: string[]; shown_error: string | null;
      montage: { plans?: number; zooms?: number; bruitages?: number; transitions?: string[]; direction?: "assistant" | "rules";
        approche?: string; erreur_direction?: string | null;
        choix?: { at: number; kind: "cut" | "zoom"; transition?: string; word?: string; sound: string; why: string }[] } } | null };
  /** ce que l'auteur doit vérifier avant de publier : la mise en garde de la proposition, les doutes du script */
  checks: { id: string; text: string; origin: "proposal" | "script" | "support" | "length"; done: boolean }[];
  music_suggest: { status: string; running: boolean; error: string | null; wish: string; activity: string | null; proposals: Proposal[] | null; queries: string[] } | null;
  library_music: { rel: string; name: string; duration: number | null }[];
  unwritten: string[]; target: number;
  no_shoot: boolean; sequences: Sequence[]; seconds: number; voice_job: Job | null; render_job: Job | null; render: Render | null;
}

const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const pid = computed(() => String(route.params.pid));
const base = computed(() => `/api/projects/${pid.value}/voiceover`);
const view = ref<View | null>(null);
const title = ref("");
const kicker = ref("");
/** La fiche YouTube en cours de saisie : relue du studio tant qu'on n'y écrit pas. */
const pub = ref({ title: "", desc: "", tags: "" });
const musicInput = ref<HTMLInputElement>();
const backgroundInput = ref<HTMLInputElement>();
const sending = ref<number | null>(null);
const comparingDesigns = ref(false);
const pendingDesign = ref<ShortDesign | null>(null);
const selectedDesign = computed(() => pendingDesign.value ?? view.value?.settings.design ?? "classic");
const designPreviewKey = computed(() => JSON.stringify([view.value?.settings.title, view.value?.settings.kicker]));

const voiceJob = computed(() => (view.value?.voice_job?.running ? view.value.voice_job : null));
const renderJob = computed(() => (view.value?.render_job?.running ? view.value.render_job : null));
/** D'où vient le réglage de la voix de l'épisode, en une ligne (le pourquoi de l'assistant en infobulle). */
const tuningLine = computed(() => {
  const v = view.value?.voice_tuning;
  if (!v) return "";
  const values = t("voiceover.tuning.values", { temp: v.temperature, steps: v.steps });
  if (v.kept) return t("voiceover.tuning.kept", { values });
  const profile = v.profile ? t(`voiceover.tuning.profiles.${v.profile}`) : "";
  return t(`voiceover.tuning.by.${v.by ?? "voice"}`, { values, profile });
});
/** Le short présenté est expérimental : visible en développement seulement. */
const experimental = import.meta.env.DEV;
const presentedJob = computed(() => (view.value?.presented.job?.running ? view.value.presented.job : null));
const busy = computed(() => !!voiceJob.value || !!renderJob.value || !!presentedJob.value || !!view.value?.motion.job?.running || pendingDesign.value !== null);
const waiting = computed(() => view.value?.sequences.filter((s) => s.status !== "ready") ?? []);
const canSpeak = computed(() => !!view.value?.speech.installed && !!view.value.speech.model && !!view.value.settings.voice);

function receive(v: View) {
  const first = !view.value;
  view.value = v;
  // les champs en cours de saisie ne sont pas écrasés par le rafraîchissement
  if (first || document.activeElement?.id !== "vo-title") title.value = v.settings.title;
  if (first || document.activeElement?.id !== "vo-kicker") kicker.value = v.settings.kicker;
  const focus = document.activeElement?.id;
  if (first || focus !== "vo-pub-title") pub.value.title = v.publish.title;
  if (first || focus !== "vo-pub-desc") pub.value.desc = v.publish.desc;
  if (first || focus !== "vo-pub-tags") pub.value.tags = v.publish.tags.map((x) => `#${x}`).join(" ");
}

watch(pid, async (id) => {
  view.value = null;
  if (store.project?.id !== id) await open(id);
}, { immediate: true });

usePolling(async () => {
  receive(await api<View>(base.value));
  return busy.value || view.value?.publish.upload?.running || view.value?.music_suggest?.running || view.value?.topic_job?.running || view.value?.chain?.running || view.value?.visuals.job?.running || view.value?.visuals.search.job?.running || view.value?.cards.job?.running || view.value?.export.job?.running || view.value?.deposit.job?.running ? 1000 : 5000;
});

async function act(run: () => Promise<View>) {
  try {
    receive(await run());
  } catch (e) {
    toast((e as Error).message, true);
  }
}

const save = (values: Record<string, unknown>) => act(() => putJson<View>(base.value, values));
async function saveDesign(design: ShortDesign, input: HTMLInputElement) {
  const focused = document.activeElement === input;
  pendingDesign.value = design;
  try {
    await save({ design });
  } finally {
    pendingDesign.value = null;
    await nextTick();
    if (focused && document.activeElement === document.body) input.focus({ preventScroll: true });
  }
}
const speak = (ids?: string[]) => { stop(); return act(() => post<View>(`${base.value}/voice`, { sequences: ids ?? null })); };
const render = () => act(() => post<View>(`${base.value}/render`));
/** Le format du projet : coché, la barre du haut ne garde que la préproduction et cette page. */
async function setNoShoot(value: boolean) {
  await save({ no_shoot: value });
  await refresh();
}
/** Tout enchaîner : l'assistant écrit le script s'il est vide, la voix le dit, le short est fabriqué. */
const stopAfterScript = ref(false);
const chain = (rewrite = false) => { stop(); return act(() => post<View>(`${base.value}/chain`, { rewrite, stop_after_script: rewrite || stopAfterScript.value })); };
const cancelChain = () => act(() => post<View>(`${base.value}/chain/cancel`));
const chaining = computed(() => !!view.value?.chain?.running);
/** Réécrire tout le script efface ce que l'auteur y a corrigé : on le lui dit avant. */
const confirmRewrite = ref(false);
/** Une séquence réécrite seule, d'après une consigne : le panneau ouvert sous elle. */
const reword = ref<{ id: string; instruction: string } | null>(null);
async function rewriteSequence() {
  const r = reword.value;
  if (!r || !r.instruction.trim()) return;
  stop();
  await act(() => post<View>(`${base.value}/sequences/${r.id}/rewrite`, { instruction: r.instruction }));
  if (view.value?.chain?.running) reword.value = null;
}
const setCheck = (id: string, done: boolean) => act(() => putJson<View>(`${base.value}/checks/${id}`, { done }));
const unchecked = computed(() => view.value?.checks.filter((c) => !c.done).length ?? 0);
const savePublish = (values: Record<string, unknown>) => act(() => putJson<View>(`${base.value}/publish`, values));
const publish = () => act(() => post<View>(`${base.value}/publish`));
const cancelPublish = () => act(() => post<View>(`${base.value}/publish/cancel`));
const cancel = () => act(() => post<View>(`${base.value}/cancel`));
const savePresented = (values: Record<string, unknown>) => act(() => putJson<View>(`${base.value}/presented`, values));
const renderPresented = () => act(() => post<View>(`${base.value}/presented/render`));
const cancelPresented = () => act(() => post<View>(`${base.value}/presented/cancel`));

function pickMusic(e: Event) {
  const el = e.target as HTMLInputElement;
  const file = el.files?.[0];
  el.value = "";
  if (file) act(() => upload<View>(`${base.value}/music`, [file], "file"));
}
function pickBackground(e: Event) {
  const el = e.target as HTMLInputElement;
  const file = el.files?.[0];
  el.value = "";
  if (!file) return;
  sending.value = 0;
  act(() => upload<View>(`${base.value}/background`, [file], "file", {}, (f) => { sending.value = Math.round(f * 100); }))
    .finally(() => { sending.value = null; });
}
/** Le panier d'images : on en dépose plusieurs d'un coup, puis on les place, ou l'assistant le fait. */
const visualInput = ref<HTMLInputElement>();
async function pickVisuals(e: Event) {
  const el = e.target as HTMLInputElement;
  const files = [...(el.files ?? [])];
  el.value = "";
  for (const file of files) {
    sending.value = 0;
    await act(() => upload<View>(`${base.value}/visuals`, [file], "file", {}, (f) => { sending.value = Math.round(f * 100); }));
  }
  sending.value = null;
}
const setVisual = (id: string, values: Record<string, unknown>) => act(() => putJson<View>(`${base.value}/visuals/${id}`, values));
const removeVisual = (id: string) => act(() => del<View>(`${base.value}/visuals/${id}`));
/** La carte d'une séquence : le panneau ouvert sous elle, prérempli par ce qu'elle porte déjà. */
const cardEdit = ref<{ id: string; kind: string; big: string; small: string } | null>(null);
function openCard(id: string) {
  const c = view.value?.cards.items[id];
  cardEdit.value = cardEdit.value?.id === id ? null : { id, kind: c?.kind ?? "stat", big: c?.big ?? "", small: c?.small ?? "" };
}
async function saveCard(remove = false) {
  const c = cardEdit.value;
  if (!c) return;
  await act(() => putJson<View>(`${base.value}/cards/${c.id}`, remove ? { kind: "", big: "" } : { kind: c.kind, big: c.big, small: c.small }));
  cardEdit.value = null;
}
const proposeCards = () => act(() => post<View>(`${base.value}/cards/propose`));
/** Ouvre le short dans le monteur (ou y remet le short refait), puis y va. */
async function openEditor(go: boolean) {
  await act(() => post<View>(`${base.value}/edit`));
  if (go && view.value?.edit.opened) router.push(`/p/${pid.value}/montage`);
}
const prepareExport = () => act(() => post<View>(`${base.value}/export`));
const depositShort = () => act(() => post<View>(`${base.value}/deposit`));
const refreshDeposit = () => act(() => post<View>(`${base.value}/deposit/refresh`));
const revealExport = () => post(`${base.value}/export/reveal`).catch((e) => toast((e as Error).message, true));
/** Ce qu'on colle sur une plateforme : le titre s'il y en a un, le texte, les mots-clés. */
const platformText = (x: PlatformText) => [x.title, x.text, x.tags.map((tag) => `#${tag}`).join(" ")].filter(Boolean).join("\n\n");
/** La recherche d'images sur internet ; `searchAuto` : les poser sans attendre la validation. */
const searchAuto = ref(false);
/** Le temps accordé à la recherche, en secondes (0 : sans limite) : gardé d'une fois sur l'autre. */
const searchBudget = usePref<number>("voiceover.searchBudget", 180);
const BUDGETS = [60, 120, 180, 300, 0];
const searchVisuals = () => act(() => post<View>(`${base.value}/visuals/search`, { auto: searchAuto.value, budget: searchBudget.value }));
/** Une séquence seule : relancer la recherche avec une suggestion, ou y déposer sa propre image. */
const hints = reactive<Record<string, string>>({});
const searchSequence = (sid: string) => act(() => post<View>(`${base.value}/visuals/search`,
  { auto: searchAuto.value, budget: searchBudget.value, sequence: sid, hint: hints[sid] ?? view.value?.visuals.search.sequences[sid]?.hint ?? "" }));
const sequenceInput = ref<HTMLInputElement>();
let sequenceTarget = "";
function chooseForSequence(sid: string) {
  sequenceTarget = sid;
  sequenceInput.value?.click();
}
async function pickForSequence(e: Event) {
  const el = e.target as HTMLInputElement;
  const file = el.files?.[0];
  el.value = "";
  if (!file) return;
  sending.value = 0;
  await act(() => upload<View>(`${base.value}/visuals`, [file], "file", { sequence: sequenceTarget }, (f) => { sending.value = Math.round(f * 100); }));
  sending.value = null;
}
const imagesOf = (sid: string) => view.value?.visuals.items.filter((v) => v.sequence === sid).slice(0, 3) ?? [];
const seqTitle = (id: string) => view.value?.sequences.find((s) => s.id === id)?.title || t("voiceover.untitled");
const placeVisuals = () => act(() => post<View>(`${base.value}/visuals/place`));
const removeBackground = () => act(() => del<View>(`${base.value}/background`));

// les fonds du studio : un style et une rubrique (sa teinte). En automatique, la rubrique est celle que
// l'assistant donne au sujet ; en manuel, celle que l'auteur clique.
type BackdropMode = "none" | "auto" | "manual";
const backdropMode = computed<BackdropMode>(() => view.value?.settings.backdrop?.mode ?? "none");
const backdropCategory = computed(() => {
  const chosen = view.value?.settings.backdrop;
  const fallback = view.value?.backdrops.categories[0]?.key ?? "";
  return (chosen?.mode === "manual" ? chosen.category : view.value?.settings.topic) ?? fallback;
});
function setBackdrop(patch: Partial<Backdrop>) {
  const current = view.value?.settings.backdrop;
  const direction = patch.style !== undefined || patch.movement !== undefined ? "manual" : current?.direction ?? "manual";
  save({ backdrop: { mode: "manual", style: view.value?.backdrops.styles[0], movement: "fixe", ...current, direction, ...patch } });
}
function setBackdropMode(mode: BackdropMode) {
  if (mode === "none") save({ backdrop: null });
  // en passant en manuel, on part de la teinte affichée
  else setBackdrop(mode === "manual" ? { mode, category: backdropCategory.value } : { mode });
}
const askTopic = () => act(() => post<View>(`${base.value}/backdrop/topic`));
const motionPreview = ref<HTMLDialogElement>();
const previewTemplate = ref<string | null>(null);
const motionName = (m: Pick<MotionTemplate, "label" | "label_en">) => locale.value.startsWith("fr") ? m.label : m.label_en;
const motionDescription = (m: Pick<MotionTemplate, "description" | "description_en">) => locale.value.startsWith("fr") ? m.description : m.description_en;
const shownProfile = computed(() => view.value?.motion_profiles.find((p) => p.key === view.value?.settings.motion_profile_shown));
const motionPreviewUrl = (key: string) => `${base.value}/motion/preview/${key}?profile=${view.value?.settings.motion_profile_shown}&design=${view.value?.settings.design ?? "classic"}`;
const motionAllowed = (key: string, value: string) => {
  const p = shownProfile.value;
  return !p || (key === "enter" ? p.enters.includes(value) : key === "emphasis" ? p.emphases.includes(value) : true);
};
const motionKeyName = (key: string) => {
  const found = view.value?.motion.catalog.find((m) => m.key === key);
  return found ? motionName(found) : key;
};
const setMotion = (sid: string, template: string) => act(() => putJson<View>(`${base.value}/motion/${sid}`, { template }));
const setMotionOption = (sid: string, key: string, value: string | boolean) => act(() => putJson<View>(`${base.value}/motion/${sid}`,
  { template: view.value?.motion.choices[sid] ?? "auto", options: { [key]: value } }));
const composeMotion = () => act(() => post<View>(`${base.value}/motion/compose`));
function previewMotion(key: string) {
  previewTemplate.value = key;
  motionPreview.value?.showModal();
}
const removeMusic = () => act(() => del<View>(`${base.value}/music`));

/** Les musiques libres de droits cherchées en ligne (la recherche de la bibliothèque) : écoutées, puis prises. */
interface FreeTrack { id: string; preview: string; title: string; creator: string; license: string; duration: number | null }
const free = ref<{ q: string; busy: boolean; items: FreeTrack[] | null; taking: string | null }>({ q: "", busy: false, items: null, taking: null });
async function searchFree() {
  if (!free.value.q.trim() || free.value.busy) return;
  free.value.busy = true;
  try {
    const found = await api<{ items: FreeTrack[] }>(`/api/projects/library/free?category=musique&q=${encodeURIComponent(free.value.q)}`);
    free.value.items = found.items.slice(0, 8);
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    free.value.busy = false;
  }
}
/** Télécharge la musique dans la bibliothèque commune, puis la pose sur ce short. */
async function takeFree(track: FreeTrack) {
  stop();
  free.value.taking = track.id;
  try {
    const added = await post<{ rel: string }>("/api/projects/library/free", { category: "musique", id: track.id });
    await save({ music_lib: added.rel });
    free.value.items = null;
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    free.value.taking = null;
  }
}
/** L'assistant propose : il lit le script (et le souhait écrit ici), choisit dans la bibliothèque et cherche en ligne. */
const wish = ref("");
const suggest = () => act(() => post<View>(`${base.value}/music/suggest`, { wish: wish.value }));
/** La recherche à la main n'a rien donné : sa description passe à l'assistant, qui trouve les mots-clés. */
function askFromSearch() {
  wish.value = free.value.q;
  free.value.items = null;
  return suggest();
}
const cancelSuggest = () => act(() => post<View>(`${base.value}/music/suggest/cancel`));
const libraryUrl = (rel: string) => `/api/projects/library/file/${rel.split("/").map(encodeURIComponent).join("/")}`;
const proposalKey = (p: Proposal) => `idea:${p.rel ?? p.id}`;
async function takeProposal(p: Proposal) {
  if (p.source === "library") { stop(); await save({ music_lib: p.rel }); } else await takeFree({ id: p.id! } as FreeTrack);
}
const gainLabel = (db: number) => (db > 0 ? `+${db} dB` : db < 0 ? `−${-db} dB` : t("voiceover.musicLevelNormal"));

/** L'écoute d'une séquence : une à la fois. */
const playing = ref<string | null>(null);
let player: HTMLAudioElement | null = null;
function stop() {
  player?.pause();
  player = null;
  playing.value = null;
}
function play(key: string, url: string) {
  if (playing.value === key) return stop();
  stop();
  player = new Audio(url);
  player.onended = stop;
  playing.value = key;
  player.play().catch(stop);
}
const listen = (s: Sequence) => play(s.id, `${base.value}/audio/${s.id}?v=${s.at}`);
onUnmounted(stop);

const statusLabel = (s: Sequence) => (voiceJob.value?.current === s.id ? t("voiceover.speaking")
  : s.status === "ready" ? fmtDuration(s.seconds ?? 0) : s.status === "stale" ? t("voiceover.stale") : t("voiceover.todo"));
const when = (at: number) => new Date(at * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
</script>

<template>
  <div class="page">
    <div class="titles">
      <span class="eyebrow">{{ store.project?.title }}</span>
      <span class="h1">{{ t("voiceover.title") }}</span>
      <p class="intro muted">{{ t("voiceover.intro") }}</p>
    </div>

    <template v-if="view">
      <label class="check format">
        <input type="checkbox" :checked="view.no_shoot" @change="setNoShoot(($event.target as HTMLInputElement).checked)">
        <span>{{ t("voiceover.noShoot") }}</span>
      </label>
      <p v-if="!view.speech.installed" class="notice">{{ t("voiceover.notInstalled") }}</p>
      <p v-else-if="!view.speech.model" class="notice">{{ t("voiceover.noModel") }}</p>
      <p v-else-if="!view.speech.voices.length" class="notice">
        {{ t("voiceover.noVoice") }} <RouterLink to="/settings/voices">{{ t("voiceover.openVoices") }}</RouterLink>
      </p>

      <section class="block chain">
        <div class="bar">
          <button v-if="chaining" class="btn lg" @click="cancelChain">{{ t("common.stop") }}</button>
          <button v-else class="btn lg red" :disabled="busy || !canSpeak" @click="chain()">
            {{ view.sequences.length ? t("voiceover.chain.run") : t("voiceover.chain.runAll") }}
          </button>
          <button v-if="!chaining && view.sequences.length" class="btn md" :disabled="busy" @click="confirmRewrite = !confirmRewrite">{{ t("voiceover.chain.rewrite") }}</button>
          <label v-if="!chaining && !view.sequences.length" class="check">
            <input v-model="stopAfterScript" type="checkbox"><span>{{ t("voiceover.chain.stopAfterScript") }}</span>
          </label>
          <span v-if="chaining" class="muted small">
            {{ t(`voiceover.chain.stage.${view.chain!.stage ?? "script"}`) }} · {{ view.chain!.activity ?? t("voiceover.queued") }} · {{ Math.round(view.chain!.progress * 100) }} %
          </span>
        </div>
        <div v-if="confirmRewrite && !chaining" class="to-check">
          <b>{{ t("voiceover.chain.rewriteWarn") }}</b>
          <div class="bar">
            <button class="btn md red" :disabled="busy" @click="confirmRewrite = false; chain(true)">{{ t("voiceover.chain.rewriteGo") }}</button>
            <button class="btn md" @click="confirmRewrite = false">{{ t("common.cancel") }}</button>
          </div>
        </div>
        <p v-if="!chaining" class="hint">{{ t("voiceover.chain.hint") }}</p>
        <p v-if="view.chain?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.chain.error }) }}</p>
        <p v-if="view.chain?.stopped_after_script && !chaining" class="ok">{{ t("voiceover.chain.stopped") }}</p>
        <div v-if="view.chain?.full && view.chain.notes.length" class="to-check clear">
          <b>{{ t("voiceover.chain.notes") }}</b>
          <span v-for="(n, i) in view.chain.notes" :key="i" class="small">{{ n }}</span>
        </div>
        <div v-if="view.checks.length" class="to-check" :class="{ clear: !unchecked }">
          <b>{{ t("voiceover.chain.toCheck") }}</b>
          <label v-for="c in view.checks" :key="c.id" class="check" :class="{ done: c.done }">
            <input type="checkbox" :checked="c.done" :disabled="busy" @change="setCheck(c.id, ($event.target as HTMLInputElement).checked)">
            <span>{{ c.text }} <i>{{ t(`voiceover.chain.from.${c.origin}`) }}</i></span>
          </label>
        </div>
      </section>

      <section class="block">
        <div class="block-head">
          <span class="step-n">1</span>
          <span class="h2">{{ t("voiceover.text") }}</span>
          <span class="spacer" />
          <RouterLink class="btn sm" :to="`/p/${pid}/script`">{{ t("voiceover.editScript") }}</RouterLink>
        </div>
        <p v-if="!view.sequences.length" class="empty muted">{{ t("voiceover.empty") }}</p>
        <template v-else>
          <div class="bar">
            <label class="inline">
              <span class="muted">{{ t("voiceover.voice") }}</span>
              <select class="input" :value="view.settings.voice" :disabled="busy" @change="save({ voice: ($event.target as HTMLSelectElement).value })">
                <option v-for="v in view.speech.voices" :key="v.id" :value="v.id">{{ v.nom }}</option>
              </select>
            </label>
            <span class="muted small" :title="view.voice_tuning.reason || ''">{{ tuningLine }}</span>
            <span class="spacer" />
            <span v-if="voiceJob" class="muted small">{{ t("voiceover.speakingAll", { pct: Math.round(voiceJob.progress * 100) }) }}</span>
            <button v-if="voiceJob" class="btn md" @click="cancel">{{ t("common.stop") }}</button>
            <button v-else class="btn md dark" :disabled="busy || !canSpeak || !waiting.length" @click="speak()">
              {{ waiting.length ? t("voiceover.speakWaiting", { n: waiting.length }, waiting.length) : t("voiceover.allSpoken") }}
            </button>
          </div>
          <p v-if="view.unwritten.length" class="warn">{{ t("voiceover.unwritten", { titles: view.unwritten.join(", ") }) }}</p>
          <div v-for="s in view.sequences" :key="s.id" class="seq" :class="s.status">
            <div class="seq-head">
              <span class="seq-title">{{ s.title || t("voiceover.untitled") }}</span>
              <span class="tag" :class="s.status">{{ statusLabel(s) }}</span>
              <span v-if="s.target" class="tag" :class="{ over: s.seconds != null && s.seconds > s.target * 1.3 }" :title="t('voiceover.targetHint')">
                {{ t("voiceover.target", { n: s.target }) }}
              </span>
              <span v-if="s.support?.plain" class="tag" :title="t('voiceover.support.plainHint')">{{ t("voiceover.support.plain") }}</span>
              <span v-else-if="s.support && !s.support.quotes.length" class="tag bare" :title="t('voiceover.support.bareHint')">{{ t("voiceover.support.bare") }}</span>
              <span class="spacer" />
              <button class="btn sm" :disabled="s.status === 'todo'" @click="listen(s)">
                {{ playing === s.id ? `■ ${t("common.stop")}` : `▶ ${t("common.play")}` }}
              </button>
              <button class="btn sm" :disabled="busy || !canSpeak" @click="speak([s.id])">
                {{ s.status === "todo" ? t("voiceover.speak") : t("voiceover.speakAgain") }}
              </button>
              <button class="btn sm" :disabled="busy || chaining" @click="reword = reword?.id === s.id ? null : { id: s.id, instruction: '' }">
                {{ t("voiceover.reword.open") }}
              </button>
              <button class="btn sm" :disabled="busy" @click="openCard(s.id)">{{ t("voiceover.cards.open") }}</button>
            </div>
            <p v-if="view.cards.items[s.id] && cardEdit?.id !== s.id" class="card-line">
              <span class="tag">{{ t(`voiceover.cards.kind.${view.cards.items[s.id].kind}`) }}</span>
              <b>{{ view.cards.items[s.id].big }}</b> {{ view.cards.items[s.id].small }}
              <i v-if="view.cards.items[s.id].by === 'assistant'">{{ t("voiceover.cards.byAssistant") }}</i>
            </p>
            <div v-if="cardEdit?.id === s.id" class="reword">
              <div class="card-fields">
                <select v-model="cardEdit.kind" class="input">
                  <option v-for="k in ['stat', 'date', 'quote']" :key="k" :value="k">{{ t(`voiceover.cards.kind.${k}`) }}</option>
                </select>
                <input v-model="cardEdit.big" class="input" maxlength="90" :placeholder="t(`voiceover.cards.big.${cardEdit.kind}`)">
                <input v-model="cardEdit.small" class="input" maxlength="120" :placeholder="t(`voiceover.cards.small.${cardEdit.kind}`)">
              </div>
              <div class="bar">
                <button class="btn md dark" :disabled="busy || !cardEdit.big.trim()" @click="saveCard()">{{ t("common.save") }}</button>
                <button v-if="view.cards.items[s.id]" class="btn md" :disabled="busy" @click="saveCard(true)">{{ t("voiceover.cards.remove") }}</button>
                <button class="btn md" @click="cardEdit = null">{{ t("common.cancel") }}</button>
                <span class="hint">{{ t("voiceover.cards.hint") }}</span>
              </div>
            </div>
            <div v-if="reword?.id === s.id" class="reword">
              <textarea v-model="reword.instruction" class="textarea" rows="2" maxlength="1000" :placeholder="t('voiceover.reword.placeholder')" />
              <div class="bar">
                <button class="btn md red" :disabled="busy || chaining || !reword.instruction.trim()" @click="rewriteSequence">{{ t("voiceover.reword.go") }}</button>
                <button class="btn md" @click="reword = null">{{ t("common.cancel") }}</button>
                <span class="hint">{{ t("voiceover.reword.hint") }}</span>
              </div>
            </div>
            <p v-if="s.intent" class="seq-intent">{{ s.intent }}</p>
            <p class="seq-text">{{ s.text }}</p>
            <div v-if="s.support && (s.support.quotes.length || s.support.dropped || s.support.edited)" class="support">
              <b v-if="s.support.quotes.length">{{ t("voiceover.support.title") }}</b>
              <p v-for="q in s.support.quotes" :key="q.source + q.quote" class="quote">
                « {{ q.quote }} » <i>{{ q.name || t("voiceover.support.pasted") }}</i>
              </p>
              <p v-if="s.support.dropped" class="warn">{{ t("voiceover.support.dropped", { n: s.support.dropped }, s.support.dropped) }}</p>
              <p v-if="s.support.edited" class="warn">{{ t("voiceover.support.edited") }}</p>
            </div>
            <p v-for="w in s.warnings" :key="w" class="warn">{{ w }}</p>
          </div>
          <p v-if="view.voice_job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.voice_job.error }) }}</p>
          <span class="hint">{{ t("voiceover.textHint") }} <RouterLink to="/settings/pronunciation">{{ t("voiceover.openLexicon") }}</RouterLink></span>
        </template>
      </section>

      <section class="block">
        <div class="block-head">
          <span class="step-n">2</span>
          <span class="h2">{{ t("voiceover.short") }}</span>
        </div>
        <div class="fields">
          <label class="fld">
            <span>{{ t("voiceover.kicker") }}</span>
            <input id="vo-kicker" v-model="kicker" class="input" maxlength="120" :disabled="busy" @change="save({ kicker })">
          </label>
          <label class="fld wide">
            <span>{{ t("voiceover.slideTitle") }}</span>
            <input id="vo-title" v-model="title" class="input" maxlength="120" :disabled="busy" :placeholder="t('voiceover.noSlide')" @change="save({ title })">
          </label>
        </div>
        <fieldset class="short-design" :disabled="busy || chaining" aria-describedby="short-design-hint">
          <legend>{{ t("voiceover.design.title") }}</legend>
          <p id="short-design-hint" class="hint">{{ t("voiceover.design.hint") }}</p>
          <div class="design-options">
            <label v-for="(colors, design) in SHORT_DESIGNS" :key="design" class="design-option" :class="{ chosen: selectedDesign === design }">
              <input type="radio" name="short-design" :value="design" :checked="selectedDesign === design"
                :aria-labelledby="`short-design-name-${design}`" :aria-describedby="`short-design-desc-${design}`"
                @change="saveDesign(design, $event.target as HTMLInputElement)">
              <span class="design-copy">
                <strong :id="`short-design-name-${design}`">{{ t(`voiceover.design.${design}.name`) }}</strong>
                <span class="design-colors" aria-hidden="true">
                  <span v-for="(color, i) in view.design_colors?.[design] ?? colors" :key="i" :style="{ backgroundColor: color }" />
                </span>
                <span :id="`short-design-desc-${design}`" class="design-description">{{ t(`voiceover.design.${design}.description`) }}</span>
              </span>
            </label>
          </div>
          <label class="check">
            <input type="checkbox" :checked="view.settings.design_auto"
              @change="save({ design: ($event.target as HTMLInputElement).checked ? 'auto' : view.settings.design })">
            <span>{{ t("voiceover.design.auto") }}</span>
          </label>
          <p v-if="view.settings.design_auto" class="hint">{{ view.settings.design_reason || t("voiceover.design.waiting") }}</p>
        </fieldset>
        <details class="design-preview" @toggle="comparingDesigns = ($event.target as HTMLDetailsElement).open">
          <summary>{{ t("voiceover.design.compare") }}</summary>
          <div v-if="comparingDesigns" class="design-preview-grid">
            <figure v-for="(_, design) in SHORT_DESIGNS" :key="design">
              <figcaption>{{ t(`voiceover.design.${design}.name`) }}</figcaption>
              <div class="design-preview-frame">
                <iframe :key="designPreviewKey" :src="`${base}/design/preview/${design}`"
                  :title="t('voiceover.design.preview', { design: t(`voiceover.design.${design}.name`) })" sandbox="" tabindex="-1" />
              </div>
            </figure>
          </div>
        </details>
        <template v-if="view.sequences.length">
        <label class="fld">
          <span>{{ t("voiceover.pace.label") }}</span>
          <select class="input pace" :value="view.settings.pace" :disabled="busy" @change="save({ pace: ($event.target as HTMLSelectElement).value })">
            <option v-for="k in ['tight', 'normal', 'calm']" :key="k" :value="k">{{ t(`voiceover.pace.${k}`) }}</option>
          </select>
          <span class="hint">{{ t("voiceover.pace.hint") }}</span>
        </label>
        <label class="check">
          <input type="checkbox" :checked="view.settings.numbers" :disabled="busy" @change="save({ numbers: ($event.target as HTMLInputElement).checked })">
          <span>{{ t("voiceover.numbers") }}</span>
        </label>
        <label class="check">
          <input type="checkbox" :checked="view.settings.mentions" :disabled="busy" @change="save({ mentions: ($event.target as HTMLInputElement).checked })">
          <span>{{ t("voiceover.mentions") }}</span>
        </label>
        <div class="bar">
          <span class="muted">{{ t("voiceover.background") }}</span>
          <img v-if="view.settings.background?.kind === 'image'" class="bg-thumb" :src="`${base}/background?v=${view.settings.background.v}`" alt="">
          <video v-else-if="view.settings.background" class="bg-thumb" muted preload="metadata" :src="`${base}/background?v=${view.settings.background.v}`" />
          <span>{{ view.settings.background?.name ?? t("voiceover.backgroundGradient") }}</span>
          <input ref="backgroundInput" type="file" accept="image/jpeg,image/png,image/webp,video/*,.mkv" hidden @change="pickBackground">
          <button class="btn sm" :disabled="busy || sending != null" @click="backgroundInput?.click()">
            {{ sending != null ? t("voiceover.sending", { pct: sending }) : t("voiceover.musicChoose") }}
          </button>
          <button v-if="view.settings.background" class="btn sm" :disabled="busy" @click="removeBackground">{{ t("common.remove") }}</button>
          <span class="hint">{{ t("voiceover.backgroundHint") }}</span>
        </div>
        <div class="backdrops">
          <div class="bar">
            <span class="muted">{{ t("voiceover.backdrops.title") }}</span>
            <span class="modes">
              <button v-for="m in (['none', 'auto', 'manual'] as BackdropMode[])" :key="m" :class="{ on: m === backdropMode }" :disabled="busy" @click="setBackdropMode(m)">
                {{ t(`voiceover.backdrops.modes.${m}`) }}
              </button>
            </span>
            <span class="hint">{{ t(`voiceover.backdrops.modeHints.${backdropMode}`) }}</span>
          </div>
          <template v-if="view.settings.backdrop">
            <div v-if="backdropMode === 'auto'" class="bar">
              <span class="swatch on" :style="{ background: view.backdrops.categories.find((c) => c.key === backdropCategory)?.color }" />
              <span v-if="view.topic_job?.running" class="muted">{{ t("voiceover.backdrops.asking") }}</span>
              <span v-else-if="view.settings.topic">{{ t("voiceover.backdrops.topic", { topic: t(`voiceover.backdrops.categories.${view.settings.topic}`) }) }}</span>
              <span v-else class="muted">{{ t("voiceover.backdrops.noTopic") }}</span>
              <button class="btn sm" :disabled="busy || !!view.topic_job?.running || !view.sequences.length" @click="askTopic">
                {{ view.settings.topic ? t("voiceover.backdrops.askAgain") : t("voiceover.backdrops.ask") }}
              </button>
              <span v-if="view.topic_job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.topic_job.error }) }}</span>
            </div>
            <div v-else class="bar">
              <button v-for="c in view.backdrops.categories" :key="c.key" class="swatch" :class="{ on: c.key === backdropCategory }"
                :style="{ background: c.color }" :title="t(`voiceover.backdrops.categories.${c.key}`)" :disabled="busy" @click="setBackdrop({ category: c.key })" />
              <span>{{ t(`voiceover.backdrops.categories.${backdropCategory}`) }}</span>
            </div>
            <div class="bar">
              <button v-for="s in view.backdrops.styles" :key="s" class="backdrop" :class="{ on: view.settings.backdrop.style === s }" :disabled="busy" @click="setBackdrop({ style: s })">
                <img :src="`${base}/backdrops/${s}/${backdropCategory}`" alt="" loading="lazy">
                <span>{{ t(`voiceover.backdrops.styles.${s}`) }}</span>
              </button>
            </div>
            <label class="check">
              <input type="checkbox" :checked="view.settings.backdrop.direction === 'auto'" :disabled="busy"
                @change="setBackdrop({ direction: ($event.target as HTMLInputElement).checked ? 'auto' : 'manual' })">
              <span>{{ t("voiceover.backdrops.autoDirection") }}</span>
            </label>
            <p v-if="view.settings.backdrop.direction === 'auto' && view.settings.backdrop.reason" class="hint">{{ view.settings.backdrop.reason }}</p>
            <div class="bar">
              <span class="muted">{{ t("voiceover.backdrops.movement") }}</span>
              <span class="modes">
                <button v-for="m in view.backdrops.movements" :key="m" :class="{ on: m === view.settings.backdrop.movement }" :disabled="busy" @click="setBackdrop({ movement: m })">
                  {{ t(`voiceover.backdrops.movements.${m}`) }}
                </button>
              </span>
              <span class="hint">{{ t(`voiceover.backdrops.movementHints.${view.settings.backdrop.movement}`) }}</span>
            </div>
            <span v-if="view.settings.background" class="hint">{{ t("voiceover.backdrops.hidden") }}</span>
          </template>
        </div>
        <div class="motion-library">
          <div class="bar">
            <span class="muted">{{ t("voiceover.motion.title") }}</span>
            <button class="btn sm" :disabled="busy || !!view.chain?.running || !view.sequences.length" @click="composeMotion">
              {{ view.motion.job?.running ? t("voiceover.motion.composing") : t("voiceover.motion.compose") }}
            </button>
            <label class="check">
              <input type="checkbox" :checked="view.settings.motion_on" :disabled="busy"
                @change="save({ motion_on: ($event.target as HTMLInputElement).checked })">
              <span>{{ t("voiceover.motion.enabled") }}</span>
            </label>
          </div>
          <p class="hint">{{ t("voiceover.motion.hint") }}</p>
          <div class="motion-profile">
            <label for="motion-profile">{{ t("voiceover.motion.profile") }}</label>
            <select id="motion-profile" :value="view.settings.motion_profile" :disabled="busy"
              @change="save({ motion_profile: ($event.target as HTMLSelectElement).value })">
              <option value="auto">{{ t("voiceover.motion.profileAuto") }}</option>
              <option v-for="p in view.motion_profiles" :key="p.key" :value="p.key">{{ motionName(p) }}</option>
            </select>
            <span v-if="shownProfile" class="hint">
              <template v-if="view.settings.motion_profile === 'auto'">{{ motionName(shownProfile) }} · </template>{{ motionDescription(shownProfile) }}
            </span>
          </div>
          <p v-if="view.motion.job?.status === 'error'" class="warn">{{ view.motion.job.error }}</p>
          <details>
            <summary>{{ t("voiceover.motion.browse", { n: view.motion.catalog.length }) }}</summary>
            <div class="motion-grid">
              <article v-for="m in view.motion.catalog" :key="m.key" class="motion-tile">
                <div class="motion-thumb">
                  <iframe :src="motionPreviewUrl(m.key)" :title="motionName(m)" loading="lazy" sandbox="allow-scripts" tabindex="-1" />
                </div>
                <strong>{{ motionName(m) }}</strong>
                <p class="hint">{{ motionDescription(m) }}</p>
                <button class="btn sm" @click="previewMotion(m.key)">{{ t("voiceover.motion.preview") }}</button>
              </article>
            </div>
          </details>
          <div v-if="view.settings.motion_on" class="motion-sequences">
            <div v-for="s in view.sequences" :key="s.id" class="motion-sequence">
              <label :for="`motion-${s.id}`">{{ s.title || t("voiceover.untitled") }}</label>
              <select :id="`motion-${s.id}`" :value="view.motion.choices[s.id] ?? 'auto'" :disabled="busy"
                @change="setMotion(s.id, ($event.target as HTMLSelectElement).value)">
                <option value="auto">{{ t("voiceover.motion.auto") }}</option>
                <option v-for="m in view.motion.catalog" :key="m.key" :value="m.key">{{ motionName(m) }}</option>
                <option value="none">{{ t("voiceover.motion.none") }}</option>
              </select>
              <template v-if="view.motion.items[s.id]">
                <span class="hint">{{ motionKeyName(view.motion.items[s.id]!.template) }} · {{ t(`voiceover.motion.media.${view.motion.items[s.id]!.media}`) }}</span>
                <span class="hint">{{ view.motion.items[s.id]!.reason }}</span>
                <details class="motion-controls">
                  <summary>{{ t("voiceover.motion.optionsTitle") }}</summary>
                  <div class="motion-controls-grid">
                    <label v-for="key in ['motion_style', 'enter', 'emphasis', 'surface']" :key="key">
                      <span>{{ t(`voiceover.motion.controls.${key}`) }}</span>
                      <select :value="view.motion.options[s.id]?.[key] ?? 'auto'" :disabled="busy"
                        @change="setMotionOption(s.id, key, ($event.target as HTMLSelectElement).value)">
                        <option value="auto">{{ t("voiceover.motion.auto") }}</option>
                        <option v-for="value in view.motion.controls[key]" :key="value" :value="value" :disabled="!motionAllowed(key, value)">{{ t(`voiceover.motion.values.${value}`) }}</option>
                      </select>
                    </label>
                    <label class="check">
                      <input type="checkbox" :checked="!!view.motion.items[s.id]?.options?.ambient && shownProfile?.ambient !== false" :disabled="busy || shownProfile?.ambient === false"
                        @change="setMotionOption(s.id, 'ambient', ($event.target as HTMLInputElement).checked)">
                      <span>{{ t("voiceover.motion.ambient") }}</span>
                    </label>
                  </div>
                </details>
              </template>
            </div>
          </div>
        </div>
        <dialog ref="motionPreview" class="motion-dialog" @close="previewTemplate = null">
          <div class="bar"><strong>{{ t("voiceover.motion.title") }}</strong><button class="btn sm" @click="motionPreview?.close()">{{ t("voiceover.motion.close") }}</button></div>
          <div class="motion-large"><iframe v-if="previewTemplate" :key="previewTemplate" :src="motionPreviewUrl(previewTemplate)" :title="t('voiceover.motion.title')" sandbox="allow-scripts" /></div>
        </dialog>
        <div class="visuals">
          <div class="bar">
            <span class="muted">{{ t("voiceover.visuals.title") }}</span>
            <input ref="visualInput" type="file" accept="image/jpeg,image/png,image/webp" multiple hidden @change="pickVisuals">
            <button class="btn sm" :disabled="busy || sending != null" @click="visualInput?.click()">{{ t("voiceover.visuals.add") }}</button>
            <button v-if="view.visuals.items.length" class="btn sm" :disabled="busy || !!view.visuals.job?.running || !view.sequences.length" @click="placeVisuals">
              {{ view.visuals.job?.running ? t("voiceover.visuals.placing") : t("voiceover.visuals.place") }}
            </button>
            <span class="hint">{{ t("voiceover.visuals.hint") }}</span>
          </div>
          <div class="bar">
            <span class="muted">{{ t("voiceover.visuals.search.title") }}</span>
            <button class="btn sm" :disabled="busy || !!view.visuals.search.job?.running || !view.sequences.length" @click="searchVisuals">
              {{ view.visuals.search.job?.running ? t("voiceover.visuals.search.running") : t("voiceover.visuals.search.go") }}
            </button>
            <label class="check">
              {{ t("voiceover.visuals.search.budget") }}
              <select v-model.number="searchBudget" class="input budget" :disabled="!!view.visuals.search.job?.running">
                <option v-for="b in BUDGETS" :key="b" :value="b">{{ b ? t("voiceover.visuals.search.minutes", { n: b / 60 }) : t("voiceover.visuals.search.noLimit") }}</option>
              </select>
            </label>
            <label class="check"><input v-model="searchAuto" type="checkbox" :disabled="!!view.visuals.search.job?.running"> {{ t("voiceover.visuals.search.auto") }}</label>
            <span v-if="view.visuals.search.job?.running" class="hint">{{ view.visuals.search.job.activity ?? t("voiceover.queued") }}</span>
            <span v-else-if="view.visuals.search.job?.status === 'done' && view.visuals.search.job.added != null" class="hint">
              {{ t("voiceover.visuals.search.result", { added: view.visuals.search.job.added, rejected: view.visuals.search.job.rejected ?? 0 }) }}
              <template v-if="view.visuals.search.job.timed_out">{{ t("voiceover.visuals.search.timedOut") }}</template>
              <template v-if="view.visuals.search.job.unseen">{{ t("voiceover.visuals.search.unseen") }}</template>
            </span>
            <span v-else class="hint">{{ t("voiceover.visuals.search.hint") }}</span>
          </div>
          <p v-if="!view.visuals.contact" class="hint">
            {{ t("voiceover.visuals.search.noContact") }} <RouterLink to="/settings/services">{{ t("voiceover.visuals.search.openSettings") }}</RouterLink>
          </p>
          <p v-if="view.visuals.search.job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.visuals.search.job.error }) }}</p>
          <input ref="sequenceInput" type="file" accept="image/jpeg,image/png,image/webp" hidden @change="pickForSequence">
          <div v-if="view.sequences.length" class="by-sequence">
            <div v-for="s in view.sequences" :key="s.id" class="seq-image">
              <span class="seq-shots">
                <img v-for="v in imagesOf(s.id)" :key="v.id" :src="`${base}/visuals/${v.id}?v=${v.v}`" alt="">
                <span v-if="!imagesOf(s.id).length" class="no-image" />
              </span>
              <div class="seq-image-text">
                <span class="visual-name">{{ s.title || t("voiceover.untitled") }}</span>
                <span v-if="view.visuals.search.sequences[s.id]?.running" class="muted small">{{ t("voiceover.visuals.search.seq.running") }}</span>
                <span v-else-if="view.visuals.search.sequences[s.id]?.waiting" class="muted small">{{ t("voiceover.visuals.search.seq.waiting") }}</span>
                <span v-else-if="view.visuals.search.sequences[s.id]?.status && view.visuals.search.sequences[s.id].status !== 'found'" class="small warnText">
                  {{ t(`voiceover.visuals.search.seq.${view.visuals.search.sequences[s.id].status}`) }} {{ view.visuals.search.sequences[s.id].why }}
                </span>
                <span v-else-if="view.visuals.search.sequences[s.id]?.why" class="muted small">{{ view.visuals.search.sequences[s.id].why }}</span>
                <span v-else-if="!imagesOf(s.id).length" class="muted small">{{ t("voiceover.visuals.search.seq.empty") }}</span>
              </div>
              <input class="input" :value="hints[s.id] ?? view.visuals.search.sequences[s.id]?.hint ?? ''" maxlength="300" :placeholder="t('voiceover.visuals.search.seq.hint')"
                @input="hints[s.id] = ($event.target as HTMLInputElement).value" @keydown.enter="!view.visuals.search.job?.running && searchSequence(s.id)">
              <button class="btn sm" :disabled="busy || !!view.visuals.search.job?.running" @click="searchSequence(s.id)">
                {{ imagesOf(s.id).length ? t("voiceover.visuals.search.seq.other") : t("voiceover.visuals.search.seq.go") }}
              </button>
              <button class="btn sm" :disabled="busy || sending != null" @click="chooseForSequence(s.id)">{{ t("voiceover.visuals.search.seq.upload") }}</button>
            </div>
          </div>
          <div class="bar">
            <span class="muted">{{ t("voiceover.cards.title") }}</span>
            <button class="btn sm" :disabled="busy || !!view.cards.job?.running || !view.sequences.length" @click="proposeCards">
              {{ view.cards.job?.running ? t("voiceover.cards.proposing") : t("voiceover.cards.propose") }}
            </button>
            <span v-if="view.cards.job?.status === 'done' && view.cards.job.kept != null" class="hint">
              {{ t("voiceover.cards.result", { kept: view.cards.job.kept, dropped: view.cards.job.dropped ?? 0 }) }}
              <template v-if="view.cards.job.bare">{{ t("voiceover.cards.bare", { n: view.cards.job.bare }) }}</template>
            </span>
            <span v-else class="hint">{{ t("voiceover.cards.proposeHint") }}</span>
          </div>
          <p v-if="view.cards.job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.cards.job.error }) }}</p>
          <p v-if="view.visuals.job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.visuals.job.error }) }}</p>
          <div v-for="v in view.visuals.items" :key="v.id" class="visual">
            <img :src="`${base}/visuals/${v.id}?v=${v.v}`" alt="">
            <div class="visual-fields">
              <span class="visual-name">{{ v.name }}</span>
              <select class="input" :value="v.sequence ?? ''" :disabled="busy" @change="setVisual(v.id, { sequence: ($event.target as HTMLSelectElement).value || null })">
                <option value="">{{ t("voiceover.visuals.unplaced") }}</option>
                <option v-for="s in view.sequences" :key="s.id" :value="s.id">{{ s.title || t("voiceover.untitled") }}</option>
              </select>
              <input class="input" :value="v.caption" maxlength="300" :placeholder="t('voiceover.visuals.caption')" @change="setVisual(v.id, { caption: ($event.target as HTMLInputElement).value })">
              <input class="input" :value="v.credit" maxlength="200" :placeholder="t('voiceover.visuals.credit')" @change="setVisual(v.id, { credit: ($event.target as HTMLInputElement).value })">
              <select class="input frame" :value="v.frame" :disabled="busy" @change="setVisual(v.id, { frame: ($event.target as HTMLSelectElement).value })">
                <option v-for="k in ['auto', 'full', 'framed']" :key="k" :value="k">{{ t(`voiceover.visuals.frame.${k}`) }}</option>
              </select>
              <select class="input frame" :value="v.move" :disabled="busy" @change="setVisual(v.id, { move: ($event.target as HTMLSelectElement).value })">
                <option v-for="k in ['auto', 'push', 'pull', 'pan_left', 'pan_right']" :key="k" :value="k"
                  :disabled="k !== 'auto' && shownProfile != null && !shownProfile.moves.includes(k)">{{ t(`voiceover.visuals.move.${k}`) }}</option>
              </select>
              <label class="check" :title="t('voiceover.visuals.illustrationHint')">
                <input type="checkbox" :checked="v.illustration" :disabled="busy" @change="setVisual(v.id, { illustration: ($event.target as HTMLInputElement).checked })">
                <span>{{ t("voiceover.visuals.illustration") }}</span>
              </label>
              <p v-if="v.found" class="found">
                {{ t("voiceover.visuals.search.for", { sequence: seqTitle(v.found.sequence) }) }} {{ v.found.why }}
                <a v-if="v.found.page" :href="v.found.page" target="_blank" rel="noopener">{{ t("voiceover.visuals.search.page") }}</a>
                · <b :class="{ warnText: !v.found.license }">{{ v.found.license || t("voiceover.visuals.search.noLicense") }}</b>
              </p>
            </div>
            <div class="visual-side">
              <span v-if="v.found && (!v.checked || v.review)" class="tag warnTag">{{ t("voiceover.visuals.search.toCheck") }}</span>
              <button v-if="v.found && (!v.checked || v.review)" class="btn sm dark" :disabled="busy" @click="setVisual(v.id, { checked: true })">{{ t("voiceover.visuals.search.keep") }}</button>
              <span v-if="v.sequence" class="tag">{{ t(v.pinned ? "voiceover.visuals.pinned" : "voiceover.visuals.byAssistant") }}</span>
              <button class="btn sm" :disabled="busy" @click="removeVisual(v.id)">{{ t("common.remove") }}</button>
            </div>
          </div>
        </div>
        <div class="bar">
          <label class="check">
            <input type="checkbox" :checked="view.settings.music_on" :disabled="busy" @change="save({ music_on: ($event.target as HTMLInputElement).checked })">
            <span class="muted">{{ t("voiceover.music") }}</span>
          </label>
          <span>{{ !view.settings.music_on ? t("voiceover.musicOff") : view.settings.music ?? t("voiceover.musicPad") }}</span>
          <input ref="musicInput" type="file" accept="audio/*,.mp3,.wav,.m4a,.ogg,.flac" hidden @change="pickMusic">
          <button class="btn sm" :disabled="busy || !view.settings.music_on" @click="musicInput?.click()">{{ t("voiceover.musicChoose") }}</button>
          <button v-if="view.settings.music" class="btn sm" :disabled="busy" @click="removeMusic">{{ t("common.remove") }}</button>
        </div>
        <template v-if="view.settings.music_on">
          <div class="bar sub">
            <label class="inline">
              <span class="muted">{{ t("voiceover.musicLibrary") }}</span>
              <select class="input" :value="view.settings.music_lib ?? ''" :disabled="busy || !view.library_music.length"
                      @change="save({ music_lib: ($event.target as HTMLSelectElement).value })">
                <option value="" disabled>{{ view.library_music.length ? t("voiceover.musicLibraryPick") : t("voiceover.musicLibraryEmpty") }}</option>
                <option v-for="m in view.library_music" :key="m.rel" :value="m.rel">{{ m.name }}{{ m.duration ? ` · ${fmtDuration(m.duration)}` : "" }}</option>
              </select>
            </label>
            <button v-if="view.settings.music_lib" class="btn sm" @click="play('music', libraryUrl(view.settings.music_lib))">
              {{ playing === "music" ? `■ ${t("common.stop")}` : `▶ ${t("common.play")}` }}
            </button>
          </div>
          <div class="bar sub">
            <span class="muted">{{ t("voiceover.musicIdea") }}</span>
            <input v-model="wish" class="input free-q" maxlength="400" :placeholder="t('voiceover.musicIdeaPlaceholder')" @keyup.enter="suggest">
            <button v-if="view.music_suggest?.running" class="btn sm" @click="cancelSuggest">{{ t("common.stop") }}</button>
            <button v-else class="btn sm dark" @click="suggest">{{ t("voiceover.musicIdeaAsk") }}</button>
            <span v-if="view.music_suggest?.running" class="muted small">{{ view.music_suggest.activity ?? t("voiceover.queued") }}…</span>
          </div>
          <p v-if="view.music_suggest?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.music_suggest.error }) }}</p>
          <div v-if="view.music_suggest?.proposals && !view.music_suggest.running" class="free">
            <p class="muted small">{{ view.music_suggest.proposals.length ? t("voiceover.musicIdeaRule") : t("voiceover.musicIdeaNone") }}</p>
            <p v-if="view.music_suggest.queries.length" class="muted small">{{ t("voiceover.musicIdeaWords", { words: view.music_suggest.queries.join(", ") }) }}</p>
            <div v-for="p in view.music_suggest.proposals" :key="proposalKey(p)" class="idea">
              <div class="free-row">
                <button class="btn sm" @click="play(proposalKey(p), p.source === 'library' ? libraryUrl(p.rel!) : p.preview!)">{{ playing === proposalKey(p) ? "■" : "▶" }}</button>
                <span class="free-name">{{ p.title }}
                  <span class="muted">· {{ p.source === "library" ? t("voiceover.musicIdeaFromLibrary") : `${p.creator} · ${p.license}` }}{{ p.duration ? ` · ${fmtDuration(p.duration)}` : "" }}</span>
                </span>
                <button class="btn sm" :disabled="busy || free.taking != null" @click="takeProposal(p)">{{ free.taking === p.id ? t("voiceover.musicFreeTaking") : t("voiceover.musicFreeTake") }}</button>
              </div>
              <p class="muted small why">{{ p.why }}</p>
            </div>
          </div>
          <div class="bar sub">
            <span class="muted">{{ t("voiceover.musicFree") }}</span>
            <input v-model="free.q" class="input free-q" :placeholder="t('voiceover.musicFreePlaceholder')" @keyup.enter="searchFree">
            <button class="btn sm" :disabled="free.busy || !free.q.trim()" @click="searchFree">{{ free.busy ? t("voiceover.musicFreeSearching") : t("voiceover.musicFreeSearch") }}</button>
          </div>
          <div v-if="free.items" class="free">
            <p v-if="!free.items.length" class="muted small">
              {{ t("voiceover.musicFreeNone") }}
              <button class="btn sm" :disabled="view.music_suggest?.running" @click="askFromSearch">{{ t("voiceover.musicFreeAsk") }}</button>
            </p>
            <div v-for="x in free.items" :key="x.id" class="free-row">
              <button class="btn sm" @click="play(`free:${x.id}`, x.preview)">{{ playing === `free:${x.id}` ? "■" : "▶" }}</button>
              <span class="free-name">{{ x.title }} <span class="muted">· {{ x.creator }} · {{ x.license }}{{ x.duration ? ` · ${fmtDuration(x.duration)}` : "" }}</span></span>
              <button class="btn sm" :disabled="busy || free.taking != null" @click="takeFree(x)">{{ free.taking === x.id ? t("voiceover.musicFreeTaking") : t("voiceover.musicFreeTake") }}</button>
            </div>
          </div>
          <div class="bar sub">
            <span class="muted">{{ t("voiceover.musicLevel") }}</span>
            <input type="range" min="-12" max="9" step="1" class="level" :value="view.settings.music_gain" :disabled="busy"
                   @change="save({ music_gain: Number(($event.target as HTMLInputElement).value) })">
            <span>{{ gainLabel(view.settings.music_gain) }}</span>
            <span class="hint">{{ t("voiceover.musicLevelHint") }}</span>
          </div>
          <p v-if="view.settings.music_credit" class="muted small credit">{{ t("voiceover.musicCredit") }} {{ view.settings.music_credit }}</p>
        </template>
        <div class="bar">
          <button v-if="renderJob" class="btn lg" @click="cancel">{{ t("common.stop") }}</button>
          <button v-else class="btn lg red" :disabled="busy || !!waiting.length" @click="render">
            {{ view.render ? t("voiceover.renderAgain") : t("voiceover.render") }}
          </button>
          <span v-if="renderJob" class="muted small">{{ renderJob.activity ?? t("voiceover.queued") }} · {{ Math.round(renderJob.progress * 100) }} %</span>
          <span v-else-if="waiting.length" class="muted small">{{ t("voiceover.renderNeedsVoice", { n: waiting.length }, waiting.length) }}</span>
          <span v-else class="muted small">{{ t("voiceover.duration", { d: fmtDuration(view.seconds) }) }}</span>
        </div>
        <p v-if="view.render_job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.render_job.error }) }}</p>
        </template>
      </section>

      <section v-if="view.render" class="block">
        <div class="block-head">
          <span class="step-n">3</span>
          <span class="h2">{{ t("voiceover.result") }}</span>
          <span class="muted small">{{ when(view.render.at) }} · {{ fmtDuration(view.render.seconds) }}</span>
          <span class="spacer" />
          <a class="btn sm" :href="`${base}/video`" :download="`${store.project?.title ?? 'short'}.mp4`">{{ t("voiceover.download") }}</a>
        </div>
        <p v-if="view.render.stale" class="warn">{{ t("voiceover.renderStale") }}</p>
        <div class="result">
          <video :key="view.render.at" class="video" controls preload="metadata" :src="`${base}/video?v=${view.render.at}`" />
          <div class="notes">
            <p v-if="view.render.missing.length" class="warn">{{ t("voiceover.missing") }}</p>
            <ul v-if="view.render.missing.length"><li v-for="m in view.render.missing" :key="m">{{ m }}</li></ul>
            <p v-else class="ok">{{ t("voiceover.allSaid") }}</p>
            <p v-if="view.render.redone.length" class="muted">{{ t("voiceover.redone", { names: view.render.redone.join(", ") }) }}</p>
            <p v-if="view.render.shown.length" class="muted">{{ t("voiceover.shown", { changes: view.render.shown.join(" · ") }) }}</p>
            <p v-if="view.render.shown_error" class="warn">{{ t("voiceover.shownError", { error: view.render.shown_error }) }}</p>
            <p class="hint">{{ t("voiceover.listenRule") }}</p>
          </div>
        </div>
      </section>
      <!-- le short présenté : un second rendu à côté du short, qui ne le remplace pas ; expérimental, il ne
           s'affiche qu'en développement (pas sur les postes qui reçoivent la version construite) -->
      <section v-if="experimental" class="block">
        <div class="block-head">
          <span class="h2">{{ t("voiceover.presented.title") }}</span>
          <span v-if="view.presented.render" class="muted small">{{ when(view.presented.render.at) }} · {{ fmtDuration(view.presented.render.seconds) }}</span>
          <span class="spacer" />
          <a v-if="view.presented.render" class="btn sm" :href="`${base}/presented/video`" :download="`${store.project?.title ?? 'short'}-presente.mp4`">{{ t("voiceover.download") }}</a>
        </div>
        <p class="hint">{{ t("voiceover.presented.hint") }}</p>
        <div class="bar sub">
          <span class="muted">{{ t("voiceover.presented.rhythm") }}</span>
          <select :value="view.presented.settings.rhythm" :disabled="busy" @change="savePresented({ rhythm: ($event.target as HTMLSelectElement).value })">
            <option v-for="r in view.presented.rhythms" :key="r" :value="r">{{ t(`voiceover.presented.rhythms.${r}`) }}</option>
          </select>
          <label class="check">
            <input type="checkbox" :checked="view.presented.settings.sfx_on" :disabled="busy" @change="savePresented({ sfx_on: ($event.target as HTMLInputElement).checked })">
            {{ t("voiceover.presented.sfx") }}
          </label>
        </div>
        <div class="bar">
          <button v-if="presentedJob" class="btn lg" @click="cancelPresented">{{ t("common.stop") }}</button>
          <button v-else class="btn lg red" :disabled="busy || !!waiting.length" @click="renderPresented">
            {{ view.presented.render ? t("voiceover.presented.again") : t("voiceover.presented.make") }}
          </button>
          <span v-if="presentedJob" class="muted small">{{ presentedJob.activity ?? t("voiceover.queued") }} · {{ Math.round(presentedJob.progress * 100) }} %</span>
          <span v-else-if="waiting.length" class="muted small">{{ t("voiceover.renderNeedsVoice", { n: waiting.length }, waiting.length) }}</span>
        </div>
        <p v-if="view.presented.job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.presented.job.error }) }}</p>
        <template v-if="view.presented.render">
          <p v-if="view.presented.render.stale" class="warn">{{ t("voiceover.renderStale") }}</p>
          <div class="result">
            <video :key="view.presented.render.at" class="video" controls preload="metadata" :src="`${base}/presented/video?v=${view.presented.render.at}`" />
            <div class="notes">
              <p class="muted">{{ t("voiceover.presented.summary", { plans: view.presented.render.montage.plans ?? 0, zooms: view.presented.render.montage.zooms ?? 0, sounds: view.presented.render.montage.bruitages ?? 0 }) }}</p>
              <p v-if="view.presented.render.montage.approche" class="muted">{{ t("voiceover.presented.approach") }} {{ view.presented.render.montage.approche }}</p>
              <p v-if="view.presented.render.montage.direction === 'rules'" class="warn">
                {{ t("voiceover.presented.rules") }}<template v-if="view.presented.render.montage.erreur_direction"> ({{ view.presented.render.montage.erreur_direction }})</template>
              </p>
              <details v-if="view.presented.render.montage.choix?.length">
                <summary>{{ t("voiceover.presented.choices", { n: view.presented.render.montage.choix.length }) }}</summary>
                <ul class="small">
                  <li v-for="c in view.presented.render.montage.choix" :key="`${c.kind}-${c.at}`">
                    <b>{{ c.at.toFixed(1) }} s</b> ·
                    <template v-if="c.kind === 'zoom'">{{ t("voiceover.presented.zoomOn", { word: c.word }) }}</template>
                    <template v-else-if="c.transition && c.transition !== 'cut'">{{ t("voiceover.presented.transition", { fx: c.transition }) }}</template>
                    <template v-else>{{ t("voiceover.presented.plainCut") }}</template>
                    <template v-if="c.sound !== 'none'"> · {{ t(`voiceover.presented.sounds.${c.sound}`) }}</template>
                    <span v-if="c.why" class="muted"> — {{ c.why }}</span>
                  </li>
                </ul>
              </details>
              <p v-if="view.presented.render.missing.length" class="warn">{{ t("voiceover.missing") }}</p>
              <ul v-if="view.presented.render.missing.length"><li v-for="m in view.presented.render.missing" :key="m">{{ m }}</li></ul>
              <p v-if="view.presented.render.shown_error" class="warn">{{ t("voiceover.shownError", { error: view.presented.render.shown_error }) }}</p>
              <p class="hint">{{ t("voiceover.presented.later") }}</p>
            </div>
          </div>
        </template>
      </section>
      <!-- l'envoi direct vers YouTube : pas dans un studio relié à un serveur RadioManager, qui est alors le seul à publier -->
      <section v-if="view.render && !view.deposit.server" class="block">
        <div class="block-head">
          <span class="step-n">4</span>
          <span class="h2">{{ t("voiceover.publish.title") }}</span>
        </div>
        <p v-if="!view.publish.connected" class="notice">
          {{ t("voiceover.publish.notConnected") }} <RouterLink to="/settings/publish">{{ t("voiceover.publish.openSettings") }}</RouterLink>
        </p>
        <p v-if="view.publish.sent" class="ok">
          {{ t(view.publish.sent.current ? "voiceover.publish.online" : "voiceover.publish.onlineOlder", { when: when(view.publish.sent.at) }) }}
          <a :href="`https://www.youtube.com/shorts/${view.publish.sent.video_id}`" target="_blank" rel="noopener">{{ t("voiceover.publish.see") }}</a> ·
          <a :href="`https://studio.youtube.com/video/${view.publish.sent.video_id}/edit`" target="_blank" rel="noopener">YouTube Studio</a>
        </p>
        <label class="fld">
          <span>{{ t("voiceover.publish.videoTitle") }} · {{ pub.title.length }}/100</span>
          <input id="vo-pub-title" v-model="pub.title" class="input" maxlength="100" @change="savePublish({ title: pub.title })">
        </label>
        <label class="fld">
          <span>{{ t("voiceover.publish.desc") }}</span>
          <textarea id="vo-pub-desc" v-model="pub.desc" class="textarea" rows="5" maxlength="5000" @change="savePublish({ desc: pub.desc })" />
        </label>
        <label class="fld">
          <span>{{ t("voiceover.publish.tags") }}</span>
          <input id="vo-pub-tags" v-model="pub.tags" class="input" :placeholder="t('voiceover.publish.tagsPlaceholder')" @change="savePublish({ tags: pub.tags })">
        </label>
        <div class="bar">
          <label class="inline">
            <span class="muted">{{ t("voiceover.publish.visibility") }}</span>
            <select class="input" :value="view.publish.vis" @change="savePublish({ vis: ($event.target as HTMLSelectElement).value })">
              <option v-for="k in ['private', 'unlisted', 'public', 'scheduled']" :key="k" :value="k">{{ t(`voiceover.publish.vis.${k}`) }}</option>
            </select>
          </label>
          <input v-if="view.publish.vis === 'scheduled'" type="datetime-local" class="input when" :value="view.publish.sched"
                 @change="savePublish({ sched: ($event.target as HTMLInputElement).value })">
        </div>
        <p v-if="view.visuals.to_review" class="warn">{{ t("voiceover.publish.toReview", { n: view.visuals.to_review }) }}</p>
        <div class="bar">
          <button v-if="view.publish.upload?.running" class="btn lg" @click="cancelPublish">{{ t("common.stop") }}</button>
          <button v-else class="btn lg dark" :disabled="busy || !view.publish.connected || view.render.stale || !!view.publish.sent?.current" @click="publish">
            {{ t("voiceover.publish.send") }}
          </button>
          <span v-if="view.publish.upload?.running" class="muted small">{{ t("voiceover.publish.sending", { pct: Math.round(view.publish.upload.progress * 100) }) }}</span>
          <span v-else-if="view.render.stale" class="muted small">{{ t("voiceover.publish.stale") }}</span>
          <span v-else-if="view.publish.sent?.current" class="muted small">{{ t("voiceover.publish.already") }}</span>
          <span v-else class="muted small">{{ t("voiceover.publish.rule") }}</span>
        </div>
        <p v-if="unchecked" class="warn">{{ t("voiceover.publish.unchecked", { n: unchecked }, unchecked) }}</p>
        <p v-if="view.publish.upload?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.publish.upload.error }) }}</p>
        <p v-if="view.publish.upload?.warning" class="warn">{{ view.publish.upload.warning }}</p>
      </section>

      <section v-if="view.render" class="block">
        <div class="block-head">
          <span class="h2">{{ t("voiceover.edit.title") }}</span>
        </div>
        <p class="hint">{{ t("voiceover.edit.hint") }}</p>
        <div class="bar">
          <button v-if="!view.edit.opened || view.edit.stale" class="btn lg dark" :disabled="busy || view.render.stale" @click="openEditor(true)">
            {{ view.edit.opened ? t("voiceover.edit.refresh") : t("voiceover.edit.open") }}
          </button>
          <RouterLink v-if="view.edit.opened" class="btn md" :to="`/p/${pid}/montage`">{{ t("voiceover.edit.go") }}</RouterLink>
          <RouterLink v-if="view.edit.opened" class="btn md" :to="`/p/${pid}/rendu`">{{ t("voiceover.edit.render") }}</RouterLink>
          <span v-if="view.render.stale" class="muted small">{{ t("voiceover.publish.stale") }}</span>
          <span v-else-if="view.edit.stale" class="muted small">{{ t("voiceover.edit.stale") }}</span>
        </div>
      </section>

      <section v-if="view.render" class="block">
        <div class="block-head">
          <span class="h2">{{ t("voiceover.export.title") }}</span>
        </div>
        <p class="hint">{{ t("voiceover.export.hint") }}</p>
        <div class="bar">
          <button class="btn lg dark" :disabled="busy || !!view.export.job?.running || view.render.stale" @click="prepareExport">
            {{ view.export.done ? t("voiceover.export.again") : t("voiceover.export.go") }}
          </button>
          <button v-if="view.export.done" class="btn md" :disabled="busy" @click="revealExport">{{ t("voiceover.export.reveal") }}</button>
          <span v-if="view.export.job?.running" class="muted small">
            {{ view.export.job.activity ?? t("voiceover.queued") }} · {{ Math.round(view.export.job.progress * 100) }} %
          </span>
          <span v-else-if="view.render.stale" class="muted small">{{ t("voiceover.publish.stale") }}</span>
          <span v-else-if="view.export.done?.stale" class="muted small">{{ t("voiceover.export.stale") }}</span>
        </div>
        <p v-if="unchecked" class="warn">{{ t("voiceover.publish.unchecked", { n: unchecked }, unchecked) }}</p>
        <p v-if="view.export.job?.status === 'error'" class="warn">{{ t("voiceover.failed", { error: view.export.job.error }) }}</p>
        <template v-if="view.export.done">
          <p class="muted small">{{ view.export.done.files.join(" · ") }}<br>{{ view.export.done.folder }}</p>
          <div v-for="(x, name) in view.export.done.texts" :key="name" class="platform">
            <b>{{ t(`voiceover.export.platform.${name}`) }}</b>
            <textarea class="textarea" readonly :rows="Math.min(8, 2 + Math.ceil(platformText(x).length / 70))" :value="platformText(x)" @focus="($event.target as HTMLTextAreaElement).select()" />
          </div>
          <ShortDeposit :deposit="view.deposit" :seconds="view.render.seconds" :ready="!busy && !view.render.stale && !view.export.done.stale && !view.export.job?.running"
            :to-review="view.visuals.to_review" @go="depositShort" @refresh="refreshDeposit" />
        </template>
      </section>
    </template>
  </div>
</template>

<style scoped>
.page { flex: 1; overflow: auto; padding: 32px 40px 56px; display: flex; flex-direction: column; gap: 20px; }
.page > * { max-width: 900px; width: 100%; }
.titles { display: flex; flex-direction: column; gap: 4px; }
.intro { margin: 6px 0 0; font-size: 14px; line-height: 1.5; }
.notice { margin: 0; padding: 10px 14px; border: 1px dashed var(--dash); border-radius: 4px; font-size: 13.5px; }
.block { display: flex; flex-direction: column; gap: 10px; padding: 16px 18px; border: 1px solid var(--line); border-radius: 6px; }
.block-head { display: flex; align-items: center; gap: 10px; }
.step-n { width: 22px; height: 22px; border-radius: 999px; background: var(--ink); color: #fff; font-size: 12px; font-weight: 600; display: inline-flex; align-items: center; justify-content: center; }
.h2 { font-size: 16px; font-weight: 600; }
.spacer { flex: 1; }
.small { font-size: 12.5px; }
.empty { margin: 0; font-size: 13.5px; }
.bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 13.5px; }
.inline { display: inline-flex; align-items: center; gap: 8px; }
.inline .input { width: 220px; }
.input.when { width: 220px; }
.block > .fld { flex: none; }
.seq { display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; border: 1px solid var(--line-soft); border-radius: 4px; }
.seq.stale { border-style: dashed; border-color: var(--dash); }
.seq-head { display: flex; align-items: center; gap: 8px; }
.seq-title { font-size: 14px; font-weight: 600; }
.seq-text { margin: 0; font-size: 13.5px; line-height: 1.5; white-space: pre-line; color: var(--muted); }
.tag { font-size: 11.5px; padding: 1px 7px; border: 1px solid var(--dash); border-radius: 999px; color: var(--muted); }
.tag.ready { border-color: var(--line-strong); color: var(--ink); }
.tag.stale { color: var(--red-dark); border-color: var(--red-dark); }
.warn { margin: 0; font-size: 12.5px; color: var(--red-dark); }
.ok { margin: 0; font-size: 13px; }
.hint { font-size: 12.5px; color: var(--faint); }
.fields { display: flex; gap: 12px; flex-wrap: wrap; }
.fld { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; color: var(--muted); flex: 1; min-width: 200px; }
.fld.wide { flex: 2; }
.short-design { min-width: 0; margin: 4px 0 0; padding: 0; border: 0; font-size: 13.5px; }
.short-design legend { padding: 0; font-weight: 600; }
.short-design .hint { margin: 4px 0 8px; color: var(--muted); }
.design-options { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 250px), 1fr)); gap: 8px; }
.design-option { display: flex; gap: 9px; align-items: flex-start; padding: 9px 10px; border: 1px solid var(--line); border-radius: 6px; cursor: pointer; }
.design-option:hover, .design-option.chosen { border-color: var(--ink); }
.design-option.chosen { background: var(--bg-soft); }
.design-option:has(input:focus-visible) { outline: 2px solid var(--ink); outline-offset: 2px; }
.design-option input:focus { outline: none; }
.design-option input { margin: 3px 0 0; accent-color: var(--ink); }
.short-design:disabled .design-option { cursor: default; }
.design-copy { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; min-width: 0; }
.design-colors { display: inline-flex; gap: 3px; }
.design-colors > span { width: 12px; height: 12px; border-radius: 50%; box-shadow: 0 0 0 1px #0002 inset; }
.design-description { flex-basis: 100%; color: var(--muted); font-size: 12.5px; }
.design-preview summary { width: fit-content; cursor: pointer; font-size: 13.5px; }
.design-preview-grid { display: flex; flex-wrap: wrap; gap: 8px 14px; padding: 8px 0 4px; }
.design-preview-grid figure { margin: 0; }
.design-preview-grid figcaption { margin-bottom: 4px; font-size: 12.5px; font-weight: 600; }
.design-preview-frame { width: 194.4px; height: 345.6px; overflow: hidden; border-radius: 6px; background: #1c1b1b; }
.design-preview-frame iframe { width: 1080px; height: 1920px; border: 0; transform: scale(.18); transform-origin: top left; pointer-events: none; }
@media (max-width: 520px) {
  .design-preview-frame { width: 118.8px; height: 211.2px; }
  .design-preview-frame iframe { transform: scale(.11); }
}
.check { display: flex; align-items: center; gap: 8px; font-size: 13.5px; }
.to-check { font-size: 13px; line-height: 1.5; border-left: 2px solid var(--red); padding-left: 10px; }
.to-check { display: flex; flex-direction: column; gap: 6px; }
.to-check.clear { border-left-color: var(--line); }
.to-check .check { align-items: flex-start; font-size: 13px; }
.to-check .check input { margin-top: 3px; flex: none; }
.to-check .check.done span { color: var(--faint); text-decoration: line-through; }
.to-check i { color: var(--faint); font-size: 12px; }
.tag.bare { background: var(--red-bg); color: var(--red-dark); border-color: var(--red-dark); }
.pace { max-width: 320px; }
.platform { display: flex; flex-direction: column; gap: 4px; }
.platform b { font-size: 13px; }
.platform .textarea { font-size: 13px; line-height: 1.45; }
.card-line { margin: 0; font-size: 13px; color: var(--muted); display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
.card-line b { color: var(--ink); }
.card-line i { color: var(--faint); font-size: 12px; }
.card-fields { display: grid; grid-template-columns: 160px 1fr 1fr; gap: 6px; }
.visuals { display: flex; flex-direction: column; gap: 8px; }
.budget { width: auto; padding: 2px 6px; font-size: 13px; }
.by-sequence { display: flex; flex-direction: column; gap: 6px; }
.seq-image { display: grid; grid-template-columns: auto minmax(0, 1.4fr) minmax(0, 1fr) auto auto; gap: 10px; align-items: center; padding: 6px 8px; border: 1px solid var(--line); border-radius: 4px; }
.seq-shots { display: flex; gap: 3px; }
.seq-image img, .seq-image .no-image { width: 36px; height: 48px; object-fit: cover; border-radius: 3px; background: var(--line-soft); }
.seq-image-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; line-height: 1.35; }
.found { margin: 0; font-size: 12px; color: var(--muted); line-height: 1.4; }
.warnText { color: #b45309; }
.warnTag { background: #fef3c7; color: #92400e; }
.check { display: inline-flex; gap: 5px; align-items: center; font-size: 13px; }
.visual { display: flex; gap: 12px; align-items: flex-start; padding: 8px; border: 1px solid var(--line); border-radius: 4px; }
.visual img { width: 72px; height: 96px; object-fit: cover; border-radius: 3px; flex: none; background: var(--line-soft); }
.visual-fields { flex: 1; min-width: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.visual-name { grid-column: 1 / -1; font-size: 12.5px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.visual-fields select { grid-column: 1 / -1; }
.visual-fields select.frame { grid-column: auto; }
.visual-side { display: flex; flex-direction: column; gap: 6px; align-items: flex-end; flex: none; }
.reword { display: flex; flex-direction: column; gap: 8px; }
.reword .textarea { font-size: 13.5px; min-height: 48px; }
.support { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; line-height: 1.45; border-left: 2px solid var(--line); padding-left: 10px; }
.support b { font-weight: 600; color: var(--muted); }
.support .quote { margin: 0; color: var(--muted); }
.support .quote i { color: var(--faint); }
.tag.over { background: var(--red-bg); color: var(--red-dark); }
.seq-intent { margin: 0; font-size: 12.5px; color: var(--muted); }
.bar.sub { padding-left: 18px; }
.free-q { width: 260px; }
.level { width: 180px; }
.free { display: flex; flex-direction: column; gap: 6px; padding-left: 18px; }
.free-row { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.free-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.credit { padding-left: 18px; }
.idea { display: flex; flex-direction: column; gap: 2px; }
.why { margin: 0 0 0 38px; }
.backdrops { display: flex; flex-direction: column; gap: 8px; }
.motion-library { border-top: 1px solid var(--line-soft); padding-top: 16px; display: flex; flex-direction: column; gap: 10px; }
.motion-library summary { cursor: pointer; font-weight: 600; padding: 8px 0; }
.motion-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 12px; margin: 12px 0; }
.motion-tile { padding: 10px; border: 1px solid var(--line-soft); border-radius: 10px; display: flex; flex-direction: column; gap: 8px; }
.motion-tile p { margin: 0; flex: 1; }
.motion-thumb { width: 151.2px; height: 268.8px; overflow: hidden; border-radius: 6px; background: #0A1628; align-self: center; }
.motion-thumb iframe { width: 1080px; height: 1920px; border: 0; transform: scale(.14); transform-origin: top left; pointer-events: none; }
.motion-sequences { display: flex; flex-direction: column; gap: 10px; }
.motion-sequence { display: grid; grid-template-columns: minmax(120px, 1fr) minmax(160px, 1fr); gap: 6px 12px; align-items: center; }
.motion-sequence > .hint { grid-column: 1 / -1; }
.motion-profile { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.motion-controls { grid-column: 1 / -1; }
.motion-controls-grid { display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;padding:10px 0; }
.motion-controls-grid > label { display:flex;flex-direction:column;gap:5px; }
.motion-controls-grid > .check { flex-direction:row;align-items:center; }
.motion-dialog { padding: 16px; border: 1px solid var(--line-soft); border-radius: 12px; max-height: calc(100vh - 32px); overflow: auto; }
.motion-dialog::backdrop { background: #0009; }
.motion-large { width: 345.6px; height: 614.4px; margin-top: 12px; overflow: hidden; background: #0A1628; }
.motion-large iframe { width: 1080px; height: 1920px; border: 0; transform: scale(.32); transform-origin: top left; }
@media (max-width: 420px) { .motion-large { width: 280.8px; height: 499.2px; } .motion-large iframe { transform: scale(.26); } }
.swatch { width: 20px; height: 20px; border-radius: 999px; border: 2px solid transparent; padding: 0; cursor: pointer; }
.modes { display: inline-flex; border: 1px solid var(--line); border-radius: 6px; overflow: hidden; }
.modes button { border: 0; background: none; padding: 4px 12px; font-size: 13px; cursor: pointer; color: inherit; }
.modes button + button { border-left: 1px solid var(--line); }
.modes button.on { background: var(--ink); color: #fff; }
.swatch.on { border-color: var(--ink); box-shadow: 0 0 0 2px #fff inset; }
.backdrop { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 3px; border: 2px solid transparent; border-radius: 6px; background: none; cursor: pointer; font-size: 12px; color: inherit; }
.backdrop.on { border-color: var(--ink); }
.backdrop img { width: 63px; height: 112px; object-fit: cover; border-radius: 3px; background: var(--line-soft); }
.bg-thumb { width: 27px; height: 48px; object-fit: cover; border-radius: 3px; border: 1px solid var(--line); }
.result { display: flex; gap: 18px; align-items: flex-start; }
.video { width: 225px; aspect-ratio: 9 / 16; background: #000; border-radius: 4px; flex: none; }
.notes { display: flex; flex-direction: column; gap: 8px; font-size: 13px; line-height: 1.5; }
.notes p, .notes ul { margin: 0; }
.notes ul { padding-left: 18px; color: var(--red-dark); }
a.btn { text-decoration: none; display: inline-flex; align-items: center; }
</style>
