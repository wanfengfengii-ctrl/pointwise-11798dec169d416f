import unittest

from tests.support import RehearsalTest, event, keyboard


class SoloContractTests(RehearsalTest):
    def setUp(self):
        super().setUp()
        self.layout(keyboards=[keyboard('A'), keyboard('B')])

    def open_room(self, *, limit=2, yield_id='A', policy=None, status=201):
        body = {'layout_id': 'weekend', 'polyphony_limit': limit, 'yield_keyboard_id': yield_id}
        if policy is not None:
            body['yield_policy'] = policy
        return self.request('POST', '/sessions', body, status=status)

    def press_fg(self, session, request_id, key=67, keyboard_id='B', *, foreground=True, status=200):
        return self.request('POST', '/keys/press', {
            'session_id': session, 'keyboard_id': keyboard_id, 'request_id': request_id,
            'key': key, 'foreground': foreground,
        }, status=status)

    # ---- opening validation -------------------------------------------------

    def test_opening_contract_and_default_policy(self):
        opened = self.open_room()
        self.assertEqual(opened['polyphony_limit'], 2)
        self.assertEqual(opened['yield_keyboard_id'], 'A')
        self.assertEqual(opened['yield_policy'], 'fixed')
        view = self.sound(opened['session_id'])
        self.assertEqual(view['muted_pitches'], [])
        explicit = self.open_room(policy='reassign')
        self.assertEqual(explicit['yield_policy'], 'reassign')
        self.assertEqual(self.open_room(policy='dynamic', status=422)['error'], 'invalid_yield_policy')

    def test_solo_fields_must_be_supplied_together(self):
        self.assertEqual(self.request('POST', '/sessions', {
            'layout_id': 'weekend', 'polyphony_limit': 2,
        }, status=422)['error'], 'invalid_field')
        self.assertEqual(self.request('POST', '/sessions', {
            'layout_id': 'weekend', 'yield_keyboard_id': 'A',
        }, status=422)['error'], 'invalid_field')

    def test_invalid_limit_and_unknown_yield_keyboard(self):
        for limit in (0, 129, True, 1.5, '2'):
            with self.subTest(limit=limit):
                self.assertEqual(self.open_room(limit=limit, status=422)['error'], 'invalid_polyphony_limit')
        self.assertEqual(self.open_room(yield_id='Z', status=404)['error'], 'keyboard_not_found')

    def test_ordinary_session_keeps_original_shape(self):
        opened = self.open()
        session = opened['session_id']
        self.assertNotIn('polyphony_limit', opened)
        self.press(session, 'p', 60)
        view = self.sound(session)
        self.assertNotIn('muted_pitches', view)
        receipt = self.operation(session, 'p')
        self.assertNotIn('foreground', receipt)

    # ---- foreground eligibility --------------------------------------------

    def test_foreground_requires_enabled_session_and_non_yield_keyboard(self):
        normal = self.open()['session_id']
        self.assertEqual(self.press_fg(normal, 'solo', status=422)['error'], 'invalid_foreground')
        room = self.open_room()['session_id']
        self.assertEqual(self.press_fg(room, 'solo', keyboard_id='A', status=422)['error'],
                         'invalid_foreground')
        for value in (1, 'true', 0):
            self.assertEqual(self.request('POST', '/keys/press', {
                'session_id': room, 'keyboard_id': 'B', 'request_id': f'bad-{value}',
                'key': 67, 'foreground': value,
            }, status=422)['error'], 'invalid_foreground')

    def test_foreground_false_is_ordinary_on_yield_keyboard(self):
        room = self.open_room()['session_id']
        receipt = self.press_fg(room, 'backing', 60, keyboard_id='A', foreground=False)
        self.assertIs(receipt['foreground'], False)
        self.assertEqual(self.sound(room)['pitches'], [60])

    # ---- capacity counting and yielding ------------------------------------

    def test_muted_pitches_still_count_against_ordinary_capacity(self):
        room = self.open_room()['session_id']
        self.press(room, 'a60', 60)
        self.press(room, 'a62', 62)
        self.press_fg(room, 'solo', 67)  # mutes 60 (lowest eligible), 62 and 67 sound
        view = self.sound(room)
        self.assertEqual(view['pitches'], [62, 67])
        self.assertEqual(view['muted_pitches'], [60])
        # A third ordinary held pitch exceeds the limit even though only two sound.
        self.assertEqual(self.press(room, 'third', 64, 'A', status=409)['error'], 'solo_unavailable')
        # Rejection is a stored terminal outcome retrievable by request id.
        self.assertEqual(self.operation(room, 'third')['status'], 'rejected')
        self.assertEqual(self.operation(room, 'third')['error'], 'solo_unavailable')
        self.assertEqual(self.sound(room), view)

    def test_non_yield_keyboard_sources_are_protected(self):
        room = self.open_room()['session_id']
        self.press(room, 'a60', 60, 'A')
        self.press(room, 'b62', 62, 'B')
        self.press_fg(room, 'solo', 67)  # only 60 can yield; 62 is protected
        self.assert_mix(room, [62, 67], [60])
        # Nothing eligible left to yield: reject.
        self.assertEqual(self.press(room, 'more', 65, 'B', status=409)['error'], 'solo_unavailable')

    def assert_mix(self, session, pitches, muted):
        view = self.sound(session)
        self.assertEqual(view['pitches'], pitches)
        self.assertEqual(view['muted_pitches'], muted)
        return view

    def test_only_one_foreground_source_allowed(self):
        room = self.open_room()['session_id']
        self.press(room, 'a60', 60)
        self.press(room, 'lead', 64, 'B')
        self.press_fg(room, 'solo', 67)
        self.assertEqual(self.press_fg(room, 'solo2', 69, status=409)['error'], 'solo_unavailable')
        self.assert_mix(room, [64, 67], [60])

    def test_same_request_resubmission_reclaims_rejection_and_conflicts_on_changed_params(self):
        room = self.open_room()['session_id']
        self.press(room, 'a60', 60)
        self.press(room, 'a62', 62)
        self.press_fg(room, 'solo', 67)
        rejected = self.press(room, 'third', 64, 'A', status=409)
        self.assertEqual(self.press(room, 'third', 64, 'A', status=409), rejected)
        # Same id with different parameters is a request conflict, not a replay.
        self.assertEqual(self.press(room, 'third', 65, 'A', status=409)['error'], 'request_conflict')

    def test_unison_join_on_yield_keyboard_uses_no_extra_capacity(self):
        room = self.open_room()['session_id']
        self.press(room, 'a60', 60)
        self.press(room, 'a62', 62)
        self.press_fg(room, 'solo', 67)  # mutes 60
        self.press(room, 'unison', 60, 'A')  # joins the muted pitch: still held once, accepted
        self.assert_mix(room, [62, 67], [60])
        # Releasing one source leaves the other holding the muted pitch.
        self.release(room, 'lift-unison', 'unison')
        self.assert_mix(room, [62, 67], [60])
        self.release(room, 'lift-a60', 'a60')
        self.assert_mix(room, [62, 67], [])

    # ---- fixed vs reassign behaviour ---------------------------------------

    def test_fixed_policy_keeps_first_yielded_pitch_for_whole_solo(self):
        room = self.open_room()['session_id']
        self.assertEqual(self.sound(room) and True, True)
        self.press(room, 'a60', 60)
        self.press(room, 'a64', 64)
        self.press_fg(room, 'solo', 67)  # first yielded pitch: 60
        before = self.assert_mix(room, [64, 67], [60])
        # B joining at 60 needs another yield; the anchor 60 is ineligible -> reject.
        self.assertEqual(self.press(room, 'join', 60, 'B', status=409)['error'], 'solo_unavailable')
        self.assertEqual(self.sound(room), before)

    def test_reassign_policy_switches_to_lowest_eligible_replacement(self):
        room = self.open_room(policy='reassign')['session_id']
        self.press(room, 'a60', 60)
        self.press(room, 'a64', 64)
        self.press_fg(room, 'solo', 67)  # mutes 60 (the anchor)
        self.assertEqual(self.press(room, 'join', 60, 'B')['pitch'], 60)
        view = self.assert_mix(room, [60, 67], [64])
        self.assertEqual(view['events'][-2:], [
            event(5, 'stop', 64, 'join'), event(6, 'start', 60, 'join'),
        ])

    # ---- release, restoration and closing ----------------------------------

    def test_release_restores_only_pitches_still_held_and_emits_stop_before_start(self):
        room = self.open_room()['session_id']
        self.press(room, 'backing', 60)
        self.press(room, 'lead', 64, 'B')
        self.press_fg(room, 'solo', 67)
        self.assert_mix(room, [64, 67], [60])
        self.transpose(room, 2)  # held pitches keep their original bindings
        self.release(room, 'end', 'solo', 'B')
        view = self.assert_mix(room, [60, 64], [])
        self.assertEqual(view['events'][-2:], [
            event(5, 'stop', 67, 'end'), event(6, 'start', 60, 'end'),
        ])
        self.assertEqual(self.operation(room, 'backing')['pitch'], 60)

    def test_muted_source_release_needs_no_stop_and_does_not_restore(self):
        room = self.open_room()['session_id']
        self.press(room, 'backing', 60)
        self.press(room, 'lead', 64, 'B')
        self.press_fg(room, 'solo', 67)
        events_before = self.sound(room)['events']
        self.release(room, 'lift', 'backing')
        view = self.sound(room)
        self.assertEqual(view['pitches'], [64, 67])
        self.assertEqual(view['muted_pitches'], [])
        self.assertEqual(view['events'], events_before)  # no event for releasing a muted source

    def test_close_stops_only_sounding_pitches_and_seals_empty_lists(self):
        room = self.open_room()['session_id']
        self.press(room, 'backing', 60)
        self.press(room, 'lead', 64, 'B')
        self.press_fg(room, 'solo', 67)
        closed = self.close_session(room)
        self.assertEqual(closed['sound']['pitches'], [])
        self.assertEqual(closed['sound']['muted_pitches'], [])
        self.assertEqual(closed['sound']['events'][-2:], [
            event(5, 'stop', 64, None), event(6, 'stop', 67, None),
        ])
        self.restart()
        self.assertEqual(self.sound(room), closed['sound'])
        # Stored receipts remain available after sealing, foreground flag included.
        receipt = self.operation(room, 'solo')
        self.assertEqual(receipt['status'], 'completed')
        self.assertIs(receipt['foreground'], True)

    def test_lower_limit_ranges_and_higher_limit_sessions(self):
        room = self.open_room(limit=1)['session_id']
        self.press(room, 'a60', 60)
        self.press_fg(room, 'solo', 67)
        self.assert_mix(room, [67], [60])
        big = self.open_room(limit=128)['session_id']
        self.press(big, 'p', 72)
        self.assertEqual(self.sound(big)['pitches'], [72])

    def test_dropped_solo_receipt_reclaims_after_restart(self):
        room = self.open_room()['session_id']
        self.press(room, 'backing', 60)
        self.press(room, 'lead', 64, 'B')
        self.transport.drop_reply(room, 'solo')
        self.assertEqual(self.press_fg(room, 'solo', status=202)['status'], 'pending')
        before = self.assert_mix(room, [64, 67], [60])
        self.restart()
        receipt = self.press_fg(room, 'solo')
        self.assertIs(receipt['foreground'], True)
        self.assertEqual(receipt['pitch'], 67)
        self.assertEqual(self.operation(room, 'solo'), receipt)
        self.assertEqual(self.sound(room), before)

    def test_fixed_anchor_is_available_again_when_capacity_returns(self):
        room = self.open_room()['session_id']
        self.press(room, 'a60', 60)
        self.press(room, 'a64', 64)
        self.press_fg(room, 'solo', 67)  # anchor 60 muted
        self.release(room, 'end-solo', 'solo', 'B')  # solo ends, 60 resumes
        self.assert_mix(room, [60, 64], [])
        # Free an ordinary slot, then a fresh solo picks a new lowest yield.
        self.release(room, 'lift64', 'a64')
        self.press(room, 'a66', 66)
        self.press_fg(room, 'solo2', 69)
        self.assert_mix(room, [66, 69], [60])

    def test_rebalance_restores_muted_pitches_in_ascending_order(self):
        room = self.open_room(limit=2)['session_id']
        self.press(room, 'a60', 60)
        self.press(room, 'a62', 62)
        self.press_fg(room, 'solo', 67)  # mutes 60 (lowest); 62 and 67 sound
        self.press(room, 'a64', 64, status=409)  # ordinary held limit reached
        # Release the solo: 60 resumes (only one spare slot since 62 still sounds).
        self.release(room, 'end-solo', 'solo', 'B')
        self.assert_mix(room, [60, 62], [])


if __name__ == '__main__':
    unittest.main()
