<script setup lang="ts">
/**
 * L'aperçu du montage au temps de la tête de lecture : la vidéo source (clips de l'A-roll bout à bout)
 * avec ses zooms, le B-roll par-dessus, le motion design (composition HyperFrames pilotée image par
 * image), les textes écrits à la main (qu'on déplace à la souris), et les sons. C'est une prévisualisation :
 * le rendu final se fait dans Resolve.
 * Un beat du storyboard pas encore fait s'affiche en slide, à sa place à l'écran, sa consigne modifiable sur place ;
 * un zoom ou un B-roll vidéo pas encore posé se voit déjà tel qu'il sera (avec une étiquette).
 */
import { computed, onBeforeUnmount, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import type { Fx } from "../../../lib/transitions";
import { domToCanvas } from "modern-screenshot";
import { mmss } from "../../../lib/format";
import type { Playlist } from "../derush/usePlaylist";
import SlideFrame from "../shorts/SlideFrame.vue";
import { fxFrame, layersAt } from "../../../lib/transitions";
import LayerVideo from "./LayerVideo.vue";
import { releaseMedia } from "../../../lib/media";
import {
  type ArollClip, clipStarts, soundStarts, isImage, slideImage, tcd, TEXT_BORDER, TEXT_FADE, TEXT_FONT, type AnimState, type Beat, type MontageView, type TextNote, type Timeline, type Visual, zoomAmount, soundLevel,
  type Bus, BUSES, busLevel, type MixState, type Placement, placeStyle, type Color, gradeOf,
} from "./types";

const props = defineProps<{
  player: Playlist; tl: Timeline; view: MontageView;
  /** les beats du storyboard sans animation, montrés en slide */
  beats?: Beat[];
  /** « Créer l'animation » sur la slide (absent : pas de bouton), et l'état de chaque création */
  create?: boolean;
  anims?: Record<string, AnimState>;
  /** les médias des B-roll (leur adresse) */
  visuals?: Visual[];
  /** le texte sélectionné (toujours visible, contour en pointillés), et si on peut déplacer les textes */
  textSel?: string | null; editable?: boolean;
  /** muet et solo des tranches (voix, musique, sons) : à l'écoute seulement */
  mix?: MixState;
}>();
const emit = defineEmits<{
  create: [string]; stop: [string]; remove: [string]; report: []; pick: [string, string];
  /** la consigne d'un beat réécrite sur sa slide */
  show: [string, string];
  /** un texte cliqué, puis déplacé (son centre, en fraction de l'image) */
  pickText: [string]; moveText: [string, number, number];
}>();
const live = (id: string) => ["queued", "running"].includes(props.anims?.[id]?.status ?? "");
const { t: tr } = useI18n();
const route = useRoute();
const shortName = (name: string) => name.replace(/\.[^.]+$/, "");
async function copySearch(b: Beat) {
  await navigator.clipboard.writeText(b.search || b.show);
}

const el = ref<HTMLVideoElement | null>(null);
onMounted(() => { props.player.video.value = el.value; });
onBeforeUnmount(() => { props.player.video.value = null; releaseMedia(el.value); });

const t = computed(() => props.player.t.value);
const playing = computed(() => props.player.playing.value);
const step = (s: number) => props.player.seek(Math.max(0, Math.min(t.value + s, props.player.total.value)));

// --- le son passe par Web Audio, un gain par lecteur (l'A-roll, chaque son) : le volume d'un lecteur plafonne à
// 0 dB, alors que le rendu applique aussi les gains positifs. Branché à la première lecture (le navigateur
// n'accepte le son qu'après un geste)
// Le graphe : chaque lecteur → son gain → sa tranche (voix, musique, sons : muet et solo) → la sortie générale,
// d'où partent le haut-parleur et le vumètre.
let ctx: AudioContext | null = null;
let graph: { buses: Record<Bus, GainNode>; meters: AnalyserNode[] } | null = null;
function audioGraph() {
  if (graph && ctx) return graph;
  ctx = new AudioContext();
  const master = ctx.createGain(), split = ctx.createChannelSplitter(2);
  master.connect(ctx.destination);
  master.connect(split);
  const meters = [0, 1].map((ch) => {
    const a = ctx!.createAnalyser();
    a.fftSize = 2048;
    split.connect(a, ch);
    return a;
  });
  const buses = Object.fromEntries(BUSES.map((b) => {
    const g = ctx!.createGain();
    g.gain.value = busLevel(props.mix, b);
    g.connect(master);
    return [b, g];
  })) as Record<Bus, GainNode>;
  return (graph = { buses, meters });
}
const wires = new WeakMap<HTMLMediaElement, GainNode>();
function setGain(m: HTMLMediaElement, linear: number, bus: Bus) {
  let gain = wires.get(m);
  if (!gain && playing.value) {
    try {
      const g = audioGraph();
      gain = ctx!.createGain();
      ctx!.createMediaElementSource(m).connect(gain).connect(g.buses[bus]);
      wires.set(m, gain);
    } catch { gain = undefined; /* sans Web Audio : le volume reste plafonné à 0 dB */ }
  }
  if (gain && ctx) {
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    gain.gain.value = linear;
  } else m.volume = Math.min(1, linear * busLevel(props.mix, bus));
}
watch(() => props.mix, () => {
  for (const b of BUSES) if (graph) graph.buses[b].gain.value = busLevel(props.mix, b);
}, { deep: true });

// --- vumètre : la crête de la sortie générale, gauche et droite, en dB. Au-dessus de 0 dB l'aperçu sature (le rendu,
// lui, retient les crêtes et ramène le niveau moyen à −14 LUFS)
const METER_FLOOR = -48, METER_TOP = 6;
const meter = ref<[number, number]>([METER_FLOOR, METER_FLOOR]);
const clipped = ref(false);
let meterRaf = 0, clipAt = 0;
const meterBuf = new Float32Array(2048);
function readMeter() {
  meterRaf = 0;
  if (!graph) return;
  const now = performance.now();
  const next = graph.meters.map((a, ch) => {
    a.getFloatTimeDomainData(meterBuf);
    let peak = 0;
    for (let i = 0; i < meterBuf.length; i++) peak = Math.max(peak, Math.abs(meterBuf[i]));
    const db = peak > 0 ? 20 * Math.log10(peak) : METER_FLOOR;
    if (db > 0) clipAt = now;
    // retombe doucement : une crête reste lisible
    return Math.max(METER_FLOOR, db, meter.value[ch] - 0.8);
  }) as [number, number];
  meter.value = next;
  clipped.value = now - clipAt < 1500;
  if (playing.value || next.some((v) => v > METER_FLOOR)) meterRaf = requestAnimationFrame(readMeter);
}
watch(playing, (on) => { if (on && !meterRaf) meterRaf = requestAnimationFrame(readMeter); });
onUnmounted(() => cancelAnimationFrame(meterRaf));
const meterWidth = (db: number) => `${Math.max(0, Math.min(1, (db - METER_FLOOR) / (METER_TOP - METER_FLOOR))) * 100}%`;
/** Un lecteur qu'on abandonne : débranché du mixage, puis libéré. */
function unwire(m: HTMLMediaElement | null | undefined) {
  if (m) wires.get(m)?.disconnect();
  releaseMedia(m);
}

// le volume de l'A-roll : celui du clip sous la tête de lecture
const arollGain = computed(() => {
  const starts = clipStarts(props.tl);
  const i = starts.findLastIndex((s) => s <= t.value);
  return props.tl.aroll[i]?.gain_db ?? 0;
});
// --- coupes en J et L : autour d'un raccord décalé (`audio_shift`), le son vient du clip voisin de celui de l'image.
// Le lecteur principal se tait et un second lecteur, sans image, joue le son du voisin dans la marge de son média
const mediaOf = (c: ArollClip) => clipUrl(c);
const voiceOver = computed(() => {
  const starts = clipStarts(props.tl), sounds = soundStarts(props.tl);
  const v = starts.findLastIndex((s) => s <= t.value), k = sounds.findLastIndex((s) => s <= t.value);
  const c = props.tl.aroll[k];
  return c && k !== v ? { url: mediaOf(c), time: c.in + t.value - starts[k], gain: c.gain_db ?? 0 } : null;
});
/** le prochain raccord décalé, dans les 3 s : son lecteur est chargé et placé d'avance, pour démarrer sans trou */
const voiceNext = computed(() => {
  const starts = clipStarts(props.tl);
  for (let i = 1; i < props.tl.aroll.length; i++) {
    const d = props.tl.aroll[i].audio_shift ?? 0, at = starts[i] + Math.min(0, d);
    if (!d || at <= t.value || at - t.value > 3) continue;
    // en J, le clip qui arrive, pris avant son entrée ; en L, celui qui part, pris à sa sortie
    const c = props.tl.aroll[d < 0 ? i : i - 1];
    return { url: mediaOf(c), time: d < 0 ? c.in + d : c.out, gain: c.gain_db ?? 0 };
  }
  return null;
});
let over: HTMLAudioElement | null = null;
watch([t, playing], () => {
  const now = voiceOver.value, want = now ?? (playing.value ? voiceNext.value : null);
  if (!want?.url) {
    if (over && !over.paused) over.pause();
    return;
  }
  if (!over || over.src !== new URL(want.url, location.href).href) {
    unwire(over);
    over = new Audio(want.url);
    over.preload = "auto";
  }
  if (now && playing.value) {
    setGain(over, 10 ** (now.gain / 20), "voice");
    if (Math.abs(over.currentTime - now.time) > 0.12) over.currentTime = now.time;
    if (over.paused) over.play().catch(() => {});
  } else {
    if (!over.paused) over.pause();
    if (Math.abs(over.currentTime - want.time) > 0.05) over.currentTime = want.time;
  }
});
onUnmounted(() => { unwire(over); over = null; });

/** ce que le lecteur principal fait entendre : le volume de son clip, rien quand le son vient d'un clip voisin */
const mainLevel = computed(() => (voiceOver.value ? 0 : 10 ** (arollGain.value / 20)));
watch([mainLevel, playing], () => { if (el.value) setGain(el.value, mainLevel.value, "voice"); }, { immediate: true });
// sans Web Audio, le muet de la voix passe par le volume du lecteur
watch(() => props.mix, () => { if (el.value && !wires.has(el.value)) setGain(el.value, mainLevel.value, "voice"); }, { deep: true });
onUnmounted(() => { ctx?.close().catch(() => {}); });

// --- zoom de l'A-roll (sa courbe selon son style, comme à l'export)
// les beats du storyboard qui sont faits sans animation : vus tels qu'ils seront posés
const beatAt = (type: Beat["type"]) => props.beats?.find((b) => b.type === type && t.value >= b.at && t.value < b.at + b.dur
  && (type !== "broll" || (!!b.src && !isImage(b.src))));
const zoomBeat = computed(() => beatAt("zoom") ?? null);
const brollBeat = computed(() => beatAt("broll") ?? null);
const mediaUrl = (src: string) => props.view.proxy?.urls[`m:${src}`] ?? props.view.media[src]?.url ?? props.visuals?.find((v) => v.src === src)?.url ?? "";

const zoom = computed(() => {
  const zb = zoomBeat.value;
  const z = props.tl.zooms.find((k) => t.value >= k.at && t.value < k.at + k.dur)
    ?? (zb?.zoom ? { at: zb.at, dur: zb.dur, ...zb.zoom } : null);
  if (!z) return { s: 1, x: 0, y: 0 };
  const e = zoomAmount(z, t.value);
  return { s: 1 + (z.scale - 1) * e, x: z.x * e, y: z.y * e };
});
const videoStyle = computed(() => ({
  transform: `translate(${-zoom.value.x * 100}%, ${-zoom.value.y * 100}%) scale(${zoom.value.s})`,
}));

// --- transitions de l'A-roll : un second lecteur joue l'autre côté de la coupe (avant la coupe, le clip qui
// arrive ; après, la fin prolongée de celui qui part). Mêmes bornes qu'au rendu (render.segments) : centrée sur
// la coupe ; un côté sans assez de marge (un clip inséré utilisé en entier) tient son image de bord.
// la voix traitée : la copie du média (même image, son traité) quand elle est prête
// l'aperçu léger : sa copie en petite taille quand elle est prête (faite à partir de la voix traitée s'il y en a une)
function clipUrl(c: ArollClip) {
  return props.view.proxy?.urls[`a:${c.src ?? ""}`] ?? props.view.voice?.urls[c.src ?? ""]
    ?? (c.src ? props.view.media[c.src]?.url : props.view.source?.url) ?? "";
}
const clipLength = (c: ArollClip) => (c.src ? props.view.media[c.src]?.duration ?? c.out : props.view.source?.duration ?? Infinity);
const cuts = computed(() => {
  const starts = clipStarts(props.tl);
  return props.tl.aroll.flatMap((cur, i) => {
    const prev = props.tl.aroll[i - 1], tr = cur.transition;
    if (!prev || !tr) return [];
    const half = Math.min(tr.dur / 2, (prev.out - prev.in) / 2, (cur.out - cur.in) / 2);
    return half > 0.02 ? [{ fx: tr.fx, at: starts[i], half, prev, cur }] : [];
  });
});
// une image avant la fin : la dernière qu'un lecteur sait afficher
const FRAME = 1 / 30;
const arollFx = computed(() => {
  const c = cuts.value.find((x) => Math.abs(t.value - x.at) < x.half);
  if (!c) return null;
  const f = fxFrame(c.fx, (t.value - (c.at - c.half)) / (2 * c.half), "pair");
  const before = t.value < c.at;
  // l'autre côté : le clip qui arrive (avant son début, sa première image), ou celui qui part (après sa fin, la dernière)
  const want = before ? c.cur.in + (t.value - c.at) : c.prev.out + (t.value - c.at);
  const last = clipLength(c.prev) - FRAME;
  const time = before ? Math.max(0, want) : Math.min(last, want);
  // A dessous, l'aplat, B dessus
  return {
    main: { ...(before ? f.a : f.b), zIndex: before ? 1 : 3 },
    ghost: { ...(before ? f.b : f.a), zIndex: before ? 3 : 1 },
    veil: f.veil ? { ...f.veil, zIndex: 2 } : null,
    url: clipUrl(before ? c.cur : c.prev), time, held: time !== want,
  };
});
// --- couleur : chaque correction visible devient un filtre SVG (même calcul qu'au rendu : types.ts gradeOf), que le
// lecteur porte en plus du style de sa transition
const clipNow = computed(() => {
  const starts = clipStarts(props.tl);
  return props.tl.aroll[starts.findLastIndex((s) => s <= t.value)] ?? null;
});
/** l'autre côté de la transition en cours : le clip qui arrive avant la coupe, celui qui part après */
const clipOther = computed(() => {
  const c = cuts.value.find((x) => Math.abs(t.value - x.at) < x.half);
  return c ? (t.value < c.at ? c.cur : c.prev) : null;
});
function graded(style: Record<string, string | number> | null | undefined, color?: Color): Record<string, string | number> {
  const g = gradeOf(color);
  if (!g) return style ?? {};
  // devant un éventuel filtre de la transition (un flou) : la couleur d'abord
  return { ...style, filter: `url(#${g.id})${style?.filter ? ` ${style.filter}` : ""}` };
}
const grades = computed(() => {
  const all = [clipNow.value?.color, clipOther.value?.color, ...brollLayers.value.map((l) => l.box.color)]
    .map((c) => gradeOf(c)).filter((g): g is NonNullable<ReturnType<typeof gradeOf>> => !!g);
  return [...new Map(all.map((g) => [g.id, g])).values()];
});

// hors transition, le second lecteur attend déjà au début de la prochaine
const ghost = computed(() => {
  if (arollFx.value) return { url: arollFx.value.url, time: arollFx.value.time };
  const next = cuts.value.find((x) => x.at - x.half > t.value);
  return next ? { url: clipUrl(next.cur), time: Math.max(0, next.cur.in - next.half) } : null;
});

// --- B-roll : les plans visibles à t, avec leurs transitions (deux à la fois pendant un enchaînement)
const brolls = computed(() => {
  const items: (Placement & { color?: Color; speed?: number; lane?: number; id: string; at: number; len: number; enter?: Fx | null; exit?: Fx | null; src: string; in: number })[] =
    props.tl.broll.map((b) => ({ id: b.id, at: b.at, len: b.out - b.in, enter: b.enter, exit: b.exit, src: b.src, in: b.in, lane: b.lane ?? 0,
      scale: b.scale, x: b.x, y: b.y, opacity: b.opacity, color: b.color, speed: b.speed }));
  const bb = brollBeat.value;
  // un beat pas encore posé, s'il n'y a rien d'autre
  if (bb && !items.some((b) => t.value >= b.at && t.value < b.at + b.len)) {
    items.push({ id: `beat-${bb.id}`, at: bb.at, len: bb.dur, enter: bb.enter, exit: bb.exit, src: bb.src!, in: bb.start ?? 0 });
  }
  return items;
});
// piste par piste, de bas en haut : les enchaînements se font dans une piste, une piste plus haute passe par-dessus
const brollLayers = computed(() => [...new Set(brolls.value.map((b) => b.lane ?? 0))].sort((a, b) => a - b)
  .flatMap((lane) => layersAt(brolls.value.filter((b) => (b.lane ?? 0) === lane), t.value)).map((l) => {
  const b = brolls.value.find((x) => x.id === l.id)!;
  // sa taille, sa place et son opacité, à l'intérieur du calque que les transitions animent
  return { ...l, url: mediaUrl(b.src), time: b.in + l.local * (b.speed ?? 1), place: placeStyle(b), box: b };
}));

// --- motion design
const stage = ref<HTMLElement>();
const stageW = ref(640);
/** Le format de la scène : celui de la vidéo source (debout pour un short ouvert dans le monteur). */
const frame = computed(() => ({ w: props.view.source?.width || 1920, h: props.view.source?.height || 1080 }));
const stageStyle = computed(() => ({
  aspectRatio: `${frame.value.w} / ${frame.value.h}`,
  // debout, la scène est bornée par la hauteur de l'écran, pas par la largeur de la colonne
  ...(frame.value.h > frame.value.w ? { width: `min(100%, calc(68vh * ${frame.value.w} / ${frame.value.h}))`, margin: "0 auto" } : {}),
}));
const ro = new ResizeObserver(([e]) => { stageW.value = e.contentRect.width; });
onMounted(() => stage.value && ro.observe(stage.value));
onUnmounted(() => ro.disconnect());
// les compositions visibles à t, avec leurs transitions
const motionLayers = computed(() => layersAt(
  props.tl.motion.filter((m) => props.view.motions[m.id]?.html).map((m) => ({ id: m.id, at: m.at, len: m.dur, enter: m.enter, exit: m.exit })),
  t.value,
).map((l) => {
  const m = props.tl.motion.find((x) => x.id === l.id)!;
  return { ...l, slide: { id: m.id, start: m.at, end: m.at + m.dur, title: m.title, kind: m.kind, idea: m.idea, why: "", discarded: false,
    url: props.view.motions[m.id]!.html! } };
}));
const motion = computed(() => motionLayers.value[0] ?? null);
const motionPending = computed(() => {
  const m = props.tl.motion.find((k) => t.value >= k.at && t.value < k.at + k.dur);
  return m && !props.view.motions[m.id]?.html ? m : null;
});

// --- textes écrits à la main : la police, la taille et le contour du rendu, à l'échelle de l'aperçu
const texts = computed(() => props.tl.texts
  .filter((x) => t.value >= x.at && t.value < x.at + x.dur && (x.text.trim() || x.id === props.textSel))
  .map((x) => {
    const sel = x.id === props.textSel, size = x.size * stageW.value * frame.value.h / frame.value.w;
    const fade = Math.min(TEXT_FADE, x.dur / 3);
    const k = Math.max(0, Math.min(1, (t.value - x.at) / fade, (x.at + x.dur - t.value) / fade));
    return {
      x, sel, style: {
        left: `${x.x * 100}%`, top: `${x.y * 100}%`, transform: `translate(-50%, -50%) rotate(${x.angle}deg)`,
        fontFamily: TEXT_FONT, fontSize: `${size}px`, color: x.color, WebkitTextStroke: `${2 * TEXT_BORDER * size}px #000`,
        // pendant qu'on le règle, le texte reste entier même au bord de son fondu
        opacity: sel ? 1 : k,
      },
    };
  }));
let textDrag: { id: string; dx: number; dy: number; x0: number; y0: number; moved: boolean } | null = null;
function downText(e: PointerEvent, x: TextNote) {
  if (e.button !== 0) return;
  e.stopPropagation();
  emit("pickText", x.id);
  if (!props.editable || !stage.value) return;
  const r = stage.value.getBoundingClientRect();
  textDrag = { id: x.id, dx: (e.clientX - r.left) / r.width - x.x, dy: (e.clientY - r.top) / r.height - x.y, x0: e.clientX, y0: e.clientY, moved: false };
  (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
}
function moveText(e: PointerEvent) {
  const d = textDrag;
  if (!d || !stage.value) return;
  if (!d.moved && Math.hypot(e.clientX - d.x0, e.clientY - d.y0) < 3) return;
  d.moved = true;
  const r = stage.value.getBoundingClientRect();
  const fit = (v: number) => Math.round(Math.max(0, Math.min(1, v)) * 1000) / 1000;
  emit("moveText", d.id, fit((e.clientX - r.left) / r.width - d.dx), fit((e.clientY - r.top) / r.height - d.dy));
}

// --- sons : un lecteur par son en cours
const players = new Map<string, HTMLAudioElement>();
watch([t, playing], () => {
  const active = new Set<string>();
  if (playing.value) {
    for (const s of props.tl.audio) {
      if (t.value < s.at || t.value >= s.at + s.out - s.in) continue;
      const url = props.view.media[s.src]?.url;
      if (!url) continue;
      active.add(s.id);
      let a = players.get(s.id);
      // a.src est absolue et encodée (espaces → %20) : on compare avec l'adresse résolue de la même façon
      if (!a || a.src !== new URL(url, location.href).href) {
        unwire(a);
        a = new Audio(url);
        players.set(s.id, a);
      }
      // le volume du son à cet instant : sa courbe et ses fondus compris
      setGain(a, soundLevel(s, t.value), s.role === "music" ? "music" : "sfx");
      const want = s.in + (t.value - s.at);
      if (Math.abs(a.currentTime - want) > 0.3) a.currentTime = want;
      if (a.paused) a.play().catch(() => {});
    }
  }
  for (const [id, a] of players) if (!active.has(id)) { unwire(a); players.delete(id); }
});
onUnmounted(() => { for (const a of players.values()) unwire(a); players.clear(); });

// un beat posé dont l'animation n'est pas écrite reste une slide, qu'on peut relancer ; un zoom ou un B-roll
// vidéo se voit déjà, une étiquette dit qu'il reste à poser
const beat = computed(() => (motion.value ? null
  : props.beats?.find((b) => t.value >= b.at && t.value < b.at + b.dur && b.type !== "zoom"
    && !(b.type === "broll" && b.src && !isImage(b.src))) ?? null));
const toPlace = computed(() => [zoomBeat.value, brollBeat.value].filter((b): b is Beat => !!b));

function slideKind(b: Beat) {
  if (b.type === "transition") return tr("editing.storyboard.types.transition");
  if (b.type === "broll") return `${tr("editing.storyboard.types.broll")} · ${b.src ? tr(`editing.storyboard.places.${b.place}`) : tr("editing.storyboard.broll.missing")}`;
  return `${tr(`editing.storyboard.kinds.${b.kind}`)} · ${tr(`editing.storyboard.places.${b.place}`)}`;
}
const chapter = computed(() => [...props.tl.markers].reverse().find((m) => m.kind === "chapter" && m.t <= t.value)?.text ?? "");

/**
 * L'image de l'aperçu telle qu'on la voit, en JPEG (data URL) : l'A-roll zoomé, le B-roll, le motion,
 * puis les slides des beats et les étiquettes. Les vidéos sont dessinées à la main (cadrage et zoom
 * exacts), le motion (iframe de même origine) et les slides passent par modern-screenshot.
 */
async function capture(W = 1280): Promise<string | null> {
  const box = stage.value;
  if (!box) return null;
  const H = Math.round((W * 9) / 16);
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const g = canvas.getContext("2d")!;
  g.fillStyle = "#1d1e20";
  g.fillRect(0, 0, W, H);
  const a = el.value;
  if (a && a.readyState >= 2 && a.videoWidth) {
    // comme le CSS : translate(-x, -y) scale(s) autour du centre, vidéo en contain
    const z = zoom.value, k = Math.min(W / a.videoWidth, H / a.videoHeight);
    const w = a.videoWidth * k, h = a.videoHeight * k;
    g.save();
    const grade = gradeOf(clipNow.value?.color);
    if (grade) g.filter = `url(#${grade.id})`;
    g.translate(W / 2 - z.x * W, H / 2 - z.y * H);
    g.scale(z.s, z.s);
    g.translate(-W / 2, -H / 2);
    g.drawImage(a, (W - w) / 2, (H - h) / 2, w, h);
    g.restore();
  }
  for (const b of box.querySelectorAll<HTMLVideoElement>("video.broll")) {
    if (b.readyState < 2 || !b.videoWidth) continue;
    // en cover, puis à sa taille, à sa place et à son opacité
    const k = Math.max(W / b.videoWidth, H / b.videoHeight), w = W / k, h = H / k;
    const num = (v: string | undefined, d: number) => (v === undefined ? d : Number(v));
    const s = num(b.dataset.scale, 1), dx = num(b.dataset.x, 0) * W, dy = num(b.dataset.y, 0) * H;
    g.save();
    if (b.dataset.grade) g.filter = `url(#${b.dataset.grade})`;
    g.globalAlpha = num(b.dataset.opacity, 1);
    g.drawImage(b, (b.videoWidth - w) / 2, (b.videoHeight - h) / 2, w, h, W / 2 + dx - (W * s) / 2, H / 2 + dy - (H * s) / 2, W * s, H * s);
    g.restore();
  }
  for (const f of box.querySelectorAll("iframe")) {
    const doc = f.contentDocument;
    if (!doc?.documentElement) continue;
    const m = await domToCanvas(doc.documentElement, { width: frame.value.w, height: frame.value.h }).catch(() => null);
    if (m) g.drawImage(m, 0, 0, W, H);
  }
  // les calques un par un, sans les boutons : capturer tout l'aperçu attendrait le chargement de ses vidéos
  const at = box.getBoundingClientRect(), k = W / at.width;
  const layers = [...box.children].filter((n): n is HTMLElement => n instanceof HTMLElement
    && !(n instanceof HTMLVideoElement || n instanceof HTMLIFrameElement) && !n.classList.contains("pbar")
    && !n.classList.contains("layer") && !!n.offsetWidth);
  for (const n of layers) {
    const r = n.getBoundingClientRect();
    const c = await domToCanvas(n, { scale: k, filter: (x) => !(x instanceof HTMLButtonElement || (x instanceof HTMLElement && x.classList.contains("s-acts"))) }).catch(() => null);
    if (c) g.drawImage(c, (r.left - at.left) * k, (r.top - at.top) * k, r.width * k, r.height * k);
  }
  return canvas.toDataURL("image/jpeg", 0.85);
}
defineExpose({ capture });
</script>

<template>
  <div class="preview">
    <svg class="grades" width="0" height="0" aria-hidden="true">
      <filter v-for="g in grades" :id="g.id" :key="g.id" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">
        <feComponentTransfer>
          <feFuncR type="linear" :slope="g.slopes[0]" :intercept="g.offset" />
          <feFuncG type="linear" :slope="g.slopes[1]" :intercept="g.offset" />
          <feFuncB type="linear" :slope="g.slopes[2]" :intercept="g.offset" />
        </feComponentTransfer>
        <feColorMatrix type="matrix" :values="g.matrix" />
      </filter>
    </svg>
    <div ref="stage" class="stage hatch-dark" :style="stageStyle">
      <div class="aroll-box layer" :style="videoStyle" @click="player.toggle()">
        <video ref="el" class="aroll" preload="auto" playsinline :style="graded(arollFx?.main, clipNow?.color)" />
        <div v-if="arollFx?.veil" class="veil" :style="arollFx.veil" />
        <LayerVideo v-if="ghost" class="aroll ghost" :class="{ idle: !arollFx }" :src="ghost.url"
          :time="ghost.time" :playing="playing && !!arollFx && !arollFx.held" :style="graded(arollFx?.ghost, clipOther?.color)" />
      </div>
      <template v-for="l in brollLayers" :key="l.id">
        <div v-if="l.veil && !l.over" class="veil layer" :style="l.veil" />
        <div class="layer placed" :style="l.style">
          <LayerVideo class="broll" :src="l.url" :time="l.time" :playing="playing" :rate="l.box.speed ?? 1" :style="graded(l.place, l.box.color)"
            :data-grade="gradeOf(l.box.color)?.id"
            :data-scale="l.box.scale" :data-x="l.box.x" :data-y="l.box.y" :data-opacity="l.box.opacity" />
        </div>
        <div v-if="l.veil && l.over" class="veil layer" :style="l.veil" />
      </template>
      <template v-for="l in motionLayers" :key="l.slide.url">
        <div v-if="l.veil && !l.over" class="veil layer" :style="l.veil" />
        <div class="mlayer layer" :style="l.style">
          <SlideFrame :slide="l.slide" :local="l.local" format="youtube" :scale="stageW / 1920" :visible="true" />
        </div>
        <div v-if="l.veil && l.over" class="veil layer" :style="l.veil" />
      </template>
      <div v-if="motionPending && !beat" class="pending">
        <span class="kind mono">motion · {{ motionPending.kind || tr("editing.preview.toWrite") }}</span>
        <span class="what">{{ motionPending.title }}</span>
      </div>
      <!-- un B-roll sans média : une carte en coin, qui laisse voir l'A-roll, pour le choisir ou le chercher -->
      <div v-if="beat?.type === 'broll' && !beat.src" class="slide find broll" :class="{ off: !beat.on }">
        <button v-if="create" class="x-btn s-remove" :title="tr('editing.storyboard.remove')" @click.stop="emit('remove', beat.id)">×</button>
        <span class="s-kind mono">{{ slideKind(beat) }}</span>
        <textarea v-if="create" class="s-edit" rows="2" :value="beat.show" @click.stop
          @input="emit('show', beat.id, ($event.target as HTMLTextAreaElement).value)" />
        <span v-else class="s-show">{{ beat.show }}</span>
        <span class="s-search mono">{{ tr("editing.storyboard.broll.search", { q: beat.search || "…" }) }}</span>
        <span v-if="create" class="s-acts">
          <select :title="tr('editing.storyboard.broll.media')" @click.stop
            @change="emit('pick', beat.id, ($event.target as HTMLSelectElement).value)">
            <option value="">{{ tr("editing.storyboard.broll.media") }} · {{ tr("editing.storyboard.broll.missing") }}</option>
            <optgroup v-for="w in ['projet', 'bibliothèque']" :key="w" :label="tr(`editing.storyboard.broll.where.${w === 'projet' ? 'project' : 'library'}`)">
              <option v-for="v in (visuals ?? []).filter((x) => x.where === w)" :key="v.src" :value="v.src" :title="v.description">
                {{ v.kind === "video" ? "▶ " : "" }}{{ shortName(v.name) }}
              </option>
            </optgroup>
          </select>
          <button class="btn sm" @click.stop="copySearch(beat)">{{ tr("editing.storyboard.broll.copy") }}</button>
          <RouterLink class="btn sm" :to="`/p/${route.params.pid}/ressources?add=youtube`">{{ tr("editing.storyboard.broll.goMedia") }}</RouterLink>
        </span>
      </div>
      <div v-else-if="beat" class="slide" :class="[beat.type === 'transition' ? 'full' : beat.place, beat.type, { off: !beat.on, img: !!slideImage(beat) }]">
        <img v-if="slideImage(beat)" class="s-img" :src="mediaUrl(slideImage(beat)!)" alt="">
        <button v-if="create" class="x-btn s-remove" :title="tr('editing.storyboard.remove')" @click.stop="emit('remove', beat.id)">×</button>
        <span class="s-kind mono">{{ slideKind(beat) }}</span>
        <textarea v-if="create" class="s-edit" :rows="beat.type === 'transition' || beat.place === 'full' ? 3 : 4" :value="beat.show"
          :placeholder="tr(`editing.storyboard.showPh.${beat.type}`)" @click.stop @input="emit('show', beat.id, ($event.target as HTMLTextAreaElement).value)" />
        <span v-else class="s-show">{{ beat.show }}</span>
        <template v-if="create && (beat.type !== 'broll' || beat.src)">
          <span v-if="live(beat.id)" class="s-state mono">
            {{ anims![beat.id].status === "queued" ? tr("editing.anims.queued") : `${tr("editing.anims.running")} · ${anims![beat.id].activity ?? ""}` }}
            <button class="btn sm s-create" @click.stop="emit('stop', beat.id)">{{ tr("common.stop") }}</button>
          </span>
          <template v-else>
            <span v-if="anims?.[beat.id]?.status === 'error'" class="s-error">{{ tr("editing.anims.failed", { e: anims[beat.id].error }) }}</span>
            <button class="btn sm s-create" @click.stop="emit('create', beat.id)">
              {{ anims?.[beat.id] ? tr("editing.anims.retry") : tr("editing.storyboard.create") }}
            </button>
          </template>
        </template>
      </div>
      <!-- les textes : un calque de la taille de l'image (capturé d'un bloc), seuls les textes attrapent la souris -->
      <div v-if="texts.length" class="texts">
        <div v-for="x in texts" :key="x.x.id" class="txt" :class="{ sel: x.sel, drag: editable }" :style="x.style"
          @pointerdown="downText($event, x.x)" @pointermove="moveText" @pointerup="textDrag = null" @pointercancel="textDrag = null">
          {{ x.x.text.trim() ? x.x.text : tr("editing.preview.textPlaceholder") }}
        </div>
      </div>
      <span v-if="zoom.s > 1.001" class="tag mono">zoom ×{{ zoom.s.toFixed(2) }}</span>
      <div v-for="b in toPlace" :key="b.id" class="to-place mono" :class="{ off: !b.on }">
        {{ b.type === "zoom" ? tr("editing.storyboard.types.zoom") : tr("editing.storyboard.types.broll") }} · {{ tr("editing.storyboard.toPlace") }}
        <button v-if="create" class="btn sm" @click.stop="emit('create', b.id)">{{ tr("editing.storyboard.place_") }}</button>
        <button v-if="create" class="x-btn s-del" :title="tr('editing.storyboard.remove')" @click.stop="emit('remove', b.id)">×</button>
      </div>
      <span v-if="chapter" class="chap mono">{{ chapter }}</span>
      <div class="pbar"><div :style="{ width: `${player.total.value ? (t / player.total.value) * 100 : 0}%` }" /></div>
    </div>
    <div class="bar">
      <button class="btn ctl" :title="tr('editing.preview.start')" @click="player.seek(0)">⏮</button>
      <button class="btn ctl" :title="tr('editing.preview.back5')" @click="player.seek(t - 5)">−5 s</button>
      <button class="btn ctl" :title="tr('editing.preview.back1')" @click="step(-1)">−1 s</button>
      <button class="btn dark play" :title="tr('editing.preview.playPause')" @click="player.toggle()">{{ playing ? "❚❚" : "▶" }}</button>
      <button class="btn ctl" :title="tr('editing.preview.fwd1')" @click="step(1)">+1 s</button>
      <button class="btn ctl" :title="tr('editing.preview.fwd5')" @click="player.seek(t + 5)">+5 s</button>
      <span class="mono now">{{ tcd(t) }}</span><span class="mono dim">/ {{ mmss(player.total.value) }}</span>
      <span class="spacer" />
      <div class="meter" :class="{ clip: clipped }" :title="tr('editing.preview.meterTitle')">
        <i v-for="(db, ch) in meter" :key="ch"><b :style="{ width: meterWidth(db) }" /></i>
        <em :style="{ left: meterWidth(0) }" />
      </div>
      <button v-if="!playing" class="btn ctl" :title="tr('editing.preview.reportTitle')" @click="emit('report')">{{ tr("editing.preview.report") }}</button>
    </div>
  </div>
</template>

<style scoped>
.preview { display: flex; flex-direction: column; gap: 8px; }
.stage { position: relative; aspect-ratio: 16 / 9; overflow: hidden; background-color: #1d1e20; }
.aroll-box { position: absolute; inset: 0; cursor: pointer; transform-origin: center; }
.aroll { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
.ghost { pointer-events: none; }
.ghost.idle { visibility: hidden; }
.broll { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; pointer-events: none; }
/* le calque d'un B-roll : les transitions l'animent en entier, le plan y est posé à sa taille et à sa place */
.placed { position: absolute; inset: 0; overflow: hidden; pointer-events: none; }
.grades { position: absolute; pointer-events: none; }
/* les calques d'une transition : la composition (mise à l'échelle par SlideFrame) et l'aplat d'un passage par une couleur */
.mlayer, .veil { position: absolute; inset: 0; pointer-events: none; }
.mlayer { overflow: hidden; }
.texts { position: absolute; inset: 0; pointer-events: none; }
.txt {
  position: absolute; white-space: pre; text-align: center; line-height: normal; paint-order: stroke fill;
  pointer-events: auto; cursor: pointer; user-select: none;
}
.txt.drag { cursor: move; }
.txt.sel { outline: 1.5px dashed rgba(255, 255, 255, .8); outline-offset: 4px; }
.pending {
  position: absolute; right: 6%; top: 12%; max-width: 40%; display: flex; flex-direction: column; gap: 4px;
  background: rgba(24, 25, 27, .85); border: 1px dashed #9C84EA; border-radius: 4px; padding: 10px 12px; pointer-events: none;
}
.pending .kind { font-size: 10px; text-transform: uppercase; color: #B9A6F2; }
.pending .what { font-size: 13px; font-weight: 600; color: #fff; }
.slide {
  position: absolute; display: flex; flex-direction: column; gap: 6px; padding: 12px 14px; overflow: hidden;
  background: rgba(24, 25, 27, .8); border: 1.5px dashed #B9A6F2; border-radius: 6px; color: #fff; pointer-events: none;
}
.slide.full { inset: 6%; justify-content: center; align-items: center; text-align: center; }
.slide.right { right: 5%; top: 10%; bottom: 10%; width: 36%; justify-content: center; }
.slide.left { left: 5%; top: 10%; bottom: 10%; width: 36%; justify-content: center; }
.slide.top { left: 8%; right: 8%; top: 7%; height: 30%; justify-content: center; }
.slide.lower { left: 8%; right: 8%; bottom: 7%; height: 30%; justify-content: center; }
.slide.find { left: 4%; bottom: 7%; width: 46%; max-height: 62%; gap: 5px; padding: 10px 12px; }
.slide.find .s-show { -webkit-line-clamp: 3; font-size: 12px; }
.s-acts { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 2px; pointer-events: auto; }
.s-acts select { max-width: 100%; font-size: 11.5px; }
.slide.off { opacity: .45; }
.slide.transition { border-color: #8DB4EE; background: rgba(20, 34, 58, .82); }
.slide.broll { border-color: #7CCFC4; }
.slide.img { padding: 0; justify-content: flex-end; }
.slide.img > :not(.s-img) { position: relative; margin: 0 12px; }
.slide.img > :last-child { margin-bottom: 10px; }
.s-img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: .55; }
.slide.left.img .s-img, .slide.right.img .s-img { object-fit: contain; background: #111; }
.s-search { font-size: 11px; color: #9FE0D7; }
.to-place {
  position: absolute; left: 10px; bottom: 12px; display: flex; align-items: center; gap: 8px; padding: 4px 6px 4px 10px;
  font-size: 11px; color: #fff; background: rgba(24, 25, 27, .8); border: 1.5px dashed #E8B02F; border-radius: 4px;
}
.to-place.off { opacity: .5; }
/* supprimer le beat (après confirmation) : en coin de la slide */
.slide > .s-remove, .slide.img > .s-remove { position: absolute; top: 6px; right: 8px; margin: 0; font-size: 17px; color: #C8C9C5; pointer-events: auto; }
.s-remove:hover, .s-del:hover { color: #fff; }
.s-del { color: #C8C9C5; }
.s-kind { font-size: 10px; text-transform: uppercase; letter-spacing: .05em; color: #B9A6F2; }
.s-show { font-size: 12.5px; line-height: 1.4; display: -webkit-box; -webkit-line-clamp: 6; -webkit-box-orient: vertical; overflow: hidden; }
.slide.full .s-show { font-size: 14px; max-width: 70%; }
.slide.lower .s-show, .slide.top .s-show { -webkit-line-clamp: 3; }
.s-create { align-self: flex-start; pointer-events: auto; margin-top: 4px; }
/* la consigne, réécrite sur place */
.s-edit {
  pointer-events: auto; width: 100%; box-sizing: border-box; resize: none; border: 1px solid transparent; border-radius: 3px;
  background: transparent; color: inherit; font: inherit; font-size: 12.5px; line-height: 1.4; padding: 2px 4px; margin: 0 -4px;
}
.s-edit:hover { border-color: rgba(255, 255, 255, .25); }
.s-edit:focus { outline: none; border-color: rgba(255, 255, 255, .55); background: rgba(0, 0, 0, .35); }
.s-edit::placeholder { color: rgba(255, 255, 255, .45); }
.slide.full .s-edit { text-align: center; font-size: 14px; max-width: 70%; }
.s-state { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 11px; color: #B9A6F2; }
.s-state .s-create { margin-top: 0; }
.s-error { font-size: 11.5px; color: #FFB4B4; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.slide.full .s-create { align-self: center; }
.tag { position: absolute; left: 10px; top: 8px; font-size: 10.5px; color: #E8B02F; pointer-events: none; }
.chap { position: absolute; right: 10px; top: 8px; max-width: 50%; font-size: 10.5px; color: #C8C9C5; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; pointer-events: none; }
.pbar { position: absolute; left: 0; right: 0; bottom: 0; height: 3px; background: rgba(255, 255, 255, .15); pointer-events: none; }
.pbar > div { height: 3px; background: var(--red); }
.bar { display: flex; align-items: center; gap: 8px; }
.btn.ctl { padding: 0 10px; font-size: 12.5px; }
.btn.play { width: 42px; padding: 0; font-size: 12px; }
.now { font-size: 12.5px; padding-left: 6px; }
/* vumètre : deux barres (gauche, droite), un trait à 0 dB, rouge quand ça a saturé */
.meter { position: relative; width: 110px; display: flex; flex-direction: column; gap: 2px; padding: 3px 0; }
.meter i { display: block; height: 4px; border-radius: 2px; background: var(--bg-softer, #E9E9E4); overflow: hidden; }
.meter b { display: block; height: 100%; background: linear-gradient(90deg, #3E9E6E 0 70%, #D9971E 70% 88.9%, #D64545 88.9%); background-size: 110px 100%; }
.meter em { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--ink); opacity: .45; }
.meter.clip { outline: 1.5px solid #D64545; outline-offset: 2px; border-radius: 2px; }
.dim { font-size: 12.5px; color: var(--faint); }
</style>
