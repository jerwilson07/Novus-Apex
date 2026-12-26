"""Read-only rank and launch impact simulation. Never grant or remove roles.

Actual rank, completed tenure months, achievement verification and prestige
evidence are supplied by trusted adapters. Missing inputs remain unresolved.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from contributions_membership import MembershipSnapshot
from contributions_policy import positive_int, utc
from contributions_reports import ContributionReports
from contributions_ranking_preview import load_draft, preview_rank, preview_rank_transition, preview_trial_approval, preview_migration_placement

@dataclass(frozen=True)
class MemberRankEvidence:
    discord_id: int
    current_rank: str | None
    completed_months: int | None
    held_skill_ranks: tuple = ()
    verified_achievements: frozenset = frozenset()
    ca_tier: str | None = None
    raid_kc: dict | None = None
    prestige_wom_id: int | None = None
    trial_pathway: str | None = None
    trial_pathway_completed: bool | None = None
    # Independently verified current episode dates, including any authorized
    # extension. Legacy snapshots lacking exact dates remain pending.
    trial_episode_id: int | None = None
    trial_started_at: datetime | None = None
    trial_deadline: datetime | None = None
    effective_tenure_date: object | None = None
    trial_review_episode_id: int | None = None
    trial_review_started_at: datetime | None = None
    trial_review_deadline: datetime | None = None

def _retroactive_evidence(db,did,config,ca,manual_states=None):
    """Read canonical permanent rewards; do not infer missing cosmetic inventory."""
    approved={}
    projected={}
    held=[]
    manual_states=manual_states or {}
    keys=config["transition"]["retroactive_achievement_keys"]
    for item in keys:
        key="achievement:"+item.replace("'","").replace(" ","_")+":"+str(did)
        amount=config["fixed_points"][item]
        if type(amount) is not int or amount<=0:
            raise ValueError("Invalid retroactive award")
        verified_ca=(item=="master ca" and ca in ("master","grandmaster")) or (item=="grandmaster ca" and ca=="grandmaster")
        record=db.execute("SELECT state,category FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
        if record is not None:
            if record[0]=="approved" and record[1] in ("progression","cosmetics"):
                credits=db.execute("SELECT discord_id,category,SUM(direction*points) FROM reviewed_current_points WHERE event_key=? GROUP BY discord_id,category",(key,)).fetchall()
                if len(credits)==1 and tuple(credits[0])==(did,record[1],amount):
                    approved[item]=amount
                    continue
            # An existing unresolved decision is not a fresh unawarded achievement.
            held.append(item)
        elif verified_ca or manual_states.get(item)=="verified":
            projected[item]=amount
        elif item in manual_states:
            held.append(item)
    return {"approved_cp":sum(approved.values()),"projected_unawarded_cp":sum(projected.values()),
            "approved_achievements":approved,"projected_achievements":projected,
            "held_achievements":held,"inventory_complete":False}


def simulate_launch(reports,snapshot,evidence,*,now=None,manual_archive=None):
    """Preview the Council draft for current eligible identities, without mutation.

    Actual held roles are preserved in the result. Squire-based placement is
    a lower-bound preview pending complete permanent achievement evidence.
    """
    if not isinstance(reports,ContributionReports) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Verified reports and membership required")
    now=utc(now or datetime.now(timezone.utc))
    eligible=reports._eligible(snapshot,now)
    manual={}
    if manual_archive is not None:
        from contributions_manual_achievement import read_manual_migration
        manual=read_manual_migration(manual_archive,snapshot,now=int(now.timestamp()))
    # A cohort must use one ledger read snapshot for totals and all trial
    # balances; concurrent approvals cannot produce mixed-generation output.
    with reports.ledger.transaction() as db:
        return _simulate_launch(reports,snapshot,evidence,now,eligible,db,manual)

def _simulate_launch(reports,snapshot,evidence,now,eligible,db,manual=None):
    manual=manual or {}
    totals=reports._totals(now,db=db)
    if not isinstance(evidence,(list,tuple)):
        raise ValueError("Member evidence sequence required")
    by_id={}
    for row in evidence:
        if not isinstance(row,MemberRankEvidence) or not positive_int(row.discord_id) or row.discord_id in by_id:
            raise ValueError("Ambiguous rank evidence")
        by_id[row.discord_id]=row
    config=load_draft()
    ranks=[g["rank"] for g in config["rank_gates"]]
    skills=[g["rank"] for g in config["skill_gates"]]
    results=[]
    for did in sorted(eligible):
        row=by_id.get(did)
        trial=did in snapshot.active_trials
        points=totals.get(did,{}).get("lifetime",0)
        base={"discord_id":did,"membership":"trial" if trial else "member",
              "reviewed_cp":points,"actual_rank":None if row is None else row.current_rank,
              "authorized_role_changes":[]}
        if did in manual:
            base["manual_achievement_states"]=manual[did]
        if row is None or (not trial and (type(row.completed_months) is not int or row.completed_months<0)):
            results.append({**base,"status":"missing_evidence"})
            continue
        if trial:
            if row.trial_review_episode_id is not None:
                try:
                    deadline=utc(row.trial_review_deadline)
                    projection=reports._trial_notice_snapshot(db,did,snapshot,
                        episode_id=row.trial_review_episode_id,now=now,review_deadline=int(deadline.timestamp()))
                except (TypeError,ValueError,PermissionError,AttributeError):
                    results.append({**base,"status":"missing_trial_window"})
                    continue
                # Expired Sync rows intentionally omit verified pathway
                # completion. Never infer it or flag this trial as ready.
                results.append({**base,"status":"trial_deadline_review","trial_pathway":row.trial_pathway,
                    "pathway_completed":None,"trial":{"status":"deadline_review_required",
                        "trial_points":projection["trial_points"],
                        "required_trial_points":projection["required_trial_points"],
                        "points_remaining":max(0,projection["required_trial_points"]-projection["trial_points"]),
                        "staff_approval_required":True}})
                continue
            if row.trial_pathway not in config["trial_membership"]["eligible_pathways"] or type(row.trial_pathway_completed) is not bool:
                results.append({**base,"status":"missing_trial_evidence","completed_months":row.completed_months,
                                "trial_pathway":row.trial_pathway,"pathway_completed":row.trial_pathway_completed})
                continue
            try:
                trial_points=reports._trial_window_points(db,did,snapshot,started_at=row.trial_started_at,
                    deadline=row.trial_deadline,now=now)
            except (TypeError,ValueError):
                results.append({**base,"status":"missing_trial_window","completed_months":row.completed_months,
                                "trial_pathway":row.trial_pathway,"pathway_completed":row.trial_pathway_completed})
                continue
            preview=preview_trial_approval(row.trial_pathway,row.completed_months,trial_points,
                verified_active_trial=True,pathway_completed=row.trial_pathway_completed,config=config)
            results.append({**base,"status":"trial_preview","trial":preview,
                            "lifetime_cp_after_graduation":points})
            continue
        if (row.current_rank not in ranks or not isinstance(row.held_skill_ranks,tuple)
                or len(set(row.held_skill_ranks))!=len(row.held_skill_ranks)
                or any(rank not in skills for rank in row.held_skill_ranks)
                or not isinstance(row.verified_achievements,frozenset)):
            results.append({**base,"status":"missing_rank_evidence"})
            continue
        # Prestige CA and KC must belong to one currently linked eligible
        # account. A missing or mismatched source cannot qualify a member.
        identity=snapshot.identity(row.prestige_wom_id,now=int(now.timestamp())) if positive_int(row.prestige_wom_id) else None
        prestige_ok=identity is not None and identity.discord_id==did and identity.eligible()
        ca=row.ca_tier if prestige_ok else None
        kc=row.raid_kc if prestige_ok else None
        retro=_retroactive_evidence(db,did,config,ca if row.prestige_wom_id==snapshot.primary_wom_ids.get(did) else None,manual.get(did))
        transition=preview_migration_placement(row.completed_months,
            retro["approved_cp"]+retro["projected_unawarded_cp"],verified_active=True,
            ca_tier=ca,raid_kc=kc,config=config)
        transition.update({"retroactive_evidence":retro,"final_placement_ready":False})
        index=ranks.index(row.current_rank)
        # Check the next gate only: do not bypass intervening approval levels.
        next_gate=None
        if index+1<len(ranks):
            name=ranks[index+1]
            next_gate={"rank":name,**preview_rank(name,row.completed_months,points,
                verified_active=True,ca_tier=ca,raid_kc=kc,config=config)}
        skill_previews={}
        for gate in config["skill_gates"]:
            rank=gate["rank"]
            verified=gate["achievement"] in row.verified_achievements
            skill_previews[rank]=preview_rank_transition(rank,held_at_launch=rank in row.held_skill_ranks,
                completed_months=row.completed_months,points=points,verified_active=True,
                achievement_verified=verified,config=config)
        results.append({**base,"status":"member_preview","completed_months":row.completed_months,
                        "launch_transition":transition,"next_gate":next_gate,"skills":skill_previews})
    summary={"eligible":len(eligible),"members":len(snapshot.active_members),"trials":len(snapshot.active_trials),
             "missing_evidence":sum(r["status"].startswith("missing") for r in results),
             "migration_evidence_incomplete":sum(r["membership"]=="member" for r in results),
             "migration_candidate_distribution":{rank:sum(r.get("launch_transition",{}).get("starting_rank")==rank for r in results) for rank in ranks},
             "next_gate_ready":sum((r.get("next_gate") or {}).get("status") in ("eligible_preview","review_required") for r in results),
             "trial_review_ready":sum(r.get("trial",{}).get("status")=="review_required" for r in results),
             "expired_trial_reviews":sum(r["status"]=="trial_deadline_review" for r in results)}
    return {"policy_version":config["version"],"approved":False,"summary":summary,"members":results}


def simulate_sync_snapshot(reports, snapshot, *, now=None,manual_archive=None):
    """Use authenticated Sync rank and tenure rows without inferring skill proof.

    CA, Diary, raid KC and trial pathway evidence remain unresolved until their
    authoritative adapters supply those inputs. No roles are authorized.
    """
    if not isinstance(snapshot,MembershipSnapshot) or snapshot.rank_evidence is None:
        raise ValueError("Authoritative Sync rank evidence unavailable")
    evidence=[MemberRankEvidence(did,**row) for did,row in snapshot.rank_evidence.items()]
    return simulate_launch(reports,snapshot,evidence,now=now,manual_archive=manual_archive)


async def simulate_with_diary(reports,snapshot,diary_cog,*,now=None,manual_archive=None):
    """Read-only cohort simulation with optional existing proof-verified Diary data.

    Preserve source freshness; unavailable Diary evidence is counted and held,
    never converted to a verified achievement. No member or role is changed.
    """
    import asyncio
    from contributions_diary_evidence import enrich_diary_evidence
    from contributions_membership import MAX_AGE_SECONDS
    now=utc(now or datetime.now(timezone.utc))
    if not isinstance(snapshot,MembershipSnapshot) or snapshot.rank_evidence is None:
        raise ValueError("Authoritative Sync rank evidence required")
    rows=[MemberRankEvidence(did,**row) for did,row in sorted(snapshot.rank_evidence.items())]
    if len(rows)>1000:
        raise ValueError("Cohort exceeds bounded preview")
    sem=asyncio.Semaphore(3)
    async def enrich(row):
        if row.discord_id not in snapshot.active_members:
            return row,False
        async with sem:
            if not 0<=int(datetime.now(timezone.utc).timestamp())-snapshot.generated_at<=MAX_AGE_SECONDS:
                return row,True
            try:
                verified=await asyncio.wait_for(enrich_diary_evidence(diary_cog,snapshot,row,now=now),timeout=5)
                return verified,False
            except Exception:
                return row,True
    if diary_cog is not None:
        values=await asyncio.gather(*(enrich(row) for row in rows))
    else:
        values=[(row,row.discord_id in snapshot.active_members) for row in rows]
    if not 0<=int(datetime.now(timezone.utc).timestamp())-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Cohort snapshot expired; use a fresh bounded preview")
    result=simulate_launch(reports,snapshot,[row for row,_ in values],now=now,manual_archive=manual_archive)
    result["summary"]["diary_lookup_failed_or_skipped"]=sum(held for _,held in values)
    return result


def compare_grandfathering(launch_preview):
    """Compare two superseded launch scenarios on the same completed preview.

    Retain actual membership ranks versus the existing draft Inquisitor cap.
    Never infer missing roles, promote a trial, assign points or authorize edits.
    Return private per-member rows and an aggregate safe for council discussion.
    """
    from collections import Counter
    if (not isinstance(launch_preview,dict) or launch_preview.get("approved") is not False
            or not isinstance(launch_preview.get("members"),list)):
        raise ValueError("Unapproved cohort preview required")
    config=load_draft()
    ranks=[g["rank"] for g in config["rank_gates"]]
    cap=config["transition"]["grandfather_membership_max_rank"]
    if launch_preview.get("policy_version")!=config["version"] or cap not in ranks:
        raise ValueError("Stale grandfathering preview")
    rows=[]
    seen=set()
    retained,limited=Counter(),Counter()
    unresolved=trials=affected=0
    def next_rank(rank):
        index=ranks.index(rank)
        return ranks[index+1] if index+1<len(ranks) else None
    for row in launch_preview["members"]:
        did=row.get("discord_id")
        if not positive_int(did) or did in seen or row.get("authorized_role_changes")!=[]:
            raise ValueError("Ambiguous or authorized migration input")
        seen.add(did)
        if row.get("membership")=="trial":
            trials+=1
            continue
        if row.get("membership")!="member":
            raise ValueError("Invalid membership category")
        actual=row.get("actual_rank")
        if row.get("status")!="member_preview" or actual not in ranks:
            unresolved+=1
            continue
        capped=ranks[min(ranks.index(actual),ranks.index(cap))]
        changed=capped!=actual
        affected+=int(changed)
        retained[actual]+=1
        limited[capped]+=1
        rows.append({"discord_id":did,"actual_rank":actual,
            "retain_current":{"starting_rank":actual,"next_rank":next_rank(actual)},
            "draft_cap":{"starting_rank":capped,"next_rank":next_rank(capped)},
            "affected_by_cap":changed,"reviewed_cp":row["reviewed_cp"],
            "completed_months":row["completed_months"],"authorized_role_changes":[]})
    return {"approved":False,"policy_version":config["version"],"draft_cap":cap,
        "summary":{"members_compared":len(rows),"trials_excluded":trials,
            "missing_member_evidence":unresolved,"members_affected_by_cap":affected,
            "retain_current_distribution":{r:retained[r] for r in ranks},
            "draft_cap_distribution":{r:limited[r] for r in ranks}},
        "private_member_comparison":rows,"authorized_role_changes":[]}

