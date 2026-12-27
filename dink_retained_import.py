"""One-shot, independently retained proof on the Apex volume. No ledger or Discord code."""
import asyncio
import logging
import os
import time
from pathlib import Path
from dink_retained_transport import temporary_config,retained_loader,validate_proof
from dink_receipt_hold import archive_path,store_archive,read_archive

log=logging.getLogger("novus.dink.retained")


def import_once(root,loader,scope,digest,*,expires_at,now=None):
    now=int(time.time()) if now is None else now
    if now>=expires_at:
        raise ValueError("Temporary transfer expired")
    proof=validate_proof(loader(),scope)
    if proof.sha256!=digest:
        raise ValueError("Independent retained image differs from original digest")
    path=archive_path(root,scope[1],scope[2],create=True)
    receipt=(proof.wom_id,proof.received_at,proof.item_id,proof.quantity,
             proof.reported_unit_gp,proof.sha256,proof.image)
    created=store_archive(path,receipt)
    if read_archive(path)!=receipt:
        raise ValueError("Independent retained proof readback failed")
    return {"receipt_at":proof.received_at,"item_id":proof.item_id,"quantity":proof.quantity,
            "sha256":proof.sha256,"screenshot_bytes":len(proof.image),"archive_verified":True,
            "created":created,"cp_writes":0,"public_posts":0}


async def run_retained_import(env=None):
    env=os.environ if env is None else env
    try:
        cfg=temporary_config(env,"CP_DINK_RETAINED_IMPORT_ENABLED")
        if cfg is None:
            return
        scope,key,digest,expires_at=cfg
        root=Path("/data")
        if not os.path.ismount(root) or root.is_symlink():
            raise ValueError("Independent Apex persistent volume required")
        loader=retained_loader(env.get("CP_DINK_RETAINED_HTTPS_ORIGIN",""),key,
            expected_host=env.get("CP_DINK_RETAINED_HTTPS_HOST",""),scope=scope)
    except Exception as exc:
        log.warning("Dink retained proof import config withheld reason=%s",type(exc).__name__)
        return
    import json
    for attempt in range(3):
        try:
            result=await asyncio.to_thread(import_once,root,loader,scope,digest,expires_at=expires_at)
            log.info("Dink independent Apex proof verified summary=%s",json.dumps(result,sort_keys=True,separators=(",",":")))
            return
        except Exception as exc:
            log.warning("Dink independent Apex proof withheld attempt=%d reason=%s",attempt+1,type(exc).__name__)
            if attempt<2:
                await asyncio.sleep(15)
