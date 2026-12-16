"""Explicit Dink routing worker. Never treats imported observations as awards."""
import asyncio
import json
import sqlite3
from contextlib import closing
from contributions_dink_intake import DinkIntakeRouter
from contributions_dink_bridge import read_observation
from contributions_policy import positive_int
from dink_observation_exchange import ImportedObservations

class DinkRouting:
    def __init__(self,imports,router):
        if not isinstance(imports,ImportedObservations) or not isinstance(router,DinkIntakeRouter):
            raise TypeError("Durable imported observation and intake stores required")
        self.imports=imports
        self.router=router
        from contributions_dink_personal import PersonalDinkRouter
        self.personal=PersonalDinkRouter(router.intake)
        self.lock=asyncio.Lock()
        with closing(sqlite3.connect(router.intake.path,timeout=15)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS dink_routing_receipts (
                record_id INTEGER PRIMARY KEY,state TEXT NOT NULL,detail TEXT NOT NULL)""")
    def pending(self,limit=25):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid routing batch")
        # Never copy screenshot blobs into the routing scan.
        with closing(sqlite3.connect(self.router.intake.path,timeout=15)) as db:
            db.execute("ATTACH DATABASE ? AS incoming",(str(self.imports.path),))
            return db.execute("""SELECT o.id,o.metadata,o.screenshot IS NOT NULL
                FROM incoming.observations o WHERE NOT EXISTS
                (SELECT 1 FROM dink_routing_receipts r WHERE r.record_id=o.id)
                ORDER BY o.id LIMIT ?""",(limit,)).fetchall()
    def finish(self,record_id,state,detail):
        with closing(sqlite3.connect(self.router.intake.path,timeout=15)) as db,db:
            db.execute("INSERT OR IGNORE INTO dink_routing_receipts VALUES (?,?,?)",(record_id,state,detail))
    async def route_pending(self,runtime,limit=25):
        async with self.lock:
            if runtime.registry is None:
                return []
            rows=await asyncio.to_thread(self.pending,limit)
            if not rows:
                return []
            snapshot=await runtime.snapshot_provider()
            results=[]
            for ident,raw,has_proof in rows:
                meta=json.loads(raw)
                if not has_proof:
                    await asyncio.to_thread(self.finish,ident,"held","Screenshot missing")
                    results.append((ident,"held"))
                    continue
                if meta.get("type")!="LOOT":
                    from contributions_dink_personal import personal_keys
                    keys=personal_keys(meta)
                    if not keys:
                        await asyncio.to_thread(self.finish,ident,"held","Unsupported or ambiguous personal event")
                        results.append((ident,"held"))
                        continue
                    try:
                        outcomes=[await asyncio.to_thread(self.personal.route,self.imports.queue,ident,key,snapshot,runtime.catalogue.current) for key in keys]
                    except PermissionError:
                        await asyncio.to_thread(self.finish,ident,"held","Personal account identity unresolved")
                        results.append((ident,"held"))
                        continue
                    except Exception:
                        results.append((ident,"retry"))
                        continue
                    state="routed" if all(r["state"]=="staged" for r in outcomes) else "held"
                    await asyncio.to_thread(self.finish,ident,state,",".join(r["state"] for r in outcomes))
                    results.append((ident,state))
                    continue
                items=meta.get("extra",{}).get("items",[])
                outcome=[]
                try:
                    for item in items:
                        item_id=item.get("id")
                        if not positive_int(item_id):
                            continue
                        if runtime.registry.resolve(item_id) is None:
                            outcome.append("unclassified")
                            continue
                        if item.get("quantity")!=1:
                            outcome.append("quantity_review")
                            continue
                        result=await asyncio.to_thread(self.router.route,self.imports.queue,ident,item_id,snapshot,runtime.catalogue.current)
                        outcome.append(result["state"])
                except Exception:
                    # Partial routing is safe to retry: individual source
                    # claims are immutable and idempotent.
                    results.append((ident,"retry"))
                    continue
                state="routed" if outcome and all(s=="staged" for s in outcome) else "held"
                await asyncio.to_thread(self.finish,ident,state,",".join(outcome) or "No eligible classified item")
                results.append((ident,state))
            return results
    def held(self,limit=25):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid held batch")
        with closing(sqlite3.connect(self.router.intake.path,timeout=15)) as db:
            db.row_factory=sqlite3.Row
            return [dict(r) for r in db.execute("""SELECT record_id,item_id,state,reason,intake_id
                FROM dink_intake_sources WHERE state IN ('held','duplicate_candidate')
                ORDER BY record_id,item_id LIMIT ?""",(limit,)).fetchall()]
