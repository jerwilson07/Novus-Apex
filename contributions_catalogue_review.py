"""Offline catalogue reconciliation validation. Never authorizes live awards."""
import json
from fractions import Fraction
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
        key=("jalrek-jad" if row["reward"]=="Jal-rek Jad (Jad transmog)"
             else row["reward"].casefold().replace("’","'"))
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
    unconfigured=data.get("unconfigured_fixed_rewards",[])
    if (not isinstance(unconfigured,list) or any(not isinstance(name,str) or not name.strip() for name in unconfigured)
            or len(set(unconfigured))!=len(unconfigured)
            or any(name.casefold().replace("’","'") in draft["fixed_points"] for name in unconfigured)):
        raise ValueError("Unconfigured reward list conflicts with bot policy")
    if {name.casefold().replace("’","\'") for name in unconfigured} != set(draft.get("excluded_fixed_rewards", [])):
        raise ValueError("Excluded fixed rewards are not reconciled with draft policy")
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

# Completed-item quote IDs and encounter identities verified against OSRS Wiki.
# These are preview-only formula mappings, not production award authorization.
# The vestige formula/floor and axe quarter-share were confirmed by Jeremy;
# the axe's 75m minimum remains a draft Council floor.
DT2_COMPONENTS={
    28285: ("Vardorvis",28307,"Ultor ring",Fraction(1),5_000_000),
    28281: ("Duke Sucellus",28313,"Magus ring",Fraction(1),5_000_000),
    28279: ("The Whisperer",28316,"Bellator ring",Fraction(1),5_000_000),
    28283: ("The Leviathan",28310,"Venator ring",Fraction(1),5_000_000),
    28319: ("Vardorvis",28338,"Soulreaper axe",Fraction(1,4),0),
    28321: ("Duke Sucellus",28338,"Soulreaper axe",Fraction(1,4),0),
    28323: ("The Whisperer",28338,"Soulreaper axe",Fraction(1,4),0),
    28325: ("The Leviathan",28338,"Soulreaper axe",Fraction(1,4),0),
}


def dt2_component_rule(item_id):
    row=DT2_COMPONENTS.get(item_id)
    if row is None:
        return None
    encounter,completed,name,share,deduction=row
    return {"encounter":encounter,"completed_item_id":completed,"completed_item":name,
            "component_share_numerator":share.numerator,"component_share_denominator":share.denominator,
            "deduction_gp":deduction,"minimum_gp":50_000_000 if deduction else 75_000_000,
            "formula_confirmed":True,"floor_status":"owner_confirmed" if deduction else "draft_council_review",
            "quote_reference":"https://oldschool.runescape.wiki/w/"+name.replace(" ","_"),
            "approved_for_live_awards":False}


def cloth_component_rule(item_id):
    from contributions_component_preview import CLOTH_ID, GAUNTLETS_ID, BRACELET_ID, CLOTH_FLOOR
    if item_id!=CLOTH_ID:
        return None
    return {"encounter":"Doom of Mokhaiotl","completed_item_id":GAUNTLETS_ID,
            "completed_item":"Confliction gauntlets","deduction_item_id":BRACELET_ID,
            "deduction_item":"Tormented bracelet","component_share_numerator":1,
            "component_share_denominator":1,"deduction_gp":0,"minimum_gp":CLOTH_FLOOR,
            "formula_confirmed":True,"floor_status":"owner_confirmed",
            "approved_for_live_awards":False}


def _encounter_key(value):
    value=" ".join(value.casefold().split())
    return value.removeprefix("the ")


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
    rule=next(r for r in review["unique_rows"] if r["source"]==row["source"] and r["item"]==row["item"])
    component=(dt2_component_rule(item_id) or cloth_component_rule(item_id)) if row["valuation_status"]=="component_valuation_unresolved" else None
    if row["valuation_status"]=="component_valuation_unresolved" and (component is None or source_group not in ("dt2","doom")):
        return {"status":"component_valuation_unresolved","entry":None}
    if rule["review_state"]!="matching_drafts":
        return {"status":"floor_unresolved","entry":None}
    if component is not None:
        if _encounter_key(encounter_name)!=_encounter_key(component["encounter"]):
            return {"status":"item_or_source_unresolved","entry":None}
        if rule["bot_floor_m"]*1_000_000 != component["minimum_gp"]:
            return {"status":"floor_unresolved","entry":None}
        return {"status":"draft_preview","entry":CatalogueEntry(
            item_id,encounter_name,minimum_gp=component["minimum_gp"],
            completed_item_id=component["completed_item_id"],
            component_share=Fraction(component["component_share_numerator"],component["component_share_denominator"]),
            component_deduction_gp=component["deduction_gp"],
            component_deduction_item_id=component.get("deduction_item_id")),
            "component_rule":component}
    return {"status":"draft_preview","entry":CatalogueEntry(item_id,encounter_name,minimum_gp=rule["bot_floor_m"]*1000000)}


def website_alignment_proposal():
    """Produce a complete, offline Council decision packet, not an award catalogue.

    Retain the owner-confirmed bot draft floors; missing floors remain pending. Keep
    research IDs separate from verified encounter bindings. Document verified DT2
    and cloth formula mappings without activating awards; and conditional cosmetic retroactivity is
    not interpreted as permission to award historic points.
    """
    review=load_review()
    identities=load_identities(review=review)
    rows={(r["source"],r["item"]):r for r in review["unique_rows"]}
    items=[]
    for item_id,identity in sorted(identities.items()):
        rule=rows[(identity["source"],identity["item"])]
        component=identity["valuation_status"]=="component_valuation_unresolved"
        items.append({
            "source":identity["source"],"item":identity["item"],
            "variant":identity.get("variant"),"research_item_id":item_id,
            "website_floor_m":rule["website_floor_m"],"old_bot_floor_m":rule["bot_floor_m"],
            "proposed_floor_m":None if component or rule["review_state"]!="matching_drafts" else rule["bot_floor_m"],
            "review_state":rule["review_state"],
            "requires_component_decision":component,
            "component_rule":(dt2_component_rule(item_id) or cloth_component_rule(item_id)) if component else None,
            "encounter_verified":False,"approved":False,
        })
    rewards=[{
        "reward":r["reward"],"proposed_points":r["website_points"],
        "proposed_retroactive":({"Yes":True,"No":False}.get(r["website_retroactive"])),
        "website_restriction":r["website_restriction"],
        "review_state":r["review_state"],"unlock_verified":False,"approved":False,
    } for r in review["fixed_rows"]]
    return {"status":"council_review_required","approved":False,
            "policy_version":review["policy_version"],
            "valuation":dict(review["valuation"]),
            "items":items,"fixed_rewards":rewards,
            "unconfigured_fixed_rewards":list(review.get("unconfigured_fixed_rewards",[])),
            "summary":{"catalogue_rows":len(rows),"item_variants":len(items),
                       "component_decisions":sum(r["requires_component_decision"] for r in items),
                       "floor_conflicts":sum(r["review_state"]=="conflicting_floors" for r in rows.values()),
                       "missing_bot_floors":sum(r["review_state"]=="missing_bot_floor" for r in rows.values()),
                       "missing_fixed_rewards":sum(r["review_state"]=="missing_bot_reward" for r in rewards)}}
