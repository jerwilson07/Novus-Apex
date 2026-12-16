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
