"""Count-only probe of Upstox Plus expired NIFTY contracts: depth and coverage, never prices.

Step 1 of the sealed expired-data archive (GUIDE 7 Dec 2026, option A). The data it touches
is 2025/2026, the frozen F&O holdout, so the probe prints only dates and counts: how many
expiries the provider lists, and for the oldest and newest one how many option/future
contracts exist and how many 1-minute bars one mid-strike call has on its expiry day.
No candle value is printed, kept or written. Exit 0 = counts printed; 1 = fixed error code.
"""
import json
import os
import re
from datetime import date
from urllib.parse import quote

import requests

from download_nifty_history import HistoryError
from nifty_futures_history import KEY, Reader

KEY_PATTERN = r'NSE_FO\|[A-Za-z0-9]+\|\d{2}-\d{2}-\d{4}'


class ProbeReader(Reader):
    """Reader's bounded, retrying GET (401/403 = AUTH_OR_PLUS_ENTITLEMENT_REQUIRED) with count-only calls."""

    def expiries(self):
        """Sorted expiry dates the provider lists for NIFTY (ISO strings only)."""
        data = self._get('/expiries', {'instrument_key': KEY}).get('data')
        if not isinstance(data, list) or not all(isinstance(d, str) for d in data):
            raise HistoryError('INVALID_EXPIRIES')
        try:
            return sorted({date.fromisoformat(d) for d in data})
        except ValueError:
            raise HistoryError('INVALID_EXPIRIES') from None

    def contracts(self, kind, expiry):
        """The provider's expired option/future contracts of NIFTY for one expiry, identity-checked:
        underlying, expiry, NSE_FO segment, type (CE/PE or FUT) and the key's own date suffix."""
        data = self._get(f'/{kind}/contract', {'instrument_key': KEY, 'expiry_date': str(expiry)}).get('data')
        types = {'option': ('CE', 'PE'), 'future': ('FUT',)}[kind]
        suffix = expiry.strftime('%d-%m-%Y')
        if not isinstance(data, list) or not all(
                isinstance(c, dict) and c.get('underlying_key') == KEY and c.get('expiry') == str(expiry)
                and c.get('segment') == 'NSE_FO' and c.get('instrument_type') in types
                and isinstance(c.get('instrument_key'), str) and re.fullmatch(KEY_PATTERN, c['instrument_key'])
                and c['instrument_key'].rsplit('|', 1)[1] == suffix
                for c in data):
            raise HistoryError('CONTRACT_IDENTITY_UNVERIFIED')
        return data

    def bar_count(self, key, day):
        """Number of 1-minute candles for one expired key on one day; the values are discarded."""
        data = self._get(f'/historical-candle/{quote(key, safe="")}/1minute/{day}/{day}').get('data')
        rows = data.get('candles') if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise HistoryError('INVALID_CANDLES')
        return len(rows)


def futures(reader, day):
    """(count, error code): weekly expiries have no future, and the provider may answer that with an error."""
    try:
        return len(reader.contracts('future', day)), None
    except HistoryError as error:
        return None, str(error)


def probe(reader):
    """Counts for the oldest and newest listed expiry; expiry-day 1-minute bar counts of five calls
    spread across the strike list (no price is needed to pick them, and none is printed)."""
    days = reader.expiries()
    if not days:
        raise HistoryError('NO_EXPIRIES_LISTED')
    report = dict(status='PROBE_COUNTS_ONLY', underlying=KEY, expiries_listed=len(days),
                  oldest=str(days[0]), newest=str(days[-1]), prices_printed=False)
    for label, day in (('oldest_expiry', days[0]), ('newest_expiry', days[-1])):
        options = reader.contracts('option', day)
        calls = sorted((c for c in options if c.get('instrument_type') == 'CE'
                        and isinstance(c.get('strike_price'), (int, float))), key=lambda c: c['strike_price'])
        picks = sorted({round(q * (len(calls) - 1)) for q in (0, .25, .5, .75, 1)}) if calls else []
        bars = [reader.bar_count(calls[i]['instrument_key'], day) for i in picks]
        count, error = futures(reader, day)
        report[label] = dict(expiry=str(day), option_contracts=len(options), calls=len(calls),
                             future_contracts=count, future_error=error, sampled_calls=len(bars),
                             expiry_day_1min_bars_min=min(bars) if bars else None,
                             expiry_day_1min_bars_max=max(bars) if bars else None)
    return report


def main():
    """Needs PROBE_CONFIRMED=true and UPSTOX_ANALYTICS_TOKEN; prints one JSON line."""
    try:
        if os.environ.get('PROBE_CONFIRMED') != 'true':
            raise HistoryError('CONFIRMATION_REQUIRED')
        with requests.Session() as session:
            print(json.dumps(probe(ProbeReader(os.environ.get('UPSTOX_ANALYTICS_TOKEN', ''), session))))
        return 0
    except HistoryError as error:
        print(json.dumps({'status': 'BLOCKED', 'code': str(error)}))
        return 1
    except Exception as error:  # never a traceback that could echo response text
        print(json.dumps({'status': 'BLOCKED', 'code': 'UNEXPECTED_' + type(error).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
