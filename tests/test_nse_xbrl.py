"""nse_xbrl: statement lines from an in-bse-fin XBRL file (synthetic, invented numbers)."""
from datetime import date

import nse_xbrl as nx

END = date(2024, 3, 31)


def xbrl(*, rounding="Lakhs", assets=1000.0, claims=1000.0, extra="", lead="", doctype="", prior=True, dim=True):
    """A small instance: current-year duration D1, prior-year D0, instants I1/I0, and a dimensional context S1."""
    ctx = ('<xbrli:context id="D1"><xbrli:entity/><xbrli:period><xbrli:startDate>2023-04-01</xbrli:startDate><xbrli:endDate>2024-03-31</xbrli:endDate></xbrli:period></xbrli:context>'
           '<xbrli:context id="I1"><xbrli:entity/><xbrli:period><xbrli:instant>2024-03-31</xbrli:instant></xbrli:period></xbrli:context>'
           '<xbrli:context id="D0"><xbrli:entity/><xbrli:period><xbrli:startDate>2022-04-01</xbrli:startDate><xbrli:endDate>2023-03-31</xbrli:endDate></xbrli:period></xbrli:context>'
           '<xbrli:context id="S1"><xbrli:entity><xbrli:segment/></xbrli:entity><xbrli:period><xbrli:startDate>2023-04-01</xbrli:startDate><xbrli:endDate>2024-03-31</xbrli:endDate></xbrli:period>'
           '<xbrli:scenario><xbrldi:explicitMember dimension="d">m</xbrldi:explicitMember></xbrli:scenario></xbrli:context>')
    facts = (f'<in-bse-fin:LevelOfRoundingUsedInFinancialStatements contextRef="D1">{rounding}</in-bse-fin:LevelOfRoundingUsedInFinancialStatements>'
             '<in-bse-fin:RevenueFromOperations contextRef="D1" unitRef="u" decimals="2">5000</in-bse-fin:RevenueFromOperations>'
             '<in-bse-fin:OtherIncome contextRef="D1" unitRef="u">100</in-bse-fin:OtherIncome>'
             '<in-bse-fin:FinanceCosts contextRef="D1" unitRef="u">50</in-bse-fin:FinanceCosts>'
             '<in-bse-fin:DepreciationDepletionAndAmortisationExpense contextRef="D1" unitRef="u">200</in-bse-fin:DepreciationDepletionAndAmortisationExpense>'
             '<in-bse-fin:ProfitBeforeTax contextRef="D1" unitRef="u">1,000</in-bse-fin:ProfitBeforeTax>'
             '<in-bse-fin:ProfitLossForPeriod contextRef="D1" unitRef="u">700</in-bse-fin:ProfitLossForPeriod>'
             '<in-bse-fin:BasicEarningsLossPerShareBeforeSomething contextRef="D1">9.9</in-bse-fin:BasicEarningsLossPerShareBeforeSomething>'
             '<in-bse-fin:BasicEarningsLossPerShareFromContinuingOperations contextRef="D1">7.5</in-bse-fin:BasicEarningsLossPerShareFromContinuingOperations>'
             '<in-bse-fin:BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations contextRef="D1">7.25</in-bse-fin:BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations>'
             '<in-bse-fin:CashFlowsFromUsedInOperatingActivities contextRef="D1">400</in-bse-fin:CashFlowsFromUsedInOperatingActivities>'
             '<in-bse-fin:DividendsPaidClassifiedAsFinancingActivities contextRef="D1">-30</in-bse-fin:DividendsPaidClassifiedAsFinancingActivities>'
             f'<in-bse-fin:Assets contextRef="I1">{assets}</in-bse-fin:Assets><in-bse-fin:EquityAndLiabilities contextRef="I1">{claims}</in-bse-fin:EquityAndLiabilities>'
             '<in-bse-fin:Equity contextRef="I1">600</in-bse-fin:Equity><in-bse-fin:EquityAttributableToOwnersOfParent contextRef="I1">580</in-bse-fin:EquityAttributableToOwnersOfParent>'
             '<in-bse-fin:OtherEquity contextRef="I1">500</in-bse-fin:OtherEquity><in-bse-fin:CurrentAssets contextRef="I1">300</in-bse-fin:CurrentAssets>'
             '<in-bse-fin:CurrentLiabilities contextRef="I1">250</in-bse-fin:CurrentLiabilities><in-bse-fin:Inventories contextRef="I1">70</in-bse-fin:Inventories>'
             '<in-bse-fin:TradeReceivablesCurrent contextRef="I1">90</in-bse-fin:TradeReceivablesCurrent><in-bse-fin:TradePayablesCurrent contextRef="I1">60</in-bse-fin:TradePayablesCurrent>'
             '<in-bse-fin:CashAndCashEquivalents contextRef="I1">40</in-bse-fin:CashAndCashEquivalents><in-bse-fin:BorrowingsNoncurrent contextRef="I1">80</in-bse-fin:BorrowingsNoncurrent>'
             '<in-bse-fin:BorrowingsCurrent contextRef="I1">20</in-bse-fin:BorrowingsCurrent>')
    if prior:
        facts += '<in-bse-fin:RevenueFromOperations contextRef="D0">9999</in-bse-fin:RevenueFromOperations>'
    if dim:
        facts = '<in-bse-fin:RevenueFromOperations contextRef="S1">7777</in-bse-fin:RevenueFromOperations>' + facts
    return f'<?xml version="1.0"?>{doctype}<xbrli:xbrl xmlns:xbrli="x" xmlns:in-bse-fin="y" xmlns:xbrldi="z">{ctx}{lead}{facts}{extra}</xbrli:xbrl>'.encode()


def test_lines_in_crore_with_derived_values_and_only_whole_entity_current_year_facts():
    """Lakhs become crore (x0.01); segment and prior-year facts are ignored; ebit excludes other income; total debt, liabilities, EPS and dividends are derived as documented."""
    got = nx.statements(xbrl(), END)
    pl, bs, cf = got["profit-loss"], got["balance-sheet"], got["cash-flow"]
    assert pl["revenue"] == 50.0 and pl["pbt"] == 10.0 and pl["net_profit"] == 7.0 and pl["other_income"] == 1.0
    assert pl["ebit"] == 9.5 and pl["ebitda"] == 11.5
    assert pl["eps"] == 7.25   # per share, never scaled; the continuing-and-discontinued figure is preferred
    assert bs["total_assets"] == 10.0 and bs["equity"] == 5.8 and bs["retained_earnings"] == 5.0 and bs["total_debt"] == 1.0 and bs["long_term_debt"] == 0.8
    assert bs["total_liabilities"] == 4.2 and bs["receivables"] == 0.9 and bs["payables"] == 0.6 and bs["inventory"] == 0.7 and bs["cash"] == 0.4
    assert cf == {"cfo": 4.0, "dividends_paid": -0.3}   # dividends stored negative, like the Moneycontrol rows


def test_rounding_levels_scale_and_unknown_level_is_refused():
    """Crores x1, millions x0.1; an unknown rounding text means no figures are trusted."""
    assert nx.statements(xbrl(rounding="Crores"), END)["profit-loss"]["revenue"] == 5000.0
    assert nx.statements(xbrl(rounding="Millions"), END)["profit-loss"]["revenue"] == 500.0
    assert nx.statements(xbrl(rounding="Gazillions"), END) is None and nx.statements(xbrl(rounding=""), END) is None


def test_unbalanced_unreadable_or_wrong_year_files_return_none():
    """Assets that differ from equity and liabilities by over 1%, junk, a DOCTYPE, and a period end the file does not hold all give None."""
    assert nx.statements(xbrl(claims=900.0), END) is None
    assert nx.statements(xbrl(claims=995.0), END) is not None   # 0.5% off is within tolerance
    assert nx.statements(b"not xml at all", END) is None and nx.statements(b"", END) is None
    assert nx.statements(xbrl(doctype='<!DOCTYPE x [<!ENTITY a "b">]>'), END) is None
    assert nx.statements(xbrl(), date(2023, 3, 31)) is None


def test_an_eps_of_discontinued_operations_alone_is_never_used():
    """A file whose only basic EPS is that of discontinued operations has no EPS."""
    body = xbrl().replace(b"BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", b"BasicEarningsLossPerShareFromDiscontinuedOperations").replace(b"BasicEarningsLossPerShareFromContinuingOperations", b"Other").replace(b"BasicEarningsLossPerShareBeforeSomething", b"Other")
    assert b"BasicEarningsLossPerShareFromDiscontinuedOperations" in body and "eps" not in nx.statements(body, END)["profit-loss"]


def test_eps_falls_back_to_continuing_and_missing_lines_are_left_out():
    """Without the continuing-and-discontinued EPS the continuing one is used; lines the file lacks are simply absent (no zeros invented)."""
    body = xbrl().replace(b"BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", b"SomethingElse").replace(b"BasicEarningsLossPerShareBeforeSomething", b"Other")
    got = nx.statements(body, END)
    assert got["profit-loss"]["eps"] == 7.5
    bare = xbrl().replace(b"CashFlowsFromUsedInOperatingActivities", b"X").replace(b"BorrowingsNoncurrent", b"Y").replace(b"BorrowingsCurrent", b"Z")
    got = nx.statements(bare, END)
    assert "cash-flow" not in got or "cfo" not in got["cash-flow"]
    assert "total_debt" not in got["balance-sheet"] and "long_term_debt" not in got["balance-sheet"]


def test_liabilities_mean_the_same_in_every_source_and_ebit_needs_pbt_and_finance_costs():
    """Assets minus the owners' equity also when the file reports a total (it leaves out minority interest); the reported total only without an equity line. Without finance costs there is no ebit or ebitda."""
    got = nx.statements(xbrl(extra='<in-bse-fin:Liabilities contextRef="I1">410</in-bse-fin:Liabilities>'), END)
    assert got["balance-sheet"]["total_liabilities"] == 4.2
    body = xbrl(extra='<in-bse-fin:Liabilities contextRef="I1">410</in-bse-fin:Liabilities>').replace(b"EquityAttributableToOwnersOfParent", b"Other").replace(b"in-bse-fin:Equity ", b"in-bse-fin:Other ").replace(b"in-bse-fin:Equity>", b"in-bse-fin:Other>")
    got = nx.statements(body, END)["balance-sheet"]
    assert "equity" not in got and got["total_liabilities"] == 4.1
    got = nx.statements(xbrl().replace(b"FinanceCosts", b"Other"), END)
    assert "ebit" not in got["profit-loss"] and "ebitda" not in got["profit-loss"]
    got = nx.statements(xbrl().replace(b"DepreciationDepletionAndAmortisationExpense", b"Other"), END)
    assert "ebit" in got["profit-loss"] and "ebitda" not in got["profit-loss"]


def test_parse_instance_skips_text_facts_and_requires_facts():
    """A non-numeric fact is dropped and a file with no numeric facts is None."""
    assert nx.parse_instance(b"<a><b>1</b></a>") is None
    inst = nx.parse_instance(xbrl(extra='<in-bse-fin:NameOfTheCompany contextRef="D1">ABC Ltd</in-bse-fin:NameOfTheCompany>'))
    assert inst is not None and all(name != "NameOfTheCompany" for name, _, _ in inst.facts) and inst.contexts["S1"][3] is True and inst.contexts["D1"][3] is False


def test_only_the_filings_own_full_year_counts_even_when_other_periods_come_first():
    """A prior-year fact and a three-month fact listed before the current year's are ignored (period end and 350-380 day length are both required)."""
    quarter = ('<xbrli:context id="Q"><xbrli:entity/><xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-03-31</xbrli:endDate></xbrli:period></xbrli:context>'
               '<in-bse-fin:RevenueFromOperations contextRef="Q">111</in-bse-fin:RevenueFromOperations>')
    prior = '<in-bse-fin:RevenueFromOperations contextRef="D0">9999</in-bse-fin:RevenueFromOperations>'
    assert nx.statements(xbrl(lead=prior + quarter), END)["profit-loss"]["revenue"] == 50.0


def test_rounding_comes_from_the_filings_own_whole_entity_context_not_the_last_one_in_the_file():
    """A later rounding fact tied to the prior-year or a dimensional context must not replace the current-year scale; a header with no context is accepted."""
    prior = '<in-bse-fin:LevelOfRoundingUsedInFinancialStatements contextRef="D0">Crores</in-bse-fin:LevelOfRoundingUsedInFinancialStatements>'
    dimensional = '<in-bse-fin:LevelOfRoundingUsedInFinancialStatements contextRef="S1">Crores</in-bse-fin:LevelOfRoundingUsedInFinancialStatements>'
    assert nx.statements(xbrl(extra=prior + dimensional), END)["profit-loss"]["revenue"] == 50.0
    assert nx.statements(xbrl(lead=prior + dimensional), END)["profit-loss"]["revenue"] == 50.0   # even when they come first
    bare = xbrl().replace(b'LevelOfRoundingUsedInFinancialStatements contextRef="D1"', b"LevelOfRoundingUsedInFinancialStatements")
    assert nx.statements(bare, END)["profit-loss"]["revenue"] == 50.0
    only_prior = xbrl().replace(b"Lakhs", b"Crores").replace(b'LevelOfRoundingUsedInFinancialStatements contextRef="D1"', b'LevelOfRoundingUsedInFinancialStatements contextRef="D0"')
    assert nx.statements(only_prior, END) is None   # declared only for another period: the unit of this filing is unknown, nothing is trusted
    segment_only = xbrl().replace(b"Lakhs", b"Crores").replace(b'LevelOfRoundingUsedInFinancialStatements contextRef="D1"', b'LevelOfRoundingUsedInFinancialStatements contextRef="S1"')
    assert nx.statements(segment_only, END) is None   # a segment-level declaration never sets the whole-entity scale


def test_non_finite_numbers_reject_the_whole_filing():
    """NaN and INF facts (which float() accepts) make the filing unusable instead of reaching the stored lines."""
    for bad in ("NaN", "INF", "-INF"):
        assert nx.statements(xbrl().replace(b">5000<", f">{bad}<".encode()), END) is None
        assert nx.statements(xbrl(assets=bad, claims=bad), END) is None


def test_net_profit_is_the_owners_share_when_the_file_reports_it():
    """Profit attributable to owners of the parent is stored as net_profit (the Moneycontrol convention); otherwise the period profit."""
    got = nx.statements(xbrl(extra='<in-bse-fin:ProfitOrLossAttributableToOwnersOfParent contextRef="D1">650</in-bse-fin:ProfitOrLossAttributableToOwnersOfParent>'), END)
    assert got["profit-loss"]["net_profit"] == 6.5


def test_diagnose_reports_structure_without_values():
    """The diagnosis names the rounding, whether the balance elements exist and their ratio, and carries no statement values; an unparsable file says so."""
    d = nx.diagnose(xbrl(), END)
    assert d["parsed"] and d["roundings"][0][:2] == ["D1", "lakhs"] and d["assets_found"] and d["claims_found"] and d["ratio"] == 1.0 and d["dimensional"] == 1
    assert d["where"]["Assets"] == [["I1", None, None, "2024-03-31", False]] and d["where"]["RevenueFromOperations"][0] == ["S1", "2023-04-01", "2024-03-31", None, True]
    assert len(d["first_contexts"]) == 4 and "5000" not in str(d) and "1000.0" not in str(d)
    assert nx.diagnose(b"junk", END)["parsed"] is False
    assert nx.diagnose(xbrl().replace(b"EquityAndLiabilities", b"X"), END)["claims_found"] is False
    assert nx.diagnose(xbrl().replace(b"Assets", b"Y"), END)["ratio"] is None


def test_quarter_format_file_has_no_annual_pl_and_is_refused_not_rescaled():
    """An ABB-shaped file whose P&L sits only in a three-month context (balance sheet fine) is refused, and the diagnosis says there is no 12-month P&L."""
    q = (xbrl(prior=False, dim=False).replace(b"2023-04-01", b"2024-01-01"))
    assert nx.diagnose(xbrl(), END)["annual_pl"] is True
    assert nx.diagnose(q, END)["annual_pl"] is False and nx.diagnose(q, END)["ratio"] == 1.0
    assert nx.statements(q, END) is None


PL_NAMES = [b"RevenueFromOperations", b"OtherIncome", b"FinanceCosts", b"DepreciationDepletionAndAmortisationExpense", b"ProfitBeforeTax", b"ProfitLossForPeriod", b"BasicEarningsLossPerShare"]


def only_pl(keep: bytes, body: bytes) -> bytes:
    """`body` with every P&L element name except `keep` renamed to something unmapped."""
    for name in PL_NAMES:
        if name != keep:
            body = body.replace(name, b"Zz" + name)
    return body


def test_annual_pl_counts_each_pl_element_statements_accepts():
    """Each P&L element alone (including EPS) in a year-length context counts as an annual P&L; the same element in a quarter does not."""
    year, quarter = xbrl(prior=False, dim=False), xbrl(prior=False, dim=False).replace(b"2023-04-01", b"2024-01-01")
    for keep in PL_NAMES:
        assert nx.diagnose(only_pl(keep, year), END)["annual_pl"] is True, keep
        assert nx.diagnose(only_pl(keep, quarter), END)["annual_pl"] is False, keep


def test_pl_day_spans_use_every_fact_not_the_sampled_where_list():
    """Seven dimensional revenue facts listed first do not hide the whole-entity year span; undated and dimensional contexts never count; a quarter shows 91."""
    many = "".join('<in-bse-fin:RevenueFromOperations contextRef="S1">1</in-bse-fin:RevenueFromOperations>' for _ in range(7))
    d = nx.diagnose(xbrl(prior=False, dim=False, lead=many), END)
    assert d["pl_day_spans"] == [366] and len(d["where"]["RevenueFromOperations"]) == 6
    dim_quarter = ('<xbrli:context id="SQ"><xbrli:entity><xbrli:segment/></xbrli:entity><xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-03-31</xbrli:endDate></xbrli:period>'
                   '<xbrli:scenario><xbrldi:explicitMember dimension="d">m</xbrldi:explicitMember></xbrli:scenario></xbrli:context><in-bse-fin:RevenueFromOperations contextRef="SQ">1</in-bse-fin:RevenueFromOperations>')
    assert nx.diagnose(xbrl(prior=False, dim=False, lead=dim_quarter), END)["pl_day_spans"] == [366]   # a dimensional quarter never counts
    assert nx.diagnose(xbrl(prior=False, dim=False).replace(b"2023-04-01", b"2024-01-01"), END)["pl_day_spans"] == [91]
    assert nx.diagnose(b"junk", END).get("pl_day_spans") is None
