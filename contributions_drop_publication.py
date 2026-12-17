"""Staged common Dink/manual drop card publication.

Explicit caller authorization and approved policy required. No startup jobs.
Persist before send; never retry an ambiguous create. Disabled, event-specific
controls are a hidden delivery marker until the exact message is bound.
"""
import asyncio
import hashlib
import io
import json
import time
from datetime import datetime
from urllib.parse import urlsplit

import discord

from contributions_drop_intake import item_choices
from contributions_drop_verification import DropVerification
from contributions_evidence_archive import image_digest
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID, positive_int, normalize_rsn
from contributions_review_controller import ReviewController
from contributions_review_ledger import identifier, allocation
from contributions_review_ui import DropReviewView, review_card
from novus_brand_palette import BLUE

EXT={"image/png":"png","image/jpeg":"jpg","image/webp":"webp"}
ACTIVE_IDS=("novus:cp:approve","novus:cp:deny")


def encoded(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


async def thread(fn,*args,**kwargs):
    # Keep the caller's lifecycle lock until a bounded DB operation finishes.
    task=asyncio.create_task(asyncio.to_thread(fn,*args,**kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task,return_exceptions=True)
        raise


def drop_card_plan(verification,event_key,*,bot_id,include_proof):
    """Verified pending revision only; no publication or policy approval here."""
    if (not isinstance(verification,DropVerification) or not positive_int(bot_id)
            or type(include_proof) is not bool):
        raise ValueError("Explicit drop card plan required")
    identifier(event_key,160,"event key")
    retained=verification.retained(event_key)
    if retained is None:
        raise ValueError("Missing canonical staff attestation")
    record,images=retained
    ledger=verification.ledger
    with ledger.transaction() as db:
        row=db.execute("""SELECT s.state,s.revision,s.submitter,s.category,s.occurred_at,
            p.allocation,p.policy_version,p.evidence_ref,a.attestor_id
            FROM reviewed_submissions s JOIN reviewed_proposals p
            ON p.event_key=s.event_key AND p.revision=s.revision
            JOIN reviewed_source_attestors a ON a.event_key=s.event_key WHERE s.event_key=?""",
            (event_key,)).fetchone()
        if row is None or row["state"]!="pending" or row["revision"]!=1:
            raise ValueError("Only verified pending revision one may publish")
        row=dict(row)
    valuation=ledger.drop_valuation(event_key)
    if (not isinstance(valuation,dict) or row["category"]!="drops"
            or row["submitter"]!=record["submitter_id"] or row["attestor_id"]!=record["attestor_id"]
            or row["occurred_at"]!=record["occurred_at"] or row["evidence_ref"]!=record["receipt_archive_ref"]
            or valuation["evidence_ref"]!=row["evidence_ref"]
            or valuation["policy_version"]!=row["policy_version"]
            or valuation["awards"]!=json.loads(row["allocation"])
            or valuation["item_id"]!=record["item_id"] or valuation["quantity"]!=record["quantity"]
            or valuation["source"]!=record["source"] or not positive_int(valuation["effective_gp"])
            or any(record.get(flag) is not True for flag in ("human_attested","claimed_reward",
                    "historical_membership_verified","verified_encounter"))):
        raise ValueError("Attestation and retained draft valuation mismatch")
    party=valuation["party"]
    if (not isinstance(party,list) or not party or any(not isinstance(p,list) or len(p)!=3 for p in party)
            or sorted([[p[0],p[2]] for p in party])!=sorted(record["party"])
            or valuation["encounter_team_size"]!=len(party)):
        raise ValueError("Party differs from attestation")
    clan=[p for p in party if p[1] is not None]
    if (clan!=valuation["clan_party"] or valuation["team_size"]!=len(clan)
            or any(not positive_int(p[1]) or not positive_int(p[2]) or normalize_rsn(p[0])!=p[0] for p in clan)
            or any(p[2] is not None for p in party if p[1] is None)
            or len({p[1] for p in clan})!=len(clan) or len({p[2] for p in clan})!=len(clan)):
        raise ValueError("Clan-only party mismatch")
    awards=dict(valuation["awards"])
    allocation(awards)
    if set(awards)!={p[1] for p in clan}:
        raise ValueError("Allocation differs from verified clan party")
    recipients=[p[0] for p in clan if p[1]==record["submitter_id"] and p[2]==record["recipient_wom_id"]]
    if len(recipients)!=1:
        raise ValueError("Verified recipient missing")
    choices=[x for x in item_choices(str(record["item_id"])) if x.item_id==record["item_id"]]
    if len(choices)!=1:
        raise ValueError("Exact item identity unavailable")
    item=discord.utils.escape_markdown(choices[0].name)
    source=discord.utils.escape_markdown(record["source"])
    rsn=recipients[0]
    original=discord.Embed(title="Loot Drop",colour=discord.Colour(BLUE),
        description=f"**{rsn}** has looted:\n**{record['quantity']:,} × {item}**\nFrom: {source}",
        timestamp=datetime.fromisoformat(record["occurred_at"]).replace(microsecond=0))
    original.set_author(name=rsn)
    # Approved renderer always starts from this same immutable original.
    review_card(original,awards,drop_value_gp=valuation["effective_gp"])
    files=[{"name":f"drop-proof-{n+1}.{EXT[x.media_type]}","digest":image_digest(x),
            "size":len(x.data),"media_type":x.media_type} for n,x in enumerate(images)] if include_proof else []
    plan={"schema":1,"event_key":event_key,"revision":1,"guild_id":GUILD_ID,"channel_id":DROPS_CHANNEL_ID,
          "bot_id":bot_id,"original_embed":original.to_dict(),"archive_ref":record["event_archive_ref"],
          "source_ref":row["evidence_ref"],"policy_version":row["policy_version"],"effective_gp":valuation["effective_gp"],
          "awards":valuation["awards"],"clan_party":clan,"include_proof":include_proof,"files":files}
    return plan,images if include_proof else ()


def cards(plan):
    return review_card(discord.Embed.from_dict(plan["original_embed"]),dict(plan["awards"]),
                       drop_value_gp=plan["effective_gp"])


def marker_ids(plan):
    marker=digest(plan)
    return ("novus:send:"+marker+":approve","novus:send:"+marker+":deny")


def inert_view(plan):
    view=discord.ui.View(timeout=60)
    for cid,label,style in zip(marker_ids(plan),("Approve","Deny"),
                                (discord.ButtonStyle.success,discord.ButtonStyle.danger)):
        view.add_item(discord.ui.Button(label=label,style=style,custom_id=cid,disabled=True))
    return view


def component_signature(message):
    try:
        return tuple((button.custom_id,button.label,button.disabled,int(button.style))
            for row in message.components for button in row.children)
    except (AttributeError,TypeError,ValueError):
        return None


def expected_components(ids,disabled):
    return tuple((cid,label,disabled,int(style)) for cid,label,style in zip(ids,("Approve","Deny"),
                                 (discord.ButtonStyle.success,discord.ButtonStyle.danger)))


def embed_signature(embed):
    # Discord may add proxy URLs, type or flags to returned embed objects.
    # We author no external media or URLs, and require exactly our visible content.
    return (embed.title,embed.description,embed.colour.value if embed.colour else None,
            embed.author.name,embed.footer.text,embed.timestamp,
            embed.url,embed.author.url,embed.author.icon_url,embed.footer.icon_url,
            tuple((f.name,f.value,f.inline) for f in embed.fields),
            embed.image.url,embed.thumbnail.url)


class PublicationJournal:
    def __init__(self,ledger):
        self.ledger=ledger
        with ledger.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS drop_card_publication (
                event_key TEXT NOT NULL, revision INTEGER NOT NULL,
                plan TEXT NOT NULL, plan_digest TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('prepared','sending','sent','bound','ready')),
                message_id INTEGER UNIQUE, PRIMARY KEY(event_key,revision))""")

    def get(self,event_key):
        with self.ledger.transaction() as db:
            row=db.execute("SELECT plan,plan_digest,state,message_id FROM drop_card_publication WHERE event_key=? AND revision=1",
                           (event_key,)).fetchone()
        if row is None:
            return None
        if hashlib.sha256(row["plan"].encode()).hexdigest()!=row["plan_digest"]:
            raise ValueError("Publication plan integrity mismatch")
        plan=json.loads(row["plan"])
        if plan["event_key"]!=event_key or plan["revision"]!=1:
            raise ValueError("Publication plan identity mismatch")
        return {"plan":plan,"state":row["state"],"message_id":row["message_id"]}

    def prepare(self,plan):
        raw=encoded(plan)
        sha=digest(plan)
        with self.ledger.transaction() as db:
            existing=db.execute("SELECT plan,plan_digest FROM drop_card_publication WHERE event_key=? AND revision=1",
                                (plan["event_key"],)).fetchone()
            if existing is None:
                binding=db.execute("SELECT 1 FROM reviewed_message_bindings WHERE event_key=? AND revision=1",
                                   (plan["event_key"],)).fetchone()
                if binding is not None:
                    raise ValueError("Existing binding requires private reconciliation")
                db.execute("INSERT INTO drop_card_publication VALUES (?,1,?,?,'prepared',NULL)",
                           (plan["event_key"],raw,sha))
            elif tuple(existing)!=(raw,sha):
                raise ValueError("Publication already has a different immutable plan")
        return self.get(plan["event_key"])

    def advance(self,event_key,expected,new,*,message_id=None):
        if (expected,new) not in {("prepared","sending"),("sending","sent"),
                                   ("sent","bound"),("bound","ready")}:
            raise ValueError("Invalid publication transition")
        if new=="sent":
            if not positive_int(message_id):
                raise ValueError("Verified message required")
        elif message_id is not None:
            raise ValueError("Only a verified send may establish message identity")
        with self.ledger.transaction() as db:
            change=db.execute("""UPDATE drop_card_publication SET state=?,message_id=COALESCE(?,message_id)
                WHERE event_key=? AND revision=1 AND state=?""",(new,message_id,event_key,expected))
            if change.rowcount!=1:
                raise ValueError("Publication state changed")
        return self.get(event_key)


class DropCardPublisher:
    """Explicit authorized independent publication through the existing review worker."""
    def __init__(self,verification,controller,*,clock=time.time):
        if (not isinstance(verification,DropVerification) or not isinstance(controller,ReviewController)
                or controller.ledger is not verification.ledger or controller.worker.archive is not verification.archive):
            raise TypeError("Shared verification, controller, ledger and archive required")
        self.verification,self.controller=verification,controller
        self.worker=controller.worker
        self.ledger=verification.ledger
        self.journal=PublicationJournal(self.ledger)
        self.clock=clock

    def _approved(self,plan):
        version=plan["policy_version"]
        if version not in self.controller.approved or version.startswith(("draft-","council-draft-")):
            raise ValueError("Unapproved CP policy; private preview only")

    async def _members(self,plan):
        snapshot=await asyncio.wait_for(self.controller.load_membership(),timeout=12)
        now=int(self.clock())
        if not isinstance(snapshot,MembershipSnapshot) or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
            raise ValueError("Fresh membership required")
        for name,did,wid in plan["clan_party"]:
            identity=snapshot.identity(wid,now=now)
            if (identity is None or identity.discord_id!=did or not identity.eligible_for_cp()
                    or snapshot.account_names[wid]!=name):
                raise ValueError("Clan party identity no longer matches")

    async def _channel(self):
        channel=await asyncio.wait_for(self.controller.bot.fetch_channel(DROPS_CHANNEL_ID),timeout=15)
        if (getattr(channel,"id",None)!=DROPS_CHANNEL_ID or getattr(getattr(channel,"guild",None),"id",None)!=GUILD_ID
                or not callable(getattr(channel,"send",None))):
            raise ValueError("Unexpected drop publication channel")
        return channel

    async def _verify(self,message,plan,*,active=False):
        if (not positive_int(getattr(message,"id",None)) or getattr(message.author,"id",None)!=plan["bot_id"]
                or getattr(message,"webhook_id",None) is not None or getattr(message.channel,"id",None)!=DROPS_CHANNEL_ID
                or getattr(getattr(message,"guild",None),"id",None)!=GUILD_ID or not getattr(message.author,"bot",False)
                or message.content or len(message.embeds)!=1 or embed_signature(message.embeds[0])!=embed_signature(cards(plan))
                or component_signature(message)!=expected_components(ACTIVE_IDS if active else marker_ids(plan),not active)):
            raise ValueError("Message ownership, content or controls do not match publication")
        if len(message.attachments)!=len(plan["files"]):
            raise ValueError("Published proof count mismatch")
        for attachment,expected in zip(message.attachments,plan["files"]):
            url=urlsplit(attachment.url)
            if (attachment.filename!=expected["name"] or attachment.size!=expected["size"]
                    or url.scheme!="https" or url.hostname not in ("cdn.discordapp.com","media.discordapp.net")
                    or url.username or url.password or url.port not in (None,443)):
                raise ValueError("Unexpected published attachment")
            data=await asyncio.wait_for(attachment.read(),timeout=15)
            if type(data) is not bytes or len(data)!=expected["size"] or hashlib.sha256(data).hexdigest()!=expected["digest"]:
                raise ValueError("Published proof differs from original")
        return message

    async def _find_send(self,channel,plan):
        matches=[]
        sig=expected_components(marker_ids(plan),True)
        async def scan():
            async for message in channel.history(limit=100):
                if (getattr(message.author,"id",None)==plan["bot_id"] and message.webhook_id is None
                        and component_signature(message)==sig):
                    matches.append(message)
        await asyncio.wait_for(scan(),timeout=20)
        if len(matches)!=1:
            raise ValueError("Ambiguous send requires private reconciliation; no new post attempted")
        return await self._verify(matches[0],plan)

    async def publish(self,event_key,*,include_proof,authorize):
        """Authorize immediately before the explicit public send or recovery edit.

        A trusted staff interaction supplies authorize(). It must fetch current
        staff roles and raise on revocation. Draft policies can only render a
        private preview through drop_card_plan; never publish to #drops.
        """
        if not callable(authorize):
            raise TypeError("Current staff authorization required")
        async with self.worker.lock:
            if self.worker.stopped:
                raise ValueError("Review runtime stopped")
            await authorize()
            bot_id=self.controller._bot_id()
            plan,images=await thread(drop_card_plan,self.verification,event_key,
                                     bot_id=bot_id,include_proof=include_proof)
            self._approved(plan)
            await self._members(plan)
            job=await thread(self.journal.prepare,plan)
            if job["state"]=="ready":
                bound=await thread(self.ledger.pending_card,job["message_id"])
                if (bound is None or bound["event_key"]!=event_key or bound["bot_id"]!=bot_id
                        or bound["archive_ref"]!=plan["archive_ref"]):
                    raise ValueError("Previously published review needs reconciliation")
                return {"status":"already_published","message_id":job["message_id"]}
            channel=await self._channel()
            # A prepared row is the only state permitted to create a message.
            if job["state"]=="prepared":
                await authorize()
                await thread(self.journal.advance,event_key,"prepared","sending")
                view=inert_view(plan)
                files=[discord.File(io.BytesIO(x.data),filename=m["name"]) for x,m in zip(images,plan["files"])]
                try:
                    message=await asyncio.wait_for(channel.send(embed=cards(plan),view=view,files=files,
                        allowed_mentions=discord.AllowedMentions.none()),timeout=45)
                finally:
                    view.stop()
                    for f in files:
                        f.close()
                # Even if the send returned a message, verify a fresh fetch.
                if not positive_int(getattr(message,"id",None)):
                    raise ValueError("Ambiguous publication response")
                message=await asyncio.wait_for(channel.fetch_message(message.id),timeout=15)
                await self._verify(message,plan)
                job=await thread(self.journal.advance,event_key,"sending","sent",message_id=message.id)
            elif job["state"]=="sending":
                # Crash/timeout: inspect bounded history for exact hidden marker.
                # Never re-send whether the search returns zero, one or many.
                message=await self._find_send(channel,plan)
                job=await thread(self.journal.advance,event_key,"sending","sent",message_id=message.id)
            else:
                message=await asyncio.wait_for(channel.fetch_message(job["message_id"]),timeout=15)
            if message.id!=job["message_id"]:
                raise ValueError("Recorded Discord message identity mismatch")
            await authorize()
            if job["state"]=="sent":
                await self._verify(message,plan)
                await thread(self.ledger.bind_message,event_key,1,channel_id=DROPS_CHANNEL_ID,
                    message_id=message.id,bot_id=bot_id,original_embed=plan["original_embed"],
                    archive_ref=plan["archive_ref"],drop_value_gp=plan["effective_gp"])
                job=await thread(self.journal.advance,event_key,"sent","bound")
            binding=await thread(self.ledger.pending_card,message.id)
            if (binding is None or binding["event_key"]!=event_key or binding["archive_ref"]!=plan["archive_ref"]
                    or binding["bot_id"]!=bot_id or binding["original_embed"]!=plan["original_embed"]
                    or binding["allocation"]!=dict(plan["awards"])):
                raise ValueError("Bound review no longer matches immutable plan")
            if job["state"]!="bound":
                raise ValueError("Publication not bound")
            async with self.controller.registration_lock:
                # If edit succeeded but acknowledgement did not, the active
                # exact bound card is recoverable; never send a second post.
                active=component_signature(message)==expected_components(ACTIVE_IDS,False)
                await self._verify(message,plan,active=active)
                view=DropReviewView(message_id=message.id,bot_id=bot_id,handler=self.controller.handle)
                await authorize()
                if not active:
                    await asyncio.wait_for(message.edit(view=view,allowed_mentions=discord.AllowedMentions.none()),timeout=15)
                    message=await asyncio.wait_for(channel.fetch_message(message.id),timeout=15)
                    await self._verify(message,plan,active=True)
                old=self.controller.views.get(message.id)
                if old is not None and old is not view:
                    old.stop()
                self.controller.bot.add_view(view,message_id=message.id)
                self.controller.views[message.id]=view
                await thread(self.journal.advance,event_key,"bound","ready")
            return {"status":"published","message_id":message.id}
