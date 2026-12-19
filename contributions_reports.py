"""Read-only CP profiles and standings from the staff-approved review ledger.

All ranking data are scoped to a fresh verified membership snapshot. Pending,
denied and reversed points are never counted as positive credit.
"""
from datetime import datetime, timezone, timedelta
from math import ceil
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_policy import GUILD_ID, positive_int, month_bounds, stamp, utc
from contributions_review_ledger import ReviewLedger
from contributions_ranking_preview import load_draft, preview_member_progress
import time

class ContributionReports:
    def __init__(self, ledger):
        if not isinstance(ledger,ReviewLedger):
            raise TypeError("Approved review ledger required")
        self.ledger=ledger

    @staticmethod
    def _eligible(snapshot, now):
        if not isinstance(snapshot,MembershipSnapshot):
            raise ValueError("Verified membership snapshot required")
        if not 0<=int(now.timestamp())-snapshot.generated_at<=MAX_AGE_SECONDS:
            raise ValueError("Membership snapshot expired")
        return snapshot.active_members | snapshot.active_trials

    def _totals(self,now,*,db=None):
        if db is None:
            with self.ledger.transaction() as connection:
                return self._totals(now,db=connection)
        start,end=month_bounds(now)
        as_of=stamp(now)
        rows=db.execute("""SELECT discord_id,category,
              SUM(direction*points) AS lifetime,
              SUM(CASE WHEN retained_pre_reset=0 AND occurred_at>=? AND occurred_at<? THEN direction*points ELSE 0 END) AS monthly
              FROM reviewed_current_points WHERE occurred_at<=?
              GROUP BY discord_id,category""",(start,end,as_of)).fetchall()
        totals={}
        for row in rows:
            lifetime,monthly= row["lifetime"],row["monthly"]
            if min(lifetime,monthly)<0:
                raise ValueError("Invalid net ledger total")
            target=totals.setdefault(row["discord_id"],{"lifetime":0,"monthly":0,"categories":{}})
            target["lifetime"]+=lifetime
            target["monthly"]+=monthly
            if lifetime or monthly:
                target["categories"][row["category"]]={"lifetime":lifetime,"monthly":monthly}
        return totals

    def trial_window_points(self, discord_id, snapshot, *, started_at, deadline, now=None):
        """Net committed CP earned within the caller-verified current trial episode.

        Start is inclusive; deadline is exclusive. No inferred dates, historical
        as-of reconstruction, lifetime fallback or implicit deadline extension.
        This read-only calculation uses current approved/reversed ledger state.
        Cosmetic and achievement credits require independently attested actual
        acquisition dates; retrospective or first-observed dates alone do not qualify.
        """
        now=utc(now or datetime.now(timezone.utc))
        with self.ledger.transaction() as db:
            return self._trial_window_points(db,discord_id,snapshot,started_at=started_at,deadline=deadline,now=now)

    def _trial_window_points(self,db,discord_id,snapshot,*,started_at,deadline,now):
        if (not positive_int(discord_id) or discord_id not in self._eligible(snapshot,now)
                or discord_id not in snapshot.active_trials):
            raise PermissionError("Current verified trial required")
        start,end=utc(started_at),utc(deadline)
        if not start<=now<end:
            raise ValueError("Current trial window unavailable or expired")
        row=db.execute("""SELECT COALESCE(SUM(direction*points),0) AS points
            FROM reviewed_current_points AS p WHERE discord_id=? AND occurred_at>=?
            AND occurred_at<? AND occurred_at<=?
            AND p.retained_pre_reset=0 AND p.category <> 'cosmetics'
            AND (p.category <> 'progression' OR EXISTS (
                SELECT 1 FROM reviewed_unlock_acquisitions AS u
                JOIN reviewed_proposals AS r ON r.event_key=u.event_key AND r.revision=u.revision
                WHERE u.event_key=p.event_key AND u.revision=p.revision
                AND u.acquired_at=p.occurred_at AND u.evidence_ref=r.evidence_ref
            ))""",
            (discord_id,stamp(start),stamp(end),stamp(now))).fetchone()
        points=row["points"]
        if type(points) is not int or points<0:
            raise ValueError("Invalid net trial CP")
        return points

    def trial_notice_snapshot(self, discord_id, snapshot, *, episode_id, now=None, review_deadline=None):
        """Read-only projection for the existing Sync pathway completion notice.

        The caller supplies a fresh authenticated rank snapshot, not a member's
        claims. Only the current episode can be displayed; no promotion decision.
        """
        now=utc(now or datetime.now(timezone.utc))
        with self.ledger.transaction() as db:
            return self._trial_notice_snapshot(db,discord_id,snapshot,episode_id=episode_id,now=now,review_deadline=review_deadline)

    def _trial_notice_snapshot(self, db, discord_id, snapshot, *, episode_id, now, review_deadline=None):
        if not positive_int(episode_id) or discord_id not in self._eligible(snapshot,now):
            raise ValueError("Current eligible trial episode required")
        evidence=(snapshot.rank_evidence or {}).get(discord_id,{})
        if discord_id not in snapshot.active_trials:
            raise PermissionError("Current verified trial required")
        # A staff review must explicitly identify the exact expired deadline.
        # It can never satisfy a current-window graduation projection.
        prefix="trial_" if review_deadline is None else "trial_review_"
        if evidence.get(prefix+"episode_id")!=episode_id:
            raise ValueError("Trial episode mismatch")
        start,end=utc(evidence.get(prefix+"started_at")),utc(evidence.get(prefix+"deadline"))
        if review_deadline is None:
            if not start<=now<end:
                raise ValueError("Current trial window unavailable or expired")
        elif not positive_int(review_deadline) or not start<end<=now or int(end.timestamp())!=review_deadline:
            raise ValueError("Exact expired trial review deadline required")
        # Both balances must come from one SQLite read snapshot. A concurrent
        # staff approval/reversal cannot leave a mixed-generation projection.
        row=db.execute("""SELECT COALESCE(SUM(p.direction*p.points),0) AS lifetime,
            COALESCE(SUM(CASE WHEN p.retained_pre_reset=0 AND p.occurred_at>=? AND p.occurred_at<?
            AND p.category <> 'cosmetics'
            AND (p.category <> 'progression' OR EXISTS (
                SELECT 1 FROM reviewed_unlock_acquisitions AS u
                JOIN reviewed_proposals AS r ON r.event_key=u.event_key AND r.revision=u.revision
                WHERE u.event_key=p.event_key AND u.revision=p.revision
                AND u.acquired_at=p.occurred_at AND u.evidence_ref=r.evidence_ref
            )) THEN p.direction*p.points ELSE 0 END),0) AS trial_points
            FROM reviewed_current_points AS p WHERE p.discord_id=? AND p.occurred_at<=?""",
            (stamp(start),stamp(end),discord_id,stamp(now))).fetchone()
        points,lifetime=row["trial_points"],row["lifetime"]
        if type(points) is not int or type(lifetime) is not int:
            raise ValueError("Invalid CP projection")
        required=load_draft()["trial_membership"]["trial_points_required"]
        if not positive_int(required) or not 0<=points<=lifetime:
            raise ValueError("Inconsistent trial CP projection")
        return {"guild_id":GUILD_ID,"discord_id":discord_id,"episode_id":episode_id,
                "observed_at":int(now.timestamp()),"membership_observed_at":snapshot.generated_at,
                "deadline":int(end.timestamp()),
                "trial_points":points,"lifetime_points":lifetime,"required_trial_points":required}

    def profile(self, discord_id, snapshot, *, now=None, rank=None, completed_months=None,
                ca_tier=None, raid_kc=None):
        now=utc(now or datetime.now(timezone.utc))
        with self.ledger.transaction() as db:
            return self._profile(db,discord_id,snapshot,now=now,rank=rank,completed_months=completed_months,
                                 ca_tier=ca_tier,raid_kc=raid_kc)

    def _profile(self,db,discord_id,snapshot,*,now,rank,completed_months,ca_tier,raid_kc):
        if not positive_int(discord_id) or discord_id not in self._eligible(snapshot,now):
            raise PermissionError("Current eligible membership required")
        totals=self._totals(now,db=db).get(discord_id,{"lifetime":0,"monthly":0,"categories":{}})
        trial=discord_id in snapshot.active_trials
        return {"discord_id":discord_id,"membership":"trial" if trial else "member",
                "as_of":stamp(now),**totals,
                "rank_progress":None if trial or rank is None else preview_member_progress(
                    rank,completed_months,totals["lifetime"],verified_active=True,
                    ca_tier=ca_tier,raid_kc=raid_kc)}

    def rank_profile(self,discord_id,snapshot,*,now=None):
        """Personal rank dashboard from one consistent approved-ledger snapshot."""
        now=utc(now or datetime.now(timezone.utc))
        with self.ledger.transaction() as db:
            return self._rank_profile(db,discord_id,snapshot,now=now)

    def _rank_profile(self,db,discord_id,snapshot,*,now):
        if not positive_int(discord_id) or discord_id not in self._eligible(snapshot,now):
            raise PermissionError("Current eligible membership required")
        row=(snapshot.rank_evidence or {}).get(discord_id,{})
        rank=row.get("current_rank")
        months=row.get("completed_months")
        profile=self._profile(db,discord_id,snapshot,now=now,rank=rank,completed_months=months,
            ca_tier=row.get("ca_tier"),raid_kc=row.get("raid_kc"))
        profile.update(username=snapshot.account_names[snapshot.primary_wom_ids[discord_id]],
            current_rank=rank,completed_months=months)
        trial=profile["membership"]=="trial"
        from contributions_tenure_dates import local_date,tenure_parts,anniversary
        today=local_date(now)
        effective_date=row.get("effective_tenure_date") if not trial else None
        if effective_date is not None:
            elapsed_months,days=tenure_parts(effective_date,today)
            # A snapshot crossing midnight may use the prior day's completed
            # months. Keep the authoritative snapshot gate until refreshed.
            if elapsed_months==months:
                profile["tenure_extra_days"]=days
            else:
                effective_date=None
        start=(row.get("trial_started_at") or row.get("trial_review_started_at")) if trial else None
        earliest=now-timedelta(days=28)
        if trial and start is not None:
            earliest=max(earliest,start)
        # Permanent unlocks (even newly verified ones), pets and one-time
        # progression can reduce the remaining balance, but they are not
        # sustainable recurring CP pace. Net each recurring event/revision
        # first: a fully reversed old award cannot manufacture an activity day.
        pace=db.execute("""WITH net_events AS (
                SELECT event_key,revision,occurred_at,SUM(direction*points) AS net
                FROM reviewed_current_points WHERE discord_id=? AND occurred_at>=? AND occurred_at<=?
                AND retained_pre_reset=0 AND category IN ('drops','events','competitions','bingo')
                GROUP BY event_key,revision,occurred_at
            )
            SELECT COALESCE(SUM(net),0) AS net,
                COALESCE(MIN(net),0) AS smallest_net,
                MIN(CASE WHEN net>0 THEN occurred_at END) AS first_at,
                COUNT(DISTINCT CASE WHEN net>0 THEN substr(occurred_at,1,10) END) AS days
                FROM net_events""",(discord_id,stamp(earliest),stamp(now))).fetchone()
        if pace["smallest_net"]<0:
            raise ValueError("Invalid net recurring award")
        window_days=(now-earliest).total_seconds()/86400
        # Do not extrapolate from a single day or from very new activity.
        observed_days=(now-datetime.fromisoformat(pace["first_at"])).total_seconds()/86400 if pace["first_at"] else 0
        weekly=pace["net"]*7/window_days if window_days>=7 and observed_days>=7 and pace["days"]>=2 and pace["net"]>0 else None
        profile["weekly_pace"]=weekly
        # This is an estimated date of eligibility, never a promised promotion.
        profile["estimated_eligibility_on"]=None
        profile["estimate_uses_cp_pace"]=False
        if trial:
            profile["current_rank"]="trial member"
            profile["trial_days"]=(now-start).days if start is not None else None
            profile["trial_pathway"]=row.get("trial_pathway")
            profile["trial_pathway_completed"]=row.get("trial_pathway_completed") is True
            review_episode=row.get("trial_review_episode_id")
            profile["trial_deadline"]=row.get("trial_review_deadline") if review_episode is not None else row.get("trial_deadline")
            expired=profile["trial_deadline"] is not None and profile["trial_deadline"]<=now
            profile["trial_deadline_expired"]=expired
            profile["trial_progress"]=None
            if row.get("trial_episode_id") is not None:
                try:
                    profile["trial_progress"]=self._trial_notice_snapshot(db,discord_id,snapshot,episode_id=row["trial_episode_id"],now=now)
                except (ValueError,PermissionError):
                    pass
            elif review_episode is not None:
                try:
                    deadline=int(profile["trial_deadline"].timestamp())
                    profile["trial_progress"]=self._trial_notice_snapshot(db,discord_id,snapshot,
                        episode_id=row["trial_review_episode_id"],now=now,review_deadline=deadline)
                except (ValueError,PermissionError,AttributeError):
                    pass
            progress=profile["trial_progress"]
            if expired:
                # Historic-window balance is evidence for staff, not active
                # promotion eligibility or a forecast after trial expiry.
                estimate="Trial deadline passed; staff review required"
            elif progress is None:
                estimate="Trial CP awaiting verification"
            elif not profile["trial_pathway_completed"]:
                estimate="Pending pathway completion"
            else:
                remaining=max(0,progress["required_trial_points"]-progress["trial_points"])
                if remaining==0:
                    estimate="Eligible for staff review"
                elif weekly is None:
                    estimate="Insufficient recent CP history"
                else:
                    weeks=max(1,ceil(remaining/weekly))
                    days=max(1,ceil(remaining*7/weekly))
                    profile["estimated_eligibility_on"]=(today+timedelta(days=days)).isoformat()
                    profile["estimate_uses_cp_pace"]=True
                    estimate=f"About {weeks} week"+("s" if weeks!=1 else "")+" to CP eligibility"
                    # Trial windows are exact timestamps; do not imply a
                    # projected local day guarantees completion before expiry.
                    if now+timedelta(days=days)>=profile["trial_deadline"]:
                        estimate+="; may need an extension"
            profile["promotion_estimate"]=estimate
            return profile
        progress=profile.get("rank_progress")
        if not progress or progress.get("status")!="preview":
            estimate="Rank or tenure awaiting verification"
        elif not progress.get("next_rank"):
            estimate="Highest membership rank reached"
        else:
            req=progress["next_requirements"]
            cp=req["points"]["remaining"]
            months_remaining=req["tenure"]["remaining"]
            tenure_weeks=months_remaining*30.4375/7
            if effective_date is not None:
                eligible_on=anniversary(effective_date,req["tenure"]["required"])
                profile["tenure_eligible_on"]=eligible_on.isoformat()
                tenure_weeks=max(0,(eligible_on-today).days)/7
            other=(req.get("ca") and req["ca"].get("met") is not True) or any(
                r.get("remaining")!=0 for r in req.get("raids",{}).values())
            if other:
                estimate="Pending CA / raid KC requirements"
            elif not cp and not months_remaining:
                estimate="Eligible for staff review" if req["approval_required"] else "Requirements met; awaiting promotion"
            elif cp and weekly is None:
                estimate="Insufficient recent CP history"
            else:
                # Completed calendar months do not specify an exact anniversary.
                # Estimate conservatively from the remaining whole-month count.
                weeks=max(1,ceil(max(cp/weekly if cp else 0,tenure_weeks)))
                cp_days=max(1,ceil(cp*7/weekly)) if cp else 0
                tenure_days=max(0,(eligible_on-today).days) if effective_date is not None else ceil(tenure_weeks*7)
                profile["estimated_eligibility_on"]=(today+timedelta(days=max(1,cp_days,tenure_days))).isoformat()
                profile["estimate_uses_cp_pace"]=bool(cp)
                estimate=f"About {weeks} week"+("s" if weeks!=1 else "")+" to eligibility"
                if req["approval_required"]:
                    estimate+="; staff approval required"
            profile["promotion_estimate"]=estimate
        if not progress or progress.get("status")!="preview" or not progress.get("next_rank"):
            profile["promotion_estimate"]=estimate
        return profile

    def standings(self,snapshot,*,period="monthly",now=None,limit=10):
        now=utc(now or datetime.now(timezone.utc))
        if period not in ("monthly","lifetime") or type(limit) is not int or not 1<=limit<=100:
            raise ValueError("Invalid standings request")
        eligible=self._eligible(snapshot,now)
        totals=self._totals(now)
        entries=sorted(((did,totals[did][period]) for did in eligible
                        if did in totals and totals[did][period]>0),key=lambda r:(-r[1],r[0]))
        result=[]
        previous=None
        for index,(did,points) in enumerate(entries[:limit],1):
            if points!=previous:
                rank=index
            result.append({"rank":rank,"discord_id":did,"points":points,
                           "membership":"trial" if did in snapshot.active_trials else "member"})
            previous=points
        return {"period":period,"as_of":stamp(now),"eligible_count":len(eligible),"entries":result}

