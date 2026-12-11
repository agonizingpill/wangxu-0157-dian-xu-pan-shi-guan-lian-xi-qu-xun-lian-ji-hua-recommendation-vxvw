"""训练者卡片合档.

一张正卡与一张副卡凭本人核准的两个卡号合为一档。一次续卡只沿用其中一张
卡的难度范围，另一张卡独有的等级不再参与本次候选。合档后，练习完成回执按
训练者组-路线-日期 去重读取，两张卡上的同一条路线不重复计数；后到的回执
仍会进入同一档，因为读取时实时合并，而不是合档时复制一份。
"""
from hashlib import sha256
import json

from domain import members
from runtime.errors import BusinessError

CARD_CHOICES = ('primary', 'secondary')
_ID_FIELDS = ('primary_id', 'primary_card', 'primary_card_id', 'primary_record_id',
              'primary_member_id', 'card_a', 'first_id', 'primary')
_ID_FIELDS_SECONDARY = ('secondary_id', 'secondary_card', 'secondary_card_id',
                        'secondary_record_id', 'secondary_member_id', 'card_b', 'second_id', 'secondary')


def _text(body, keys):
    for key in keys:
        if key in body:
            return body[key]
    return None


def _pair(conn, body):
    primary_id = _text(body, _ID_FIELDS)
    secondary_id = _text(body, _ID_FIELDS_SECONDARY)
    if primary_id is None and secondary_id is None:
        for key in ('cards', 'card_ids', 'ids', 'member_ids'):
            pair = body.get(key)
            if isinstance(pair, list) and len(pair) == 2:
                primary_id, secondary_id = pair
                break
    if type(primary_id) is not str or type(secondary_id) is not str:
        raise BusinessError(
            "primary_id and secondary_id must identify the two approved cards",
            400, code='input',
        )
    primary = members.get(conn, primary_id)
    secondary = members.get(conn, secondary_id)
    if primary['record_id'] == secondary['record_id']:
        raise BusinessError("A card cannot be merged with itself", 422, code='same_card')
    return primary, secondary


def _retain(body):
    for key in ('retain', 'retained_card', 'retain_card', 'retained', 'keep',
                'keep_card', 'use_card', 'source_card', 'window_card'):
        if key in body:
            value = body[key]
            break
    else:
        return None
    if value in ('primary_card', 'main', 'main_card', 'first'):
        return 'primary'
    if value in ('secondary_card', 'second', 'other'):
        return 'secondary'
    if value not in CARD_CHOICES:
        raise BusinessError("retain must be primary or secondary", 400, code='input')
    return value


def _day(body):
    day = body.get('day')
    if day is None:
        return None
    if type(day) is not int or not 1 <= day <= 40000:
        raise BusinessError("day must be an integer in 1–40000", 400, code='input')
    return day


def _completed(conn, ids, low, high, day=None):
    """Distinct 路线-日期 completions for the cards inside a grade window."""
    marks = ','.join('?' * len(ids))
    sql = (
        "SELECT COUNT(*) FROM ("
        "SELECT p.route_id,p.day FROM practice p JOIN routes r ON r.record_id=p.route_id "
        f"WHERE p.member_id IN ({marks}) AND p.outcome='completed' AND r.grade BETWEEN ? AND ?"
    )
    params = [*ids, low, high]
    if day is not None:
        sql += " AND p.day=?"
        params.append(day)
    sql += " GROUP BY p.route_id,p.day)"
    return conn.execute(sql, params).fetchone()[0]


def _option(conn, card, row, ids, day):
    low, high = row['min_grade'], row['max_grade']
    grades = set(range(low, high + 1))
    return {
        'retained_card': card,
        'card_id': row['record_id'],
        'min_grade': low,
        'max_grade': high,
        'grades': sorted(grades),
        'completed': _completed(conn, ids, low, high, day),
    }


def _recommend(conn, primary, secondary, day=None):
    ids = [primary['record_id'], secondary['record_id']]
    options = [
        _option(conn, 'primary', primary, ids, day),
        _option(conn, 'secondary', secondary, ids, day),
    ]
    # Keep the most of the pair's own completed routes; a deeper goal breaks a tie.
    best = max(options, key=lambda item: (
        item['completed'], item['max_grade'],
        item['max_grade'] - item['min_grade'], item['retained_card'] == 'primary',
    ))
    return options, best


def _stored_options(conn, row, day):
    ids = [row['primary_id'], row['secondary_id']]
    options = []
    for card in CARD_CHOICES:
        low, high = row[f'{card}_min_grade'], row[f'{card}_max_grade']
        options.append({
            'retained_card': card,
            'card_id': row[f'{card}_id'],
            'min_grade': low,
            'max_grade': high,
            'grades': list(range(low, high + 1)),
            'completed': _completed(conn, ids, low, high, day),
        })
    return options


def preview(conn, body, role):
    """Show each card's renewal window and the one the desk should recommend."""
    primary, secondary = _pair(conn, body)
    day = _day(body)
    existing = _pair_merge(conn, primary, secondary)
    if existing:
        view = _view(conn, existing, day)
        view['recommended'] = existing['retained_card']
        view['reason'] = 'this pair is already merged'
        return view
    options, best = _recommend(conn, primary, secondary, day)
    covered = set()
    for option in options:
        covered.update(option['grades'])
    return {
        'primary_id': primary['record_id'],
        'secondary_id': secondary['record_id'],
        'day': day,
        'options': options,
        'recommended': best['retained_card'],
        'retained_card': best['retained_card'],
        'min_grade': best['min_grade'],
        'max_grade': best['max_grade'],
        'grades': best['grades'],
        'unavailable_grades': sorted(covered - set(best['grades'])),
        'reason': 'keeps the most of the pair\'s own completed routes; the deeper goal breaks a tie',
    }


def _view(conn, row, day=None):
    # The merge keeps how the renewal was decided; the live window may have been
    # revised since, and both cards always carry the same one.
    live = conn.execute(
        "SELECT min_grade,max_grade,revision FROM members WHERE record_id=?", (row['primary_id'],),
    ).fetchone()
    low, high = (live['min_grade'], live['max_grade']) if live else (row['min_grade'], row['max_grade'])
    retained = set(range(low, high + 1))
    ids = [row['primary_id'], row['secondary_id']]
    cards, covered = [], set()
    for card in CARD_CHOICES:
        card_low, card_high = row[f'{card}_min_grade'], row[f'{card}_max_grade']
        grades = set(range(card_low, card_high + 1))
        covered.update(grades)
        card_view = {
            'card': card,
            'card_id': row[f'{card}_id'],
            'retained': card == row['retained_card'],
            'min_grade': card_low,
            'max_grade': card_high,
            'grades': sorted(grades),
            'unavailable_grades': sorted(grades - retained),
        }
        card_view['completed'] = _completed(conn, [row[f'{card}_id']], card_low, card_high, day)
        cards.append(card_view)
    revisions = {
        card: conn.execute(
            "SELECT revision FROM members WHERE record_id=?", (row[f'{card}_id'],),
        ).fetchone()
        for card in CARD_CHOICES
    }
    view = {
        'record_id': row['record_id'],
        'revision': row['revision'],
        'primary_id': row['primary_id'],
        'secondary_id': row['secondary_id'],
        'account_id': row['primary_id'],
        'member_id': row['primary_id'],
        'merged': True,
        'retained_window': {'min_grade': low, 'max_grade': high, 'grades': sorted(retained)},
        'primary_revision': revisions['primary']['revision'] if revisions['primary'] else None,
        'secondary_revision': revisions['secondary']['revision'] if revisions['secondary'] else None,
        'retained_card': row['retained_card'],
        'original_ranges': {
            card: {'min_grade': row[f'{card}_min_grade'], 'max_grade': row[f'{card}_max_grade']}
            for card in CARD_CHOICES
        },
        'min_grade': low,
        'max_grade': high,
        'grades': sorted(retained),
        'window': {'min_grade': low, 'max_grade': high, 'grades': sorted(retained),
                   'revision': live['revision'] if live else None},
        'unavailable_grades': sorted(covered - retained),
        'cards': cards,
    }
    view['completed'] = _completed(conn, ids, low, high, day)
    view['options'] = _stored_options(conn, row, day)
    if day is not None:
        view['day'] = day
    return view


def _pair_merge(conn, primary, secondary):
    return conn.execute(
        "SELECT * FROM member_merges WHERE "
        "(primary_id=? AND secondary_id=?) OR (primary_id=? AND secondary_id=?) "
        "ORDER BY record_id LIMIT 1",
        (primary['record_id'], secondary['record_id'],
         secondary['record_id'], primary['record_id']),
    ).fetchone()


def merge(conn, body, role):
    """Merge one card pair; repeating the same pair returns the stored merge."""
    primary, secondary = _pair(conn, body)
    existing = _pair_merge(conn, primary, secondary)
    if existing:
        # A retry of the same pair, in either order, is the same merge.
        requested = _retain(body)
        if requested is not None and requested != existing['retained_card']:
            raise BusinessError("Merge already recorded with a different retained card", 409, code='duplicate')
        return _view(conn, existing, _day(body))
    if conn.execute(
        "SELECT 1 FROM member_merges WHERE secondary_id=?", (primary['record_id'],),
    ).fetchone():
        raise BusinessError("Primary card is already merged under another card", 409, code='already_merged')
    if conn.execute(
        "SELECT 1 FROM member_merges WHERE primary_id=?", (secondary['record_id'],),
    ).fetchone():
        raise BusinessError("Secondary card already holds merged cards", 409, code='already_merged')

    day = _day(body)
    retain = _retain(body)
    if retain is None:
        _, best = _recommend(conn, primary, secondary, day)
        retain = best['retained_card']
    source = primary if retain == 'primary' else secondary
    low, high = source['min_grade'], source['max_grade']

    record_id = body.get('record_id')
    if record_id is None:
        record_id = "merge-" + sha256(
            f"{primary['record_id']}\0{secondary['record_id']}".encode(),
        ).hexdigest()[:23]
    if type(record_id) is not str or not 1 <= len(record_id.strip()) <= 64:
        raise BusinessError("record_id must identify the source record", 400, code='input')
    record_id = record_id.strip()
    clash = conn.execute("SELECT * FROM member_merges WHERE record_id=?", (record_id,)).fetchone()
    if clash:
        if clash['primary_id'] == primary['record_id'] and clash['secondary_id'] == secondary['record_id']:
            return _view(conn, clash, day)
        raise BusinessError("Record ID already identifies a different merge", 409, code='duplicate')

    # The renewed account carries exactly one card's window, on both records.
    for card in (primary, secondary):
        if (card['min_grade'], card['max_grade']) != (low, high):
            conn.execute(
                "UPDATE members SET min_grade=?,max_grade=?,revision=revision+1 WHERE record_id=?",
                (low, high, card['record_id']),
            )
    conn.execute(
        'INSERT INTO member_merges (record_id,"primary_id","secondary_id","retained_card",'
        '"min_grade","max_grade","primary_min_grade","primary_max_grade",'
        '"secondary_min_grade","secondary_max_grade") VALUES (?,?,?,?,?,?,?,?,?,?)',
        (record_id, primary['record_id'], secondary['record_id'], retain, low, high,
         primary['min_grade'], primary['max_grade'], secondary['min_grade'], secondary['max_grade']),
    )
    return _view(conn, conn.execute(
        "SELECT * FROM member_merges WHERE record_id=?", (record_id,),
    ).fetchone(), day)


def list_records(conn, body, role):
    limit = body.get("limit", 25)
    after = body.get("after", "")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise BusinessError("limit must be an integer between 1 and 100", 400, code="input")
    if type(after) is not str or len(after) > 64:
        raise BusinessError("after must be a record ID", 400, code="input")
    criterion = body.get('primary_id')
    if 'primary_id' in body:
        if type(criterion) is not str:
            raise BusinessError("primary_id has an invalid value for its filter", 400, code="input")
        rows = conn.execute(
            'SELECT * FROM member_merges WHERE "primary_id"=? AND record_id>? ORDER BY record_id LIMIT ?',
            (criterion, after, limit + 1),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM member_merges WHERE record_id>? ORDER BY record_id LIMIT ?",
            (after, limit + 1),
        ).fetchall()
    return {
        "items": [_view(conn, row) for row in rows[:limit]],
        "next": rows[limit - 1]["record_id"] if len(rows) > limit else None,
    }


def history(conn, body, role):
    record_id = body.get('record_id')
    if type(record_id) is not str or not record_id:
        raise BusinessError("Missing record ID", 400, code="input")
    current = conn.execute("SELECT * FROM member_merges WHERE record_id=?", (record_id,)).fetchone()
    if current is None:
        raise BusinessError("Unknown 合档记录", 404, code="not_found")
    since, limit = body.get("after_revision", 0), body.get("limit", 25)
    if type(since) is not int or not 0 <= since <= current["revision"]:
        raise BusinessError("Revision cursor is out of range", 400, code="input")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise BusinessError("History limit must be in 1–100", 400, code="input")
    rows = conn.execute(
        "SELECT revision,snapshot,recorded_at FROM member_merges_revisions "
        "WHERE record_id=? AND revision>? ORDER BY revision LIMIT ?",
        (current["record_id"], since, limit + 1),
    ).fetchall()
    return {
        "record_id": current["record_id"], "revision": current["revision"],
        "history": [{"revision": row["revision"], "recorded_at": row["recorded_at"],
                      "snapshot": json.loads(row["snapshot"])} for row in rows[:limit]],
        "next_revision": rows[limit - 1]["revision"] if len(rows) > limit else None,
    }


def get_record(conn, body, role):
    record_id = body.get('record_id')
    if type(record_id) is not str or not record_id:
        raise BusinessError("Missing record ID", 400, code="input")
    row = conn.execute("SELECT * FROM member_merges WHERE record_id=?", (record_id,)).fetchone()
    if row is None:
        raise BusinessError("Unknown 合档记录", 404, code="not_found")
    return _view(conn, row, _day(body))
