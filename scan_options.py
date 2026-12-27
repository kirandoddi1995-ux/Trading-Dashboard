"""Read-only scan (side branch only): the four faulty F&O files (status, size, first bytes, is the new layout there) and every weekend session from 2012 to 2024. Counts only, no price."""
import datetime as dt
import io
import sys
import time
import zipfile

import exchange_probe as ep
import nse_fundamental_load as nse
import option_range as om
import results_hold as rh

get = nse.make_get(ep.make_opener())
part, parts = int(sys.argv[1]), 3
if part == 0:
    for day in [dt.date(2013, 10, 9), dt.date(2021, 3, 30), dt.date(2016, 3, 3), dt.date(2024, 1, 23), dt.date(2024, 1, 24)]:
        old = f"historical/DERIVATIVES/{day.year}/{day:%b}".upper().replace("HISTORICAL", "historical") + f"/fo{day:%d%b%Y}bhav.csv".upper().replace("FO", "fo", 1).replace("BHAV.CSV", "bhav.csv")
        for name in (old + ".zip", old, f"fo/BhavCopy_NSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"):
            for turn in range(2):
                code, body = get(rh.ARCHIVE + name)
                note = ""
                if code == 200:
                    note = f"bytes={len(body)} first={body[:4]!r} ends_with_directory={b'PK' + bytes([5, 6]) in body[-200:]}"
                    try:
                        note += f" names={zipfile.ZipFile(io.BytesIO(body)).namelist()}"
                    except zipfile.BadZipFile as exc:
                        note += f" bad={exc}"
                print("FILE", day, name.rsplit("/", 1)[1], code, note, flush=True)
                if code != 200:
                    break
                time.sleep(3)
days = [dt.date(2012, 9, 1) + dt.timedelta(days=n) for n in range((dt.date(2024, 12, 31) - dt.date(2012, 9, 1)).days + 1)]
days = [d for d in days if d.weekday() > 4]
size = len(days) // parts + 1
for day in days[part * size:(part + 1) * size]:
    try:
        if rh._file(get, "EQUITIES/{year}/{month}/cm{day}bhav.csv.zip", "cm/BhavCopy_NSE_CM_0_0_0_", day) is None:
            continue
        rows = rh._file(get, *rh.FUTURES, day)
        print("WEEKEND", day, "no F&O file" if rows is None else len(om.day_figures(rows, day)), flush=True)
    except RuntimeError as exc:
        print("ERROR", day, exc, flush=True)
print("DONE", flush=True)
