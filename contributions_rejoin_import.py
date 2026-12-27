"""Opt-in rejoin balance ingestion; transport shared with read-only production probe."""
from collections import Counter
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
from contributions_review_ledger import ReviewLedger
from contributions_rejoin_transport import validate_document,fetch_document,transport_settings,validate_departures,fetch_document_details

def settings(env):
    if env.get("CP_REJOIN_IMPORT_ENABLED")!="true":
        return None
    if env.get("CP_REJOIN_POLICY_APPROVED")!="true":
        raise ValueError("Explicit rejoin balance policy approval required")
    return transport_settings(env)

def ingest(ledger,histories,held_members,snapshot,*,now):
    if (not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot)
        or not 0<=now.timestamp()-snapshot.generated_at<=MAX_AGE_SECONDS):
        raise ValueError("Fresh authenticated membership snapshot required")
    summary=Counter({"source_holds":held_members,"identity_holds":0,"conflicts":0,"grace":0,"reset":0,"duplicate":0})
    for did,episodes in histories.items():
        if snapshot.primary_wom_ids.get(did)!=episodes[0]["wom_id"]:
            summary["identity_holds"]+=1
            continue
        try:
            summary.update(ledger.record_rejoin_history(episodes,snapshot=snapshot,now=now))
        except ValueError:
            summary["conflicts"]+=1
    return dict(summary)

def ingest_v3(ledger,histories,document,snapshot,*,now):
    """Only the authenticated version-3 runtime calls this writer."""
    if (not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot)
            or not 0<=now.timestamp()-snapshot.generated_at<=MAX_AGE_SECONDS):
        raise ValueError("Fresh authenticated membership snapshot required")
    departures=validate_departures(document,int(now.timestamp()),histories)
    summary=Counter({"source_holds":document["held_members"],"identity_holds":0,"conflicts":0,
                     "grace":0,"reset":0,"duplicate":0,"awaiting_grace_evidence":0})
    ordinary={did:rows for did,rows in histories.items() if did not in departures}
    result=ingest(ledger,ordinary,0,snapshot,now=now)
    summary.update(result)
    for did,receipts in departures.items():
        try:
            summary.update(ledger.record_departure_history(histories.get(did,[]),receipts,
                                                          snapshot=snapshot,now=now))
        except ValueError:
            summary["conflicts"]+=1
    return dict(summary)
