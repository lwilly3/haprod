import { createRouter, createWebHistory } from "vue-router";
import { t } from "./i18n";

// meta.title : une clé de traduction

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", name: "home", component: () => import("./pages/HomePage.vue"), meta: { title: "nav.projects" } },
    { path: "/nouveau", name: "new", component: () => import("./pages/NewProjectPage.vue"), meta: { title: "nav.newProject" } },
    { path: "/series/propositions", name: "proposals", component: () => import("./pages/ProposalsPage.vue"), meta: { title: "nav.series" } },
    { path: "/chroniques/:cid?", name: "chronicles", component: () => import("./pages/ChroniclesPage.vue"), meta: { title: "nav.chronicles" } },
    { path: "/production", name: "production", component: () => import("./pages/ProductionPage.vue"), meta: { title: "nav.production" } },
    { path: "/series", name: "series", component: () => import("./pages/SeriesPage.vue"), meta: { title: "nav.series" } },
    { path: "/bibliotheque", name: "library", component: () => import("./pages/LibraryPage.vue"), meta: { title: "nav.library" } },
    { path: "/settings/:tab(channel|publish|voices|pronunciation|motion|services|storage|interface)?", name: "settings", component: () => import("./pages/SettingsPage.vue"), meta: { title: "nav.settings" } },
    { path: "/reglages", redirect: "/settings" },
    { path: "/p/:pid", name: "project", component: () => import("./project/OverviewPage.vue") },
    { path: "/p/:pid/brief", name: "brief", component: () => import("./pages/NewProjectPage.vue"), meta: { title: "nav.brief" } },
    { path: "/p/:pid/ressources", name: "resources", component: () => import("./project/ResourcesPage.vue"), meta: { title: "nav.media" } },
    { path: "/p/:pid/sans-tournage", name: "voiceover", component: () => import("./project/VoiceoverPage.vue"), meta: { title: "voiceover.title" } },
    { path: "/p/:pid/:step", name: "step", component: () => import("./project/ProjectPage.vue") },
    // plein écran, sans la barre du haut (bare) : pensé pour le téléphone
    { path: "/prompteur", name: "prompteur-list", component: () => import("./pages/PrompteurPage.vue"), meta: { bare: true } },
    { path: "/prompteur/:pid", name: "prompteur", component: () => import("./pages/PrompteurPage.vue"), meta: { bare: true } },
    { path: "/:pathMatch(.*)*", redirect: "/" },
  ],
});

router.afterEach((to) => {
  if (typeof to.meta.title === "string") document.title = `${t(to.meta.title)} · Daryl`;
});
