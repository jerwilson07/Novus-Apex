"""Opt-in /rank component; private proof review, never NP or role mutation."""
import asyncio
import io
import time
from datetime import datetime, timezone
import discord
from contributions_manual_achievement import ACHIEVEMENTS, AchievementClaims, primary
from contributions_proof_discord import eligible_roles, read_screenshots
from contributions_policy import GUILD_ID
from novus_roles import STAFF_IDS, COUNCIL_IDS
from novus_brand_palette import CHAMPAGNE
from achievement_sprites import achievement_icon, with_achievement_icon

NONE=discord.AllowedMentions.none()

async def automatic_keys(service,owner,wid,rsn):
    loader=getattr(service,"load_automatic",None)
    if loader is None:
        return None
    try:
        keys=await asyncio.wait_for(loader(owner,wid,rsn),timeout=30)
        if not isinstance(keys,(set,frozenset)) or not keys<=set(ACHIEVEMENTS):
            raise ValueError("Unexpected achievement keys")
        return keys
    except Exception:
        return None

def display_label(item,label):
    if item=="jalrek-jad":
        return "JalRek-Jad"
    return label.title().replace(" Of "," of ").replace("'S","'s")

class AchievementService:
    def __init__(self,claims,load_membership,load_automatic=None,*,submission_starts_at=None):
        if not isinstance(claims,AchievementClaims) or not callable(load_membership):
            raise TypeError("Explicit private evidence archive required")
        self.claims,self.load_membership=claims,load_membership
        self.load_automatic=load_automatic
        self.submission_starts_at=submission_starts_at

    def submissions_open(self,now=None):
        return self.submission_starts_at is None or (now or datetime.now(timezone.utc))>=self.submission_starts_at

    async def member(self,interaction,owner):
        if (interaction.guild_id!=GUILD_ID or interaction.guild is None
                or interaction.user.id!=owner or interaction.user.bot):
            raise PermissionError("Private member interaction required")
        fresh=await asyncio.wait_for(interaction.guild.fetch_member(owner),timeout=10)
        if fresh.id!=owner or eligible_roles(fresh) is None:
            raise PermissionError("Current verified member required")
        snapshot=await asyncio.wait_for(self.load_membership(),timeout=15)
        primary(snapshot,owner,int(time.time()))
        status=eligible_roles(fresh)
        if (status=='member' and owner not in snapshot.active_members) or (status=='trial' and owner not in snapshot.active_trials):
            raise PermissionError("Membership changed")
        return snapshot

    async def reviewer(self,interaction,owner):
        if interaction.guild_id!=GUILD_ID or interaction.guild is None or interaction.user.id!=owner or interaction.user.bot:
            raise PermissionError("Staff only")
        fresh=await asyncio.wait_for(interaction.guild.fetch_member(owner),timeout=10)
        if fresh.id!=owner or fresh.bot or not any(r.id in STAFF_IDS for r in fresh.roles):
            raise PermissionError("Current staff required")
        return owner

    def rank_view(self,interaction):
        return AchievementRankView(self,interaction.user.id,
            staff=any(r.id in STAFF_IDS for r in getattr(interaction.user,'roles',())))

    async def picker(self,interaction,owner):
        if not getattr(self,"submissions_open",lambda:True)():
            await interaction.response.send_message("Achievement submissions open January 1, 2027.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            snapshot=await self.member(interaction,owner)
            wid,rsn=primary(snapshot,owner,int(time.time()))
            current=await asyncio.to_thread(self.claims.current,owner)
            automatic=await automatic_keys(self,owner,wid,rsn)
            automatically_verified=0
            groups={"Verified":[],"Pending review":[],"Available to submit":[],"Denied / resubmit":[],"Primary changed · Staff review required":[]}
            options=[]
            for item,(label,points,_) in ACHIEVEMENTS.items():
                row=current.get(item)
                label=display_label(item,label)
                display=f'{with_achievement_icon(item,label)} · **{points:,} NP**'
                if row is not None and row['wom_id']!=wid:
                    groups["Primary changed · Staff review required"].append(display)
                    continue
                if automatic is not None and item in automatic and (row is None or row["state"]=="denied"):
                    automatically_verified+=1
                    continue
                status='Available to submit' if row is None else {'pending':'Pending review','verified':'Verified','denied':'Denied / resubmit'}[row['state']]
                if row and row['state']=='denied':
                    display+='\n'+discord.utils.escape_markdown((row['reason'] or 'Staff requested new proof.')[:80])
                groups[status].append(display)
                if row is None or row['state']=='denied':
                    icon=achievement_icon(item)
                    options.append(discord.SelectOption(label=label,value=item,
                        description=f'{points:,} NP • {ACHIEVEMENTS[item][2]}'[:100],
                        emoji=discord.PartialEmoji.from_str(icon) if icon else None))
            embed=discord.Embed(title='NOVUS | Submit Achievement',
                description=f'**{discord.utils.escape_markdown(rsn)}** · Verified primary',colour=CHAMPAGNE)
            if automatic is None:
                embed.description+='\nRuneProfile unavailable. Submit proof manually.'
            elif automatically_verified:
                embed.description+=f'\n{automatically_verified} already verified through RuneProfile.'
            for status,lines in groups.items():
                if not lines:
                    continue
                # Keep fields below Discord's 1024-character limit, including emoji markup.
                block=[]
                for line in lines:
                    if block and len('\n'.join(block+[line]))>960:
                        embed.add_field(name=status,value='\n'.join(block),inline=False)
                        block=[]
                    block.append(line)
                if block:
                    embed.add_field(name=status,value='\n'.join(block),inline=False)
            view=AchievementPicker(self,owner,options,expected_wid=wid) if options else None
            await interaction.followup.send(embed=embed,ephemeral=True,allowed_mentions=NONE,**({"view":view} if view is not None else {}))
        except Exception:
            await interaction.followup.send('Achievement submissions unavailable. Check your verified RSN and try again.',ephemeral=True)

    async def queue(self,interaction,owner):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await self.reviewer(interaction,owner)
            rows=await asyncio.to_thread(self.claims.pending,exclude=owner)
            if not rows:
                embed=discord.Embed(title='NOVUS | Achievement Review',description='No pending proofs to review.',colour=CHAMPAGNE)
                await interaction.followup.send(embed=embed,ephemeral=True,allowed_mentions=NONE)
                return
            embed=discord.Embed(title='NOVUS | Achievement Review',description='Choose an independent member claim to review. Reopen /rank for the next batch.',colour=CHAMPAGNE)
            await interaction.followup.send(embed=embed,view=ReviewPicker(self,owner,rows),ephemeral=True,allowed_mentions=NONE)
        except Exception:
            await interaction.followup.send('Private staff review unavailable.',ephemeral=True)

    async def show_review(self,interaction,owner,key,revision):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await self.reviewer(interaction,owner)
            row=await asyncio.to_thread(self.claims.get_pending,key,revision)
            if row['discord_id']==owner:
                raise PermissionError('No self-review')
            images=await asyncio.to_thread(self.claims.read,key,revision,row['archive_ref'])
            files=[discord.File(io.BytesIO(img.data),filename=f'proof-{i+1}.{ {"image/png":"png","image/jpeg":"jpg","image/webp":"webp"}[img.media_type]}') for i,img in enumerate(images)]
            label,points,rule=ACHIEVEMENTS[row['item']]
            embed=discord.Embed(title='NOVUS | Achievement Review',colour=CHAMPAGNE,
                description=f'**{with_achievement_icon(row["item"],label)}** · {points} NP\nMember: <@{row["discord_id"]}>\nVerified RSN: **{discord.utils.escape_markdown(row["rsn"])}**\n\n{rule}')
            embed.set_footer(text='Verify this exact primary RSN and unlock; alt proof is invalid. No points awarded.')
            await self.reviewer(interaction,owner)
            await interaction.followup.send(embed=embed,files=files,view=ReviewActions(self,owner,key,revision),ephemeral=True,allowed_mentions=NONE)
        except Exception:
            await interaction.followup.send('Proof unavailable or already reviewed.',ephemeral=True)

    async def decide(self,interaction,owner,key,revision,decision,reason=''):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await self.reviewer(interaction,owner)
            snapshot=await asyncio.wait_for(self.load_membership(),timeout=15) if decision=='verified' else None
            await self.reviewer(interaction,owner)
            await asyncio.to_thread(self.claims.decide,key,revision,reviewer=owner,staff_ids={owner},decision=decision,reason=reason,snapshot=snapshot)
        except Exception:
            await interaction.followup.send('Review not saved. Check claim status, current membership and proof.',ephemeral=True)
            return
        await interaction.followup.send('Achievement verified. Claim saved; NP is awarded separately.' if decision=='verified' else 'Proof denied. The reason is visible to the member under /rank.',ephemeral=True)

class OwnerView(discord.ui.View):
    def __init__(self,service,owner):
        super().__init__(timeout=300)
        self.service,self.owner=service,owner
    async def interaction_check(self,interaction):
        if interaction.guild_id==GUILD_ID and interaction.user.id==self.owner and not interaction.user.bot:
            return True
        await interaction.response.send_message('This private panel belongs to another member.',ephemeral=True)
        return False

class AchievementRankView(OwnerView):
    def __init__(self,service,owner,*,staff=False,can_submit=True,council_callback=None):
        super().__init__(service,owner)
        if service is None or not can_submit:
            self.remove_item(self.submit)
        elif not getattr(service,"submissions_open",lambda:True)():
            self.submit.disabled=True
            self.submit.label="Submit Achievement · Jan 1"
        if service is None or not staff:
            self.remove_item(self.review)
        if council_callback is not None:
            button=discord.ui.Button(label="Rank Progress",style=discord.ButtonStyle.secondary)
            async def open_council(interaction):
                # The shared handler independently revalidates current Council
                # roles, ownership and throttles the preview before reading data.
                if not await self.interaction_check(interaction):
                    return
                await council_callback(interaction)
            button.callback=open_council
            self.add_item(button)
    @discord.ui.button(label='Submit Achievement',style=discord.ButtonStyle.secondary)
    async def submit(self,interaction,button):
        await self.service.picker(interaction,self.owner)
    @discord.ui.button(label='Review Achievements',style=discord.ButtonStyle.secondary)
    async def review(self,interaction,button):
        await self.service.queue(interaction,self.owner)

def rank_tools_view(interaction,service=None,*,council_callback=None,member=None,can_submit=True):
    """Owner-bound components available only in the Novus guild."""
    if interaction.guild_id!=GUILD_ID or interaction.user.bot:
        return None
    actor=interaction.user if member is None else member
    if actor.id!=interaction.user.id or actor.bot:
        return None
    roles={r.id for r in getattr(actor,"roles",())}
    view=AchievementRankView(service,actor.id,staff=bool(roles&STAFF_IDS),
        can_submit=can_submit,council_callback=council_callback if roles&COUNCIL_IDS else None)
    return view if view.children else None


class AchievementPicker(OwnerView):
    def __init__(self,service,owner,options,*,expected_wid=None):
        super().__init__(service,owner)
        select=discord.ui.Select(placeholder='Choose an achievement',options=options)
        async def choose(interaction):
            item=select.values[0]
            if item not in {o.value for o in options}:
                await interaction.response.send_message('Invalid achievement.',ephemeral=True)
                return
            await interaction.response.send_modal(ProofModal(service,owner,item,expected_wid=expected_wid))
        select.callback=choose
        self.add_item(select)

class ProofModal(discord.ui.Modal):
    def __init__(self,service,owner,item,*,expected_wid=None):
        super().__init__(title='Submit Achievement',timeout=300)
        self.service,self.owner,self.item=service,owner,item
        self.expected_wid=expected_wid
        self.proof=discord.ui.FileUpload(required=True,min_values=1,max_values=4)
        self.add_item(discord.ui.Label(text='Screenshot proof',description=('Primary RSN visible. '+ACHIEVEMENTS[item][2])[:100],component=self.proof))
    async def on_submit(self,interaction):
        if interaction.guild_id!=GUILD_ID or interaction.user.id!=self.owner or interaction.user.bot:
            await interaction.response.send_message('This form belongs to another member.',ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            if not getattr(self.service,"submissions_open",lambda:True)():
                await interaction.followup.send("Achievement submissions open January 1, 2027.",ephemeral=True)
                return
            snapshot=await self.service.member(interaction,self.owner)
            wid,rsn=primary(snapshot,self.owner,int(time.time()))
            if self.expected_wid is not None and wid!=self.expected_wid:
                raise ValueError('Primary changed')
            automatic=await automatic_keys(self.service,self.owner,wid,rsn)
            if automatic is not None and self.item in automatic:
                await interaction.followup.send('This achievement is already verified through RuneProfile.',ephemeral=True,allowed_mentions=NONE)
                return
            images=await read_screenshots(self.proof.values)
            task=asyncio.create_task(asyncio.to_thread(self.service.claims.submit,snapshot,self.owner,self.item,images))
            try:
                row,created=await asyncio.shield(task)
            except asyncio.CancelledError:
                await asyncio.gather(task,return_exceptions=True)
                raise
            msg='Proof saved privately. Awaiting staff review.' if created else 'This achievement already has a pending or verified claim.'
        except Exception:
            msg='Proof could not be saved. Check your current RSN and screenshot files, then try again.'
        await interaction.followup.send(msg,ephemeral=True,allowed_mentions=NONE)

class ReviewPicker(OwnerView):
    def __init__(self,service,owner,rows):
        super().__init__(service,owner)
        select=discord.ui.Select(placeholder='Select claim',options=[discord.SelectOption(
            label=f'{row["rsn"]} • {ACHIEVEMENTS[row["item"]][0]}'[:100],value=str(i)) for i,row in enumerate(rows)])
        async def choose(interaction):
            if select.values[0] not in {str(i) for i in range(len(rows))}:
                await interaction.response.send_message('Invalid claim.',ephemeral=True)
                return
            row=rows[int(select.values[0])]
            await service.show_review(interaction,owner,row['event_key'],row['revision'])
        select.callback=choose
        self.add_item(select)

class ReviewActions(OwnerView):
    def __init__(self,service,owner,key,revision):
        super().__init__(service,owner)
        self.key,self.revision=key,revision
    @discord.ui.button(label='Verify Proof',style=discord.ButtonStyle.success)
    async def verify(self,interaction,button):
        await self.service.decide(interaction,self.owner,self.key,self.revision,'verified')
    @discord.ui.button(label='Deny',style=discord.ButtonStyle.danger)
    async def deny(self,interaction,button):
        await interaction.response.send_modal(DenyModal(self.service,self.owner,self.key,self.revision))

class DenyModal(discord.ui.Modal):
    def __init__(self,service,owner,key,revision):
        super().__init__(title='Deny Achievement Proof',timeout=300)
        self.service,self.owner,self.key,self.revision=service,owner,key,revision
        self.reason=discord.ui.TextInput(label='Reason',style=discord.TextStyle.paragraph,required=True,max_length=500)
        self.add_item(self.reason)
    async def on_submit(self,interaction):
        await self.service.decide(interaction,self.owner,self.key,self.revision,'denied',self.reason.value)


