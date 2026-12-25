"""Temporary: why the old delivery file does not come."""
import time
import exchange_probe as ep
op = ep.make_opener(); print("PROBE home", ep.fetch(op, ep.NSE_HOME).get("status"))
for host in ("nsearchives.nseindia.com", "archives.nseindia.com", "nsearchives.nseindia.in"):
    for d in ("01082011", "12062012", "13062012", "05032013", "10062014", "07072015", "10062016", "31122019", "10092024"):
        t = time.time(); r = ep.fetch(op, f"https://{host}/archives/equities/mto/MTO_{d}.DAT", referer=ep.NSE_HOME, keep_body=True)
        print("PROBE", host, d, r.get("status"), r.get("error"), r.get("redirect_to"), r["bytes"], round(time.time()-t,1), r.get("body", b"")[330:480]); time.sleep(1)
