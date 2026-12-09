"""Le dépôt d'un short, contre un faux serveur qui parle le contrat version 1 et un faux stockage reprenable."""
import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from studio.core import radiomanager
from studio.modules.projects import voiceover_deposit as deposit

TOKEN = "rmk_" + "a" * 40
TEXTS = {"youtube": {"title": "Titre", "text": "Texte YouTube", "tags": ["a"]},
         "facebook": {"title": "Accroche", "text": "Texte Facebook", "tags": []},
         "instagram": {"title": "", "text": "Texte Instagram", "tags": ["cacao", "economie"]},
         "tiktok": {"title": "", "text": "", "tags": ["cacao"]}}


class Server:
    """L'état du faux serveur : ce qu'il a reçu, et les pannes à jouer."""

    def __init__(self):
        self.me = {"contract_version": 1, "name": "Studio", "scopes": ["studio.submit"], "storage_ready": True,
                   "limits": {"max_file_bytes": 50 * 1024 * 1024, "formats": ["9x16", "4x5"],
                              "platforms": ["facebook", "instagram", "tiktok"]}}
        self.uploads: dict[int, dict] = {}
        self.shorts: dict[int, dict] = {}
        self.drop_chunks = 0      # couper la connexion sur les n prochains morceaux, après les avoir gardés
        self.lose_declarations = 0  # créer le short puis couper avant de répondre
        self.authorized_puts = 0


def handler(state: Server):
    class Handler(BaseHTTPRequestHandler):
        def _json(self, code, body):
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self):
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def _allowed(self):
            if self.headers.get("Authorization") == f"Bearer {TOKEN}":
                return True
            self._json(401, {"detail": "jeton invalide"})
            return False

        def do_GET(self):
            if not self._allowed():
                return
            if self.path == "/studio/me":
                return self._json(200, state.me)
            short = state.shorts.get(int(self.path.rsplit("/", 1)[1]))
            self._json(200, {"short_id": short["id"], "client_ref": short["body"]["client_ref"], "status": "published",
                             "review_comment": "ok", "superseded_by": None,
                             "results": [{"platform": "facebook", "account": "Radio", "status": "published", "url": "https://fb/1"}]})

        def do_POST(self):
            if not self._allowed():
                return
            body = json.loads(self._body())
            if self.path == "/studio/shorts/uploads":
                uid = 400 + len(state.uploads)
                state.uploads[uid] = {**body, "data": b"", "done": False}
                return self._json(201, {"upload_id": uid, "upload_url": f"http://127.0.0.1:{self.server.server_port}/drive/{uid}",
                                        "expires_at": "2026-12-07T21:00:00Z"})
            ids = body["upload_ids"]
            for short in state.shorts.values():
                if short["body"]["upload_ids"] == ids:
                    return self._json(200, {"short_id": short["id"], "status": "received", "warnings": []})
            for uid in ids:
                up = state.uploads[uid]
                if not up["done"] or len(up["data"]) != up["size"] or hashlib.md5(up["data"]).hexdigest() != up["md5"]:
                    return self._json(422, {"detail": "le fichier ne correspond pas"})
            sid = 80 + len(state.shorts)
            state.shorts[sid] = {"id": sid, "body": body}
            if state.lose_declarations:
                state.lose_declarations -= 1
                self.connection.close()
                return
            self._json(201, {"short_id": sid, "status": "received", "warnings": ["Reel Facebook impossible"]})

        def do_PUT(self):
            up = state.uploads[int(self.path.rsplit("/", 1)[1])]
            if self.headers.get("Authorization"):
                state.authorized_puts += 1
            spec, total = self.headers["Content-Range"].removeprefix("bytes ").split("/")
            data = self._body()
            if spec != "*":
                start = int(spec.split("-")[0])
                up["data"] = up["data"][:start] + data
                if state.drop_chunks:
                    state.drop_chunks -= 1
                    self.connection.close()
                    return
            if len(up["data"]) == int(total):
                up["done"] = True
                return self._json(200, {"id": "drive-file"})
            self.send_response(308)
            if up["data"]:
                self.send_header("Range", f"bytes=0-{len(up['data']) - 1}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    return Handler


class Context:
    def __init__(self, pid):
        self.payload, self.state, self.progress = {"project": pid}, {}, 0.0

    def set_status(self, status): pass
    def save(self, force=False): pass
    def check_cancel(self): pass


class ShortDepositTests(unittest.TestCase):
    def setUp(self):
        self.state = Server()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.state))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "export"
        self.folder.mkdir()
        self.files = {"9x16": bytes(range(256)) * 9000, "4x5": b"quatre-cinq" * 5000}  # 2,3 Mo et 55 Ko
        for name, data in self.files.items():
            (self.folder / f"short-{name}.mp4").write_bytes(data)
        (self.folder / "export.json").write_text(json.dumps({"at": 1, "short": 123, "files": [], "texts": TEXTS}))
        from studio.modules.projects import grounding, service, visuals, voiceover, voiceover_export
        for target, name, value in [
                (radiomanager, "FILE", Path(tmp.name) / "radiomanager.json"), (radiomanager, "CHUNK", 1024 * 1024),
                (radiomanager.time, "sleep", lambda s: None),
                (voiceover_export, "_dir", lambda pid: self.folder),
                (service, "load", lambda pid: {"title": " Le cacao "}),
                (voiceover, "_read", lambda pid: {"render": {"seconds": 47.23}}),
                (grounding, "checks", lambda pid: [{"text": " Chiffre  à vérifier ", "done": False}, {"text": "Vu", "done": True},
                                                   {"text": "1) Doublon possible. 2) Sujet sensible : " + "long " * 150, "done": False}]),
                (grounding, "links", lambda pid: [{"title": "Reuters", "url": "https://r/1"}, {"title": "", "url": "https://r/2"}]),
                (visuals, "credits", lambda pid: ["Photo : Jane Doe, CC BY-SA 4.0"]),
                (visuals, "view", lambda pid: {"to_review": 2})]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        radiomanager.save(f"http://127.0.0.1:{self.server.server_port}", TOKEN)

    def test_deposit_follows_the_contract(self):
        deposit.run(Context("projet-cacao"))
        short = self.state.shorts[80]["body"]
        self.assertEqual(short["upload_ids"], [400, 401])
        self.assertEqual([self.state.uploads[i]["format"] for i in (400, 401)], ["9x16", "4x5"])
        self.assertEqual(self.state.uploads[400]["data"], self.files["9x16"])
        self.assertEqual(self.state.authorized_puts, 0)  # l'adresse d'envoi ne reçoit pas le jeton du studio
        self.assertEqual(short["client_ref"], "projet-cacao")
        self.assertEqual(short["title"], "Le cacao")
        self.assertEqual(short["duration_seconds"], 47.2)
        # l'accroche ouvre le texte, YouTube a son titre à part ; une plateforme sans texte reste ici
        self.assertEqual(short["texts"], {"facebook": {"text": "Accroche\n\nTexte Facebook", "tags": []},
                                          "instagram": {"text": "Texte Instagram", "tags": ["cacao", "economie"]},
                                          "youtube": {"title": "Titre", "text": "Texte YouTube", "tags": ["a"]}})
        self.assertEqual(short["sources"], [{"label": "Reuters", "url": "https://r/1"}, {"label": "https://r/2", "url": "https://r/2"}])
        self.assertEqual(short["credits"], [{"label": "Photo : Jane Doe, CC BY-SA 4.0"}])
        self.assertFalse(short["images_reviewed"])
        # les points du script restés ouverts partent ; un short fait sans commande n'en porte pas
        # un point qui en numérote deux part en deux entrées, coupées à un mot entier
        self.assertEqual(short["open_checks"][:2], ["Chiffre à vérifier", "Doublon possible."])
        self.assertTrue(short["open_checks"][2].startswith("Sujet sensible : long") and short["open_checks"][2].endswith("long"))
        self.assertLessEqual(len(short["open_checks"][2]), 500)
        # sans passage non dit, aucun défaut n'est signalé
        self.assertNotIn("alerts", short)
        with patch.object(deposit.voiceover, "_read", lambda pid: {"render": {"missing": ["réforme ou (vers 44.4 s)"]}}):
            self.assertEqual(deposit.alerts("p"), [{"code": "voice_missing_words",
                             "message": "La voix ne dit pas « réforme ou », vers 44,4 s du short : à écouter avant toute décision."}])
        # le découpage gardé par le rendu part avec le dépôt ; une alerte désigne sa séquence
        from studio.modules.projects import visuals
        self.assertNotIn("sequences", short)
        self.assertNotIn("rework_result", short)
        render = {"missing": ["réforme ou (vers 6.4 s)"], "spans": {"s1": [0, 4.21], "s2": [4.5, 9]}, "images": {"s2": ["a", "parti"]}}
        with patch.object(deposit.voiceover, "_read", lambda pid: {"render": render}), \
                patch.object(deposit.voiceover, "sequences", lambda pid: [{"id": "s1", "title": "Accroche", "text": "Un."},
                                                                          {"id": "s2", "title": "", "text": "Deux."}]), \
                patch.object(visuals, "_read", lambda pid: [{"id": "a", "caption": " Le  Sénat ", "name": "a.jpg"}]):
            self.assertEqual(deposit.sequences("p"), [
                {"id": "s1", "title": "Accroche", "text": "Un.", "start": 0.0, "end": 4.21, "images": []},
                {"id": "s2", "title": "", "text": "Deux.", "start": 4.5, "end": 9.0, "images": [{"id": "a", "label": "Le Sénat"}]}])
            self.assertEqual(deposit.alerts("p")[0]["sequence_id"], "s2")
        done = {"order": {"id": 12, "rework_result": [{"id": 1, "status": "applied", "note": None},
                                                      {"id": 2, "status": "not_applied", "note": " Aucune  image "}, {"id": "x"}]}}
        self.assertEqual(deposit.rework_result(done), [{"id": 1, "status": "applied", "note": None},
                                                       {"id": 2, "status": "not_applied", "note": "Aucune image"}])
        self.assertIsNone(short["order_id"])
        self.assertEqual(deposit.declaration("p", {"order": {"id": 12}}, TEXTS, ["facebook"], [1])["order_id"], 12)
        # sans texte dit ni sujet connus, ces champs facultatifs ne partent pas
        self.assertNotIn("script", short)
        self.assertNotIn("topic", short)
        done = deposit.view("projet-cacao")["done"]
        self.assertEqual((done["short_id"], done["stale"], done["warnings"]), (80, False, ["Reel Facebook impossible"]))
        self.assertEqual(done["remote"]["status"], "received")
        deposit.refresh("projet-cacao")
        remote = deposit.view("projet-cacao")["done"]["remote"]
        self.assertEqual((remote["status"], remote["review_comment"], remote["results"][0]["url"]), ("published", "ok", "https://fb/1"))
        # la sortie refaite : le serveur a l'ancien short
        (self.folder / "export.json").write_text(json.dumps({"at": 2, "short": 456, "files": [], "texts": TEXTS}))
        self.assertTrue(deposit.view("projet-cacao")["done"]["stale"])

    def test_youtube_takes_its_title_apart_within_its_limits(self):
        # le texte d'un réseau où le serveur ne publie pas encore part aussi : il sera là le jour venu
        self.state.me["limits"]["platforms"] = ["facebook", "instagram", "youtube"]
        texts = {**TEXTS, "tiktok": {**TEXTS["tiktok"], "text": "Texte TikTok"}}
        (self.folder / "export.json").write_text(json.dumps({"at": 1, "short": 123, "files": [], "texts": texts}))
        deposit.run(Context("p"))
        texts = self.state.shorts[80]["body"]["texts"]
        self.assertEqual(texts["tiktok"], {"text": "Texte TikTok", "tags": ["cacao"]})
        self.assertEqual(texts["youtube"], {"title": "Titre", "text": "Texte YouTube", "tags": ["a"]})
        self.assertEqual(texts["facebook"]["text"], "Accroche\n\nTexte Facebook")
        long = deposit._youtube({"title": "Un <b>titre</b> " + "très " * 30, "text": "mot " * 2000,
                                 "tags": ["cacao du Cameroun"] + ["x" * 100] * 6}, ["Photo : Jane Doe"] * 3)
        self.assertLessEqual(len(long["title"]), 100)
        self.assertNotRegex(long["title"], "[<>]")
        self.assertTrue(long["title"].startswith("Un btitre/b très"))
        self.assertLessEqual(len(long["text"]) + 3 * len("Photo : Jane Doe") + 40, 5000)
        self.assertTrue(long["text"].endswith("mot"))
        self.assertEqual(long["tags"], ["cacao du Cameroun"] + ["x" * 100] * 4)
        # sans titre, le champ ne part pas : le serveur prend le titre du short
        self.assertNotIn("title", deposit._youtube({"title": " ", "text": "Texte", "tags": []}, []))

    def test_the_spoken_text_and_the_subject_follow_the_short(self):
        from studio.modules.projects import voiceover
        from studio.modules.settings import service as settings
        state = {"render": {"seconds": 47.23, "print": "abc"}, "topic": "economie"}
        words = [("Le", 0, .2), ("cacao", .2, .7), ("monte.", .7, 1.204), ("Pourquoi", 1.5, 2), ("?", 2, 2.1), ("Voici", 2.4, 2.8)]
        short = self.folder.parent / "short"
        short.mkdir()
        (short / "captions.json").write_text(json.dumps({"groups": [
            {"words": [{"text": t, "start": a, "end": b} for t, a, b in words[:2]]},
            {"words": [{"text": t, "start": a, "end": b} for t, a, b in words[2:]]}]}))
        project = {"title": "Le cacao", "brief": {"idea": " Pourquoi le cacao\nmonte. "}}
        with patch.object(voiceover, "_read", lambda pid: state), patch.object(voiceover, "_dir", lambda pid: self.folder.parent), \
                patch.object(voiceover, "sequences", lambda pid: [{"id": "a", "text": "Le cacao monte."}, {"id": "b", "text": "Pourquoi ? Voici"}]), \
                patch.object(voiceover, "_voice", lambda data: None), patch.object(settings, "language", lambda: "fr"), \
                patch.object(voiceover, "_render_print", lambda *args: "abc"):
            body = deposit.declaration("p", project, TEXTS, ["facebook"], [1])
            self.assertEqual(body["script"], {"text": "Le cacao monte.\nPourquoi ? Voici", "language": "fr", "segments": [
                {"start": 0.0, "end": 1.2, "text": "Le cacao monte."}, {"start": 1.5, "end": 2.1, "text": "Pourquoi ?"},
                {"start": 2.4, "end": 2.8, "text": "Voici"}]})
            self.assertEqual(body["topic"], {"summary": "Pourquoi le cacao monte.", "category": "Économie"})
            # sans sous-titres lisibles, le texte part sans son découpage
            (short / "captions.json").write_text("{")
            self.assertEqual(set(deposit.spoken("p", project)), {"text", "language"})
            state["topic"] = "urgent"
            self.assertTrue(deposit.subject("p", {})["is_time_sensitive"])
            self.assertNotIn("summary", deposit.subject("p", {"brief": {"idea": "x" * 601}}))
        # le script a été retouché depuis le rendu : ce texte n'est pas celui de la vidéo, il ne part pas
        with patch.object(voiceover, "_read", lambda pid: state), patch.object(voiceover, "_voice", lambda data: None), \
                patch.object(voiceover, "sequences", lambda pid: [{"id": "a", "text": "Autre texte."}]), \
                patch.object(voiceover, "_render_print", lambda *args: "xyz"):
            self.assertIsNone(deposit.spoken("p", project))

    def test_upload_resumes_after_cuts_and_declaration_is_replayed(self):
        self.state.drop_chunks = 2
        self.state.lose_declarations = 1
        deposit.run(Context("p"))
        self.assertEqual(self.state.uploads[400]["data"], self.files["9x16"])
        self.assertEqual(len(self.state.shorts), 1)
        self.assertEqual(deposit.view("p")["done"]["short_id"], 80)

    def test_refusals(self):
        cases = [({"contract_version": 2}, "plus récente"), ({"scopes": []}, "droit de déposer"),
                 ({"storage_ready": False}, "stockage"),
                 ({"limits": {"max_file_bytes": 1000, "formats": ["9x16"]}}, "dépasse")]
        before = dict(self.state.me)
        for change, message in cases:
            self.state.me = {**before, **change}
            with self.assertRaisesRegex(RuntimeError, message):
                deposit.run(Context("p"))
        # une sortie sans aucun texte : rien à publier, rien ne part
        self.state.me = before
        (self.folder / "export.json").write_text(json.dumps({"at": 1, "short": 123, "files": [], "texts": {"tiktok": TEXTS["tiktok"]}}))
        with self.assertRaisesRegex(RuntimeError, "aucune des plateformes"):
            deposit.run(Context("p"))
        self.assertEqual((self.state.uploads, self.state.shorts), ({}, {}))
        self.assertIsNone(deposit.view("p")["done"])

    def test_only_the_formats_the_server_takes(self):
        self.state.me["limits"]["formats"] = ["9x16"]
        deposit.run(Context("p"))
        self.assertEqual(self.state.shorts[80]["body"]["upload_ids"], [400])

    def test_a_server_that_publishes_nowhere_yet_still_takes_the_short(self):
        # avant la publication vidéo, le serveur rend une liste vide : les textes des plateformes du contrat partent
        self.state.me["limits"]["platforms"] = []
        deposit.run(Context("p"))
        self.assertEqual(sorted(self.state.shorts[80]["body"]["texts"]), ["facebook", "instagram", "youtube"])


if __name__ == "__main__":
    unittest.main()
