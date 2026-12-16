"""Offline permanent-achievement proposal adapter.

All source paths use one immutable member-level reward key, regardless of
RSN, source, policy revision or number of acquired armour pieces.
No command, worker, Discord send or award is enabled here.
"""
from contributions_policy import VerifiedIdentity, positive_int
from contributions_ranking_preview import load_draft, preview_fixed_reward
from contributions_review_ledger import ReviewLedger

ALIASES={
    "ancient blood ornament kit":"blorva",
    "cursed phalanx":"fang ornament kit",
    "dizana's quiver (uncharged)":"dizana's quiver",
    "twisted ancestral colour kit":"twisted ancestral kit",
    "purifying sigil":"radiant oathplate",
}
SOURCES=frozenset(("runeprofile","dink","manual_review"))

def canonical_achievement(value):
    if not isinstance(value,str):
        raise ValueError("Unknown achievement")
    name=" ".join(value.casefold().replace("’","'").split())
    name=ALIASES.get(name,name)
    policy=load_draft()
    if name not in policy["fixed_points"] or name in ("pvm pet","skilling pet"):
        raise ValueError("Not a permanent achievement")
    return name

def achievement_key(discord_id,achievement):
    if not positive_int(discord_id):
        raise ValueError("Stable member ID required")
    name=canonical_achievement(achievement)
    return "achievement:"+str(discord_id)+":"+name.replace("'","").replace(" ","-")

def preview_proposal(identity,achievement,*,source,verified_evidence,historical,
                     evidence_ref,already_awarded=False):
    """Only the trusted future adapter can attest source evidence."""
    if not isinstance(identity,VerifiedIdentity) or not identity.eligible_for_cp():
        raise PermissionError("Verified member or trial required")
    if source not in SOURCES or type(verified_evidence) is not bool or type(historical) is not bool:
        raise ValueError("Explicit evidence provenance required")
    if not isinstance(evidence_ref,str) or not evidence_ref.strip() or len(evidence_ref)>500:
        raise ValueError("Retained evidence reference required")
    name=canonical_achievement(achievement)
    policy=load_draft()
    result=preview_fixed_reward(name,historical=historical,verified_active=True,
                               verified_evidence=verified_evidence,already_awarded=already_awarded,config=policy)
    return {**result,"event_key":achievement_key(identity.discord_id,name),"achievement":name,
            "source":source,"historical":historical,"policy_version":policy["version"],
            "evidence_ref":evidence_ref,"recipient":identity.discord_id,
            "category":"progression" if name in ("master ca","grandmaster ca") else "cosmetics"}

def existing_reward(ledger,identity,achievement):
    """Read-only duplicate check; the ledger primary key also rejects racing writes."""
    if not isinstance(ledger,ReviewLedger) or not isinstance(identity,VerifiedIdentity) or not identity.eligible_for_cp():
        raise PermissionError("Verified member and ledger required")
    key=achievement_key(identity.discord_id,achievement)
    with ledger.transaction() as db:
        row=db.execute("SELECT state,revision FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
    return {"event_key":key,"state":row["state"] if row else None,"revision":row["revision"] if row else None}


def stage_manual_proof(ledger,identity,achievement,*,attestor_id,staff_ids,
                       archived_evidence_ref,proof_kind,historical,observed_at,
                       acquired_at=None,program_started_at=None):
    """Stage a verified manual proof for independent review; never award CP.

    The caller must be a trusted staff adapter that has actually inspected
    retained evidence and verified the member's primary account. The draft
    policy cannot be approved by the review ledger. Historical ownership
    evidence must never create a newly-earned acquisition marker.
    """
    from contributions_policy import utc
    if not isinstance(ledger,ReviewLedger):
        raise TypeError("Review ledger required")
    if not isinstance(identity,VerifiedIdentity) or not identity.eligible_for_cp():
        raise PermissionError("Verified member or trial required")
    if not positive_int(attestor_id) or attestor_id not in staff_ids or attestor_id==identity.discord_id:
        raise PermissionError("Independent staff attestor required")
    if type(historical) is not bool:
        raise ValueError("Explicit historical classification required")
    name=canonical_achievement(achievement)
    if name=="radiant oathplate":
        if proof_kind not in ("radiant_armour","all_five_sigils"):
            raise ValueError("Radiant armour or all five sigils must be verified")
    elif proof_kind!="verified_unlock":
        raise ValueError("Verified unlock evidence required")
    if not isinstance(archived_evidence_ref,str) or not archived_evidence_ref.startswith("achievement-proof:") or len(archived_evidence_ref)>500 or not archived_evidence_ref.removeprefix("achievement-proof:").strip():
        raise ValueError("Archived achievement proof required")
    observed=utc(observed_at)
    if historical:
        if acquired_at is not None and utc(acquired_at)>observed:
            raise ValueError("Acquisition cannot follow observation")
        occurred=observed
    else:
        if acquired_at is None or program_started_at is None:
            raise ValueError("Verified acquisition and CP program start required")
        occurred=utc(acquired_at)
        if not utc(program_started_at)<=occurred<=observed:
            raise ValueError("Acquisition must be during the active CP program")
    prior=existing_reward(ledger,identity,name)
    if prior["state"] is not None:
        return {**prior,"status":"existing_review","points":0}
    proposal=preview_proposal(identity,name,source="manual_review",verified_evidence=True,
                              historical=historical,evidence_ref=archived_evidence_ref)
    if proposal["status"]!="preview" or not positive_int(proposal["points"]):
        return proposal
    key=proposal["event_key"]
    try:
        state=ledger.submit(key,identity.discord_id,proposal["category"],occurred,
                            {identity.discord_id:proposal["points"]},
                            proposal["policy_version"],proposal["evidence_ref"],
                            attestor_id=attestor_id,verified_unlock_acquisition=not historical)
    except ValueError:
        # Concurrent proof from a second source cannot open a second award.
        prior=existing_reward(ledger,identity,name)
        if prior["state"] is not None:
            return {**prior,"status":"existing_review","points":0}
        raise
    return {**proposal,"status":"review_staged","state":state,
            "newly_earned":not historical}
