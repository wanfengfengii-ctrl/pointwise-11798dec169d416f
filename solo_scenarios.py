import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.support import RehearsalTest, event, keyboard


class SoloScenarios(RehearsalTest):
    def setUp(self):
        super().setUp()
        self.layout(keyboards=[keyboard("A"), keyboard("B")])

    def open_room(self):
        opened = self.request("POST", "/sessions", {
            "layout_id": "weekend", "polyphony_limit": 2, "yield_keyboard_id": "A",
        }, status=201)
        self.assertEqual(opened["polyphony_limit"], 2)
        self.assertEqual(opened["yield_keyboard_id"], "A")
        self.assertIn(opened["yield_policy"], ("fixed", "reassign"))
        return opened

    def solo(self, session, request_id="solo", *, status=200):
        return self.request("POST", "/keys/press", {
            "session_id": session, "keyboard_id": "B", "request_id": request_id,
            "key": 67, "foreground": True,
        }, status=status)

    def assert_mix(self, session, pitches, muted):
        view = self.sound(session)
        self.assertEqual(view["pitches"], pitches)
        self.assertEqual(view["muted_pitches"], muted)
        return view

    def test_resume_only_held_original_pitch(self):
        for released in (False, True):
            with self.subTest(released=released):
                session = self.open_room()["session_id"]
                self.press(session, "backing", 60)
                self.press(session, "lead", 64, "B")
                self.assertTrue(self.solo(session)["foreground"])
                before = self.assert_mix(session, [64, 67], [60])["events"]
                self.assertEqual(before, [
                    event(1, "start", 60, "backing"), event(2, "start", 64, "lead"),
                    event(3, "stop", 60, "solo"), event(4, "start", 67, "solo"),
                ])
                self.transpose(session, 2)
                if released:
                    self.assertEqual(self.release(session, "lift", "backing")["pitch"], 60)
                    self.assertEqual(self.assert_mix(session, [64, 67], [])["events"], before)
                self.release(session, "end", "solo", "B")
                after = self.assert_mix(session, [64] if released else [60, 64], [])["events"]
                expected = before + [event(5, "stop", 67, "end")]
                if not released:
                    expected.append(event(6, "start", 60, "end"))
                self.assertEqual(after, expected)

    def test_protected_unison_and_ordinary_capacity(self):
        opened = self.open_room()
        session = opened["session_id"]
        self.press(session, "low", 60)
        self.press(session, "high", 64)
        self.solo(session)
        before = self.assert_mix(session, [64, 67], [60])
        self.press(session, "too-many", 65, "B", status=409)
        self.solo(session, "another-solo", status=409)
        self.assertEqual(self.sound(session), before)
        if opened["yield_policy"] == "fixed":
            self.press(session, "join", 60, "B", status=409)
            self.assertEqual(self.sound(session), before)
        else:
            self.assertEqual(self.press(session, "join", 60, "B")["pitch"], 60)
            view = self.assert_mix(session, [60, 67], [64])
            self.assertEqual(view["events"], before["events"] + [
                event(5, "stop", 64, "join"), event(6, "start", 60, "join"),
            ])

    def test_lost_solo_receipt_and_close_with_muted_source(self):
        session = self.open_room()["session_id"]
        self.press(session, "backing", 60)
        self.press(session, "lead", 64, "B")
        self.transport.drop_reply(session, "solo")
        self.assertEqual(self.solo(session, status=202)["status"], "pending")
        before = self.assert_mix(session, [64, 67], [60])
        self.restart()
        self.assertEqual(self.press(session, "solo", 67, "B", status=409)["error"], "request_conflict")
        receipt = self.solo(session)
        self.assertIs(receipt["foreground"], True)
        self.assertEqual(receipt["pitch"], 67)
        self.assertEqual(self.operation(session, "solo"), receipt)
        self.assertEqual(self.sound(session), before)
        closed = self.close_session(session)
        self.assertEqual(closed["sound"]["events"], before["events"] + [
            event(5, "stop", 64, None), event(6, "stop", 67, None),
        ])
        self.restart()
        self.assertEqual(self.assert_mix(session, [], []), closed["sound"])
        self.assertEqual(self.solo(session), receipt)

    def test_release_waiting_on_rejected_solo_can_settle(self):
        session = self.open_room()["session_id"]
        self.press(session, "low", 60, "B")
        self.press(session, "high", 64, "B")
        gate = self.transport.hold(session, "late")
        with ThreadPoolExecutor(max_workers=1) as worker:
            response = worker.submit(self.solo, session, "late", status=409)
            try:
                self.assertTrue(gate.reached.wait(5), "Solo did not reach the delivery boundary")
                self.release(session, "lift", "late", "B", status=202)
                closed = self.close_session(session)
            finally:
                gate.resume.set()
            self.assertEqual(response.result(timeout=10)["status"], "rejected")
        self.assertEqual(self.operation(session, "lift")["error"], "invalid_reference")
        self.assertEqual(closed["sound"]["events"], [
            event(1, "start", 60, "low"), event(2, "start", 64, "high"),
            event(3, "stop", 60, None), event(4, "stop", 64, None),
        ])


if __name__ == "__main__":
    unittest.main()
