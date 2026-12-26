"""Opt-in private migration authorization commands. Never opens a ledger or
changes roles. Deployment requires independently pinned review/policy digests,
a frozen cutoff and a dedicated signing key. All attachments stay ephemeral.
"""
import io
import json
import re
from datetime import datetime, timezone
from contributions_policy import GUILD_ID, stamp
from contributions_migration_executor import digest
from contributions_migration_authorization import (
    _actor, _reviewed, _canonical, issue_staff_review, issue_council_approval, review_coverage,
)
from novus_roles import STAFF_IDS, COUNCIL_IDS

MAX_BYTES = 1_000_000

def parse_json(raw):
    if len(raw)>MAX_BYTES:
        raise ValueError("Review file too large")
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:
                raise ValueError("Duplicate JSON key")
            out[key]=value
        return out
    return json.loads(raw,object_pairs_hook=unique,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))


def combine_review_files(documents):
    """Accept original individual signed files or previously combined arrays."""
    if not isinstance(documents,list) or not 1<=len(documents)<=3:
        raise ValueError("Select one to three review files")
    reviews=[]
    for document in documents:
        if isinstance(document,dict):
            reviews.append(document)
        elif isinstance(document,list) and document and all(isinstance(v,dict) for v in document):
            reviews.extend(document)
        else:
            raise ValueError("Signed staff review objects required")
    if not 1<=len(reviews)<=5000:
        raise ValueError("Invalid review count")
    _canonical(reviews)  # combined attachment must meet the existing size bound
    return reviews

def configuration(env):
    if env.get("CP_MIGRATION_REVIEW_ENABLED")!="true":
        return None
    fingerprint=env["CP_MIGRATION_REVIEW_FINGERPRINT"]
    policy_hash=env["CP_MIGRATION_APPROVED_POLICY_DIGEST"]
    raw_key=env["CP_MIGRATION_SIGNING_KEY"]
    if not all(re.fullmatch(r"[0-9a-f]{64}",v) for v in (fingerprint,policy_hash,raw_key)):
        raise ValueError("Missing independent migration pins or signing key")
    if raw_key in (fingerprint,policy_hash) or len(set(raw_key))<8:
        raise ValueError("Signing key must be independent")
    # Reject reuse of another configured credential.
    if any(raw_key==v for k,v in env.items() if k!="CP_MIGRATION_SIGNING_KEY"):
        raise ValueError("Signing key reused")
    policy=parse_json(env["CP_MIGRATION_APPROVED_POLICY_JSON"].encode())
    if (digest(policy)!=policy_hash or policy.get("approved") is not True
            or policy.get("activation",{}).get("award") is not True
            or str(policy.get("version","")).startswith(("draft-","council-draft-"))
            or policy.get("transition",{}).get("grandfather") is not False
            or policy["transition"].get("preserve_tenure") is not True
            or policy["transition"].get("require_cp_all_membership_ranks") is not True):
        raise ValueError("Separately approved CP and tenure policy required")
    cutoff=env["CP_MIGRATION_CUTOFF"]
    date=datetime.fromisoformat(cutoff)
    if date.tzinfo is None or stamp(date)!=cutoff or date>datetime.now(timezone.utc):
        raise ValueError("Frozen UTC cutoff required")
    return MigrationReview(fingerprint,policy,cutoff,bytes.fromhex(raw_key))

class MigrationReview:
    def __init__(self,fingerprint,policy,cutoff,key):
        self.fingerprint=fingerprint
        self.policy=policy
        self.cutoff=cutoff
        self.key=key

    def validate(self,manifest):
        owners=_reviewed(manifest)
        if manifest["fingerprint"]!=self.fingerprint:
            raise ValueError("Manifest differs from the pinned Council review")
        return owners

    async def staff(self,interaction,manifest,selection,confirmation):
        if confirmation!="REVIEW":
            raise ValueError("Explicit review confirmation required")
        _,actor=await _actor(interaction,STAFF_IDS)
        owners=self.validate(manifest)
        if selection=="all-except-own":
            keys=sorted(k for k,did in owners.items() if did!=actor)
        elif isinstance(selection,list):
            keys=selection
        else:
            raise ValueError("Explicit receipt scope required")
        return await issue_staff_review(interaction,manifest,self.policy,cutoff=self.cutoff,
                    receipt_keys=keys,key=self.key)

    async def check(self,interaction,manifest,documents):
        guild,actor=await _actor(interaction,COUNCIL_IDS)
        self.validate(manifest)
        reviews=combine_review_files(documents)
        covered,missing,_,_=await review_coverage(guild,manifest,self.policy,cutoff=self.cutoff,
                    staff_reviews=reviews,key=self.key,actor=actor)
        return {"covered":len(covered),"missing":missing,"reviews":reviews}

    async def council(self,interaction,manifest,reviews,deferred,confirmation):
        if confirmation!="AUTHORIZE":
            raise ValueError("Explicit authorization confirmation required")
        await _actor(interaction,COUNCIL_IDS)
        self.validate(manifest)
        if deferred!="defer-all-held":
            raise ValueError("Held placement deferral requires explicit confirmation")
        holds=sorted(row["discord_id"] for row in manifest["simulation"]["members"] if row["holds"])
        return await issue_council_approval(interaction,manifest,self.policy,cutoff=self.cutoff,
                    staff_reviews=reviews,deferred_placement_ids=holds,key=self.key)

async def read_attachment(attachment):
    if not 0<attachment.size<=MAX_BYTES or not attachment.filename.lower().endswith(".json"):
        raise ValueError("Bounded JSON attachment required")
    raw=await attachment.read()
    if len(raw)!=attachment.size:
        raise ValueError("Attachment changed")
    return parse_json(raw)

def install(tree,env):
    service=configuration(env)
    if service is None:
        return False
    import discord
    from discord import app_commands
    group=app_commands.Group(name="migrationreview",description="Private CP migration review (does not award CP)",guild_only=True)

    async def send(interaction,ticket,name):
        raw=_canonical(ticket)
        await interaction.followup.send("Signed review created for the pinned manifest. No CP or roles changed. Keep the file private.",
            file=discord.File(io.BytesIO(raw),filename=name),ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

    async def failure(interaction):
        await interaction.followup.send("Migration review rejected or unavailable. Check your current role, pinned manifest, receipt scope and confirmation. No CP or roles changed.",ephemeral=True)

    @group.command(name="staff",description="Sign an explicitly reviewed receipt selection")
    @app_commands.describe(manifest="Private Council review JSON",confirmation="Type REVIEW after reviewing the exact receipts",
        selection="Optional JSON array of reviewed receipt keys; otherwise all except your own")
    async def staff(interaction:discord.Interaction,manifest:discord.Attachment,confirmation:str,
                    selection:discord.Attachment=None):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await _actor(interaction,STAFF_IDS)
            doc=await read_attachment(manifest)
            scope=await read_attachment(selection) if selection is not None else "all-except-own"
            ticket=await service.staff(interaction,doc,scope,confirmation)
            await send(interaction,ticket,"staff-review.json")
        except Exception:
            await failure(interaction)

    @group.command(name="council",description="Authorize the exact reviewed CP plan; no execution")
    @app_commands.describe(manifest="Private Council review JSON",reviews="JSON array of signed staff review objects",
        deferred="Type defer-all-held to explicitly defer unresolved placements",confirmation="Type AUTHORIZE to sign this CP plan")
    async def council(interaction:discord.Interaction,manifest:discord.Attachment,reviews:discord.Attachment,
                      deferred:str,confirmation:str):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await _actor(interaction,COUNCIL_IDS)
            doc=await read_attachment(manifest)
            signed=combine_review_files([await read_attachment(reviews)])
            ticket=await service.council(interaction,doc,signed,deferred,confirmation)
            await send(interaction,ticket,"council-approval.json")
        except Exception:
            await failure(interaction)


    @group.command(name="check",description="Check staff receipt coverage and prepare the next review file")
    @app_commands.describe(manifest="Private Council review JSON",review="Signed staff review or combined JSON",
        second="Optional additional signed staff review",third="Optional additional signed staff review")
    async def check(interaction:discord.Interaction,manifest:discord.Attachment,review:discord.Attachment,
                    second:discord.Attachment=None,third:discord.Attachment=None):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await _actor(interaction,COUNCIL_IDS)
            doc=await read_attachment(manifest)
            documents=[await read_attachment(v) for v in (review,second,third) if v is not None]
            result=await service.check(interaction,doc,documents)
            missing=result["missing"]
            message=f'Independent staff review coverage: {result["covered"]}/{result["covered"]+len(missing)} receipts.'
            if missing:
                message+=" Give the missing selection to an eligible independent reviewer via /migrationreview staff."
                data,name=missing,"missing-receipt-selection.json"
            else:
                message+=" Complete coverage. Use the combined file for /migrationreview council if you approve this exact plan."
                data,name=result["reviews"],"combined-staff-reviews.json"
            await interaction.followup.send(message+" No CP or roles changed.",
                file=discord.File(io.BytesIO(_canonical(data)),filename=name),ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            await failure(interaction)

    tree.add_command(group,guild=discord.Object(id=GUILD_ID))
    return True
