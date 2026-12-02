/**
 * Les opérations de montage sur la timeline (modifient la timeline passée).
 * L'A-roll est la piste principale : couper ou raccourcir un clip décale tout ce qui suit
 * (ripple), et les éléments posés au-dessus suivent leur passage, comme dans Resolve.
 */
import { clipStarts, clone, newId, PAUSE_SRC, spanOf, totalOf, type ArollClip, type AvailableMedia, type Broll, type ItemRef, type Marker, type Sound, type Timeline, type Track } from "./types";

const MIN = 0.1;

/**
 * Décale de `delta` tout ce qui commence à partir de `from` (ancienne position). Un delta négatif
 * retire le passage [from + delta, from[ : ce qui y commençait disparaît.
 */
export function ripple(tl: Timeline, from: number, delta: number): void {
  if (!delta) return;
  const keep = (at: number) => delta >= 0 || at < from + delta || at >= from;
  const shift = (at: number) => (at >= from ? round(at + delta) : at);
  for (const track of ["zooms", "broll", "motion", "audio", "texts"] as const) {
    const list = tl[track] as { at: number }[];
    (tl[track] as { at: number }[]) = list.filter((x) => keep(x.at)).map((x) => ({ ...x, at: shift(x.at) }));
  }
  tl.markers = tl.markers.filter((m) => keep(m.t)).map((m) => ({ ...m, t: shift(m.t) }));
}

/** Le raccord d'un clip avec son précédent est neuf : coupe franche, son et image ensemble. */
function freshCut(c?: ArollClip) {
  if (!c) return;
  c.transition = null;
  delete c.audio_shift;
}

/** Coupe l'A-roll à l'instant `t` de la timeline ; rend l'id du nouveau clip (ou null). */
export function bladeAroll(tl: Timeline, t: number): string | null {
  const starts = clipStarts(tl);
  const i = tl.aroll.findIndex((c, k) => t > starts[k] + MIN && t < starts[k] + c.out - c.in - MIN);
  // une pause ne se coupe pas : elle suit son motion
  if (i < 0 || tl.aroll[i].pause) return null;
  const c = tl.aroll[i], at = c.in + (t - starts[i]);
  const id = newId(tl, "a");
  // la seconde moitié garde le média et le volume du clip coupé
  const second = { ...c, id, in: round(at), transition: null };
  // le décalage du son appartient au raccord d'avant : il reste à la première moitié
  delete second.audio_shift;
  tl.aroll.splice(i, 1, { ...c, out: round(at) }, second);
  return id;
}

/**
 * Insère dans l'A-roll, à l'instant `t`, un clip d'un autre média (`in` / `out` : temps dans ce média) : coupe à t
 * (ou sur la coupe toute proche), puis décale tout ce qui suit de la durée du clip. Un B-roll, un son ou un zoom à
 * cheval sur t est coupé en deux : sa suite reprend après le clip. Rend l'id du clip et l'endroit où il commence.
 */
export function insertAroll(tl: Timeline, t: number, clip: { src?: string; in: number; out: number; gain_db?: number }): { id: string; at: number } {
  let starts = clipStarts(tl);
  const total = totalOf(tl);
  let i = starts.findIndex((s) => Math.abs(s - t) <= MIN);
  if (i < 0 && t >= total - MIN) i = tl.aroll.length;
  if (i < 0) {
    bladeAroll(tl, t);
    starts = clipStarts(tl);
    i = starts.findIndex((s) => Math.abs(s - t) <= 0.01);
    if (i < 0) i = tl.aroll.length;
  }
  const at = i < tl.aroll.length ? starts[i] : totalOf(tl);
  const len = round(clip.out - clip.in);
  for (const track of ["zooms", "broll", "audio"] as const) {
    const ids = (tl[track] as { id: string }[]).map((x) => x.id);
    for (const id of ids) bladeItem(tl, track, id, at);
  }
  ripple(tl, at, len);
  // la transition éventuelle était avec l'ancien voisin : le clip inséré arrive et repart en coupe franche
  freshCut(tl.aroll[i]);
  const id = newId(tl, "a");
  tl.aroll.splice(i, 0, { id, ...(clip.src ? { src: clip.src } : {}), in: round(clip.in), out: round(clip.out), transition: null,
    ...(clip.gain_db ? { gain_db: clip.gain_db } : {}) });
  return { id, at };
}

/** Ajoute un média au-dessus de l'A-roll à l'instant `at` : un B-roll (muet), une musique ou un son. */
export function addMedia(tl: Timeline, m: AvailableMedia, at: number): { track: "broll" | "audio"; id: string } {
  const total = totalOf(tl);
  const visual = m.category === "broll" || m.category === "rush";
  const len = Math.min(m.duration ?? 4, visual ? 4 : m.category === "musique" ? Math.max(5, total - at) : 3);
  if (visual) {
    const id = newId(tl, "b");
    tl.broll.push({ id, src: m.src, at: round(at), in: 0, out: round(len) });
    return { track: "broll", id };
  }
  const id = newId(tl, "s");
  tl.audio.push({ id, src: m.src, at: round(at), in: 0, out: round(len), gain_db: m.gain_db ?? (m.category === "musique" ? -22 : -10),
    role: m.category === "musique" ? "music" : "sfx" });
  return { track: "audio", id };
}

/** Ajoute un texte à l'instant `at` : 3 s, en bas de l'image, légèrement penché. Rend son id. */
export function addText(tl: Timeline, at: number): string {
  const id = newId(tl, "t");
  tl.texts.push({ id, at: round(at), dur: round(Math.max(0.5, Math.min(3, totalOf(tl) - at))), text: "",
    x: 0.5, y: 0.8, size: 0.075, color: "#FFFFFF", angle: -4 });
  return id;
}

/** Une vidéo, qu'on peut insérer dans l'A-roll (pas un son ni une image). */
export const isVideo = (m: AvailableMedia) => (m.category === "broll" || m.category === "rush") && /\.(mp4|mov|m4v|mkv|webm|avi|mts)$/i.test(m.src);

/** Le type MIME d'un média glissé depuis l'inspecteur vers la timeline. */
export const MEDIA_DRAG = "application/x-montage-media";

/** Coupe un élément posé (B-roll, son, zoom, texte) à l'instant `t`. */
export function bladeItem(tl: Timeline, track: Track, id: string, t: number): string | null {
  if (track === "aroll") return bladeAroll(tl, t);
  if (track === "broll" || track === "audio") {
    const list = tl[track] as (Broll | Sound)[];
    const i = list.findIndex((x) => x.id === id);
    const x = list[i];
    if (!x || t <= x.at + MIN || t >= x.at + x.out - x.in - MIN) return null;
    const nid = newId(tl, track === "broll" ? "b" : "s");
    // un B-roll ralenti ou accéléré : `out` − `in` est sa durée sur la timeline, il lit `speed` fois plus de son média
    const speed = (x as Broll).speed ?? 1, cut = x.in + (t - x.at) * speed, rest = x.at + x.out - x.in - t;
    // le fondu d'entrée reste à la première moitié, celui de sortie à la seconde ; la courbe (dans le temps du
    // média) aux deux
    const first = { ...x, out: round(x.in + (t - x.at)) }, second = { ...x, id: nid, at: round(t), in: round(cut), out: round(cut + rest) };
    delete (first as Sound).fade_out;
    delete (second as Sound).fade_in;
    list.splice(i, 1, first, second);
    return nid;
  }
  if (track === "zooms" || track === "texts") {
    const list = tl[track] as { id: string; at: number; dur: number }[];
    const i = list.findIndex((x) => x.id === id), z = list[i];
    if (!z || t <= z.at + MIN || t >= z.at + z.dur - MIN) return null;
    const nid = newId(tl, track === "zooms" ? "z" : "t");
    list.splice(i, 1, { ...z, dur: round(t - z.at) }, { ...z, id: nid, at: round(t), dur: round(z.at + z.dur - t) });
    return nid;
  }
  return null;
}

/**
 * Supprime un élément ; un clip de l'A-roll est retiré avec raccord (ripple). Une pause retirée laisse son motion
 * au-dessus de la voix ; un motion supprimé emporte sa pause.
 */
export function remove(tl: Timeline, track: Track, id: string): void {
  if (track === "aroll") {
    const starts = clipStarts(tl), i = tl.aroll.findIndex((c) => c.id === id);
    if (i < 0 || tl.aroll.length < 2) return;
    const c = tl.aroll[i], len = c.out - c.in;
    if (c.pause && tl.motion.some((m) => m.id === c.pause)) {
      unpauseMotion(tl, c.pause);
      return;
    }
    tl.aroll.splice(i, 1);
    // le clip suivant a un nouveau voisin : son décalage du son ne vaut plus
    if (tl.aroll[i]) delete tl.aroll[i].audio_shift;
    ripple(tl, starts[i] + len, -len);
    return;
  }
  if (track === "motion") unpauseMotion(tl, id);
  (tl[track] as { id: string }[]) = (tl[track] as { id: string }[]).filter((x) => x.id !== id);
  // les sons d'un motion partent avec lui
  if (track === "motion") tl.audio = tl.audio.filter((s) => s.motion !== id);
}

/**
 * Un décalage de la timeline, que les beats du storyboard suivent (useMontage.shiftBeats) : ceux qui commencent à
 * partir de `at` (et avant `until`, s'il est donné).
 */
export interface Shift { at: number; length: number; until?: number }

/** La pause qui porte le motion `id`, s'il en a une. */
export const pauseOf = (tl: Timeline, id: string) => tl.aroll.find((c) => c.pause === id) ?? null;

/**
 * Retire la pause d'un motion (comme montage.unpause_motion) : l'A-roll se referme et ce qui suit remonte ; ce qui
 * commençait dans la pause disparaît, sauf le motion et ses sons, qui restent où ils sont. Rend le décalage.
 */
export function unpauseMotion(tl: Timeline, id: string): Shift | null {
  const i = tl.aroll.findIndex((c) => c.pause === id);
  if (i < 0) return null;
  const start = clipStarts(tl)[i], c = tl.aroll[i], len = c.out - c.in;
  const m = tl.motion.find((x) => x.id === id), own = tl.audio.filter((s) => s.motion === id);
  tl.motion = tl.motion.filter((x) => x.id !== id);
  tl.audio = tl.audio.filter((s) => s.motion !== id);
  tl.aroll.splice(i, 1);
  freshCut(tl.aroll[i]);
  ripple(tl, start + len, -len);
  if (m) tl.motion.push(m);
  tl.audio.push(...own);
  return { at: round(start + len), length: round(-len) };
}

/**
 * Met l'A-roll en pause sous un motion plein écran (comme montage.pause_motion) : une pause noire et muette de la
 * durée du motion, insérée à son début ; tout ce qui suit est décalé, le motion et ses sons restent posés dessus.
 * Une pause déjà là est refaite (la durée du motion a pu changer). Rend les décalages à reporter sur le storyboard.
 */
export function pauseMotion(tl: Timeline, id: string): Shift[] {
  if (!tl.motion.some((x) => x.id === id)) return [];
  const shifts: Shift[] = [];
  const undone = unpauseMotion(tl, id);
  if (undone) shifts.push(undone);
  const m = tl.motion.find((x) => x.id === id)!;
  const held = new Map([m, ...tl.audio.filter((s) => s.motion === id)].map((x) => [x.id, x.at]));
  const park = (at: (old: number) => number) => {
    for (const x of [...tl.motion, ...tl.audio]) if (held.has(x.id)) x.at = at(held.get(x.id)!);
  };
  // le motion et ses sons hors d'atteinte le temps de l'insertion : ni coupés ni décalés
  park(() => -1e9);
  const done = insertAroll(tl, held.get(id)!, { src: PAUSE_SRC, in: 0, out: m.dur });
  tl.aroll.find((c) => c.id === done.id)!.pause = id;
  // calé sur la coupe toute proche : le motion et ses sons la suivent
  const delta = done.at - held.get(id)!;
  park((at) => round(Math.max(0, at + delta)));
  // le beat du motion reste à son début : seuls ceux d'après suivent
  shifts.push({ at: round(done.at + 0.01), length: round(m.dur) });
  return shifts;
}

/** Change la durée d'un motion ; sa pause, s'il en a une, suit (avec ripple). */
export function setMotionDur(tl: Timeline, id: string, dur: number): void {
  const m = tl.motion.find((x) => x.id === id);
  if (!m) return;
  m.dur = round(dur);
  const p = pauseOf(tl, id);
  if (!p) return;
  // ses sons restent où ils sont (une pause raccourcie effacerait ceux posés dans sa fin)
  const own = tl.audio.filter((s) => s.motion === id);
  tl.audio = tl.audio.filter((s) => s.motion !== id);
  trimAroll(tl, p.id, "out", p.in + m.dur, Infinity);
  tl.audio.push(...own);
}

/** Change les bornes d'un clip de l'A-roll (dans son média : `limit`, sa durée), avec ripple. */
export function trimAroll(tl: Timeline, id: string, edge: "in" | "out", value: number, limit: number): void {
  const starts = clipStarts(tl), i = tl.aroll.findIndex((c) => c.id === id);
  const c = tl.aroll[i];
  if (!c) return;
  const before = c.out - c.in;
  if (edge === "in") c.in = round(Math.max(0, Math.min(value, c.out - MIN)));
  else c.out = round(Math.min(limit || Infinity, Math.max(value, c.in + MIN)));
  ripple(tl, starts[i] + before, c.out - c.in - before);
}

export const round = (n: number) => Math.round(n * 1000) / 1000;

// --- Sélection multiple, presse-papiers, plage, ordre de l'A-roll ---------------------------------

const PREFIX: Record<Track, string> = { aroll: "a", zooms: "z", broll: "b", motion: "m", audio: "s", texts: "t", markers: "k" };
/** Les pistes dont les éléments se posent au-dessus de l'A-roll, à un instant `at`. */
const OVER = ["zooms", "broll", "motion", "audio", "texts"] as const;

/** Supprime plusieurs éléments : ceux posés au-dessus d'abord, puis les clips de l'A-roll (avec raccord). */
export function removeItems(tl: Timeline, refs: ItemRef[]): void {
  for (const r of refs) if (r.track !== "aroll") remove(tl, r.track, r.id);
  for (const r of refs) if (r.track === "aroll") remove(tl, "aroll", r.id);
}

/**
 * Ce qu'on a copié : les éléments, et où chacun commençait par rapport au premier (`offset`). Les clips de l'A-roll
 * sont dans l'ordre de la timeline. Un motion ne se copie pas (sa composition est un fichier écrit par Daryl), ni
 * la pause qui le porte.
 */
export interface Copied { items: { track: Track; offset: number; data: Record<string, unknown> }[]; span: number; skipped: number }

export function copyItems(tl: Timeline, refs: ItemRef[]): Copied | null {
  const found: { track: Track; start: number; end: number; data: Record<string, unknown> }[] = [];
  let skipped = 0;
  for (const r of refs) {
    const data = (tl[r.track] as { id: string }[]).find((x) => x.id === r.id) as Record<string, unknown> | undefined;
    const span = spanOf(tl, r.track, r.id);
    if (!data || !span) continue;
    if (r.track === "motion" || (r.track === "aroll" && (data as unknown as ArollClip).pause)) { skipped++; continue; }
    const copy = JSON.parse(JSON.stringify(data)) as Record<string, unknown>;
    // les liens vers ce dont l'original vient ne valent pas pour la copie
    delete copy.motion;
    delete copy.beat;
    if (r.track === "aroll") { copy.transition = null; delete copy.audio_shift; }
    found.push({ track: r.track, start: span[0], end: span[1], data: copy });
  }
  if (!found.length) return skipped ? { items: [], span: 0, skipped } : null;
  found.sort((a, b) => a.start - b.start);
  const origin = found[0].start;
  return { items: found.map((f) => ({ track: f.track, offset: round(f.start - origin), data: f.data })),
           span: round(Math.max(...found.map((f) => f.end)) - origin), skipped };
}

/**
 * Colle à l'instant `at` : les clips de l'A-roll y sont insérés à la suite (la suite de la timeline est décalée),
 * les autres éléments posés en gardant leurs écarts. Rend les éléments collés et les décalages de l'A-roll.
 */
export function pasteItems(tl: Timeline, copied: Copied, at: number): { refs: ItemRef[]; shifts: Shift[] } {
  const refs: ItemRef[] = [], shifts: Shift[] = [];
  const clips = copied.items.filter((x) => x.track === "aroll");
  let base = at;
  if (clips.length) {
    let cursor: number | null = null;
    for (const x of clips) {
      const c = x.data as unknown as ArollClip;
      const done = insertAroll(tl, cursor ?? at, { src: c.src, in: c.in, out: c.out, gain_db: c.gain_db });
      if (cursor == null) base = round(done.at - x.offset);
      cursor = round(done.at + c.out - c.in);
      shifts.push({ at: done.at, length: round(c.out - c.in) });
      refs.push({ track: "aroll", id: done.id });
    }
  }
  const total = totalOf(tl);
  for (const x of copied.items) {
    if (x.track === "aroll") continue;
    const start = round(Math.max(0, base + x.offset));
    // hors de la timeline, l'élément serait retiré à l'enregistrement
    if (start >= total - 0.05) continue;
    const id = newId(tl, PREFIX[x.track]);
    const data = { ...JSON.parse(JSON.stringify(x.data)), id, ...(x.track === "markers" ? { t: start } : { at: start }) };
    (tl[x.track] as unknown[]).push(data);
    refs.push({ track: x.track, id });
  }
  return { refs, shifts };
}

/** Où finit le dernier des éléments : c'est là que se pose leur double. */
export function endOf(tl: Timeline, refs: ItemRef[]): number {
  return Math.max(0, ...refs.map((r) => spanOf(tl, r.track, r.id)?.[1] ?? 0));
}

/**
 * Retire le passage [a, b[ de la timeline et referme le trou (comme « extraire » dans Premiere) : l'A-roll est coupé
 * aux deux bouts, ce qui est posé au-dessus aussi (un motion ne se coupe pas : il part s'il commence dans le passage).
 * Rend le décalage, ou null si rien n'a pu être retiré (toute la timeline, ou un bout qui tombe dans une pause).
 */
export function removeRange(tl: Timeline, a: number, b: number): Shift | null {
  const before = clone(tl);
  const cutAt = (t: number): number | null => {
    const starts = [...clipStarts(tl), totalOf(tl)];
    const near = starts.find((s) => Math.abs(s - t) <= MIN);
    if (near != null) return near;
    return bladeAroll(tl, t) ? clipStarts(tl).find((s) => Math.abs(s - t) <= 0.002) ?? null : null;
  };
  const from = cutAt(Math.max(0, a));
  const to = from == null ? null : cutAt(Math.min(totalOf(tl), b));
  const starts = clipStarts(tl);
  const gone = from == null || to == null ? [] : tl.aroll.filter((c, i) => starts[i] >= from - 0.002 && starts[i] + c.out - c.in <= to + 0.002);
  if (from == null || to == null || !gone.length || gone.length === tl.aroll.length) {
    Object.assign(tl, before);
    return null;
  }
  for (const track of ["zooms", "broll", "audio", "texts"] as const) {
    for (const id of (tl[track] as { id: string }[]).map((x) => x.id)) {
      bladeItem(tl, track, id, from);
    }
    // les secondes moitiés viennent d'être créées : on recoupe tout ce qui traverse la fin
    for (const id of (tl[track] as { id: string }[]).map((x) => x.id)) bladeItem(tl, track, id, to);
  }
  const i = tl.aroll.indexOf(gone[0]);
  tl.aroll.splice(i, gone.length);
  freshCut(tl.aroll[i]);
  ripple(tl, to, from - to);
  return { at: round(to), length: round(from - to) };
}

/**
 * Déplace un clip de l'A-roll au rang `to`. Chaque élément posé au-dessus suit le clip sur lequel il commence ;
 * les transitions des raccords défaits redeviennent des coupes franches. Rend les décalages à reporter sur le
 * storyboard (null : rien n'a bougé).
 */
export function moveAroll(tl: Timeline, id: string, to: number): Shift[] | null {
  const from = tl.aroll.findIndex((c) => c.id === id);
  to = Math.max(0, Math.min(to, tl.aroll.length - 1));
  if (from < 0 || to === from) return null;
  const old = clipStarts(tl), total = totalOf(tl), ids = tl.aroll.map((c) => c.id);
  const lens = tl.aroll.map((c) => c.out - c.in);
  const prevOf = new Map(tl.aroll.map((c, i) => [c.id, tl.aroll[i - 1]?.id]));
  const [clip] = tl.aroll.splice(from, 1);
  tl.aroll.splice(to, 0, clip);
  tl.aroll.forEach((c, i) => { if (prevOf.get(c.id) !== tl.aroll[i - 1]?.id) freshCut(c); });
  const now = clipStarts(tl), startOf = new Map(tl.aroll.map((c, i) => [c.id, now[i]]));
  const map = (t: number) => {
    if (t >= total - 1e-4) return t;
    let i = 0;
    while (i < old.length - 1 && old[i + 1] <= t + 1e-4) i++;
    return round(startOf.get(ids[i])! + t - old[i]);
  };
  for (const track of OVER) for (const x of tl[track] as { at: number }[]) x.at = map(x.at);
  for (const m of tl.markers as Marker[]) m.t = map(m.t);
  // deux blocs voisins échangent leur place : [x0, x1[ puis [x1, x2[
  const lo = Math.min(from, to), hi = Math.max(from, to);
  const x0 = old[lo], x2 = old[hi] + lens[hi], x1 = from < to ? old[from] + lens[from] : old[from];
  const FAR = 1e6;
  return [{ at: round(x0), until: round(x1), length: FAR }, { at: round(x1), until: round(x2), length: round(x0 - x1) },
          { at: round(x0 + FAR), until: round(x1 + FAR), length: round(x2 - x1 - FAR) }];
}

/** L'instant `n` images plus loin (ou plus tôt) que `t`, calé sur une image de la source. */
export const frameStep = (t: number, n: number, fps: number) => round((Math.round(t * fps) + n) / fps);
