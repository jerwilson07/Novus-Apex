"""Offline catalogue reconciliation validation. Never authorizes live awards."""
import json
from pathlib import Path
from contributions_ranking_preview import load_draft

REVIEW_PATH=Path(__file__).with_name("contributions_catalogue_review.json")

def load_review(path=REVIEW_PATH,*,draft=None):
    draft=load_draft() if draft is None else draft
    with open(path,encoding="utf-8") as handle:
        data=json.load(handle)
    if (data.get("schema_version")!=1 or data.get("approved") is not False
            or data.get("policy_version")!=draft["version"]
            or data.get("valuation",{}).get("maximum_points_per_person_per_drop")!=draft["drop"]["maximum_points_per_person_per_drop"]
            or data["valuation"]["cap_scope"]!=draft["drop"]["cap_scope"]):
        raise ValueError("Stale or non-draft catalogue comparison")
    seen=set()
    used=set()
    for row in data["unique_rows"]:
        source,item,key=(row[k] for k in ("source","item","lookup_key"))
        identity=(source,item.casefold())
        if identity in seen:
            raise ValueError("Duplicate catalogue row")
        seen.add(identity)
        floor=row["website_floor_m"]
        if type(floor) is not int or floor<0:
            raise ValueError("Invalid website floor")
        if key=="megarares":
            if item.casefold().replace("’","'") not in draft["megarares"]:
                raise ValueError("Unmatched market-only item")
            actual=0
        elif key is None:
            actual=None
        else:
            actual=draft["minimum_gp_millions"].get(source,{}).get(key)
            if actual is None:
                raise ValueError("Unmatched bot floor")
            used.add((source,key))
        expected="missing_bot_floor" if actual is None else "matching_drafts" if floor==actual else "conflicting_floors"
        if (row["bot_floor_m"]!=actual or row["review_state"]!=expected
                or row["resolved_floor_m"] is not None or row["canonical_item_ids"]!=[]
                or row["source_item_identity_verified"] is not False):
            raise ValueError("Catalogue comparison drift or unauthorized resolution")
    for source,items in draft["minimum_gp_millions"].items():
        for key,floor in items.items():
            if (source,key) not in used:
                if not any(r["source"]==source and r["item_key"]==key and r["bot_floor_m"]==floor
                           for r in data["bot_only_floors"]):
                    raise ValueError("Unreviewed bot floor")
    fixed_seen=set()
    for row in data["fixed_rows"]:
        key=row["reward"].casefold().replace("’","'")
        if key in fixed_seen:
            raise ValueError("Duplicate fixed reward")
        fixed_seen.add(key)
        actual=draft["fixed_points"].get(key)
        retro=None if actual is None else key in draft["transition"]["retroactive_achievement_keys"]
        site_retro=row["website_retroactive"]
        expected=("missing_bot_reward" if actual is None else
                  "conflicting_points" if actual!=row["website_points"] else
                  "conditional_website_rule" if site_retro in ("Yes*","No*") else
                  "conflicting_retroactivity" if retro!=(site_retro=="Yes") else "matching_drafts")
        if (row["bot_points"]!=actual or row["bot_retroactive"]!=retro
                or row["review_state"]!=expected or row["canonical_unlock_verified"] is not False):
            raise ValueError("Fixed reward comparison drift")
    if set(data["bot_only_fixed_rewards"])!=set(draft["fixed_points"])-fixed_seen:
        raise ValueError("Unreviewed fixed reward")
    return data


IDENTITIES_PATH=Path(__file__).with_name("contributions_catalogue_identities.json")

def load_identities(path=IDENTITIES_PATH,*,review=None):
    """Validate the research-only item mapping against the audited draft rows."""
    review=load_review() if review is None else review
    with open(path,encoding="utf-8") as handle:
        data=json.load(handle)
    if data.get("schema_version")!=1 or data.get("approved") is not False:
        raise ValueError("Identity audit must remain inactive")
    expected={(r["source"],r["item"]) for r in review["unique_rows"]}
    indexed={}
    coverage={}
    for row in data["rows"]:
        key=(row["source"],row["item"])
        item_id=row["item_id"]
        ref=row["reference"]
        if (key not in expected or type(item_id) is not int or item_id<=0 or item_id in indexed
                or not isinstance(ref,str) or not ref.startswith(("https://oldschool.runescape.wiki/w/","https://osrsindex.com/wiki/"))
                or row["identity_status"]!="wiki_item_id_documented"
                or row["encounter_binding"]!="requires_independent_source_verification"
                or row["valuation_status"] not in ("component_valuation_unresolved","draft_floor_review_required")):
            raise ValueError("Invalid or ambiguous catalogue identity")
        coverage.setdefault(key,[]).append(row)
        indexed[item_id]=row
    if set(coverage)!=expected:
        raise ValueError("Incomplete catalogue identity audit")
    for key,rows in coverage.items():
        count={"Vestiges (each)":4,"Soulreaper axe components (each)":4,"Sunfire fanatic pieces (each)":3}.get(key[1],1)
        if len(rows)!=count or (count>1 and len({r.get("variant") for r in rows if r.get("variant")})!=count):
            raise ValueError("Incomplete grouped catalogue row")
    return indexed

def preview_catalogue_entry(source_group,item_id,*,verified_encounter=False,encounter_name=None):
    """Build a catalogue entry only for a matching, documented draft floor.

    The caller supplies a separately verified encounter/group mapping. This
    never authenticates a reported source or authorizes a real award.
    """
    from contributions_valuation import CatalogueEntry
    if verified_encounter is not True or not isinstance(encounter_name,str) or not encounter_name.strip():
        return {"status":"encounter_unverified","entry":None}
    if type(item_id) is not int or item_id<=0:
        raise ValueError("Positive item ID required")
    review=load_review()
    row=load_identities(review=review).get(item_id)
    if row is None or row["source"]!=source_group:
        return {"status":"item_or_source_unresolved","entry":None}
    if row["valuation_status"]=="component_valuation_unresolved":
        return {"status":"component_valuation_unresolved","entry":None}
    rule=next(r for r in review["unique_rows"] if r["source"]==row["source"] and r["item"]==row["item"])
    if rule["review_state"]!="matching_drafts":
        return {"status":"floor_unresolved","entry":None}
    return {"status":"draft_preview","entry":CatalogueEntry(item_id,encounter_name,minimum_gp=rule["bot_floor_m"]*1000000)}
