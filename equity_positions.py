"""Compact manual position journal. Never execution/model evidence or order routing."""
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from datetime import timezone
import hashlib
import json
import re
import uuid


class PositionError(ValueError):
    pass


def owner_identity(subject, provider):
    if not isinstance(subject, str) or not subject.strip() or not isinstance(provider, str) or not provider.strip():
        raise PositionError('Stable authenticated subject and provider are required for persistent positions')
    return hashlib.sha256(json.dumps([provider, subject], separators=(',', ':')).encode()).hexdigest()


def money(value, name, *, positive=True):
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or (positive and number == 0):
            raise InvalidOperation
        if number >= Decimal('100000000000000') or number != number.quantize(Decimal('.0001')):
            raise InvalidOperation
        return number
    except (InvalidOperation, TypeError, ValueError):
        raise PositionError(f'{name} must be finite, non-negative, and have at most four decimal places') from None


def validate_position(ticker, sector, entry, stop, target, quantity):
    ticker = str(ticker or '').strip().upper()
    sector = str(sector or '').strip()
    if not re.fullmatch(r'[A-Z0-9&.\-]{1,32}', ticker):
        raise PositionError('Enter a valid equity trading symbol')
    if not sector or len(sector) > 100:
        raise PositionError('A sector bucket is required')
    entry, stop, target = (money(v, n) for v, n in ((entry, 'Entry'), (stop, 'Stop'), (target, 'Target')))
    qty = money(quantity, 'Quantity')
    if qty != qty.to_integral_value() or qty > 2147483647:
        raise PositionError('Quantity must be a positive whole number')
    if not stop < entry < target:
        raise PositionError('For a long equity position, stop must be below entry and target above entry')
    return ticker, sector, entry, stop, target, int(qty)


def portfolio_heat(rows, capital, max_sector_pct):
    capital = money(capital, 'Capital', positive=False)
    limit = money(max_sector_pct, 'Sector limit', positive=False)
    if limit > 100:
        raise PositionError('Sector limit cannot exceed 100%')
    deployed, risk, sectors = Decimal(0), Decimal(0), {}
    for row in rows:
        if row.get('closed_at') is not None:
            continue
        _, sector, entry, stop, _, qty = validate_position(
            row['ticker'], row['sector'], row['entry_price'], row['stop_price'], row['target_price'], row['quantity'])
        cost = entry * qty
        deployed += cost
        risk += (entry - stop) * qty
        sectors[sector] = sectors.get(sector, Decimal(0)) + cost
    return dict(deployed=deployed, unallocated=capital-deployed, planned_risk=risk,
        heat_pct=risk/capital*100 if capital else None,
        sectors=[dict(sector=s, deployed=v, percent=v/capital*100 if capital else None,
                      overweight=(v/capital*100 > limit) if capital else None)
                 for s, v in sorted(sectors.items(), key=lambda pair: (-pair[1], pair[0]))])


def trade_journal_summary(rows):
    """Gross results; unpriced closes count as trades but not measured outcomes."""
    priced = [r for r in rows if r['pnl'] is not None]
    wins = sum(r['pnl'] > 0 for r in priced)
    losses = sum(r['pnl'] < 0 for r in priced)
    best = max(priced, key=lambda r: r['pnl']) if priced else None
    worst = min(priced, key=lambda r: r['pnl']) if priced else None
    with localcontext() as ctx:
        ctx.prec = 50
        total = sum((r['pnl'] for r in priced), Decimal(0))
        rate = Decimal(wins) * 100 / len(priced) if priced else Decimal(0)
        avg = sum((r['r_multiple'] for r in priced), Decimal(0)) / len(priced) if priced else Decimal(0)
        return dict(total_trades=len(rows), wins=wins, losses=losses,
            win_rate=rate.quantize(Decimal('.1'), rounding=ROUND_HALF_UP) if priced or not rows else None,
            avg_r=avg.quantize(Decimal('.01'), rounding=ROUND_HALF_UP) if priced or not rows else None,
            total_pnl=total if priced or not rows else None,
            best_trade={k: best[k] for k in ('ticker', 'pnl')} if best else None,
            worst_trade={k: worst[k] for k in ('ticker', 'pnl')} if worst else None)


COLUMNS = ('position_id', 'ticker', 'sector', 'entry_price', 'stop_price', 'target_price',
           'quantity', 'recorded_at', 'closed_at', 'exit_price')


def owner_of(key):
    """The owner's stable id from the server's secret [positions] owner_key; not a sign-in."""
    if not isinstance(key, str) or not key.strip():
        raise PositionError('Set a non-empty string owner_key under [positions] in Streamlit Secrets. Keep it unchanged to retain access to your positions.')
    return hashlib.sha256(key.strip().encode('utf-8')).hexdigest()


MOST_ALERTS = 100
PRACTICE = ('trade_id', 'kind', 'label', 'instrument_key', 'bought_first', 'units', 'entry', 'entered_at', 'behind_key', 'expiry', 'strike', 'is_call', 'leave', 'left_at', 'stop', 'target')


class PositionRepository:
    def __init__(self, repository):
        self.repository = repository

    @contextmanager
    def _connection(self, owner):
        if not isinstance(owner, str) or not re.fullmatch('[0-9a-f]{64}', owner):
            raise PositionError('Persistent position owner is unavailable')
        if not self.repository.configured:
            raise PositionError('Persistent database is not configured; positions are unavailable')
        with self.repository.connect() as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
                    role = cur.fetchone()
                    if not role or role[0] != 'quant_app_runtime' or role[1] or role[2]:
                        raise PositionError('Positions require the restricted quant_app_runtime database role')
                    cur.execute("SELECT set_config('app.position_owner',%s,true)", (owner,))
                    cur.execute("SET LOCAL statement_timeout='5s'")
                    cur.execute("SET LOCAL lock_timeout='3s'")
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def list_open(self, owner):
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {','.join(COLUMNS)} FROM equity_operations.positions WHERE owner_id=%s AND closed_at IS NULL ORDER BY recorded_at,position_id", (owner,))
                return [dict(zip(COLUMNS, row)) for row in cur.fetchall()]

    def list_closed(self, owner):
        columns = (*COLUMNS, 'owner_id')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {','.join(columns)} FROM equity_operations.positions WHERE owner_id=%s AND closed_at IS NOT NULL ORDER BY closed_at DESC,position_id", (owner,))
                rows = [dict(zip(columns, row)) for row in cur.fetchall()]
        with localcontext() as ctx:
            ctx.prec = 50
            for row in rows:
                # Whole elapsed 24-hour days, independent of database session timezone.
                row['holding_days'] = (row['closed_at'].astimezone(timezone.utc)
                                       - row['recorded_at'].astimezone(timezone.utc)).days
                row.update(pnl=None, r_multiple=None, outcome='Unpriced')
                if row['exit_price'] is None:
                    continue  # Existing close() allows an unknown exit. Never invent one.
                entry = money(row['entry_price'], 'Entry')
                risk = entry - money(row['stop_price'], 'Stop')
                if risk <= 0:
                    raise PositionError('Closed position has invalid initial risk; R cannot be calculated')
                change = money(row['exit_price'], 'Exit') - entry
                row['pnl'] = change * Decimal(row['quantity'])
                row['r_multiple'] = (change / risk).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
                row['outcome'] = 'Win' if row['pnl'] > 0 else 'Loss' if row['pnl'] < 0 else 'Breakeven'
        return rows

    def record(self, owner, request_id, *, ticker, sector, entry, stop, target, quantity, confirmed):
        if confirmed is not True:
            raise PositionError('Confirm that the entry and quantity describe a position you actually hold')
        request_id = str(uuid.UUID(str(request_id)))
        values = validate_position(ticker, sector, entry, stop, target, quantity)
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                # Serialize double clicks and competing browser tabs for this owner.
                cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('positions:'+owner,))
                cur.execute('SELECT ticker,sector,entry_price,stop_price,target_price,quantity FROM equity_operations.positions WHERE owner_id=%s AND position_id=%s', (owner, request_id))
                prior = cur.fetchone()
                if prior:
                    if tuple(prior) != values:
                        raise PositionError('This request was already stored with different values; refresh before retrying')
                    return request_id, False
                cur.execute('SELECT 1 FROM equity_operations.positions WHERE owner_id=%s AND ticker=%s AND closed_at IS NULL', (owner, values[0]))
                if cur.fetchone():
                    raise PositionError('An open position already exists for this ticker. Scale-ins are not supported by this journal')
                cur.execute('''INSERT INTO equity_operations.positions
                    (position_id,owner_id,ticker,sector,entry_price,stop_price,target_price,quantity)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', (request_id, owner, *values))
                return request_id, True

    def close(self, owner, position_id, *, exit_price=None, confirmed=False):
        if confirmed is not True:
            raise PositionError('Confirm that the entire position has been exited')
        position_id = str(uuid.UUID(str(position_id)))
        price = None if exit_price is None else money(exit_price, 'Exit price')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT closed_at,exit_price FROM equity_operations.positions WHERE owner_id=%s AND position_id=%s FOR UPDATE', (owner, position_id))
                prior = cur.fetchone()
                if not prior:
                    raise PositionError('Position not found for this account')
                if prior[0] is not None:
                    if prior[1] != price:
                        raise PositionError('Position is already closed with different exit details')
                    return False
                cur.execute('UPDATE equity_operations.positions SET closed_at=clock_timestamp(),exit_price=%s WHERE owner_id=%s AND position_id=%s AND closed_at IS NULL', (price, owner, position_id))
                return True

    def notes(self, owner):
        """{symbol: the owner's notes on it, newest first}."""
        columns = ('ticker', 'saved_at', 'reason', 'must_hold', 'look_again', 'answers')
        out = {}
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {','.join(columns)} FROM equity_operations.holding_notes WHERE owner_id=%s ORDER BY ticker,saved_at DESC", (owner,))
                for row in cur.fetchall():
                    out.setdefault(row[0], []).append(dict(zip(columns, row)))
        return out

    def add_note(self, owner, ticker, *, reason, must_hold, look_again, answers):
        """Store a note. An earlier one is never changed: the first reason can always be read again."""
        ticker, reason, must_hold = (str(v or '').strip() for v in (ticker, reason, must_hold))
        if not re.fullmatch(r'[A-Z0-9&.\-]{1,32}', ticker):
            raise PositionError('Enter a valid equity trading symbol')
        if not reason or not must_hold:
            raise PositionError('Write both: why you buy it, and what must stay true')
        answers = {k: str(v).strip() for k, v in answers.items() if str(v or '').strip()}
        if max(map(len, (reason, must_hold, *answers.values()))) > 2000:
            raise PositionError('Keep each answer under 2,000 characters')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO equity_operations.holding_notes(owner_id,ticker,reason,must_hold,look_again,answers) VALUES (%s,%s,%s,%s,%s,%s::jsonb)',
                            (owner, ticker, reason, must_hold, look_again, json.dumps(answers, ensure_ascii=False)))

    def watchlist(self, owner):
        """The owner's symbols, oldest first."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT ticker FROM equity_operations.watchlist WHERE owner_id=%s ORDER BY added_at,ticker', (owner,))
                return [row[0] for row in cur.fetchall()]

    def watch(self, owner, ticker, *, wanted):
        """Add a symbol to the list, or take it off; doing it twice changes nothing."""
        ticker = str(ticker or '').strip().upper()
        if not re.fullmatch(r'[A-Z0-9&.\-]{1,32}', ticker):
            raise PositionError('Enter a valid equity trading symbol')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO equity_operations.watchlist(owner_id,ticker) VALUES (%s,%s) ON CONFLICT DO NOTHING' if wanted
                            else 'DELETE FROM equity_operations.watchlist WHERE owner_id=%s AND ticker=%s', (owner, ticker))

    def alerts(self, owner):
        """The owner's price alerts, the waiting ones first, then the newest told."""
        columns = ('alert_id', 'ticker', 'above', 'level', 'made_at', 'told_at', 'told_price')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {','.join(columns)} FROM equity_operations.price_alerts WHERE owner_id=%s ORDER BY told_at DESC NULLS FIRST,ticker,level LIMIT 200", (owner,))
                return [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]

    def add_alert(self, owner, ticker, *, level, last):
        """Store "tell me when it reaches `level`"; the side follows from the price now. False when the same one waits already."""
        ticker = str(ticker or '').strip().upper()
        if not re.fullmatch(r'[A-Z0-9&.\-]{1,32}', ticker):
            raise PositionError('Enter a valid equity trading symbol')
        level, last = money(level, 'Price'), money(last, 'Price now')
        if level != level.quantize(Decimal('.01')):
            raise PositionError('A price has at most two decimals')
        if level == last:
            raise PositionError('It stands at that price now: choose a higher or a lower one')
        if not Decimal('0.5') <= level / last <= 2:
            raise PositionError('That is less than half or more than twice the price now: is it a slip?')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT count(*) FROM equity_operations.price_alerts WHERE owner_id=%s AND told_at IS NULL', (owner,))
                if cur.fetchone()[0] >= MOST_ALERTS:
                    raise PositionError(f'{MOST_ALERTS} alerts wait already: remove one first')
                cur.execute('INSERT INTO equity_operations.price_alerts(owner_id,ticker,above,level) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING', (owner, ticker, level > last, level))
                return cur.rowcount > 0

    def remove_alert(self, owner, alert_id):
        """Take one off, told or not; doing it twice changes nothing."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('DELETE FROM equity_operations.price_alerts WHERE owner_id=%s AND alert_id=%s', (owner, str(alert_id)))

    def practice(self, owner):
        """The owner's practice trades, the open ones first, then the newest ended."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {','.join(PRACTICE)} FROM equity_operations.practice_trades WHERE owner_id=%s ORDER BY left_at DESC NULLS FIRST,entered_at DESC LIMIT 2000", (owner,))
                return [dict(zip(PRACTICE, row, strict=True)) for row in cur.fetchall()]

    def begin_practice(self, owner, **trade):
        """Store the beginning of one; the database checks that its fields fit its kind."""
        fields = ('kind', 'label', 'instrument_key', 'bought_first', 'units', 'entry', 'behind_key', 'expiry', 'strike', 'is_call', 'stop', 'target')
        if set(trade) != set(fields):
            raise PositionError('The practice trade is not complete')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute(f"INSERT INTO equity_operations.practice_trades(owner_id,{','.join(fields)}) VALUES (%s{',%s' * len(fields)})", (owner, *(trade[f] for f in fields)))

    def end_practice(self, owner, trade_id, *, leave):
        """End an open one at a price; False when it has ended already."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('UPDATE equity_operations.practice_trades SET leave=%s,left_at=clock_timestamp() WHERE owner_id=%s AND trade_id=%s AND left_at IS NULL', (leave, owner, str(trade_id)))
                return cur.rowcount > 0

    def choices(self, owner):
        """The owner's stored money and limits; {} when none are stored."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT choices FROM equity_operations.choices WHERE owner_id=%s', (owner,))
                row = cur.fetchone()
                return dict(row[0]) if row else {}

    def keep_choices(self, owner, choices):
        """Store them in place of the earlier ones."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO equity_operations.choices(owner_id,choices) VALUES (%s,%s::jsonb) '
                            'ON CONFLICT (owner_id) DO UPDATE SET choices=excluded.choices,saved_at=clock_timestamp()', (owner, json.dumps(choices, allow_nan=False)))

    def day_results(self, owner, since):
        """{day: what the owner typed for trades outside this journal} from `since` on."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT day,amount FROM equity_operations.day_results WHERE owner_id=%s AND day>=%s ORDER BY day', (owner, since))
                return dict(cur.fetchall())

    def keep_day_result(self, owner, day, amount):
        """Store the result of one day (a loss is negative) in place of an earlier figure for it."""
        size = money(abs(amount), 'Result', positive=False)
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO equity_operations.day_results(owner_id,day,amount) VALUES (%s,%s,%s) '
                            'ON CONFLICT (owner_id,day) DO UPDATE SET amount=excluded.amount,saved_at=clock_timestamp()', (owner, day, -size if amount < 0 else size))

    def own_rules(self, owner):
        """The rules the owner has set himself, the newest first, each with its "answers": {trade_id: True, False or None for "did not apply"}."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT rule_id,words,begun_at,ended_at FROM equity_operations.own_rules WHERE owner_id=%s ORDER BY begun_at DESC LIMIT 100', (owner,))
                rules = [dict(zip(('rule_id', 'words', 'begun_at', 'ended_at'), row, strict=True)) | {'answers': {}} for row in cur.fetchall()]
                cur.execute('SELECT rule_id,trade_id,kept FROM equity_operations.own_rule_answers WHERE owner_id=%s', (owner,))
                given = cur.fetchall()
        known = {rule['rule_id']: rule['answers'] for rule in rules}
        for rule_id, trade_id, kept in given:
            if rule_id in known:
                known[rule_id][trade_id] = kept
        return rules

    def begin_rule(self, owner, words):
        """Set one in the owner's own words; its time begins now."""
        words = ' '.join(str(words or '').split())
        if not 5 <= len(words) <= 200:
            raise PositionError('Write the rule in 5 to 200 characters')
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO equity_operations.own_rules(owner_id,words) VALUES (%s,%s)', (owner, words))

    def end_rule(self, owner, rule_id):
        """End one before its time; False when it has ended already."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('UPDATE equity_operations.own_rules SET ended_at=clock_timestamp() WHERE owner_id=%s AND rule_id=%s AND ended_at IS NULL', (owner, str(rule_id)))
                return cur.rowcount > 0

    def answer_rule(self, owner, rule_id, trade_id, kept):
        """Store whether a practice trade kept to it (None: it did not apply), in place of an earlier answer."""
        with self._connection(owner) as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO equity_operations.own_rule_answers(owner_id,rule_id,trade_id,kept) VALUES (%s,%s,%s,%s) '
                            'ON CONFLICT (rule_id,trade_id) DO UPDATE SET kept=excluded.kept,answered_at=clock_timestamp()', (owner, str(rule_id), str(trade_id), kept))
