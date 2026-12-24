"""Fundamentals page: ratios, yearly trends, same-industry percentiles and context flags from the stored annual filings (`quant_app.fundamental_filings`).
Research display only: no orders, no Buy label, nothing scored. The figures are the provider's, as published, in INR crore.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything. It reads the database through the
app's restricted runtime role in a READ ONLY transaction (fundamentals_view.read_filings); the connection string is never shown or put in a widget."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Fundamentals")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import fundamentals_view as fv  # noqa: E402
import intraday_view as iv  # noqa: E402
import nse_industry  # noqa: E402
import page_stocks  # noqa: E402
import swing_setups as setups  # noqa: E402
from production_repository import ProductionRepository, RepositoryUnavailable  # noqa: E402

LOGGER = logging.getLogger("fundamentals_page")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown."""
    for name in names:
        value = os.environ.get(name)
        if not value:
            try:
                value = st.secrets.get(name, "")
            except Exception:
                value = ""
        if value:
            return str(value)
    return ""


@st.cache_resource(show_spinner=False)
def _repository(url: str) -> ProductionRepository:
    """One repository for the process, restricted-role and schema checks on (the same settings as the app's own)."""
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


@st.cache_data(ttl=900, show_spinner=False)
def _filings(_repo: ProductionRepository, identity: str) -> list:
    """All annual filing rows, kept for 15 minutes. `identity` (a one-way tag of the database URL) is the cache key, so pointing the app at another database never serves the old one's rows."""
    return fv.read_filings(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _pledges(_repo: ProductionRepository, identity: str) -> list:
    """All stored shareholding snapshots, cached like `_filings`."""
    return fv.read_pledges(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _ex_dates(_repo: ProductionRepository, identity: str) -> list:
    """NSE's ex-dates, cached like `_filings`."""
    return fv.read_ex_dates(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _quarters(_repo: ProductionRepository, identity: str) -> tuple:
    """(the screen of newest quarters, all stored rows): worked out once for every viewer."""
    rows = fv.read_quarters(_repo)
    return fv.quarter_screen(rows, dt.datetime.now(dt.timezone.utc), _financial()), rows


def _financial() -> set:
    """Banks, lenders and insurers: their interest is business, so an operating margin says nothing."""
    return {s for s, m in nse_industry.members().items() if m["industry"] == "Financial Services"}


def _named(symbol: str) -> str:
    """A company as the choice boxes show it."""
    return f"{symbol}: {nse_industry.members().get(symbol, {}).get('name', '')}".rstrip(": ")


def _show_quarters() -> None:
    """Every company's newest quarter, then one company's stored quarters. A failed read is said here and takes nothing else down."""
    try:
        table, stored = _quarters(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
    except Exception as exc:
        LOGGER.exception("quarterly read failed")
        st.error(f"The quarterly results could not be read ({type(exc).__name__}). See the server log.")
        return
    if table.empty:
        st.info("No quarterly results are stored yet.")
        return
    st.caption(f"The newest quarter on file of {len(table)} companies, by name, in INR crore: a description, not a ranking. From NSE's filings, consolidated where the company files it. 'revenue' is a bank's total income and an insurer's net premium. "
               "A change on a loss has no %: 'turned' says what happened. Profit can hold one-off items. 'growth faster by' is this quarter's growth on the year less the growth a quarter earlier, in points: it says nothing about what the market expected.")
    st.dataframe(table.round(2), width="stretch")
    pick = st.selectbox("Company (quarters)", list(table.index), format_func=_named)
    history = fv.quarter_history(stored, pick, dt.datetime.now(dt.timezone.utc), pick in _financial())
    st.bar_chart(history[["revenue", "net profit"]].iloc[::-1], stack=False)
    st.dataframe(history.drop(columns="basis").T, width="stretch")
    st.caption(f"{history['basis'].iloc[0].capitalize()} figures. The filings read here begin with the quarter to March 2025, so changes on a year ago begin with March 2026.")


def _show_banks(filed: list) -> None:
    """Banks, lenders and other finance companies on their own ratios; prices in one request on a click."""
    names = sorted({str(r["symbol"]) for r in filed})
    if not names:
        st.info("No bank or lender has a yearly statement stored yet.")
        return
    members, today = page_stocks.members(_secret("DATABASE_URL")), dt.datetime.now(IST).date().isoformat()
    key = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
    if key and st.button(f"Read last prices of these {len(names)} from Upstox (one request)", key="bank_prices"):
        answer = iv.fetch(key, {s: "NSE_EQ|" + members[s]["isin"] for s in names if s in members})
        if "error" in answer:
            st.session_state.pop("bank_closes", None)
            st.error(f"The prices could not be read ({answer['error']}).")
        else:
            st.session_state["bank_closes"] = (today, {s: q.get("last_price") for s, q in answer["quotes"].items()})
    kept = st.session_state.get("bank_closes")
    table = fv.bank_table(filed, kept[1] if kept and kept[0] == today and ex_dates is not None else None, dt.datetime.now(dt.timezone.utc), ex_dates or (), dt.date.fromisoformat(today))
    st.caption(f"The latest year of {len(table)} finance companies from NSE's filings, in INR crore, by kind and name: a description, not a ranking. Debt and margins mean something else here than for a factory, so these companies have their own table. "
               "Where a bank's group figures leave out bad loans or core capital they come from the bank's own file of the same year, when there is one (named under 'from the bank alone'). 'other finance' are brokers, fund houses and exchanges: interest figures are left blank. Insurers are not covered.")
    st.dataframe(table.round(2), width="stretch")


def _show_owners(history: dict) -> None:
    """Who owns each company now and what changed, then one company by quarter."""
    if not history:
        st.info("No ownership figures are stored yet.")
        return
    st.caption(f"% of all shares at the newest quarter end on file for {len(history)} companies, by name, with the change in percentage points. From the filed shareholding patterns, about three weeks after the quarter ends. "
               "The groups do not add up to 100: companies, trusts, larger private holders and governments are not shown. 'small shareholders' hold up to 2 lakh rupees of face value each.")
    st.dataframe(fv.owner_screen(history).round(2), width="stretch")
    pick = st.selectbox("Company (ownership)", sorted(history), format_func=_named)
    st.line_chart(history[pick].iloc[::-1])
    st.dataframe(history[pick].T.round(2), width="stretch")


def _show_pledges(history: pd.DataFrame, note: str) -> None:
    """The pledge table with its caption, or `note` when there is nothing to show."""
    if history.empty:
        st.info(note)
        return
    changes = fv.pledge_changes(history)
    st.caption(f"Promoter shares pledged as % of the promoters' own holding, by quarter end, from the filed shareholding patterns: {len(changes)} of {len(history)} companies had a pledge in "
               "at least one stored quarter. Changes are in percentage points. Blank = no figure for that quarter. A description, not a signal.")
    st.dataframe(changes.round(2), width="stretch")


class ScanWindowOpen(Exception):
    """The live collector's session (or scan window) is open: nothing is requested and nothing is kept for that read."""


class NoRecentClose(Exception):
    """Upstox answered but has no close within the last few days for this stock."""


ATTEMPTS = 2


def _blocked(now: dt.datetime) -> bool:
    """True during the NSE session (09:15-15:30 weekdays: covers the collector's own, broader window and any manual or delayed scan) and the nominal scan windows."""
    return fv.in_nse_session(now) or setups.in_scan_window(now)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _close(isin: str, today_iso: str, _token_value: str) -> dict:
    """One stock's last close {"price", "date"}, kept six hours. A failure raises, so a transient error is never cached.
    The guard runs before every attempt, retries included."""
    import time
    import momentum_paper as paper
    today = dt.date.fromisoformat(today_iso)
    load = paper.upstox_loader(_token_value, today=today, days=30, attempts=1)
    for attempt in range(ATTEMPTS):
        if _blocked(dt.datetime.now(IST)):     # re-checked before every request: a read that started earlier must not run into the live scan
            raise ScanWindowOpen()
        try:
            hit = fv.last_close(load("NSE_EQ|" + isin), today)
            break
        except PermissionError:
            raise
        except Exception:
            if attempt + 1 >= ATTEMPTS:
                raise
            time.sleep(1.0)
    if hit is None:
        raise NoRecentClose()
    return {"price": hit[0], "date": hit[1].isoformat()}


def _closes(symbols: tuple, today_iso: str, token_value: str) -> dict:
    """Last closes for `symbols` (NIFTY 500 members only): {"prices", "missing", "failed"}. Each success is cached per stock; failures are not."""
    members = page_stocks.members(_secret("DATABASE_URL"))
    prices, missing, failed = {}, [], []
    for symbol in symbols:
        if symbol not in members:
            missing.append(symbol)
            continue
        try:
            prices[symbol] = _close(members[symbol]["isin"], today_iso, token_value)
        except (PermissionError, ScanWindowOpen):
            raise
        except NoRecentClose:
            failed.append(f"{symbol} (no recent close)")
        except Exception as exc:
            failed.append(f"{symbol} ({type(exc).__name__})")
    return {"prices": prices, "missing": missing, "failed": failed}


st.title("Fundamentals (research)")
st.caption("Annual statements as published (INR crore), point-in-time: a year is used only from the day it was filed. Ratios are descriptive: nothing here is "
           "scored, ranked across unlike companies or a signal. No orders, no Buy label.")

url = _secret("DATABASE_URL")
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured on this server, so no stored filings can be read.")
    st.stop()
try:
    rows = _filings(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
except RepositoryUnavailable as exc:
    st.error(f"The stored filings could not be read: {exc}")
    st.stop()
except Exception as exc:
    LOGGER.exception("fundamentals read failed")
    st.error(f"The stored filings could not be read ({type(exc).__name__}). See the server log.")
    st.stop()
pledges, pledge_note, owned = pd.DataFrame(), "No pledge figures are stored yet.", {}
try:
    holdings = _pledges(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
    pledges, owned = fv.pledge_history(holdings, dt.datetime.now(dt.timezone.utc)), fv.owner_history(holdings, dt.datetime.now(dt.timezone.utc))
except Exception as exc:     # an extra table: its failure must not take the statements down with it
    LOGGER.exception("pledge read failed")
    pledge_note = f"The pledge figures could not be read ({type(exc).__name__}). See the server log."

ex_dates = None
try:
    ex_dates = _ex_dates(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
except Exception as exc:     # without it a P/E after a bonus would be wrong, so prices are not used at all
    LOGGER.exception("bonus and split read failed")
    st.warning(f"Bonuses and splits could not be read ({type(exc).__name__}): valuation columns stay blank.")


def _without_annual() -> None:
    """The tables that need no company's annual statement: banks, pledges, quarters and ownership."""
    st.subheader("Banks and lenders")
    _show_banks(bank_rows)
    st.subheader("Promoter pledge")
    _show_pledges(pledges, pledge_note)
    st.subheader("Quarterly results")
    _show_quarters()
    st.subheader("Ownership")
    _show_owners(owned)


bank_rows = [r for r in rows if r["statement"] == "bank"]
rows = [r for r in rows if r["statement"] != "bank"]
if not rows:
    st.info("No annual filings are stored yet.")
    _without_annual()
    st.stop()

basis = st.radio("Statements", ["consolidated", "standalone"], horizontal=True)
members = nse_industry.members()
symbols = sorted({str(r["symbol"]) for r in rows})
token, today = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"), dt.datetime.now(IST).date().isoformat()
window = _blocked(dt.datetime.now(IST))
batch = symbols[:fv.PRICE_READ_MAX]
if token and window:
    st.info("The live collector shares the Upstox quota, so prices are read only outside the NSE session (before 09:15 or after 15:30 IST, and on weekends).")
elif token and st.button(f"Read last closes from Upstox for {len(batch)} stocks (one request each; cached 6 hours) to fill the valuation columns"):
    with st.spinner("Reading daily prices..."):
        try:
            st.session_state["closes"] = (today, _closes(tuple(batch), today, token))
        except PermissionError:
            st.session_state.pop("closes", None)
            st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
        except ScanWindowOpen:
            st.info("The live scan started while prices were being read, so the read was stopped and nothing was kept. Try again after it ends.")
kept = st.session_state.get("closes")
closes = kept[1] if token and kept and kept[0] == today else {"prices": {}, "missing": [], "failed": []}
if len(symbols) > len(batch):
    st.caption(f"Prices are read for the first {len(batch)} of {len(symbols)} stored stocks (alphabetical) per click, to protect the shared Upstox quota; the rest stay blank.")
if not token:
    st.caption("No Upstox token on this server: valuation columns (P/E, P/B, EV/EBITDA, yields) stay blank.")
for label, names in (("No NIFTY 500 instrument key for", closes["missing"]), ("No usable price for", closes["failed"])):
    if names:
        st.warning(f"{label} {len(names)} stocks: " + ", ".join(names[:20]))

table, skipped = fv.ratio_table(rows, basis, {s: v["price"] for s, v in closes["prices"].items()} if ex_dates is not None else {}, ex_dates=ex_dates or (), until=dt.date.fromisoformat(today))
if ex_dates is None and not table.empty:
    table["eps"] = float("nan")          # a filed EPS may be from before a bonus: blank like the rest
if table.empty:
    st.info(f"No {basis} annual statements are stored.")
    _without_annual()
    st.stop()
table = fv.altman_manufacturers_only(table, members)
peer = fv.peers(table, members)
st.caption(f"{len(table)} companies with {basis} statements" + (f"; none stored for {', '.join(skipped)}" if skipped else "")
           + f". Latest filing read: {max(str(r['period_end']) for r in rows)}."
           + (f" Prices as of {max(v['date'] for v in closes['prices'].values())}." if closes["prices"] else ""))

screen, company, banks, quarterly, owners, pledge = st.tabs(["Screen", "One company", "Banks and lenders", "Quarterly results", "Ownership", "Promoter pledge"])
with screen:
    group = st.selectbox("Ratios", list(fv.GROUPS))
    cols = [c for c in fv.GROUPS[group] if c in table.columns]
    shown = table[["fy_end", "years"] + cols].join(peer[["industry"]]).round(2)
    # eps is the first valuation column and is not comparable across companies, so that group stays in symbol order
    # one industry at a time, never one ranking across unlike companies; EPS (first valuation column) is not comparable, so that group keeps symbol order inside each industry
    by_industry = shown.sort_values("industry", kind="stable", na_position="last")
    ranked = by_industry if group.startswith("Valuation") or not cols else shown.sort_values(["industry", cols[0]], ascending=[True, False], na_position="last", kind="stable")
    st.dataframe(ranked, width="stretch")
    if group.startswith("Valuation"):
        st.caption("Valuation pairs the last close with the last FILED annual year, so it is trailing and can be months stale after a quarter's results. "
                   "Blank where no price was read or the ratio is undefined (for example P/E on a loss). Per-share figures count the new shares of any bonus or split since the results.")
    if "altman_z" in cols:
        st.caption("Altman Z is the original manufacturing formula: it needs a price, is blank for non-manufacturing industries, and uses all reserves (securities premium included) "
                   "because retained earnings are not filed separately, so it can look safer than it is.")
    st.subheader("Percentile inside the same NSE industry")
    st.caption(f"0-100, 100 = best of its industry (lower-is-better ratios are flipped). Needs at least {fv.fr.MIN_PEERS} companies of the industry in the stored set, "
               "and the same latest fiscal year (a company on another year is left blank), so most cells are blank until more companies are loaded. Financial Services are never ranked (banks, NBFCs and insurers are not comparable). "
               "The composite is the plain average of the six quality ratios: a description, not a score to act on.")
    st.dataframe(peer.round(1).sort_values(["industry", "quality_composite"], ascending=[True, False], na_position="last", kind="stable"), width="stretch")
with company:
    symbol = st.selectbox("Company", list(table.index), format_func=lambda s: f"{s}: {members.get(s, {}).get('name', '')}".rstrip(": "))
    latest = table.loc[symbol]
    st.caption(f"Fiscal year ended {latest['fy_end']}; {int(latest['years'])} annual years in an unbroken run. Industry: {peer.loc[symbol, 'industry'] or 'unknown'}.")
    flagged = fv.flags(latest.to_dict())
    if flagged:
        st.warning("Context flags (textbook rules of thumb, not a signal): " + "; ".join(flagged) + ".")
    else:
        st.success("No context rule flagged on the latest year (a missing ratio raises no flag).")
    cols = st.columns(4)
    for slot, (name, label, unit) in zip(cols, (("roce", "ROCE", "%"), ("roe", "ROE", "%"), ("net_margin", "Net margin", "%"), ("debt_to_equity", "Debt / equity", "x"))):
        value = latest.get(name)
        slot.metric(label, "n/a" if pd.isna(value) else f"{value:.2f}{unit}")
    if symbol in pledges.index:
        st.caption("Promoter shares pledged (% of promoter holding): " + ", ".join(f"{q}: {v:.2f}" for q, v in pledges.loc[symbol].dropna().items()) + ".")
    hist = fv.history(rows, symbol, basis)
    st.subheader("Key lines by year (INR crore)")
    trend = [c for c in fv.TREND_LINES if c in hist.columns]
    st.line_chart(hist[trend])
    st.dataframe(hist[trend].T.round(0), width="stretch")
    st.subheader("Ratios by year")
    st.dataframe(hist.drop(columns=trend).T.round(2), width="stretch")
    st.caption("Yearly ratios use that year and the two before it and carry no price, so price-based rows (P/E, P/B, EV/EBITDA, yields) stay blank here. A ratio that cannot be defined "
               "(missing line, zero or negative denominator) is blank, never guessed. Share count is implied (net profit / EPS), not filed.")
with banks:
    _show_banks(bank_rows)
with quarterly:
    _show_quarters()
with owners:
    _show_owners(owned)
with pledge:
    _show_pledges(pledges, pledge_note)
st.caption("Source: the provider's published annual statements and shareholding patterns, stored insert-only (a restatement is a new row, never an overwrite), and NSE's own quarterly and yearly filings.")
