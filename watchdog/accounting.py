"""Pure FIFO accounting over exact activity events, never cumulative observations.

Evidence dictionaries are private trusted-adapter inputs, not model assertions.
Completeness flags describe a requested sweep, not lifetime accounting coverage.
"""
import json
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from datetime import date
from .types import BrokerSnapshot, LineageResult, aware_timestamp, money

ZERO = Decimal(0)
CAPITAL = Decimal(10000)
BROKER_BASELINE = 'private/broker_baseline.json'


def inception_baseline(broker_baseline) -> dict | None:
    """Inception strategy baseline from the desk's start inventory, or None.

    Only a paper account captured with zero preexisting symbols proves the
    $10,000 sleeve started flat with no opening positions. Anything else is
    left unset so accounting keeps reporting baseline_invalid, never guessed.
    """
    try:
        if (not isinstance(broker_baseline, dict) or broker_baseline.get('broker_mode') != 'paper'
                or broker_baseline.get('preexisting_symbols') != []):
            return None
        captured = broker_baseline['captured_at']
        at = aware_timestamp(captured).isoformat()
        version = 'inception-' + captured
    except (KeyError, ValueError, TypeError):
        return None
    return dict(version=version, mode='inception', at=at, inception_at=at, initial_capital=str(CAPITAL),
                opening_positions=[], adjustments=[], provenance=BROKER_BASELINE + ':captured_at')


SLEEVE = '__sleeve__'
CENT = Decimal('0.01')
RECONCILED = 'whole_account_cash_and_position_reconciliation'
FUNDING_TYPES = frozenset({'CSD', 'CSW', 'JNLC'})
FEE_TYPES = frozenset({'FEE', 'CFEE', 'DIVFEE'})
DISTRIBUTION_TYPES = frozenset({'DIV', 'DIVCGL', 'DIVCGS', 'DIVROC', 'DIVTXEX'})


def _account_replay(broker: BrokerSnapshot, start, end) -> dict | None:
    """Exact whole-account replay, or None.

    Two independent broker endpoints must agree exactly: account cash equals
    every funding/fill/fee/distribution activity, and replayed per-symbol fills
    equal broker positions. Corporate actions, unknown activity types or any
    unproven field fail closed. Funding is split at the inception instant by
    broker creation time (activity dates are settlement dates, not instants).
    """
    try:
        if (not broker.complete or any(broker.coverage.get(k) != 'complete' for k in ('activities', 'account', 'positions'))
                or not _interval(broker, start, end) or not _proven(broker.account, ('cash',))):
            return None
        cash, pre_funding, pre_ids, later_funding, replayed = ZERO, ZERO, [], [], {}
        for activity in broker.activities:
            kind = activity.get('activity_type')
            if kind == 'FILL':
                if not _proven(activity, ('symbol', 'side', 'qty', 'price')) or activity['side'] not in {'buy', 'sell'}:
                    return None
                quantity = money(activity['qty']) * (1 if activity['side'] == 'buy' else -1)
                cash -= quantity * money(activity['price'])
                replayed[activity['symbol']] = replayed.get(activity['symbol'], ZERO) + quantity
            elif kind in FUNDING_TYPES:
                if not _proven(activity, ('net_amount',)):
                    return None
                amount = money(activity['net_amount'])
                cash += amount
                if aware_timestamp(activity['created_at']) <= start:
                    pre_funding += amount
                    pre_ids.append(activity['id'])
                else:
                    later_funding.append(activity['id'])
            elif kind in FEE_TYPES or kind in DISTRIBUTION_TYPES:
                if not _proven(activity, ('net_amount',)):
                    return None
                cash += money(activity['net_amount'])
            else:
                return None
        held = {}
        for position in broker.positions:
            if position['symbol'] in held:
                return None
            held[position['symbol']] = money(position['qty'])
        if (cash != money(broker.account['cash'])
                or {s: q for s, q in replayed.items() if q} != {s: q for s, q in held.items() if q}):
            return None
        return dict(pre_funding=pre_funding, pre_ids=pre_ids, later_funding=later_funding)
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def _whole_account_reconciled(broker: BrokerSnapshot, start, end) -> bool:
    """The inception sleeve is the entire account: exactly CAPITAL of funding,
    all of it created before inception, and an exact cash/position replay."""
    replay = _account_replay(broker, start, end)
    return bool(replay) and replay['pre_funding'] == CAPITAL and not replay['later_funding']


def _before(activity, start) -> bool:
    for field in ('transaction_time', 'created_at'):
        if isinstance(activity.get(field), str):
            return aware_timestamp(activity[field]) <= start
    raise ValueError('activity_time_unknown')


def inception_account_baseline(strategy_baseline, broker: BrokerSnapshot) -> dict | None:
    """Full-account opening equity at the strategy inception instant, or None.

    Opening equity is the funding created before inception, and only when the
    broker sweep strictly encloses inception and nothing but funding happened
    before it (no fills, fees or distributions). Those funding ids are listed
    so the flow inventory never counts them twice.
    """
    try:
        if not isinstance(strategy_baseline, dict) or strategy_baseline.get('mode') != 'inception':
            return None
        start = aware_timestamp(strategy_baseline['at'])
        if broker.coverage.get('activities') != 'complete' or not _interval(broker, start, start):
            return None
        equity, included = ZERO, []
        for activity in broker.activities:
            if not _before(activity, start):
                continue
            if activity.get('activity_type') not in FUNDING_TYPES or not _proven(activity, ('id', 'net_amount')):
                return None
            equity += money(activity['net_amount'])
            included.append(activity['id'])
        if equity <= 0:
            return None
        return dict(version='account-' + strategy_baseline['version'], at=strategy_baseline['at'], equity=str(equity),
                    included_flows=sorted(included),
                    provenance=strategy_baseline['provenance'] + '+pre_inception_funding_activities')
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def _first_buy(position):
    return min((aware_timestamp(f['timestamp']) for f in position.get('fills', []) if f.get('side') == 'buy'), default=None)


def _derived_adjustments(lineage: LineageResult, broker: BrokerSnapshot, supplied_ids) -> list[dict]:
    """Reconciled-account allocations: untickered fees to the sleeve, dividends
    to the single verified position in that symbol bought before the pay date."""
    derived = []
    for activity in broker.activities:
        kind, identity = activity.get('activity_type'), activity.get('id')
        if identity in supplied_ids or not isinstance(activity.get('date'), str):
            continue
        base = dict(activity_id=identity, timestamp=activity['date'] + 'T00:00:00+00:00', provenance=RECONCILED)
        try:
            if kind in FEE_TYPES and not activity.get('symbol'):
                derived.append(dict(base, position_id=SLEEVE, kind='fee', amount=activity['net_amount']))
            elif kind in DISTRIBUTION_TYPES and activity.get('symbol'):
                owners = [p for p in lineage.positions if p.get('symbol') == activity['symbol']]
                first = _first_buy(owners[0]) if len(owners) == 1 else None
                if (len(owners) == 1 and owners[0].get('ownership') == 'verified' and first is not None
                        and first.date().isoformat() < activity['date']):
                    derived.append(dict(base, position_id=owners[0]['position_id'], kind='distribution',
                                        amount=activity['net_amount']))
        except (KeyError, ValueError, TypeError):
            continue
    return derived


def load_inception_baseline(root) -> dict | None:
    try:
        return inception_baseline(json.loads((Path(root) / BROKER_BASELINE).read_text()))
    except (OSError, ValueError):
        return None


def _proven(row, fields):
    evidence = row.get('provenance', {})
    return isinstance(evidence, dict) and all(isinstance(evidence.get(k), str) and evidence[k] for k in fields)


def _covers(evidence, start, end):
    try:
        return (isinstance(evidence.get('provenance'), str) and bool(evidence['provenance'])
                and aware_timestamp(evidence['start']) <= start and aware_timestamp(evidence['end']) >= end)
    except (KeyError, ValueError, AttributeError, TypeError):
        return False


def _interval(broker, start, end):
    try:
        interval = broker.coverage['interval']
        # Alpaca activity bounds are exclusive and creation-time based. The
        # independently supplied coverage inventory must bridge event-time gaps.
        return aware_timestamp(interval['start']) < start and aware_timestamp(interval['end']) > end
    except (KeyError, ValueError, TypeError):
        return False


def _rounded_average_matches(notional, qty, average, precision):
    """Verified HALF_EVEN rounding cell, in notional space; no division of P&L.

    Never infer a quantum from printed trailing digits. Unknown precision is
    distinct from contradicting exact events. Cell endpoints honor tie parity.
    """
    try:
        quantum = money(precision['quantum'])
        if (not precision.get('provenance') or precision.get('rounding') != 'ROUND_HALF_EVEN'
                or quantum <= 0 or quantum.as_tuple().digits != (1,) or qty <= 0):
            return None
        from decimal import localcontext
        with localcontext() as context:
            context.prec = sum(len(v.as_tuple().digits) + abs(int(v.as_tuple().exponent))
                               for v in (notional, qty, average, quantum)) + 32
            units = average / quantum
            if units != units.to_integral_value():
                return False
            difference = abs(notional - qty * average)
            half_cell = qty * quantum / 2
            return difference < half_cell or (difference == half_cell and units % 2 == 0)
    except (KeyError, ValueError, TypeError):
        return None


def account_strategy(lineage: LineageResult, broker: BrokerSnapshot, baseline: dict, prior_snapshots: list[dict]) -> dict:
    reasons, errors = [], []
    result: dict = dict(scope='actual_managed_strategy', initial_capital=CAPITAL, capital_label='10000 at baseline',
                  costs=None, distributions=None, baseline_mode=baseline.get('mode'), baseline_version=baseline.get('version'),
                  baseline_at=baseline.get('at'), at=broker.captured_at, cash=None, marked_equity=None,
                  realized_pnl=None, unrealized_pnl=None, managed_market_value=None, return_kind='unknown',
                  inception_return=None, drawdown=None, conditional_planned_loss=None,
                  planned_loss_basis='conditional_stop_geometry_not_guaranteed', positions=[], observations=[],
                  **{'return': None})
    try:
        start, end = aware_timestamp(baseline['at']), aware_timestamp(broker.captured_at)
        if (start > end or money(baseline['initial_capital']) != CAPITAL
                or not baseline.get('version') or not baseline.get('provenance')
                or baseline.get('mode') not in {'inception', 'prospective'}
                or not isinstance(baseline.get('opening_positions'), list)
                or (baseline.get('mode') == 'inception' and
                    (aware_timestamp(baseline['inception_at']) != start or baseline.get('opening_positions')))):
            raise ValueError('baseline_invalid')
    except (KeyError, ValueError, TypeError):
        reasons.append('baseline_invalid')
        start, end = None, None
    whole_account = bool(start) and baseline.get('mode') == 'inception' and _whole_account_reconciled(broker, start, end)
    if whole_account:
        # Supplied history inventory and allocations take precedence; derived
        # evidence covers exactly inception..this broker snapshot.
        baseline = dict(baseline)
        baseline.setdefault('coverage', {key: dict(start=baseline['at'], end=broker.captured_at, provenance=RECONCILED)
                                         for key in ('executions', 'fees', 'distribution', 'corporate_actions')})
        supplied = list(baseline.get('adjustments', []))
        baseline['adjustments'] = supplied + _derived_adjustments(
            lineage, broker, {a.get('activity_id') for a in supplied if isinstance(a, dict)})
    for key in ('executions', 'fees', 'distribution', 'corporate_actions'):
        if not start or not _covers(baseline.get('coverage', {}).get(key, {}), start, end):
            reasons.append(key + '_coverage_unknown')
        if key != 'executions' and broker.coverage.get(key) != 'complete':
            reasons.append(key + '_coverage_unknown')
    if not start or not _interval(broker, start, end):
        reasons.append('activity_interval_not_enclosing')
    if broker.coverage.get('activities') != 'complete' or not broker.complete:
        reasons.append('broker_coverage_unknown')
    if lineage.coverage.get('status') != 'complete':
        reasons.append('lineage_coverage_unknown')
    cash, realized, unrealized, value = CAPITAL, ZERO, ZERO, ZERO
    costs, distributions = ZERO, ZERO
    openings, adjustments, adjusted_ids = {}, {}, set()
    owners = {p['position_id']: p for p in lineage.positions}
    for opening in baseline.get('opening_positions', []):
        try:
            identity = opening['position_id']
            if (identity in openings or identity not in owners or not opening.get('provenance')
                    or opening['symbol'] != owners[identity]['symbol']
                    or aware_timestamp(opening['at']) != start
                    or money(opening['quantity']) <= 0 or money(opening['price']) <= 0):
                raise ValueError('opening_invalid')
            openings[identity] = [money(opening['quantity']), money(opening['price'])]
            cash -= money(opening['quantity']) * money(opening['price'])
        except (KeyError, ValueError, TypeError):
            reasons.append('opening_evidence_unknown')
    if cash < 0:
        errors.append('negative_virtual_cash')
    cash_moves = []
    opening_cash = cash
    for adjustment in baseline.get('adjustments', []):
        try:
            identity = adjustment['activity_id']
            owner = adjustment['position_id']
            when = aware_timestamp(adjustment['timestamp'])
            sleeve = owner == SLEEVE and whole_account and adjustment.get('kind') == 'fee'
            if (identity in adjusted_ids or (owner not in owners and not sleeve) or not adjustment.get('provenance')
                    or not start or not end or not start < when <= end):
                raise ValueError('adjustment_invalid')
            matches = [a for a in broker.activities if a.get('id') == identity]
            activity = matches[0] if len(matches) == 1 else {}
            if (not _proven(activity, ('id', 'date') if sleeve else ('id', 'symbol', 'date'))
                    or activity.get('symbol') != (None if sleeve else owners[owner]['symbol'])
                    or activity.get('date') != when.date().isoformat()):
                raise ValueError('adjustment_invalid')
            kind = adjustment['kind']
            if kind == 'split':
                if activity.get('activity_type') != 'SPLIT' or money(adjustment['ratio']) <= 0:
                    raise ValueError('split_invalid')
            elif kind in {'distribution', 'fee'}:
                types = {'DIV', 'DIVCGL', 'DIVCGS', 'DIVROC', 'DIVTXEX'} if kind == 'distribution' else {'FEE', 'CFEE', 'DIVFEE'}
                amount = money(adjustment['amount'])
                if (activity.get('activity_type') not in types or not _proven(activity, ('net_amount',))
                        or money(activity['net_amount']) != amount
                        or (kind == 'fee' and amount > 0) or (kind == 'distribution' and amount < 0)):
                    raise ValueError('cash_adjustment_invalid')
            else:
                raise ValueError('adjustment_unsupported')
            adjusted_ids.add(identity)
            if sleeve:
                # Untickered fee of a reconciled whole-account sleeve: a sleeve
                # cost on shared virtual cash, never attributed to one idea.
                cash_moves.append((when, amount, identity))
                costs -= amount
            else:
                adjustments.setdefault(owner, []).append(adjustment)
        except (KeyError, ValueError, TypeError):
            reasons.append('adjustment_evidence_unknown')
    managed_symbols = {p['symbol'] for p in lineage.positions}
    # An account-wide fee cannot be attributed by ticker. Withhold until an
    # explicit exact allocation is supplied (including exclusions via inventory).
    for activity in broker.activities:
        kind = activity.get('activity_type', '')
        if kind == 'FILL' or kind in {'CSD', 'CSW', 'JNLC', 'ACATC'}:
            continue
        try:
            day = activity.get('date')
            in_period = bool(start and end and start.date().isoformat() <= day <= end.date().isoformat())
        except TypeError:
            in_period = True
        if in_period and (activity.get('symbol') in managed_symbols or kind in {'FEE', 'CFEE'}):
            if activity.get('id') not in adjusted_ids:
                reasons.append('adjustment_allocation_unknown')
    action_ids = {a.get('id') for a in broker.activities if a.get('activity_type') in
                  {'ACATS', 'JNLS', 'MA', 'NC', 'REO', 'REORG', 'SPIN', 'SPLIT', 'FOPT'}}
    if (action_ids and action_ids <= adjusted_ids and start and end
            and _covers(baseline.get('coverage', {}).get('corporate_actions', {}), start, end)
            and broker.coverage.get('activities') == 'complete'
            and set(broker.coverage.get('reasons', [])) == {'corporate_actions_coverage_unknown'}):
        # Resolve this specific adapter limitation only; stale/other failures,
        # unverified ownership and missing independent interval evidence remain.
        reasons = [r for r in reasons if r not in {'corporate_actions_coverage_unknown', 'broker_coverage_unknown'}]
    rows, seen, activities, totals = [], {}, {}, {}
    for activity in broker.activities:
        identity = activity.get('id')
        if identity in activities and activities[identity] != activity:
            errors.append('execution_identity_conflict')
        activities[identity] = activity
    for position in lineage.positions:
        if position.get('ownership') != 'verified':
            reasons.append('ownership_unknown')
            continue
        opening = openings.get(position['position_id'])
        lots = [[opening[0], opening[0] * opening[1]]] if opening else []
        raw_fills = position.get('fills', [])
        if any('kind' in f for f in raw_fills):
            reasons.append('execution_shape_invalid')
            continue
        fills = raw_fills + adjustments.get(position['position_id'], [])
        try:
            fills = sorted(fills, key=lambda f: (aware_timestamp(f['timestamp']), f.get('activity_id', '')))
            for fill in fills:
                when = aware_timestamp(fill['timestamp'])
                if baseline.get('mode') == 'prospective' and start and when <= start:
                    continue
                if fill.get('kind'):
                    if fill['kind'] == 'split':
                        ratio = money(fill['ratio'])
                        # Store remaining TOTAL lot cost, not a repeating
                        # per-share price. Splits change quantity, not basis.
                        for lot in lots:
                            lot[0] *= ratio
                    else:
                        amount = money(fill['amount'])
                        cash_moves.append((when, amount, fill['activity_id']))
                        if fill['kind'] == 'fee':
                            costs -= amount
                        else:
                            distributions += amount
                    continue
                identity = fill['activity_id']
                if identity in seen:
                    if seen[identity] != (position['position_id'], fill):
                        errors.append('execution_identity_conflict')
                    continue
                seen[identity] = (position['position_id'], fill)
                activity = activities.get(identity, {})
                fields = ('id', 'order_id', 'symbol', 'side', 'qty', 'price', 'transaction_time')
                qty, notional = money(fill['quantity']), money(fill['notional'])
                if (qty <= 0 or notional <= 0 or fill['side'] not in {'buy', 'sell'}
                        or activity.get('activity_type') != 'FILL' or not _proven(activity, fields)
                        or activity.get('order_id') != fill['broker_order_id']
                        or activity.get('symbol') != position['symbol'] or activity.get('side') != fill['side']
                        or money(activity['qty']) != qty or money(activity['price']) * qty != notional
                        or aware_timestamp(activity['transaction_time']) != aware_timestamp(fill['timestamp'])):
                    reasons.append('execution_evidence_unknown')
                    continue
                if not start or not start <= when <= end:
                    reasons.append('execution_outside_baseline')
                    continue
                if fill['side'] == 'buy':
                    lots.append([qty, notional])
                    cash_moves.append((when, -notional, identity))
                else:
                    cash_moves.append((when, notional, identity))
                    basis, left = ZERO, qty
                    while left and lots:
                        take = min(left, lots[0][0])
                        allocated = lots[0][1] if take == lots[0][0] else lots[0][1] * take / lots[0][0]
                        basis += allocated
                        lots[0][1] -= allocated
                        left -= take
                        lots[0][0] -= take
                        if not lots[0][0]:
                            lots.pop(0)
                    if left:
                        errors.append('managed_exit_exceeds_entry')
                    realized += notional - basis
            qty = sum((lot[0] for lot in lots), ZERO)
            if position.get('remaining_quantity') is None or qty != money(position['remaining_quantity']):
                errors.append('managed_quantity_discrepancy')
            totals[position['symbol']] = totals.get(position['symbol'], ZERO) + qty
            matching = [p for p in broker.positions if p['symbol'] == position['symbol']]
            mark = matching[0] if len(matching) == 1 else {}
            if qty and (broker.coverage.get('positions') != 'complete' or not _proven(mark, ('current_price', 'qty', 'market_value'))
                        or money(mark.get('current_price', 0)) <= 0):
                reasons.append('mark_evidence_unknown')
                continue
            price = money(mark.get('current_price', 0))
            market_value = qty * price
            basis = sum((lot[1] for lot in lots), ZERO)
            value += market_value
            unrealized += market_value - basis
            rows.append(dict(position_id=position['position_id'], symbol=position['symbol'], quantity=qty,
                             market_value=market_value, cost_basis=basis, mark_at=broker.captured_at,
                             mark_provenance=mark.get('provenance', {}).get('current_price')))
        except (KeyError, ValueError, TypeError):
            reasons.append('accounting_input_invalid')
    cash = opening_cash
    # Shared virtual cash must follow execution time across every position.
    # Equal-time debits precede credits conservatively; no invented funding.
    for _, amount, _ in sorted(cash_moves):
        cash += amount
        if cash < 0:
            errors.append('negative_virtual_cash')
    if baseline.get('mode') == 'inception':
        for position in lineage.positions:
            for observation in position.get('fill_observations', []):
                try:
                    matches = [fill for owner, fill in seen.values() if owner == position['position_id']
                               and fill['broker_order_id'] == observation['broker_order_id']]
                    qty = sum((money(f['quantity']) for f in matches), ZERO)
                    notional = sum((money(f['notional']) for f in matches), ZERO)
                    if qty != money(observation['cumulative_quantity']):
                        errors.append('execution_totals_discrepancy')
                    elif notional != money(observation['cumulative_notional']):
                        # Task 3 emits qty * filled_avg_price, not exact notional.
                        # Resolve the source without changing its contract.
                        orders = []
                        def collect(order):
                            if order.get('id') == observation['broker_order_id']:
                                orders.append(order)
                            for leg in order.get('legs', []):
                                collect(leg)
                        for order in broker.orders:
                            collect(order)
                        source = orders[0] if len(orders) == 1 else {}
                        if (not _proven(source, ('filled_qty', 'filled_avg_price'))
                                or money(source['filled_qty']) != qty
                                or money(source['filled_avg_price']) * qty != money(observation['cumulative_notional'])):
                            errors.append('execution_totals_discrepancy')
                        else:
                            precision = baseline.get('average_price_precision', {}).get(observation['broker_order_id'], {})
                            reconciled = _rounded_average_matches(notional, qty, money(source['filled_avg_price']), precision)
                            if reconciled is None:
                                # User-approved: settlement is in cents, so a
                                # sub-cent order-average gap is rounding only
                                # when shares match and the account reconciles.
                                if not (whole_account and abs(notional - money(observation['cumulative_notional'])) < CENT):
                                    reasons.append('execution_precision_unknown')
                            elif not reconciled:
                                errors.append('execution_totals_discrepancy')
                except (KeyError, ValueError, TypeError):
                    reasons.append('execution_totals_unknown')
    for symbol, qty in totals.items():
        matching = [p for p in broker.positions if p.get('symbol') == symbol]
        observed = money(matching[0]['qty']) if len(matching) == 1 else ZERO if not matching else None
        if qty != observed:
            errors.append('broker_quantity_discrepancy')
        elif qty and len(matching) == 1 and _proven(matching[0], ('market_value',)):
            # No broker rounding contract is verified: exact Decimal equality,
            # once per symbol, never per idea or against legacy inventory.
            marked_rows = [r for r in rows if r['symbol'] == symbol]
            allocated = sum((r['market_value'] for r in marked_rows), ZERO)
            if sum((r['quantity'] for r in marked_rows), ZERO) == qty and allocated != money(matching[0]['market_value']):
                errors.append('broker_market_value_discrepancy')
    reasons = sorted(set(reasons + errors))
    if not reasons:
        equity = cash + value
        if equity <= 0:
            errors.append('nonpositive_equity')
            reasons.append('nonpositive_equity')
        else:
            for row in rows:
                row['weight_vs_sleeve_equity'] = row['market_value'] / equity
            result.update(cash=cash, marked_equity=equity, realized_pnl=realized, unrealized_pnl=unrealized,
                          managed_market_value=value, positions=rows,
                          return_kind='total_return', costs=costs, distributions=distributions,
                          inception_return=(equity / CAPITAL - 1) if baseline.get('mode') == 'inception' else None,
                          **{'return': equity / CAPITAL - 1})
    result['conditional_planned_loss'] = _planned_geometry(lineage, broker)
    result['valuation_basis'] = 'broker_snapshot'
    result['mark_provenance'] = ({row['position_id']: row['mark_provenance'] for row in rows if row['quantity']}
                                  or {'cash_only_baseline': baseline.get('provenance')}) if result['marked_equity'] is not None else None
    observations, gaps = _marked_curve(prior_snapshots, result, CAPITAL)
    result['observations'] = observations
    result['drawdown'] = _drawdown(observations) if result['marked_equity'] is not None else None
    result.update(reasons=reasons, coverage=dict(status='error' if errors else 'unknown' if reasons else 'complete',
                  reasons=list(reasons), managed_positions=len(lineage.positions), execution_events=len(seen),
                  valid_mark_samples=len(observations), mark_gaps=gaps))
    return result


def _planned_geometry(lineage, broker):
    if lineage.coverage.get('status') != 'complete' or broker.coverage.get('positions') != 'complete':
        return None
    total, quantities = ZERO, {}
    try:
        for position in lineage.positions:
            if position.get('ownership') != 'verified' or position.get('remaining_quantity') is None:
                return None
            qty = money(position['remaining_quantity'])
            if qty < 0:
                return None
            quantities[position['symbol']] = quantities.get(position['symbol'], ZERO) + qty
            if not qty:
                continue
            marks = [m for m in broker.positions if m['symbol'] == position['symbol']]
            if len(marks) != 1 or not _proven(marks[0], ('qty', 'current_price')):
                return None
            price, stop = money(marks[0]['current_price']), money(position.get('stop'))
            if price <= 0 or stop <= 0:
                return None
            total += qty * max(price - stop, ZERO)
        for symbol, qty in quantities.items():
            marks = [m for m in broker.positions if m['symbol'] == symbol]
            observed = money(marks[0]['qty']) if len(marks) == 1 else ZERO if not marks else None
            if qty != observed:
                return None
        return total
    except (ValueError, KeyError, TypeError):
        return None


def _marked_curve(prior, current, initial):
    """Do not interpolate. Same-baseline valid observations only."""
    observations, gaps, seen = [], 0, {}
    start = current.get('baseline_at')
    if not start:
        return [], 0
    try:
        start_time, end_time = aware_timestamp(start), aware_timestamp(current['at'])
    except (ValueError, TypeError, KeyError):
        return [], 0
    for row in prior + [current]:
        if row.get('baseline_version') != current.get('baseline_version'):
            continue
        try:
            at = aware_timestamp(row['at'])
            if not start_time <= at <= end_time:
                continue
            value = row.get('marked_equity')
            valid = ((row is current and value is not None) or
                     (row.get('coverage', {}).get('status') == 'complete' and value is not None and bool(row.get('mark_provenance'))))
            if not valid or money(value) <= 0:
                gaps += 1
                continue
            if at in seen and seen[at]['value'] != money(value):
                gaps += 1
                seen[at] = dict(at=row['at'], value=None)
                continue
            seen[at] = dict(at=row['at'], date=at.astimezone(ZoneInfo('America/New_York')).date().isoformat(), value=money(value), provenance='verified_marked_sleeve_snapshot')
        except (ValueError, KeyError, TypeError):
            gaps += 1
    # The dated analytical baseline is valid by construction, not a historical
    # account cap or reconstructed mark. Do not create intermediate values.
    if current.get('marked_equity') is not None and start_time not in seen:
        seen[start_time] = dict(at=start, date=start_time.astimezone(ZoneInfo('America/New_York')).date().isoformat(), value=initial, provenance='explicit_analytical_baseline')
    observations = [row for _, row in sorted(seen.items()) if row['value'] is not None]
    return observations, gaps


def _drawdown(observations):
    peak, worst = ZERO, ZERO
    for row in observations:
        value = money(row['value'])
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    return worst if observations else None


def account_overview(broker: BrokerSnapshot, prior_snapshots: list[dict], account_baseline: dict | None = None) -> dict:
    """Secondary whole-account observations; explicitly non-time-weighted P&L.

    The account_baseline comes from inception_account_baseline (pre-inception
    funding activities) or from prior snapshots; it is never inferred from
    broker.last_equity or sleeve allocation. Flow coverage is derived only from
    an exact cash/position replay. Unknown transfers fail closed.
    """
    reasons = []
    result: dict = dict(scope='full_account_secondary', at=broker.captured_at,
                       equity=None, cash=None, equity_observations=[], observations=[], drawdown=None,
                       net_external_flows=None, **{'return': None},
                       performance_method='net_flow_adjusted_pnl_over_initial_equity_not_time_weighted')
    try:
        if not _proven(broker.account, ('equity', 'cash')) or broker.coverage.get('account') != 'complete':
            raise ValueError('account_evidence_unknown')
        result.update(equity=money(broker.account['equity']), cash=money(broker.account['cash']),
                      provenance=dict(broker.account['provenance']))
    except (ValueError, KeyError, TypeError):
        reasons.append('account_evidence_unknown')
    raw = {}
    for row in prior_snapshots + [result]:
        if row.get('scope') != 'full_account_secondary' or not _proven(row, ('equity', 'cash')):
            continue
        try:
            at = aware_timestamp(row['at'])
            if at <= aware_timestamp(broker.captured_at):
                raw[at] = dict(at=row['at'], equity=money(row['equity']), cash=money(row['cash']), provenance=dict(row['provenance']))
        except (ValueError, KeyError, TypeError):
            continue
    result['equity_observations'] = [row for _, row in sorted(raw.items())]
    baselines = ([account_baseline] if isinstance(account_baseline, dict) else
                 [row['account_baseline'] for row in prior_snapshots if isinstance(row.get('account_baseline'), dict)])
    try:
        if not baselines or any(row != baselines[0] for row in baselines):
            raise ValueError('account_baseline_unknown')
        baseline = baselines[0]
        start, end = aware_timestamp(baseline['at']), aware_timestamp(broker.captured_at)
        initial = money(baseline['equity'])
        if not baseline.get('version') or not baseline.get('provenance') or initial <= 0 or start > end:
            raise ValueError('account_baseline_unknown')
        included = set(baseline.get('included_flows', []))
        if 'flow_coverage' not in baseline:
            replay = _account_replay(broker, start, end)
            if replay is not None and set(replay['pre_ids']) == included and replay['pre_funding'] == initial:
                baseline = dict(baseline, flow_coverage=dict(start=baseline['at'], end=broker.captured_at, provenance=RECONCILED))
        if (not broker.complete or broker.coverage.get('reasons')
                or not _covers(baseline.get('flow_coverage', {}), start, end) or not _interval(broker, start, end)
                or broker.coverage.get('account_cashflows') != 'complete' or broker.coverage.get('activities') != 'complete'):
            raise ValueError('account_cashflows_unknown')
        basis = baseline.get('flow_coverage', {}).get('date_basis', {})
        zone = None
        flows, seen = ZERO, {}
        for activity in broker.activities:
            kind = activity.get('activity_type')
            if kind not in {'CSD', 'CSW', 'JNLC', 'ACATC', 'ACATS', 'JNLS'}:
                continue
            if activity.get('id') in included:
                # Already inside the opening equity; never a second flow.
                continue
            if zone is None:
                # Dates need a verified basis only once a flow must be placed.
                try:
                    if not basis.get('provenance'):
                        raise ValueError('account_flow_date_basis_unknown')
                    zone = ZoneInfo(basis['timezone'])
                except (KeyError, ValueError, TypeError, ZoneInfoNotFoundError):
                    raise ValueError('account_flow_date_basis_unknown')
                start_day, end_day = start.astimezone(zone).date(), end.astimezone(zone).date()
            if kind not in {'CSD', 'CSW'}:
                raise ValueError('account_transfer_classification_unknown')
            if not _proven(activity, ('id', 'date', 'net_amount')):
                raise ValueError('account_cashflows_unknown')
            day = date.fromisoformat(activity['date'])
            if _proven(activity, ('transaction_time',)):
                when = aware_timestamp(activity['transaction_time'])
                if when.astimezone(zone).date() != day:
                    raise ValueError('account_cashflows_unknown')
                if not start < when <= end:
                    continue
            else:
                if not start_day <= day <= end_day:
                    continue
                # Date-only evidence cannot order either boundary day relative
                # to a captured instant, even midnight. Never guess a cutoff.
                if day in {start_day, end_day}:
                    raise ValueError('account_flow_boundary_unknown')
            identity, amount = activity['id'], money(activity['net_amount'])
            if (kind == 'CSD' and amount < 0) or (kind == 'CSW' and amount > 0):
                raise ValueError('account_cashflow_sign_invalid')
            if identity in seen:
                if seen[identity] != activity:
                    raise ValueError('account_cashflow_conflict')
                continue
            seen[identity] = activity
            flows += amount
        if result['equity'] is not None:
            adjusted = result['equity'] - flows
            result.update(net_external_flows=flows, baseline_version=baseline['version'], baseline_at=baseline['at'],
                          **{'return': (adjusted - initial) / initial})
            current = dict(at=result['at'], baseline_at=baseline['at'], baseline_version=baseline['version'], marked_equity=adjusted)
            prior = [dict(at=r.get('at'), baseline_version=r.get('account_baseline_version'), marked_equity=r.get('flow_adjusted_equity'), mark_provenance=r.get('provenance', {}).get('equity'), coverage=r.get('coverage', {})) for r in prior_snapshots]
            curve, gaps = _marked_curve(prior, current, initial)
            result.update(flow_adjusted_equity=adjusted, account_baseline_version=baseline['version'], observations=curve, drawdown=_drawdown(curve), mark_gaps=gaps)
    except (ValueError, KeyError, TypeError) as error:
        reason = str(error)
        reasons.append(reason if reason in {'account_baseline_unknown', 'account_cashflows_unknown', 'account_transfer_classification_unknown', 'account_flow_boundary_unknown', 'account_flow_date_basis_unknown', 'account_cashflow_sign_invalid', 'account_cashflow_conflict'} else 'account_input_invalid')
    result.update(reasons=sorted(set(reasons)), coverage=dict(status='unknown' if reasons else 'complete',
                  valid_mark_samples=len(result['observations'])))
    return result
