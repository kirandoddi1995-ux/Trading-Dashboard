"""What a company of each NSE industry lives from, and what from outside helps or hurts it, in plain words. Fixed general knowledge, written by hand; no figure, no forecast, no signal.

Failure model (written before the code):
- Read as a tip ("oil fell, so buy airlines"): the text says that the market knows it at the same moment, and that one company can differ from its industry.
- An industry NSE adds or renames: nothing is shown, never the words of another one. A test compares the names with NSE's file.
- A one-sided word where both happen (a weak rupee helps exporters and hurts importers of the same industry): such a line says so.
"""
from __future__ import annotations

from typing import Any

UP, DOWN, BOTH = "helps", "hurts", "depends"
# industry -> (how it earns, ((what changes, UP when more of it helps, DOWN when it hurts, BOTH when it depends; why), ...))
ABOUT: dict[str, tuple[str, tuple[tuple[str, str, str], ...]]] = {
    "Financial Services": ("Banks and lenders borrow cheaply and lend for more; insurers, brokers and fund houses earn fees and premiums.", (
        ("Interest rates rise", BOTH, "loans earn more at first, but deposits cost more and people borrow less; lenders without deposits are hurt soonest"), ("More loans are not paid back", DOWN, "the bank must set money aside, and that comes out of the profit"),
        ("The economy grows", UP, "people and companies borrow more and pay back better"), ("Stock markets are busy", UP, "brokers, exchanges and fund houses earn by the trade and by the money they look after"))),
    "Capital Goods": ("They build machines, cables, turbines and defence equipment, mostly to order.", (
        ("Companies and the government invest more", UP, "the orders of today are the sales of the next years"), ("Steel, copper and aluminium get dearer", DOWN, "much is sold at a price fixed long before"), ("Customers pay late", DOWN, "the work is paid from borrowed money until then"), ("A new order is won", UP, "but the profit in it matters more than its size"))),
    "Healthcare": ("They make medicines, much of it for the United States, or run hospitals and laboratories.", (
        ("The rupee gets weaker", BOTH, "medicines sold abroad are paid in dollars; what is imported costs more"), ("The US regulator (FDA) finds fault with a factory", DOWN, "its medicines may be stopped at the border"), ("Prices of older medicines fall in the US", DOWN, "many makers sell the same one"), ("The government limits prices", DOWN, "in India many medicines have a highest price"))),
    "Automobile and Auto Components": ("They make cars, two-wheelers, trucks and tractors, and the parts for them.", (
        ("Loans get dearer", DOWN, "most vehicles are bought with a loan"), ("Steel, aluminium and rubber get dearer", DOWN, "raw materials are the largest cost"), ("A good monsoon", UP, "villages buy more two-wheelers and tractors"), ("Fuel gets dearer", DOWN, "driving costs more; it helps electric ones"), ("The rupee gets weaker", BOTH, "those who export gain, those who import parts lose"))),
    "Fast Moving Consumer Goods": ("They sell soap, biscuits, tea, cigarettes and other things of every day: small amounts, very often.", (
        ("A good monsoon and better village incomes", UP, "a large part is sold in villages"), ("Palm oil, wheat, milk and sugar get dearer", DOWN, "prices on the packet can only follow slowly"), ("Crude oil gets dearer", DOWN, "packing and some soaps are made from it"), ("The tax on tobacco or sugary drinks rises", DOWN, "for those who sell them"))),
    "Chemicals": ("They make chemicals for paints, medicines, farms and factories.", (
        ("China sells more and cheaper", DOWN, "many chemicals have one world price"), ("Crude oil and gas get dearer", DOWN, "both are raw material and fuel"), ("The rupee gets weaker", UP, "many export; those who import their raw material gain less"), ("Customers empty their stores", DOWN, "orders stop for some quarters, and come back later"))),
    "Information Technology": ("They write and run software for companies, mostly in the United States and Europe.", (
        ("The rupee gets weaker", UP, "they are paid in dollars and pay salaries in rupees"), ("The US economy slows", DOWN, "customers put off new projects"), ("Salaries rise", DOWN, "people are the largest cost"), ("US work visas get dearer or fewer", DOWN, "people must be hired there at higher pay"), ("Customers use more AI", BOTH, "new work comes, and old work needs fewer people"))),
    "Consumer Services": ("Shops, hotels, restaurants, travel and delivery apps.", (
        ("People have more money to spend", UP, "these are the things one can also leave out"), ("Festivals, weddings and holidays", UP, "the strong quarters; compare a quarter with the same one a year before"), ("Rents and wages rise", DOWN, "both must be paid on empty days too"), ("A rival gives large discounts", DOWN, "customers of apps change quickly"))),
    "Metals & Mining": ("They dig and melt iron ore, steel, aluminium, zinc and copper, sold at world prices.", (
        ("World metal prices rise", UP, "the price is made in the world market, the costs hardly change"), ("China builds less or sells more steel", DOWN, "it uses and makes about half of the world's steel"), ("Coking coal and power get dearer", DOWN, "both are large costs of melting"), ("The dollar gets stronger", DOWN, "metals usually get cheaper then"), ("India puts a duty on imports", UP, "cheap foreign metal stays away; a duty on exports hurts"))),
    "Power": ("They make electricity, carry it over lines, or sell it to homes and factories.", (
        ("A hot summer", UP, "more electricity is used"), ("Interest rates rise", DOWN, "plants and lines are built with much borrowed money"), ("Coal gets dearer or scarce", DOWN, "where the contract does not pass the cost on"), ("State power companies pay late", DOWN, "they are the largest customers"))),
    "Oil Gas & Consumable Fuels": ("Some take oil, gas and coal out of the ground, others refine it or sell petrol and gas.", (
        ("Crude oil gets dearer", BOTH, "those who produce it gain; those who sell petrol lose when the pump price may not follow"), ("The gap between crude oil and petrol widens", UP, "refineries live from that gap"), ("The government changes a tax or a fixed price", BOTH, "extra taxes on producers came and went with the oil price"), ("The rupee gets weaker", BOTH, "oil is paid in dollars: good for producers, bad for buyers"))),
    "Consumer Durables": ("Air conditioners, fans, kitchen goods, jewellery, watches and shoes.", (
        ("A hot summer", UP, "for fans and air conditioners: one quarter can make the year"), ("Copper, steel and plastic get dearer", DOWN, "raw materials are the largest cost"), ("Gold gets dearer", BOTH, "a jeweller sells fewer grams at a higher price"), ("Loans get dearer", DOWN, "much is bought in instalments"))),
    "Realty": ("They buy land, build homes and offices, and sell or rent them.", (
        ("Home loans get dearer", DOWN, "with the same instalment one can buy only a smaller or cheaper home"), ("More homes are sold before they are built", UP, "the buyers' money pays for the building"), ("Cement, steel and wages get dearer", DOWN, "homes are often sold at a fixed price first"), ("Many unsold homes", DOWN, "money is tied up and prices come under pressure"))),
    "Services": ("Ports, shipping, airlines, logistics, and staff or security for other companies.", (
        ("Fuel gets dearer", DOWN, "for airlines and lorries it is one of the largest costs"), ("More is traded and travelled", UP, "the ships, planes and ports are there already; each extra load is nearly all gain"), ("World freight rates rise", UP, "for those who own ships; who pays for freight loses"), ("The rupee gets weaker", BOTH, "aircraft rents are paid in dollars; ports gain a little"))),
    "Construction": ("They build roads, bridges, metros and factories under contract.", (
        ("The government spends more on building", UP, "it is the largest customer"), ("Elections and the monsoon", DOWN, "orders and work stand still for some months"), ("Steel, cement and bitumen get dearer", DOWN, "unless the contract lets the price follow"), ("Interest rates rise", DOWN, "the work is paid from borrowed money until the customer pays"))),
    "Construction Materials": ("Mostly cement: heavy, cheap, and sold near the factory.", (
        ("More homes and roads are built", UP, "cement cannot be stored for long: it is sold as it is used"), ("Coal and petcoke get dearer", DOWN, "the kilns burn them; fuel is one of the largest costs"), ("The monsoon", DOWN, "building slows from July to September each year"), ("New factories open nearby", DOWN, "the price a bag is made region by region"))),
    "Telecommunication": ("They sell mobile and internet connections, or the towers and equipment for them.", (
        ("The price of a plan rises", UP, "the network costs the same, so nearly all of it is gain"), ("New radio licences (spectrum) must be bought", DOWN, "they cost very much and are paid from debt"), ("Interest rates rise", DOWN, "the debts are large"), ("Customers move to a rival", DOWN, "few sellers share the whole market"))),
    "Textiles": ("They make yarn, cloth, garments and home textiles, much for export.", (
        ("The rupee gets weaker", UP, "exports are paid in dollars"), ("Cotton gets dearer", DOWN, "it is the largest cost; orders are priced before"), ("The US or Europe changes its import duty", BOTH, "what counts is the duty for India against that for Bangladesh, Vietnam and China"), ("Shops abroad sell less", DOWN, "they order a season ahead and cut quickly"))),
    "Media Entertainment & Publication": ("Television, films, cinemas and newspapers, paid by advertisers and viewers.", (
        ("Companies advertise more", UP, "advertising follows the economy; elections and cricket bring more"), ("Viewers move from television to the internet", DOWN, "advertisers follow them"), ("A film does well or fails", BOTH, "one film can change a cinema's quarter"), ("Newsprint gets dearer", DOWN, "for newspapers"))),
    "Diversified": ("Several businesses under one roof, so no single thing moves it.", (
        ("One of its businesses does well or badly", BOTH, "look in the yearly report which one earns the most"), ("It uses the money of one business for another", BOTH, "good when the new one earns more, bad when it only costs"))),
}


def show(st: Any, industry: str | None) -> bool:
    """The words for one industry; False, and nothing drawn, for one that is not known."""
    if (found := ABOUT.get(industry or "")) is None:
        return False
    st.markdown(f"**{industry}.** {found[0]}")
    signs = {UP: ":material/arrow_upward: helps", DOWN: ":material/arrow_downward: hurts", BOTH: ":material/swap_vert: depends"}
    st.markdown("\n".join(f"- **{what}**: {signs[side]}. {why[0].upper()}{why[1:]}." for what, side, why in found[1]))
    st.caption("General knowledge about the whole industry, not about this company: its own yearly report says which of these matter most. Everybody sees an oil price or a rate at the same moment, so the share price has usually moved already. This is no signal.")
    return True
