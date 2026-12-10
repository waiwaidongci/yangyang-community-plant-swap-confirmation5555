"""Seedling swap table planning, check-in and leftover rebooking.

Each household brings one seedling and names the kinds it would accept. A table
works only when every household can both give its seedling away and receive a
wanted seedling from another household at the same table. With one seedling per
household that is exactly a directed cycle: household ``i`` hands its seedling
to the next household, so every edge goes from a giver to a household that
wants the giver's kind. A table therefore corresponds to a cycle of length two
or more; a whole event is a collection of disjoint cycles (a cycle cover of the
seated households).

Planning is fully deterministic: households are identified by their position
in the request, every enumeration follows index order and every tie is broken
lexicographically. Swapping the identities of two indistinguishable
households therefore only swaps their names in the answer, never their
chances.
"""
from .editions import identifier, identifiers, integer

MIN_HOUSEHOLDS = 2
MAX_HOUSEHOLDS = 8


def household(record, position):
    if not isinstance(record, dict):
        raise ValueError('Each household must be an object')
    label = identifier(record['household'], 'household')
    offers = identifiers(record['offers'], 'offers')
    wanted = identifiers(record['wanted'], 'wanted')
    if len(offers) != 1:
        raise ValueError('Each household brings exactly one seedling')
    if set(offers) & set(wanted):
        # A household cannot trade with itself; its own kind is never a useful
        # want for the single seedling it brings.
        raise ValueError('A household cannot want the seedling it brings')
    return {'household': label, 'offers': offers[0], 'wanted': tuple(wanted),
            'position': position}


def parse_event(data):
    event = identifier(data['event'], 'event')
    rows = data['households']
    if not isinstance(rows, list) or not MIN_HOUSEHOLDS <= len(rows) <= MAX_HOUSEHOLDS:
        raise ValueError(f'households must contain {MIN_HOUSEHOLDS}–{MAX_HOUSEHOLDS} objects')
    households = [household(row, index) for index, row in enumerate(rows)]
    labels = [row['household'] for row in households]
    if len(set(labels)) != len(labels):
        raise ValueError('household identifiers must be unique within an event')
    return event, households


def adjacency(households):
    """Edge i->j when j wants the single seedling i brings (i != j)."""
    n = len(households)
    edge = [[False] * n for _ in range(n)]
    for i, giver in enumerate(households):
        for j, receiver in enumerate(households):
            if i != j and giver['offers'] in receiver['wanted']:
                edge[i][j] = True
    return edge


def enumerate_cycles(n, edge):
    """Return every feasible table as {frozenset of indices: canonical cycle}.

    A feasible table is any subset of at least two vertices that admits a
    directed cycle covering all of them. Each cycle starts at its smallest
    member so rotations are visited once, and the lexicographically smallest
    ordering is kept as the canonical hand-off direction.
    """
    tables = {}

    def walk(start, node, visited, path):
        if len(path) >= 2 and edge[node][start]:
            members = frozenset(path)
            canonical = tuple(path)
            current = tables.get(members)
            if current is None or canonical < current:
                tables[members] = canonical
        for nxt in range(start + 1, n):
            if nxt not in visited and edge[node][nxt]:
                walk(start, nxt, visited | {nxt}, path + [nxt])

    for start in range(n):
        walk(start, start, frozenset((start,)), [start])
    return tables


def members_of(mask):
    return tuple(i for i in range(mask.bit_length()) if mask & (1 << i))


def plan_key(plan):
    """Canonical, lexicographically comparable signature of a plan."""
    return tuple(sorted(members_of(mask) for mask in plan))


def better(candidate, held):
    """More seated households first, then a higher absence floor, then the
    lexicographically smallest plan (which keeps symmetric households equal)."""
    if held is None:
        return True
    if (candidate[0], candidate[1]) != (held[0], held[1]):
        return (candidate[0], candidate[1]) > (held[0], held[1])
    return plan_key(candidate[2]) < plan_key(held[2])


def best_partition(n, edge):
    """Choose the deterministic optimum partition into disjoint cycles.

    The plan first seats as many households as possible. Among maximum-coverage
    plans it raises the guaranteed hand-off floor, i.e. the minimum number of
    households that still complete their exchange when any single household is
    absent. A table survives an absence only when it is a two-person table, so
    that floor is the count of two-person tables (larger tables break entirely
    when one member is missing). Remaining ties fall to the lexicographically
    smallest plan so indistinguishable households keep identical chances.
    """
    tables = enumerate_cycles(n, edge)
    options = sorted(tables, key=lambda members: (len(members), sorted(members)))
    masks = {members: sum(1 << i for i in members) for members in options}

    # best[mask] = (coverage, pair_count, plan tuple of table masks) or None.
    best = [None] * (1 << n)
    best[0] = (0, 0, ())
    optimum = best[0]
    for mask in range(1 << n):
        current = best[mask]
        if current is None:
            continue
        if better(current, optimum):
            optimum = current
        for members in options:
            table_mask = masks[members]
            if mask & table_mask:
                continue
            candidate = (current[0] + len(members),
                         current[1] + (1 if len(members) == 2 else 0),
                         current[2] + (table_mask,))
            target = mask | table_mask
            if better(candidate, best[target]):
                best[target] = candidate
    return optimum[2], {masks[members]: tables[members] for members in options}


def plan_event(households):
    n = len(households)
    edge = adjacency(households)
    table_masks, cycles = best_partition(n, edge)
    labels = [row['household'] for row in households]
    tables = []
    seated = set()
    for number, table_mask in enumerate(sorted(table_masks, key=members_of), 1):
        cycle = cycles[table_mask]
        handoff = []
        for position, giver in enumerate(cycle):
            receiver = cycle[(position + 1) % len(cycle)]
            handoff.append({'from': labels[giver], 'to': labels[receiver],
                            'seedling': households[giver]['offers']})
        members = [labels[i] for i in cycle]
        tables.append({'table': number, 'households': members, 'handoff': handoff})
        seated.update(members)
    unseated = [label for label in labels if label not in seated]
    guaranteed = sum(1 for table in tables if len(table['households']) == 2)
    return {
        'seated': len(seated),
        'invited': sorted(seated),
        'tables': tables,
        'unseated': unseated,
        'guaranteed_handoffs': guaranteed,
    }


def arrange(data):
    event, households = parse_event(data)
    at = integer(data['at'], 'at')
    result = plan_event(households)
    return {'event': event, 'at': at, **result}
