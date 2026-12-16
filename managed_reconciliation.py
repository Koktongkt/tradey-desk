"""Read-only broker reconciliation; only local journal/lifecycle writes are allowed."""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import subprocess
from broker_process import bridge_command, broker_executable, run_bridge
import entry_state
import entry_fills
from pathlib import Path
from decimal import Decimal
from zoneinfo import ZoneInfo

from durable_jsonl import append_jsonl, read_jsonl
from sqlite_ledger import read_jsonl_readonly, LedgerRepairRequired, migrate_jsonl, database_path
from private_lineage import private_lineage, confirmed_fill_metadata


class ReconciliationBlocked(RuntimeError):
    """Verified state cannot safely support another entry."""


ET = ZoneInfo("America/New_York")


def market_window_open(now: dt.datetime | None = None) -> bool:
    """Weekday 09:35-16:15 America/New_York, inclusive of the 16:15 close pass."""
    local = (now or dt.datetime.now(dt.timezone.utc)).astimezone(ET)
    if local.weekday() >= 5:
        return False
    minutes = local.hour * 60 + local.minute
    return 9 * 60 + 35 <= minutes <= 16 * 60 + 15


def read_rows(path, *, readonly=False):
    try:
        return read_jsonl_readonly(path) if readonly else read_jsonl(path, strict=True)
    except LedgerRepairRequired as error:
        raise ReconciliationBlocked('managed_repair_required') from error
    except Exception as error:
        raise ReconciliationBlocked('managed_state_invalid') from error


def require(condition, code='managed_evidence_invalid'):
    if not condition:
        raise ReconciliationBlocked(code)


def number(value, zero=False):
    try:
        n = Decimal(str(value))
        require(n.is_finite() and (n >= 0 if zero else n > 0))
        return n
    except (ValueError, ArithmeticError) as error:
        raise ReconciliationBlocked('managed_evidence_invalid') from error


def timestamp(value):
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        require(parsed.tzinfo is not None)
        return parsed
    except ValueError as error:
        raise ReconciliationBlocked('managed_evidence_invalid') from error


ACTIVE = {'new', 'accepted', 'pending_new', 'held', 'pending_cancel'}
TERMINAL = {'canceled', 'expired', 'done_for_day', 'replaced', 'stopped', 'rejected', 'suspended', 'calculated'}


def validate_exit(order, plan, order_class):
    require(isinstance(order, dict))
    require(order.get('symbol') == plan['symbol'] and order.get('side') == 'sell'
            and order.get('position_intent') == 'sell_to_close'
            and order.get('order_class') == order_class
            and isinstance(order.get('client_order_id'), str) and bool(order['client_order_id']))
    require(number(order.get('qty')) == number(plan['quantity']))
    kind = order.get('type', order.get('order_type'))
    require(kind in {'limit', 'stop'})
    require(number(order.get('limit_price' if kind == 'limit' else 'stop_price')) == number(plan['target' if kind == 'limit' else 'stop']))
    status = order.get('status')
    require(status != 'partially_filled', 'managed_partial_exit_unsupported')
    require(status in ACTIVE | TERMINAL | {'filled'})
    filled = number(order.get('filled_qty'), zero=True)
    if status == 'filled':
        require(filled == number(plan['quantity']), 'managed_partial_exit_unsupported')
        number(order.get('filled_avg_price'))
        timestamp(order.get('filled_at'))
    else:
        require(filled == 0, 'managed_partial_exit_unsupported')


EXIT_STREAM = 'private/exit_decisions.jsonl'
EXIT_CORE = ('id', 'status', 'qty', 'filled_qty', 'filled_avg_price', 'filled_at', 'limit_price', 'stop_price',
             'replaces', 'replaced_by', 'type', 'order_type', 'symbol', 'side')


def exit_replacements(root, active_refs, *, readonly=False):
    """Ledgered mechanical-exit replacements for active parents, keyed by new client id."""
    path = Path(root) / EXIT_STREAM
    if not path.exists():
        return {}
    import exit_ledger
    rows = read_rows(path, readonly=readonly)
    try:
        exit_ledger.replacement_chain(rows)
    except ValueError as error:
        raise ReconciliationBlocked('exit_lineage_conflict') from error
    found = {}
    for row in rows:
        if row.get('status') != 'submitted' or row.get('position_id') not in active_refs:
            continue
        new = row.get('replacement_client_order_id')
        require(isinstance(new, str) and bool(new) and new not in found, 'exit_lineage_conflict')
        found[new] = row
    return found


def validate_replacement(order, plan, row, order_class):
    """A repriced take-profit: same leg identity except the ledgered limit price."""
    require(isinstance(order, dict) and order.get('client_order_id') == row['replacement_client_order_id'])
    require(order.get('symbol') == plan['symbol'] and order.get('side') == 'sell'
            and order.get('position_intent') == 'sell_to_close' and order.get('order_class') == order_class)
    require(number(order.get('qty')) == number(plan['quantity']))
    require(order.get('type', order.get('order_type')) == 'limit')
    require(number(order.get('limit_price')) == number(row['limit_price']))
    require(order.get('replaces') == row.get('replaced_order_id') and bool(order.get('replaces')))
    status = order.get('status')
    require(status != 'partially_filled', 'managed_partial_exit_unsupported')
    require(status in ACTIVE | TERMINAL | {'filled'})
    filled = number(order.get('filled_qty'), zero=True)
    if status == 'filled':
        require(filled == number(plan['quantity']), 'managed_partial_exit_unsupported')
        number(order.get('filled_avg_price'))
        timestamp(order.get('filled_at'))
    else:
        require(filled == 0, 'managed_partial_exit_unsupported')


def validate_leg(order, plan, order_class, replacements=None):
    row = (replacements or {}).get(order.get('client_order_id')) if isinstance(order, dict) else None
    if row is not None:
        validate_replacement(order, plan, row, order_class)
    else:
        validate_exit(order, plan, order_class)


def same_order(a, b):
    return all(a.get(k) == b.get(k) for k in EXIT_CORE)


def exit_legs(intent, orders, registry, replacements=None):
    replacements = replacements or {}
    ref, plan = intent['client_order_id'], intent['plan']
    parent = orders[ref]
    require(parent.get('client_order_id') == ref and parent.get('symbol') == plan['symbol']
            and parent.get('side') == 'buy' and parent.get('position_intent') == 'buy_to_open'
            and parent.get('order_class') == 'bracket' and parent.get('status') == 'filled')
    require(number(parent.get('qty')) == number(plan['quantity']) == number(parent.get('filled_qty')))
    number(parent.get('filled_avg_price'))
    entered = timestamp(parent.get('filled_at'))
    legs = parent.get('legs')
    require(isinstance(legs, list) and len(legs) == 2)
    legs = list(legs)
    for leg in legs:
        validate_leg(leg, plan, 'bracket', replacements)
    for protection in registry:
        if protection['parent_client_order_id'] != ref:
            continue
        require(protection['symbol'] == plan['symbol'])
        for field in ('quantity', 'stop', 'target'):
            require(number(protection.get(field)) == number(plan[field]))
        timestamp(protection.get('registered_at'))
        replacement = orders[protection['protection_client_order_id']]
        require(replacement.get('client_order_id') == protection['protection_client_order_id'])
        require(replacement.get('time_in_force') == 'gtc')
        children = replacement.get('legs')
        require(isinstance(children, list) and len(children) == 1)
        require(replacement.get('type', replacement.get('order_type')) == 'limit')
        require(children[0].get('type', children[0].get('order_type')) == 'stop')
        for leg in [replacement] + children:
            validate_exit(leg, plan, 'oco')
            require(leg.get('time_in_force') == 'gtc')
        legs += [replacement] + children
    by_id = {leg.get('id'): leg for leg in legs if leg.get('id')}
    parent_refs = {leg.get('client_order_id') for leg in legs}
    chain = set()
    for new_ref, row in replacements.items():
        if row['position_id'] != ref:
            continue
        order = orders[new_ref]
        validate_replacement(order, plan, row, 'bracket')
        chain.update({new_ref, row['replaced_client_order_id']})
        present = [leg for leg in legs if leg['client_order_id'] == new_ref]
        if present:
            require(all(same_order(leg, order) for leg in present), 'managed_order_ownership_ambiguous')
        else:
            legs.append(order)
            by_id[order.get('id')] = order
    # The parent may list any member of the ledgered chain (original, an
    # intermediate or the newest replacement), but must list one of them.
    require(not chain or bool(parent_refs & chain), 'exit_lineage_conflict')
    for new_ref, row in replacements.items():
        if row['position_id'] == ref:
            old = by_id.get(row['replaced_order_id'])
            require(old is None or old.get('client_order_id') == row['replaced_client_order_id'],
                    'exit_lineage_conflict')
    for leg in legs:
        if leg.get('replaced_by'):
            # A replaced leg is terminal and must have its ledgered successor.
            require(leg.get('status') == 'replaced' and leg['replaced_by'] in by_id, 'exit_lineage_conflict')
    ids = [leg['client_order_id'] for leg in legs]
    require(len(set(ids)) == len(ids))
    for leg in legs:
        if leg['status'] == 'filled':
            require(timestamp(leg['filled_at']) >= entered)
    require(sum(leg['status'] == 'filled' for leg in legs) <= 1, 'managed_exit_ambiguous')
    return legs


def journal_quantities(journal):
    quantities = {}
    for row in journal:
        if row.get('status') != 'filled':
            continue
        require(row.get('action') in {'BUY', 'SELL'}, 'managed_journal_invalid')
        symbol = row.get('symbol')
        require(isinstance(symbol, str) and bool(symbol), 'managed_journal_invalid')
        q = number(row.get('quantity'))
        quantities[symbol] = quantities.get(symbol, Decimal(0)) + (q if row['action'] == 'BUY' else -q)
        require(quantities[symbol] >= 0, 'managed_journal_negative')
    return quantities


def check_quantities(positions, journal, baseline=()):
    require(isinstance(positions, list), 'managed_positions_unverified')
    expected = journal_quantities(journal)
    require(not (set(expected) & set(baseline)), 'managed_baseline_overlap')
    actual = {}
    for position in positions:
        require(isinstance(position, dict), 'managed_positions_unverified')
        symbol = position.get('symbol')
        require(isinstance(symbol, str) and bool(symbol) and symbol not in actual, 'managed_positions_unverified')
        require(position.get('side', 'long') == 'long', 'managed_position_reconciliation_failed')
        actual[symbol] = number(position.get('qty'))
    require(all(actual.get(s, Decimal(0)) == q for s, q in expected.items()), 'managed_position_reconciliation_failed')
    require(not (set(actual) - set(expected) - set(baseline)), 'managed_position_untracked')
    return expected


def flatten_open(orders):
    require(isinstance(orders, list) and len(orders) < 500, 'managed_open_orders_unverified')
    found = {}
    def visit(order):
        require(isinstance(order, dict), 'managed_open_orders_unverified')
        ref = order.get('client_order_id')
        require(isinstance(ref, str) and bool(ref), 'managed_open_orders_unverified')
        if ref in found:
            require(found[ref] == order, 'managed_open_orders_ambiguous')
        found[ref] = order
        children = order.get('legs', [])
        require(children is None or isinstance(children, list), 'managed_open_orders_unverified')
        for child in children or []:
            visit(child)
    for order in orders:
        visit(order)
    return found


def exact_order_lineage(orders, shared=frozenset()):
    """Every observed lookup ID belongs to exactly one parent, including closed exits.

    ``shared`` names ledgered exit replacements, read back directly and possibly
    also nested under their parent; those may appear twice only as the same order.
    """
    known = {}
    def visit(order):
        require(isinstance(order, dict), 'managed_evidence_invalid')
        ref = order.get('client_order_id')
        if ref in shared and ref in known:
            require(same_order(known[ref], order), 'managed_order_ownership_ambiguous')
            return
        require(isinstance(ref, str) and bool(ref) and ref not in known,
                'managed_order_ownership_ambiguous')
        known[ref] = order
        children = order.get('legs')
        require(children is None or isinstance(children, list), 'managed_evidence_invalid')
        for child in children or []:
            visit(child)
    for order in orders.values():
        visit(order)
    return known


def check_exact_open_lineage(snapshot, known):
    """No status-filter escape: all returned open IDs must have exact known evidence."""
    fields = ('symbol', 'side', 'position_intent', 'order_class', 'time_in_force',
              'status', 'filled_at')
    numeric = ('qty', 'filled_qty', 'limit_price', 'stop_price', 'filled_avg_price')
    for ref, observed in flatten_open(snapshot.get('open_orders')).items():
        require(ref in known, 'managed_open_order_unlinked')
        expected = known[ref]
        require(observed.get('status') in ACTIVE | TERMINAL | {'filled', 'partially_filled'},
                'managed_open_orders_unverified')
        require(all(observed.get(field) == expected.get(field) for field in fields)
                and observed.get('type', observed.get('order_type')) ==
                expected.get('type', expected.get('order_type')), 'managed_open_order_inconsistent')
        for field in numeric:
            a, b = observed.get(field), expected.get(field)
            require((a is None) == (b is None), 'managed_open_order_inconsistent')
            if a is not None:
                require(number(a, zero=True) == number(b, zero=True), 'managed_open_order_inconsistent')


PENDING_ENTRY = ACTIVE | {'submission_started', 'submission_unknown', 'placed', 'partially_filled'}


def pending_bracket(intent, parent):
    """Validate an exact saved pending entry; never infer linkage from a symbol."""
    ref, plan = intent['client_order_id'], intent['plan']
    require(plan.get('action') == 'BUY' and plan.get('order_type') == 'limit',
            'managed_pending_entry_invalid')
    require(isinstance(parent, dict) and parent.get('client_order_id') == ref
            and parent.get('symbol') == plan['symbol'] and parent.get('side') == 'buy'
            and parent.get('position_intent') == 'buy_to_open'
            and parent.get('order_class') == 'bracket'
            and parent.get('type', parent.get('order_type')) == 'limit'
            and parent.get('time_in_force') == 'gtc'
            and parent.get('extended_hours') in (None, False)
            and parent.get('notional') is None, 'managed_pending_entry_invalid')
    require(parent.get('status') in ACTIVE
            and number(parent.get('filled_qty'), zero=True) == 0,
            'managed_pending_entry_not_unfilled')
    require(number(parent.get('qty')) == number(plan['quantity'])
            and number(parent.get('limit_price')) == number(plan['limit_price']),
            'managed_pending_entry_invalid')
    require(number(plan['stop']) < number(plan['limit_price']) < number(plan['target']),
            'managed_pending_entry_invalid')
    children = parent.get('legs')
    require(isinstance(children, list) and len(children) == 2, 'managed_pending_entry_invalid')
    for order in [parent] + children:
        kind = order.get('type', order.get('order_type'))
        require(order.get('order_type', kind) == kind
                and (order.get('extended_hours') is None or order.get('extended_hours') is False)
                and order.get('stop_price' if kind == 'limit' else 'limit_price') is None
                and order.get('notional') is None
                and order.get('filled_at') is None and order.get('filled_avg_price') is None,
                'managed_pending_entry_invalid')
    refs = {ref}
    kinds = []
    for child in children:
        validate_exit(child, plan, 'bracket')
        kind = child.get('type', child.get('order_type'))
        require(child.get('status') == 'held' and child.get('time_in_force') == 'gtc'
                and child.get('legs') in (None, []) and child['client_order_id'] not in refs,
                'managed_pending_entry_invalid')
        refs.add(child['client_order_id'])
        kinds.append(kind)
    require(sorted(kinds) == ['limit', 'stop'], 'managed_pending_entry_invalid')
    return refs


def check_pending_entries(snapshot, pending, orders):
    """Bind the exact lookup's parent/children to the open-order representation."""
    opened = flatten_open(snapshot.get('open_orders'))
    allowed = set()
    for intent in pending:
        ref = intent['client_order_id']
        expected = pending_bracket(intent, orders[ref])
        require(ref in opened, 'managed_pending_entry_missing')
        observed = pending_bracket(intent, opened[ref])
        require(expected == observed and not (allowed & expected), 'managed_pending_entry_inconsistent')
        exact = {o['client_order_id']: o for o in [orders[ref]] + orders[ref]['legs']}
        for order_ref in expected:
            require(order_ref in opened, 'managed_pending_entry_missing')
            require(opened[order_ref].get('status') == exact[order_ref].get('status')
                    and opened[order_ref].get('type', opened[order_ref].get('order_type')) ==
                    exact[order_ref].get('type', exact[order_ref].get('order_type')),
                    'managed_pending_entry_inconsistent')
        allowed.update(expected)
    return allowed


def check_protection(snapshot, active, legs_by_parent, closing, pending_refs=(), replacements=None):
    opened = flatten_open(snapshot.get('open_orders'))
    allowed = set(pending_refs)
    for intent in active:
        ref = intent['client_order_id']
        if ref in closing:
            continue
        current = []
        represented = False
        for leg in legs_by_parent[ref]:
            if leg['status'] not in ACTIVE:
                continue
            leg_ref = leg['client_order_id']
            require(leg.get('time_in_force') == 'gtc', 'managed_protection_not_persistent')
            observed = opened.get(leg_ref)
            if observed is not None:
                require(observed.get('type', observed.get('order_type')) ==
                        leg.get('type', leg.get('order_type')), 'managed_protection_inconsistent')
                validate_leg(observed, intent['plan'], leg['order_class'], replacements)
                require(observed.get('status') in ACTIVE, 'managed_protection_missing')
                require(observed.get('time_in_force') == 'gtc', 'managed_protection_not_persistent')
                represented = True
            current.append(leg.get('type', leg.get('order_type')))
            allowed.add(leg_ref)
        require(represented, 'managed_protection_missing')
        require(sorted(current) == ['limit', 'stop'], 'managed_protection_missing_or_oversized')
    # No symbol-only exemption: every active exit must be a known linked leg.
    require(all(ref in allowed for ref, order in opened.items()
                if order.get('status') in ACTIVE | {'partially_filled'}), 'managed_open_order_unlinked')


def legacy_never_submitted_failure(row, prior, ledger, intents, journal, registry):
    """Recognize only the old exception-handler shape, never a broker terminal.

    Evidence anywhere in history wins over a failed row; accepting it must not
    discard an intent, fill, protective link, or possible submission obligation.
    """
    ref = row.get('client_order_id')
    fields = {'client_order_id', 'symbol', 'action', 'quantity', 'order_type',
              'limit_price', 'evidence_id'}
    allowed = fields | {'timestamp', 'status', 'reason', 'candidate_id',
                        'dossier_hash', 'proposal_hash', 'parent_client_order_id'}
    require(prior is not None and prior.get('status') == 'proposed'
            and fields <= row.keys() and row.keys() <= allowed
            and row.get('reason') == 'broker_mcp_failure', 'managed_state_invalid')
    identity = lambda item: {k: v for k, v in item.items() if k not in {'timestamp', 'status', 'reason'}}
    require(identity(row) == identity(prior), 'managed_state_invalid')
    require(isinstance(row['symbol'], str) and row['symbol'].isalpha()
            and row['symbol'].isupper() and row['action'] in {'BUY', 'SELL'}
            and row['order_type'] == 'limit'
            and isinstance(row['evidence_id'], str) and bool(row['evidence_id'])
            and row.get('parent_client_order_id', ref) == ref, 'managed_state_invalid')
    number(row['quantity'])
    number(row['limit_price'])
    timestamp(row.get('timestamp'))
    require(all(r.get('status') in {'proposed', 'failed', 'rejected'}
                for r in ledger if r.get('client_order_id') == ref)
            and not any(i.get('client_order_id') == ref for i in intents)
            and not any(ref in (r.get('client_order_id'), r.get('parent_client_order_id'),
                                r.get('exit_client_order_id')) for r in journal)
            and not any(ref in (r.get('parent_client_order_id'),
                                r.get('protection_client_order_id')) for r in registry),
            'managed_state_invalid')
    return {**row, 'status': 'rejected'}  # In-memory compatibility only.


def reconcile_detailed(root: Path, broker, *, verify_only=False):
    # Read-only reconciliation serializes behind a peer rather than failing a cycle.
    with entry_state.lock(root, attempts=40):
        return _reconcile_detailed_locked(root, broker, verify_only=verify_only)


def _reconcile_detailed_locked(root: Path, broker, *, verify_only=False):
    """Shared reconciler core: read-only broker, local journal/lifecycle repair.

    Returns (newly_journaled_rows, verified_summary). Raises
    ReconciliationBlocked whenever state could not be verified.
    """
    root = Path(root)
    lock = root / '.managed_exit_reconciliation.lock'
    root.mkdir(parents=True, exist_ok=True)
    with lock.open('a+') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        # Only the operational stage is authorized to import compatibility rows.
        if not verify_only and database_path(root / 'order_ledger.jsonl').exists():
            try:
                migrate_jsonl(root)
            except Exception as error:
                raise ReconciliationBlocked('managed_state_invalid') from error
        ledger = read_rows(root / 'order_ledger.jsonl', readonly=verify_only)
        journal = read_rows(root / 'trade_journal.jsonl', readonly=verify_only)
        intents = read_rows(root / 'private/order_intents.jsonl', readonly=verify_only)
        registry = read_rows(root / 'private/protection_orders.jsonl', readonly=verify_only)
        latest = {}
        for row in ledger:
            status, ref = row.get('status'), row.get('client_order_id')
            if status == 'failed':
                require(isinstance(ref, str) and bool(ref) and len(ref) <= 128
                        and not any(ch.isspace() for ch in ref), 'managed_state_invalid')
                row = legacy_never_submitted_failure(row, latest.get(ref), ledger, intents, journal, registry)
                status = row['status']
            require(status in PENDING_ENTRY | TERMINAL | {'filled', 'closed', 'proposed'},
                    'managed_state_invalid')
            if 'filled_qty' in row and status not in {'filled', 'closed', 'partially_filled'}:
                require(number(row['filled_qty'], zero=True) == 0, 'managed_pending_entry_not_unfilled')
            if ref is None and status == 'rejected':
                continue  # Never-submitted reviewer/validation rejection, not an order obligation.
            require(isinstance(ref, str) and bool(ref) and len(ref) <= 128
                    and not any(ch.isspace() for ch in ref), 'managed_state_invalid')
            latest[ref] = row
        intent_refs = [i.get('client_order_id') for i in intents]
        require(all(isinstance(ref, str) and ref for ref in intent_refs)
                and len(intent_refs) == len(set(intent_refs)), 'managed_evidence_invalid')
        require(all(ref in latest for ref in intent_refs), 'managed_state_invalid')
        for ref, row in latest.items():
            status = row.get('status')
            require(status in PENDING_ENTRY | TERMINAL | {'filled', 'closed', 'proposed'},
                    'managed_state_invalid')
            if status in PENDING_ENTRY | {'filled'}:
                require(ref in intent_refs, 'managed_pending_entry_missing')
            if status not in {'filled', 'closed', 'partially_filled'} and 'filled_qty' in row:
                require(number(row['filled_qty'], zero=True) == 0, 'managed_pending_entry_not_unfilled')
        for row in latest.values():
            if row.get('status') == 'closed':
                require(any(r.get('parent_client_order_id') == row['client_order_id'] and r.get('action') == 'SELL' for r in journal), 'managed_closed_without_fill')
        active = [i for i in intents if latest.get(i['client_order_id'], {}).get('status') == 'filled']
        pending = [i for i in intents if latest[i['client_order_id']].get('status') in PENDING_ENTRY | {'proposed'}]
        # A saved partial observation (e.g. a placement readback taken mid-fill)
        # may only advance to an exact broker full fill; partial accounting stays
        # unsupported and a zero/partial/terminal readback can never override it.
        partial_refs = set()
        for intent in pending:
            prior = latest[intent['client_order_id']]
            if prior.get('status') == 'partially_filled':
                partial_refs.add(intent['client_order_id'])
            elif 'filled_qty' in prior:
                require(number(prior['filled_qty'], zero=True) == 0, 'managed_pending_entry_not_unfilled')
        refs = [i['client_order_id'] for i in active]
        refs += [r['protection_client_order_id'] for r in registry if r['parent_client_order_id'] in refs]
        replacements = exit_replacements(root, {i['client_order_id'] for i in active}, readonly=verify_only)
        refs += list(replacements)
        refs += [i['client_order_id'] for i in pending]
        require(len(refs) == len(set(refs)), 'managed_evidence_invalid')
        def read_snapshot():
            snapshot = broker('reconciliation_snapshot', {'client_order_ids': refs})
            require(isinstance(snapshot, dict))
            require(isinstance(snapshot.get('orders'), list) and len(snapshot['orders']) == len(refs))
            require(all(isinstance(o, dict) for o in snapshot['orders']))
            orders = {o.get('client_order_id'): o for o in snapshot['orders']}
            require(set(orders) == set(refs) and len(orders) == len(refs))
            return snapshot, orders, exact_order_lineage(orders, frozenset(replacements))

        snapshot, orders, known_orders = read_snapshot()
        for intent in pending:
            if intent['client_order_id'] in partial_refs:
                parent = orders[intent['client_order_id']]
                require(parent.get('status') == 'filled'
                        and number(parent.get('filled_qty')) == number(parent.get('qty'))
                        == number(intent['plan']['quantity']),
                        'managed_pending_entry_not_unfilled')
        # The broker snapshot spans separate reads. Retry at most once, only
        # behind an exact saved pending entry, never to adopt a symbol holding.
        refresh = any(orders[i['client_order_id']].get('status') == 'filled' for i in pending)
        if pending and not refresh:
            for intent in pending:
                pending_bracket(intent, orders[intent['client_order_id']])
            expected = journal_quantities(journal)
            positions = snapshot.get('positions')
            if isinstance(positions, list):
                symbols = {i['plan']['symbol'] for i in pending}
                refresh = any(isinstance(p, dict) and p.get('symbol') in symbols
                              and number(p.get('qty')) != expected.get(p['symbol'], Decimal(0))
                              for p in positions)
            try:
                check_pending_entries(snapshot, pending, orders)
                check_exact_open_lineage(snapshot, known_orders)
            except ReconciliationBlocked:
                refresh = True
        if refresh:
            observed_fills = {i['client_order_id']: orders[i['client_order_id']]
                              for i in pending if orders[i['client_order_id']].get('status') == 'filled'}
            snapshot, orders, known_orders = read_snapshot()
            for ref, observed in observed_fills.items():
                require(all(orders[ref].get(field) == observed.get(field)
                            for field in ('status', 'symbol', 'side', 'filled_at'))
                        and all(number(orders[ref].get(field)) == number(observed.get(field))
                                for field in ('qty', 'filled_qty', 'filled_avg_price')),
                        'managed_pending_entry_inconsistent')
        try:
            entry_fills.validate_batch_execution_ownership(orders[i['client_order_id']] for i in pending)
        except entry_fills.EntryFillConflict as error:
            raise ReconciliationBlocked('managed_pending_entry_identity_conflict') from error
        # Account only exact saved full entry fills, under the shared entry lock.
        # Validate the entire batch before the first local append.
        entry_updates = []
        for intent in pending:
            ref, plan = intent['client_order_id'], intent['plan']
            parent = orders[ref]
            if parent.get('status') != 'filled':
                continue
            require(entry_fills.broker_order_notification_line(ref, plan, parent, 'paper') is not None,
                    'managed_pending_entry_invalid')
            require(parent.get('position_intent') == 'buy_to_open'
                    and parent.get('time_in_force') == 'gtc'
                    and parent.get('symbol') == plan['symbol'] and plan.get('action') == 'BUY'
                    and parent.get('order_type', 'limit') == 'limit'
                    and (parent.get('extended_hours') is None or parent.get('extended_hours') is False)
                    and parent.get('notional') is None and parent.get('stop_price') is None
                    and number(parent.get('limit_price')) == number(plan['limit_price'])
                    and number(plan['stop']) < number(plan['limit_price']) < number(plan['target']),
                    'managed_pending_entry_invalid')
            timestamp(parent.get('filled_at'))
            require(number(parent.get('filled_avg_price')) <= number(plan['limit_price']),
                    'managed_pending_entry_invalid')
            exit_legs(intent, orders, registry)
            require(all(field in plan for field in ('horizon', 'confidence', 'thesis')),
                    'managed_pending_entry_invalid')
            try:
                entry_fills.validate_entry_replay(journal, plan, parent, private_lineage(intent))
            except entry_fills.EntryFillConflict as error:
                raise ReconciliationBlocked('managed_pending_entry_identity_conflict') from error
            entry_updates.append((intent, parent))
        if verify_only:
            require(not entry_updates, 'managed_repair_required')
        for intent, parent in entry_updates:
            # Journal first: a torn lifecycle append remains pending and replays
            # against persisted full-entry identity, including autotrader overlap.
            entry_fills._journal_confirmed_fill_locked(
                root / 'trade_journal.jsonl', intent['plan'], parent, private_lineage(intent))
            append_jsonl(root / 'order_ledger.jsonl', dict(
                timestamp=dt.datetime.now(dt.timezone.utc).isoformat(),
                client_order_id=intent['client_order_id'], status='filled',
                symbol=intent['plan']['symbol'], action='BUY', **private_lineage(intent)))
        if entry_updates:
            ledger = read_rows(root / 'order_ledger.jsonl')
            journal = read_rows(root / 'trade_journal.jsonl')
            latest = {row['client_order_id']: row for row in ledger if row.get('client_order_id')}
            active = [i for i in intents if latest[i['client_order_id']].get('status') == 'filled']
            pending = [i for i in pending if latest[i['client_order_id']].get('status') != 'filled']
        updates = []
        legs_by_parent = {}
        for intent in active:
            ref = intent['client_order_id']
            plan = intent['plan']
            legs = exit_legs(intent, orders, registry, replacements)
            legs_by_parent[ref] = legs
            fills = [leg for leg in legs if leg['status'] == 'filled']
            if not fills:
                continue
            fill = fills[0]
            key = hashlib.sha256(f"{ref}|{fill['client_order_id']}|{fill['filled_at']}".encode()).hexdigest()
            updates.append(dict(timestamp=fill['filled_at'], symbol=plan['symbol'], action='SELL', entry=float(fill['filled_avg_price']), quantity=float(fill['filled_qty']), dollar_basis=float(Decimal(fill['filled_avg_price']) * Decimal(fill['filled_qty'])), stop=plan['stop'], target=plan['target'], status='filled', parent_client_order_id=ref, exit_client_order_id=fill['client_order_id'], closure_key=key, exit_reason=replacements[fill['client_order_id']]['trigger'] if fill['client_order_id'] in replacements else 'protective_stop' if fill['type'] == 'stop' else 'take_profit', **confirmed_fill_metadata(fill, {k: v for k, v in private_lineage(intent).items() if k != 'parent_client_order_id'})))
        known = {r.get('closure_key') for r in journal}
        if verify_only:
            require(not updates, 'managed_repair_required')
        if updates:
            snapshot = broker('reconciliation_snapshot', {'client_order_ids': []})
        try:
            baseline = json.loads((root / 'private/broker_baseline.json').read_text())['preexisting_symbols']
            require(isinstance(baseline, list) and all(isinstance(s, str) and s for s in baseline), 'broker_baseline_invalid')
        except (OSError, ValueError, KeyError) as error:
            raise ReconciliationBlocked('broker_baseline_invalid') from error
        proposed_journal = journal + [row for row in updates if row['closure_key'] not in known]
        check_quantities(snapshot.get('positions'), proposed_journal, baseline)
        check_exact_open_lineage(snapshot, known_orders)
        pending_refs = check_pending_entries(snapshot, pending, orders)
        check_protection(snapshot, active, legs_by_parent,
                         {r['parent_client_order_id'] for r in updates}, pending_refs, replacements)
        written = []
        for row in updates:
            if row['closure_key'] not in known:
                append_jsonl(root / 'trade_journal.jsonl', row)
                written.append(row)
            append_jsonl(root / 'order_ledger.jsonl', dict(timestamp=row['timestamp'], client_order_id=row['parent_client_order_id'], status='closed', symbol=row['symbol'], action='SELL', quantity=row['quantity'], closure_key=row['closure_key'], exit_client_order_id=row['exit_client_order_id'], **private_lineage(row)))
        positions = {}
        for position in (snapshot.get('positions') or []):
            if isinstance(position, dict):
                positions[str(position.get('symbol'))] = str(position.get('qty'))
        summary = {
            'status': 'healthy',
            'verified': True,
            'captured_at': snapshot.get('captured_at'),
            'positions': positions,
            'open_orders': len(snapshot.get('open_orders') or []),
            'repaired': [row['exit_client_order_id'] for row in written],
            'pending': [{'client_order_id': i['client_order_id'],
                         'symbol': i['plan']['symbol'],
                         'remaining_notional': str(number(i['plan']['quantity']) * number(i['plan']['limit_price'])),
                         'planned_risk': str(number(i['plan']['quantity']) * (number(i['plan']['limit_price']) - number(i['plan']['stop'])))}
                        for i in pending],
            'verified_open_refs': sorted(flatten_open(snapshot.get('open_orders'))),
        }
        return written, summary


def reconcile(root: Path, broker) -> list[dict]:
    return reconcile_detailed(root, broker)[0]


def register_protection(registry_path: Path, row: dict, broker) -> None:
    """Validate against a fresh broker readback, then durably register once.

    Every protective repair must flow through here: an unregistered replacement
    order cannot be reconciled later (no symbol-only recovery), so registration
    is mandatory audit. Idempotent for identical rows; conflicts fail closed.
    """
    require(isinstance(row, dict))
    for field in ('parent_client_order_id', 'protection_client_order_id', 'symbol', 'quantity', 'stop', 'target', 'registered_at'):
        require(field in row, 'registry_row_invalid')
    require(isinstance(row['parent_client_order_id'], str) and row['parent_client_order_id']
            and isinstance(row['protection_client_order_id'], str) and row['protection_client_order_id'])
    require(str(row['symbol']).isalpha())
    number(row['quantity'])
    number(row['stop'])
    number(row['target'])
    timestamp(row['registered_at'])
    try:
        snapshot = broker('reconciliation_snapshot', {'client_order_ids': [row['protection_client_order_id']]})
    except Exception as error:
        raise ReconciliationBlocked('registry_verification_unavailable') from error
    orders = snapshot.get('orders') if isinstance(snapshot, dict) else None
    require(isinstance(orders, list) and len(orders) == 1 and isinstance(orders[0], dict), 'registry_verification_invalid')
    order = orders[0]
    require(order.get('client_order_id') == row['protection_client_order_id'], 'registry_verification_invalid')
    require(order.get('symbol') == str(row['symbol']).upper()
            and order.get('side') == 'sell' and order.get('position_intent') == 'sell_to_close'
            and order.get('order_class') == 'oco' and order.get('time_in_force') == 'gtc', 'registry_verification_invalid')
    require(number(order.get('qty')) == number(row['quantity']), 'registry_verification_invalid')
    existing = read_rows(registry_path)
    for prior in existing:
        if prior.get('protection_client_order_id') == row['protection_client_order_id']:
            require(prior == row, 'registry_conflict')
            return
    require(not any(p.get('parent_client_order_id') == row['parent_client_order_id'] for p in existing), 'registry_conflict')
    append_jsonl(registry_path, row)


def default_bridge(operation: str, payload: dict | None = None) -> dict:
    """Read-only subprocess bridge to broker_mcp_bridge.py; retries reads only."""
    cmd = bridge_command(Path(__file__).resolve().parent, operation,
                         executable=broker_executable())
    attempts = 2 if operation == 'reconciliation_snapshot' else 1
    result = None
    for attempt in range(1, attempts + 1):
        try:
            result = run_bridge(cmd, input=json.dumps(payload or {}), timeout=180,
                                check=False, run=subprocess.run)
        except subprocess.TimeoutExpired:
            result = subprocess.CompletedProcess(cmd, 124, '', 'timeout')
        except OSError:
            result = subprocess.CompletedProcess(cmd, 127, '', 'launch_failure')
        if result.returncode != 0:
            continue
        try:
            decoded = json.loads(result.stdout)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, dict) and decoded.get('error') in (None, '', False, {}):
            return decoded
    raise RuntimeError('broker_mcp_failure')


def cli(argv: list[str] | None = None, broker=None) -> int:
    """Reconciliation-only maintenance entry point. Never places orders."""
    import argparse
    parser = argparse.ArgumentParser(
        description='Read-only managed-position reconciliation with local journal/lifecycle repair. '
                    'Scheduled runs gate to weekdays 09:35-16:15 America/New_York; the single 16:15 '
                    'close pass is included, so the :05/:15/:25/:35/:45/:55 offsets at 16:05 is '
                    'intentionally excluded (no post-close pass).')
    parser.add_argument('--root', default=os.environ.get('TRADEY_ROOT', str(Path(__file__).resolve().parent)))
    parser.add_argument('--heartbeat', action='store_true', help='print a verified summary even when healthy')
    parser.add_argument('--scheduled', action='store_true', help='gate to the maintenance market window')
    args = parser.parse_args(argv)
    if args.scheduled and not market_window_open():
        return 0
    bridge = broker or default_bridge
    try:
        updates, summary = reconcile_detailed(Path(args.root), bridge)
    except ReconciliationBlocked as error:
        print(f"BLOCKER {error}")
        return 2
    except Exception:
        print("SYSTEM_FAILURE managed_reconciliation")
        return 4
    for row in updates:
        print(f"RECONCILIATION repaired {row['symbol']} {row['exit_client_order_id']}")
    if args.heartbeat:
        print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(cli())
