import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.modules.chronicles import received, service
from studio.modules.series import orders

BLOCK = {
    "chronicle_id": 57, "day": "2026-12-13", "title": "Des pierres et des chemins",
    "published_text": "La chronique du soir — Des pierres et des chemins\n\nLe port vise trois millions de tonnes.\n\n"
                      "Autre sujet : la convocation.\n\nEt vous ?\n\n#ChroniqueDuSoir #RadioAudace",
    "published_parts": {"rubric": "La chronique du soir", "closing": "C'était la chronique du soir. À demain.",
                        "hashtags_line": "#ChroniqueDuSoir #RadioAudace"},
    "question": "Et vous ?",
    "topics": [{"id": "t1", "label": "Le port de Kribi", "articles": [1], "grave": False},
               {"id": "t2", "label": "La convocation", "articles": [2], "grave": False}],
    "paragraphs": [{"id": "p1", "text": "Le port vise trois millions de tonnes.", "topics": ["t1"], "articles": [1], "matches_published": True},
                   {"id": "p2", "text": "Autre sujet : la convocation.", "topics": ["t2"], "articles": [2], "matches_published": False}],
    "articles": [{"n": 1, "url": "https://www.radioaudace.com/kribi", "title": "Kribi", "source": "radioaudace.com", "text": "…",
                  "image": {"url": "https://www.radioaudace.com/kribi.jpg", "credit": "Radio Audace", "own": True}},
                 {"n": 2, "url": "https://presse.example/convocation", "title": "Convocation", "source": "Presse", "text": "…",
                  "image": {"url": "file:///etc/passwd", "credit": "x", "own": True}}],
    "acronyms": [{"acronym": "PAK", "meaning": "Port autonome de Kribi"}],
}
ORDER = {"order_id": 69, "kind": "chronicle", "subject": "Chronique du soir — Des pierres et des chemins", "language": "fr",
         "deadline": None, "trial": False, "rework": None, "chronicle": BLOCK, "previous_design": {"day": "2026-12-12", "base": "A", "thumbnail": "V1"},
         "design_rules": {"base": None, "excluded": ["V6"], "thumbnail": None, "highlight": "voice"}}
ADAPTED = {"intro": "La chronique du soir. Des pierres et des chemins.", "question": "Et vous ?", "closing": "À demain.",
           "paragraphs": [{"id": "p1", "source": "…", "spoken": "Le port vise trois millions de tonnes.", "changes": ""},
                          {"id": "p2", "source": "…", "spoken": "Autre sujet, la convocation.", "changes": ""}],
           "to_verify": [], "removed": []}


class Context:
    def __init__(self, order):
        self.payload, self.state, self.progress = {"order": order}, {}, 0.0

    def set_status(self, status): pass
    def save(self, force=False): pass
    def check_cancel(self): pass


class Job:
    finished, status, error, progress, state = True, "done", None, 1.0, {}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.settings = {"voice": "v", "profile": "chronique", "bed": "aucune", "images": "nos-sites",
                         "receive": True, "review": "always", "deposit": "approved"}
        self.stage, self.calls, self.meta = "received", [], {}

        def call(method, path, body=None, timeout=20):
            self.calls.append((method, path, body))
            return {}

        for target, name, value in [
                (service, "DIR", self.tmp / "chronicles"), (service, "settings", lambda: self.settings),
                (service, "stage", lambda data: self.stage), (service, "render_stale", lambda data: False),
                (orders, "FILE", self.tmp / "orders.json"), (orders.radiomanager, "call", call),
                (orders.radiomanager, "settings", lambda: {"url": "u", "token": "t"}),
                (orders.jobs, "set_meta", self.meta.__setitem__), (orders.jobs, "get_meta", self.meta.get),
                (orders.update, "_git", lambda *args, **more: "a1b2c3d"), (orders, "_VERSION", []),
                (orders.settings, "language", lambda: "fr")]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def chronicle(self, **more):
        data = service.create(received.accept(ORDER), source="radiomanager")
        data.update(order={"id": 69, "state": "open", "waiting": None, "deadline": None, "trial": False}, **more)
        return service.write(data)

    def posts(self):
        return [(path, body) for method, path, body in self.calls if method == "POST"]


class AcceptTests(Base):
    def test_the_block_is_stored_like_a_pasted_chronicle_with_what_the_newsroom_imposes(self):
        r = received.accept(ORDER)
        self.assertEqual([p["id"] for p in r["paragraphs"]], ["p1", "p2"])
        self.assertFalse(r["paragraphs"][1]["matches_published"])
        self.assertEqual((r["title"], r["day"], r["question"]), ("Des pierres et des chemins", "2026-12-13", "Et vous ?"))
        self.assertEqual(r["design_rules"]["excluded"], ["V6"])
        self.assertEqual(r["previous_design"]["thumbnail"], "V1")

    def test_only_a_picture_of_our_sites_at_an_https_address_is_kept(self):
        r = received.accept(ORDER)
        self.assertEqual(r["articles"][0]["image"], {"url": "https://www.radioaudace.com/kribi.jpg", "credit": "Radio Audace", "own": True})
        self.assertIsNone(r["articles"][1]["image"])

    def test_without_paragraphs_the_published_text_is_cut(self):
        r = received.accept({**ORDER, "chronicle": {**BLOCK, "paragraphs": []}})
        self.assertEqual([p["text"] for p in r["paragraphs"]], ["Le port vise trois millions de tonnes.", "Autre sujet : la convocation."])

    def test_an_order_without_its_text_is_refused(self):
        for order in ({**ORDER, "chronicle": None}, {**ORDER, "chronicle": {**BLOCK, "published_text": " "}}):
            with self.assertRaises(orders.Refused):
                received.accept(order)


class GateTests(Base):
    def test_the_spoken_text_waits_for_a_person_every_evening_or_only_on_a_doubt(self):
        data = self.chronicle(adapted=dict(ADAPTED))
        self.assertEqual(received.gate(data), "review")
        self.settings["review"] = "doubts"
        self.assertIsNone(received.gate(data))
        # sans relecture demandée, rien n'attend, même sur un doute : RadioManager le fera valider
        self.settings["review"] = "never"
        self.assertIsNone(received.gate({**data, "adapted": {**ADAPTED, "to_verify": [{"paragraph": "p1", "sentence": "x", "why": "y"}]}}))
        self.settings["review"] = "doubts"
        data["adapted"] = {**ADAPTED, "to_verify": [{"paragraph": "p1", "sentence": "x", "why": "y"}]}
        self.assertEqual(received.gate(data), "review")
        # une reprise est relue dès qu'une relecture est demandée
        data["adapted"], data["order"]["rework"] = dict(ADAPTED), {"remarks": []}
        self.assertEqual(received.gate(data), "review")

    def test_the_video_waits_for_a_person_unless_the_deposit_is_automatic(self):
        self.stage = "rendered"
        data = self.chronicle(adapted=dict(ADAPTED), review={"approved_at": 1.0}, render={"at": 5.0, "files": {"video_16x9": {}}})
        self.assertEqual(received.gate(data), "video")
        received.approve_delivery(data["id"])
        self.assertIsNone(received.gate(service.load(data["id"])))
        # la validation vaut pour ce rendu seulement
        again = service.load(data["id"])
        again["render"]["at"] = 6.0
        self.assertEqual(received.gate(again), "video")
        self.settings["deposit"] = "auto"
        self.assertIsNone(received.gate(again))

    def test_a_pasted_chronicle_never_waits_for_the_server(self):
        data = self.chronicle(adapted=dict(ADAPTED))
        data.pop("order")
        self.assertIsNone(received.gate(data))


class QueueTests(Base):
    def setUp(self):
        super().setUp()
        self.queue = {"claimed": [], "waiting": [ORDER], "poll_seconds": 300}
        self.created = []

        def call(method, path, body=None, timeout=20):
            self.calls.append((method, path, body))
            return {**self.queue, "settings": {}} if path == "/studio/contact" else {}

        for target, name, value in [(orders.radiomanager, "call", call), (orders, "_job", lambda: None),
                                    (orders, "_series", lambda: []), (orders.jobs, "create", lambda *args: self.created.append(args))]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_capability_is_declared_only_when_chronicles_are_received(self):
        self.settings["receive"] = False
        self.assertIsNone(orders.check())
        said = self.calls[-1][2]
        self.assertEqual((said["contract"], said["state"], said["state_origin"]), (3, "paused", "local"))
        self.assertNotIn("chronicle", said["capabilities"])
        self.assertIn("cancel", said["capabilities"])
        self.settings["receive"] = True
        self.assertEqual(orders.check()["order_id"], 69)
        said = self.calls[-1][2]
        self.assertEqual(said["state"], "ready")
        self.assertIn("chronicle", said["capabilities"])

    def test_a_short_order_is_left_when_only_chronicles_are_received(self):
        self.queue["waiting"] = [{"order_id": 70, "subject": "Kribi"}, ORDER]
        self.assertEqual(orders.check()["order_id"], 69)

    def test_a_chronicle_waiting_for_a_person_is_left_and_taken_back_once_approved(self):
        data = self.chronicle(adapted=dict(ADAPTED))
        orders._slot(69, chronicle=data["id"])
        self.assertIsNone(orders.check())
        data["review"] = {"approved_at": 1.0}
        service.write(data)
        self.assertEqual(orders.check()["order_id"], 69)

    def test_nothing_else_is_taken_while_a_waiting_chronicle_is_still_held(self):
        data = self.chronicle(adapted=dict(ADAPTED))
        orders._slot(69, chronicle=data["id"])
        self.queue.update(claimed=[ORDER], waiting=[{**ORDER, "order_id": 71}])
        self.assertIsNone(orders.check())

    def test_a_waiting_chronicle_whose_order_left_the_queue_is_forgotten(self):
        data = self.chronicle(adapted=dict(ADAPTED))
        orders._slot(69, chronicle=data["id"], subject="Chronique du soir")
        self.queue["waiting"] = []
        self.assertIsNone(orders.check())
        self.assertEqual(service.load(data["id"])["order"]["state"], "lost")
        self.assertEqual((orders._read()["open"], orders._read()["log"][-1]["status"]), ({}, "lost"))

    def test_an_order_back_in_the_queue_finds_its_chronicle_and_its_review_again(self):
        data = self.chronicle(adapted=dict(ADAPTED))
        orders._slot(69, chronicle=data["id"], subject="Chronique du soir")
        self.queue["waiting"] = []
        orders.check()
        # de retour : elle attend toujours la relecture, rien n'est refait
        self.queue["waiting"] = [ORDER]
        self.assertIsNone(orders.check())
        self.assertEqual(orders._slot(69)["chronicle"], data["id"])
        lost = service.load(data["id"])
        service.write({**lost, "review": {"approved_at": 1.0}})
        self.assertEqual(orders.check()["order_id"], 69)
        self.assertEqual(received._open(ORDER), data["id"])
        self.assertEqual((service.load(data["id"])["order"]["state"], len(service.list_all())), ("open", 1))


class MakeTests(Base):
    def setUp(self):
        super().setUp()
        self.steps = []

        def adapt(cid):
            self.steps.append("adapt")
            service.write({**service.load(cid), "adapted": dict(ADAPTED)})

        def speak(cid):
            self.steps.append("voice")
            self.stage = "voiced"
            service.write({**service.load(cid), "voice": {"file": "voix.wav", "seconds": 60.0, "timings": [], "segments": {}}})

        def render(cid):
            self.steps.append("render")
            self.stage = "rendered"
            service.write({**service.load(cid), "render": {"at": 5.0, "seconds": 61.5, "files": {"video_16x9": {}}}})

        for target, name, value in [
                (received.adapt, "start", adapt), (received.voice, "start", speak), (received.produce, "start", render),
                (received.adapt, "_job", lambda cid: None), (received.voice, "_job", lambda cid: None),
                (received.produce, "_job", lambda cid: None), (received.produce, "_images", lambda cid, found: None),
                (orders, "_wait", lambda ctx, oid, find, low, high, on_stage=None: Job()),
                (received, "deposit", lambda ctx, oid, cid: self.steps.append("deposit") or 12)]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_order(self):
        ctx = Context(ORDER)
        orders.run(ctx)
        return ctx

    def cid(self):
        return orders._slot(69).get("chronicle")

    def test_the_order_stops_twice_for_a_person_then_is_deposited(self):
        self.run_order()
        cid = self.cid()
        self.assertEqual((self.steps, service.load(cid)["order"]["waiting"]), (["adapt"], "review"))
        self.assertEqual(service.load(cid)["source"], "radiomanager")
        # un arrêt pour une personne n'est pas un échec
        self.assertEqual((orders._slot(69)["attempts"], orders._read()["log"]), (0, []))
        self.assertFalse(received.ready(ORDER))

        service.write({**service.load(cid), "review": {"approved_at": 1.0}})
        self.assertTrue(received.ready(ORDER))
        self.run_order()
        self.assertEqual((self.steps, service.load(cid)["order"]["waiting"]), (["adapt", "voice", "render"], "video"))

        received.approve_delivery(cid)
        ctx = self.run_order()
        self.assertEqual(self.steps[-1], "deposit")
        self.assertEqual(self.steps.count("render"), 1)
        self.assertEqual(ctx.state["told"], ["written", "voiced", "rendered"])
        done = orders._read()["log"][-1]
        self.assertEqual((done["status"], done["kind"], done["short_id"], done["chronicle"]), ("delivered", "chronicle", 12, cid))
        self.assertEqual((service.load(cid)["order"]["state"], orders._read()["open"]), ("delivered", {}))

    def test_without_any_stop_asked_the_chronicle_goes_through_alone(self):
        self.settings.update(review="doubts", deposit="auto")
        self.run_order()
        self.assertEqual(self.steps, ["adapt", "voice", "render", "deposit"])
        self.assertEqual(service.load(orders._read()["log"][-1]["chronicle"])["review"]["by"], "studio")

    def test_by_default_a_rework_on_the_text_is_readapted_and_goes_through_alone(self):
        self.settings.update(review="never", deposit="auto")
        data = self.chronicle(adapted=dict(ADAPTED), review={"approved_at": 1.0})
        rework = {"short_id": 12, "client_ref": data["id"], "rewrite": False,
                  "remarks": [{"id": 2, "type": "text", "paragraph": "p2", "text": "dire « solennelle »"}]}
        orders.run(Context({**ORDER, "order_id": 72, "rework": rework}))
        self.assertEqual(self.steps, ["adapt", "voice", "render", "deposit"])

    def test_a_chronicle_longer_than_six_minutes_is_refused(self):
        self.settings.update(review="doubts", deposit="auto")
        with patch.object(received.voice, "start", lambda cid: service.write(
                {**service.load(cid), "voice": {"file": "voix.wav", "seconds": 400.0}})):
            self.run_order()
        self.assertEqual(self.posts()[-1][0], "/studio/orders/69/refuse")
        self.assertEqual(orders._read()["log"][-1]["status"], "refused")

    def test_an_order_withdrawn_by_the_newsroom_stops_without_a_refusal(self):
        def call(method, path, body=None, timeout=20):
            self.calls.append((method, path, body))
            if path.endswith("/progress"):
                raise orders.radiomanager.Failed("retirée", 409, "withdrawn")
            return {}

        with patch.object(orders.radiomanager, "call", call):
            self.run_order()
        self.assertNotIn("/studio/orders/69/refuse", [path for path, _ in self.posts()])
        self.assertEqual(orders._read()["log"][-1]["status"], "withdrawn")

    def test_a_rework_reopens_the_deposited_chronicle_for_a_new_review(self):
        data = self.chronicle(adapted=dict(ADAPTED), review={"approved_at": 1.0}, delivery={"approved_at": 2.0, "render_at": 5.0})
        folder = service._dir(data["id"]) / "segments"
        folder.mkdir(parents=True)
        (folder / "p1.wav").write_bytes(b"x")
        (folder / "p2.wav").write_bytes(b"x")
        rework = {"short_id": 12, "client_ref": data["id"], "rewrite": False, "remarks": [
            {"id": 1, "type": "voice", "topic": "t1", "text": "mot avalé"},
            {"id": 2, "type": "text", "paragraph": "p2", "text": "dire « convocation solennelle »"},
            {"id": 3, "type": "image", "thumbnail": True, "text": "autre vignette"}]}
        with patch.object(orders, "run", orders.run):
            ctx = Context({**ORDER, "order_id": 72, "rework": rework, "instructions": "plus posé"})
            orders.run(ctx)
        after = service.load(data["id"])
        self.assertEqual((after["order"]["id"], after["order"]["waiting"], after["review"]), (72, "review", {}))
        self.assertNotIn("delivery", after)
        self.assertEqual(([p.name for p in folder.glob("*.wav")], self.steps), (["p2.wav"], []))
        self.assertIn("convocation solennelle", received.adapt.notes(after))
        after["adapted"]["paragraphs"][1]["spoken"] = "Autre sujet, la convocation solennelle."
        self.assertEqual([(r["id"], r["status"]) for r in received.rework_result(after)],
                         [(1, "applied"), (2, "applied"), (3, "not_applied")])


class DeclarationTests(Base):
    def test_the_deposit_says_what_was_spoken_when_and_how_it_is_dressed(self):
        data = self.chronicle(
            adapted={**ADAPTED, "to_verify": [{"paragraph": "p2", "sentence": "Autre sujet, la convocation.", "why": "flou"}]},
            review={"approved_at": 1.0},
            voice={"file": "voix.wav", "seconds": 60.0, "missing": [{"segment": "p1", "passages": ["trois millions"]}], "timings": [
                {"id": "intro", "start": 0.0, "end": 4.0, "topics": []}, {"id": "p1", "start": 5.0, "end": 20.0, "topics": ["t1"]},
                {"id": "p2", "start": 22.0, "end": 40.0, "topics": ["t2"]}]},
            render={"at": 5.0, "seconds": 61.5, "credits": ["Radio Audace"], "web": False, "files": {}},
            design={"base": "A", "thumbnail": "V1", "cover": "cover", "reasons": "sobre",
                    "slides": [{"topic": "t1", "template": "A"}, {"topic": "t2", "template": "S-sans-image"}]})
        body = received.declaration(data, 69, [4, 5])
        self.assertEqual((body["kind"], body["order_id"], body["client_ref"], body["upload_ids"]), ("chronicle", 69, data["id"], [4, 5]))
        self.assertEqual((body["title"], body["duration_seconds"]), ("La chronique du soir — Des pierres et des chemins", 61.5))
        self.assertEqual(body["chronicle"]["topics"], [{"id": "t1", "start": 5.0, "end": 20.0}, {"id": "t2", "start": 22.0, "end": 40.0}])
        self.assertEqual(body["chronicle"]["to_verify"], [{"topic": "t2", "sentence": "Autre sujet, la convocation.", "why": "flou"}])
        self.assertTrue(body["chronicle"]["spoken_text"].startswith("La chronique du soir. Des pierres et des chemins."))
        self.assertEqual(body["design"]["slides"][1], {"topic": "t2", "template": "S-sans-image"})
        self.assertEqual(body["alerts"][0]["code"], "voice_missing_words")
        self.assertEqual(body["credits"], [{"label": "Radio Audace"}])
        self.assertEqual([s["url"] for s in body["sources"]], ["https://www.radioaudace.com/kribi", "https://presse.example/convocation"])
        self.assertEqual(body["texts"]["facebook"], {"text": "La chronique du soir — Des pierres et des chemins\n\nEt vous ?",
                                                     "tags": ["ChroniqueDuSoir", "RadioAudace"]})
        self.assertEqual(set(body["texts"]), set(received.PLATFORMS))
        self.assertEqual(body["texts"]["tiktok"], body["texts"]["instagram"])
        self.assertIn("Le port vise trois millions de tonnes.", body["texts"]["youtube"]["text"])
        self.assertIn("106.8 FM · radioaudace.com\n\n#ChroniqueDuSoir #RadioAudace", body["texts"]["youtube"]["text"])
        # deux sujets seulement : YouTube n'afficherait pas de chapitres, aucun n'est écrit
        self.assertNotIn("0:00", body["texts"]["youtube"]["text"])
        self.assertNotIn("rework_result", body)
        self.assertTrue(body["images_reviewed"])

    def test_youtube_gets_the_day_the_published_text_and_a_chapter_per_topic(self):
        data = self.chronicle(adapted=dict(ADAPTED), voice={"seconds": 70.0, "timings": [
            {"id": "intro", "start": 0.0, "end": 2.0, "topics": []}, {"id": "p1", "start": 3.0, "end": 24.0, "topics": ["t1"]},
            {"id": "p2", "start": 26.0, "end": 50.0, "topics": ["t2"]}, {"id": "p3", "start": 52.0, "end": 57.0, "topics": ["t3"]},
            {"id": "p4", "start": 58.0, "end": 66.0, "topics": ["t1"]}]}, render={"seconds": 71.5, "credits": []})
        data["received"]["topics"] = [*data["received"]["topics"][:2], {"id": "t3", "label": "Le synode"}]
        self.assertEqual(received.chapters(data), ["0:00 Le port de Kribi", f"0:26 {data['received']['topics'][1]['label']}", "0:52 Le synode"])
        entry = received.texts(data, [])["youtube"]
        self.assertEqual(entry["title"], "Des pierres et des chemins · La chronique du soir du 13 décembre 2026")
        self.assertTrue(entry["text"].startswith("La chronique du soir de Radio Audace, dimanche 13 décembre 2026.\n\nLe port vise"))
        self.assertIn("\n\n0:00 Le port de Kribi\n0:26 ", entry["text"])
        self.assertNotIn("À demain", entry["text"])
        self.assertNotIn("Et vous ?", entry["text"])
        # le résumé de l'adaptation remplace le texte paru, sauf s'il porte un chiffre que le texte n'a pas
        data["received"]["paragraphs"][0]["text"] = "Le port vise 3 millions de tonnes."
        data["adapted"]["summary"] = "Kribi vise 3 millions de tonnes ; une convocation est annoncée."
        self.assertEqual(received.overview(data), [data["adapted"]["summary"]])
        data["adapted"]["summary"] = "Kribi vise 5 millions de tonnes."
        self.assertEqual(received.overview(data)[0], "Le port vise 3 millions de tonnes.")


if __name__ == "__main__":
    unittest.main()
