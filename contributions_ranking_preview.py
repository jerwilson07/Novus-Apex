"""Ranking System: offline previews only. No Discord or ledger mutations."""
from dataclasses import dataclass
from pathlib import Path
import json

from contributions_policy import positive_int, normalize_rsn, VerifiedIdentity
from contributions_valuation import CatalogueEntry, value_entry

DRAFT_PATH=Path(__file__).with_name("contributions_ranking_draft.json")

def load_draft(path=DRAFT_PATH):
    with open(path,encoding="utf-8") as handle:
        config=json.load(handle)
    return validate_offline_config(config)

def validate_offline_config(config):
    """Enforce draft-only flags for both disk-loaded and injected configs."""
    flags=config.get("activation") if isinstance(config,dict) else None
    if (not isinstance(flags,dict) or set(flags)!={"observe","award","promote","discord_post"}
            or any(value is not False for value in flags.values())
            or config.get("approved") is not False):
        raise ValueError("Offline draft cannot activate live behavior")
    return config


def _drop_rules(rules):
    unit,minimum,cap=(rules[k] for k in ("gp_per_point","minimum_points","maximum_points_per_person_per_drop"))
    if (rules.get("cap_scope")!="per_eligible_person_after_split"
            or rules.get("rounding")!="half_up_per_person_after_split"
            or rules.get("minimum_award_scope")!="individual_after_split"
            or rules.get("party_split_scope")!="total_party_size"
            or rules.get("minimum_clan_members_in_team")!=2
            or not positive_int(rules.get("minimum_effective_gp"))):
        raise ValueError("Unsupported drop allocation policy")
    if not all(positive_int(v) for v in (unit,minimum,cap)) or minimum>cap:
        raise ValueError("Invalid scoring settings")
    return unit,minimum,cap

def _gp_split(effective_gp,quantity,party_size,ids,rules):
    """One exact arithmetic path for preview and retained-receipt validation."""
    unit,minimum,cap=_drop_rules(rules)
    if (type(effective_gp) is not int or effective_gp<0 or not positive_int(quantity)
            or effective_gp%quantity or not 1<=party_size<=100 or not 1<=len(ids)<=party_size):
        raise ValueError("Invalid verified split")
    # Unit valuation clears the threshold independently. Guest shares and
    # capped excess are never redistributed. Half-up rounding is per person.
    eligible_gp=effective_gp if effective_gp//quantity>=rules["minimum_effective_gp"] else 0
    pool=(2*eligible_gp+unit)//(2*unit)
    denominator=unit*party_size
    points=min(cap,(2*eligible_gp+denominator)//(2*denominator))
    return pool,{did:points for did in sorted(ids) if points>=minimum}

def validate_retained_gp_split(record):
    """Hold stale or malformed GP allocations; never repair an immutable receipt.

    This checks current draft scoring arithmetic, not evidence authenticity or
    policy approval. Historical denials/reversals use the separate ledger path.
    """
    rules=load_draft()["drop"]
    if not isinstance(record,dict):
        raise ValueError("Missing retained drop valuation")
    party=record.get("party")
    if not isinstance(party,list) or not 1<=len(party)<=100:
        raise ValueError("Missing verified party")
    names=set()
    ids=set()
    wom_ids=set()
    clan=[]
    for row in party:
        if not isinstance(row,list) or len(row)!=3:
            raise ValueError("Invalid verified party")
        name,did,wid=row
        if not isinstance(name,str) or not name or normalize_rsn(name)!=name or name in names:
            raise ValueError("Invalid verified party name")
        names.add(name)
        if did is None and wid is None:
            continue
        if not positive_int(did) or not positive_int(wid) or did in ids or wid in wom_ids:
            raise ValueError("Invalid verified clan party")
        ids.add(did)
        wom_ids.add(wid)
        clan.append(row)
    if (not ids or (len(party)>1 and len(ids)<rules["minimum_clan_members_in_team"])
            or record.get("encounter_team_size")!=len(party)
            or record.get("team_size")!=len(ids) or record.get("clan_party")!=clan):
        raise ValueError("Retained party requires reconciliation")
    pool,awards=_gp_split(record.get("effective_gp"),record.get("quantity"),len(party),ids,rules)
    if (not awards or record.get("awards")!=[list(row) for row in sorted(awards.items())]
            or record.get("point_pool")!=pool
            or record.get("per_person_cap")!=rules["maximum_points_per_person_per_drop"]):
        raise ValueError("Retained drop allocation requires reconciliation under current total-party policy")
    return True

@dataclass(frozen=True)
class Participant:
    rsn: str
    identity: VerifiedIdentity | None
    confirmed_guest: bool=False

def preview_drop(entry,quote,quantity,recipient,party,*,verified_party=False,config=None,deduction_quote=None):
    """Calculate hypothetical allocation from trusted normalized inputs only.

    A missing roster is not proof of solo. A repeated Discord identity (e.g. two
    alts) is held for review rather than paying the same person twice.
    Caller must establish item eligibility and membership at time of drop.
    """
    config=load_draft() if config is None else validate_offline_config(config)
    rules=config["drop"]
    unit,minimum,cap=_drop_rules(rules)
    if not positive_int(quantity):
        raise ValueError("Invalid quantity")
    if not isinstance(entry,CatalogueEntry):
        raise TypeError("Verified catalogue entry required")
    recipient=normalize_rsn(recipient)
    if verified_party is not True or not party:
        return {"status":"needs_review","awards":{}}
    party=tuple(party)
    if not 1<=len(party)<=100:
        raise ValueError("Invalid team size")
    names={}
    ids=set()
    wom_ids=set()
    for member in party:
        if not isinstance(member,Participant) or type(member.confirmed_guest) is not bool:
            return {"status":"needs_review","awards":{}}
        name=normalize_rsn(member.rsn)
        if name in names:
            return {"status":"needs_review","awards":{}}
        names[name]=member
        if isinstance(member.identity,VerifiedIdentity) and member.identity.eligible_for_cp() and not member.confirmed_guest:
            if member.identity.discord_id in ids or member.identity.wom_id in wom_ids:
                return {"status":"needs_review","awards":{}}
            ids.add(member.identity.discord_id)
            wom_ids.add(member.identity.wom_id)
        elif not (member.confirmed_guest is True and member.identity is None):
            return {"status":"needs_review","awards":{}}
    if recipient not in names:
        return {"status":"needs_review","awards":{}}
    owner=names[recipient]
    if owner.confirmed_guest:
        return {"status":"ineligible_recipient","awards":{}}
    # Solo requires the eligible recipient; duo requires two clan members.
    # Teams of three or more require at least two clan members. Confirmed
    # guests count in the split but never receive points.
    if len(party)>1 and len(ids)<rules["minimum_clan_members_in_team"]:
        return {"status":"ineligible_party","awards":{}}
    if entry.fixed_points is not None:
        if quantity!=1:
            return {"status":"needs_review","awards":{}}
        return {"status":"preview","awards":{owner.identity.discord_id:entry.fixed_points}}
    gp=value_entry(entry,quote,deduction_quote=deduction_quote)
    if gp is None:
        return {"status":"missing_valuation","awards":{}}
    pool,awards=_gp_split(gp*quantity,quantity,len(party),ids,rules)
    return {"status":"preview","effective_gp":gp*quantity,"team_size":len(ids),
            "point_pool":pool,"per_person_cap":cap,"awards":awards}

def preview_rank(rank,completed_months,points,*,verified_active=False,achievement_verified=False,ca_tier=None,raid_kc=None,config=None):
    """Check a single rank gate; existing tenure rules remain Sync's authority.
    Staff approvals are never granted here. Null thresholds stay unresolved.
    """
    config=load_draft() if config is None else validate_offline_config(config)
    gates=config["rank_gates"]+config["skill_gates"]
    gate=next((g for g in gates if g["rank"]==rank),None)
    if gate is None:
        raise ValueError("Unknown rank")
    approval=gate.get("approval")
    if gate in config["rank_gates"] and approval not in ("existing","automatic","staff","moderator_or_higher","council_founder"):
        raise ValueError("Unknown or missing membership approval gate")
    if gate in config["skill_gates"] and (not isinstance(gate.get("achievement"),str) or not gate["achievement"].strip()):
        raise ValueError("Missing skill achievement gate")
    required=gate["points"]
    if (verified_active is not True or type(completed_months) is not int or completed_months<0
        or type(points) is not int or points<0 or type(required) is not int or required<0):
        return {"status":"pending_policy_or_evidence"}
    if type(gate["months"]) is not int or gate["months"]<0:
        raise ValueError("Invalid tenure gate")
    missing_months=max(0,gate["months"]-completed_months)
    missing_points=max(0,required-points)
    achievement_ok="achievement" not in gate or achievement_verified is True
    # Prestige evidence must be verified by the caller, from one eligible account.
    # Missing/invalid data must never qualify a member; do not infer KC or CA tier.
    tiers={"easy":1,"medium":2,"hard":3,"elite":4,"master":5,"grandmaster":6}
    minimum_tier=gate.get("minimum_ca_tier")
    required_raids=gate.get("minimum_raid_kc",{})
    if minimum_tier is not None and minimum_tier not in tiers:
        raise ValueError("Invalid CA tier gate")
    if not isinstance(required_raids,dict) or any(type(v) is not int or v<=0 for v in required_raids.values()):
        raise ValueError("Invalid raid gate")
    ca_known=minimum_tier is None or (isinstance(ca_tier,str) and ca_tier in tiers)
    ca_ok=minimum_tier is None or (ca_known and tiers[ca_tier]>=tiers[minimum_tier])
    raid_remaining={}
    for key,minimum in required_raids.items():
        value=raid_kc.get(key) if isinstance(raid_kc,dict) else None
        raid_remaining[key]=max(0,minimum-value) if type(value) is int and value>=0 else None
    if missing_months or missing_points or not achievement_ok or (ca_known and not ca_ok) or any(v is not None and v>0 for v in raid_remaining.values()):
        status="not_eligible"
    elif not ca_known or any(v is None for v in raid_remaining.values()):
        status="pending_policy_or_evidence"
    elif gate.get("approval")=="existing":
        status="existing_membership_only"
    elif gate.get("approval") in ("staff","moderator_or_higher","council_founder") or "achievement" in gate:
        status="review_required"
    else:
        status="eligible_preview"
    return {"status":status,"months_remaining":missing_months,"points_remaining":missing_points,
            "achievement_verified":achievement_ok,"approval":gate.get("approval","existing_skill_workflow"),
            "ca_requirement_met":ca_ok,"raid_kc_remaining":raid_remaining}

def preview_community_reward(activity,*,verified_active=False,verified_evidence=False,
                             already_awarded=False,won=False,kc_gained=None,content_type=None,
                             config=None):
    """Offline preview only; caller must verify event, recipient and award history.
    For competition, use one award per competition/member, replacing participation
    with winner credit rather than stacking. Boosts use one member/month key.
    """
    config=load_draft() if config is None else validate_offline_config(config)
    rules=config["community"]
    if (verified_active is not True or verified_evidence is not True
            or type(already_awarded) is not bool or type(won) is not bool):
        return {"status":"pending_evidence","points":0}
    if already_awarded:
        return {"status":"duplicate","points":0}
    if activity in ("botw","rotw"):
        if content_type not in rules["competition_minimum_kc"] or (activity=="rotw")!=(content_type=="raid"):
            return {"status":"pending_evidence","points":0}
        if type(kc_gained) is not int or kc_gained<0:
            return {"status":"pending_evidence","points":0}
        # Winners must have a verified positive score; the participation minimum
        # applies to ordinary participants. The adapter must verify WOM results.
        minimum=1 if won else rules["competition_minimum_kc"][content_type]
        if kc_gained<minimum:
            return {"status":"not_eligible","points":0}
        key=activity+("_winner" if won else "_participation")
    elif activity in ("standard_event_attendance","geotw_attendance","event_host",
                       "learner_raid_teacher","successful_recruitment","member_of_month",
                       "server_boost"):
        key=activity
    else:
        raise ValueError("Unknown community reward")
    if rules["winner_stacks"] is not False:
        raise ValueError("Competition rewards must not stack")
    points=rules[key]
    if key=="server_boost":
        points=min(points,rules["server_boost_cap_per_member_month"])
    if type(points) is not int or points<0:
        raise ValueError("Invalid reward")
    return {"status":"preview","points":points}

def preview_rank_transition(rank,*,held_at_launch=False,completed_months=None,
                            points=None,verified_active=False,achievement_verified=False,
                            ca_tier=None,raid_kc=None,config=None):
    """Read-only launch decision; never modify roles or treat missing evidence as zero."""
    config=load_draft() if config is None else validate_offline_config(config)
    membership=[g["rank"] for g in config["rank_gates"]]
    skills=[g["rank"] for g in config["skill_gates"]]
    if rank not in membership+skills:
        raise ValueError("Unknown rank")
    if verified_active is not True or type(held_at_launch) is not bool:
        return {"status":"pending_policy_or_evidence"}
    policy=config["transition"]
    if policy.get("membership_launch_mode")=="squire_retroactive_placement" and held_at_launch:
        if rank in membership:
            return {"status":"migration_evidence_required"}
        if policy.get("preserve_held_skill_ranks") is True:
            return {"status":"grandfathered","starting_rank":rank}
    elif (held_at_launch is True and policy["grandfather"] is True
            and rank not in policy["grandfather_exceptions"]):
        if rank in membership:
            cap=membership.index(policy["grandfather_membership_max_rank"])
            retained=membership[min(membership.index(rank),cap)]
            return {"status":"grandfathered" if retained==rank else "launch_cap",
                    "starting_rank":retained}
        return {"status":"grandfathered","starting_rank":rank}
    return preview_rank(rank,completed_months,points,verified_active=verified_active,
                        achievement_verified=achievement_verified,ca_tier=ca_tier,
                        raid_kc=raid_kc,config=config)

def preview_migration_placement(completed_months,retroactive_points,*,verified_active=False,
                                ca_tier=None,raid_kc=None,config=None):
    """Find the highest consecutive automatic gate; staff gates remain review-only."""
    config=load_draft() if config is None else validate_offline_config(config)
    if (verified_active is not True or type(completed_months) is not int or completed_months<0
            or type(retroactive_points) is not int or retroactive_points<0):
        return {"status":"pending_policy_or_evidence"}
    ranks=config["rank_gates"]
    if ranks[0]["rank"]!="squire":
        raise ValueError("Migration baseline must be Squire")
    candidate="squire"
    next_gate=None
    for gate in ranks[1:]:
        name=gate["rank"]
        preview=preview_rank(name,completed_months,retroactive_points,verified_active=True,
                            ca_tier=ca_tier,raid_kc=raid_kc,config=config)
        if preview["status"]!="eligible_preview":
            next_gate={"rank":name,**preview}
            break
        candidate=name
    return {"status":"migration_preview","starting_rank":candidate,"next_gate":next_gate}


def preview_fixed_reward(item,*,historical=False,verified_active=False,
                         verified_evidence=False,already_awarded=False,
                         prior_item_award=False,config=None):
    """Offline preview; callers verify distinct drops and member-level award history."""
    config=load_draft() if config is None else validate_offline_config(config)
    if item in config.get("excluded_fixed_rewards", ()):
        return {"status":"excluded_by_policy","points":0}
    if item not in config["fixed_points"]:
        raise ValueError("Unknown fixed reward")
    transition=config["transition"]
    if (verified_active is not True or verified_evidence is not True
            or any(type(flag) is not bool for flag in (already_awarded,historical,prior_item_award))):
        return {"status":"pending_evidence","points":0}
    if already_awarded:
        return {"status":"duplicate","points":0}
    if historical and (transition["retroactive_achievements"] is not True
                       or item not in transition["retroactive_achievement_keys"]):
        return {"status":"historical_excluded","points":0}
    if prior_item_award and not (item in ("pvm pet","skilling pet")
                                and transition["repeat_pets_kits"]["pets"] is True):
        return {"status":"duplicate","points":0}
    points=config["fixed_points"][item]
    if type(points) is not int or points<0:
        return {"status":"pending_policy","points":0}
    return {"status":"preview","points":points}

def preview_bingo_reward(*,verified_active=False,verified_contribution=False,
                         placement=None,mvp=False,already_awarded=False,config=None):
    """One base reward per member/event; MVP is an additional award."""
    config=load_draft() if config is None else validate_offline_config(config)
    rules=config["community"]["bingo"]
    if (verified_active is not True or verified_contribution is not True
            or type(already_awarded) is not bool or type(mvp) is not bool):
        return {"status":"pending_evidence","points":0}
    if already_awarded:
        return {"status":"duplicate","points":0}
    if placement is not None and (type(placement) is not int or placement not in (1,2,3)):
        raise ValueError("Unknown podium placement")
    if rules["placement_stacks"] is not False:
        raise ValueError("Bingo placement must replace participation")
    base=rules[{None:"participation",1:"first",2:"second",3:"third"}[placement]]
    return {"status":"preview","points":base+(rules["mvp_bonus"] if mvp else 0)}

def preview_tournament_reward(*,verified_active=False,verified_participation=False,
                              won=False,already_awarded=False,config=None):
    """Default special tournament rewards; custom values require separate approval."""
    config=load_draft() if config is None else validate_offline_config(config)
    rules=config["community"]["special_events"]
    if (verified_active is not True or verified_participation is not True
            or type(already_awarded) is not bool or type(won) is not bool):
        return {"status":"pending_evidence","points":0}
    if already_awarded:
        return {"status":"duplicate","points":0}
    if rules["winner_stacks"] is not False:
        raise ValueError("Tournament winner must replace participation")
    return {"status":"preview","points":rules["tournament_winner" if won else "tournament_participation"]}


def preview_member_progress(current_rank, completed_months, points, *,
                            verified_active=False, ca_tier=None, raid_kc=None):
    """Read-only /points data; the assigned rank is authoritative, not inferred.

    All values must come from verified membership, tenure and ledger sources.
    Missing evidence is not zero. No promotion or role change is performed.
    """
    config = load_draft()
    gates = config["rank_gates"]
    if verified_active is not True:
        return {"status": "membership_unverified"}
    if (type(completed_months) is not int or completed_months < 0
            or type(points) is not int or points < 0):
        return {"status": "progress_unavailable"}
    ranks = [gate["rank"] for gate in gates]
    if current_rank not in ranks:
        return {"status": "rank_unverified"}
    result = {
        "status": "preview", "current_rank": current_rank,
        "lifetime_points": points, "completed_months": completed_months,
        "next_rank": None, "next_requirements": None,
    }
    index = ranks.index(current_rank)
    if index == len(gates) - 1:
        return result
    gate = gates[index + 1]
    check = preview_rank(gate["rank"], completed_months, points,
                         verified_active=True, ca_tier=ca_tier, raid_kc=raid_kc,
                         config=config)
    def progress(value, target):
        return {"current": value, "required": target,
                "remaining": max(0, target-value),
                "fraction": min(1.0, value/target) if target else 1.0}
    minimum_ca = gate.get("minimum_ca_tier")
    known_tiers = {"easy","medium","hard","elite","master","grandmaster"}
    ca = None
    if minimum_ca:
        ca = {"current": ca_tier if isinstance(ca_tier,str) and ca_tier in known_tiers else None,
              "required": minimum_ca,
              "met": check["ca_requirement_met"] if isinstance(ca_tier,str) and ca_tier in known_tiers else None}
    raids = {}
    for key, required in gate.get("minimum_raid_kc",{}).items():
        value = raid_kc.get(key) if isinstance(raid_kc,dict) else None
        raids[key] = (progress(value,required) if type(value) is int and value>=0 else
                      {"current":None,"required":required,"remaining":None,"fraction":None})
    result["next_rank"] = gate["rank"]
    result["next_requirements"] = {
        "status": check["status"],
        "points": progress(points,gate["points"]),
        "tenure": progress(completed_months,gate["months"]),
        "ca": ca, "raids": raids,
        "approval": check["approval"],
        "approval_required": check["approval"] in ("staff","moderator_or_higher","council_founder"),
    }
    return result


def preview_trial_approval(pathway, completed_months, trial_points, *,
                           verified_active_trial=False, pathway_completed=False,
                           deadline_reached=False, config=None):
    """Offline proposal. trial_points must be net reviewed current-episode CP."""
    config=load_draft() if config is None else validate_offline_config(config)
    rule=config["trial_membership"]
    if rule["activation"] is not False or config.get("approved") is not False:
        raise ValueError("Trial proposal must remain offline")
    if pathway not in rule["eligible_pathways"]:
        raise ValueError("Unknown trial pathway")
    required=rule.get("trial_points_required")
    if (verified_active_trial is not True
            or rule.get("points_scope")!="verified_current_trial_window"
            or rule.get("require_completed_months_from_trial_join") is not False
            or rule.get("carry_approved_trial_points_to_member") is not True
            or type(rule.get("graduation_cp_cost")) is not int or rule["graduation_cp_cost"]!=0
            or type(trial_points) is not int or trial_points<0
            or not positive_int(required)
            or type(pathway_completed) is not bool
            or type(deadline_reached) is not bool
            or rule.get("deadline_policy")!="staff_approved_extension_if_pathway_complete_cp_shortfall"):
        return {"status":"pending_policy_or_evidence"}
    # Months are descriptive only. Graduation never consumes points.
    months_remaining=0
    points_remaining=max(0,required-trial_points)
    ready=not points_remaining and pathway_completed
    # An exhausted verified window requires staff review. Do not infer an
    # extension, promote, or remove the trial. An approved effective extension
    # is represented by the caller as a current (not exhausted) window.
    if deadline_reached:
        status=("staff_extension_required" if pathway_completed and points_remaining
                else "deadline_review_required")
    else:
        status="review_required" if ready else "not_eligible"
    return {"status":status,
            "current_rank":rule["entry_rank"],"target_rank":rule["approval_rank"],
            "months_remaining":months_remaining,"points_remaining":points_remaining,
            "trial_points":trial_points,"required_trial_points":required,
            "graduation_cp_cost":0,"carry_approved_trial_points_to_member":True,
            "pathway_completed":pathway_completed,"staff_approval_required":True,
            "deadline_policy":rule["deadline_policy"]}


def preview_pb_reward(placement,run_ms,prior_best_ms,*,verified_active=False,
                      verified_evidence=False,historical=False,already_awarded=False,config=None):
    """Pure per-member preview. Placement is frozen at the original approval."""
    config=load_draft() if config is None else validate_offline_config(config)
    rules=config["pb"]
    if (rules["stack"] is not False or rules["full_reward_per_eligible_participant"] is not True
            or rules["require_personal_improvement"] is not True or rules["placement_at"]!="approval"):
        raise ValueError("Unsupported PB reward policy")
    if (verified_active is not True or verified_evidence is not True
            or type(historical) is not bool or type(already_awarded) is not bool):
        return {"status":"pending_evidence","points":0}
    if historical is True and rules["historical"] is False:
        return {"status":"historical_excluded","points":0}
    if already_awarded is True:
        return {"status":"duplicate","points":0}
    if (not positive_int(run_ms) or run_ms%600 or
            (prior_best_ms is not None and (not positive_int(prior_best_ms) or prior_best_ms%600))):
        return {"status":"pending_evidence","points":0}
    if prior_best_ms is not None and run_ms>=prior_best_ms:
        return {"status":"not_improved","points":0}
    if placement is None or (positive_int(placement) and placement>5):
        return {"status":"outside_top_five","points":0}
    if not positive_int(placement):
        raise ValueError("Invalid PB placement")
    points=rules["placement_points"][str(placement)]
    if not positive_int(points):
        raise ValueError("Invalid PB reward")
    return {"status":"preview","points":points}
