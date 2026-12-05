# Frozen momentum lists (PREREG4)

One file per cut-off: `<YYYY-MM-DD>.json` = the `rank` report of `momentum_list.py` for that cut-off, exactly as
the run printed it, with the F1 result added by the `f1` run (PREREG4 v1.2: from NSE's announcement, then confirmed
or replaced by NSE's file from C + 31 days; a different list replaces a recorded result only with `--replace`, the
old one kept in `f1_history`). Committed through a reviewed change; never edited by hand. The monthly `f2` run reads the latest file with an F1 PASS that is in force for the month.

The live app's Momentum List page (deployed from the `release` branch) reads these files from this folder on
`main` (momentum_paper.REPORTS_URL, raw.githubusercontent.com, cached 1 h): a merge to main shows on the page within
about an hour. A later review's file missing = "not committed yet"; the first review's file missing (folder
moved or renamed, branch renamed, repository private) is an error on the page. Keep this folder and its name.
