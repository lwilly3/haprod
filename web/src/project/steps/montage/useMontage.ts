/**
 * L'état du montage : la timeline (modifiée tout de suite à l'écran, enregistrée peu après),
 * les demandes au monteur, et les médias. Le monteur travaille sur sa copie : on continue de monter
 * pendant ce temps, ses changements sont fusionnés à la fin de son tour (les nôtres l'emportent).
 */
import { computed, onUnmounted, ref } from "vue";
import { t } from "../../../i18n";
import { api, ApiError, del, post, putJson } from "../../../lib/api";
import { toast } from "../../../lib/toast";
import { clone, totalOf, type AvailableMedia, type MontageView, type Selection, type Shot, type Timeline, type VoiceSettings } from "./types";

export function useMontage(pid: string) {
  const base = `/api/projects/${pid}/montage`;
  const view = ref<MontageView | null>(null);
  const tl = ref<Timeline | null>(null);
  const available = ref<AvailableMedia[]>([]);
  /** modifié à l'écran, pas encore enregistré */
  const dirty = ref(false);
  /** un glisser en cours : on n'écrase rien */
  const holding = ref(false);
  /** le dernier enregistrement a échoué : les retouches restent à l'écran et repartent au prochain essai */
  const failed = ref(false);

  const busy = computed(() => !!view.value?.busy);
  const total = computed(() => (tl.value ? totalOf(tl.value) : 0));

  /** la version du serveur dont vient la timeline à l'écran : une retouche faite dessus y est fusionnée si elle a changé */
  let rev = "";

  function receive(v: MontageView, force = false) {
    view.value = v;
    if (force || (!dirty.value && !holding.value)) {
      tl.value = clone(v.timeline);
      rev = v.rev;
    }
  }

  /** change à chaque retouche : une relecture partie avant ne la défait pas en revenant */
  let edits = 0;

  async function load(force = false) {
    const at = edits;
    const v = await api<MontageView>(base);
    if (force || at === edits) receive(v, force);
  }

  let timer: ReturnType<typeof setTimeout> | undefined;
  let saveTimer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;
  async function poll() {
    try {
      await load();
    } catch { /* on réessaie */ }
    if (stopped) return;
    const v = view.value;
    const rendering = v ? Object.values(v.motions).some((m) => !["ready", "none", "error"].includes(m.render)) : false;
    timer = setTimeout(poll, busy.value ? 1200 : rendering || v?.analysis.pending || v?.voice.status === "pending" ? 2500 : 6000);
  }
  poll();
  onUnmounted(() => { stopped = true; clearTimeout(timer); clearTimeout(saveTimer); });

  /** Enregistre la timeline (regroupe les modifications rapprochées). */
  function save(delay = 500) {
    edits++;
    dirty.value = true;
    clearTimeout(saveTimer);
    // pendant un glisser, rien ne part : un arrêt de la souris enregistrerait un état intermédiaire, et l'annulation
    // y reviendrait au lieu de défaire le geste (le relâcher enregistre)
    saveTimer = setTimeout(() => { if (!holding.value) flush(); }, delay);
  }

  // les insertions dans l'A-roll pas encore envoyées : le serveur y décale les beats du storyboard (et l'annulation
  // les remet en place)
  let shifts: { at: number; length: number; until?: number }[] = [];
  /** Une insertion de `length` s à `at` dans l'A-roll : envoyée avec le prochain enregistrement. */
  function shiftBeats(at: number, length: number, until?: number) {
    shifts.push(until == null ? { at, length } : { at, length, until });
  }

  /** l'enregistrement en cours : le suivant part après, de la version qu'il a écrite */
  let saving: Promise<void> | null = null;

  /** Enregistre tout de suite ce qui ne l'est pas ; faux si le serveur n'a pas pu le prendre. */
  async function flush(): Promise<boolean> {
    clearTimeout(saveTimer);
    while (saving) await saving;
    if (!dirty.value || !tl.value) return true;
    saving = put();
    try {
      await saving;
    } finally {
      saving = null;
    }
    return !failed.value;
  }

  /** les essais ratés d'affilée : le suivant attend chaque fois plus (1 s, 2 s, 4 s… 15 s au plus) */
  let retries = 0;

  async function put() {
    if (!tl.value) return;
    const sent = clone(tl.value);
    const beats_shift = shifts;
    shifts = [];
    try {
      const v = await putJson<MontageView & { base: string }>(base, { timeline: sent, beats_shift, rev });
      // rien n'a bougé depuis l'envoi : la version du serveur (nettoyée) fait foi
      const same = JSON.stringify(sent) === JSON.stringify(tl.value);
      if (same) dirty.value = false;
      receive(v, same);
      // retouché pendant l'envoi : la suite part de ce qui a été envoyé (sinon un élément ajouté depuis l'ancienne
      // base semblerait ajouté des deux côtés, et serait doublé)
      if (!same) rev = v.base;
      failed.value = false;
      retries = 0;
    } catch (e) {
      // rien n'est rechargé du serveur : les retouches restent à l'écran, et repartent avec leurs décalages de beats
      shifts = [...beats_shift, ...shifts];
      if (!failed.value) toast(t("editing.saveFailed", { reason: (e as Error).message }), true);
      failed.value = true;
      // le serveur a répondu non : le même envoi serait refusé pareil, la retouche suivante réessaiera
      const status = e instanceof ApiError ? e.status : 0;
      if (stopped || (status >= 400 && status < 500)) return;
      clearTimeout(saveTimer);
      saveTimer = setTimeout(() => { if (!holding.value) flush(); }, Math.min(15000, 1000 * 2 ** retries++));
    }
  }

  /** Avant une action du serveur sur la timeline : tout doit y être, sinon elle écraserait les retouches en attente. */
  async function saved(): Promise<boolean> {
    if (await flush()) return true;
    toast(t("editing.notSaved"), true);
    return false;
  }

  /** Applique une modification à la timeline. */
  function edit(change: (tl: Timeline) => void, delay = 300): boolean {
    if (!tl.value) return false;
    change(tl.value);
    save(delay);
    return true;
  }

  /** Annule la dernière modification (`back`), ou rétablit la dernière annulée. */
  async function step(back: boolean) {
    if (!(await saved())) return;
    try {
      receive(await post<MontageView>(`${base}/${back ? "undo" : "redo"}`), true);
    } catch (e) {
      toast((e as Error).message, true);
    }
  }
  const undo = () => step(true);
  const redo = () => step(false);

  /** Écrit la courbe de volume d'une musique pour qu'elle passe `depth` dB sous la voix. */
  async function duck(id: string, depth: number) {
    if (!(await saved())) return;
    try {
      receive(await post<MontageView>(`${base}/duck`, { id, depth }), true);
      toast(t("editing.ducked"));
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  /** Met un clip de l'A-roll à une autre vitesse : le serveur refait le passage (quelques secondes à une minute). */
  const retiming = ref(false);
  async function retime(id: string, speed: number) {
    if (retiming.value || !(await saved())) return;
    retiming.value = true;
    toast(t("editing.retime.running"));
    try {
      const got = await post<MontageView & { retime: { speed: number; length: number } }>(`${base}/retime`, { id, speed });
      receive(got, true);
      toast(t("editing.retime.done", { speed: got.retime.speed, length: got.retime.length.toFixed(1) }));
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      retiming.value = false;
    }
  }

  /** Cale un B-roll tourné en même temps que l'A-roll (un second angle) sur lui, par le son. */
  async function syncAngle(id: string) {
    if (!(await saved())) return;
    try {
      const got = await post<MontageView & { sync: { shift: number } }>(`${base}/sync`, { id });
      receive(got, true);
      toast(t("editing.angle.done", { shift: `${got.sync.shift > 0 ? "+" : ""}${got.sync.shift.toFixed(2)}` }));
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  /** Change les réglages de la voix traitée : le serveur refait les copies des médias de l'A-roll. */
  async function setVoice(settings: VoiceSettings) {
    try {
      receive(await putJson<MontageView>(`${base}/voice`, settings));
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  /** Active ou coupe l'aperçu léger : le serveur fabrique les copies en petite taille des vidéos lourdes. */
  async function setProxy(on: boolean) {
    try {
      receive(await putJson<MontageView>(`${base}/proxy`, { on }));
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  /** Renomme ou verrouille des pistes de l'éditeur (un réglage de l'éditeur : hors de l'historique du montage). */
  async function setTracks(next: MontageView["tracks"]) {
    if (!view.value) return;
    view.value = { ...view.value, tracks: next };
    try {
      const got = await putJson<{ tracks: MontageView["tracks"] }>(`${base}/tracks`, next);
      if (view.value) view.value = { ...view.value, tracks: got.tracks };
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  /** Relance les rendus de motions ratés. */
  async function retryRenders() {
    try {
      receive(await post<MontageView>(`${base}/renders`));
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  /** Une demande à Daryl : la suite de la conversation `task`, sinon une nouvelle demande mise en file. `shot` :
   * l'image en pause dont on parle. Rend la demande (null si elle n'est pas partie). */
  async function send(text: string, selection: Selection | null, shot: Shot | null, task: string | null): Promise<string | null> {
    if (!(await saved())) return null;
    try {
      const v = await post<MontageView & { task: string }>(`${base}/chat`,
        { text, selection, frame: shot?.t ?? null, image: shot?.image ?? null, task });
      receive(v, true);
      return v.task;
    } catch (e) {
      toast((e as Error).message, true);
      return null;
    }
  }

  /** Arrête une demande en cours, ou la retire de la file. */
  async function stop(task: string) {
    receive(await post<MontageView>(`${base}/stop`, { task }));
  }

  /** Retire une demande finie de la liste. */
  async function close(task: string) {
    try {
      receive(await del<MontageView>(`${base}/tasks/${task}`));
    } catch (e) {
      toast((e as Error).message, true);
    }
  }

  async function exportResolve(): Promise<{ rel: string; name: string; problems: string[] } | null> {
    if (!(await saved())) return null;
    try {
      return await post(`${base}/export`);
    } catch (e) {
      toast((e as Error).message, true);
      return null;
    }
  }

  async function loadAvailable() {
    try {
      available.value = await api<AvailableMedia[]>(`${base}/media`);
    } catch { /* la liste reste vide */ }
  }
  loadAvailable();
  // un média versé dans la bibliothèque (ou le projet) depuis un autre onglet apparaît au retour sur le montage
  const onVisible = () => { if (document.visibilityState === "visible") loadAvailable(); };
  document.addEventListener("visibilitychange", onVisible);
  window.addEventListener("focus", loadAvailable);
  onUnmounted(() => {
    document.removeEventListener("visibilitychange", onVisible);
    window.removeEventListener("focus", loadAvailable);
  });

  return { view, tl, available, dirty, failed, holding, busy, total, edit, shiftBeats, save, flush, undo, redo, duck, syncAngle, retime, retiming, setVoice, setProxy, setTracks, retryRenders, send, stop, close, exportResolve, load, loadAvailable };
}

export type MontageState = ReturnType<typeof useMontage>;
