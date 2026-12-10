"""Persistence and business actions for seedling swap table events.

Actions:

* ``arrange-swap-tables``  plan tables for an event (rearranging replaces the
  previous plan only while nobody has checked in yet);
* ``checkin-swap-table``    record a household as arrived at its assigned table;
* ``rebook-swap-seedling``  give a no-show household's seedling to another
  household that wants it;
* ``read-swap-table``       look a table up by its original table number.

All mutating actions are idempotent through the application's request receipts
and deterministic through :mod:`service.domain.tables`.
"""
import json

from ..codec import encode
from ..errors import ServiceError
from .editions import identifier, integer
from . import tables

ACTIONS = {
    'arrange': 'arrange-swap-tables',
    'checkin': 'checkin-swap-table',
    'rebook': 'rebook-swap-seedling',
    'read': 'read-swap-table',
}


def configure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS swap_event(
        event TEXT PRIMARY KEY, planned_at INTEGER NOT NULL,
        households TEXT NOT NULL, plan TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS swap_table(
        event TEXT NOT NULL, table_no INTEGER NOT NULL,
        members TEXT NOT NULL, handoff TEXT NOT NULL,
        PRIMARY KEY(event, table_no),
        FOREIGN KEY(event) REFERENCES swap_event(event)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS swap_assignment(
        event TEXT NOT NULL, household TEXT NOT NULL, table_no INTEGER NOT NULL,
        PRIMARY KEY(event, household),
        FOREIGN KEY(event, table_no) REFERENCES swap_table(event, table_no)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS swap_checkin(
        event TEXT NOT NULL, household TEXT NOT NULL, table_no INTEGER NOT NULL,
        at INTEGER NOT NULL,
        PRIMARY KEY(event, household),
        FOREIGN KEY(event, household) REFERENCES swap_assignment(event, household)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS swap_rebook(
        event TEXT NOT NULL, household TEXT NOT NULL, seedling TEXT NOT NULL,
        to_household TEXT NOT NULL, at INTEGER NOT NULL,
        PRIMARY KEY(event, household),
        FOREIGN KEY(event, household) REFERENCES swap_assignment(event, household)
    )''')


def _get_event(db, event):
    row = db.execute('SELECT * FROM swap_event WHERE event=?', (event,)).fetchone()
    if row is None:
        raise ServiceError(404, 'unknown_swap_event', 'Arrange the event before using it')
    return row


def arrange(db, data):
    event, households = tables.parse_event(data)
    at = integer(data['at'], 'at')
    # Plan deterministically in Python before touching the database so the
    # expensive search does not extend the write-lock hold time for concurrent
    # operators; only the short persistence writes run inside the transaction.
    plan = tables.plan_event(households)
    previous = db.execute('SELECT event FROM swap_event WHERE event=?', (event,)).fetchone()
    if previous is not None:
        # A plan may be rearranged for another round only before anyone has
        # arrived; check-ins pin the original seating.
        arrived = db.execute('SELECT COUNT(*) FROM swap_checkin WHERE event=?', (event,)).fetchone()[0]
        if arrived:
            raise ServiceError(409, 'swap_event_locked',
                               'The event already has check-ins and cannot be rearranged')
        db.execute('DELETE FROM swap_rebook WHERE event=?', (event,))
        db.execute('DELETE FROM swap_assignment WHERE event=?', (event,))
        db.execute('DELETE FROM swap_table WHERE event=?', (event,))
        db.execute('DELETE FROM swap_event WHERE event=?', (event,))
    db.execute('INSERT INTO swap_event(event, planned_at, households, plan) VALUES(?,?,?,?)',
               (event, at, encode(households), encode(plan)))
    for table in plan['tables']:
        db.execute('INSERT INTO swap_table(event, table_no, members, handoff) VALUES(?,?,?,?)',
                   (event, table['table'], encode(table['households']), encode(table['handoff'])))
        for member in table['households']:
            db.execute('INSERT INTO swap_assignment(event, household, table_no) VALUES(?,?,?)',
                       (event, member, table['table']))
    return {'event': event, 'at': at, **plan}


def checkin(db, data):
    event = identifier(data['event'], 'event')
    household = identifier(data['household'], 'household')
    at = integer(data['at'], 'at')
    _get_event(db, event)
    assignment = db.execute('SELECT table_no FROM swap_assignment WHERE event=? AND household=?',
                            (event, household)).fetchone()
    if assignment is None:
        raise ServiceError(404, 'household_not_seated',
                           'The household was not invited to any table for this event')
    table_no = assignment['table_no']
    previous = db.execute('SELECT at FROM swap_checkin WHERE event=? AND household=?',
                          (event, household)).fetchone()
    if previous is not None:
        # Repeated check-in is a harmless retry, including a late duplicate, and
        # always reports the original table.
        return {'event': event, 'household': household, 'table': table_no,
                'at': previous['at'], 'recorded': False}
    if db.execute('SELECT 1 FROM swap_rebook WHERE event=? AND household=?',
                  (event, household)).fetchone() is not None:
        raise ServiceError(409, 'seedling_already_rebooked',
                           'The seedling was already given away, so the household cannot check in')
    db.execute('INSERT INTO swap_checkin(event, household, table_no, at) VALUES(?,?,?,?)',
               (event, household, table_no, at))
    return {'event': event, 'household': household, 'table': table_no,
            'at': at, 'recorded': True}


def rebook(db, data):
    event = identifier(data['event'], 'event')
    household = identifier(data['household'], 'household')
    to_household = identifier(data['to_household'], 'to_household')
    at = integer(data['at'], 'at')
    _get_event(db, event)
    if household == to_household:
        raise ServiceError(422, 'invalid_rebook', 'A seedling cannot be rebooked to its owner')
    owner = db.execute('''SELECT a.table_no, t.handoff
        FROM swap_assignment a JOIN swap_table t
        ON t.event=a.event AND t.table_no=a.table_no
        WHERE a.event=? AND a.household=?''', (event, household)).fetchone()
    if owner is None:
        raise ServiceError(404, 'household_not_seated',
                           'Only a seated household owns a seedling that can be rebooked')
    target = db.execute('SELECT table_no FROM swap_assignment WHERE event=? AND household=?',
                        (event, to_household)).fetchone()
    if target is None:
        raise ServiceError(404, 'household_not_seated', 'The receiving household is not seated')
    if db.execute('SELECT 1 FROM swap_checkin WHERE event=? AND household=?',
                  (event, household)).fetchone() is not None:
        raise ServiceError(409, 'owner_arrived',
                           'The owner already arrived, so the seedling is not free to rebook')
    already = db.execute('SELECT to_household, at FROM swap_rebook WHERE event=? AND household=?',
                         (event, household)).fetchone()
    if already is not None:
        if already['to_household'] != to_household:
            raise ServiceError(409, 'seedling_already_rebooked',
                               'This seedling was already given to another household')
        return {'event': event, 'household': household, 'to_household': to_household,
                'at': already['at'], 'recorded': False}
    handoff = [step for step in json.loads(owner['handoff']) if step['from'] == household]
    seedling = handoff[0]['seedling']
    stored = json.loads(_get_event(db, event)['households'])
    receiver = next(row for row in stored if row['household'] == to_household)
    if seedling not in receiver['wanted']:
        raise ServiceError(422, 'rebook_not_wanted',
                           'The receiving household does not want this seedling')
    db.execute('''INSERT INTO swap_rebook(event, household, seedling, to_household, at)
        VALUES(?,?,?,?,?)''', (event, household, seedling, to_household, at))
    return {'event': event, 'household': household, 'seedling': seedling,
            'to_household': to_household, 'at': at, 'recorded': True}


def read_table(db, data):
    event = identifier(data['event'], 'event')
    table_no = integer(data['table'], 'table', 1)
    _get_event(db, event)
    table = db.execute('SELECT * FROM swap_table WHERE event=? AND table_no=?',
                       (event, table_no)).fetchone()
    if table is None:
        raise ServiceError(404, 'unknown_swap_table', 'No table with this number at the event')
    members = json.loads(table['members'])
    arrived_rows = db.execute('''SELECT household, at FROM swap_checkin
        WHERE event=? AND table_no=? ORDER BY at, household''', (event, table_no)).fetchall()
    arrived = {row['household']: row['at'] for row in arrived_rows}
    rebooked_rows = db.execute('''SELECT r.household, r.seedling, r.to_household, r.at
        FROM swap_rebook r JOIN swap_assignment a
        ON a.event=r.event AND a.household=r.household
        WHERE r.event=? AND a.table_no=? ORDER BY r.at, r.household''',
                               (event, table_no)).fetchall()
    rebooked = [{'household': row['household'], 'seedling': row['seedling'],
                 'to_household': row['to_household'], 'at': row['at']} for row in rebooked_rows]
    return {
        'event': event,
        'table': table_no,
        'households': members,
        'arrived': arrived,
        'arrival_count': len(arrived),
        'rebooked': rebooked,
        'handoff': json.loads(table['handoff']),
    }
