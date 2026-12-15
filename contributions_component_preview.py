"""Offline component valuation decisions. Never an approved award catalogue."""
from fractions import Fraction
from contributions_valuation import CatalogueEntry, Quote, value_entry

# Research identities checked against OSRS Wiki item records, 2026-12-15.
# A verified encounter, claim and membership are still required separately.
VESTIGES={28285:28307,28281:28313,28279:28316,28283:28310}
AXE_COMPONENTS=frozenset((28319,28321,28323,28325))
AXE_ID=28338
VESTIGE_FLOOR=50_000_000
AXE_FLOOR=75_000_000
VESTIGE_DEDUCTION=5_000_000
CLOTH_ID=31109
GAUNTLETS_ID=31106
BRACELET_ID=19544
CLOTH_FLOOR=50_000_000

def _valid(quote,item_id):
    return isinstance(quote,Quote) and quote.item_id==item_id and type(quote.gp) is int and quote.gp>0

def component_value(item_id,quotes):
    """Return hypothetical effective GP or None for missing/mismatched prices.

    The caller must supply fresh independently sourced Wiki quotes. No network,
    ledger, award, role or Discord operation is performed here.
    """
    if type(item_id) is not int or not isinstance(quotes,dict):
        return None
    if item_id in VESTIGES:
        ring_id=VESTIGES[item_id]
        quote=quotes.get(ring_id)
        return max(VESTIGE_FLOOR,quote.gp-VESTIGE_DEDUCTION) if _valid(quote,ring_id) else None
    if item_id in AXE_COMPONENTS:
        return value_entry(CatalogueEntry(item_id,"dt2",minimum_gp=AXE_FLOOR,
            completed_item_id=AXE_ID,component_share=Fraction(1,4)),quotes.get(AXE_ID))
    if item_id==CLOTH_ID:
        gauntlets,bracelet=quotes.get(GAUNTLETS_ID),quotes.get(BRACELET_ID)
        if not _valid(gauntlets,GAUNTLETS_ID) or not _valid(bracelet,BRACELET_ID):
            return None
        # Wiki-style upgrade difference; demon tears have no GE quote.
        return max(CLOTH_FLOOR,gauntlets.gp-bracelet.gp)
    return None
