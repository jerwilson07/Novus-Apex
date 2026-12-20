"""Bounded, query-only inventory of the existing reviewed CP ledger.

Classifies possible overlap, never infers achievement identity from a CP amount,
never deletes, changes, reverses, approves or copies historical credits.
"""
from collections import Counter, defaultdict
import json
from contributions_policy import CATEGORIES, positive_int

MAX_ROWS=20000
STATES=("pending","correction","denied","approved","reversed")
UNLOCK_CATEGORIES={"cosmetics","progression"}

def key_for(did,item):
    return "achievement:"+item.replace("'","").replace(" ","_")+":"+str(did)

def inventory(db,current_members,migration_rewards,fixed_rewards):
    # This function receives the same read-only transaction as canonical
    # reconciliation. Never open another connection or modify the ledger.
    subs=db.execute("""SELECT s.event_key,s.submitter,s.category,s.state,s.revision,r.allocation
        FROM reviewed_submissions s LEFT JOIN reviewed_proposals r
        ON r.event_key=s.event_key AND r.revision=s.revision
        ORDER BY s.event_key LIMIT ?""",(MAX_ROWS+1,)).fetchall()
    points=db.execute("""SELECT event_key,discord_id,category,direction,points,revision
        FROM reviewed_points ORDER BY event_key LIMIT ?""",(MAX_ROWS+1,)).fetchall()
    if len(subs)>MAX_ROWS or len(points)>MAX_ROWS:
        raise ValueError("Ledger inventory exceeds bounded review scope")
    by_key=defaultdict(list)
    for row in points:
        by_key[row[0]].append(tuple(row))
    seen=set(); holds=Counter(); state_counts=Counter({k:0 for k in STATES})
    category_cp=Counter({k:0 for k in CATEGORIES})
    issues=0; canonical=excluded=noncanonical=other=0
    fixed_excluded=set(fixed_rewards)-set(migration_rewards)
    for key,submitter,category,state,revision,raw in subs:
        seen.add(key); state_counts[state]+=1
        records=by_key.get(key,[])
        malformed=False
        try:
            parsed=json.loads(raw)
            if not isinstance(parsed,list) or not 1<=len(parsed)<=100:
                raise ValueError()
            allocations={}
            for did,cp in parsed:
                if not positive_int(did) or not positive_int(cp) or did in allocations:
                    raise ValueError()
                allocations[did]=cp
            if category not in CATEGORIES or state not in STATES or not positive_int(submitter) or not positive_int(revision):
                raise ValueError()
        except (TypeError,ValueError):
            allocations={};malformed=True
        recipients=set(allocations)|{r[1] for r in records if positive_int(r[1])}
        positive={};negative={}
        for _,did,cat,direction,cp,rev in records:
            if (not positive_int(did) or cat not in CATEGORIES or cat!=category or direction not in (1,-1)
                    or not positive_int(cp) or rev!=revision):
                malformed=True;continue
            target=positive if direction==1 else negative
            if did in target:
                malformed=True
            target[did]=cp
        if state=="approved":
            malformed|=positive!=allocations or bool(negative)
        elif state=="reversed":
            malformed|=positive!=allocations or negative!=allocations
        else:
            malformed|=bool(records)
        if malformed:
            issues+=1
        # Recognize only exact owner-bound keys. Same value/label is not enough.
        valid_owner=next(iter(recipients)) if len(recipients)==1 else None
        valid_migration=(valid_owner is not None and category in UNLOCK_CATEGORIES
                         and any(key==key_for(valid_owner,item) for item in migration_rewards))
        valid_excluded=(valid_owner is not None and category in UNLOCK_CATEGORIES|{"pets"}
                         and any(key==key_for(valid_owner,item) for item in fixed_excluded))
        if valid_migration:
            canonical+=1
        elif valid_excluded:
            excluded+=1
        elif category in UNLOCK_CATEGORIES or key.startswith("achievement:"):
            noncanonical+=1
            # Denied/reversed records remain inventoried, but a valid zero-net
            # terminal record cannot create a duplicate positive credit.
            if state not in ("denied","reversed") or malformed:
                for did in recipients & current_members:
                    holds[did]+=1
        else:
            other+=1
        if not malformed and state=="approved":
            category_cp[category]+=sum(positive.values())
    issues+=len(set(by_key)-seen)
    summary={"submissions":len(subs),"point_rows":len(points),"canonical":canonical,"excluded":excluded,
             "noncanonical":noncanonical,"other":other,"integrity_issues":issues,
             "states":dict(sorted(state_counts.items())),"net_cp":dict(sorted(category_cp.items())),
             "affected_members":len(holds)}
    return summary,dict(holds)
