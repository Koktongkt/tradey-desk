"""What the autotrader did in one session, from saved records only.

Pure: no broker, model or file access. `summarize` returns only allowlisted codes,
symbols, whole counts and quantities, or None when the records cannot prove what
happened. None renders as "unavailable", never as a quiet day. Private report only:
`reports.public_summary` does not project this section.
"""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
import re
from zoneinfo import ZoneInfo

from .types import aware_timestamp, money

NY = ZoneInfo('America/New_York')
AUTOTRADER_CRON = '18,38,58 13-20 * * 1-5'  # cron/autotrader.schedule; hours cover every session
RUN_MINUTES = frozenset(int(minute) for minute in AUTOTRADER_CRON.split()[0].split(','))
OPEN_ORDER = frozenset({'submission_started', 'submission_unknown', 'placed', 'new', 'accepted',
                        'pending_new', 'partially_filled', 'held'})
UNCONFIRMED = frozenset({'submission_started', 'submission_unknown'})
AUDIT_LAG = timedelta(minutes=5)  # a run is audited when it ends, so its own fill can carry an earlier time
SYMBOL = re.compile(r'[A-Z]{1,6}(?:[.-][A-Z])?')
UNPROVABLE = (ValueError, TypeError, KeyError, AttributeError, OverflowError)

DECLINED = {
    'disagreed': ('Reviewers disagreed', 'model_disagreement level_disagreement order_detail_disagreement'),
    'held': ('Reviewers chose to hold off', 'consensus_hold reviewer_veto'),
    'weak': ('Review incomplete or not confident enough',
             'low_confidence malformed_review malformed_or_low_confidence proposal_hash_mismatch'),
}
BLOCKED = {
    'no_idea': ('No fresh, verified idea', 'stale_or_unverified_research entry_evidence_stale no_candidate'),
    'seen': ('Idea already reviewed', 'already_reviewed'),
    'size': ("One share didn't fit the size or risk limits",
             'whole_share_unaffordable planned_risk_exceeded account_cap_exceeded insufficient_cash insufficient_buying_power'),
    'thin': ('Too little trading volume or too wide a price gap',
             'liquidity_failed spread_too_wide consolidated_volume_unavailable'),
    'early': ('Quote still delayed near the open', 'delayed_quote_before_open'),
    'quote': ('Price quote missing or too old', 'stale_quote consolidated_quote_unavailable'),
    'moved': ('Price moved before ordering', 'limit_price_too_far_from_quote'),
    'earnings': ('Earnings too close or date unknown', 'near_term_earnings earnings_blackout earnings_unknown'),
    'owned': ('Stock already owned', 'position_already_held'),
    'outage': ('AI reviewer unavailable', 'reviewer_unavailable'),
}
OTHER = {
    'failed': 'Failed runs', 'delayed': 'Planned sale delayed', 'order': 'Order activity',
    **{code: label for code, (label, _) in BLOCKED.items()},
    'done': 'Nothing to report', 'safety': 'Other safety check',
}
CATEGORY = {token: code for table in (DECLINED, BLOCKED) for code, (_, tokens) in table.items()
            for token in tokens.split()}
EXITS = {'time_stop': 'planned holding period ended', 'protective_stop': 'stop-loss reached',
         'take_profit': 'profit target reached', 'earnings_protection': 'sold ahead of earnings'}


def _symbol(value):
    if not isinstance(value, str) or not SYMBOL.fullmatch(value):
        raise ValueError('invalid symbol')
    return value


def _quantity(value):
    amount = money(value)
    if amount <= 0:
        raise ValueError('invalid quantity')
    return format(amount.normalize(), 'f')


def _count(value):
    if type(value) is not int or not 0 <= value <= 10000:
        raise ValueError('invalid count')
    return value


def _category(row):
    decision = row.get('decision')
    if decision in ('system_failure', 'auth_failure', 'failed'):
        return 'failed'
    if decision == 'exit_deferred':
        return 'delayed'
    if decision in ('order_placed', 'trade_filled', 'exit_submitted'):
        return 'order'
    if decision == 'completed':
        return 'done'
    tokens = re.split(r'[:,]', row['reason']) if isinstance(row.get('reason'), str) else []
    return next((CATEGORY[token] for token in tokens if token in CATEGORY), 'safety')


def _slots(open_at, close_at):
    minutes = int((close_at - open_at).total_seconds() // 60)
    times = (open_at + timedelta(minutes=offset) for offset in range(minutes))
    return [at for at in times if at.minute in RUN_MINUTES]


def _unique(values):
    return list(dict.fromkeys(values))


def _waiting(orders, runs, sales, journal):
    """Entries whose latest saved state is open, plus submitted exits with no later confirmed sale."""
    latest, quantities = {}, {}
    for row in orders:
        ref = row.get('client_order_id')
        if row.get('action') != 'BUY':
            continue
        if not isinstance(ref, str):
            if row.get('status') in OPEN_ORDER:
                raise ValueError('open order without identity')
            continue
        latest[ref] = row
        quantities[ref] = row.get('quantity') or quantities.get(ref)
    filled = Counter()
    for row in journal:
        if row.get('action') == 'BUY' and row.get('client_order_id') in latest:
            filled[row['client_order_id']] += Decimal(_quantity(row.get('quantity')))
    waiting = [dict(side='buy', symbol=_symbol(row.get('symbol')), quantity=_quantity(quantities[ref]),
                    confirmed=row['status'] not in UNCONFIRMED)
               for ref, row in latest.items()
               if row.get('status') in OPEN_ORDER and filled[ref] < Decimal(_quantity(quantities[ref]))]
    submitted = {_symbol(row.get('symbol')): row for row in runs if row.get('decision') == 'exit_submitted'}

    def resolved(symbol, exit_run):
        at = aware_timestamp(exit_run['timestamp'])
        return any(row['symbol'] == symbol and aware_timestamp(row['timestamp'])
                   >= (at - AUDIT_LAG if row.get('exit_reason') == exit_run.get('reason') else at) for row in sales)

    return waiting + [dict(side='sell', symbol=symbol, quantity=None, confirmed=True)
                      for symbol, exit_run in submitted.items() if not resolved(symbol, exit_run)]


def summarize(snapshot, session):
    """Session facts from a complete operational snapshot, or None if unprovable."""
    try:
        if not snapshot.complete:
            return None
        open_at, close_at = aware_timestamp(session['open_at']), aware_timestamp(session['close_at'])
        day = open_at.astimezone(NY).date()

        def today(stream):
            return [row for row in snapshot.streams[stream]
                    if aware_timestamp(row.get('timestamp')).astimezone(NY).date() == day]

        runs = [row for row in today('decision_audit.jsonl')
                if row.get('mode') == 'autotrader' and row.get('reason') != 'outside_window'
                and aware_timestamp(row['timestamp']) >= open_at]
        slots = _slots(open_at, close_at)
        covered = {max((slot for slot in slots if slot <= aware_timestamp(row['timestamp'])), default=None)
                   for row in runs} - {None}
        fills = today('trade_journal.jsonl')
        orders = today('order_ledger.jsonl')
        bought = [row for row in fills if row.get('action') == 'BUY']
        journaled, held = {row.get('client_order_id') for row in bought}, {row.get('symbol') for row in bought}
        if (any(row.get('status') != 'filled' for row in fills)
                or any(row.get('action') == 'BUY' and row.get('status') == 'filled'
                       and row.get('client_order_id') not in journaled for row in orders)
                or any(row.get('decision') == 'trade_filled' and row.get('action') == 'BUY'
                       and row.get('symbol') not in held for row in runs)):
            return None  # contradictory records are not proof of a quiet day
        totals = {}
        for row in fills:
            side = {'BUY': 'buy', 'SELL': 'sell'}[row.get('action')]
            exit_reason = row.get('exit_reason') if side == 'sell' and row.get('exit_reason') in EXITS else None
            key = (side, _symbol(row.get('symbol')), exit_reason)
            totals[key] = totals.get(key, Decimal(0)) + Decimal(_quantity(row.get('quantity')))
        trades = [dict(side=side, symbol=symbol, reason=reason, quantity=_quantity(amount))
                  for (side, symbol, reason), amount in totals.items()]
        rejected = [row for row in orders if row.get('status') == 'rejected']
        counts = Counter(_category(row) for row in runs)
        delayed = _unique(_symbol(row['symbol']) for row in runs
                          if row.get('decision') == 'exit_deferred' and row.get('symbol'))
        return sanitize(dict(
            runs=len(runs), covered=len(covered), expected=len(slots), trades=trades,
            waiting=_waiting(snapshot.streams['order_ledger.jsonl'], runs,
                             [row for row in fills if row.get('action') == 'SELL'],
                             snapshot.streams['trade_journal.jsonl']),
            declined=[dict(code=code, count=counts[code], symbols=_unique(
                _symbol(row.get('symbol')) for row in rejected
                if row.get('symbol') and CATEGORY.get(str(row.get('reason'))) == code))
                for code in DECLINED if counts[code]],
            other=[dict(code=code, count=counts[code], symbols=delayed if code == 'delayed' else [])
                   for code in OTHER if counts[code]]))
    except UNPROVABLE:
        return None


def sanitize(value):
    """Rebuild from the allowlist; anything unrecognised makes the section unavailable."""
    def groups(rows, table):
        return [dict(code=row['code'], count=_count(row['count']), symbols=[_symbol(s) for s in row['symbols']])
                for row in rows if table[row['code']]]

    def side(row):
        return {'buy': 'buy', 'sell': 'sell'}[row['side']]

    try:
        return dict(
            runs=_count(value['runs']), covered=_count(value['covered']), expected=_count(value['expected']),
            trades=[dict(side=side(row), symbol=_symbol(row['symbol']), quantity=_quantity(row['quantity']),
                         reason=row['reason'] if row['reason'] in EXITS else None) for row in value['trades']],
            waiting=[dict(side=side(row), symbol=_symbol(row['symbol']),
                          quantity=None if row['quantity'] is None else _quantity(row['quantity']),
                          confirmed=row['confirmed'] is True)
                     for row in value['waiting']],
            declined=groups(value['declined'], DECLINED), other=groups(value['other'], OTHER))
    except UNPROVABLE:
        return None


def _shares(quantity):
    return quantity + (' share' if quantity == '1' else ' shares')


def _detail(row):
    names = ', '.join(row['symbols'])
    if not names:
        return str(row['count'])
    return names if row['count'] == len(row['symbols']) else f"{names} ({row['count']} runs)"


def render(value):
    """Fixed plain-English lines; saved text is never echoed.

    Never raises: the daily text is built in the transaction that reserves safety alerts.
    """
    try:
        value = sanitize(value)
        if value is not None:
            return _lines(value)
    except Exception:
        pass
    return ['Autotrader activity unavailable — saved records could not be verified.']


def _lines(value):
    bought = [f"{row['symbol']}, {_shares(row['quantity'])}" for row in value['trades'] if row['side'] == 'buy']
    sold = [f"{row['symbol']}, {_shares(row['quantity'])}" + (f", {EXITS[row['reason']]}" if row['reason'] else '')
            for row in value['trades'] if row['side'] == 'sell']
    waiting = [f"{row['symbol']} ({row['side']}" + (f", {_shares(row['quantity'])}" if row['quantity'] else '')
               + ('' if row['confirmed'] else ', not confirmed by broker') + ')'
               for row in value['waiting']]
    missing, extra = value['expected'] - value['covered'], value['runs'] - value['covered']
    if bought or sold:
        headline = ', '.join(f'{len(rows)} {word}' for rows, word in ((bought, 'bought'), (sold, 'sold')) if rows)
    else:
        headline = ('no runs recorded' if not value['runs'] else
                    'no trades recorded' if missing > 0 else 'no trades today')
    lines = ['Autotrader: ' + headline,
             f"Runs: {value['covered']} of {value['expected']} recorded" + (f' — {missing} missing' if missing > 0 else '')
             + (f" (plus {extra} extra run{'' if extra == 1 else 's'})" if extra > 0 else '')]
    listed = [f"{label}: {'; '.join(rows) or 'none'}" for label, rows in
              (('Bought', bought), ('Sold', sold), ('Waiting to fill', waiting))]
    lines += listed if bought or sold else [' · '.join(listed)]
    declined = sum(row['count'] for row in value['declined'])
    lines.append(f"Reviewed and declined: {declined or 'none'}")
    lines += [f"• {DECLINED[row['code']][0]}: {_detail(row)}" for row in value['declined']]
    if value['other']:
        urgent_first = sorted(value['other'], key=lambda row: (row['code'] not in ('failed', 'delayed'), -row['count']))
        lines.append(f"Other runs: {sum(row['count'] for row in value['other'])}")
        lines += [f"• {OTHER[row['code']]}: {_detail(row)}" for row in urgent_first]
    return lines
