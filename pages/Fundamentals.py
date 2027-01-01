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

import ai_view  # noqa: E402
import app_menu  # noqa: E402
import business_drivers  # noqa: E402
import equity_positions as journal  # noqa: E402
import exchange_view as xv  # noqa: E402
import fo_positioning as fop  # noqa: E402
import fundamentals_view as fv  # noqa: E402
import case_against as ca  # noqa: E402
import holding_notes as hn  # noqa: E402
import intraday_view as iv  # noqa: E402
import nse_industry  # noqa: E402
import one_company as oc  # noqa: E402
import page_charts  # noqa: E402
import page_stocks  # noqa: E402
import safety_filter as safety  # noqa: E402
import scan_guard as guard  # noqa: E402
import stock_days  # noqa: E402
import stock_ranges  # noqa: E402
import touch_chance  # noqa: E402
from daily_candles import NIFTY_KEY  # noqa: E402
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


@st.cache_data(ttl=900, show_spinner=False)
def _announced(_repo: ProductionRepository, identity: str) -> dict:
    """{stock: when its quarterly results were filed}, cached like `_filings`."""
    return fv.read_announced(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _stock_news(_repo: ProductionRepository, identity: str, symbol: str, today_iso: str) -> list:
    """One stock's kept announcements, cached like `_filings`."""
    return xv.read_stock_news(_repo, symbol, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _exchange(_repo: ProductionRepository, identity: str, symbol: str, key: str, today_iso: str) -> dict:
    """What the exchange's files say about one stock, cached like `_filings`."""
    return safety.read_facts(_repo, [symbol], [key], dt.date.fromisoformat(today_iso), only=symbol)


@st.cache_data(ttl=900, show_spinner=False)
def _owner_trades(_repo: ProductionRepository, identity: str, symbol: str, today_iso: str) -> list:
    """What the promoters of one stock bought and sold in the market, cached like `_filings`."""
    return xv.read_owner_trades(_repo, symbol, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _ai_said(_repo: ProductionRepository, identity: str) -> list:
    """The newest five mornings of the AI that reads the news, cached like `_filings`."""
    return ai_view.read_said(_repo)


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
    """Banks, lenders and other finance companies on their own ratios."""
    names = sorted({str(r["symbol"]) for r in filed})
    if not names:
        st.info("No bank or lender has a yearly statement stored yet.")
        return
    today = dt.datetime.now(IST).date()
    table = fv.bank_table(filed, usable, dt.datetime.now(dt.timezone.utc), ex_dates or (), today)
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
    everyone = fv.owner_screen(history)
    st.dataframe(everyone.round(2), width="stretch")
    st.subheader("Big owners by industry")
    who = st.radio("Owners", ["foreign institutions", "domestic institutions"], horizontal=True, key="sector_who")
    sectors, left = fv.sector_owners(everyone, {s: m["industry"] for s, m in nse_industry.members().items()}, who)
    if sectors.empty:
        st.info("Too few companies of one industry have ownership figures for the same quarter.")
    else:
        st.caption("Change of their share since the quarter before, in points: the middle company of each industry.")
        page_charts.bars(st, sectors["change on last quarter (points)"])
        st.dataframe(sectors.round(2), width="stretch")
        st.caption(f"The quarter to {everyone['quarter'].mode().max()}, worked out from the companies' own filed shareholding patterns; {left} companies left out (another quarter, no figure, no known industry, or fewer than five in the industry). "
                   f"'up' and 'down' count companies whose share moved by {fv.MOVED} points or more. It is the share of the companies that changes here, not rupees, and nobody has shown that it tells where prices will go.")
    st.markdown("The rupees bought and sold by foreign investors in each sector, every two weeks, are on [NSDL's own page](https://www.fpi.nsdl.co.in/web/Reports/FPI_Fortnightly_Selection.aspx). Its terms do not allow copying them here.")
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


def _journal() -> tuple:
    """(the owner's position journal, his id), or a PositionError that says what is missing."""
    try:
        key = st.secrets.get("positions", {}).get("owner_key")
    except (FileNotFoundError, AttributeError, TypeError):
        key = None
    return journal.PositionRepository(_repository(url)), journal.owner_of(key)


def _show_checklist(pick: str, latest: dict) -> None:
    """The checklist lines the filings can answer."""
    st.subheader("1. What the filings say")
    if not latest:
        st.info("No yearly figures of this kind are stored for this company. Banks and lenders have their own tab.")
        return
    promoters = owned[pick]["promoters"].tolist() if pick in owned else []
    pledged = pledges.loc[pick].tolist()[::-1] if pick in pledges.index else []
    st.dataframe(hn.checklist(latest, fv.history(rows, pick, basis), promoters, pledged), hide_index=True, width="stretch")
    st.caption(f"Fiscal year ended {latest['fy_end']}. The limits are rules of thumb, not proof: some good businesses miss one of them. 'not known' means that no filing here answers it.")


def _show_news(pick: str, anchored: bool = False) -> None:
    """What the company filed lately of the kinds that matter. A failed read is said and stops nothing else."""
    st.subheader(f"Company news, last {xv.STOCK_NEWS_BACK} days", anchor="news" if anchored else None)
    try:
        news = xv.news_table(_stock_news(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], pick, dt.datetime.now(IST).date().isoformat()))
    except Exception as exc:
        LOGGER.exception("company news read failed")
        st.warning(f"Company news could not be read ({type(exc).__name__}). See the server log.")
        return
    if news.empty:
        st.caption(f"Nothing of the kinds that matter in the last {xv.STOCK_NEWS_BACK} days (rating, auditor, top managers, orders, courts, missed payments).")
        return
    st.dataframe(news.drop(columns="stock"), hide_index=True, width="stretch", column_config={"filing": st.column_config.LinkColumn(display_text="open")})
    st.caption("As filed with the exchange. Not a score: read the filing before you judge.")


def _show_ai_word(pick: str) -> None:
    """What the AI that reads the news said about it lately, if anything. A failed read is said and stops nothing else."""
    try:
        found = ai_view.said(_ai_said(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]), pick)
    except Exception as exc:
        LOGGER.exception("the AI's word read failed")
        st.warning(f"What the AI made of its news could not be read ({type(exc).__name__}). See the server log.")
        return
    if found:
        with st.container(border=True):
            st.markdown(f"**The AI that reads the news (unproven).** {found[0]}" + (" In its words:" if found[1] else ""))
            if found[1]:
                st.text(found[1])          # st.text: an AI's words are never read as formatting
            st.caption("Whether this AI is ever right is being counted until June 2027.")


def _show_owner_trades(pick: str, price: float | None) -> None:
    """What the promoters bought and sold in the market. A failed read is said and stops nothing else."""
    try:
        trades = xv.owner_table(_owner_trades(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], pick, dt.datetime.now(IST).date().isoformat()))
    except Exception as exc:
        LOGGER.exception("promoters' trades read failed")
        st.warning(f"The promoters' own trades could not be read ({type(exc).__name__}). See the server log.")
        return
    st.markdown(f"**The promoters' own trades.** {xv.owner_words(trades, price)}")
    if len(trades):
        st.dataframe(trades, hide_index=True, width="stretch")
        st.caption("As told to the exchange, days after the trade. Gifts, transfers and pledges are left out; a split or bonus in between is not worked in. A corrected filing can stand beside the first one. A fact, not a signal. Tested on 2016 to February 2025: stocks whose promoters bought led by a little, which luck can still explain; a sale was no warning.")


def _show_return(pick: str, latest: dict, paid: float | None) -> None:
    """The return calculator; `paid` is the owner's own price when no close was read."""
    st.subheader("2. What could I earn from this price?")
    price, eps = (float(v) if v is not None and pd.notna(v) and v > 0 else None for v in (latest.get("price"), latest.get("eps")))
    a, b, c, d, e = st.columns(5)
    price = a.number_input("Price", min_value=0.0, value=price or paid or 0.0, key=f"r_price_{pick}")
    eps = b.number_input("Profit per share, last year", value=eps or 0.0, key=f"r_eps_{pick}")
    growth = c.number_input("Profit growth, % a year", min_value=-50.0, max_value=100.0, value=10.0, key=f"r_growth_{pick}")
    later = d.number_input("P/E when you sell", min_value=0.0, value=round(price / eps, 1) if price > 0 and eps > 0 else 15.0, key=f"r_pe_{pick}")
    years = int(e.number_input("Years", min_value=1, max_value=20, value=5, key=f"r_years_{pick}"))
    answer = hn.yearly_return(price, eps, growth, later, years)
    if answer is None:
        st.info("Needs a price and a profit per share above zero. A company that makes a loss has no P/E.")
        return
    st.write(f"P/E today {price / eps:.1f}. Your guess gives **{answer:+.1f}% a year**, about {hn.after_tax(answer, years):+.1f}% after tax. A worse and a better guess, in % a year before tax:")
    st.dataframe(hn.return_table(price, eps, growth, later, years).round(1), width="stretch")
    st.caption("Without dividends and costs. The after-tax figure takes 12.5% plus 4% cess of the whole gain, the rate for shares held more than a year; it leaves out that Rs 1.25 lakh of such gains a year is free. Growth and the later P/E are your own guesses; the answer is only as good as they are.")


def _show_reason(pick: str, before: list, book, owner: str, day: dt.date) -> None:
    """The form with the newest note filled in, and every stored note below it."""
    st.subheader("3. My reason")
    last = before[0] if before else {"reason": "", "must_hold": "", "answers": {}}
    with st.form(f"note_{pick}"):
        reason = st.text_area("Why do I buy or hold it?", value=last["reason"], max_chars=2000)
        must = st.text_area("What must stay true? If it is no longer true, I sell.", value=last["must_hold"], max_chars=2000)
        again = st.date_input("Look at it again on", value=day + dt.timedelta(days=90), min_value=day)
        st.write("Questions only you can answer (you may leave any of them empty):")
        answers = {k: st.text_input(q, value=last["answers"].get(k, ""), max_chars=1000) for k, q in hn.QUESTIONS.items()}
        sent = st.form_submit_button("Save my note", disabled=book is None)
    if sent:
        try:
            book.add_note(owner, pick, reason=reason, must_hold=must, look_again=again, answers=answers)
        except journal.PositionError as exc:
            st.error(str(exc))
        except Exception as exc:
            LOGGER.exception("note not saved")
            st.error(f"The note was not saved ({type(exc).__name__}). See the server log.")
        else:
            st.success("Saved. Your earlier notes stay below, unchanged.")
            try:
                before = book.notes(owner).get(pick, [])
            except Exception:          # stored all the same: 'not saved' would make him write it twice
                LOGGER.exception("notes not read again")
                st.info("The list below is from before: open the page again to see the new note.")
    for n in before:
        with st.expander(f"Note of {n['saved_at'].astimezone(IST):%d %b %Y, %H:%M}"):
            st.text(f"Why: {n['reason']}\n\nMust stay true: {n['must_hold']}\n\nLook again: {n['look_again']:%d %b %Y}")
            st.text("\n".join(f"{q} {n['answers'][k]}" for k, q in hn.QUESTIONS.items() if n["answers"].get(k)))


def _company_bars(symbol: str) -> tuple:
    """(the stock's daily bars, NIFTY's closes or None, why there are none)."""
    if not token:
        return pd.DataFrame(), None, "The Upstox token is not configured on the server: prices are unavailable."
    if symbol not in (listed := page_stocks.members(url)):
        return pd.DataFrame(), None, "This stock is not in the NIFTY 500 today: its prices are not read."
    try:
        bars = page_stocks.bars("NSE_EQ|" + listed[symbol]["isin"], today, token, url)
    except guard.ScanWindowOpen:
        return pd.DataFrame(), None, guard.SAID
    except Exception as exc:
        LOGGER.warning("daily prices of one company not read (%s)", type(exc).__name__)
        return pd.DataFrame(), None, "Upstox rejected the server's token: prices are unavailable until it is renewed." if isinstance(exc, PermissionError) else f"Daily prices could not be read ({guard.reason(exc)})."
    try:
        return bars, oc.usable_bars(page_stocks.bars(NIFTY_KEY, today, token, url))[0]["Close"], ""
    except Exception as exc:          # the stock alone still says something
        LOGGER.warning("NIFTY's prices not read (%s)", type(exc).__name__)
        return bars, None, ""


def _show_results_days(symbol: str, bars: pd.DataFrame) -> None:
    """How far it moved around its results. A failed read is said and stops nothing else."""
    st.subheader("Around its results", anchor="results")
    try:
        announced = _announced(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]).get(symbol, [])
    except Exception as exc:
        LOGGER.exception("results dates not read")
        st.warning(f"The dates of its results could not be read ({type(exc).__name__}).")
        return
    stock_days.show_results(st, bars, announced)


def _show_screen() -> None:
    """Every company's ratios by industry, then its place inside its industry."""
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


@st.cache_data(ttl=900, show_spinner=False)
def _range(_repo, marker: str, symbol: str) -> tuple[dict | None, dict]:
    """(the stock's newest stored ranges, how many of the stored ones were right). `marker` keeps two databases apart."""
    _repo.ensure_schema()
    with _repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return stock_ranges.one(conn, symbol), stock_ranges.so_far(conn)


@st.cache_data(ttl=900, show_spinner=False)
def _options(_repo, marker: str, symbol: str, day: dt.date) -> dict:
    """The stored option figures of one stock and day, empty for a stock without options. Read apart from the ranges: its failure must not hide them."""
    _repo.ensure_schema()
    with _repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        found = conn.execute(fop.ONE_DAY_SQL, (symbol, day)).fetchall()
        return found[0][0] or {} if found else {}


def _show_range(symbol: str, last: dt.date | None) -> None:
    """How far the stock usually moves: the one forecast of this app that passed its test. `last`: the day of the newest close on the page."""
    st.subheader("How far it usually moves", anchor="range")
    try:
        now, seen = _range(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], symbol)
    except Exception as exc:
        LOGGER.exception("ranges not read")
        st.warning(f"The ranges could not be read ({type(exc).__name__}).")
        return
    if now is None:
        st.info("No range for this stock yet. They are made every trading morning before the open, for NIFTY 500 stocks with a year of prices.")
        return
    for slot, (sessions, (low, high)) in zip(st.columns(3), now["ends"].items()):
        with slot.container(border=True, height="stretch"):
            st.markdown(f"**After {stock_ranges.WHEN[sessions]}**")
            st.markdown(f"#### {low:,.0f} to {high:,.0f}" if low >= 100 else f"#### {low:,.2f} to {high:,.2f}")
            st.caption(f"{(low / now['price'] - 1) * 100:+.1f}% to {(high / now['price'] - 1) * 100:+.1f}%")
    good, known, days = seen[1]
    if last and last > now["day"]:
        st.info(f"These were made from the close of {now['day']:%d %b}, before the last session. New ones come every trading morning before the open.")
    st.caption(f"From the close of {now['day']:%d %b} ({now['price']:,.2f}). In 8 of 10 cases the price ends inside; 1 in 10 ends below, 1 in 10 above. It says how far, not which way. Tested on 2016 to 2025: right 80% of the time, but in the crash of March 2020 only 44 to 64%. "
               + (f"Live so far, next session: right {good:,} of {known:,} ({good / known * 100:.0f}%)." if known else "Live count: begins with the second morning.")
               + (" That is outside what the test promised: take the ranges with care." if days >= 60 and not 0.74 <= good / known <= 0.86 else "")
               + " A stop inside the next-session range can be hit by an ordinary day.")
    st.markdown("**How often is a price touched on the way?**")
    st.dataframe(touch_chance.ladder(now), hide_index=True, width="stretch")
    st.caption(touch_chance.ABOUT)
    try:
        beside = oc.options_beside(now, _options(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], symbol, now["day"]), dt.datetime.now(IST).date())
    except Exception as exc:
        LOGGER.exception("option figures not read")
        st.caption(f"What option prices assume could not be read ({type(exc).__name__}).")
        return
    if beside:
        said = ["{:,.0f} to {:,.0f}".format(*beside[k]) if now["price"] >= 100 else "{:,.2f} to {:,.2f}".format(*beside[k]) for k in ("options", "ours")]
        st.markdown(f"**What option prices assume until their expiry on {beside['until']:%d %b}** ({beside['sessions']} session{'s' * (beside['sessions'] > 1)}): {said[0]}. Our range for as long: {said[1]}. The options assume **{beside['says']}**.")
        st.caption("Also meant to hold 8 times in 10, and also only how far, not which way. Tested on 2016 to 2024: the options' own range is usually too wide, it held 84 to 87 times in 100. Mixing options into ours made it better by less than 1%, too little to change it. But when options expected much more than ours, our range for a day or a week held only 74 to 75 times in 100: then plan with the wider one. Something may be ahead, such as a results day.")


def _show_assumed(symbol: str, pe: float | None, usual: float | None, group: pd.DataFrame, group_name: str) -> None:
    """The price read backwards: how fast the profit must grow for a wanted return, beside what this company and its kind managed. At an unchanged P/E that is the wanted return itself, for every company: said in a line, no card."""
    st.subheader("What the price already assumes", anchor="assumes")
    if pe is None:
        st.info("Needs a price and a yearly profit. A company that made a loss has no P/E: its price rests on profits that are still to come.")
        return
    a, b, _ = st.columns([1, 1, 2])
    wanted = a.number_input("I want to earn, % a year", min_value=0.0, max_value=50.0, value=12.0, step=1.0, key="assumed_return")
    years = int(b.number_input("Over how many years", min_value=1, max_value=20, value=5, key="assumed_years"))
    grown, later = fv.profit_growth([*rows, *bank_rows], basis, hn.YEARS_BACK), usual or pe
    needed = hn.needed_growth(pe, later, wanted, years)
    did, known = hn.managed(grown, needed)
    kind = grown[grown.index.isin(group.index)]
    own, middle = hn._number(grown.get(symbol)), float(kind.median()) if len(kind) >= oc.MIN_PEERS else None
    back = f"last {hn.YEARS_BACK} years on file"
    cards = (("Its profit must grow", f"{needed:+.0f}% a year", f"{did} of {known} companies on file did at least that in their {back}." if known >= oc.MIN_PEERS else "Too few companies on file to compare."),
             ("Its profit really grew", "Not known" if own is None else "Fell to a loss" if own <= -100 else f"{own:+.0f}% a year", f"Needs {hn.YEARS_BACK + 1} yearly figures, the first one a profit." if own is None else f"{back.capitalize()}."),
             ("The middle one of its kind grew", "Not known" if middle is None else f"{middle:+.0f}% a year", f"{group_name[:1].upper()}{group_name[1:]}: {len(kind)} with {hn.YEARS_BACK + 1} yearly figures" + ("." if middle is not None else f", at least {oc.MIN_PEERS} are needed.")))
    st.write(f"The price is **{pe:,.1f} times** the yearly profit. " + (f"The middle of its kind is paid **{usual:,.1f} times**. If this one is paid like that in {years} year{'s' * (years > 1)}:" if usual is not None else f"If that stays so for {years} year{'s' * (years > 1)}:"))
    for slot, (title, figure, below) in zip(st.columns(3), cards):
        with slot.container(border=True, height="stretch"):
            st.markdown(f"**{title}**")
            st.markdown(f"#### {figure}")
            st.caption(below)
    st.caption((f"Should buyers still pay {pe:,.1f} times then, the profit must grow {wanted:g}% a year, as fast as you want to earn. " if usual is not None else "")
               + "The price read backwards, not a forecast; without dividends, costs and tax. One unusual year of profit bends all of this, and few companies keep up fast growth. The companies on file are today's larger ones, not those that shrank and fell out, "
               "so such growth is rarer than the count says. Growth is of the whole profit; new shares leave less of it for each share.")


def _stored_quarters(symbol: str, as_of: dt.datetime | None = None) -> pd.DataFrame:
    """One company's quarters as they were public at `as_of` (now)."""
    return fv.quarter_history(_quarters(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])[1], symbol, as_of or dt.datetime.now(dt.timezone.utc), symbol in _financial())


def _asked(symbol: str, quarters: pd.DataFrame, as_of: dt.datetime | None = None) -> tuple[list, list, bool]:
    """(the checklist tables of one company, the rules of thumb it breaks, True when it has no promoters) from the filings public at `as_of` (now)."""
    if as_of is None:
        yearly, lenders, owners_then, pledges_then = table, finance, owned, pledges
    else:
        until, mine_only = dt.date.fromisoformat(today), [r for r in holdings if str(r["symbol"]) == symbol]
        yearly = fv.ratio_table([r for r in rows if str(r["symbol"]) == symbol], basis, as_of=as_of, ex_dates=ex_dates or (), until=until)[0]
        yearly = yearly if yearly.empty else fv.altman_manufacturers_only(yearly, members)
        lenders = fv.bank_table([r for r in bank_rows if str(r["symbol"]) == symbol], None, as_of, ex_dates or (), until)
        owners_then, pledges_then = fv.owner_history(mine_only, as_of), fv.pledge_history(mine_only, as_of)
    promoters = owners_then[symbol]["promoters"].tolist() if symbol in owners_then else []
    pledged = pledges_then.loc[symbol].tolist()[::-1] if symbol in pledges_then.index else []
    lender = symbol in finance.index
    row = (lenders if lender else yearly).loc[symbol].to_dict() if symbol in (lenders if lender else yearly).index else {}
    filed = hn.checklist({} if lender else row, pd.DataFrame() if lender else fv.history(rows, symbol, basis, as_of), promoters, pledged)
    none = bool(promoters) and not any(hn._number(v) for v in promoters)          # nobody to hold or pledge shares: that speaks neither for nor against it
    if none:
        filed = filed[~filed["check"].isin(hn.OWNER_CHECKS)]
    checks = [oc.quarter_lines(quarters), oc.bank_lines(row) if lender else pd.DataFrame(), filed[filed["check"].isin(hn.OWNER_CHECKS)] if lender else filed]          # a factory's questions are not asked of a bank
    asked = {name for name, *_ in hn.RATIO_CHECKS}
    return checks, fv.flags({k: v for k, v in row.items() if k not in asked}), none          # the rules of thumb the checklist does not ask


def _against(symbol: str, first_note: dt.datetime | None) -> dict:
    """{"now", "found", "listed", "unchecked"}: what speaks against one stock (`case_against`). The exchange's lists are only known as they are today."""
    now = ca.readings(*_asked(symbol, _stored_quarters(symbol))[:2])
    then = ca.readings(*_asked(symbol, _stored_quarters(symbol, first_note), first_note)[:2]) if first_note else None
    day, key = dt.datetime.now(IST).date(), "NSE_EQ|" + page_stocks.members(url).get(symbol, {}).get("isin", "")
    try:
        listed, unchecked = safety.reasons({"symbol": symbol, "key": key, "entry": usable.get(symbol)}, _exchange(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], symbol, key, day.isoformat()), day)
    except Exception:
        LOGGER.exception("exchange facts of one company not read")
        listed, unchecked = [], ["NSE's lists"]
    return {"now": now, "found": ca.compare(now, then), "listed": [x[:1].upper() + x[1:] for x in listed], "unchecked": unchecked}


def _show_mine(symbols: list, notes: dict) -> None:
    """All own stocks in one table: how many facts speak against each, and how many of them are new since the first note."""
    lines = []
    for s in symbols:
        case, told = _against(s, notes[s][-1]["saved_at"] if s in notes else None), notes.get(s)
        found = case["found"]
        lines.append({"stock": s, "speaks against it": sum(len(found[k]) for k in (ca.NEW, ca.ON_FILE, ca.OLD)) + len(case["listed"]), "new since my first note": str(len(found[ca.NEW])) if told else "no note yet",
                      "questions answered": "{} of {}".format(*ca.answered(case["now"])), "look again": f"{told[0]['look_again']:%d %b %Y}" if told else ""})
    st.markdown("**What speaks against my stocks**")
    st.dataframe(pd.DataFrame(lines), hide_index=True, width="stretch")
    st.caption("A count of facts, not a score: one fact can weigh more than five others. Choose the stock below to read them.")


def _show_against(symbol: str, before: list) -> None:
    """The case against one stock, held against the day of the first note."""
    st.subheader("What speaks against it")
    first = before[-1]["saved_at"] if before else None
    case = _against(symbol, first)
    found, (told, asked) = case["found"], ca.answered(case["now"])
    groups = [("Today on NSE's lists or in the news", case["listed"]), *(((k[:1].upper() + k[1:], found[k]) for k in (ca.NEW, ca.ON_FILE, ca.OLD)) if before else (("In the filings", found[ca.OLD]),))]
    for title, lines in groups:
        if lines:
            with st.container(border=True):
                st.markdown(f"**{title}**")
                for line in lines:
                    st.text("• " + line)          # st.text: a filing's own words are never read as formatting
    if not any(lines for _, lines in groups):
        st.write(f"Nothing found. {told} of {asked} questions had an answer: that is not the same as a safe stock.")
    if before:
        if found["better"]:
            st.text("No longer against it: " + ", ".join(found["better"]) + ".")
        bars, bench, no_price = _company_bars(symbol)
        run = ca.since(oc.usable_bars(bars)[0]["Close"], bench, first.astimezone(IST).date()) if len(bars) else None
        st.write(ca.since_words(run) if run else no_price or "No price since your first note yet.")
        st.text(f"You wrote that this must stay true: {before[0]['must_hold']}")
        if before[0]["answers"].get("wrong"):
            st.text(f"You wrote that this would prove you wrong: {before[0]['answers']['wrong']}")
        st.write("Read the two lists and answer for yourself: is it still true?")
    st.caption((f"Not checked: {', '.join(case['unchecked'])}. " if case["unchecked"] else "") + f"{told} of {asked} questions had an answer. Only what speaks against it stands here, on purpose; the good side is under One company. Facts held against rules of thumb: no signal to sell.")


def _show_company(symbol: str) -> None:
    """Everything stored about one stock on one page. Each part that cannot be read says so and stops no other."""
    st.markdown("  ·  ".join(f"[{words}](#{anchor})" for words, anchor in (("Today", "today"), ("How far it moves", "range"), ("Results days", "results"), ("Good and bad", "good-and-bad"), ("Figures", "figures"), ("What the price assumes", "assumes"), ("Price", "price"), ("What moves this business", "business"), ("Similar companies", "similar"), ("Quarters", "quarters"),
                                                                     ("Owners", "owners"), ("Deals", "deals"), ("News", "news"), ("Years", "years"))))
    day, key = dt.datetime.now(IST).date(), "NSE_EQ|" + page_stocks.members(url).get(symbol, {}).get("isin", "")
    bars, bench, no_price = _company_bars(symbol)
    bars, fresh_start = oc.usable_bars(bars)
    place = oc.year_range(bars)
    group, figures, group_name = oc.group_of(symbol, table, finance, members)
    row = group.loc[symbol].to_dict() if symbol in group.index else {}
    try:
        screen_of_quarters, stored_quarters = _quarters(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
        quarters = fv.quarter_history(stored_quarters, symbol, dt.datetime.now(dt.timezone.utc), symbol in _financial())
    except Exception as exc:
        LOGGER.exception("quarters of one company not read")
        screen_of_quarters, quarters = None, pd.DataFrame()
        st.warning(f"The quarterly results could not be read ({type(exc).__name__}). See the server log.")
    try:
        facts = _exchange(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], symbol, key, day.isoformat())
        reasons, unchecked = safety.reasons({"symbol": symbol, "key": key, "entry": place and place["last"]}, facts, day)
    except Exception as exc:
        LOGGER.exception("exchange facts of one company not read")
        facts, reasons, unchecked = {"facts": None, "lists": []}, [], ["NSE's lists"]
        st.warning(f"NSE's lists could not be read ({type(exc).__name__}): a stock under watch would not be named here.")

    said = oc.exchange_facts(symbol, facts["lists"], day)
    st.caption(" · ".join([members.get(symbol, {}).get("industry", "Industry not known"), *said]) + ".")
    if place:
        a, b = st.columns([1, 3], vertical_alignment="center")
        a.metric(f"Close of {place['day']:%d %b}", f"{place['last']:,.2f}", f"{place['change']:+.2f}%")
        b.progress(place["place"], f"Lowest {place['low']:,.2f} and highest {place['high']:,.2f} " + ("of the last year" if place["whole"] else f"since {place['since']:%d %b %Y}") + ": where the price stands between them")
        doors = b.container(horizontal=True)
        if doors.button("Open its chart", icon=":material/show_chart:"):
            app_menu.go(st, "pages/Technical_Analysis.py", chart_stock=symbol)
        if doors.button("How many shares?", icon=":material/shield:", key="company_size"):
            for old in ("size_entry", "size_stop"):          # figures of an earlier stock must not stand beside this one
                st.session_state.pop(old, None)
            app_menu.go(st, "pages/Risk_Management.py", size_symbol=symbol)
        if any(r["kind"] == "fo_chain" and r["symbol"] == symbol for r in facts["facts"] or ()) and doors.button("Its options", icon=":material/candlestick_chart:", key="company_options"):
            app_menu.go(st, app_menu.TERMINAL, **{"primary_section": "Today's Picks", "subpage_Today's Picks": "Options & Derivatives Chain", "opt_instrument_mode": "Stock (F&O)", "opt_stock_select": symbol, "opt_stock_auto_scan": False})          # the scan for movers would put its own stock in this one's place
        if doors.button("Tell me at a price", icon=":material/notifications:", key="company_alert"):
            app_menu.go(st, "pages/Price_Alerts.py", alert_stock=symbol)
        if doors.button("Ask the app about it", icon=":material/forum:", key="company_ask"):
            app_menu.go(st, app_menu.HELPER, **{app_menu.ASKED: f"What should I know about {symbol}?"})
    else:
        st.info(no_price or "No usable daily prices for this stock.")

    st.subheader("The stock, its sector or the whole market?", anchor="today")
    listed = page_stocks.members(url)
    stock_days.show_today(st, symbol, page_stocks.quotes(listed, token), {s: m["industry"] for s, m in listed.items()}, bars, dt.datetime.now(IST))

    _show_range(symbol, place and pd.Timestamp(place["day"]).date())
    _show_results_days(symbol, bars)

    st.subheader("Good and bad", anchor="good-and-bad")
    lender = symbol in finance.index
    checks, flagged, ownerless = _asked(symbol, quarters)
    if ownerless:
        st.caption("It has no promoters.")
    good, careful, unknown = oc.for_and_against(checks, [*reasons, *flagged])
    for slot, title, lines in zip(st.columns(2, gap="medium"), (":material/thumb_up: **Speaks for it**", ":material/visibility: **Look twice**"), (good, careful)):
        with slot.container(border=True, height="stretch"):
            st.markdown(title)
            for line in lines:
                st.text("• " + line)          # st.text: a filing's own words are never read as formatting
            if not lines:
                st.caption("Nothing found.")
    st.caption((f"Not known: {', '.join([*unknown, *unchecked])}. " if unknown or unchecked else "") + "Facts held against rules of thumb. They are not added up to a score, and nobody has shown that they tell where the price goes.")

    st.subheader("Figures", anchor="figures")
    if row:
        middle = oc.middles(group, figures)
        slots = [slot for _ in range(0, len(figures), 3) for slot in st.columns(3)]
        for slot, (column, words) in zip(slots, figures.items()):
            value = hn._number(row.get(column))
            slot.metric(words, "n/a" if value is None else f"{value:,.2f}", help="P/E uses the profit of the last full year on file, so other sites, which use the last four quarters, show another figure." if column in ("pe", "P/E") else None)
            slot.caption(f"middle: {middle[column]:,.2f}" if middle[column] is not None else "middle: n/a")
        st.caption(f"Year ended {row.get('fy_end') or row.get('year')}. 'middle' is the middle figure of its kind ({group_name}, {len(group)} on file), blank when fewer than {oc.MIN_PEERS} have it.")
    else:
        st.info("No yearly figures of this kind are stored for this company.")

    pe = "P/E" if lender else "pe"
    _show_assumed(symbol, hn._number(row.get(pe)), oc.middles(group, [pe])[pe], group, group_name)

    st.subheader("Price", anchor="price")
    if place:
        if fresh_start:
            st.warning(f"The prices before {fresh_start:%d %b %Y} cannot be compared with those since (a split the provider missed, or a wrong figure): the history begins on that day.")
        page_charts.line(st, oc.against_nifty(bars["Close"], bench, symbol), "100 = first day shown", decimals=1)
        st.dataframe(oc.returns(bars["Close"], bench).round(1), width="stretch")
        st.caption("Without dividends. Blank: the price history does not reach that far back (a new share, or a new share code after a split)." + ("" if bench is not None else " NIFTY could not be read."))
    else:
        st.caption(no_price or "No usable daily prices.")

    st.subheader("What moves this business", anchor="business")
    if not business_drivers.show(st, members.get(symbol, {}).get("industry")):
        st.caption("The industry of this company is not known.")

    st.subheader("Similar companies", anchor="similar")
    alike = pd.DataFrame() if screen_of_quarters is None else oc.similar(symbol, group, figures, screen_of_quarters)
    if screen_of_quarters is None:
        st.caption("Not shown: the quarterly results could not be read.")
    elif alike.empty:
        st.caption("Needs this company's yearly figures and its last quarter.")
    else:
        st.dataframe(alike.round(2), width="stretch")
        st.caption(f"The companies on file nearest to it in sales, largest first: {group_name}. Sales in INR crore. By size, not by quality. 'middle' is that of all {len(group)} on file, blank when fewer than {oc.MIN_PEERS} have the figure.")

    st.subheader("Quarters", anchor="quarters")
    if screen_of_quarters is None:
        st.caption("Could not be read just now.")
    elif quarters.empty:
        st.caption("No quarterly results are stored for this company.")
    else:
        st.bar_chart(quarters[["revenue", "net profit"]].iloc[::-1], stack=False)
        st.dataframe(quarters.drop(columns=["basis", "turned"]).astype(float).round(1).T, width="stretch")
        st.caption(f"{quarters['basis'].iloc[0].capitalize()} figures in INR crore, newest first.")

    st.subheader("Owners", anchor="owners")
    if symbol in owned:
        st.dataframe(owned[symbol].T.round(2), width="stretch")
    else:
        st.caption(f"Could not be read just now. {pledge_note}" if holders_failed else "No ownership figures are stored for this company.")
    if symbol in pledges.index:
        st.caption("Promoter shares pledged (% of promoter holding): " + ", ".join(f"{q}: {v:.2f}" for q, v in pledges.loc[symbol].dropna().items()) + ".")
    _show_owner_trades(symbol, place["last"] if place else None)

    st.subheader("Deals", anchor="deals")
    mine_only = [r for r in facts["facts"] or () if r["symbol"] == symbol]
    tables = [t for t in (xv.holder_table(mine_only), xv.deals_table(r for r in mine_only if r["kind"] in ("bulk_deal", "block_deal"))) if len(t)]
    for t in tables:
        st.dataframe(t.drop(columns="stock"), hide_index=True, width="stretch")
    st.caption("Could not be read just now." if facts["facts"] is None else f"Large-holder filings, bulk and block deals of the last {safety.LOOKBACK_DAYS} days." if tables else f"No large-holder filing, bulk or block deal is stored for the last {safety.LOOKBACK_DAYS} days.")

    _show_news(symbol, anchored=True)
    _show_ai_word(symbol)
    st.subheader("Years", anchor="years")
    if lender or symbol not in table.index:
        st.caption("The latest year of every bank and lender is under the tab Banks and lenders." if lender else "No yearly figures of this kind are stored for this company.")
        return
    hist = fv.history(rows, symbol, basis)
    trend = [c for c in fv.TREND_LINES if c in hist.columns]
    st.line_chart(hist[trend])
    st.dataframe(hist[trend].T.round(0), width="stretch")
    st.dataframe(hist.drop(columns=trend).T.round(2), width="stretch")
    st.caption("INR crore, then ratios. Yearly ratios use that year and the two before it and carry no price, so price-based rows (P/E, P/B, EV/EBITDA, yields) stay blank here. A ratio that cannot be defined "
               "(missing line, zero or negative denominator) is blank, never guessed. Share count is implied (net profit / EPS), not filed.")


def _show_notes() -> None:
    """One company: what the filings answer, what a price could earn, and the owner's own reasons. A failed read is said here and takes nothing else down."""
    st.caption("For stocks you hold for months or years. A help to think, not a signal: nothing here is scored or a forecast.")
    try:
        book, owner = _journal()
        notes, held = book.notes(owner), {str(p["ticker"]): p for p in book.list_open(owner)}
    except Exception as exc:
        book, owner, notes, held = None, "", {}, {}
        if not isinstance(exc, journal.PositionError):
            LOGGER.exception("notes read failed")
        st.warning(str(exc) if isinstance(exc, journal.PositionError) else f"Your notes could not be read ({type(exc).__name__}). See the server log.")
    day = dt.datetime.now(IST).date()
    if missing := sorted(set(held) - set(notes)):
        st.warning("You hold these without a written reason: " + ", ".join(missing) + ".")
    if due := sorted(s for s, n in notes.items() if n[0]["look_again"] <= day):
        st.info("Time to look again: " + ", ".join(due) + ". Is what you wrote still true?")
    own = sorted(set(held) | set(notes))
    if own:
        try:
            _show_mine(own, notes)
        except Exception as exc:          # the notes themselves must stay reachable
            LOGGER.exception("the case against the own stocks failed")
            st.warning(f"What speaks against your stocks could not be worked out ({type(exc).__name__}). See the server log.")
    names = [*own, *(s for s in [*table.index, *sorted({str(r["symbol"]) for r in bank_rows})] if s not in held and s not in notes)]
    app_menu.arrive(st, "note_company", names)
    pick = st.selectbox("Company (your stocks first)", names, format_func=_named, key="note_company")
    try:
        _show_against(pick, notes.get(pick, []))
    except Exception as exc:
        LOGGER.exception("the case against one stock failed")
        st.warning(f"What speaks against it could not be worked out ({type(exc).__name__}). See the server log.")
    latest = table.loc[pick].to_dict() if pick in table.index else {}
    _show_checklist(pick, latest)
    _show_news(pick)
    _show_return(pick, latest, float(held[pick]["entry_price"]) if pick in held else None)
    _show_reason(pick, notes.get(pick, []), book, owner, day)


@st.cache_data(ttl=300, show_spinner="Reading the last prices...")
def _prices(symbols: tuple, today_iso: str, _token_value: str, _url: str) -> dict:
    """{"prices": {stock: {"price", "date"}}, "missing", "failed", "error"} for every stored company, up to 400 a request. A failed read is kept five minutes too, so a provider that is down does not slow every click."""
    members, quotes, error = page_stocks.members(_url), {}, None
    known = [s for s in symbols if s in members]
    for start in range(0, len(known), fv.PRICES_A_REQUEST):
        answer = iv.fetch(_token_value, {s: "NSE_EQ|" + members[s]["isin"] for s in known[start:start + fv.PRICES_A_REQUEST]})
        quotes |= answer.get("quotes", {})
        error = answer.get("error") or error
    prices = fv.last_prices(quotes, dt.date.fromisoformat(today_iso))
    return {"prices": prices, "missing": [s for s in symbols if s not in members], "failed": [s for s in known if s not in prices], "error": error}


st.title("Companies and my notes")
st.caption("Yearly figures as the companies filed them, in INR crore; a year counts only from the day it was filed. For study: nothing here is a score or a signal, and nothing places an order.")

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
holdings: list = []
pledges, pledge_note, owned, holders_failed = pd.DataFrame(), "No pledge figures are stored yet.", {}, False
try:
    holdings = _pledges(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
    pledges, owned = fv.pledge_history(holdings, dt.datetime.now(dt.timezone.utc)), fv.owner_history(holdings, dt.datetime.now(dt.timezone.utc))
except Exception as exc:     # an extra table: its failure must not take the statements down with it
    LOGGER.exception("pledge read failed")
    pledge_note, holders_failed = f"The pledge figures could not be read ({type(exc).__name__}). See the server log.", True

ex_dates = None
try:
    ex_dates = _ex_dates(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
except Exception as exc:     # without it a P/E after a bonus would be wrong, so prices are not used at all
    LOGGER.exception("bonus and split read failed")
    st.warning(f"Bonuses and splits could not be read ({type(exc).__name__}): valuation columns stay blank.")


def _some(names: list, shown: int = 5) -> str:
    """The first few names and how many more there are."""
    return ", ".join(names[:shown]) + (f" and {len(names) - shown} more" if len(names) > shown else "")


token, today = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"), dt.datetime.now(IST).date().isoformat()
closes = _prices(tuple(sorted({str(r["symbol"]) for r in rows})), today, token, url) if token and rows else {"prices": {}, "missing": [], "failed": [], "error": None}
usable = {s: v["price"] for s, v in closes["prices"].items()} if ex_dates is not None else {}
if not token:
    st.caption("No Upstox token on this server: valuation columns (P/E, P/B, EV/EBITDA, yields) stay blank.")
elif closes["error"]:
    st.warning("Upstox rejected the server's token: prices are unavailable until it is renewed." if closes["error"] == "AUTH_REQUIRED"
               else f"Some or all prices could not be read ({closes['error']}): those valuation columns stay blank. The page asks again after five minutes.")
unpriced = closes["missing"] + closes["failed"]
if unpriced and not closes["error"]:
    st.caption(f"No price for {_some(unpriced)}: blank where a price is needed.")
bank_rows = [r for r in rows if r["statement"] == "bank"]
rows = [r for r in rows if r["statement"] != "bank"]

basis = st.radio("Statements", ["consolidated", "standalone"], horizontal=True)
members = nse_industry.members()

table, skipped = fv.ratio_table(rows, basis, usable, ex_dates=ex_dates or (), until=dt.date.fromisoformat(today))
if ex_dates is None and not table.empty:
    table["eps"] = float("nan")          # a filed EPS may be from before a bonus: blank like the rest
if not table.empty:
    table = fv.altman_manufacturers_only(table, members)
peer = fv.peers(table, members)
finance = fv.bank_table(bank_rows, usable, dt.datetime.now(dt.timezone.utc), ex_dates or (), dt.date.fromisoformat(today))
if table.empty:
    st.info(f"No {basis} annual statements are stored." if rows else "No annual filings are stored yet.")
else:
    st.caption(f"{len(table)} companies with {basis} statements" + (f"; {_some(skipped)} filed none of this kind" if skipped else "") + f". Latest filing read: {max(str(r['period_end']) for r in rows)}."
               + (f" Prices as of {max(v['date'] for v in closes['prices'].values())}." if closes["prices"] else ""))

tab_asked = st.session_state.pop("fundamentals_tab", None)          # handed over once by Home or the search box; the menu opens the first choice again
if tab_asked:
    st.session_state["fundamentals_turn"] = st.session_state.get("fundamentals_turn", 0) + 1          # a new key draws the tabs anew, for when this page is open already
screen, company, mine, banks, quarterly, owners, pledge = st.tabs(["Screen", "One company", "My stocks and reasons", "Banks and lenders", "Quarterly results", "Ownership", "Promoter pledge"], default=tab_asked or "One company", key=f"fundamentals_tabs_{st.session_state.get('fundamentals_turn', 0)}")
with screen:
    if table.empty:
        st.caption("Needs yearly statements of the kind chosen above.")
    else:
        _show_screen()
with company:
    names = sorted({*members, *table.index, *finance.index, *owned})
    app_menu.arrive(st, "company_stock", names)
    st.session_state.setdefault("company_stock", "RELIANCE" if "RELIANCE" in names else names[0])
    _show_company(st.selectbox("Company", names, format_func=_named, key="company_stock"))
with mine:
    _show_notes()
with banks:
    _show_banks(bank_rows)
with quarterly:
    _show_quarters()
with owners:
    _show_owners(owned)
with pledge:
    _show_pledges(pledges, pledge_note)
st.caption("Source: the provider's published annual statements and shareholding patterns, stored insert-only (a restatement is a new row, never an overwrite), and NSE's own quarterly and yearly filings.")
