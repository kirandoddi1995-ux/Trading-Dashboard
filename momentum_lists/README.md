# Frozen momentum lists (PREREG4)

One file per cut-off: `<YYYY-MM-DD>.json` = the `rank` report of `momentum_list.py` for that cut-off, exactly as
the run printed it, with the F1 result added by the `f1` run. Committed through a reviewed change; never edited
afterwards. The monthly `f2` run reads the latest file with an F1 PASS that is in force for the month.
