/** Le montage de la vidéo longue (backend projects/montage.py). Temps de la timeline en secondes. */
import { t } from "../../../i18n";
import type { Fx } from "../../../lib/transitions";

/**
 * transition : avec le clip précédent (null : coupe franche) ; src : absent pour la vidéo source, sinon un autre
 * média inséré dans l'A-roll (un extrait, une archive), qui passe avec son propre son ; gain_db : son volume
 * (absent : 0 dB) ; pause : le motion plein écran que ce clip porte (src = PAUSE_SRC, noir et muet, de la durée du
 * motion) : la voix s'arrête le temps du motion, qui devient un plan de l'A-roll ; audio_shift : au raccord avec le
 * clip précédent, le son change de clip `audio_shift` s après l'image (négatif : avant). Coupe en J (négatif) : on
 * entend le clip avant de le voir ; coupe en L (positif) : le son du précédent continue sur l'image de celui-ci
 */
export interface ArollClip {
  id: string; src?: string; in: number; out: number; transition: Fx | null; gain_db?: number; pause?: string; audio_shift?: number;
  /** sa correction de couleur */
  color?: Color;
  /** un passage refait à une autre vitesse (backend retime.py) : d'où il vient (src "" : la vidéo source) */
  retime?: { src: string; in: number; out: number; speed: number };
}
/**
 * La correction de couleur d'un plan (backend keys.COLOR) : seulement les champs réglés. exposure en diaphragmes,
 * contrast autour du gris moyen, saturation (1 : inchangée, 0 : noir et blanc), temperature (positif : plus chaud),
 * tint (positif : vers le magenta).
 */
export interface Color { exposure?: number; contrast?: number; saturation?: number; temperature?: number; tint?: number }
export const COLOR_FIELDS: { key: keyof Color; min: number; max: number; neutral: number }[] = [
  { key: "exposure", min: -2, max: 2, neutral: 0 },
  { key: "contrast", min: -1, max: 1, neutral: 0 },
  { key: "saturation", min: 0, max: 2, neutral: 1 },
  { key: "temperature", min: -1, max: 1, neutral: 0 },
  { key: "tint", min: -1, max: 1, neutral: 0 },
];
const WARMTH = 0.2, TINT = 0.15, LUMA = [0.213, 0.715, 0.072];
/**
 * Le calcul d'une correction, sur des valeurs de 0 à 1 : par couleur v × pente + décalage, puis la matrice de
 * saturation (les 20 valeurs d'un feColorMatrix). Le rendu fait le même calcul (keys.grade). Null sans réglage.
 */
export function gradeOf(c?: Color): { id: string; slopes: number[]; offset: number; matrix: string } | null {
  if (!c || !COLOR_FIELDS.some((f) => c[f.key] !== undefined && c[f.key] !== f.neutral)) return null;
  const gain = 2 ** (c.exposure ?? 0), pivot = 2 ** (c.contrast ?? 0), warm = c.temperature ?? 0, sat = c.saturation ?? 1;
  const slopes = [1 + WARMTH * warm, 1 - TINT * (c.tint ?? 0), 1 - WARMTH * warm].map((k) => pivot * gain * k);
  const rows = [0, 1, 2].map((i) => [...LUMA.map((l, j) => l * (1 - sat) + (i === j ? sat : 0)), 0, 0]);
  const id = `grade-${COLOR_FIELDS.map((f) => Math.round((c[f.key] ?? f.neutral) * 1000)).join("_").replace(/-/g, "m")}`;
  return { id, slopes, offset: 0.5 * (1 - pivot), matrix: [...rows.flat(), 0, 0, 0, 1, 0].join(" ") };
}
/** Le plus grand décalage du son à un raccord, et ce qui reste au moins du son d'un clip (backend montage.AUDIO_SHIFT_*). */
export const AUDIO_SHIFT_MAX = 5, AUDIO_SHIFT_KEEP = 0.2;
/** La vidéo noire et muette des pauses (backend montage.PAUSE_SRC), faite par le serveur au premier besoin. */
export const PAUSE_SRC = "montage/pause.mp4";
/**
 * Le style d'un zoom (backend montage.ZOOM_STYLES) : smooth monte et descend en ZOOM_RAMP (adouci), cut saute
 * d'un coup (aparté face cam), slow pousse lentement sur toute sa durée puis revient d'un coup.
 */
export type ZoomStyle = "smooth" | "cut" | "slow";
export const ZOOM_STYLES: ZoomStyle[] = ["smooth", "cut", "slow"];
export interface Zoom { id: string; at: number; dur: number; scale: number; x: number; y: number; style?: ZoomStyle }
const ZOOM_RAMP = 0.4;
/** Où en est un zoom à l'instant `t`, de 0 à 1 (backend montage.zoom_amount, et le rendu). */
export function zoomAmount(z: { at: number; dur: number; style?: ZoomStyle }, t: number): number {
  const a = z.at, b = z.at + z.dur;
  if (t < a || t >= b) return 0;
  const style = z.style ?? "smooth";
  const ramp = Math.min(ZOOM_RAMP, z.dur / 3);
  const [rise, fall] = style === "cut" ? [0, 0] : style === "slow" ? [z.dur, 0] : [ramp, ramp];
  const k = Math.min(1, rise ? (t - a) / rise : 1, fall ? (b - t) / fall : 1);
  // smooth : adouci (smoothstep) ; slow : vitesse constante, comme une poussée de caméra
  return style === "slow" ? k : k * k * (3 - 2 * k);
}
/** enter / exit : la transition depuis et vers ce qui est dessous (absente : coupe franche) */
/**
 * La taille, la place et l'opacité d'un plan posé (backend keys.TRANSFORM) : scale 1 = plein écran, x / y le décalage
 * du centre en fraction de l'image (positif : à droite, en bas). Absents : plein écran, opaque.
 */
export interface Placement { scale?: number; x?: number; y?: number; opacity?: number }
export interface Broll extends Placement {
  id: string; src: string; at: number; in: number; out: number; enter?: Fx | null; exit?: Fx | null; color?: Color;
  /** sa piste (absent : 0, celle du bas ; une piste plus haute passe par-dessus) */
  lane?: number;
  /** sa vitesse (absent : 1). `out` − `in` reste sa durée sur la timeline : il lit `speed` fois cette durée dans son média */
  speed?: number;
}
export const PLACE_FIELDS = ["scale", "x", "y", "opacity"] as const;
export const isPlaced = (b: Placement) => PLACE_FIELDS.some((k) => b[k] !== undefined);
/** Le style CSS d'un plan placé, sur un calque de la taille de l'image (le rendu fait le même calcul : keys.place_filters). */
export function placeStyle(b: Placement): Record<string, string> {
  if (!isPlaced(b)) return {};
  return {
    transform: `translate(${(b.x ?? 0) * 100}%, ${(b.y ?? 0) * 100}%) scale(${b.scale ?? 1})`,
    ...(b.opacity !== undefined ? { opacity: String(b.opacity) } : {}),
  };
}
export interface Motion { id: string; at: number; dur: number; title: string; kind: string; idea: string; enter?: Fx | null; exit?: Fx | null }
/** Un point clé : `t` dans le temps du MÉDIA (comme `in` / `out`), `v` la valeur à cet instant. */
export interface KeyPoint { t: number; v: number }
/**
 * `motion` : le motion dont le son fait le sound design ; il le suit quand on le déplace. `fade_in`, `fade_out` :
 * fondus en secondes. `keys.gain_db` : la courbe de volume, en dB AJOUTÉS à `gain_db` (backend projects/keys.py).
 */
export interface Sound {
  id: string; src: string; at: number; in: number; out: number; gain_db: number; role: "sfx" | "music"; motion?: string;
  fade_in?: number; fade_out?: number; keys?: { gain_db?: KeyPoint[] };
}
/** La valeur d'une courbe à l'instant `t` du média : ligne droite entre deux points, tenue avant et après (keys.value_at). */
export function curveAt(points: KeyPoint[] | undefined, t: number): number {
  if (!points?.length) return 0;
  if (t <= points[0].t) return points[0].v;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i];
    if (t < b.t) return a.v + (b.v - a.v) * (t - a.t) / (b.t - a.t);
  }
  return points[points.length - 1].v;
}
/**
 * Le niveau d'un son à l'instant `t` de la timeline, en amplitude (1 = 0 dB) : son volume, sa courbe, ses fondus
 * linéaires. Le rendu fait le même calcul (keys.volume_filters).
 */
export function soundLevel(s: Sound, t: number): number {
  const rel = t - s.at, len = s.out - s.in;
  const fade = Math.min(1, s.fade_in ? Math.max(0, rel) / s.fade_in : 1) * Math.min(1, s.fade_out ? Math.max(0, len - rel) / s.fade_out : 1);
  return 10 ** ((s.gain_db + curveAt(s.keys?.gain_db, s.in + rel)) / 20) * fade;
}
/** Les trois tranches du mixage : la voix (l'A-roll et ses clips insérés), la musique, les sons. */
export type Bus = "voice" | "music" | "sfx";
export const BUSES: Bus[] = ["voice", "music", "sfx"];
/** Muet et solo de chaque tranche. C'est un réglage d'écoute : le rendu garde toutes les pistes. */
export interface MixState { mute: Record<Bus, boolean>; solo: Record<Bus, boolean> }
/** Ce que laisse passer une tranche : rien si elle est muette, ou si une autre est en solo et pas elle. */
export const busLevel = (mix: MixState | undefined, bus: Bus): number =>
  !mix || (!mix.mute[bus] && (mix.solo[bus] || !BUSES.some((b) => mix.solo[b]))) ? 1 : 0;

/** Les bornes de la courbe de volume dessinée sur un son, en dB ajoutés (haut et bas du son sur la timeline). */
export const ENV_RANGE: [number, number] = [6, -30];
/** Le son a un fondu ou une courbe de volume. */
export const isShaped = (s: Sound) => !!(s.fade_in || s.fade_out || s.keys?.gain_db?.length);
/**
 * Un texte écrit à la main, à l'écran (corriger un mot mal audible) : x, y le centre du texte (fraction de l'image),
 * size la hauteur de la police (fraction de la hauteur de l'image), angle en degrés.
 */
export interface TextNote { id: string; at: number; dur: number; text: string; x: number; y: number; size: number; color: string; angle: number }
export interface Marker { id: string; t: number; text: string; kind: "chapter" | "note"; by: "user" | "ai"; done: boolean }

export interface Timeline {
  aroll: ArollClip[]; zooms: Zoom[]; broll: Broll[]; motion: Motion[]; audio: Sound[]; texts: TextNote[]; markers: Marker[];
}
export type Track = keyof Timeline;

export interface MotionState { html: string | null; render: string; progress: number; error: string | null }

export interface MontageMessage {
  role: "user" | "ai"; text: string; at: number; tools?: string[]; changed?: boolean;
  selection?: Selection | null;
  /** l'image où le client a mis en pause pour en parler (temps de la timeline) */
  frame?: number | null;
  /** sa capture telle qu'il la voyait (chemin relatif au projet) */
  image?: string | null;
}

/** L'image en pause dont le client parle : son temps dans la timeline, et la capture de l'aperçu (data URL JPEG). */
export interface Shot { t: number; image: string | null }

/** Une transition de la timeline : celle d'un clip de l'A-roll avec le précédent, l'entrée ou la sortie d'un plan. */
export type FxEnd = "transition" | "enter" | "exit";
/**
 * Ce que le client a sélectionné dans la timeline : un élément (ou l'une de ses transitions, `fx`), ou une plage
 * de temps.
 */
export type Selection = { item: { track: Track; id: string; fx?: FxEnd } } | { range: [number, number] };
/** Un élément de la timeline, dans une sélection de plusieurs. */
export interface ItemRef { track: Track; id: string }

/** Les réglages de la voix traitée (backend projects/voice.py) : denoise, deess, compress de 0 (coupé) à 100. */
export interface VoiceSettings { on: boolean; denoise: number; deess: number; compress: number; eq: boolean; level: boolean }
/**
 * Où en est la voix traitée. `urls` : la copie au son traité de chaque média de l'A-roll, par `src` ("" : la vidéo
 * source) ; vide tant que tout n'est pas prêt, ou si le traitement est coupé : l'aperçu lit alors les médias d'origine.
 */
export interface VoiceState {
  settings: VoiceSettings; status: "off" | "pending" | "ready" | "error"; progress: number; error: string | null;
  urls: Record<string, string>;
}

/**
 * L'aperçu léger (backend projects/proxy.py) : des copies en petite taille des vidéos lourdes, lues par l'aperçu
 * seulement. `urls` : chaque copie prête, par clé (« a:<src> » un média de l'A-roll, « a: » la vidéo source,
 * « m:<src> » un B-roll) ; l'aperçu lit le média d'origine pour les autres.
 */
export interface ProxyState {
  on: boolean; status: "off" | "pending" | "ready" | "error"; progress: number; error: string | null;
  urls: Record<string, string>;
}

/** Le nom donné à une piste et son verrou (une piste verrouillée : ses éléments ne se sélectionnent plus). */
export type TrackPrefs = Record<string, { name?: string; locked?: boolean; /** B-roll : le nombre de pistes affichées */ lanes?: number }>;
/** Le nombre de pistes de B-roll au plus (backend keys.LANES). */
export const BROLL_LANES = 4;

export interface MontageView {
  timeline: Timeline;
  /** l'empreinte de cette version, renvoyée avec une retouche */
  rev: string;
  source: { url: string; name: string; duration: number; width: number; height: number; fps: number } | null;
  analysis: {
    peaks: string | null; peaks_rate: number; pending: boolean;
    filmstrip: { url: string; step: number; cols: number; height: number; width: number } | null;
  };
  voice: VoiceState;
  proxy: ProxyState;
  /** le nom et le verrou des pistes de l'éditeur, par piste (Timeline.vue, ROWS) */
  tracks: TrackPrefs;
  media: Record<string, { name: string; duration: number | null; url: string }>;
  motions: Record<string, MotionState>;
  can_undo: boolean;
  can_redo: boolean;
  export: { rel: string; name: string; exists: boolean };
  /** les demandes faites à Daryl, dans l'ordre : chacune a sa conversation ; plusieurs sont traitées à la fois */
  tasks: MontageTask[];
  /** Daryl traite une demande */
  busy: boolean;
  /** l'utilisation de l'abonnement Claude, la dernière connue */
  usage: Record<string, number> | null;
}

/** Une demande à Daryl et sa conversation : en file, en cours, puis finie. */
export interface MontageTask {
  id: string; status: "queued" | "running" | "done" | "error" | "cancelled";
  messages: MontageMessage[]; activity: string | null; error: string | null;
}

export type BeatType = "motion" | "zoom" | "broll" | "transition";
export const BEAT_TYPES: BeatType[] = ["motion", "zoom", "broll", "transition"];
/** Un beat du storyboard (backend projects/storyboard.py) : ce qu'on montre, et quand. */
export interface Beat {
  id: string; type: BeatType; at: number; dur: number; anchor: string; until: string; says: string; show: string;
  kind: string; place: string; motion: { enter: string; hold: string; exit: string }; sfx: string;
  ref: string | null; why: string; on: boolean;
  /** l'animation du kit qui sert de base (« exemple-arbre.html »), "" pour du sur mesure */
  anim?: string;
  /** script : un plan d'animation du script (plan = son id) ; daryl : ajouté par Daryl ; user : posé à la main */
  origin?: "script" | "daryl" | "user"; plan?: string | null;
  /** zoom : grossissement et décalage du centre (fraction de l'image) */
  zoom?: { scale: number; x: number; y: number; style?: ZoomStyle };
  /** broll : le média (vide : à trouver), la recherche toute prête, et pour une vidéo la seconde où le plan commence */
  src?: string; search?: string; start?: number;
  /** motion : les images et vidéos à intégrer à l'animation (facultatives) */
  images?: string[];
  /** motion et broll : les transitions d'entrée et de sortie au montage */
  enter?: Fx | null; exit?: Fx | null;
}
const IMAGE = /\.(png|jpe?g|webp|gif|svg)$/i;
export const isImage = (src?: string) => !!src && IMAGE.test(src);
/** Les images et vidéos d'un motion (`src` : l'ancienne forme, une seule image). */
export const beatImages = (b: Beat): string[] => b.images ?? (b.type === "motion" && isImage(b.src) ? [b.src!] : []);
/** L'image montrée sur la slide d'un beat : celle d'un B-roll, la première d'un motion. */
export const slideImage = (b: Beat): string | undefined => b.type === "motion" ? beatImages(b).find(isImage) : isImage(b.src) ? b.src : undefined;
/** Le beat passe par une animation écrite par Daryl ; sinon (zoom, B-roll vidéo) il est posé tel quel. */
export const needsAnim = (b: Beat) => b.type === "motion" || b.type === "transition" || (b.type === "broll" && isImage(b.src));
/** La couleur de chaque type de beat (bande de rythme, cartes, timeline). */
export const TYPE_COLOR: Record<BeatType, string> = { motion: "#7C5CE0", zoom: "#D9971E", broll: "#2A9D8F", transition: "#3B7DD8" };

/** Une vidéo ou une image qu'un B-roll peut montrer. */
export interface Visual { src: string; name: string; kind: "video" | "image"; where: string; description: string; url: string }
export interface BeatWarning { kind: "anchor" | "late" | "overlap" | "busy" | "cover" | "density" | "hidden"; beat: string | null; t: number; text: string; delta?: number }
export interface StoryboardView {
  job: { status: string; finished: boolean; progress: number; error: string | null; activity: string | null } | null;
  board: {
    density: string; note: string; message: string; created: number; beats: Beat[];
    unresolved: { anchor: string; show: string; t: number; origin?: "script" | "daryl" }[];
  } | null;
  checks: {
    warnings: BeatWarning[];
    density: { count: number; target: [number, number]; every: number | null; longest_gap: number };
    /** les beats gardés, par type */
    counts: Record<BeatType, number>;
  } | null;
  densities: string[]; default_density: string; types: BeatType[]; kinds: string[]; places: string[];
  visuals: Visual[];
  /** "" (aucun son), puis le src de chaque son de la bibliothèque et du projet */
  sfx: string[]; sfx_help: Record<string, string>;
  /** les animations du kit, que Daryl propose comme base d'un beat */
  anims: KitAnimation[];
  /** les beats faits : {id du beat: id de ce qu'il a posé (motion écrit, zoom, B-roll)} */
  composed: Record<string, string>;
  /** le chat avec Daryl sur le storyboard */
  chat: StoryboardChat;
  /** la création de l'animation des beats qui en ont une en cours, en file ou ratée */
  anim_jobs: Record<string, AnimState>;
  /** les recherches d'images des beats, tant qu'elles sont dans la file */
  image_jobs: Record<string, ImageJob>;
  /** les mots de la timeline [début, fin], où s'aimantent les beats posés à la main ; un beat commence `lead` s
   * avant son premier mot et finit `tail` s après le dernier */
  words: [number, number][]; lead: number; tail: number;
}
/** La recherche d'images d'un beat (backend assets.beat_searches) : `found`, les images proposées à sa dernière demande. */
export interface ImageJob { status: "queued" | "running" | "done" | "error" | "cancelled"; activity: string | null; error: string | null; query: string; found: number }
export interface AnimState { status: "queued" | "running" | "error" | "cancelled"; activity: string | null; error: string | null }
export interface StoryboardMessage {
  role: "user" | "ai"; text: string;
  /** user : le moment de la timeline, le beat dont on parle, l'image jointe */
  at?: number | null; beat?: string | null; frame?: boolean;
  /** ai : ce que Daryl a changé (ids de beats ; missing : ancres introuvables) */
  changes?: { added: string[]; updated: string[]; removed: string[]; missing: string[] };
}
export interface StoryboardChat { messages: StoryboardMessage[]; busy: boolean; activity: string | null; error: string | null }
export interface KitAnimation {
  name: string; id: string; title: string; description: string; format: "youtube" | "short"; hero: number | null; url: string;
}

/** Un média utilisable : du projet (assets/…) ou de la bibliothèque (library/…). */
export interface AvailableMedia {
  src: string; name: string; category: "rush" | "broll" | "musique" | "sfx"; where: string; kind: string;
  duration: number | null; url: string;
  /** ce que montre ou fait un fichier de la bibliothèque */
  description?: string;
  /** le volume auquel la bibliothèque veut ce son (dB) ; absent : le défaut du studio */
  gain_db?: number;
}
/** Un onglet de la popup des médias : tous, ou une catégorie. */
export type MediaTab = "all" | AvailableMedia["category"];

/** Libellé d'une piste, dans la langue de l'interface (à appeler au rendu). */
export const trackLabel = (track: Track): string => t(`editing.tracks.${track}`);

/**
 * Les bornes de `audio_shift` du clip de rang `i` (backend montage.audio_shift_range) : `lengthOf` donne la durée du
 * média d'un clip. [0, 0] : pas de décalage possible (premier clip, pause, raccord avec transition).
 */
export function audioShiftRange(tl: Timeline, i: number, lengthOf: (c: ArollClip) => number): [number, number] {
  const prev = tl.aroll[i - 1], cur = tl.aroll[i], next = tl.aroll[i + 1];
  if (!prev || !cur || prev.pause || cur.pause || cur.transition) return [0, 0];
  const half = (c?: ArollClip) => (c?.transition ? c.transition.dur / 2 : 0);
  const back = Math.min(cur.in, prev.out - prev.in - AUDIO_SHIFT_KEEP - Math.max(0, prev.audio_shift ?? 0) - half(prev), AUDIO_SHIFT_MAX);
  const ahead = Math.min(lengthOf(prev) - prev.out, cur.out - cur.in - AUDIO_SHIFT_KEEP + Math.min(0, next?.audio_shift ?? 0) - half(next), AUDIO_SHIFT_MAX);
  return [-Math.max(0, back), Math.max(0, ahead)];
}

/** Où le son de chaque clip de l'A-roll commence sur la timeline : à sa coupe, décalée par son `audio_shift`. */
export function soundStarts(tl: Timeline): number[] {
  return clipStarts(tl).map((s, i) => (i ? s + (tl.aroll[i].audio_shift ?? 0) : s));
}

/** Position de chaque clip de l'A-roll sur la timeline. */
export function clipStarts(tl: Timeline): number[] {
  let a = 0;
  return tl.aroll.map((c) => { const s = a; a += c.out - c.in; return s; });
}

export function totalOf(tl: Timeline): number {
  return tl.aroll.reduce((n, c) => n + c.out - c.in, 0);
}

/** Début et fin d'un élément sur la timeline. */
export function spanOf(tl: Timeline, track: Track, id: string): [number, number] | null {
  if (track === "aroll") {
    const starts = clipStarts(tl), i = tl.aroll.findIndex((c) => c.id === id);
    return i < 0 ? null : [starts[i], starts[i] + tl.aroll[i].out - tl.aroll[i].in];
  }
  if (track === "markers") {
    const m = tl.markers.find((x) => x.id === id);
    return m ? [m.t, m.t] : null;
  }
  const item = (tl[track] as { id: string; at: number }[]).find((x) => x.id === id) as (Zoom | Broll | Motion | Sound | TextNote) | undefined;
  if (!item) return null;
  return [item.at, item.at + ("dur" in item ? item.dur : item.out - item.in)];
}

/** Le plan (B-roll, motion) commence là où finit le précédent de sa piste : son entrée s'enchaîne avec lui. */
export function prevJoined(tl: Timeline, track: "broll" | "motion", id: string): string | null {
  const span = spanOf(tl, track, id);
  if (!span) return null;
  // (dans la même piste de B-roll)
  const lane = (x: { lane?: number }) => x.lane ?? 0;
  const me = (tl[track] as { id: string; lane?: number }[]).find((x) => x.id === id)!;
  const prev = (tl[track] as { id: string; lane?: number }[]).find((x) => x.id !== id && lane(x) === lane(me)
    && Math.abs((spanOf(tl, track, x.id)?.[1] ?? -1) - span[0]) <= 0.05);
  return prev?.id ?? null;
}

/**
 * Où se joue une transition sur la timeline, comme au rendu : centrée sur la coupe entre deux clips de l'A-roll
 * ou entre deux plans collés, sinon dans les premières / dernières secondes du plan. null : pas de transition, ou
 * une sortie remplacée par l'enchaînement avec le plan suivant.
 */
export function fxSpan(tl: Timeline, track: Track, id: string, fx: FxEnd): [number, number] | null {
  if (track === "aroll") {
    const i = tl.aroll.findIndex((c) => c.id === id), tr = tl.aroll[i]?.transition;
    if (i < 1 || !tr) return null;
    const cut = clipStarts(tl)[i], half = Math.min(tr.dur, fxMax(tl, track, id, fx)) / 2;
    return [cut - half, cut + half];
  }
  if (track !== "broll" && track !== "motion") return null;
  const span = spanOf(tl, track, id), it = (tl[track] as (Broll | Motion)[]).find((x) => x.id === id);
  const tr = it?.[fx === "exit" ? "exit" : "enter"];
  if (!span || !it || !tr || fx === "transition") return null;
  const len = span[1] - span[0];
  if (fx === "enter") {
    const prev = prevJoined(tl, track, id);
    const prevSpan = prev ? spanOf(tl, track, prev) : null;
    if (prevSpan) {
      const d = Math.min(tr.dur, len, prevSpan[1] - prevSpan[0]);
      return [span[0] - d / 2, span[0] + d / 2];
    }
    return [span[0], span[0] + Math.min(tr.dur, len / 2)];
  }
  // la sortie ne joue pas si le plan suivant s'enchaîne avec celui-ci
  const next = (tl[track] as (Broll | Motion)[]).find((x) => x.enter && x.id !== id && prevJoined(tl, track, x.id) === id);
  return next ? null : [span[1] - Math.min(tr.dur, len / 2), span[1]];
}

/**
 * La plus longue durée qu'une transition peut jouer, comme au rendu : entre deux clips de l'A-roll, la moitié de
 * chacun (un côté sans assez de marge tient son image de bord) ; entre deux plans collés, le plus court des
 * deux ; une entrée ou une sortie, la moitié du plan.
 */
export function fxMax(tl: Timeline, track: Track, id: string, fx: FxEnd): number {
  if (track === "aroll") {
    const i = tl.aroll.findIndex((c) => c.id === id), prev = tl.aroll[i - 1], cur = tl.aroll[i];
    if (!prev || !cur) return 0;
    return 2 * Math.min((prev.out - prev.in) / 2, (cur.out - cur.in) / 2);
  }
  const span = spanOf(tl, track, id);
  if (!span) return 0;
  const len = span[1] - span[0];
  const prev = fx === "enter" && (track === "broll" || track === "motion") ? prevJoined(tl, track, id) : null;
  const prevSpan = prev ? spanOf(tl, track, prev) : null;
  return prevSpan ? Math.min(len, prevSpan[1] - prevSpan[0]) : len / 2;
}

export function newId(tl: Timeline, prefix: string): string {
  const used = new Set(Object.values(tl).flat().map((x: { id: string }) => x.id));
  let n = 1;
  while (used.has(`${prefix}${n}`)) n++;
  return `${prefix}${n}`;
}

export const clone = (tl: Timeline): Timeline => JSON.parse(JSON.stringify(tl));

/** L'écriture manuscrite des textes, la même qu'au rendu (render.TEXT_FONT) ; son contour, en fraction de la taille. */
export const TEXT_FONT = '"Ink Free", "Bradley Hand", "Segoe Print", cursive';
export const TEXT_BORDER = 0.07;
/** Le fondu d'un texte à l'entrée et à la sortie (s), comme au rendu. */
export const TEXT_FADE = 0.15;

/** 01:23.4 */
export function tcd(sec: number): string {
  const d = Math.max(0, Math.round(sec * 10));
  const m = Math.floor(d / 600), s = (d % 600) / 10;
  return `${String(m).padStart(2, "0")}:${s.toFixed(1).padStart(4, "0")}`;
}
