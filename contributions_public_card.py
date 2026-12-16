"""One presentation contract for manual and Dink CP cards.

The caller resolves canonical item and recipient identities; never use client
supplied asset URLs or award amounts. No sends, network calls or ledger writes.
"""
from urllib.parse import quote
import discord
from contributions_policy import GUILD_ID
from contributions_policy import positive_int
from novus_brand_palette import CHAMPAGNE

def base_card(item_name,*,member_id=None,member_name=None,avatar_url=None,sprite_url=None):
    if not isinstance(item_name,str) or not item_name.strip() or len(item_name)>200:
        raise ValueError("Canonical item name required")
    if member_id is not None and not positive_int(member_id):
        raise ValueError("Verified member identity required")
    item=discord.utils.escape_mentions(discord.utils.escape_markdown(item_name))
    description=f"**{item}**" if member_id is None else f"<@{member_id}> received **{item}**"
    embed=discord.Embed(title="NOVUS | Drop Submission",description=description,colour=discord.Colour(CHAMPAGNE))
    if member_name is not None:
        if not isinstance(member_name,str) or not member_name.strip() or len(member_name)>100:
            raise ValueError("Verified display name required")
        embed.set_author(name=member_name,icon_url=avatar_url)
    elif avatar_url is not None:
        raise ValueError("Member identity required for avatar")
    if sprite_url is not None:
        embed.set_thumbnail(url=sprite_url)
    return embed

def allocation_fields(embed,allocation,drop_value_gp=None):
    if not isinstance(allocation,dict) or not 1<=len(allocation)<=25 or any(not positive_int(k) or not positive_int(v) for k,v in allocation.items()):
        raise ValueError("Invalid allocation")
    if drop_value_gp is not None:
        if not positive_int(drop_value_gp):
            raise ValueError("Invalid retained GP value")
        embed.add_field(name="Drop value",value=f"{drop_value_gp:,} GP",inline=True)
    embed.add_field(name="Total CP",value=f"{sum(allocation.values()):,}",inline=True)
    embed.add_field(name="CP allocation",value="\n".join(f"<@{did}> • {points:,} CP" for did,points in allocation.items()),inline=False)
    return embed

def pending_card(item_name,card,**appearance):
    embed=base_card(item_name,**appearance)
    allocation_fields(embed,card["allocation"],card.get("drop_value_gp"))
    embed.add_field(name="Status",value="Pending CP approval",inline=False)
    return embed

async def member_appearance(guild,member_id,*,item_name,item_key):
    """Resolve Discord presentation from a trusted guild and canonical item.
    Missing cosmetic assets never prevent the evidence from being reviewed.
    """
    if guild.id!=GUILD_ID or not positive_int(member_id):
        raise ValueError("Verified Novus member required")
    result={"member_id":member_id}
    try:
        member=await guild.fetch_member(member_id)
        if member.id==member_id:
            result["member_name"]=member.display_name
            result["avatar_url"]=str(member.display_avatar.url)
    except (AttributeError,discord.HTTPException):
        pass
    if isinstance(item_key,str) and item_key.startswith("item:"):
        result["sprite_url"]="https://oldschool.runescape.wiki/w/Special:FilePath/"+quote(item_name+".png",safe="")
    return result

def retain_media(embed,original):
    """Retain author and verified media across status-only edits."""
    if original is None:
        return embed
    if original.author.name:
        embed.set_author(name=original.author.name,icon_url=original.author.icon_url)
    if original.thumbnail.url:
        embed.set_thumbnail(url=original.thumbnail.url)
    if original.image.url:
        embed.set_image(url=original.image.url)
    return embed
