"""Council-only, independently reviewed variable event CP. Disabled until launch."""
import asyncio
import hashlib
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from contributions_final_placement import validate_policy
from contributions_migration_executor import digest
from contributions_membership import MembershipSnapshot
from contributions_policy import utc
from contributions_volume_lease import finish_thread
from novus_channels import GUILD_ID, COUNCIL_CHAT_ID
from novus_roles import COUNCIL_IDS

PREFIX="variable-event:"
KEY_PREFIX="community:variable:"
MAX_POINTS=1000
EARLIEST=datetime(2027,1,1,tzinfo=ZoneInfo("America/Detroit"))
LINK=re.compile(r"https://discord(?:app)?\.com/channels/(\d{17,20})/(\d{17,20})/(\d{17,20})")

def configured(env,now=None):
    if env.get("CP_VARIABLE_EVENT_AWARDS_ENABLED")!="true":
        return None
    if env.get("CP_MIGRATION_MAINTENANCE")=="true" or env.get("CP_MIGRATION_EXECUTION_ENABLED")=="true":
        raise ValueError("Migration maintenance")
    policy=json.loads(env["CP_MIGRATION_APPROVED_POLICY_JSON"])
    fingerprint=digest(policy)
    if fingerprint!=env["CP_MIGRATION_APPROVED_POLICY_DIGEST"]:
        raise ValueError("Exact approved policy required")
    validate_policy(policy)
    if policy["community"]["special_events"]["custom_rewards_require_council_approval"] is not True:
        raise ValueError("Council review policy required")
    start=utc(datetime.fromisoformat(env["CP_LAUNCH_AT"]))
    if start<EARLIEST or utc(now or datetime.now(timezone.utc))<start:
        raise ValueError("Program not launched")
    return policy["version"],fingerprint,start

def source_ids(link):
    match=LINK.fullmatch(link.strip())
    if match is None or int(match[1])!=GUILD_ID:
        raise ValueError("Use a Novus event result message link")
    return tuple(int(match[i]) for i in (2,3))

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)

def snapshot_episode(snapshot,did,at):
    if not isinstance(snapshot,MembershipSnapshot):
        raise ValueError("Verified roster required")
    wid=snapshot.primary_wom_ids.get(did)
    if not wid or snapshot.identity(wid) is None:
        raise ValueError("Current eligible verified primary required")
    row=(snapshot.rank_evidence or {}).get(did,{})
    if did in snapshot.active_members:
        date=row.get("effective_tenure_date")
        if date is None or at.astimezone(ZoneInfo("America/Detroit")).date()<date:
            raise ValueError("Membership at result unavailable")
        episode="member:"+date.isoformat()
    elif did in snapshot.active_trials:
        episode_id=row.get("trial_episode_id")
        start,end=row.get("trial_started_at"),row.get("trial_deadline")
        if not episode_id or start is None or end is None or not start<=at<end:
            raise ValueError("Active trial at result unavailable")
        episode="trial:"+str(episode_id)
    else:
        raise ValueError("Not eligible")
    return wid,episode

def proposal(did,actor,amount,reason,channel_id,message_id,at,source_hash,episode,policy):
    if type(amount) is not int or not 1<=amount<=MAX_POINTS or did==actor:
        raise ValueError("Invalid amount or self award")
    reason=reason.strip()
    if not 1<=len(reason)<=120:
        raise ValueError("Reason must be 1-120 characters")
    wid,period=episode
    version,fingerprint,start=policy
    if at<start or at>datetime.now(timezone.utc):
        raise ValueError("Event result outside launch period")
    record={"c":channel_id,"m":message_id,"h":source_hash,"w":wid,"e":period,"p":fingerprint,"r":reason}
    ref=PREFIX+canonical(record)
    if len(ref)>500:
        raise ValueError("Evidence record too long")
    key=f"{KEY_PREFIX}{message_id}:{did}"
    return key,ref

def parse_record(row):
    ref=row["evidence_ref"]
    if not ref.startswith(PREFIX):
        raise ValueError("Not a variable event")
    record=json.loads(ref[len(PREFIX):])
    if set(record)!={"c","m","h","w","e","p","r"} or row["event_key"]!=f"{KEY_PREFIX}{record['m']}:{row['submitter']}":
        raise ValueError("Invalid evidence binding")
    if row["allocation"]!={row["submitter"]:row["amount"]}:
        raise ValueError("Invalid award binding")
    return record

def rows(ledger,key=None):
    with ledger.transaction() as db:
        result=[]
        for row in db.execute("""SELECT s.event_key,s.submitter,s.state,s.revision,s.occurred_at,
             p.evidence_ref,p.policy_version,p.allocation,a.attestor_id
             FROM reviewed_submissions s JOIN reviewed_proposals p
               ON s.event_key=p.event_key AND s.revision=p.revision
             JOIN reviewed_source_attestors a ON a.event_key=s.event_key
             WHERE s.category='events' AND p.evidence_ref LIKE 'variable-event:%'
             AND ((? IS NULL AND s.state='pending') OR s.event_key=?)
             ORDER BY s.event_key LIMIT 10""",(key,key)):
            item=dict(row)
            item["allocation"]=dict(json.loads(item["allocation"]))
            item["amount"]=sum(item["allocation"].values())
            parse_record(item)
            result.append(item)
        return result

def decide(ledger,row,actor,action_id,decision,reason,policy,active):
    record=parse_record(row)
    version,fingerprint,_=policy
    if record["p"]!=fingerprint or row["policy_version"]!=version:
        raise ValueError("Policy changed; reconcile before review")
    return ledger.decide(row["event_key"],action_id,actor,decision,row["revision"],
        staff_ids={actor},active_recipient_ids=active,reason=reason,
        approved_policy_versions={version},expected_evidence_ref=row["evidence_ref"],require_unbound=True)

async def source(guild,channel_id,message_id,did):
    import discord
    channel=await guild.fetch_channel(channel_id)
    if channel.guild.id!=GUILD_ID or not isinstance(channel,(discord.TextChannel,discord.Thread)):
        raise ValueError("Invalid event evidence channel")
    message=await channel.fetch_message(message_id)
    if message.webhook_id or message.author.bot:
        raise ValueError("Council-authored result required")
    author=await guild.fetch_member(message.author.id)
    if author.bot or not COUNCIL_IDS.intersection(r.id for r in author.roles):
        raise ValueError("Council-authored result required")
    if did not in {u.id for u in message.mentions}:
        raise ValueError("Result must mention recipient")
    data={"author":author.id,"content":message.content,"embeds":[e.to_dict() for e in message.embeds],
          "attachments":[a.id for a in message.attachments]}
    return message.created_at,hashlib.sha256(canonical(data).encode()).hexdigest(),author.id

def install(bot,env):
    import discord
    from discord import app_commands
    if env.get("CP_VARIABLE_EVENT_AWARDS_ENABLED")!="true":
        return
    guild=discord.Object(id=GUILD_ID)
    def runtime():
        policy=configured(env)
        rt=getattr(bot,"_cp_review_runtime",None)
        if policy is None or rt is None or rt.lease is None or rt.lease.fd is None:
            raise ValueError("Live reviewed ledger unavailable")
        return rt.controller,policy

    async def council(interaction):
        if interaction.guild_id!=GUILD_ID or interaction.channel_id!=COUNCIL_CHAT_ID or interaction.user.bot:
            raise PermissionError("Council channel only")
        staff=await interaction.guild.fetch_member(interaction.user.id)
        if staff.bot or not COUNCIL_IDS.intersection(r.id for r in staff.roles):
            raise PermissionError("Council only")
        return staff.id

    @app_commands.command(name="addcp",description="Propose variable event Clan Points for an eligible member")
    @app_commands.default_permissions(manage_guild=True)
    async def addcp(interaction:discord.Interaction,user:discord.Member,amount:app_commands.Range[int,1,MAX_POINTS],
                    event_reference:str,reason:str):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            actor=await council(interaction)
            ctrl,policy=runtime()
            if user.bot or user.id==actor:
                raise ValueError("Independent proposer required")
            channel_id,message_id=source_ids(event_reference)
            at,source_hash,source_author=await source(interaction.guild,channel_id,message_id,user.id)
            if source_author!=actor:
                raise ValueError("Proposer must attest their own event result")
            snapshot=await ctrl.load_membership()
            episode=snapshot_episode(snapshot,user.id,at)
            key,ref=proposal(user.id,actor,amount,reason,channel_id,message_id,at,source_hash,episode,policy)
            state=await finish_thread(ctrl.ledger.submit,key,user.id,"events",at,{user.id:amount},
                                      policy[0],ref,attestor_id=actor)
            msg=f"**Variable event CP: {state}**\nRecipient: <@{user.id}> · {amount:,} CP\nProposal: `{key}`\nAnother Council member uses /reviewcp to inspect and approve. No new CP awarded by submission."
        except (ValueError,PermissionError):
            msg="Proposal withheld. Check Council access, launch status, event result link, amount and verified membership. No CP awarded."
        except Exception:
            msg="Proposal status unavailable. Inspect pending reviews before retrying; no award is made by submission."
        await interaction.followup.send(msg,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="reviewcp",description="Inspect or independently decide a variable event award")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(decision=[app_commands.Choice(name=x.title(),value=x) for x in ("inspect","approve","deny","reverse")])
    async def reviewcp(interaction:discord.Interaction,decision:str="inspect",proposal_key:str="",reason:str=""):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            actor=await council(interaction)
            ctrl,policy=runtime()
            if decision not in ("inspect","approve","deny","reverse"):
                raise ValueError("Unknown decision")
            if decision!="inspect" and (not proposal_key or not reason.strip() or len(reason)>500):
                raise ValueError("Proposal and reason required")
            found=await asyncio.to_thread(rows,ctrl.ledger,proposal_key or None)
            if not found:
                msg="No matching variable event proposals."
            elif not proposal_key:
                msg="**Pending variable event CP**\n"+"\n".join(f"`{r['event_key']}` · {r['amount']:,} CP" for r in found)
            else:
                row=found[0];record=parse_record(row)
                link=f"https://discord.com/channels/{GUILD_ID}/{record['c']}/{record['m']}"
                if decision=="inspect":
                    msg=(f"**Variable event CP | {row['state']}**\nRecipient: <@{row['submitter']}> · {row['amount']:,} CP\n"
                         f"Proposed by: <@{row['attestor_id']}>\nReason: {record['r']}\nResult: {link}")
                else:
                    active=set()
                    if decision=="approve":
                        at,h,author=await source(interaction.guild,record["c"],record["m"],row["submitter"])
                        snapshot=await ctrl.load_membership()
                        if author!=row["attestor_id"] or h!=record["h"] or snapshot_episode(snapshot,row["submitter"],at)!=(record["w"],record["e"]):
                            raise ValueError("Source or membership changed")
                        active={row["submitter"]}
                    state=await finish_thread(decide,ctrl.ledger,row,actor,f"variable-review:{interaction.id}",
                                               decision,reason.strip(),policy,active)
                    msg=f"**Variable event CP: {state}**\nRecipient: <@{row['submitter']}> · {row['amount']:,} CP\nProposal: `{row['event_key']}`"
        except PermissionError:
            msg="Review withheld. Independent Council authorization required."
        except ValueError:
            msg="Review withheld. Check the exact proposal, current evidence, launch policy, eligibility and reason."
        except Exception:
            msg="Review status unavailable. Inspect the proposal before retrying."
        await interaction.followup.send(msg,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    bot.tree.add_command(addcp,guild=guild)
    bot.tree.add_command(reviewcp,guild=guild)
