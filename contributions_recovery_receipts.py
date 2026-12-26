"""Durable, authenticated receipt for a completed reciprocal recovery rehearsal."""
import hashlib
import hmac
import json
import os
import re
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from contributions_recovery_bundle import canonical, digest, file_size, directory, target_for, publish, scope_valid

DOMAIN=b"novus-recovery-pair-v1\0"
MAX_RECEIPT=8192
KEYS={"source","scope","sha256","bytes","sqlite_verified","isolated_restore_verified",
      "role_snapshot_sha256","created_at"}

def _mac(body,key):
    if not isinstance(key,bytes) or len(key)!=32:
        raise ValueError("Dedicated recovery key required")
    auth_key=hmac.new(key,DOMAIN+b"receipt-key",hashlib.sha256).digest()
    return hmac.new(auth_key,DOMAIN+canonical(body),hashlib.sha256).hexdigest()

def _time(raw):
    if not isinstance(raw,str):
        raise ValueError("Invalid recovery time")
    value=datetime.fromisoformat(raw)
    if value.tzinfo is None or value.utcoffset()!=timedelta(0):
        raise ValueError("Invalid recovery time")
    return value

def _paths(root,scope,require_mount):
    scope_valid(scope,"apex")
    root=Path(root)
    if any(p.is_symlink() or not p.is_dir() for p in (
        root/"novus-recovery",root/"novus-recovery"/"outgoing",root/"novus-recovery"/"incoming")):
        raise ValueError("Retained recovery directories required")
    outgoing=directory(root,"outgoing",require_mount=require_mount)
    incoming=directory(root,"incoming",require_mount=require_mount)
    return outgoing/("pair-"+scope+".json"),target_for(outgoing,"apex",scope),target_for(incoming,"sync",scope)

def _check_pair(pair,scope,apex,sync,*,now):
    if not isinstance(pair,dict) or set(pair)!={"schema","scope","verified_at","apex","sync"} or pair["schema"]!=1 or pair["scope"]!=scope:
        raise ValueError("Invalid reciprocal recovery receipt")
    verified=_time(pair["verified_at"])
    if verified>now:
        raise ValueError("Recovery receipt timestamp is in the future")
    for name,path,count in (("apex",apex,2),("sync",sync,1)):
        r=pair[name]
        if (not isinstance(r,dict) or set(r)!=KEYS or r["source"]!=name or r["scope"]!=scope
                or r["isolated_restore_verified"] is not True or type(r["sqlite_verified"]) is not int
                or r["sqlite_verified"]!=count or type(r["bytes"]) is not int
                or not isinstance(r["sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",r["sha256"])
                or _time(r["created_at"])>verified or r["bytes"]!=file_size(path)
                or not hmac.compare_digest(r["sha256"],digest(path))):
            raise ValueError("Recovery receipt does not match retained checkpoint")
        role=r["role_snapshot_sha256"]
        if name=="apex" and role is not None or name=="sync" and (
            not isinstance(role,str) or not re.fullmatch(r"[0-9a-f]{64}",role)):
            raise ValueError("Missing verified Discord role snapshot")
    return pair

def load_pair(root,scope,key,*,require_mount=True,now=None):
    """Validate authenticated receipt plus both actual retained ciphertexts."""
    path,apex,sync=_paths(root,scope,require_mount)
    if file_size(path)>MAX_RECEIPT or path.stat().st_mode&0o077:
        raise ValueError("Invalid private recovery receipt")
    doc=json.loads(path.read_bytes())
    if (not isinstance(doc,dict) or set(doc)!={"body","mac"} or not isinstance(doc["mac"],str)
            or not hmac.compare_digest(_mac(doc["body"],key),doc["mac"])):
        raise ValueError("Recovery receipt authentication failed")
    return _check_pair(doc["body"],scope,apex,sync,now=now or datetime.now(timezone.utc))

def persist_pair(root,scope,key,apex_receipt,sync_receipt,*,require_mount=True,now=None):
    """Only call after matching HTTPS remote receipt and independent local restore."""
    now=now or datetime.now(timezone.utc)
    path,apex,sync=_paths(root,scope,require_mount)
    if path.exists() or path.is_symlink():
        old=load_pair(root,scope,key,require_mount=require_mount,now=now)
        if old["apex"]!=apex_receipt or old["sync"]!=sync_receipt:
            raise ValueError("Conflicting immutable recovery receipts")
        return old
    pair={"schema":1,"scope":scope,"verified_at":now.isoformat(timespec="microseconds"),
          "apex":apex_receipt,"sync":sync_receipt}
    _check_pair(pair,scope,apex,sync,now=now)
    raw=canonical({"body":pair,"mac":_mac(pair,key)})
    if len(raw)>MAX_RECEIPT:
        raise ValueError("Invalid recovery receipt size")
    with tempfile.TemporaryDirectory(prefix=".pair-",dir=path.parent) as tmp:
        staged=Path(tmp)/"receipt.json"
        with staged.open("xb") as f:
            os.fchmod(f.fileno(),0o600)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        publish(staged,path)
    return load_pair(root,scope,key,require_mount=require_mount,now=now)
