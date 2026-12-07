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
        self.finished = finished


class OrderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls, self.queue, self.created, self.fail = [], {"claimed": [], "waiting": [ORDER], "poll_seconds": 120}, [], {}

        def call(method, path, body=None, timeout=20):
            self.calls.append((method, path, body))
            if path in self.fail:
                raise ValueError(self.fail[path])
            return self.queue if path == "/studio/orders" else {}

        for target, name, value in [
                (orders, "FILE", Path(tmp.name) / "orders.json"), (orders.radiomanager, "call", call),
                (orders.radiomanager, "settings", lambda: {"url": "u", "token": "t"}),
                (orders, "_series", lambda: [{"id": "serie", "name": "Récits"}]), (orders, "_job", lambda: None),
                (orders.jobs, "set_meta", lambda key, value: None),
                (orders.jobs, "create", lambda *args: self.created.append(args)),
                (orders.settings, "language", lambda: "fr"), (orders.projects, "exists", lambda pid: True),
                (orders, "_chain", lambda ctx, oid, pid: self.calls.append(("chain", pid, None))),
                (orders, "_deliver", lambda ctx, oid, pid: 31)]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def posts(self):
        return [(path, body) for method, path, body in self.calls if method == "POST"]

    def test_nothing_is_fetched_until_the_author_turns_orders_on(self):
        self.assertIsNone(orders.check())
        self.assertEqual(self.calls, [])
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
        self.assertEqual(self.posts(), [("/studio/orders/7/claim", None)])
        self.assertIn(("chain", "projet", None), self.calls)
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
