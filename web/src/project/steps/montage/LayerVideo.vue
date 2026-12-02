<script setup lang="ts">
/** Une vidéo muette de l'aperçu (un B-roll), calée sur `time` (secondes dans le média) et sur la lecture, à sa vitesse. */
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { releaseMedia } from "../../../lib/media";

const props = defineProps<{ src: string; time: number; playing: boolean; rate?: number }>();
const el = ref<HTMLVideoElement | null>(null);

function sync() {
  const v = el.value;
  if (!v) return;
  const want = Math.max(0, props.time), rate = props.rate ?? 1;
  if (v.playbackRate !== rate) v.playbackRate = rate;
  if (Math.abs(v.currentTime - want) > (props.playing ? 0.3 * Math.max(1, rate) : 0.001)) v.currentTime = want;
  if (props.playing && v.paused) v.play().catch(() => {});
  if (!props.playing && !v.paused) v.pause();
}
watch(() => [props.time, props.playing, props.src, props.rate], sync);
onMounted(sync);
onBeforeUnmount(() => releaseMedia(el.value));
</script>

<template>
  <video ref="el" :src="src || undefined" muted playsinline preload="auto" @loadeddata="sync" />
</template>
