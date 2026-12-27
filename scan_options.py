"""Read-only scan (side branch only): every weekday's F&O file from October 2013 to December 2024 through option_range.day_figures. Prints the days that are missing although shares traded, and every error; counts only, no price."""
import datetime as dt
import sys
import time

import exchange_probe as ep
import nse_fundamental_load as nse
import option_range as om
import results_hold as rh

get = nse.make_get(ep.make_opener())
part, parts = int(sys.argv[1]), 3
days = [dt.date(2013, 10, 9) + dt.timedelta(days=n) for n in range((dt.date(2024, 12, 31) - dt.date(2013, 10, 9)).days + 1)]
days = [d for d in days if d.weekday() < 5]
size = len(days) // parts + 1
began, read, year = time.time(), 0, None
for day in days[part * size:(part + 1) * size]:
    if day.year != year:
        year = day.year
        print("YEAR", year, read, round(time.time() - began), flush=True)
    try:
        rows = rh._file(get, *rh.FUTURES, day)
        if rows is None:
            if rh._file(get, "EQUITIES/{year}/{month}/cm{day}bhav.csv.zip", "cm/BhavCopy_NSE_CM_0_0_0_", day) is not None:
                print("MISSING", day, flush=True)
            continue
        read += 1
        if len(om.day_figures(rows, day)) < 60:
            print("FEW", day, len(om.day_figures(rows, day)), flush=True)
    except RuntimeError as exc:
        print("ERROR", day, exc, flush=True)
print("DONE", read, round(time.time() - began), flush=True)
