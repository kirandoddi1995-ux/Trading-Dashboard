"""Read-only (side branch only): can the contents of the two doubtful files be read? Counts only."""
import datetime as dt
import io
import sys
import zipfile

import exchange_probe as ep
import nse_fundamental_load as nse
import option_range as om
import results_hold as rh

if sys.argv[1] == "0":
    get = nse.make_get(ep.make_opener())
    for day in (dt.date(2016, 3, 3), dt.date(2024, 1, 23)):
        for turn in range(3):
            code, body = get(rh.ARCHIVE + "historical/" + rh.FUTURES[0].format(year=day.year, month=f"{day:%b}".upper(), day=f"{day:%d%b%Y}".upper()))
            try:
                with zipfile.ZipFile(io.BytesIO(body)) as z:
                    note = f"read {len(z.read(z.namelist()[0]))} of {z.infolist()[0].file_size}"
            except (zipfile.BadZipFile, UnicodeError) as exc:
                note = f"bad: {exc}"
            print("FILE", day, code, len(body), note, flush=True)
        try:
            print("ROWS", day, len(om.day_figures(rh._file(get, *rh.FUTURES, day), day)), flush=True)
        except RuntimeError as exc:
            print("ERROR", day, exc, flush=True)
    code, body = get(rh.ARCHIVE + "fo/BhavCopy_NSE_FO_0_0_0_20240123_F_0000.csv.zip")
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        import csv
        rows = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig"))))
    print("ROWS new layout 2024-01-23", len(om.day_figures(rows, dt.date(2024, 1, 23))), flush=True)
