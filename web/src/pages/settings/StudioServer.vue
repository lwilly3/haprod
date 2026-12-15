<script setup lang="ts">
/**
 * Le serveur RadioManager auquel ce studio est relié : son adresse et le jeton de cette installation, puis ce
 * que le serveur en dit (nom, droits, stockage). Le jeton ne revient jamais du backend (core/radiomanager.py).
 */
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, del, putJson } from "../../lib/api";
import { toast } from "../../lib/toast";
import StudioOrders from "./StudioOrders.vue";
import StudioPower from "./StudioPower.vue";

type Server = { connected: boolean; url: string; token_hint: string };
type Me = { name: string; scopes: string[]; storage_ready: boolean; limits: Record<string, unknown> };

const { t, te } = useI18n();
const server = ref<Server | null>(null);
const url = ref("");
const token = ref("");
const me = ref<Me | null>(null);
const error = ref("");
const checking = ref(false);
const busy = ref(false);

/** « studio.submit » → le libellé du droit ; un droit que cette version ne connaît pas s'affiche tel quel. */
function scopeLabel(scope: string): string {
  const key = `settings.server.scopes.${scope.replace(/^studio\./, "")}`;
  return te(key) ? t(key) : scope;
}

async function check() {
  checking.value = true;
  error.value = "";
  try {
    me.value = await api<Me>("/api/settings/radiomanager/me");
  } catch (e) {
    me.value = null;
    error.value = (e as Error).message;
  } finally {
    checking.value = false;
  }
}

onMounted(async () => {
  try {
    server.value = await api<Server>("/api/settings/radiomanager");
    if (server.value.connected) await check();
  } catch (e) {
    toast((e as Error).message, true);
  }
});

async function connect() {
  busy.value = true;
  try {
    server.value = await putJson<Server>("/api/settings/radiomanager", { url: url.value, token: token.value });
    token.value = "";
    await check();
  } catch (e) {
    toast((e as Error).message, true);
  } finally {
    busy.value = false;
  }
}

async function disconnect() {
  server.value = await del<Server>("/api/settings/radiomanager");
  me.value = null;
  error.value = "";
}
</script>

<template>
  <div v-if="server" class="field">
    <label>{{ t("settings.server.title") }}</label>
    <span class="hint">{{ t("settings.server.hint") }}</span>
    <div v-if="!server.connected" class="row">
      <input v-model="url" class="input" :placeholder="t('settings.server.urlPlaceholder')" @keydown.enter="connect">
      <input v-model="token" type="password" class="input" :placeholder="t('settings.server.tokenPlaceholder')" @keydown.enter="connect">
      <button class="btn lg" :disabled="busy || !url.trim() || !token.trim()" @click="connect">{{ t("settings.server.connect") }}</button>
    </div>
    <template v-else>
      <div class="linked">
        <span class="l">{{ me?.name || server.url }}</span>
        <span class="muted"><template v-if="me?.name">{{ server.url }} · </template><span class="mono">{{ server.token_hint }}</span></span>
        <span v-if="checking" class="spinner" />
        <button v-else class="link-btn small" @click="check">{{ t("settings.server.test") }}</button>
        <button class="link-btn small" @click="disconnect">{{ t("settings.disconnect") }}</button>
      </div>
      <div v-if="error" class="state err">{{ t("settings.server.failed", { error }) }}</div>
      <template v-else-if="me">
        <div class="state">
          <template v-if="me.scopes.length">{{ t("settings.server.rights") }} {{ me.scopes.map(scopeLabel).join(" · ") }}</template>
          <template v-else>{{ t("settings.server.noRights") }}</template>
        </div>
        <div v-if="!me.storage_ready" class="state err">{{ t("settings.server.storageMissing") }}</div>
        <StudioOrders v-if="me.scopes.includes('studio.orders')" />
        <StudioPower v-if="me.scopes.includes('studio.orders')" />
      </template>
    </template>
  </div>
</template>

<style scoped>
.field { display: flex; flex-direction: column; gap: 8px; }
.field label { font-size: 13.5px; font-weight: 600; }
.hint { font-size: 12.5px; color: var(--faint); margin-top: -4px; }
.row { display: flex; gap: 6px; }
.row .input { flex: 1; min-width: 0; height: 40px; }
.linked { display: flex; align-items: center; gap: 10px; padding: 8px 12px; border: 1px solid var(--line); border-radius: 4px; font-size: 13px; }
.linked .l { font-weight: 600; color: var(--ink); }
.linked .muted { flex: 1; font-size: 12px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.small { font-size: 12.5px; }
.state { font-size: 13px; color: var(--muted); }
.state.err { color: var(--red-dark); }
</style>
