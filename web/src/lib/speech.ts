/**
 * L'écoute par la voix de synthèse (settings/speech.py) : un texte part au studio, qui le fait dire par
 * une voix et rend un fichier à jouer. Une seule écoute à la fois : en demander une autre arrête la première.
 */
import { ref } from "vue";
import { api, post } from "./api";
import { toast } from "./toast";

export type SpeechVoice = { id: string; nom: string; prepared: boolean };
export type SpeechStatus = { installed: boolean; model: string | null; default: string | null; voices: SpeechVoice[] };
export type SpeechEntry = { written: string; spoken: string; note?: string };
type Piece = { text: string; spoken: string; seconds: number; warning: string | null };
type Job = { id: string; status: string; error: string | null; activity: string | null; result: { seconds: number; pieces: Piece[] } | null };

/** Ce qui est en cours d'écoute (la clé donnée à `say`), et où en est le studio. */
export const speaking = ref<string | null>(null);
export const speechActivity = ref<string | null>(null);

let turn = 0;
let player: HTMLAudioElement | null = null;

export function stopSpeech() {
  turn += 1;
  player?.pause();
  player = null;
  speaking.value = null;
  speechActivity.value = null;
}

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Fait dire `text`. `entries` : le lexique à appliquer à la place de celui qui est enregistré. */
export async function say(key: string, text: string, opts: { voice?: string | null; entries?: SpeechEntry[] } = {}) {
  if (speaking.value === key) return stopSpeech();
  stopSpeech();
  const mine = turn;
  speaking.value = key;
  try {
    let job = await post<Job>("/api/settings/speech", { text, voice: opts.voice ?? null, entries: opts.entries ?? null });
    while (mine === turn && !["done", "error", "cancelled"].includes(job.status)) {
      speechActivity.value = job.activity;
      await wait(500);
      job = await api<Job>(`/api/settings/speech/${job.id}`);
    }
    if (mine !== turn) return;
    speechActivity.value = null;
    if (job.status !== "done") throw new Error(job.error ?? job.status);
    const warning = job.result?.pieces.find((p) => p.warning)?.warning;
    if (warning) toast(warning, true);
    player = new Audio(`/api/settings/speech/${job.id}/audio`);
    player.onended = () => { if (mine === turn) stopSpeech(); };
    await player.play();
  } catch (e) {
    if (mine === turn) {
      stopSpeech();
      toast((e as Error).message, true);
    }
  }
}
