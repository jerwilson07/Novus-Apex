"""Shared verified-membership and Discord screenshot checks for private proof forms."""
import asyncio
from urllib.parse import urlsplit
import discord
from contributions_evidence_archive import Screenshot, MAX_IMAGE_BYTES, MAX_IMAGES
from contributions_policy import positive_int
from novus_roles import MEMBER_ROLE_ID, TRIAL_MEMBER_ROLE_ID, VERIFIED_ROLE_ID, CLAN_FRIEND_ROLE_ID

def eligible_roles(member):
    roles={r.id for r in getattr(member,"roles",())}
    full=MEMBER_ROLE_ID in roles
    trial=TRIAL_MEMBER_ROLE_ID in roles
    if getattr(member,"bot",False) or VERIFIED_ROLE_ID not in roles or CLAN_FRIEND_ROLE_ID in roles or full==trial:
        return None
    return "member" if full else "trial"


async def read_screenshots(attachments):
    if not isinstance(attachments,(list,tuple)) or not 1<=len(attachments)<=MAX_IMAGES:
        raise ValueError("Upload one to four screenshots")
    images=[]
    seen=set()
    for attachment in attachments:
        if (not isinstance(attachment,discord.Attachment) or not positive_int(attachment.id)
                or attachment.id in seen or not positive_int(attachment.size)
                or attachment.size>MAX_IMAGE_BYTES
                or attachment.content_type not in ("image/png","image/jpeg","image/webp")):
            raise ValueError("Upload PNG, JPEG or WebP screenshots up to 8 MB each")
        url=urlsplit(attachment.url)
        if (url.scheme!="https" or url.hostname not in ("cdn.discordapp.com","media.discordapp.net")
                or url.username or url.password or url.port not in (None,443)):
            raise ValueError("Invalid Discord screenshot origin")
        seen.add(attachment.id)
    for attachment in attachments:
        data=await asyncio.wait_for(attachment.read(),timeout=15)
        if type(data) is not bytes or len(data)!=attachment.size:
            raise ValueError("Incomplete screenshot download")
        images.append(Screenshot(attachment.content_type,data))
    return tuple(images)


