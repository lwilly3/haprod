import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.modules.series import orders

ORDER = {"order_id": 7, "subject": "Le cacao monte", "sources": ["https://a/1"], "angle": "Pourquoi maintenant",
         "instructions": "ton posé", "language": "fr", "requested_by": "agent", "deadline": None}


class Context:
    def __init__(self, order):
        self.payload, self.state, self.progress = {"order": order}, {}, 0.0

    def set_status(self, status): pass
    def save(self, force=False): pass
    def check_cancel(self): pass


class Job:
    def __init__(self, finished=True):
        self.finished, self.state, self.progress, self.status = finished, {}, 0.0, "done"


class OrderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls, self.queue, self.created, self.fail = [], {"claimed": [], "waiting": [ORDER], "poll_seconds": 120}, [], {}
        self.meta, self.settings = {}, {"revision": 1, "trial": False, "pause": {"requested": False}, "emergency": {"paused": False}}

        def call(method, path, body=None, timeout=20):
            self.calls.append((method, path, body))
            if path in self.fail:
                failure = self.fail[path]
                raise failure if isinstance(failure, Exception) else ValueError(failure)
            if path == "/studio/contact":
                return {**self.queue, "server_time": "2026-12-08T13:05:00Z", "settings": self.settings}
            return self.queue if path == "/studio/orders" else {}

        for target, name, value in [
                (orders, "FILE", Path(tmp.name) / "orders.json"), (orders.radiomanager, "call", call),
                (orders.radiomanager, "settings", lambda: {"url": "u", "token": "t"}),
                (orders, "_series", lambda: [{"id": "serie", "name": "Récits"}]), (orders, "_job", lambda: None),
                (orders.jobs, "set_meta", self.meta.__setitem__), (orders.jobs, "get_meta", self.meta.get),
                (orders.update, "_git", lambda *args, **more: "a1b2c3d"), (orders, "_VERSION", []),
                (orders.jobs, "create", lambda *args: self.created.append(args)),
                (orders.settings, "language", lambda: "fr"), (orders.projects, "exists", lambda pid: True),
                (orders, "_chain", lambda ctx, oid, pid: self.calls.append(("chain", pid, None))),
                (orders, "_repair", lambda ctx, oid, pid, instruction="": self.calls.append(("repair", pid, instruction)) or False),
                (orders, "_deliver", lambda ctx, oid, pid: 31),
                # la réception des chroniques est coupée : elle a ses propres tests (test_chronicle_orders.py)
                (orders._chronicles(), "enabled", lambda: False), (orders._chronicles(), "view", lambda: {})]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def posts(self):
        return [(path, body) for method, path, body in self.calls if method == "POST"]

    def contacts(self):
        return [body for method, path, body in self.calls if path == "/studio/contact"]

    def test_nothing_is_taken_until_the_author_turns_orders_on(self):
        # le studio se déclare « en pause sur place », mais ne prend rien
        self.assertIsNone(orders.check())
        self.assertEqual([path for _, path, _ in self.calls], ["/studio/contact"])
        self.assertEqual((self.contacts()[0]["state"], self.contacts()[0]["state_origin"]), ("paused", "local"))
        self.assertEqual(self.created, [])
        with self.assertRaisesRegex(ValueError, "série"):
            orders.save(True, None)
        with self.assertRaisesRegex(ValueError, "sans tournage"):
            orders.save(True, "autre")
        orders.save(True, "serie")
        self.assertEqual(orders.check()["order_id"], 7)
        self.assertEqual(self.created[0][1:3], (orders.KIND, {"order": ORDER}))

    def test_an_order_already_claimed_comes_first_and_one_runs_at_a_time(self):
        orders.save(True, "serie")
        self.queue["claimed"] = [{**ORDER, "order_id": 3}]
        self.assertEqual(orders.check()["order_id"], 3)
        with patch.object(orders, "_job", lambda: Job(finished=False)):
            self.assertIsNone(orders.check())
        self.queue.update(claimed=[], waiting=[])
        self.assertIsNone(orders.check())

    def test_a_delivered_order_is_logged_and_resumes_on_its_project(self):
        orders.save(True, "serie")
        orders._slot(7, project="projet")
        ctx = Context(ORDER)
        orders.run(ctx)
        self.assertEqual(self.posts(), [("/studio/orders/7/claim", None), ("/studio/orders/7/progress", {"step": "rendered"})])
        # le short fait, un passage non dit est corrigé une fois avant le dépôt
        self.assertEqual([c[0] for c in self.calls if c[0] in ("chain", "repair")], ["chain", "repair"])
        entry = orders.view()["log"][0]
        self.assertEqual((entry["status"], entry["short_id"], entry["project"], entry["requested_by"]), ("delivered", 31, "projet", "agent"))
        self.assertEqual(orders._read()["open"], {})

    def test_refusals_reach_the_server_with_a_reason(self):
        orders.save(True, "serie")
        cases = [({**ORDER, "deadline": "2020-01-01T00:00:00Z"}, "deadline_passed"), ({**ORDER, "language": "en"}, "other")]
        for order, reason in cases:
            self.calls.clear()
            orders.run(Context(order))
            self.assertEqual(self.posts()[-1][1]["reason"], reason)
        with patch.object(orders, "_propose", side_effect=orders.Refused("unreadable_source", "illisible")):
            self.calls.clear()
            orders.run(Context(ORDER))
        self.assertEqual(self.posts()[-1], ("/studio/orders/7/refuse", {"reason": "unreadable_source", "detail": "illisible"}))
        self.assertEqual([e["status"] for e in orders.view()["log"]], ["refused"] * 3)

    def test_a_breakdown_keeps_the_order_for_the_next_round_then_gives_up(self):
        orders.save(True, "serie")
        orders._slot(7, project="projet")
        with patch.object(orders, "_deliver", side_effect=RuntimeError("serveur injoignable")):
            for _ in range(orders.ATTEMPTS):
                with self.assertRaisesRegex(RuntimeError, "injoignable"):
                    orders.run(Context(ORDER))
            self.assertEqual(orders._read()["open"]["7"]["attempts"], orders.ATTEMPTS)
            self.assertEqual(orders.view()["log"], [])
            orders.run(Context(ORDER))
        path, body = self.posts()[-1]
        self.assertEqual((path, body["reason"]), ("/studio/orders/7/refuse", "other"))
        self.assertIn("injoignable", body["detail"])

    def test_a_rework_order_reopens_the_refused_short_instead_of_making_a_new_one(self):
        orders.save(True, "serie")
        stored = {}

        class Editing:
            def __enter__(self): return stored
            def __exit__(self, *args): return False

        rework = {**ORDER, "order_id": 9, "instructions": "Reformule la question finale",
                  "rework": {"short_id": 4, "client_ref": "projet", "alerts": [{"code": "voice_missing_words", "message": "…"}]}}
        remade = []
        with patch.object(orders.projects, "editing", lambda pid: Editing()), \
                patch.object(orders, "_propose", side_effect=AssertionError("une reprise ne crée pas de projet")), \
                patch.object(orders, "_remake", lambda ctx, oid, pid, **options: remade.append(options)):
            # un passage non dit : la consigne de la personne corrige sa séquence, le script n'est pas réécrit
            with patch.object(orders, "_repair", lambda ctx, oid, pid, instruction="": True):
                orders.run(Context(rework))
            self.assertEqual((stored["order"]["id"], remade), (9, []))
            self.assertEqual(orders.view()["log"][0]["project"], "projet")
            # aucun passage en cause : les consignes servent à réécrire le script
            orders.run(Context({**rework, "order_id": 10}))
            self.assertEqual(remade, [{"rewrite": True, "full": True, "montage": "Reformule la question finale"}])
            # ni défaut ni consigne : rien à corriger
            orders.run(Context({**rework, "order_id": 11, "instructions": ""}))
            self.assertEqual(self.posts()[-1][1]["reason"], "other")
        with patch.object(orders.projects, "exists", lambda pid: False):
            orders.run(Context({**rework, "order_id": 12}))
        self.assertIn("n'existe pas", self.posts()[-1][1]["detail"])

    def test_remarks_are_applied_on_their_sequence_and_reported(self):
        from studio.modules.projects import visuals, visuals_search, voiceover, voiceover_chain

        orders.save(True, "serie")
        stored, remade, reworded, planned, resaid = {}, [], [], [], []
        texts = {"s1": "Un.", "s2": "Deux.", "s3": "Trois."}
        images = [{"id": "a", "file": "a.jpg", "sequence": "s2", "pinned": False, "found": {}, "checked": True},
                  {"id": "b", "file": "b.jpg", "sequence": "s2", "pinned": False, "found": {}, "checked": True},
                  {"id": "c", "file": "c.jpg", "sequence": "s3", "pinned": True}]

        class Editing:
            def __enter__(self): return stored
            def __exit__(self, *args): return False

        def reword(ctx, oid, pid, sid, wish):
            reworded.append((sid, wish))
            return {"s1": True, "s2": False}[sid]

        def search(pid, auto, sequence=None, hint="", review=False):
            # la recherche d'une séquence détache ce qui n'est pas épinglé, puis pose ce qu'elle trouve
            if sequence == "s3":
                raise ValueError("40 images au plus")
            for v in images:
                if v["sequence"] == sequence and not v["pinned"]:
                    v["sequence"] = None
            images.append({"id": "n", "file": "n.jpg", "sequence": sequence, "pinned": False, "found": {}, "checked": True, "review": True})

        remarks = [{"id": 1, "sequence_id": "s1", "at": None, "type": "text", "text": "Dire milliards."},
                   {"id": 2, "sequence_id": "s2", "at": None, "type": "voice", "text": "Le mot budget manque."},
                   {"id": 3, "sequence_id": "s2", "at": None, "type": "text", "text": "Autre chose."},
                   {"id": 4, "sequence_id": "s2", "at": None, "type": "image", "action": "replace", "image_id": "a", "text": "Le Sénat"},
                   {"id": 5, "sequence_id": "s3", "at": None, "type": "image", "image_id": "c", "text": "Autre photo"},
                   {"id": 6, "sequence_id": "parti", "at": None, "type": "voice", "text": "…"},
                   {"id": 7, "sequence_id": None, "at": 1.0, "type": "image", "action": "remove", "text": ""},
                   {"id": 8, "sequence_id": "s1", "at": None, "type": "carte", "text": "…"}]
        order = {**ORDER, "order_id": 20, "instructions": "",
                 "rework": {"short_id": 4, "client_ref": "projet", "alerts": [], "rewrite": False, "remarks": remarks}}
        with patch.object(orders.projects, "editing", lambda pid: Editing()), \
                patch.object(orders, "_remake", lambda ctx, oid, pid, **options: remade.append(options)), \
                patch.object(orders, "_reword", reword), patch.object(orders, "_unsaid", lambda pid: []), \
                patch.object(orders, "_wait", lambda *args: Job()), patch.object(orders, "_spans", lambda pid: {"s1": [0, 4], "s2": [4, 9]}), \
                patch.object(voiceover, "sequences", lambda pid: [{"id": k, "title": k, "text": v} for k, v in texts.items()]), \
                patch.object(voiceover, "start_voice", lambda pid, ids: resaid.append(ids)), \
                patch.object(voiceover, "_job", lambda pid, kind: Job()), \
                patch.object(voiceover_chain, "_plan", lambda ctx, pid, montage: planned.append(montage)), \
                patch.object(visuals, "_read", lambda pid: images), patch.object(visuals, "_write", lambda pid, items: None), \
                patch.object(visuals_search, "start", search), patch.object(visuals_search, "_job", lambda pid: Job()), \
                patch.object(visuals_search, "view", lambda pid: {"sequences": {}}):
            orders.run(Context(order))
            result = {r["id"]: (r["status"], r["note"]) for r in stored["order"]["rework_result"]}
            # le texte et la voix : une seule réécriture par séquence, avec toutes ses remarques
            self.assertEqual([sid for sid, _ in reworded], ["s1", "s2"])
            self.assertIn("Le mot budget manque.", reworded[1][1])
            self.assertIn("Autre chose.", reworded[1][1])
            self.assertEqual(result[1], ("applied", None))
            # un texte resté le même : la voix est refaite quand même, la correction de texte n'est pas faite
            self.assertEqual((result[2][0], result[3][0], resaid), ("applied", "not_applied", [["s2"]]))
            # l'image visée cède sa place à la nouvelle, au même rang ; sa voisine ne bouge pas
            self.assertEqual(result[4], ("applied", None))
            self.assertEqual([(v["id"], v["sequence"], v["pinned"]) for v in images[:3]],
                             [("n", "s2", True), ("a", None, False), ("b", "s2", False)])
            # rien de trouvé : l'ancienne image reste, et la remarque le dit
            self.assertEqual((result[5][0], images[3]["sequence"], images[3]["pinned"]), ("not_applied", "s3", True))
            self.assertIn("l'ancienne image reste", result[5][1])
            # une séquence qui n'est plus là, un type inconnu : dits, sans refuser la commande
            self.assertIn("n'est plus dans le projet", result[6][1])
            self.assertIn("type", result[8][1])
            # un instant désigne sa séquence ; elle ne montre aucune image à retirer
            self.assertEqual(result[7], ("not_applied", "la séquence ne montre aucune image"))
            # le script n'est pas réécrit, et sans consigne générale aucun réglage ne bouge
            self.assertEqual((remade, planned), ([{}], []))
            self.assertEqual(self.posts()[-1][0], "/studio/orders/20/progress")
            # aucune remarque applicable : la commande est refusée, avec la raison
            orders.run(Context({**order, "order_id": 21, "rework": {**order["rework"], "remarks": remarks[5:6]}}))
            self.assertEqual(self.posts()[-1][0], "/studio/orders/21/refuse")
            self.assertIn("n'est plus dans le projet", self.posts()[-1][1]["detail"])
            # les consignes générales règlent le short sans réécrire le script ; « tout refaire » le réécrit
            orders.run(Context({**order, "order_id": 22, "instructions": "Plus posé", "rework": {**order["rework"], "remarks": []}}))
            self.assertEqual((remade[-1], planned), ({}, ["Plus posé"]))
            orders.run(Context({**order, "order_id": 23, "instructions": "Plus posé", "rework": {**order["rework"], "rewrite": True}}))
            self.assertEqual(remade[-1], {"rewrite": True, "full": True, "montage": "Plus posé"})

    def test_a_reworded_sequence_keeps_its_images(self):
        from studio.modules.projects import visuals, voiceover, voiceover_chain

        texts = {"s1": "Avant."}
        images = [{"id": "a", "sequence": "s1", "pinned": False}, {"id": "b", "sequence": None, "pinned": False}]

        def rewrite(pid, sid, instruction, limit=0):
            # la réécriture change le texte et détache l'image que l'assistant avait posée
            texts[sid], images[0]["sequence"] = "Après.", None

        with patch.object(voiceover, "sequences", lambda pid: [{"id": k, "title": "", "text": v} for k, v in texts.items()]), \
                patch.object(visuals, "_read", lambda pid: images), patch.object(visuals, "_write", lambda pid, items: None), \
                patch.object(voiceover_chain, "start_rewrite", rewrite), patch.object(orders, "_wait", lambda *args: Job()):
            self.assertTrue(orders._reword(Context(ORDER), 7, "projet", "s1", "Reformule"))
        self.assertEqual([v["sequence"] for v in images], ["s1", None])

    def test_the_studio_says_what_it_is_and_what_it_is_doing(self):
        orders.save(True, "serie", "  Mac du   studio ")
        orders.check()
        said = self.contacts()[0]
        self.assertEqual((said["contract"], said["state"], said["capabilities"]), (3, "ready", ["pause", "emergency", "rework_remarks", "cancel"]))
        self.assertEqual(said["installation"]["name"], "Mac du studio")
        self.assertEqual(said["installation"]["version"], "a1b2c3d")
        self.assertIn(said["installation"]["platform"], ("macos", "windows", "linux"))
        # en fabrication : le contact a lieu quand même, avec l'étape et l'avancement, et rien d'autre n'est pris
        running = Job(finished=False)
        running.state, running.progress = {"order": {"order_id": 7}, "told": ["voiced", "written"]}, 0.6
        self.created.clear()
        with patch.object(orders, "_job", lambda: running):
            self.assertIsNone(orders.check())
        said = self.contacts()[-1]
        self.assertEqual((said["state"], said["current"]), ("busy", {"order_id": 7, "progress": 60, "step": "voiced"}))
        self.assertEqual(self.created, [])
        # la série archivée : bloqué
        with patch.object(orders, "_series", lambda: []):
            orders.check()
        self.assertEqual(self.contacts()[-1]["state"], "blocked")
        # la dernière panne part sans chemin de cette machine
        self.meta["orders_error"] = {"at": 0, "message": f"fichier illisible : {orders.DATA_DIR}/projets/x.mp4"}
        orders.check()
        self.assertEqual(self.contacts()[-1]["last_error"], {"at": "1970-01-01T00:00:00Z", "message": "fichier illisible : …/projets/x.mp4"})

    def test_a_pause_asked_by_the_newsroom_stops_new_orders_but_not_the_one_held(self):
        orders.save(True, "serie")
        self.settings["pause"] = {"requested": True, "scope": "installation", "by": "Awa", "since": "2026-12-08T13:00:00Z", "reason": "maintenance"}
        self.assertIsNone(orders.check())
        self.assertEqual(self.created, [])
        self.assertEqual(orders.view()["server"]["pause"], {"scope": "installation", "by": "Awa", "since": "2026-12-08T13:00:00Z", "reason": "maintenance"})
        # au contact suivant, le studio se dit en pause à la demande du serveur
        orders.check()
        said = self.contacts()[-1]
        self.assertEqual((said["state"], said["state_origin"], said["state_reason"]), ("paused", "server", "maintenance"))
        # la commande qu'il tient déjà est terminée
        self.queue["claimed"] = [{**ORDER, "order_id": 3}]
        self.assertEqual(orders.check()["order_id"], 3)
        # la pause levée, il reprend
        self.queue["claimed"], self.settings["pause"] = [], {"requested": False}
        self.assertEqual(orders.check()["order_id"], 7)
        self.assertIsNone(orders.view()["server"]["pause"])

    def test_a_refusal_to_claim_under_a_pause_is_not_a_breakdown(self):
        orders.save(True, "serie")
        orders._slot(7, project="projet", attempts=1)
        for code in orders.NOT_NOW:
            self.fail["/studio/orders/7/claim"] = orders.radiomanager.Failed("pas maintenant", 409, code)
            orders.run(Context(ORDER))
        # ni refus envoyé, ni panne comptée : le travail déjà fait attend la reprise
        self.assertEqual(len(self.posts()), 2)
        self.assertEqual(orders._read()["open"]["7"], {"project": "projet", "attempts": 1})
        self.assertNotIn("orders_error", self.meta)

    def test_a_server_without_the_contact_is_read_as_before(self):
        orders.save(True, "serie")
        self.fail["/studio/contact"] = orders.radiomanager.Failed("inconnu", 404, missing=True)
        self.assertEqual(orders.check()["order_id"], 7)
        self.assertEqual([path for _, path, _ in self.calls], ["/studio/contact", "/studio/orders"])
        self.assertFalse(orders.view()["server"]["contact"])
        # le contact n'est pas retenté à chaque tour, mais il l'est plus tard : le serveur a pu être mis à jour
        self.calls.clear()
        orders.check()
        self.assertEqual([path for _, path, _ in self.calls], ["/studio/orders"])
        self.meta["orders_server"]["at"] -= orders.RETRY_CONTACT + 1
        del self.fail["/studio/contact"]
        orders.check()
        self.assertTrue(orders.view()["server"]["contact"])
        # une autre panne du contact n'est pas un serveur ancien : elle remonte
        self.fail["/studio/contact"] = orders.radiomanager.Failed("le serveur a répondu 500", 500)
        with self.assertRaisesRegex(ValueError, "500"):
            orders.check()

    def test_an_order_taken_elsewhere_is_left_alone(self):
        orders.save(True, "serie")
        self.fail["/studio/orders/7/claim"] = "Cette commande n'est plus disponible"
        orders.run(Context(ORDER))
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(orders.view()["log"], [])

    def test_the_brief_carries_subject_and_angle_as_data(self):
        brief = orders._brief({**ORDER, "subject": "Le  cacao\nmonte"})
        self.assertIn("Subject: Le cacao monte", brief)
        self.assertIn("Angle: Pourquoi maintenant", brief)
        self.assertIn("not facts", brief)


if __name__ == "__main__":
    unittest.main()
