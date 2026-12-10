import unittest

from service.domain import tables
from service.errors import ServiceError
from tests.test_operator import OperatorSetup


def ring(n, prefix='h'):
    """n households whose wants form one big directed cycle."""
    return [{'household': f'{prefix}{i}', 'offers': [f'k{i}'],
             'wanted': [f'k{(i + 1) % n}']} for i in range(n)]


def swap_event(households, event='fair', at=100):
    return {'event': event, 'at': at, 'households': households}


class PlanningTests(unittest.TestCase):
    def test_two_households_chasing_the_same_seat_cannot_share_a_table(self):
        # Both bring mint and only want sage: neither can receive from the
        # other, so no table is seated instead of double-booking one seat.
        result = tables.arrange(swap_event([
            {'household': 'a', 'offers': ['mint'], 'wanted': ['sage']},
            {'household': 'b', 'offers': ['mint'], 'wanted': ['sage']}]))
        self.assertEqual(result['seated'], 0)
        self.assertEqual(result['tables'], [])
        self.assertEqual(result['unseated'], ['a', 'b'])

    def test_three_households_ring_is_seated_at_one_table(self):
        result = tables.arrange(swap_event([
            {'household': 'a', 'offers': ['mint'], 'wanted': ['basil']},
            {'household': 'b', 'offers': ['basil'], 'wanted': ['thyme']},
            {'household': 'c', 'offers': ['thyme'], 'wanted': ['mint']}]))
        self.assertEqual(result['seated'], 3)
        self.assertEqual(len(result['tables']), 1)
        table = result['tables'][0]
        # Every household gives its own seedling and receives a wanted one.
        givers = {step['from'] for step in table['handoff']}
        receivers = {step['to'] for step in table['handoff']}
        self.assertEqual(givers, receivers, {'a', 'b', 'c'})
        by_giver = {step['from']: step['to'] for step in table['handoff']}
        wants = {'a': {'basil'}, 'b': {'thyme'}, 'c': {'mint'}}
        offers = {'a': 'mint', 'b': 'basil', 'c': 'thyme'}
        for giver, receiver in by_giver.items():
            self.assertIn(offers[giver], wants[receiver])

    def test_every_handoff_uses_a_wanted_seedling_from_another_household(self):
        households = ring(5)
        households[2]['wanted'] = ['k1', 'k3']  # extra acceptable kind
        result = tables.arrange(swap_event(households))
        for table in result['tables']:
            for step in table['handoff']:
                self.assertNotEqual(step['from'], step['to'])
                receiver = next(h for h in households if h['household'] == step['to'])
                self.assertIn(step['seedling'], receiver['wanted'])

    def test_six_households_prefers_full_coverage_over_two_small_tables(self):
        # One six-cycle exists, while (h0,h1) and (h2,h3) can also form two
        # two-person tables leaving h4 and h5 unseated. Covering six households
        # beats covering four even though the small tables raise the floor.
        households = [
            {'household': 'h0', 'offers': ['k0'], 'wanted': ['k5']},
            {'household': 'h1', 'offers': ['k1'], 'wanted': ['k0']},
            {'household': 'h2', 'offers': ['k2'], 'wanted': ['k1', 'k3']},
            {'household': 'h3', 'offers': ['k3'], 'wanted': ['k2']},
            {'household': 'h4', 'offers': ['k4'], 'wanted': ['k3']},
            {'household': 'h5', 'offers': ['k5'], 'wanted': ['k4']}]
        result = tables.arrange(swap_event(households))
        self.assertEqual(result['seated'], 6)
        self.assertEqual(result['unseated'], [])
        self.assertEqual(len(result['tables']), 1)
        self.assertEqual(len(result['tables'][0]['households']), 6)

    def test_floor_breaks_ties_between_equal_coverage_plans(self):
        # Four households admit either one four-cycle (floor 0) or two
        # two-person tables (floor 2) with the same coverage of four.
        households = [
            {'household': 'a', 'offers': ['ka'], 'wanted': ['kb', 'kd']},
            {'household': 'b', 'offers': ['kb'], 'wanted': ['ka', 'kc']},
            {'household': 'c', 'offers': ['kc'], 'wanted': ['kb', 'kd']},
            {'household': 'd', 'offers': ['kd'], 'wanted': ['kc', 'ka']}]
        result = tables.arrange(swap_event(households))
        self.assertEqual(result['seated'], 4)
        self.assertEqual([len(t['households']) for t in result['tables']], [2, 2])
        self.assertEqual(result['guaranteed_handoffs'], 2)

    def test_plan_is_deterministic_across_repeated_runs(self):
        data = swap_event(ring(8))
        first = tables.arrange(data)
        for _ in range(25):
            self.assertEqual(tables.arrange(data), first)

    def test_indistinguishable_households_get_equal_seating_chances(self):
        # a and c are twins; b and d are twins. Swapping the two twins must not
        # change the seat size either one receives.
        households = [
            {'household': 'a', 'offers': ['mint'], 'wanted': ['sage']},
            {'household': 'b', 'offers': ['sage'], 'wanted': ['mint']},
            {'household': 'c', 'offers': ['mint'], 'wanted': ['sage']},
            {'household': 'd', 'offers': ['sage'], 'wanted': ['mint']}]
        result = tables.arrange(swap_event(households))

        def seat_size(plan, label):
            for table in plan['tables']:
                if label in table['households']:
                    return len(table['households'])
            return None

        self.assertEqual(seat_size(result, 'a'), seat_size(result, 'c'))
        self.assertEqual(seat_size(result, 'b'), seat_size(result, 'd'))
        swapped = [dict(households[2]), dict(households[1]),
                   dict(households[0]), dict(households[3])]
        relabeled = tables.arrange(swap_event(swapped))
        for label in ('a', 'b', 'c', 'd'):
            self.assertEqual(seat_size(result, label), seat_size(relabeled, label))

    def test_household_cannot_want_the_seedling_it_brings(self):
        with self.assertRaises(ValueError):
            tables.arrange(swap_event([
                {'household': 'a', 'offers': ['mint'], 'wanted': ['mint']},
                {'household': 'b', 'offers': ['sage'], 'wanted': ['mint']}]))

    def test_duplicate_household_identifiers_are_rejected(self):
        with self.assertRaises(ValueError):
            tables.arrange(swap_event([
                {'household': 'a', 'offers': ['mint'], 'wanted': ['sage']},
                {'household': 'a', 'offers': ['sage'], 'wanted': ['mint']}]))

    def test_unmatched_households_are_reported_not_hidden(self):
        result = tables.arrange(swap_event([
            {'household': 'a', 'offers': ['mint'], 'wanted': ['sage']},
            {'household': 'b', 'offers': ['sage'], 'wanted': ['mint']},
            {'household': 'c', 'offers': ['rose'], 'wanted': ['lily']},
            {'household': 'd', 'offers': ['lily'], 'wanted': ['rose']},
            {'household': 'e', 'offers': ['tulip'], 'wanted': ['orchid']}]))
        self.assertEqual(result['seated'], 4)
        self.assertEqual(result['unseated'], ['e'])

    def test_household_count_is_bounded(self):
        for size in (1, 9):
            with self.subTest(size=size), self.assertRaises(ValueError):
                tables.arrange(swap_event(ring(size)))

    def test_eight_households_are_supported(self):
        result = tables.arrange(swap_event(ring(8)))
        self.assertEqual(result['seated'], 8)


class SwapTableActionTests(OperatorSetup, unittest.TestCase):
    def setUp(self):
        self.start()
        self.data = swap_event([
            {'household': 'a', 'offers': ['ka'], 'wanted': ['kb', 'kd']},
            {'household': 'b', 'offers': ['kb'], 'wanted': ['ka', 'kc']},
            {'household': 'c', 'offers': ['kc'], 'wanted': ['kb', 'kd']},
            {'household': 'd', 'offers': ['kd'], 'wanted': ['kc', 'ka']}])
        self.plan = self.invoke('arrange-swap-tables', self.data)

    def test_arrange_is_idempotent_under_one_request_key(self):
        first, replayed_first = self.app.dispatch('arrange-swap-tables', self.data, 'seat-1')
        second, replayed_second = self.app.dispatch('arrange-swap-tables', self.data, 'seat-1')
        self.assertFalse(replayed_first)
        self.assertTrue(replayed_second)
        self.assertEqual(first, second)

    def test_retry_without_key_keeps_the_same_seating(self):
        again = self.invoke('arrange-swap-tables', self.data)
        self.assertEqual(again, self.plan)

    def test_checkin_records_arrival_against_original_table(self):
        result = self.invoke('checkin-swap-table',
                             {'event': 'fair', 'household': 'a', 'at': 110})
        self.assertTrue(result['recorded'])
        view = self.invoke('read-swap-table', {'event': 'fair', 'table': result['table']})
        self.assertEqual(view['arrived'], {'a': 110})
        self.assertEqual(view['arrival_count'], 1)

    def test_late_or_duplicate_checkin_keeps_original_table_and_time(self):
        first = self.invoke('checkin-swap-table',
                            {'event': 'fair', 'household': 'a', 'at': 110})
        duplicate = self.invoke('checkin-swap-table',
                                {'event': 'fair', 'household': 'a', 'at': 999})
        self.assertFalse(duplicate['recorded'])
        self.assertEqual(duplicate['table'], first['table'])
        self.assertEqual(duplicate['at'], 110)

    def test_checkin_for_unseated_household_is_rejected(self):
        data = swap_event([
            {'household': 'a', 'offers': ['mint'], 'wanted': ['sage']},
            {'household': 'b', 'offers': ['mint'], 'wanted': ['sage']}], event='empty')
        self.invoke('arrange-swap-tables', data)
        with self.assertRaises(ServiceError) as raised:
            self.invoke('checkin-swap-table',
                        {'event': 'empty', 'household': 'a', 'at': 1})
        self.assertEqual(raised.exception.code, 'household_not_seated')

    def test_no_show_seedling_can_be_rebooked_to_a_household_that_wants_it(self):
        # c never checks in; its kc seedling goes to b, who wants kc.
        self.invoke('checkin-swap-table', {'event': 'fair', 'household': 'a', 'at': 110})
        self.invoke('checkin-swap-table', {'event': 'fair', 'household': 'b', 'at': 111})
        result = self.invoke('rebook-swap-seedling',
                             {'event': 'fair', 'household': 'c',
                              'to_household': 'b', 'at': 130})
        self.assertTrue(result['recorded'])
        self.assertEqual(result['seedling'], 'kc')
        # The rebooking is visible from c's original table number.
        c_table = next(table['table'] for table in self.plan['tables']
                       if 'c' in table['households'])
        view = self.invoke('read-swap-table', {'event': 'fair', 'table': c_table})
        self.assertEqual([row['household'] for row in view['rebooked']], ['c'])
        self.assertEqual(view['rebooked'][0]['to_household'], 'b')

    def test_rebook_requires_a_wanted_seedling(self):
        with self.assertRaises(ServiceError) as raised:
            # a brings ka; c wants kb/kd, not ka.
            self.invoke('rebook-swap-seedling',
                        {'event': 'fair', 'household': 'a',
                         'to_household': 'c', 'at': 130})
        self.assertEqual(raised.exception.code, 'rebook_not_wanted')

    def test_rebooked_seedling_cannot_be_claimed_again(self):
        self.invoke('rebook-swap-seedling',
                    {'event': 'fair', 'household': 'c', 'to_household': 'b', 'at': 130})
        # Same request retried: idempotent, not a second booking.
        retry = self.invoke('rebook-swap-seedling',
                            {'event': 'fair', 'household': 'c', 'to_household': 'b', 'at': 130})
        self.assertFalse(retry['recorded'])
        # A second household cannot take the already-promised seedling.
        with self.assertRaises(ServiceError) as raised:
            self.invoke('rebook-swap-seedling',
                        {'event': 'fair', 'household': 'c', 'to_household': 'd', 'at': 140})
        self.assertEqual(raised.exception.code, 'seedling_already_rebooked')

    def test_arrived_owner_keeps_their_seedling(self):
        self.invoke('checkin-swap-table', {'event': 'fair', 'household': 'a', 'at': 110})
        with self.assertRaises(ServiceError) as raised:
            self.invoke('rebook-swap-seedling',
                        {'event': 'fair', 'household': 'a', 'to_household': 'b', 'at': 130})
        self.assertEqual(raised.exception.code, 'owner_arrived')

    def test_rebooked_no_show_cannot_check_in_afterward(self):
        self.invoke('rebook-swap-seedling',
                    {'event': 'fair', 'household': 'c', 'to_household': 'b', 'at': 130})
        with self.assertRaises(ServiceError) as raised:
            self.invoke('checkin-swap-table',
                        {'event': 'fair', 'household': 'c', 'at': 200})
        self.assertEqual(raised.exception.code, 'seedling_already_rebooked')

    def test_event_cannot_be_rearranged_after_checkin(self):
        self.invoke('checkin-swap-table', {'event': 'fair', 'household': 'a', 'at': 110})
        with self.assertRaises(ServiceError) as raised:
            self.invoke('arrange-swap-tables', self.data)
        self.assertEqual(raised.exception.code, 'swap_event_locked')

    def test_unknown_event_and_table_lookups_are_404(self):
        with self.assertRaises(ServiceError) as raised:
            self.invoke('read-swap-table', {'event': 'ghost', 'table': 1})
        self.assertEqual(raised.exception.status, 404)
        with self.assertRaises(ServiceError) as raised:
            self.invoke('read-swap-table', {'event': 'fair', 'table': 99})
        self.assertEqual(raised.exception.code, 'unknown_swap_table')

    def test_state_survives_application_restart(self):
        self.invoke('checkin-swap-table', {'event': 'fair', 'household': 'a', 'at': 110})
        self.restart()
        view = self.invoke('read-swap-table', {'event': 'fair', 'table': 1})
        self.assertEqual(view['arrived'], {'a': 110})

    def restart(self):
        from service.application import Application
        from service.domain import workflow
        self.app = Application(self.database, workflow.configure, workflow.ACTIONS,
                               workflow.REPLAY_ACTIONS)


if __name__ == '__main__':
    unittest.main()
