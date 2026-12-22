"""Throwaway read-only probe: structure of NSE Clearing's daily SPAN file and the exposure-margin files. No secret, no write."""
import io, re, time, urllib.request, zipfile, collections
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
B = "https://nsearchives.nseindia.com/"
def get(p):
    try:
        with urllib.request.urlopen(urllib.request.Request(B + p, headers=UA), timeout=60) as r:
            return r.status, r.read()
    except Exception as e:
        return getattr(e, "code", type(e).__name__), b""
for p in ("archives/nsccl/span/nsccl.20261222.s.zip", "archives/nsccl/span/nsccl.20261222.i5.zip", "archives/exp_lim/ael_22122026.csv", "archives/nsccl/exp_lim/ael_22122026.csv", "content/fo/F_AEL_OPT_CONTRACTS_22122026.csv.gz", "archives/nsccl/volt/FOVOLT_22122026.csv"):
    t = time.time(); code, raw = get(p); print("##", p, code, len(raw), round(time.time() - t, 1))
    if p.endswith(".csv") and raw: print(raw[:900].decode("utf-8", "replace"))
    if p.endswith("s.zip") and raw:
        z = zipfile.ZipFile(io.BytesIO(raw)); print(z.namelist(), [i.file_size for i in z.infolist()])
        x = z.read(z.namelist()[0]).decode("utf-8", "replace")
        print(x[:3500]); print("TAGS", collections.Counter(re.findall(r"<([A-Za-z]+)[ >]", x)).most_common(90))
        for name in ("NIFTY", "RELIANCE"):
            for kind in ("futPf", "oopPf", "ooePf", "phyPf", "ccDef", "oofPf"):
                m = re.search(rf"<{kind}>(?:(?!</{kind}>).)*?<(?:pfCode|cc)>{name}</(?:pfCode|cc)>", x, re.S)
                if m: print("@@", name, kind, x[m.start():m.start() + 2600])
