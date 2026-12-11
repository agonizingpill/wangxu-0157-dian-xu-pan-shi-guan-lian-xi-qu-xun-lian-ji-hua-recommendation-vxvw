"""Merged-account lookups shared by member, practice and plan reads."""


def merge_record(conn, member_id):
    if type(member_id) is not str or not member_id:
        return None
    return conn.execute(
        "SELECT * FROM member_merges WHERE primary_id=? OR secondary_id=? "
        "ORDER BY record_id LIMIT 1",
        (member_id, member_id),
    ).fetchone()


def cards(conn, member_id):
    """Every card that now belongs to this member's merged account."""
    row = merge_record(conn, member_id)
    if row is None:
        return [member_id] if type(member_id) is str and member_id else []
    return [row['primary_id'], row['secondary_id']]


def primary_id(conn, member_id):
    row = merge_record(conn, member_id)
    return row['primary_id'] if row else member_id


def window(conn, member_id):
    """The single grade window carried into this renewal."""
    target = primary_id(conn, member_id)
    member = conn.execute(
        "SELECT record_id,min_grade,max_grade FROM members WHERE record_id=?", (target,),
    ).fetchone()
    if member is None:
        return None
    return {'account_id': member['record_id'],
            'min_grade': member['min_grade'], 'max_grade': member['max_grade']}


def revision(conn, member_id):
    target = primary_id(conn, member_id)
    row = conn.execute("SELECT revision FROM members WHERE record_id=?", (target,)).fetchone()
    return row['revision'] if row else None
