"""Temporary: does the month model's reader read each layout."""
import datetime as dt
import exchange_probe as ep, nse_fundamental_load as nse, month_model as mm
get = nse.make_get(ep.make_opener())
for d in ((2011,8,1),(2011,9,1),(2011,9,12),(2012,6,12),(2012,6,13),(2013,3,5),(2015,7,7),(2017,7,7),(2019,12,31),(2020,1,1),(2022,5,5),(2024,6,28),(2024,7,1),(2025,3,7)):
    try:
        r = mm.day_rows(get, dt.date(*d)); print("PROBE", d, len(r), r["share"].notna().sum(), round(r["share"].median(),3), r["value"].median(), r["isin"].nunique())
    except Exception as e: print("PROBE", d, repr(e)[:150])
