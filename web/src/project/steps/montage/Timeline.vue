<script setup lang="ts">
/**
 * La timeline du montage, façon DaVinci Resolve : Alt + molette zoome sur la tête de lecture, Ctrl + molette la
 * déplace (elle reste au milieu de l'écran, comme dans Filmora ; la molette seule fait défiler la page),
 * Maj + Z ajuste à la fenêtre. On glisse les éléments, on tire leurs bords pour les rogner (avec aimantation),
 * la lame coupe ; glisser sur une zone vide sélectionne une plage.
 * Seule la partie visible est dessinée : vignettes et forme d'onde suivent le zoom.
 * Un média glissé depuis l'inspecteur s'insère dans l'A-roll s'il est lâché sur sa piste, sinon il se pose au-dessus.
 * Les beats du storyboard pas encore faits, en pointillés sur leur piste à eux (au-dessus du motion : un beat peut
 * couvrir un plan déjà fait, pour le refaire), se glissent et se tirent aussi :
 * leurs bords s'aimantent aux mots (le début un peu avant un mot, la fin un peu après).
 * La courbe de volume d'un son se dessine dessus (0 dB ajouté vers le haut, ENV_RANGE) : Alt + clic sur le son y
 * ajoute un point, qu'on glisse ; Alt + clic sur un point le retire. Ses fondus sont les coins assombris.
 * Maj + clic (ou Cmd / Ctrl + clic) ajoute un élément à la sélection ou l'en retire ; glisser l'un des éléments
 * sélectionnés les déplace tous. Glisser un clip de l'A-roll le change de place : un trait montre où il arrive.
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useAltWheel } from "../../../lib/composables";
import { fxName } from "../../../lib/transitions";
import { MEDIA_DRAG, pauseOf, setMotionDur, trimAroll } from "./ops";
import {
  audioShiftRange, curveAt, ENV_RANGE, isShaped, type Sound, soundLevel, soundStarts, type Bus, type MixState,
  clipStarts, clone, fxMax, type ArollClip, type AvailableMedia, fxSpan, prevJoined, spanOf, type Broll, type FxEnd, type ItemRef, type Motion, type MontageView, type Selection, type Timeline, type TrackPrefs, BROLL_LANES,
  type Track, type ZoomStyle,
} from "./types";

const props = defineProps<{
  /** le nom et le verrou des pistes */
  tracks?: TrackPrefs;
  tl: Timeline; total: number; t: number; tool: "select" | "blade";
  sourceDuration: number; analysis: MontageView["analysis"]; peaks: number[] | null;
  media: MontageView["media"]; motions: MontageView["motions"]; playing: boolean;
  /** les beats du storyboard pas encore faits, en pointillés sur leur piste, à la couleur de leur type */
  ghosts?: { id: string; at: number; dur: number; label: string; on: boolean; color: string }[];
  /** le beat sélectionné */
  beatSel?: string | null;
  /** les mots de la timeline [début, fin], et l'avance / la traîne d'un beat sur ses mots */
  words?: [number, number][]; lead?: number; tail?: number;
  /** muet et solo des tranches, et la forme d'onde de chaque son (par `src` : une crête de 0 à 100 par 1/peaks_rate s) */
  mix?: MixState; soundPeaks?: Record<string, number[]>;
}>();
const emit = defineEmits<{
  /** le nom ou le verrou d'une piste a changé */
  tracks: [TrackPrefs];
  seek: [number]; edit: [(t: Timeline) => void]; commit: []; hold: [boolean]; blade: [Track, string, number];
  /** un beat cliqué ; déplacé ou tiré (début, durée), puis lâché */
  ghost: [string]; beat: [string, number, number]; beatCommit: [];
  /** un média lâché à l'instant t : dans l'A-roll (aroll), ou au-dessus */
  drop: [AvailableMedia, number, boolean];
  /** muet ou solo d'une tranche, basculé */
  mix: [Bus, "mute" | "solo"];
  /** un clip de l'A-roll glissé à un autre rang */
  reorder: [string, number];
}>();
const sel = defineModel<Selection | null>("selection", { required: true });
/** tous les éléments sélectionnés (un seul : c'est aussi `selection`) */
const picked = defineModel<ItemRef[]>("picked", { default: () => [] });
const inPicked = (track: Track, id: string) => picked.value.some((p) => p.track === track && p.id === id);
const { t: tr } = useI18n();

const LABEL_W = 92;
const ROWS = [
  { key: "chapters", h: 22 },
  { key: "texts", h: 24 },
  { key: "beats", h: 26 },
  { key: "motion", h: 30 },
  { key: "zooms", h: 22 },
  { key: "broll", h: 34 },
  { key: "aroll", h: 52 },
  { key: "voice", h: 38 },
  { key: "music", h: 34 },
  { key: "sfx", h: 24 },
] as const;
type RowKey = (typeof ROWS)[number]["key"];
const rowH = Object.fromEntries(ROWS.map((r) => [r.key, r.h])) as Record<RowKey, number>;
// --- nom et verrou des pistes : une piste verrouillée garde ses éléments à l'abri (ni sélection, ni glisser, ni
// suppression) ; ils restent lus par l'aperçu et le rendu
const LOCKABLE: RowKey[] = ["texts", "motion", "zooms", "broll", "aroll", "music", "sfx"];
const locked = (key: RowKey) => !!props.tracks?.[key]?.locked;
const lockClasses = computed(() => LOCKABLE.filter(locked).map((k) => `lock-${k}`));
/** la piste d'un élément */
function rowOf(track: Track, id: string): RowKey | null {
  if (track === "audio") return props.tl.audio.find((s) => s.id === id)?.role === "music" ? "music" : "sfx";
  return track === "markers" ? null : track;
}
const isLocked = (track: Track, id: string) => { const r = rowOf(track, id); return !!r && locked(r); };
function setTrack(key: RowKey, patch: { name?: string; locked?: boolean }) {
  const entry = { ...props.tracks?.[key], ...patch };
  if (!entry.name) delete entry.name;
  if (!entry.locked) delete entry.locked;
  const next: TrackPrefs = { ...props.tracks };
  if (Object.keys(entry).length) next[key] = entry; else delete next[key];
  emit("tracks", next);
}
// une piste qu'on verrouille perd sa sélection ; « tout sélectionner » ne prend pas ses éléments
watch([picked, () => props.tracks], () => {
  if (picked.value.some((p) => isLocked(p.track, p.id))) picked.value = picked.value.filter((p) => !isLocked(p.track, p.id));
  const it = sel.value && "item" in sel.value ? sel.value.item : null;
  if (it && isLocked(it.track, it.id)) sel.value = null;
}, { deep: true });
// le nom d'une piste, modifié sur place (double-clic)
const renaming = ref<RowKey | null>(null);
function rename(key: RowKey, e: Event) {
  const name = (e.target as HTMLInputElement).value.trim();
  renaming.value = null;
  if (name !== (props.tracks?.[key]?.name ?? "")) setTrack(key, { name: name === tr(`editing.lanes.${key}`) ? "" : name });
}

const RULER = 22;
// --- les pistes de B-roll : la piste grandit vers le haut, la piste 0 en bas (au contact de l'A-roll). Il y en a
// autant que les plans en occupent, ou que le client en a ajouté (`tracks.broll.lanes`)
const BROLL_SUB = 30;
const laneOf = (b: Broll) => Math.min(BROLL_LANES - 1, b.lane ?? 0);
const brollLanes = computed(() => Math.min(BROLL_LANES, Math.max(1, props.tracks?.broll?.lanes ?? 1, ...props.tl.broll.map((b) => laneOf(b) + 1))));
const brollTop = (b: Broll) => tops.value.broll + 2 + (brollLanes.value - 1 - laneOf(b)) * BROLL_SUB;
/** Une piste de plus (vide), ou la plus haute retirée si elle est vide. */
const brollUsed = computed(() => Math.max(1, ...props.tl.broll.map((b) => laneOf(b) + 1)));
function setBrollLanes(n: number) {
  const lanes = Math.max(brollUsed.value, Math.min(BROLL_LANES, n));
  const entry = { ...props.tracks?.broll, lanes };
  if (lanes <= 1) delete (entry as { lanes?: number }).lanes;
  const next: TrackPrefs = { ...props.tracks };
  if (Object.keys(entry).length) next.broll = entry; else delete next.broll;
  emit("tracks", next);
}
const tops = computed(() => {
  let y = RULER;
  return Object.fromEntries(ROWS.map((r) => { const o = y; y += rowHeight(r.key) + 2; return [r.key, o]; })) as Record<RowKey, number>;
});
// les sons qui se chevauchent passent sur des sous-pistes : la piste des sons (la dernière) grandit d'autant
const SFX_SUB = 20;
const sfxLanes = computed(() => {
  const lane = new Map<string, number>();
  const ends: number[] = [];
  for (const s of props.tl.audio.filter((s) => s.role === "sfx").sort((a, b) => a.at - b.at)) {
    let k = ends.findIndex((e) => e <= s.at);
    if (k < 0) k = ends.push(0) - 1;
    ends[k] = s.at + s.out - s.in;
    lane.set(s.id, k);
  }
  return { lane, count: Math.max(1, ends.length) };
});
const sfxH = computed(() => sfxLanes.value.count * SFX_SUB + 4);
const rowHeight = (key: RowKey) => (key === "sfx" ? sfxH.value : key === "broll" ? brollLanes.value * BROLL_SUB + 4 : rowH[key]);
const height = computed(() => RULER + ROWS.reduce((n, r) => n + rowHeight(r.key) + 2, 0));

// --- zoom et défilement
const scroller = ref<HTMLElement>();
const viewW = ref(800);
const scrollX = ref(0);
const pps = ref(4);
const minPps = computed(() => Math.max(0.02, (viewW.value - 40) / Math.max(props.total, 1)));
const MAX_PPS = 600;
const width = computed(() => Math.max(props.total * pps.value + 80, viewW.value));
const x = (sec: number) => sec * pps.value;
const v0 = computed(() => scrollX.value / pps.value - 2);
const v1 = computed(() => (scrollX.value + viewW.value) / pps.value + 2);
const visible = (a: number, b: number) => b >= v0.value && a <= v1.value;

function setZoom(next: number, anchor: number, anchorPx: number) {
  pps.value = Math.min(MAX_PPS, Math.max(minPps.value, next));
  nextTick(() => {
    if (scroller.value) scroller.value.scrollLeft = Math.max(0, anchor * pps.value - anchorPx);
  });
}
// comme dans Filmora : on zoome sur la tête de lecture, qui reste au milieu de l'écran (près d'un bout de la
// timeline, elle s'en écarte le temps qu'il faut)
function zoomBy(factor: number, anchor = props.t) {
  setZoom(pps.value * factor, anchor, viewW.value / 2);
}
function fit() {
  setZoom(minPps.value, 0, 0);
}
defineExpose({ zoomBy, fit });

const altWheel = useAltWheel();
function onWheel(e: WheelEvent) {
  // la molette seule fait défiler la page (pour atteindre les pistes du bas)
  if (e.altKey) {
    altWheel();
    e.preventDefault();
    zoomBy(Math.pow(1.0015, -e.deltaY));
  } else if ((e.ctrlKey || e.metaKey) && Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
    // on se déplace avec la tête de lecture, qui reste au milieu de l'écran
    e.preventDefault();
    const t = Math.max(0, Math.min(props.t + e.deltaY / pps.value, props.total));
    emit("seek", t);
    scroller.value!.scrollLeft = Math.max(0, x(t) - viewW.value / 2);
  }
}

const ro = new ResizeObserver(([entry]) => { viewW.value = entry.contentRect.width; });
onMounted(() => {
  ro.observe(scroller.value!);
  viewW.value = scroller.value!.clientWidth;
  fit();
});
onUnmounted(() => ro.disconnect());
watch(() => props.total, (n, old) => { if (!old && n) nextTick(fit); else if (pps.value < minPps.value) pps.value = minPps.value; });

// la tête reste visible : en lecture on tourne la page quand elle sort de l'écran ; un saut (flèches, coupe
// suivante, ±5 s…) hors de l'écran la ramène au centre
watch(() => props.t, (t) => {
  const el = scroller.value;
  if (!el || scrub) return;
  const px = x(t);
  if (px <= scrollX.value + viewW.value - 30 && px >= scrollX.value) return;
  el.scrollLeft = Math.max(0, props.playing ? px - 60 : px - viewW.value / 2);
});

// --- règle
const STEPS = [0.04, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200];
const ticks = computed(() => {
  const step = STEPS.find((s) => s * pps.value >= 70) ?? 1200;
  const minor = STEPS.slice().reverse().find((s) => s < step && s * pps.value >= 10) ?? step;
  const out: { t: number; major: boolean }[] = [];
  const first = Math.max(0, Math.floor(v0.value / minor) * minor);
  for (let t = first; t <= Math.min(v1.value, props.total + minor); t += minor) {
    const r = Math.round(t * 1000) / 1000;
    out.push({ t: r, major: Math.abs(r / step - Math.round(r / step)) < 1e-6 });
  }
  return { out, step };
});
function label(t: number, step: number) {
  const m = Math.floor(t / 60), s = t - m * 60;
  return step < 1 ? `${m}:${s.toFixed(step < 0.1 ? 2 : 1).padStart(step < 0.1 ? 5 : 4, "0")}` : `${m}:${String(Math.round(s)).padStart(2, "0")}`;
}

// --- éléments affichés
const starts = computed(() => clipStarts(props.tl));
const isSel = (track: Track, id: string) => (!!sel.value && "item" in sel.value && sel.value.item.track === track
  && sel.value.item.id === id && !sel.value.item.fx) || (picked.value.length > 1 && inPicked(track, id));
const range = computed(() => (sel.value && "range" in sel.value ? sel.value.range : null));

const arollV = computed(() => props.tl.aroll.map((c, i) => ({ c, a: starts.value[i], b: starts.value[i] + c.out - c.in }))
  .filter((v) => visible(v.a, v.b)));
const itemsV = <T extends { id: string; at: number }>(list: T[], end: (x: T) => number) =>
  list.map((it) => ({ it, a: it.at, b: it.at + end(it) })).filter((v) => visible(v.a, v.b));
const zoomsV = computed(() => itemsV(props.tl.zooms, (z) => z.dur));
const ZOOM_GLYPH: Record<ZoomStyle, string> = { smooth: "", cut: "▮ ", slow: "◢ " };
const brollV = computed(() => itemsV(props.tl.broll, (b) => b.out - b.in));
const motionV = computed(() => itemsV(props.tl.motion, (m) => m.dur));
const textsV = computed(() => itemsV(props.tl.texts, (x) => x.dur));
const ghostsV = computed(() => itemsV(props.ghosts ?? [], (g) => g.dur));
const musicV = computed(() => itemsV(props.tl.audio.filter((s) => s.role === "music"), (s) => s.out - s.in));
const sfxV = computed(() => itemsV(props.tl.audio.filter((s) => s.role === "sfx"), (s) => s.out - s.in));
const chaptersV = computed(() => {
  const ch = props.tl.markers.filter((m) => m.kind === "chapter");
  return ch.map((m, i) => ({ m, a: m.t, b: ch[i + 1]?.t ?? props.total })).filter((v) => visible(v.a, v.b));
});
// les transitions : sur la moitié basse de leur piste, pour laisser les bords des plans à portée de souris
type FxTrack = "aroll" | "broll" | "motion";
const fxV = computed(() => {
  const out: { track: FxTrack; id: string; fx: FxEnd; name: string; a: number; b: number; centered: boolean }[] = [];
  const add = (track: FxTrack, id: string, fx: FxEnd, name: string, centered: boolean) => {
    const span = fxSpan(props.tl, track, id, fx);
    if (span && visible(span[0], span[1])) out.push({ track, id, fx, name, a: span[0], b: span[1], centered });
  };
  for (const c of props.tl.aroll) if (c.transition) add("aroll", c.id, "transition", c.transition.fx, true);
  for (const track of ["broll", "motion"] as const) {
    for (const it of props.tl[track] as (Broll | Motion)[]) {
      if (it.enter) add(track, it.id, "enter", it.enter.fx, !!prevJoined(props.tl, track, it.id));
      if (it.exit) add(track, it.id, "exit", it.exit.fx, false);
    }
  }
  return out;
});
function fxBox(track: FxTrack, id: string) {
  // la transition d'un B-roll : dans la moitié basse de sa piste
  const b = track === "broll" ? props.tl.broll.find((x) => x.id === id) : undefined;
  if (b) return { top: brollTop(b) - 2 + Math.round(BROLL_SUB / 2), height: Math.floor(BROLL_SUB / 2) - 1 };
  const h = ROWS.find((r) => r.key === track)!.h;
  return { top: tops.value[track] + Math.round(h / 2), height: Math.floor(h / 2) - 1 };
}
const isFxSel = (track: Track, id: string, fx: FxEnd) => !!sel.value && "item" in sel.value
  && sel.value.item.track === track && sel.value.item.id === id && sel.value.item.fx === fx;

const nameOf = (src: string) => props.media[src]?.name ?? src.split("/").pop() ?? src;
/** Le nom d'un clip de l'A-roll inséré : son média, ou la pause et son motion. */
const clipName = (c: ArollClip) => (c.pause
  ? tr("editing.pauseClip", { motion: props.tl.motion.find((m) => m.id === c.pause)?.title || c.pause })
  : c.src ? nameOf(c.src) : undefined);

// --- vignettes de la vidéo source, sur chaque clip
const TILE_H = 44;
const tiles = computed(() => {
  const fs = props.analysis.filmstrip;
  if (!fs) return [];
  const tileW = (fs.width * TILE_H) / fs.height;
  const out: { key: string; left: number; w: number; pos: string }[] = [];
  for (const { c, a, b } of arollV.value) {
    // un clip inséré d'un autre média n'a pas de vignettes
    if (c.src) continue;
    const first = Math.max(0, Math.floor((x(v0.value) - x(a)) / tileW));
    const last = Math.min(Math.ceil((x(b) - x(a)) / tileW), Math.ceil((x(v1.value) - x(a)) / tileW));
    for (let k = first; k < last; k++) {
      const left = x(a) + k * tileW;
      const src = c.in + (k * tileW + tileW / 2) / pps.value;
      const idx = Math.floor(src / fs.step);
      const col = idx % fs.cols, row = Math.floor(idx / fs.cols);
      out.push({ key: `${c.id}-${k}`, left, w: Math.min(tileW, x(b) - left), pos: `-${col * tileW}px -${row * TILE_H}px` });
    }
  }
  return out;
});
const tileSize = computed(() => {
  const fs = props.analysis.filmstrip;
  return fs ? `${(fs.cols * fs.width * TILE_H) / fs.height}px auto` : "";
});

// --- forme d'onde de la voix (A-roll), dessinée pour la partie visible
const canvas = ref<HTMLCanvasElement>();
function drawWave() {
  const cv = canvas.value, peaks = props.peaks;
  if (!cv) return;
  const dpr = window.devicePixelRatio || 1;
  const w = viewW.value, h = rowH.voice;
  cv.width = w * dpr;
  cv.height = h * dpr;
  const g = cv.getContext("2d")!;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  if (!peaks) return;
  const rate = props.analysis.peaks_rate;
  g.fillStyle = "#3E9E6E";
  // le son de chaque clip commence à sa coupe, ou avant / après elle (coupe en J ou en L)
  const s = starts.value, snd = soundStarts(props.tl);
  let ci = 0;
  for (let px = 0; px < w; px++) {
    const t = (scrollX.value + px) / pps.value;
    if (t >= props.total) break;
    while (ci < props.tl.aroll.length - 1 && t >= snd[ci + 1]) ci++;
    while (ci > 0 && t < snd[ci]) ci--;
    const c = props.tl.aroll[ci];
    if (!c) break;
    // un clip inséré d'un autre média : pas de forme d'onde de la source
    if (c.src) continue;
    const a = c.in + (t - s[ci]), b = a + 1 / pps.value;
    let peak = 0;
    for (let i = Math.floor(a * rate); i <= Math.floor(b * rate) && i < peaks.length; i++) peak = Math.max(peak, peaks[i]);
    const ph = Math.max(1, (peak / 100) * (h - 4));
    g.fillRect(px, (h - ph) / 2, 1, ph);
  }
}
let raf = 0;
function redraw() {
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(drawWave);
}

// --- forme d'onde des musiques et des sons, par-dessus eux, pour la partie visible. Elle suit la courbe de volume et
// les fondus du son (pas son volume : un son posé bas resterait illisible)
const soundCanvas = ref<HTMLCanvasElement>();
const soundsH = computed(() => rowH.music + 2 + sfxH.value);
function drawSounds() {
  const cv = soundCanvas.value;
  if (!cv) return;
  const dpr = window.devicePixelRatio || 1;
  const w = viewW.value, h = soundsH.value;
  cv.width = w * dpr;
  cv.height = h * dpr;
  const g = cv.getContext("2d")!;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const rate = props.analysis.peaks_rate;
  g.fillStyle = "rgba(0, 0, 0, .24)";
  for (const s of props.tl.audio) {
    const peaks = props.soundPeaks?.[s.src];
    if (!peaks?.length) continue;
    const music = s.role === "music";
    const top = music ? 2 : rowH.music + 2 + 2 + (sfxLanes.value.lane.get(s.id) ?? 0) * SFX_SUB;
    const height = music ? rowH.music - 4 : SFX_SUB - 2;
    const from = Math.max(0, Math.floor(s.at * pps.value - scrollX.value)), to = Math.min(w, Math.ceil((s.at + s.out - s.in) * pps.value - scrollX.value));
    const base = 10 ** (s.gain_db / 20);
    for (let px = from; px < to; px++) {
      const t = (scrollX.value + px) / pps.value;
      const a = s.in + (t - s.at), b = a + 1 / pps.value;
      let peak = 0;
      for (let i = Math.floor(a * rate); i <= Math.floor(b * rate) && i < peaks.length; i++) peak = Math.max(peak, peaks[i]);
      const ph = Math.max(1, (peak / 100) * Math.min(1, soundLevel(s, t) / base) * (height - 2));
      g.fillRect(px, top + (height - ph) / 2, 1, ph);
    }
  }
}
let soundRaf = 0;
function redrawSounds() {
  cancelAnimationFrame(soundRaf);
  soundRaf = requestAnimationFrame(drawSounds);
}
watch([() => props.soundPeaks, pps, scrollX, viewW, () => props.tl.audio, soundsH], redrawSounds, { deep: true });
const MIX_ROWS: Partial<Record<RowKey, Bus>> = { voice: "voice", music: "music", sfx: "sfx" };
watch([() => props.peaks, pps, scrollX, viewW, () => props.tl.aroll, () => props.total], redraw, { deep: true });
onMounted(redraw);

// --- coupes en J et L : sur la piste de la voix, la poignée de chaque raccord se tire pour que le son change de clip
// avant l'image (J) ou après (L). Sans poignée : un raccord avec transition, ou avec une pause
const lengthOf = (c: ArollClip) => (c.src ? props.media[c.src]?.duration ?? c.out : props.sourceDuration);
const cutsV = computed(() => props.tl.aroll.flatMap((c, i) => {
  if (!i) return [];
  const [lo, hi] = audioShiftRange(props.tl, i, lengthOf), cut = starts.value[i], d = c.audio_shift ?? 0;
  return hi - lo > 0.05 && visible(cut + Math.min(0, d) - 1, cut + Math.max(0, d) + 1) ? [{ id: c.id, cut, d, lo, hi }] : [];
}));
let shiftDrag: { id: string; t0: number; base: number; lo: number; hi: number; moved: boolean } | null = null;
function downShift(e: PointerEvent, c: { id: string; d: number; lo: number; hi: number }) {
  if (e.button !== 0 || props.tool === "blade") return;
  e.stopPropagation();
  picked.value = [{ track: "aroll", id: c.id }];
  sel.value = { item: { track: "aroll", id: c.id } };
  shiftDrag = { id: c.id, t0: timeAt(e), base: c.d, lo: c.lo, hi: c.hi, moved: false };
  emit("hold", true);
  (e.target as HTMLElement).setPointerCapture(e.pointerId);
}
function dragShift(d: NonNullable<typeof shiftDrag>, t: number) {
  if (!d.moved && Math.abs(t - d.t0) * pps.value < 3) return;
  d.moved = true;
  let v = Math.max(d.lo, Math.min(d.hi, d.base + t - d.t0));
  // tout près de la coupe : le son coupe avec l'image
  if (Math.abs(v) * pps.value < 6) v = 0;
  v = Math.round(v * 100) / 100;
  emit("edit", (tl) => {
    const c = tl.aroll.find((k) => k.id === d.id);
    if (!c) return;
    if (v) c.audio_shift = v;
    else delete c.audio_shift;
  });
}

// --- souris : sélectionner, déplacer, rogner, couper, plage
const timeAt = (e: PointerEvent | MouseEvent) => {
  const rect = scroller.value!.getBoundingClientRect();
  return Math.max(0, Math.min(props.total, (e.clientX - rect.left + scrollX.value) / pps.value));
};

/** Les points d'accroche : tête de lecture, coupes, bords des autres éléments, marqueurs. */
const snapPoints = (except: string) => snapPointsBut(new Set([except]));
function snapPointsBut(except: Set<string>): number[] {
  const pts = [0, props.total, props.t, ...starts.value];
  for (const track of ["zooms", "broll", "motion", "audio", "texts"] as const) {
    for (const it of props.tl[track] as { id: string }[]) {
      if (except.has(it.id)) continue;
      const span = spanOf(props.tl, track, it.id);
      if (span) pts.push(span[0], span[1]);
    }
  }
  for (const m of props.tl.markers) if (!except.has(m.id)) pts.push(m.t);
  return pts;
}
function snap(value: number, pts: number[]): number {
  const tol = 8 / pps.value;
  let best = value, d = tol;
  for (const p of pts) if (Math.abs(p - value) < d) { d = Math.abs(p - value); best = p; }
  return best;
}

type Mode = "move" | "left" | "right";
// un beat du storyboard tiré : ses bords s'aimantent aux mots, en plus des points d'accroche habituels
let ghostDrag: { id: string; mode: Mode; t0: number; at: number; dur: number; starts: number[]; ends: number[]; moved: boolean } | null = null;

function downGhost(e: PointerEvent, g: { id: string; at: number; dur: number }, mode: Mode = "move") {
  if (e.button !== 0) return;
  e.stopPropagation();
  sel.value = null;
  emit("ghost", g.id);
  if (props.tool === "blade") return;
  const pts = snapPoints(g.id), words = props.words ?? [];
  const lead = props.lead ?? 0, tail = props.tail ?? 0;
  ghostDrag = {
    id: g.id, mode, t0: timeAt(e), at: g.at, dur: g.dur, moved: false,
    starts: [...pts, ...words.map((w) => Math.max(0, w[0] - lead))], ends: [...pts, ...words.map((w) => w[1] + tail)],
  };
  (e.target as HTMLElement).setPointerCapture(e.pointerId);
}
const MIN_BEAT = 0.3;
function applyGhost(d: NonNullable<typeof ghostDrag>, t: number) {
  const dt = t - d.t0;
  let at = d.at, end = d.at + d.dur;
  if (d.mode === "move") {
    const a = snap(d.at + dt, d.starts), b = snap(d.at + d.dur + dt, d.ends) - d.dur;
    at = Math.abs(a - (d.at + dt)) <= Math.abs(b - (d.at + dt)) ? a : b;
    at = Math.max(0, Math.min(props.total - d.dur, at));
    end = at + d.dur;
  } else if (d.mode === "left") {
    at = Math.max(0, Math.min(snap(d.at + dt, d.starts), end - MIN_BEAT));
  } else {
    end = Math.min(props.total, Math.max(snap(d.at + d.dur + dt, d.ends), at + MIN_BEAT));
  }
  emit("beat", d.id, round(at), round(end - at));
}

let drag: { track: Track; id: string; mode: Mode; t0: number; /** la hauteur de la souris au départ */ y0: number; origin: Timeline; pts: number[]; moved: boolean; fx?: FxEnd;
  /** les éléments déplacés ensemble */
  group?: ItemRef[]; /** A-roll : le rang où le clip arriverait */ to?: number; /** B-roll : la piste où il arrive */ lane?: number } | null = null;
let rangeDrag: { a: number } | null = null;
// la tête de lecture tirée sur la règle s'aimante aux coupes et aux bords des éléments (Alt : sans aimant)
let scrub: number[] | null = null;
const scrubTo = (e: PointerEvent) => emit("seek", e.altKey ? timeAt(e) : snap(timeAt(e), scrub!));

function down(e: PointerEvent, track: Track, id: string, mode: Mode = "move") {
  if (e.button !== 0 || isLocked(track, id)) return;
  e.stopPropagation();
  const t = timeAt(e);
  if (props.tool === "blade") {
    emit("blade", track, id, snap(t, [props.t]));
    return;
  }
  if (track === "audio" && e.altKey && mode === "move") return addKey(e, id);
  if (e.shiftKey || e.metaKey || e.ctrlKey) {
    // ajouté à la sélection, ou retiré (sur un bord aussi : un élément étroit n'est fait que de ses bords)
    const rest = picked.value.filter((p) => !(p.track === track && p.id === id));
    // (la valeur du modèle ne change qu'au prochain rendu : on part de la liste calculée ici)
    const next = rest.length === picked.value.length ? [...picked.value, { track, id }] : rest;
    picked.value = next;
    sel.value = next.length === 1 ? { item: next[0] } : null;
    return;
  }
  // l'un des éléments sélectionnés : on les glisse tous (un simple clic ne garde que lui, au lâcher)
  const group = mode === "move" && picked.value.length > 1 && inPicked(track, id) ? [...picked.value] : undefined;
  if (!group) {
    picked.value = [{ track, id }];
    sel.value = { item: { track, id } };
  }
  const except = new Set(group ? group.map((p) => p.id) : [id]);
  drag = { track, id, mode, t0: t, y0: e.clientY, origin: clone(props.tl), pts: snapPointsBut(except), moved: false, group };
  emit("hold", true);
  (e.target as HTMLElement).setPointerCapture(e.pointerId);
}

// --- la courbe de volume d'un son : ses points, dans le temps du média, en dB ajoutés à son volume
const envY = (v: number) => 100 * (ENV_RANGE[0] - Math.max(ENV_RANGE[1], Math.min(v, ENV_RANGE[0]))) / (ENV_RANGE[0] - ENV_RANGE[1]);
const fadeW = (s: Sound, key: "fade_in" | "fade_out") => Math.min(100, 100 * (s[key] ?? 0) / (s.out - s.in));
/** La courbe sur la largeur du son : sa valeur aux deux bords, et les points entre eux. */
function curvePath(s: Sound): string {
  const pts = s.keys?.gain_db ?? [], len = s.out - s.in;
  return [{ t: s.in, v: curveAt(pts, s.in) }, ...pts.filter((p) => p.t > s.in && p.t < s.out), { t: s.out, v: curveAt(pts, s.out) }]
    .map((p) => `${(100 * (p.t - s.in) / len).toFixed(3)},${envY(p.v).toFixed(2)}`).join(" ");
}
/** Les points visibles du son (ceux d'un passage rogné restent, hors de vue) : `k` leur rang dans la courbe. */
const keysIn = (s: Sound) => (s.keys?.gain_db ?? []).map((p, k) => ({ k, v: p.v, x: 100 * (p.t - s.in) / (s.out - s.in), y: envY(p.v) }))
  .filter((p) => p.x >= 0 && p.x <= 100);
/** La valeur sous la souris, au demi-dB ; tout près de 0, c'est 0 (le volume du son). */
function valueAt(e: PointerEvent, rect: DOMRect): number {
  const f = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
  const v = Math.round((ENV_RANGE[0] - f * (ENV_RANGE[0] - ENV_RANGE[1])) * 2) / 2;
  return Math.abs(v) < 1.5 ? 0 : v;
}
let keyDrag: { id: string; k: number; rect: DOMRect; x0: number; y0: number; moved: boolean } | null = null;
function holdKey(e: PointerEvent, id: string, k: number, rect: DOMRect) {
  keyDrag = { id, k, rect, x0: e.clientX, y0: e.clientY, moved: false };
  emit("hold", true);
  (e.target as HTMLElement).setPointerCapture(e.pointerId);
}
/** Alt + clic sur un son : un point de plus, posé sur la courbe (le son ne change pas tant qu'on ne le glisse pas). */
function addKey(e: PointerEvent, id: string) {
  const s = props.tl.audio.find((x) => x.id === id);
  if (!s) return;
  const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
  const t = round(Math.max(s.in, Math.min(s.out, s.in + timeAt(e) - s.at)));
  sel.value = { item: { track: "audio", id } };
  let k = -1;
  emit("edit", (tl) => {
    const x = tl.audio.find((y) => y.id === id);
    if (!x) return;
    const pts = [...(x.keys?.gain_db ?? [])];
    // sur un point existant : on prend celui-là
    k = pts.findIndex((p) => Math.abs(p.t - t) < 0.02);
    if (k < 0) {
      k = pts.findIndex((p) => p.t > t);
      if (k < 0) k = pts.length;
      pts.splice(k, 0, { t, v: Math.round(curveAt(pts, t) * 2) / 2 });
    }
    x.keys = { ...x.keys, gain_db: pts };
  });
  if (k >= 0) holdKey(e, id, k, rect);
}
/** Un point de la courbe : on le glisse ; Alt + clic le retire. */
function downKey(e: PointerEvent, s: Sound, k: number) {
  if (e.button !== 0) return;
  e.stopPropagation();
  if (props.tool === "blade") return;
  if (e.altKey) {
    emit("edit", (tl) => {
      const x = tl.audio.find((y) => y.id === s.id), pts = x?.keys?.gain_db;
      if (!x || !pts) return;
      pts.splice(k, 1);
      if (!pts.length) delete x.keys;
    });
    emit("commit");
    return;
  }
  holdKey(e, s.id, k, (e.currentTarget as HTMLElement).parentElement!.getBoundingClientRect());
}
function dragKey(e: PointerEvent, d: NonNullable<typeof keyDrag>) {
  if (!d.moved && Math.hypot(e.clientX - d.x0, e.clientY - d.y0) < 3) return;
  d.moved = true;
  const v = valueAt(e, d.rect), at = timeAt(e);
  emit("edit", (tl) => {
    const x = tl.audio.find((y) => y.id === d.id), pts = x?.keys?.gain_db, p = pts?.[d.k];
    if (!x || !pts || !p) return;
    // entre ses deux voisins, et dans le son : l'ordre des points ne change pas
    const lo = Math.max(x.in, (pts[d.k - 1]?.t ?? -Infinity) + 0.02), hi = Math.min(x.out, (pts[d.k + 1]?.t ?? Infinity) - 0.02);
    p.t = round(Math.max(lo, Math.min(hi, x.in + at - x.at)));
    p.v = v;
  });
}

/** Une transition : clic = la sélectionner ; tirer ses bords = changer sa durée. */
function downFx(e: PointerEvent, track: Track, id: string, fx: FxEnd, mode: Mode = "move") {
  if (e.button !== 0) return;
  e.stopPropagation();
  sel.value = { item: { track, id, fx } };
  if (mode === "move") return;
  drag = { track, id, mode, t0: timeAt(e), y0: e.clientY, origin: clone(props.tl), pts: [], moved: false, fx };
  emit("hold", true);
  (e.target as HTMLElement).setPointerCapture(e.pointerId);
}

const FX_DUR: [number, number] = [0.2, 2];
/** La durée d'une transition dont on tire un bord jusqu'à t (au pas de 0,05 s). */
function applyFx(tl: Timeline, d: NonNullable<typeof drag>, t: number) {
  const span = fxSpan(d.origin, d.track, d.id, d.fx!);
  if (!span) return;
  const centered = d.fx === "transition" || (d.fx === "enter" && !!prevJoined(d.origin, d.track as "broll" | "motion", d.id));
  let dur = centered ? 2 * Math.abs(t - (span[0] + span[1]) / 2) : d.fx === "enter" ? t - span[0] : span[1] - t;
  // au pas de 0,05 s, sans dépasser ce que le rendu peut jouer
  const max = Math.min(FX_DUR[1], Math.floor(fxMax(d.origin, d.track, d.id, d.fx!) * 20) / 20);
  dur = Math.round(Math.max(FX_DUR[0], Math.min(max, dur)) * 20) / 20;
  if (d.fx === "transition") {
    const c = tl.aroll.find((k) => k.id === d.id);
    if (c?.transition) c.transition = { ...c.transition, dur };
  } else {
    const it = (tl[d.track] as (Broll | Motion)[]).find((k) => k.id === d.id), key = d.fx as "enter" | "exit";
    if (it?.[key]) it[key] = { ...it[key]!, dur };
  }
}

function apply(tl: Timeline, d: NonNullable<typeof drag>, t: number) {
  if (d.fx) return applyFx(tl, d, t);
  const dt = t - d.t0;
  if (d.track === "aroll") {
    const o = d.origin.aroll.find((c) => c.id === d.id)!;
    // une pause a la durée de son motion : on la change par lui
    if (o.pause) return;
    const limit = o.src ? props.media[o.src]?.duration ?? Infinity : props.sourceDuration;
    if (d.mode === "left") trimAroll(tl, d.id, "in", o.in + dt, limit);
    else if (d.mode === "right") trimAroll(tl, d.id, "out", o.out + dt, limit);
    return;
  }
  if (d.track === "markers") {
    const m = tl.markers.find((k) => k.id === d.id)!, o = d.origin.markers.find((k) => k.id === d.id)!;
    m.t = round(Math.max(0, Math.min(props.total, snap(o.t + dt, d.pts))));
    if (d.group) shiftGroup(tl, d, m.t - o.t);
    return;
  }
  const list = tl[d.track] as { id: string; at: number; dur?: number; in?: number; out?: number }[];
  const it = list.find((k) => k.id === d.id)!;
  const o = (d.origin[d.track] as typeof list).find((k) => k.id === d.id)!;
  const len = o.dur ?? (o.out! - o.in!);
  // un motion en pause est un plan de l'A-roll : il ne se déplace pas, tirer sa fin allonge ou raccourcit sa pause
  if (d.track === "motion" && pauseOf(d.origin, d.id)) {
    if (d.mode === "right") setMotionDur(tl, d.id, Math.max(0.3, Math.round((len + dt) * 20) / 20));
    return;
  }
  const limit = "src" in o ? props.media[(o as { src: string }).src]?.duration ?? Infinity : Infinity;
  // un B-roll ralenti ou accéléré : `out` − `in` est sa durée sur la timeline, il lit `speed` fois plus de son média
  const speed = (o as { speed?: number }).speed ?? 1;
  if (d.mode === "move") {
    let at = o.at + dt;
    const snapA = snap(at, d.pts), snapB = snap(at + len, d.pts) - len;
    at = Math.abs(snapA - at) <= Math.abs(snapB - at) ? snapA : snapB;
    // un plan seulement changé de piste (la souris n'a pas bougé dans le temps) garde sa place, sans aimant
    if (d.lane != null && Math.abs(t - d.t0) * pps.value < 3) at = o.at;
    it.at = round(Math.max(0, Math.min(props.total - 0.1, at)));
    if (d.group) return shiftGroup(tl, d, it.at - o.at);
    if (d.track === "broll" && d.lane != null) {
      if (d.lane) (it as Broll).lane = d.lane; else delete (it as Broll).lane;
    }
  } else if (d.mode === "left") {
    let at = snap(o.at + dt, d.pts);
    at = Math.min(at, o.at + len - 0.1);
    if (o.in != null) at = Math.max(at, o.at - o.in / speed);
    at = Math.max(0, at);
    const shift = at - o.at;
    it.at = round(at);
    if (o.dur != null) it.dur = round(o.dur - shift);
    else {
      it.in = round(Math.max(0, o.in! + shift * speed));
      // la fin dans le média ne bouge pas : la durée sur la timeline perd ce que le début a avancé
      if (speed !== 1) it.out = round(it.in + len - shift);
    }
  } else {
    let end = snap(o.at + len + dt, d.pts);
    end = Math.max(end, o.at + 0.1);
    if (o.dur != null) it.dur = round(end - o.at);
    else it.out = round(o.in! + Math.min((limit - o.in!) / speed, end - o.at));
  }
  // un motion déplacé, ou tiré par son début (sa composition démarre avec lui), emmène ses sons
  if (d.track === "motion" && it.at !== o.at) {
    for (const s of tl.audio) {
      const so = s.motion === d.id ? d.origin.audio.find((x) => x.id === s.id) : undefined;
      if (so) s.at = round(Math.max(0, so.at + it.at - o.at));
    }
  }
}

/** Le début de chaque élément du groupe, à l'origine du geste (un marqueur : son instant). */
const groupStarts = (d: NonNullable<typeof drag>) => (d.group ?? []).flatMap((p) => {
  if (p.track === "aroll" || (p.track === "motion" && pauseOf(d.origin, p.id))) return [];
  const o = (d.origin[p.track] as { id: string; at?: number; t?: number }[]).find((k) => k.id === p.id);
  return o ? [{ ...p, start: o.at ?? o.t ?? 0 }] : [];
});
/**
 * Déplace de `delta` tous les éléments sélectionnés, depuis leur place d'origine (les clips de l'A-roll et les
 * motions en pause ne bougent pas). Le groupe s'arrête quand son premier élément touche le début.
 */
function shiftGroup(tl: Timeline, d: NonNullable<typeof drag>, delta: number) {
  const items = groupStarts(d);
  delta = Math.max(delta, -Math.min(...items.map((x) => x.start)));
  const moved = new Set(items.map((x) => x.id));
  for (const x of items) {
    const it = (tl[x.track] as { id: string; at?: number; t?: number }[]).find((k) => k.id === x.id);
    if (!it) continue;
    const at = round(Math.max(0, Math.min(props.total - (x.track === "markers" ? 0 : 0.1), x.start + delta)));
    if (x.track === "markers") it.t = at;
    else it.at = at;
    // un motion emmène ses sons, sauf ceux qui sont déjà du voyage
    if (x.track !== "motion") continue;
    for (const s of tl.audio) {
      const so = s.motion === x.id && !moved.has(s.id) ? d.origin.audio.find((k) => k.id === s.id) : undefined;
      if (so) s.at = round(Math.max(0, so.at + at - x.start));
    }
  }
}

function move(e: PointerEvent) {
  lastMove = e;
  dragTo(e);
  if (!edgeRaf) edgeRaf = requestAnimationFrame(edgeScroll);
}

// près d'un bord pendant un glissé, la timeline défile d'autant plus vite qu'on s'en approche
const EDGE = 40;
let lastMove: PointerEvent | null = null;
let edgeRaf = 0;
function edgeScroll() {
  edgeRaf = 0;
  const el = scroller.value, e = lastMove;
  if (!el || !e || !(drag || ghostDrag || rangeDrag || lassoDrag || scrub || shiftDrag)) return;
  const left = el.getBoundingClientRect().left, right = left + el.clientWidth;
  const over = e.clientX < left + EDGE ? e.clientX - left - EDGE : e.clientX > right - EDGE ? e.clientX - right + EDGE : 0;
  if (!over) return;
  const before = el.scrollLeft;
  el.scrollLeft = before + Math.sign(over) * Math.min(40, 2 + Math.abs(over) * 0.4);
  if (el.scrollLeft === before) return;
  scrollX.value = el.scrollLeft;
  dragTo(e);
  edgeRaf = requestAnimationFrame(edgeScroll);
}

function dragTo(e: PointerEvent) {
  if (keyDrag) {
    dragKey(e, keyDrag);
  } else if (shiftDrag) {
    dragShift(shiftDrag, timeAt(e));
  } else if (ghostDrag) {
    const t = timeAt(e);
    if (!ghostDrag.moved && Math.abs(t - ghostDrag.t0) * pps.value < 3) return;
    ghostDrag.moved = true;
    applyGhost(ghostDrag, t);
  } else if (drag) {
    const t = timeAt(e);
    const d = drag;
    // un B-roll glissé seul change de piste quand la souris passe sur une autre (même sans bouger dans le temps)
    // (compté depuis le point de départ de la souris : la fiche qui s'ouvre à la sélection peut décaler la timeline)
    let lane: number | undefined;
    const from = d.track === "broll" ? d.origin.broll.find((b) => b.id === d.id) : undefined;
    if (from && d.mode === "move" && !d.fx && !d.group && brollLanes.value > 1) {
      lane = Math.max(0, Math.min(brollLanes.value - 1, laneOf(from) - Math.round((e.clientY - d.y0) / BROLL_SUB)));
    }
    const changed = lane != null && !!from && lane !== laneOf(from);
    if (!d.moved && !changed && Math.abs(t - d.t0) * pps.value < 3) return;
    d.moved = true;
    d.lane = lane;
    if (d.track === "aroll" && d.mode === "move" && !d.fx) {
      // le clip change de place au lâcher : le trait montre le raccord où il arrive
      const cuts = [...starts.value, props.total], from = props.tl.aroll.findIndex((c) => c.id === d.id);
      const k = cuts.reduce((best, c, i) => (Math.abs(c - t) < Math.abs(cuts[best] - t) ? i : best), 0);
      d.to = k > from ? k - 1 : k;
      dropAt.value = d.to === from ? null : { t: cuts[k], aroll: true };
      return;
    }
    emit("edit", (tl) => { Object.assign(tl, clone(d.origin)); apply(tl, d, t); });
  } else if (lassoDrag) {
    lassoTo(e);
  } else if (rangeDrag) {
    const t = timeAt(e);
    const a = Math.min(rangeDrag.a, t), b = Math.max(rangeDrag.a, t);
    sel.value = b - a > 0.05 ? { range: [round(a), round(b)] } : null;
  } else if (scrub) {
    scrubTo(e);
  }
}

function up() {
  if (ghostDrag?.moved) emit("beatCommit");
  else if (ghostDrag) emit("seek", ghostDrag.at + 0.05);
  ghostDrag = null;
  if (drag) {
    emit("hold", false);
    if (drag.track === "aroll" && drag.mode === "move" && !drag.fx) {
      const from = props.tl.aroll.findIndex((c) => c.id === drag!.id);
      dropAt.value = null;
      if (drag.moved && drag.to != null && drag.to !== from) emit("reorder", drag.id, drag.to);
    } else if (drag.moved) emit("commit");
    // un clic sans glisser sur l'un des éléments sélectionnés : il reste seul
    else if (drag.group) {
      picked.value = [{ track: drag.track, id: drag.id }];
      sel.value = { item: { track: drag.track, id: drag.id } };
    }
  }
  drag = null;
  if (keyDrag) {
    // un point ajouté compte même sans avoir bougé
    emit("hold", false);
    emit("commit");
  }
  keyDrag = null;
  if (shiftDrag) {
    emit("hold", false);
    if (shiftDrag.moved) emit("commit");
  }
  shiftDrag = null;
  rangeDrag = null;
  lassoDrag = null;
  lasso.value = null;
  scrub = null;
  lastMove = null;
  cancelAnimationFrame(edgeRaf);
  edgeRaf = 0;
}

// --- le lasso : Maj + glisser sur le fond trace un rectangle ; les éléments qu'il touche sont sélectionnés (ajoutés à
// la sélection en cours). Pas ceux d'une piste verrouillée, ni les clips de l'A-roll (ils se sélectionnent un par un)
const lasso = ref<{ a: number; b: number; y0: number; y1: number } | null>(null);
let lassoDrag: { t0: number; y0: number; top: number; base: ItemRef[] } | null = null;
/** Les éléments posés, avec leur place à l'écran : [début, fin] sur la timeline, [haut, bas] dans la zone. */
function boxes(): { ref: ItemRef; a: number; b: number; top: number; bottom: number }[] {
  const tp = tops.value, out: { ref: ItemRef; a: number; b: number; top: number; bottom: number }[] = [];
  const add = (track: Track, id: string, a: number, b: number, top: number, h: number) => out.push({ ref: { track, id }, a, b, top, bottom: top + h });
  for (const v of textsV.value) add("texts", v.it.id, v.a, v.b, tp.texts, rowH.texts);
  for (const v of motionV.value) add("motion", v.it.id, v.a, v.b, tp.motion, rowH.motion);
  for (const v of zoomsV.value) add("zooms", v.it.id, v.a, v.b, tp.zooms, rowH.zooms);
  for (const v of brollV.value) add("broll", v.it.id, v.a, v.b, brollTop(v.it), BROLL_SUB - 2);
  for (const v of musicV.value) add("audio", v.it.id, v.a, v.b, tp.music, rowH.music);
  for (const v of sfxV.value) add("audio", v.it.id, v.a, v.b, tp.sfx + 2 + (sfxLanes.value.lane.get(v.it.id) ?? 0) * SFX_SUB, SFX_SUB - 2);
  return out;
}
function lassoTo(e: PointerEvent) {
  const d = lassoDrag!;
  const t = timeAt(e), y = e.clientY - d.top;
  const r = { a: Math.min(d.t0, t), b: Math.max(d.t0, t), y0: Math.min(d.y0, y), y1: Math.max(d.y0, y) };
  lasso.value = r;
  const hit = boxes().filter((k) => k.a < r.b && k.b > r.a && k.top < r.y1 && k.bottom > r.y0 && !isLocked(k.ref.track, k.ref.id)).map((k) => k.ref);
  const next = [...d.base.filter((p) => !hit.some((h) => h.track === p.track && h.id === p.id)), ...hit];
  picked.value = next;
  sel.value = next.length === 1 ? { item: next[0] } : null;
}

/** Zone vide : clic = tête de lecture, glisser = plage ; Maj + glisser = lasso. */
function downEmpty(e: PointerEvent) {
  if (e.button !== 0) return;
  const t = timeAt(e);
  if (props.tool === "blade") {
    emit("blade", "aroll", "", snap(t, [props.t]));
    return;
  }
  if (e.shiftKey) {
    const top = (e.currentTarget as HTMLElement).getBoundingClientRect().top;
    lassoDrag = { t0: t, y0: e.clientY - top, top, base: [...picked.value] };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    return;
  }
  sel.value = null;
  picked.value = [];
  emit("seek", t);
  rangeDrag = { a: t };
  (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
}

function downRuler(e: PointerEvent) {
  if (e.button !== 0) return;
  e.stopPropagation();
  if (e.shiftKey) {
    rangeDrag = { a: timeAt(e) };
  } else {
    // sans la tête elle-même, qui sinon resterait collée à sa position de départ
    scrub = snapPoints("").filter((p) => p !== props.t);
    scrubTo(e);
  }
  (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
}

// --- un média glissé depuis l'inspecteur : un trait montre où il arrive (aimanté aux coupes et à la tête)
const dropAt = ref<{ t: number; aroll: boolean } | null>(null);
function dropTarget(e: DragEvent) {
  const rect = scroller.value!.getBoundingClientRect();
  const y = e.clientY - rect.top;
  const aroll = y >= tops.value.aroll && y < tops.value.aroll + rowH.aroll;
  const t = timeAt(e);
  return { t: aroll ? snap(t, [props.t, ...starts.value, props.total]) : snap(t, snapPoints("")), aroll };
}
function dragOver(e: DragEvent) {
  if (!e.dataTransfer?.types.includes(MEDIA_DRAG)) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "copy";
  dropAt.value = dropTarget(e);
}
function dropMedia(e: DragEvent) {
  const raw = e.dataTransfer?.getData(MEDIA_DRAG);
  dropAt.value = null;
  if (!raw) return;
  e.preventDefault();
  const { t, aroll } = dropTarget(e);
  emit("drop", JSON.parse(raw) as AvailableMedia, round(t), aroll);
}

const round = (n: number) => Math.round(n * 1000) / 1000;

/** Double-clic sur un élément : la tête de lecture se place à son début. */
function goTo(t: number) {
  if (props.tool === "select") emit("seek", t);
}

function motionState(id: string) {
  const s = props.motions[id];
  if (!s) return "";
  if (s.render === "ready") return "";
  if (s.render === "none") return tr("editing.timeline.toWrite");
  if (s.render === "error") return tr("editing.timeline.renderFailed");
  if (s.render === "rendering") return tr("editing.timeline.rendering", { pct: Math.round(s.progress * 100) });
  return tr("editing.timeline.renderPending");
}
</script>

<template>
  <div class="tl" :class="[{ blade: tool === 'blade' }, lockClasses]">
    <div class="labels" :style="{ width: `${LABEL_W}px`, height: `${height}px` }">
      <div class="corner" :style="{ height: `${RULER}px` }" />
      <div v-for="r in ROWS" :key="r.key" class="lab" :style="{ top: `${tops[r.key]}px`, height: `${rowHeight(r.key)}px` }">
        <input v-if="renaming === r.key" class="rename" :value="tracks?.[r.key]?.name ?? tr(`editing.lanes.${r.key}`)" maxlength="24"
          @vue:mounted="($event.el as HTMLInputElement).select()" @keydown.enter="($event.target as HTMLInputElement).blur()"
          @keydown.esc="renaming = null" @keydown.stop @blur="renaming === r.key && rename(r.key, $event)">
        <span v-else :title="tr('editing.trackPrefs.renameTitle')" @dblclick="renaming = r.key">{{ tracks?.[r.key]?.name ?? tr(`editing.lanes.${r.key}`) }}</span>
        <button v-if="LOCKABLE.includes(r.key)" class="ms lock" :class="{ on: locked(r.key) }"
          :title="tr(locked(r.key) ? 'editing.trackPrefs.unlock' : 'editing.trackPrefs.lock')" @click="setTrack(r.key, { locked: !locked(r.key) })">
          <svg viewBox="0 0 10 10" width="9" height="9" aria-hidden="true"><rect x="1.5" y="4.5" width="7" height="5" rx="1" fill="currentColor" /><path :d="locked(r.key) ? 'M3 4.5V3a2 2 0 0 1 4 0v1.5' : 'M3 4.5V3a2 2 0 0 1 4 0'" fill="none" stroke="currentColor" stroke-width="1.2" /></svg>
        </button>
        <template v-if="r.key === 'broll'">
          <button v-if="brollLanes > brollUsed" class="ms lane-btn" :title="tr('editing.trackPrefs.removeLane')" @click="setBrollLanes(brollLanes - 1)">−</button>
          <button v-if="brollLanes < BROLL_LANES" class="ms lane-btn" :title="tr('editing.trackPrefs.addLane')" @click="setBrollLanes(brollLanes + 1)">+</button>
        </template>
        <template v-if="mix && MIX_ROWS[r.key]">
          <button class="ms" :class="{ on: mix.mute[MIX_ROWS[r.key]!] }" :title="tr('editing.mix.mute')" @click="emit('mix', MIX_ROWS[r.key]!, 'mute')">M</button>
          <button class="ms solo" :class="{ on: mix.solo[MIX_ROWS[r.key]!] }" :title="tr('editing.mix.solo')" @click="emit('mix', MIX_ROWS[r.key]!, 'solo')">S</button>
        </template>
      </div>
    </div>
    <div ref="scroller" class="scroller" :style="{ height: `${height + 12}px` }"
      @wheel="onWheel" @scroll="scrollX = ($event.target as HTMLElement).scrollLeft">
      <div class="content" :style="{ width: `${width}px`, height: `${height}px` }"
        @pointerdown="downEmpty" @pointermove="move" @pointerup="up" @pointercancel="up"
        @dragover="dragOver" @dragleave="dropAt = null" @drop="dropMedia">
        <!-- règle -->
        <div class="ruler" :style="{ height: `${RULER}px` }" @pointerdown="downRuler">
          <template v-for="k in ticks.out" :key="k.t">
            <span class="tick" :class="{ major: k.major }" :style="{ left: `${x(k.t)}px` }" />
            <span v-if="k.major" class="tlabel mono" :style="{ left: `${x(k.t) + 3}px` }">{{ label(k.t, ticks.step) }}</span>
          </template>
        </div>

        <!-- fonds des pistes -->
        <div v-for="r in ROWS" :key="r.key" class="lane" :class="r.key" :style="{ top: `${tops[r.key]}px`, height: `${rowHeight(r.key)}px`, width: `${x(total)}px` }" />

        <!-- chapitres -->
        <div v-for="v in chaptersV" :key="v.m.id" class="chapter" :class="{ on: isSel('markers', v.m.id) }"
          :style="{ top: `${tops.chapters}px`, height: `${rowH.chapters}px`, left: `${x(v.a)}px`, width: `${x(v.b - v.a)}px` }"
          :title="v.m.text" @pointerdown="down($event, 'markers', v.m.id)" @dblclick="goTo(v.a)">
          <span>{{ v.m.text || tr("editing.timeline.chapter") }}</span>
        </div>

        <!-- storyboard : les beats proposés, sur leur piste -->
        <div v-for="v in ghostsV" :key="`g-${v.it.id}`" class="ghost" :class="{ off: !v.it.on, on: beatSel === v.it.id }"
          :style="{ top: `${tops.beats + 2}px`, height: `${rowH.beats - 4}px`, left: `${x(v.a)}px`,
                    width: `${Math.max(3, x(v.b - v.a))}px`, '--c': v.it.color }"
          :title="v.it.label" @pointerdown="downGhost($event, v.it)">
          <i class="edge l" @pointerdown="downGhost($event, v.it, 'left')" />
          <span>{{ v.it.label }}</span>
          <i class="edge r" @pointerdown="downGhost($event, v.it, 'right')" />
        </div>

        <!-- textes écrits à la main -->
        <div v-for="v in textsV" :key="v.it.id" class="item text" :class="{ on: isSel('texts', v.it.id), empty: !v.it.text.trim() }"
          :style="{ top: `${tops.texts + 2}px`, height: `${rowH.texts - 4}px`, left: `${x(v.a)}px`, width: `${Math.max(3, x(v.b - v.a))}px` }"
          :title="v.it.text" @pointerdown="down($event, 'texts', v.it.id)" @dblclick="goTo(v.a)">
          <i class="edge l" @pointerdown="down($event, 'texts', v.it.id, 'left')" />
          <span>{{ v.it.text.trim() || tr("editing.timeline.emptyText") }}</span>
          <i class="edge r" @pointerdown="down($event, 'texts', v.it.id, 'right')" />
        </div>

        <!-- motion design -->
        <div v-for="v in motionV" :key="v.it.id" class="item motion" :class="{ on: isSel('motion', v.it.id), pending: !!motionState(v.it.id) }"
          :style="{ top: `${tops.motion + 2}px`, height: `${rowH.motion - 4}px`, left: `${x(v.a)}px`, width: `${Math.max(3, x(v.b - v.a))}px` }"
          :title="`${v.it.title}${motionState(v.it.id) ? ` · ${motionState(v.it.id)}` : ''}`" @pointerdown="down($event, 'motion', v.it.id)" @dblclick="goTo(v.a)">
          <i class="edge l" @pointerdown="down($event, 'motion', v.it.id, 'left')" />
          <span>{{ v.it.title || v.it.id }}</span><small v-if="motionState(v.it.id)">{{ motionState(v.it.id) }}</small>
          <i class="edge r" @pointerdown="down($event, 'motion', v.it.id, 'right')" />
        </div>

        <!-- zooms -->
        <div v-for="v in zoomsV" :key="v.it.id" class="item zoom" :class="[v.it.style ?? 'smooth', { on: isSel('zooms', v.it.id) }]"
          :style="{ top: `${tops.zooms + 2}px`, height: `${rowH.zooms - 4}px`, left: `${x(v.a)}px`, width: `${Math.max(3, x(v.b - v.a))}px` }"
          :title="`Zoom ${tr(`editing.inspector.zoomStyles.${v.it.style ?? 'smooth'}`)} ×${v.it.scale}`" @pointerdown="down($event, 'zooms', v.it.id)" @dblclick="goTo(v.a)">
          <i class="edge l" @pointerdown="down($event, 'zooms', v.it.id, 'left')" />
          <span>{{ ZOOM_GLYPH[v.it.style ?? "smooth"] }}×{{ v.it.scale.toFixed(2) }}</span>
          <i class="edge r" @pointerdown="down($event, 'zooms', v.it.id, 'right')" />
        </div>

        <!-- B-roll -->
        <div v-for="v in brollV" :key="v.it.id" class="item broll" :class="{ on: isSel('broll', v.it.id) }"
          :style="{ top: `${brollTop(v.it)}px`, height: `${BROLL_SUB - 2}px`, left: `${x(v.a)}px`, width: `${Math.max(3, x(v.b - v.a))}px` }"
          :title="nameOf(v.it.src)" @pointerdown="down($event, 'broll', v.it.id)" @dblclick="goTo(v.a)">
          <i class="edge l" @pointerdown="down($event, 'broll', v.it.id, 'left')" />
          <span>{{ nameOf(v.it.src) }}</span>
          <i class="edge r" @pointerdown="down($event, 'broll', v.it.id, 'right')" />
        </div>

        <!-- A-roll : la vidéo source, avec ses vignettes -->
        <div v-for="v in arollV" :key="v.c.id" class="clip" :class="{ on: isSel('aroll', v.c.id), ext: !!v.c.src, pause: !!v.c.pause }"
          :style="{ top: `${tops.aroll}px`, height: `${rowH.aroll}px`, left: `${x(v.a)}px`, width: `${x(v.b - v.a)}px` }"
          :title="clipName(v.c)" @pointerdown="down($event, 'aroll', v.c.id)" @dblclick="goTo(v.a)">
          <span v-if="v.c.src">{{ clipName(v.c) }}</span>
          <template v-if="!v.c.pause">
            <i class="edge l" @pointerdown="down($event, 'aroll', v.c.id, 'left')" />
            <i class="edge r" @pointerdown="down($event, 'aroll', v.c.id, 'right')" />
          </template>
        </div>
        <div class="strip" :style="{ top: `${tops.aroll + 4}px` }">
          <span v-for="k in tiles" :key="k.key" class="tile"
            :style="{ left: `${k.left}px`, width: `${k.w}px`, height: `${TILE_H}px`, backgroundImage: `url(${analysis.filmstrip!.url})`, backgroundPosition: k.pos, backgroundSize: tileSize }" />
        </div>
        <!-- le volume d'un clip réglé, au-dessus de ses vignettes -->
        <template v-for="v in arollV" :key="`g-${v.c.id}`">
          <b v-if="v.c.gain_db" class="gain mono" :style="{ top: `${tops.aroll + rowH.aroll - 16}px`, left: `${x(v.b) - 4}px` }">
            {{ v.c.gain_db > 0 ? "+" : "" }}{{ v.c.gain_db }} dB
          </b>
        </template>
        <span v-if="!analysis.filmstrip && analysis.pending" class="pending-media mono" :style="{ top: `${tops.aroll + 18}px`, left: `${scrollX + 8}px` }">
          {{ tr("editing.timeline.thumbsPending") }}
        </span>

        <!-- transitions : au-dessus des plans ; tirer un bord change la durée -->
        <div v-for="f in fxV" :key="`${f.id}-${f.fx}`" class="fx" :class="{ on: isFxSel(f.track, f.id, f.fx) }"
          :style="{ top: `${fxBox(f.track, f.id).top}px`, height: `${fxBox(f.track, f.id).height}px`, left: `${x(f.a)}px`, width: `${Math.max(8, x(f.b - f.a))}px` }"
          :title="`${fxName(f.name)} · ${(f.b - f.a).toFixed(2).replace('.', ',')} s`" @pointerdown="downFx($event, f.track, f.id, f.fx)" @dblclick="goTo(f.a)">
          <i v-if="f.centered || f.fx === 'exit'" class="edge l" @pointerdown="downFx($event, f.track, f.id, f.fx, 'left')" />
          <span v-if="x(f.b - f.a) > 46">{{ fxName(f.name) }}</span>
          <i v-if="f.centered || f.fx === 'enter'" class="edge r" @pointerdown="downFx($event, f.track, f.id, f.fx, 'right')" />
        </div>

        <!-- voix -->
        <canvas ref="canvas" class="wave" :style="{ top: `${tops.voice}px`, left: `${scrollX}px`, width: `${viewW}px`, height: `${rowH.voice}px` }" />

        <!-- coupes en J et L : la poignée du son de chaque raccord, et la zone où le son vient du clip voisin -->
        <template v-for="c in cutsV" :key="`jl-${c.id}`">
          <div v-if="c.d" class="jl-zone" :style="{ top: `${tops.voice}px`, height: `${rowH.voice}px`, left: `${x(c.cut + Math.min(0, c.d))}px`, width: `${x(Math.abs(c.d))}px` }" />
          <i class="jl" :class="{ on: !!c.d }" :style="{ top: `${tops.voice}px`, height: `${rowH.voice}px`, left: `${x(c.cut + c.d)}px` }"
            :title="tr(c.d < 0 ? 'editing.jl.j' : c.d > 0 ? 'editing.jl.l' : 'editing.jl.handle', { dur: Math.abs(c.d).toFixed(2) })"
            @pointerdown="downShift($event, c)" @dblclick="emit('edit', (tl) => { delete tl.aroll.find((k) => k.id === c.id)?.audio_shift; }); emit('commit')" />
        </template>

        <!-- musique et sons -->
        <div v-for="v in musicV" :key="v.it.id" class="item music" :class="{ on: isSel('audio', v.it.id) }"
          :style="{ top: `${tops.music + 2}px`, height: `${rowH.music - 4}px`, left: `${x(v.a)}px`, width: `${Math.max(3, x(v.b - v.a))}px` }"
          :title="`${nameOf(v.it.src)} · ${v.it.gain_db} dB`" @pointerdown="down($event, 'audio', v.it.id)" @dblclick="goTo(v.a)">
          <i class="edge l" @pointerdown="down($event, 'audio', v.it.id, 'left')" />
          <span>{{ nameOf(v.it.src) }}</span>
          <i class="edge r" @pointerdown="down($event, 'audio', v.it.id, 'right')" />
          <svg v-if="isShaped(v.it)" class="env" viewBox="0 0 100 100" preserveAspectRatio="none">
            <polygon v-if="v.it.fade_in" class="fade" :points="`0,0 ${fadeW(v.it, 'fade_in')},0 0,100`" />
            <polygon v-if="v.it.fade_out" class="fade" :points="`100,0 ${100 - fadeW(v.it, 'fade_out')},0 100,100`" />
            <polyline v-if="v.it.keys?.gain_db?.length" class="curve" :points="curvePath(v.it)" vector-effect="non-scaling-stroke" />
          </svg>
          <template v-if="isSel('audio', v.it.id)">
            <i v-for="p in keysIn(v.it)" :key="p.k" class="key" :style="{ left: `${p.x}%`, top: `${p.y}%` }"
              :title="`${p.v > 0 ? '+' : ''}${p.v} dB`" @pointerdown="downKey($event, v.it, p.k)" />
          </template>
        </div>
        <div v-for="v in sfxV" :key="v.it.id" class="item sfx" :class="{ on: isSel('audio', v.it.id) }"
          :style="{ top: `${tops.sfx + 2 + (sfxLanes.lane.get(v.it.id) ?? 0) * SFX_SUB}px`, height: `${SFX_SUB - 2}px`, left: `${x(v.a)}px`, width: `${Math.max(4, x(v.b - v.a))}px` }"
          :title="`${nameOf(v.it.src)} · ${v.it.gain_db} dB`" @pointerdown="down($event, 'audio', v.it.id)" @dblclick="goTo(v.a)">
          <i class="edge l" @pointerdown="down($event, 'audio', v.it.id, 'left')" />
          <span>{{ nameOf(v.it.src) }}</span>
          <i class="edge r" @pointerdown="down($event, 'audio', v.it.id, 'right')" />
          <svg v-if="isShaped(v.it)" class="env" viewBox="0 0 100 100" preserveAspectRatio="none">
            <polygon v-if="v.it.fade_in" class="fade" :points="`0,0 ${fadeW(v.it, 'fade_in')},0 0,100`" />
            <polygon v-if="v.it.fade_out" class="fade" :points="`100,0 ${100 - fadeW(v.it, 'fade_out')},0 100,100`" />
            <polyline v-if="v.it.keys?.gain_db?.length" class="curve" :points="curvePath(v.it)" vector-effect="non-scaling-stroke" />
          </svg>
          <template v-if="isSel('audio', v.it.id)">
            <i v-for="p in keysIn(v.it)" :key="p.k" class="key" :style="{ left: `${p.x}%`, top: `${p.y}%` }"
              :title="`${p.v > 0 ? '+' : ''}${p.v} dB`" @pointerdown="downKey($event, v.it, p.k)" />
          </template>
        </div>

        <canvas ref="soundCanvas" class="wave sounds" :style="{ top: `${tops.music}px`, left: `${scrollX}px`, width: `${viewW}px`, height: `${soundsH}px` }" />

        <!-- plage sélectionnée, tête de lecture -->
        <div v-if="lasso" class="lasso" :style="{ left: `${x(lasso.a)}px`, width: `${x(lasso.b - lasso.a)}px`, top: `${lasso.y0}px`, height: `${lasso.y1 - lasso.y0}px` }" />
        <div v-if="range" class="range" :style="{ left: `${x(range[0])}px`, width: `${x(range[1] - range[0])}px`, top: `${RULER}px`, height: `${height - RULER}px` }" />
        <div v-if="range" class="range-bar" :style="{ left: `${x(range[0])}px`, width: `${x(range[1] - range[0])}px`, height: `${RULER}px` }" />
        <div class="head" :style="{ left: `${x(t)}px`, height: `${height}px` }"><i /></div>
        <div v-if="dropAt" class="drop" :class="{ aroll: dropAt.aroll }" :style="{ left: `${x(dropAt.t)}px`, top: `${RULER}px`, height: `${height - RULER}px` }" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.tl { display: flex; border: 1px solid var(--line); border-radius: 4px; background: #fff; user-select: none; overflow: hidden; }
.tl.blade .content { cursor: crosshair; }
.labels { position: relative; flex-shrink: 0; border-right: 1px solid var(--line); background: var(--bg-soft); }
.corner { border-bottom: 1px solid var(--line); }
.lab { position: absolute; left: 0; right: 0; display: flex; align-items: center; gap: 3px; padding: 0 6px 0 10px; font-size: 11.5px; color: var(--muted); }
.lab span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.ms {
  width: 16px; height: 16px; padding: 0; border: 1px solid var(--line); border-radius: 3px; background: transparent;
  font: 600 9.5px/1 inherit; color: var(--faint); cursor: pointer;
}
.ms.on { background: #D64545; border-color: #D64545; color: #fff; }
.ms.lane-btn { flex: none; font-size: 11px; }
.lane.broll { background-image: repeating-linear-gradient(to bottom, transparent 0 31px, var(--line) 31px 32px); background-size: 100% 30px; background-position: 0 2px; }
.ms.lock { display: none; align-items: center; justify-content: center; flex: none; }
.lab:hover .ms.lock, .ms.lock.on { display: inline-flex; }
.ms.lock.on { background: var(--ink); border-color: var(--ink); }
.rename { flex: 1; min-width: 0; width: 100%; font: inherit; color: var(--ink); border: 1px solid var(--line-strong); border-radius: 3px; padding: 1px 3px; background: #fff; }
/* une piste verrouillée : ses éléments ne se prennent plus (le clic passe au fond : tête de lecture, sélection d'une plage) */
.lock-texts .item.text, .lock-motion .item.motion, .lock-zooms .item.zoom, .lock-broll .item.broll, .lock-aroll .clip, .lock-aroll .jl,
.lock-music .item.music, .lock-sfx .item.sfx { pointer-events: none; opacity: 0.5; }
.lock-texts .lane.texts, .lock-motion .lane.motion, .lock-zooms .lane.zooms, .lock-broll .lane.broll, .lock-aroll .lane.aroll,
.lock-music .lane.music, .lock-sfx .lane.sfx { background-image: repeating-linear-gradient(135deg, transparent 0 6px, rgba(0, 0, 0, 0.035) 6px 7px); }
.ms.solo.on { background: #D9971E; border-color: #D9971E; }
.wave.sounds { z-index: 2; }
.scroller { flex: 1; min-width: 0; overflow-x: auto; overflow-y: hidden; position: relative; }
.content { position: relative; }

.ruler { position: absolute; top: 0; left: 0; width: 100%; border-bottom: 1px solid var(--line); cursor: ew-resize; background: #fff; z-index: 3; }
.tick { position: absolute; bottom: 0; width: 1px; height: 5px; background: var(--dash); }
.tick.major { height: 10px; background: var(--faint); }
.tlabel { position: absolute; top: 2px; font-size: 10px; color: var(--faint); white-space: nowrap; pointer-events: none; }

.lane { position: absolute; left: 0; background: var(--bg-softer); border-radius: 2px; }
.lane.aroll, .lane.voice { background: #F1F1EE; }

.item, .chapter, .clip {
  position: absolute; box-sizing: border-box; overflow: hidden; white-space: nowrap; cursor: grab;
  display: flex; align-items: center; gap: 4px; font-size: 10.5px; border-radius: 3px; z-index: 1;
}
.item span, .chapter span { overflow: hidden; text-overflow: ellipsis; padding: 0 6px; pointer-events: none; }
.item small { font-size: 9.5px; opacity: .8; padding-right: 6px; pointer-events: none; }
.item.on, .clip.on, .chapter.on { outline: 2px solid var(--red); outline-offset: -1px; z-index: 2; }

.chapter { border-left: 2px solid var(--ink-3); color: var(--ink-3); font-weight: 600; background: transparent; border-radius: 0; }
.ghost {
  position: absolute; box-sizing: border-box; overflow: hidden; white-space: nowrap; display: flex; align-items: center;
  font-size: 10.5px; border: 1.5px dashed var(--c); border-radius: 3px; background: color-mix(in srgb, var(--c) 8%, transparent);
  color: color-mix(in srgb, var(--c) 70%, #000); cursor: grab; z-index: 1;
}
.ghost.off { border-color: var(--line-strong); color: var(--off); background: transparent; }
.ghost.on { border-style: solid; outline: 2px solid var(--red); outline-offset: -1px; z-index: 2; }
.ghost .edge:hover { background: color-mix(in srgb, var(--c) 35%, transparent); }
.ghost span { overflow: hidden; text-overflow: ellipsis; padding: 0 6px; pointer-events: none; }
.item.text { background: #F4E9C8; color: var(--ink); font-family: "Ink Free", "Bradley Hand", "Segoe Print", cursive; font-size: 12px; border: 1px solid #D8C68E; }
.item.text.empty { color: var(--faint); font-style: italic; }
.item.motion { background: #7C5CE0; color: #fff; font-weight: 600; }
.item.motion.pending { background: repeating-linear-gradient(135deg, #9C84EA 0 6px, #8A70E5 6px 12px); }
.item.zoom { background: #E8B02F; color: var(--ink); font-weight: 600; }
/* la forme du zoom : net (plus sombre), lent (une rampe qui monte jusqu'au bout) */
.item.zoom.cut { background: #D9971E; }
.item.zoom.slow { background: linear-gradient(90deg, #F6DFA6, #E8B02F); }
.item.broll { background: #3B82C4; color: #fff; }
.item.music { background: #2F9E83; color: #fff; }
.env { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.env .fade { fill: rgba(0, 0, 0, .38); }
.env .curve { fill: none; stroke: #fff; stroke-width: 1.5; opacity: .95; }
.key {
  position: absolute; width: 9px; height: 9px; margin: -4.5px 0 0 -4.5px; box-sizing: border-box; border-radius: 50%;
  background: #fff; border: 1.5px solid var(--ink); cursor: grab; z-index: 3;
}
.item.sfx { background: #D9663B; color: #fff; }
.clip { background: #2B2C2E; border-right: 1px solid #fff; }
/* sélectionné, le clip passe au-dessus des vignettes : il ne garde que son contour pour ne pas les masquer */
.clip.on { background: transparent; }
/* un clip inséré d'un autre média (extrait, archive) : sans vignettes, avec son nom */
.clip.ext { background: repeating-linear-gradient(135deg, #8A4FBF 0 8px, #7D45B0 8px 16px); color: #fff; }
.clip.ext span { overflow: hidden; text-overflow: ellipsis; padding: 0 8px; pointer-events: none; font-weight: 600; }
.gain { position: absolute; transform: translateX(-100%); z-index: 2; white-space: nowrap; font-size: 9.5px; font-weight: 600; color: #fff;
  background: rgba(0, 0, 0, .55); border-radius: 2px; padding: 0 4px; pointer-events: none; }
.clip.ext.on { background: repeating-linear-gradient(135deg, #8A4FBF 0 8px, #7D45B0 8px 16px); }
/* une pause sous un motion plein écran : la voix s'arrête, l'image est noire */
.clip.pause, .clip.pause.on { background: repeating-linear-gradient(135deg, #1B1B1D 0 8px, #2A2140 8px 16px); color: #C9BBF5; }
.strip { position: absolute; left: 0; height: 0; pointer-events: none; z-index: 1; }
.tile { position: absolute; top: 0; background-repeat: no-repeat; opacity: .92; }
.pending-media { position: absolute; font-size: 10.5px; color: var(--off); z-index: 2; pointer-events: none; }
.wave { position: absolute; pointer-events: none; }
.jl { position: absolute; width: 9px; margin-left: -4.5px; cursor: ew-resize; z-index: 3; }
.jl::after { content: ""; position: absolute; top: 3px; bottom: 3px; left: 4px; width: 1px; background: rgba(0, 0, 0, .28); }
.jl:hover::after, .jl.on::after { top: 0; bottom: 0; left: 3px; width: 3px; border-radius: 1px; background: #8A4FBF; }
.jl-zone { position: absolute; background: rgba(138, 79, 191, .16); border-top: 2px solid #8A4FBF; pointer-events: none; z-index: 2; }

/* une transition : un bloc hachuré sur la moitié basse de sa piste */
.fx {
  position: absolute; z-index: 4; display: flex; align-items: center; justify-content: center; overflow: hidden;
  border: 1px solid rgba(29, 30, 32, .55); border-radius: 3px; cursor: pointer; color: #1d1e20;
  background: repeating-linear-gradient(135deg, #F4F1E8 0 5px, #DCD6C6 5px 10px);
  font-size: 10.5px; font-weight: 600; white-space: nowrap;
}
.fx span { padding: 0 6px; overflow: hidden; text-overflow: ellipsis; pointer-events: none; }
.fx.on { border-color: var(--red); box-shadow: 0 0 0 1.5px var(--red); }
.edge { position: absolute; top: 0; bottom: 0; width: 6px; cursor: ew-resize; z-index: 3; }
/* comme dans Filmora : [ rogne le début du clip sous la souris, ] sa fin (entre deux clips collés, on voit lequel) */
.edge.l {
  left: 0;
  cursor: url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='24' height='24' fill='none' stroke-linecap='round' stroke-linejoin='round'><path d='M16 4H12V20H16M8 12H2M4 10L2 12L4 14' stroke='white' stroke-width='4'/><path d='M16 4H12V20H16M8 12H2M4 10L2 12L4 14' stroke='black' stroke-width='2'/></svg>") 12 12, w-resize;
}
.edge.r {
  right: 0;
  cursor: url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='24' height='24' fill='none' stroke-linecap='round' stroke-linejoin='round'><path d='M8 4H12V20H8M16 12H22M20 10L22 12L20 14' stroke='white' stroke-width='4'/><path d='M8 4H12V20H8M16 12H22M20 10L22 12L20 14' stroke='black' stroke-width='2'/></svg>") 12 12, e-resize;
}
.blade .edge { cursor: crosshair; }
.clip .edge:hover, .item .edge:hover { background: rgba(229, 72, 77, .5); }

.lasso { position: absolute; background: rgba(40, 110, 220, .10); border: 1px solid rgba(40, 110, 220, .7); pointer-events: none; z-index: 4; }
.range { position: absolute; background: rgba(229, 72, 77, .08); border-left: 1px solid var(--red); border-right: 1px solid var(--red); pointer-events: none; z-index: 2; }
.range-bar { position: absolute; top: 0; background: rgba(229, 72, 77, .25); pointer-events: none; z-index: 4; }
.drop { position: absolute; width: 2px; margin-left: -1px; background: #3B82C4; pointer-events: none; z-index: 6; }
.drop.aroll { width: 3px; background: #8A4FBF; }
.head { position: absolute; top: 0; width: 1px; margin-left: -0.5px; background: var(--red); pointer-events: none; z-index: 5; }
.head i { position: absolute; top: 0; left: -5px; width: 11px; height: 10px; background: var(--red); clip-path: polygon(0 0, 100% 0, 50% 100%); }
</style>
