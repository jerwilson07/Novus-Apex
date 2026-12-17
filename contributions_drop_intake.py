"""Draft manual/Dink loot intake. Not registered as a Discord command.

The boundary accepts authenticated member identities from a trusted Discord
adapter or a record from the private Dink observation queue. A claim is
never verified game evidence. Only independently attested evidence plus
the shared catalogue/price resolver may create a pending review.
"""
from dataclasses import dataclass
from contributions_catalogue_review import load_identities
from contributions_dink_review import VerifiedDropEvidence, queue_catalogued_drop
from contributions_membership import MembershipSnapshot
from contributions_policy import normalize_rsn, positive_int


@dataclass(frozen=True)
class ItemChoice:
    item_id: int
    name: str
    source_group: str


def item_choices(query, *, limit=25):
    """Exact catalogue IDs for /drop autocomplete, with Discord's 25-choice cap.

    A searchable identity is not an approved valuation or an eligible reward.
    Fixed unlocks and pets are a separate evidence policy.
    """
    if not isinstance(query,str) or len(query)>100 or type(limit) is not int or not 1<=limit<=25:
        raise ValueError("Invalid autocomplete request")
    query=" ".join(query.casefold().split())
    matches=[]
    for item_id,row in load_identities().items():
        name=row.get("variant") or row["item"]
        normalized=name.casefold()
        if not query or query in normalized or query in row["item"].casefold() or query==str(item_id):
            order=0 if query and query in (normalized,str(item_id)) else 1 if normalized.startswith(query) else 2
            matches.append((order,normalized,item_id,ItemChoice(item_id,name,row["source"])))
    return tuple(row[3] for row in sorted(matches)[:limit])


def _source(value):
    if (not isinstance(value,str) or not value.strip() or len(value)>120
            or any(ord(c)<32 or ord(c)==127 for c in value)):
        raise ValueError("Invalid encounter")
    return value.strip()


def _party(value, recipient):
    if value is None:
        return None
    if not isinstance(value,(list,tuple)) or not 1<=len(value)<=100:
        raise ValueError("Invalid claimed party")
    names=tuple(sorted(normalize_rsn(name) for name in value))
    if len(set(names))!=len(names) or recipient not in names:
        raise ValueError("Ambiguous or missing recipient in party")
    return names


@dataclass(frozen=True)
class DropClaim:
    transport: str
    submitter_id: int
    wom_id: int
    rsn: str
    item: ItemChoice
    quantity: int
    source: str
    reported_party: tuple | None
    reported_team_size: int | None

    def observation(self):
        """Same normalized observation contract for manual and Dink sources."""
        return {"rsn":self.rsn,"source":self.source,
                "items":[{"id":self.item.item_id,"quantity":self.quantity}],
                "party":list(self.reported_party) if self.reported_party is not None else None,
                "party_status":"reported_unverified" if self.reported_party is not None else "unknown",
                "reported_team_size":self.reported_team_size}


def _claim(transport,snapshot,wom_id,submitter_id,rsn,item_id,quantity,source,party,team_size,now):
    if not isinstance(snapshot,MembershipSnapshot) or not all(positive_int(v) for v in
            (wom_id,submitter_id,item_id,quantity,now)):
        raise ValueError("Verified member/account and valid item required")
    rsn=normalize_rsn(rsn)
    identity=snapshot.identity(wom_id,now=now)
    if (identity is None or not identity.eligible_for_cp() or identity.discord_id!=submitter_id
            or snapshot.account_names.get(wom_id)!=rsn):
        raise ValueError("Current linked membership required")
    row=load_identities().get(item_id)
    if row is None:
        raise ValueError("Unknown catalogue item")
    if team_size is not None and (not positive_int(team_size) or team_size>100):
        raise ValueError("Invalid reported team size")
    names=_party(party,rsn)
    if names is not None and team_size is not None and len(names)!=team_size:
        raise ValueError("Reported party conflict")
    choice=ItemChoice(item_id,row.get("variant") or row["item"],row["source"])
    return DropClaim(transport,submitter_id,wom_id,rsn,choice,quantity,_source(source),names,team_size)


def manual_claim(snapshot,*,authenticated_discord_id,item_id,quantity,source,party,now):
    """Prepare the fallback claim for the interaction's verified primary account.

    Explicitly enter the full party including yourself; a single-name party
    is only a solo claim, not independently established solo evidence.
    The caller must retain the submitted screenshot for staff attestation.
    """
    if not isinstance(snapshot,MembershipSnapshot) or not positive_int(authenticated_discord_id):
        raise ValueError("Authenticated Discord member required")
    wom_id=snapshot.primary_wom_ids.get(authenticated_discord_id)
    if wom_id is None or party is None:
        raise ValueError("Linked primary and explicit party required")
    return _claim("manual",snapshot,wom_id,authenticated_discord_id,
                  snapshot.account_names[wom_id],item_id,quantity,source,party,None,now)


def dink_claim(snapshot,metadata,*,item_id,now):
    """Normalize an item from a trusted, persisted observation-only receiver record.

    Never pass a client request here. The receiver has already matched the
    revocable token and WOM account; the record still proves no game event.
    """
    if (not isinstance(snapshot,MembershipSnapshot) or not isinstance(metadata,dict)
            or metadata.get("type")!="LOOT" or metadata.get("status")!="membership_matched_unverified_origin"
            or not positive_int(metadata.get("wom_id")) or not positive_int(item_id)):
        raise ValueError("Authenticated observation required")
    if not positive_int(now):
        raise ValueError("Valid clock required")
    extra=metadata.get("extra")
    if not isinstance(extra,dict) or extra.get("loot_evidence_invalid") is True:
        raise ValueError("Invalid persisted loot evidence")
    items=extra.get("items")
    if not isinstance(items,list) or not 1<=len(items)<=100:
        raise ValueError("Valid observed items required")
    quantities={}
    for row in items:
        if (not isinstance(row,dict) or not positive_int(row.get("id"))
                or not positive_int(row.get("quantity")) or row["id"] in quantities):
            raise ValueError("Ambiguous observed items")
        quantities[row["id"]]=row["quantity"]
    if item_id not in quantities:
        raise ValueError("Selected item absent from observation")
    wid=metadata["wom_id"]
    identity=snapshot.identity(wid,now=now)
    if identity is None:
        raise ValueError("Current linked membership required")
    return _claim("dink",snapshot,wid,identity.discord_id,metadata.get("rsn"),item_id,
                  quantities[item_id],extra.get("source"),extra.get("reported_party"),
                  extra.get("reported_team_size"),now)


def queue_verified_claim(ledger,claim,evidence,snapshot,*,verified_encounter,attestor_id,
                         staff_ids,latest_prices,now,launch_at,before_submit=None):
    """Both transports enter the identical pending-review queue and event key.

    The trusted caller separately verifies the claimed event, party and proof,
    supplies its canonical event identity, and authenticates the staff
    attestor. No claim hash, message ID, KC or client quote establishes that.
    """
    def hold(reason):
        return {"status":"needs_review","reason":reason,"awards":{}}
    if not isinstance(claim,DropClaim) or not isinstance(evidence,VerifiedDropEvidence):
        raise TypeError("Claim and independently verified evidence required")
    if claim.transport not in ("manual","dink"):
        return hold("unknown claim transport")
    try:
        current=_claim(claim.transport,snapshot,claim.wom_id,claim.submitter_id,claim.rsn,
                       claim.item.item_id,claim.quantity,claim.source,claim.reported_party,
                       claim.reported_team_size,now)
    except (ValueError,TypeError,AttributeError):
        return hold("current identity or claim unresolved")
    if current!=claim:
        return hold("claim no longer matches current catalogue or identity")
    if (evidence.recipient_wom_id,evidence.item_id,evidence.quantity,evidence.source)!=(
            claim.wom_id,claim.item.item_id,claim.quantity,claim.source):
        return hold("claim conflicts with independently verified evidence")
    try:
        return queue_catalogued_drop(ledger,claim.observation(),evidence,snapshot,
            source_group=claim.item.source_group,verified_encounter=verified_encounter,
            attestor_id=attestor_id,staff_ids=staff_ids,latest_prices=latest_prices,now=now,
            launch_at=launch_at,before_submit=before_submit)
    except ValueError as exc:
        if str(exc) in ("Conflicting duplicate evidence","Conflicting source attestor",
                        "Conflicting drop valuation evidence"):
            return hold("canonical event already retained with conflicting evidence")
        raise
