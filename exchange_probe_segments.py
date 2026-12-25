"""Temporary: field details of the ETF, IPO and currency lists."""
import collections, csv, io, json, zipfile
import exchange_probe as ep
import nse_fundamental_load as nse
get = nse.make_get(ep.make_opener())
A, B = "https://www.nseindia.in/api/", "https://nsearchives.nseindia.com/"
p = lambda *a: print("PROBE", *a)
j = json.loads(get(A + "etf")[1])
p("etf", {k: j[k] for k in j if k != "data"}); 
for s in ("NIFTYBEES", "LIQUIDBEES", "MON100", "MAFANG", "CPSEETF"):
    p(s, next(({k: r[k] for k in ("assets", "ltP", "nav", "per", "prevClose", "perChange30d", "perChange365d", "trdVal", "series")} for r in j["data"] if r["symbol"] == s), None))
p("assets", collections.Counter(type(r.get("nav")).__name__ + ("-" if r.get("nav") in ("-", "", None) else "") for r in j["data"]), len({r["symbol"] for r in j["data"]}), collections.Counter(r["series"] for r in j["data"]), [r["perChange365d"] for r in j["data"] if isinstance(r["perChange365d"], str)][:5], [r["trdVal"] for r in j["data"]][-3:])
p("upcoming", json.loads(get(A + "all-upcoming-issues?category=ipo")[1])[2:])
past = json.loads(get(A + "public-past-issues")[1])
p("past", collections.Counter(r["securityType"] for r in past), [r for r in past if r["listingDate"] != "-"][:4], [r for r in past if r["securityType"] != "Equity"][:2], sorted({r["ipoStartDate"][-4:] for r in past}))
for s in ("SDE", "SUPREET"):
    d = json.loads(get(A + f"ipo-detail?symbol={s}&series=EQ")[1])
    p(s, json.dumps({k: d.get(k) for k in ("metaInfo", "bidDetails", "activeCat")})[:2500])
    p(s, "info", json.dumps(d.get("issueInfo"))[:1500])
z = zipfile.ZipFile(io.BytesIO(get(B + "archives/cd/bhav/BhavCopy_NSE_CD_0_0_0_20261224_F_0000.csv.zip")[1]))
rows = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode())))
for s in ("USDINR", "EURINR", "GBPINR", "JPYINR", "EURUSD", "GBPUSD", "USDJPY"):
    f = sorted((r for r in rows if r["FinInstrmTp"] == "CDF" and r["TckrSymb"] == s), key=lambda r: r["XpryDt"])
    p(s, len(f), [{k: r[k] for k in ("XpryDt", "ClsPric", "PrvsClsgPric", "UndrlygPric", "SttlmPric", "OpnIntrst", "TtlTradgVol", "TtlTrfVal")} for r in f if float(r["OpnIntrst"]) > 0][:3])
z = zipfile.ZipFile(io.BytesIO(get(B + "content/com/BhavCopy_NSE_CO_0_0_0_20261224_F_0000.csv.zip")[1]))
rows = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode())))
p("CO", collections.Counter((r["FinInstrmTp"], r["TckrSymb"]) for r in rows if float(r["TtlTradgVol"]) > 0).most_common(20))
