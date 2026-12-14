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
