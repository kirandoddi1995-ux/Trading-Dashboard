"""The form of the files behind the new list. Tags, words and counts; persons are not printed."""
import collections
import json
import re

import exchange_extras as ex
import exchange_probe as ep
import nse_fundamental_load as nse

get = nse.make_get(ep.make_opener())
s, body = get(f"{ex.API}corporates-pit-gg?index=equities&from_date=21-12-2026&to_date=27-12-2026")
rows = json.loads(body, strict=False)["data"]
print("address", {k: v for k, v in rows[0].items() if k in ("xmlFileName", "ixbrl")})
HIDE = re.compile(r"NameOf|Permanent|Director(?:Identification)|Address|Signat|Place|Notes|Remark|Contact|IdentificationNumberOf", re.I)
words, tags, seen = collections.defaultdict(collections.Counter), collections.Counter(), 0
for n, r in enumerate(rows[:70]):
    u = str(r["xmlFileName"]).replace("nseindia.in", "nseindia.com")
    s, b = get(u if u.startswith("http") else "https://nsearchives.nseindia.com/corporate/xbrl/" + u)
    if s != 200:
        print("file", s, u[-60:])
        continue
    seen += 1
    t = b.decode("utf-8", "replace")
    if n == 0:
        print(HIDE.sub("(x)", t[:600]))
        print("contexts", re.findall(r'<xbrli:context id="[^"]+">.*?</xbrli:context>', t, re.S)[:4])
    for tag, attrs, value in re.findall(r"<([\w-]+:\w+)([^>]*)>([^<]*)</\1>", t):
        if "contextRef" not in attrs:
            continue
        tags[tag] += 1
        if not HIDE.search(tag):
            words[tag][value.strip()[:60]] += 1
print("files", seen, "tags", len(tags))
for tag, n in tags.most_common(70):
    print(n, tag, "(hidden)" if HIDE.search(tag) else words[tag].most_common(12))
