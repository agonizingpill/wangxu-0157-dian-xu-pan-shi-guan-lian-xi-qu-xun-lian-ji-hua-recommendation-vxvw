"""合档：两张卡凭本人核准的卡号合为一档，读取按人-路线-日期去重。"""
from time import perf_counter

from runtime.dispatch import invoke
from runtime.errors import BusinessError
from tests.support import ServiceCase, contains


GRADES = ['blue', 'green', 'orange', 'white']


class MergeCase(ServiceCase):
    """石青的两张卡：正卡 1–4 级，副卡 3–6 级，当天合共 16 条三级线。"""

    def setUp(self):
        super().setUp()
        self.member_ids = []
        for index in range(1, 5):
            invoke('open-zone', {'record_id': f'zw{index}', 'name': f'主墙{index}',
                                 'area': 'vertical', 'capacity': 24, 'status': 'open'}, 'admin', self.database)
        for index in range(16):
            invoke('set-route', {'record_id': f't3-{index:02d}', 'zone_id': f'zw{index // 4 + 1}',
                                 'move': ('balance', 'reach', 'footwork', 'traverse')[index % 4],
                                 'grade': 3, 'color': GRADES[index % 4], 'status': 'ready'},
                   'operator', self.database)
        invoke('set-route', {'record_id': 'warm-1', 'zone_id': 'zw1', 'move': 'balance',
                             'grade': 1, 'color': 'white', 'status': 'ready'}, 'operator', self.database) if False else None
        for name, grade, move in (('warm-1', 1, 'balance'), ('crux-6', 6, 'reach')):
            invoke('open-zone', {'record_id': f'z-{name}', 'name': f'附墙-{name}',
                                 'area': 'slab', 'capacity': 4, 'status': 'open'}, 'admin', self.database)
            invoke('set-route', {'record_id': name, 'zone_id': f'z-{name}', 'move': move,
                                 'grade': grade, 'color': 'blue', 'status': 'ready'},
                   'operator', self.database)
        self.primary = self.add_card('sc-primary', 1, 4, 'balance')
        self.secondary = self.add_card('sc-secondary', 3, 6, 'reach')
        # 同名会员，成绩不并入。
        self.namesake = self.add_card('sc-namesake', 3, 6, 'footwork', nickname='石青')
        self.log_owned()

    def add_card(self, record_id, low, high, preferred, nickname='石青'):
        invoke('enroll', {'record_id': record_id, 'nickname': nickname, 'min_grade': low,
                          'max_grade': high, 'preferred': preferred}, 'operator', self.database)
        self.member_ids.append(record_id)
        return record_id

    def log_owned(self):
        day = 40
        primary_routes = [f't3-{index:02d}' for index in range(12)]
        secondary_routes = [f't3-{index:02d}' for index in range(4, 16)]
        for index, route in enumerate(primary_routes):
            invoke('log-practice', {'record_id': f'pp-{index}', 'member_id': self.primary,
                                    'route_id': route, 'day': day, 'outcome': 'completed'},
                   'operator', self.database)
        for index, route in enumerate(secondary_routes):
            invoke('log-practice', {'record_id': f'ps-{index}', 'member_id': self.secondary,
                                    'route_id': route, 'day': day, 'outcome': 'completed'},
                   'operator', self.database)
        invoke('open-zone', {'record_id': 'z-name', 'name': '同名墙', 'area': 'overhang',
                             'capacity': 4, 'status': 'open'}, 'admin', self.database)
        invoke('set-route', {'record_id': 'n3-1', 'zone_id': 'z-name', 'move': 'traverse',
                             'grade': 3, 'color': 'blue', 'status': 'ready'},
               'operator', self.database)
        invoke('log-practice', {'record_id': 'pn-0', 'member_id': self.namesake,
                                'route_id': 'n3-1', 'day': day, 'outcome': 'completed'},
               'operator', self.database)
        self.day = day

    def merge(self, **extra):
        body = {'primary_id': self.primary, 'secondary_id': self.secondary}
        body.update(extra)
        return invoke('merge-cards', body, 'operator', self.database)


class MergeTests(MergeCase):
    def test_recommends_one_card_range_not_the_union(self):
        result = invoke('preview-merge', {'primary_id': self.primary,
                                          'secondary_id': self.secondary,
                                          'day': self.day}, 'viewer', self.database)
        contains(self, result, {
            'recommended': 'secondary', 'retained_card': 'secondary',
            'min_grade': 3, 'max_grade': 6,
            'grades': [3, 4, 5, 6], 'unavailable_grades': [1, 2],
        })
        # Each option is exactly one card's recorded window.
        windows = {entry['retained_card']: (entry['min_grade'], entry['max_grade'])
                   for entry in result['options']}
        self.assertEqual(windows, {'primary': (1, 4), 'secondary': (3, 6)})

    def test_merge_retains_selected_window(self):
        result = self.merge(day=self.day)
        contains(self, result, {
            'retained_card': 'secondary', 'min_grade': 3, 'max_grade': 6,
            'completed': 16, 'unavailable_grades': [1, 2],
        })
        for card in (self.primary, self.secondary):
            goals = invoke('matches-goals', {'record_id': card, 'grade': 6}, 'viewer', self.database)
            self.assertTrue(goals['matches'], goals)
            goals = invoke('matches-goals', {'record_id': card, 'grade': 1}, 'viewer', self.database)
            self.assertFalse(goals['matches'], goals)
        # 明确指定沿用正卡则另一档。
        with self.assertRaises(BusinessError) as rejected:
            invoke('merge-cards', {'primary_id': self.primary, 'secondary_id': self.secondary,
                                   'retain': 'primary'}, 'operator', self.database)
        self.assertEqual(rejected.exception.code, 'duplicate')

    def test_primary_reads_all_sixteen_routes(self):
        before = invoke('recent-completed', {'member_id': self.primary, 'day': self.day},
                        'viewer', self.database)
        self.assertEqual(len(before['completed']), 12, before)
        self.assertEqual(len(invoke('recent-completed', {'member_id': self.secondary,
                                                         'day': self.day}, 'viewer',
                                    self.database)['completed']), 12)
        self.merge(day=self.day)
        result = invoke('recent-completed', {'member_id': self.primary, 'day': self.day},
                        'viewer', self.database)
        self.assertEqual(len(result['completed']), 16, result)
        self.assertEqual({row['route_id'] for row in result['completed']},
                         {f't3-{index:02d}' for index in range(16)})
        # 同名会员的成绩仍归本人，不能充当第 17 条。
        self.assertNotIn('n3-1', {row['route_id'] for row in result['completed']})
        namesake = invoke('recent-completed', {'member_id': self.namesake, 'day': self.day},
                          'viewer', self.database)
        contains(self, namesake, {'completed': [{'route_id': 'n3-1'}]})
        listed = invoke('list-practice', {'member_id': self.primary}, 'viewer', self.database)
        rows = [item for item in listed['items'] if item['day'] == self.day]
        self.assertEqual(len(rows), 24, len(rows))

    def test_late_secondary_record_becomes_seventeenth(self):
        self.merge(day=self.day)
        invoke('open-zone', {'record_id': 'z-late', 'name': '后到墙', 'area': 'vertical',
                             'capacity': 4, 'status': 'open'}, 'admin', self.database)
        invoke('set-route', {'record_id': 't3-late', 'zone_id': 'z-late', 'move': 'reach',
                             'grade': 3, 'color': 'blue', 'status': 'ready'},
               'operator', self.database)
        invoke('log-practice', {'record_id': 'late-3', 'member_id': self.secondary,
                                'route_id': 't3-late', 'day': self.day, 'outcome': 'completed'},
               'operator', self.database)
        result = invoke('recent-completed', {'member_id': self.primary, 'day': self.day},
                        'viewer', self.database)
        self.assertEqual(len(result['completed']), 17, result)

    def test_retry_does_not_duplicate_or_discard(self):
        first = self.merge(day=self.day)
        invoke('open-zone', {'record_id': 'z-late', 'name': '后到墙', 'area': 'vertical',
                             'capacity': 4, 'status': 'open'}, 'admin', self.database)
        invoke('set-route', {'record_id': 't3-late', 'zone_id': 'z-late', 'move': 'reach',
                             'grade': 3, 'color': 'blue', 'status': 'ready'},
               'operator', self.database)
        invoke('log-practice', {'record_id': 'late-3', 'member_id': self.secondary,
                                'route_id': 't3-late', 'day': self.day, 'outcome': 'completed'},
               'operator', self.database)
        retry = self.merge(day=self.day)
        self.assertEqual(retry['record_id'], first['record_id'])
        self.assertEqual(retry['completed'], 17)
        listed = invoke('list-merges', {}, 'viewer', self.database)
        self.assertEqual(len(listed['items']), 1, listed)
        result = invoke('recent-completed', {'member_id': self.primary, 'day': self.day},
                        'viewer', self.database)
        self.assertEqual(len(result['completed']), 17, result)

    def test_plan_recommendations_follow_renewed_window(self):
        self.merge(day=self.day)
        invoke('request-plan', {'record_id': 'sc-plan', 'member_id': self.primary,
                                'day': self.day + 1, 'limit_count': 4, 'rotation': 'preferred'},
               'operator', self.database)
        result = invoke('recommend-practice', {'record_id': 'sc-plan'}, 'viewer', self.database)
        contains(self, result, {'min_grade': 3, 'max_grade': 6})
        for candidate in result['candidates']:
            self.assertTrue(3 <= candidate['grade'] <= 6, candidate)
        self.assertNotIn('warm-1', {candidate['route'] for candidate in result['candidates']})

    def test_merged_goals_revised_as_one_window(self):
        self.merge(day=self.day)
        drafted = invoke('matches-goals', {'record_id': self.primary, 'grade': 4}, 'viewer', self.database)
        result = invoke('revise-goals', {'record_id': self.primary, 'expected': drafted['revision'],
                                         'min_grade': 4, 'max_grade': 6}, 'operator', self.database)
        contains(self, result, {'min_grade': 4, 'max_grade': 6})
        for card in (self.primary, self.secondary):
            goals = invoke('matches-goals', {'record_id': card, 'grade': 3}, 'viewer', self.database)
            self.assertFalse(goals['matches'], goals)
        merged = invoke('list-merges', {'primary_id': self.primary}, 'viewer', self.database)['items'][0]
        contains(self, merged, {'min_grade': 4, 'max_grade': 6})
        self.assertEqual(merged['retained_card'], 'secondary')

    def test_nickname_alone_cannot_merge(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('merge-cards', {'nickname': '石青'}, 'operator', self.database)
        self.assertEqual(rejected.exception.status, 400)
        self.assertEqual(rejected.exception.code, 'input')
        # 同名会员仍各自独立，没有被并档。
        listed = invoke('list-merges', {}, 'viewer', self.database)
        contains(self, listed, {'items': []})

    def test_merge_rejects_same_or_foreign_card(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('merge-cards', {'primary_id': self.primary, 'secondary_id': self.primary},
                   'operator', self.database)
        self.assertEqual(rejected.exception.code, 'same_card')
        with self.assertRaises(BusinessError) as rejected:
            invoke('merge-cards', {'primary_id': self.primary, 'secondary_id': 'not-a-card'},
                   'operator', self.database)
        self.assertEqual(rejected.exception.status, 404)
        with self.assertRaises(BusinessError) as rejected:
            invoke('merge-cards', {'primary_id': self.primary, 'secondary_id': self.secondary},
                   'viewer', self.database)
        self.assertEqual(rejected.exception.status, 403)

    def test_retry_with_idempotency_key(self):
        key = 'renew-sc-1'
        body = {'primary_id': self.primary, 'secondary_id': self.secondary, 'day': self.day}
        first = invoke('merge-cards', body, 'operator', self.database, request_key=key)
        invoke('open-zone', {'record_id': 'z-late', 'name': '后到墙', 'area': 'vertical',
                             'capacity': 4, 'status': 'open'}, 'admin', self.database)
        invoke('set-route', {'record_id': 't3-late', 'zone_id': 'z-late', 'move': 'reach',
                             'grade': 3, 'color': 'blue', 'status': 'ready'},
               'operator', self.database)
        invoke('log-practice', {'record_id': 'late-3', 'member_id': self.secondary,
                                'route_id': 't3-late', 'day': self.day, 'outcome': 'completed'},
               'operator', self.database)
        again = invoke('merge-cards', body, 'operator', self.database, request_key=key)
        self.assertEqual(first, again)
        result = invoke('recent-completed', {'member_id': self.primary, 'day': self.day},
                        'viewer', self.database)
        self.assertEqual(len(result['completed']), 17, result)


class MergePreviewTests(MergeCase):
    def test_preview_is_stable_after_merge(self):
        first = invoke('preview-merge', {'primary_id': self.primary, 'secondary_id': self.secondary,
                                        'day': self.day}, 'viewer', self.database)
        merged = self.merge(day=self.day)
        again = invoke('preview-merge', {'primary_id': self.secondary, 'secondary_id': self.primary,
                                        'day': self.day}, 'viewer', self.database)
        self.assertEqual(first['recommended'], again['recommended'])
        self.assertEqual(merged['retained_card'], again['retained_card'])
        self.assertEqual(merged['record_id'], again['record_id'])
        self.assertEqual(len(again['options']), 2)

    def test_member_reads_show_account(self):
        self.merge(day=self.day)
        listed = invoke('list-members', {'nickname': '石青'}, 'viewer', self.database)
        cards = {item['record_id']: item for item in listed['items'] if item['record_id'] in
                 (self.primary, self.secondary, self.namesake)}
        self.assertTrue(cards[self.primary]['merged'])
        self.assertEqual(cards[self.primary]['account_id'], self.primary)
        self.assertEqual(cards[self.secondary]['merged_with'], self.primary)
        self.assertFalse(cards[self.namesake]['merged'])


class MergeLatencyTests(ServiceCase):
    def test_five_pairs_merge_promptly(self):
        invoke('open-zone', {'record_id': 'lz', 'name': '速度墙', 'area': 'slab',
                             'capacity': 30, 'status': 'open'}, 'admin', self.database)
        for index in range(4):
            invoke('set-route', {'record_id': f'lr-{index}', 'zone_id': 'lz', 'move': 'balance',
                                 'grade': 3, 'color': GRADES[index], 'status': 'ready'},
                   'operator', self.database)
        pairs = []
        for index in range(5):
            invoke('enroll', {'record_id': f'lp-{index}', 'nickname': f'续卡人{index}',
                              'min_grade': 1, 'max_grade': 4, 'preferred': 'balance'},
                   'operator', self.database)
            invoke('enroll', {'record_id': f'ls-{index}', 'nickname': f'续卡人{index}',
                              'min_grade': 3, 'max_grade': 6, 'preferred': 'reach'},
                   'operator', self.database)
            pairs.append((f'lp-{index}', f'ls-{index}'))
        timings = []
        for primary, secondary in pairs:
            started = perf_counter()
            result = invoke('merge-cards', {'primary_id': primary, 'secondary_id': secondary},
                            'operator', self.database)
            invoke('list-merges', {'primary_id': primary}, 'viewer', self.database)
            timings.append(perf_counter() - started)
            contains(self, result, {'retained_card': 'secondary', 'min_grade': 3, 'max_grade': 6})
        fast = [value for value in timings if value < 0.025]
        self.assertGreaterEqual(len(fast), 4, timings)
