import os, re, asyncio, logging, hashlib, json
from io import BytesIO
from pathlib import Path
from datetime import datetime, timezone, timedelta
from itertools import groupby
from urllib.parse import parse_qs, urlparse
import aiohttp, discord, aiosqlite
from discord import app_commands, ui
from discord.ext import commands
from dotenv import load_dotenv
from novus_logging import check, notice, bind_novus_ui, start_check_migration
from novus_logging import (LoggedCommandTree, LoggedModal, LoggedView, configure_logging,
                           report_interaction_error, handle_interaction_error, start_logged_task)
from novus_config import (GUILD_ID as NOVUS_GUILD_ID, GENERAL_CHAT_ID as DEFAULT_GENERAL_CHAT_ID,
                          COUNCIL_IDS, NOVUS_ADDED_BOSS_EMOJIS, NOVUS_PB_TROPHY_IDS)
from proof_archive import (
 ProofUnavailable, archive_discord_proof, archive_path,
 attachment_candidates, discord_attachment_key, is_private_proof,
)
from proof_date import suggest_image_date
from podium_image import (ANIMATED_FILENAME as PODIUM_ANIMATED, FILENAME as PODIUM_FILENAME,
                          LEGACY_ANIMATED_FILENAME as PODIUM_GIF, render_podium,
                          render_podium_animation)

PODIUM_ATTACHMENTS={PODIUM_FILENAME,PODIUM_GIF,PODIUM_ANIMATED}

load_dotenv()
TOKEN=os.getenv("DISCORD_TOKEN","")
GUILD_ID=int(os.getenv("GUILD_ID","0"))
REVIEW_ID=int(os.getenv("REVIEW_CHANNEL_ID","0"))
GENERAL_CHAT_ID=int(os.getenv("PB_GENERAL_CHAT_CHANNEL_ID",str(DEFAULT_GENERAL_CHAT_ID)))
DBPATH=os.getenv("DATABASE_PATH","novus_pb.sqlite3")
STAFF_ROLES={int(s) for s in os.getenv("STAFF_ROLE_IDS","").split(",") if s.strip().isdigit()}
GOLD=0xEAC17B
from apex_branding import load_branding, DEFAULT_ACCENT, live_accent
TOP10_ACCENT=DEFAULT_ACCENT
BLUE=0x57B7FF
RED=0xD94A4A
# Use the uploaded animation when present in the deployed repository.
# PB_BANNER_URL can override this with another public GIF URL.
PB_BANNER_GIF=Path(__file__).parent / "assets" / "novus_pb_banner.gif"
PB_BANNER_STATIC="https://raw.githubusercontent.com/jerwilson07/Novus-PB-Board/e56d115997dde7d1696ef4c535ce366da87ba84b/assets/novus_pb_banner.jpg"
PB_BANNER_ANIMATED="https://raw.githubusercontent.com/jerwilson07/Novus-PB-Board/main/assets/novus_pb_banner.gif"
PB_BANNER_URL=os.getenv("PB_BANNER_URL") or (PB_BANNER_ANIMATED if PB_BANNER_GIF.is_file() else PB_BANNER_STATIC)
PB_DIRECTORY_DIVIDER_URL="https://raw.githubusercontent.com/jerwilson07/Novus-PB-Board/main/assets/pb-directory-divider.png"
REGULAR_RAID_SIZES=("Solo","Duo","Trio","4-Man","5-Man")
SHARED_SIZE_RAIDS=("The Fractured Archive","Theatre of Blood","Chambers of Xeric")
RAIDS={
 "The Fractured Archive":[*REGULAR_RAID_SIZES,"6-Man"],
 "Theatre of Blood":[*REGULAR_RAID_SIZES[1:],"Hard Mode · Trio","Hard Mode · 4-Man","Hard Mode · 5-Man"],
 "Chambers of Xeric":[*(size for size in REGULAR_RAID_SIZES if size!="4-Man"),"Challenge Mode · Solo","Challenge Mode · Duo","Challenge Mode · Trio","Challenge Mode · 5-Man"],
 "Tombs of Amascut":["Expert · Solo","Expert · Duo","Expert · 8-Man"]}
RAID_LABELS={
 "The Fractured Archive":"TFA",
 "Theatre of Blood":"ToB",
 "Chambers of Xeric":"CoX",
 "Tombs of Amascut":"ToA",
}
TEAM_BOSS_SIZES={"Nex":{"Duo":2,"Trio":3},"The Hueycoatl":{"Trio":3,"5-Man":5}}
BOSSES={
 "Inferno":["Standard"],
 "Fortis Colosseum":["Standard"],
 "Fight Caves":["Standard"],
 "Alchemical Hydra":["Standard"],
 "Amoxliatl":["Standard"],
 "Araxxor":["Standard"],
 "Grotesque Guardians":["Standard"],
 "Gauntlet":["Standard"],
 "Corrupted Gauntlet":["Standard"],
 "Doom of Mokhaiotl":["Standard"],
 "Demonic Brutus":["Standard"],
 "Hespori":["Standard"],
 "Mad Angel":["Standard"],
 "Maggot King":["Standard"],
 "Phantom Muspah":["Standard"],
 "Phosani's Nightmare":["Standard"],
 "Royal Titans":["Standard"],
 "Vorkath":["Standard"],
 "Yama":["Standard"],
 "Zulrah":["Standard"],
 **{activity:list(sizes) for activity,sizes in TEAM_BOSS_SIZES.items()},
 "Duke Sucellus":["Normal","Awakened"],
 "The Leviathan":["Normal","Awakened"],
 "Vardorvis":["Normal","Awakened"],
 "The Whisperer":["Normal","Awakened"]}
CATS={"Raids":RAIDS,"Bosses":BOSSES}
NON_SOLO_BOSSES={"Yama","Royal Titans"}
ADDED_BOSSES=("Hespori","Amoxliatl",*TEAM_BOSS_SIZES)
PB_DIRECTORY_GROUPS=(
 ("Minigames",("Inferno","Fortis Colosseum","Fight Caves")),
 ("Raids",tuple(RAIDS)),
 ("Slayer Bosses",("Alchemical Hydra","Araxxor","Grotesque Guardians")),
 ("Bosses",tuple(sorted((
  "Gauntlet","Corrupted Gauntlet","Doom of Mokhaiotl","Demonic Brutus",
  "Mad Angel","Maggot King","Phantom Muspah","Phosani's Nightmare",
  "Royal Titans","Vorkath","Yama","Zulrah",*ADDED_BOSSES,
 ),key=str.casefold))),
 ("DT2 Bosses",("Duke Sucellus","The Leviathan","Vardorvis","The Whisperer")),
)
PB_DIRECTORY_ORDER=tuple(name for _,names in PB_DIRECTORY_GROUPS for name in names)
PB_DIRECTORY_FIRST_ACTIVITIES=frozenset(name for _,names in PB_DIRECTORY_GROUPS[:3] for name in names)
ROYAL_TITANS_35_PARTNER="What A Piety"
royal_titans_35_partner_id=None

def solo_boss_variant(activity,variant):
 return team_size("Bosses",variant,activity)==1
PB_EARLIEST_DATE=datetime(2026,11,7).date()

def pb_date_eligible(value):
 return value>=PB_EARLIEST_DATE


def parse_pb_date(raw):
 for date_format in ("%m-%d-%Y","%Y-%m-%d","%m/%d/%Y"):
  try:
   return datetime.strptime(raw.strip(),date_format).date()
  except ValueError:
   pass
 return None

def stored_member_ids(r):
 try: raw=r["member_ids"]
 except (KeyError,IndexError): raw=None
 return list(dict.fromkeys(x.strip() for x in (raw or "").split(",") if x.strip().isdigit()))

def is_royal_titans_35(r):
 return (
  r["guild"]==NOVUS_GUILD_ID and r["id"]==35
  and r["category"]=="Bosses" and r["activity"]=="Royal Titans"
  and r["variant"]=="Standard" and r["ms"]==46800
  and r["pb_date"]=="2026-11-11"
 )

def public_members(r):
 """Render every saved teammate without assuming that the submitter played."""
 ids=stored_member_ids(r)
 names=[name.strip() for name in (r["members"] or "").split(",") if name.strip()]
 if is_royal_titans_35(r) and len(ids)==1 and ids[0]!=str(r["submitter"]):
  # Staff confirmed this older entry's missing teammate. Keep the correction
  # display-only and never infer other teammates from who submitted a PB.
  partner=(f"<@{royal_titans_35_partner_id}>" if royal_titans_35_partner_id
           else clean(ROYAL_TITANS_35_PARTNER))
  return f"<@{ids[0]}> · {partner}"
 expected=team_size(r["category"],r["variant"],r["activity"])
 if ids and (
  len(ids)>=len(names) or (expected is not None and len(ids)==expected)
  or (r["activity"] in NON_SOLO_BOSSES and len(ids)==2)
 ):
  return " · ".join(f"<@{x}>" for x in ids)
 # Older data can contain the full roster as text but only some Discord IDs.
 # Show the full saved names rather than guessing which IDs go with them.
 return " · ".join(clean(name) for name in names)

def competition_ranked(results):
 """Equal recorded times share a competition rank (1, 2, 2, 4)."""
 previous=None
 rank=0
 for position,record in enumerate(results,1):
  if record["ms"]!=previous:
   rank=position
   previous=record["ms"]
  yield rank,record

def unique_solo_results(results,limit=5):
 unique=[]
 seen=set()
 for r in results:
  raw_ids=r["member_ids"] or ""
  ids=[value.strip() for value in raw_ids.split(",") if value.strip().isdigit()]
  member_key=ids[0] if ids else clean(r["members"]).casefold()
  if member_key in seen:
   continue
  if limit<=0 or (len(unique)>=limit and r["ms"]!=unique[-1]["ms"]):
   break
  seen.add(member_key)
  unique.append(r)
 return unique

def unique_team_results(results,limit=5):
 unique=[]
 seen=set()
 for r in results:
  raw_ids=r["member_ids"] or ""
  ids=sorted(
   value.strip()
   for value in raw_ids.split(",")
   if value.strip().isdigit()
  )
  if ids:
   team_key=tuple(ids)
  else:
   team_key=tuple(
    sorted(
     name.strip().casefold()
     for name in str(r["members"]).split(",")
     if name.strip()
    )
   )
  if team_key in seen:
   continue
  if limit<=0 or (len(unique)>=limit and r["ms"]!=unique[-1]["ms"]):
   break
  seen.add(team_key)
  unique.append(r)
 return unique

PUBLIC_PROOF_URLS={}
PUBLIC_PROOF_LOCK=asyncio.Lock()
PROOF_THREAD_LOCK=asyncio.Lock()
PROOF_THREAD_NAME="PB Proof Archive"
PROOF_THREAD_RETRY_AT={}
PROOF_LINK_REFRESH_SECONDS=3*60*60

def proof_text(r,label="Proof",*,omit=()):
 if r["id"] in omit:
  return ""
 proof=r["proof"]
 if is_private_proof(proof):
  proof=PUBLIC_PROOF_URLS.get(proof,"")
 return f"[{label}]({proof})" if proof and valid_url(proof) else ""

def players_with_proof(r,*,omit=()):
 evidence=proof_text(r,omit=omit)
 return public_members(r)+(f" · {evidence}" if evidence else "")

def cache_public_attachment(ref,attachment):
 if discord_attachment_key(attachment.url):
  PUBLIC_PROOF_URLS[ref]=attachment.url
  return True
 return False

def proof_link_needs_refresh(url,at):
 if not url:
  return True
 try:
  return int(parse_qs(urlparse(url).query)["ex"][0],16)<=at+2*PROOF_LINK_REFRESH_SECONDS
 except (KeyError,ValueError,IndexError):
  return True

def short_record(r,rank,include_variant=False,*,omit=()):
 icon=card_rank_icon(rank+1,r["guild"])
 lines=[f"{icon} **{fmt(r['ms'])}**"]
 if include_variant and (mode:=pb_display_variant(r["activity"],r["variant"])):
  lines.append(f"**{mode}**")
 players=players_with_proof(r,omit=omit)
 if r["id"] in omit:
  players+=f" · PB #{r['id']}"
 lines.append(players)
 if rank==0:
  lines.append(f"-# {check()} {pb_date_label(r['pb_date'])}")
 return "\n".join(lines)

def discord_updated(timestamp):
 if not timestamp:return None
 try:
  parsed=datetime.fromisoformat(timestamp.replace("Z","+00:00"))
  if parsed.tzinfo is None:
   parsed=parsed.replace(tzinfo=timezone.utc)
  return f"<t:{int(parsed.timestamp())}:R>"
 except (TypeError,ValueError,OverflowError):
  return None


def pb_date_label(value):
 """Show the exact stored PB date without timezone conversion."""
 if not value:return "Date unavailable"
 try:
  parsed=datetime.strptime(str(value),"%Y-%m-%d").date()
  return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
 except ValueError:
  return "Date unavailable"

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
# Server emoji names correspond to the PNG files in the Novus Discord emoji pack.
# No hardcoded emoji IDs: existing server emojis are resolved at render time.
ACTIVITY_EMOJIS={
 "The Fractured Archive":"tfa",
 "Theatre of Blood":"verzik",
 "Tombs of Amascut":"warden",
 "Chambers of Xeric":"COX",
 "Inferno":"zuk",
 "Fortis Colosseum":"sol_heredit",
 "Fight Caves":"jad",
 "Alchemical Hydra":"hydra",
 "Amoxliatl":"amoxliatl",
 "Araxxor":"araxxor",
 "Grotesque Guardians":"dawn",
 "Gauntlet":"crystalline_hunllef",
 "Corrupted Gauntlet":"corrupted_hunllef",
 "Doom of Mokhaiotl":"doom",
 "Demonic Brutus":"demonic_brutus",
 "Hespori":"hespori",
 "Mad Angel":"mad_angel",
 "Maggot King":"maggot_king",
 "Phantom Muspah":"muspah",
 "Phosani's Nightmare":"nightmare",
 "Royal Titans":"eldric",
 "Vorkath":"vorkath",
 "Yama":"yama",
 "Zulrah":"zulrah",
 "Nex":"nex",
 "The Hueycoatl":"huey",
 "Duke Sucellus":"duke_sucellus",
 "The Leviathan":"leviathan",
 "Vardorvis":"vardorvis",
 "The Whisperer":"whisperer",
}

ACTIVITY_EMOJI_CACHE={}
PB_PODIUM_FALLBACK={1:"#1",2:"#2",3:"#3"}
PB_PODIUM_NAMES={rank:f"pb{rank}" for rank in PB_PODIUM_FALLBACK}
PB_FEATURED_HEADING="## "
PB_TOP10_TITLE="## ✦ NOVUS | OVERALL TOP 10"
PB_RAIDS_TITLE="## ✦ NOVUS | RAIDS TOP 10"
PB_TOP10_PODIUM_HEADING="## "
PB_PLACEMENT_POINTS=(5,3,1)


def podium_icon(rank,guild_id):
 if rank not in PB_PODIUM_FALLBACK:
  return f"**{rank}.**"
 name=PB_PODIUM_NAMES[rank]
 if guild_id==NOVUS_GUILD_ID:
  return f"<:{name}:{NOVUS_PB_TROPHY_IDS[rank]}>"
 return ACTIVITY_EMOJI_CACHE.get(guild_id,{}).get(name) or PB_PODIUM_FALLBACK[rank]

def card_rank_icon(rank,guild_id):
 return podium_icon(rank,guild_id) if rank in PB_PODIUM_FALLBACK else f"{rank}."


# Preserve a name-width inset in Discord subtext without indenting the legend.
PB_TROPHY_COUNT_INDENTS=(
 "\u200b\u2003\u2003\u2002",  # Podium headings use the wider trophy emoji.
 "\u200b\u2003\u2002\u2005",  # Single-digit numbered rows.
 "\u200b\u2003\u2003\u2005",  # Two-digit numbered rows.
)


def top10_trophy_subtext(guild_id,values,*,scoring=False,rank=4):
 prefix="Scoring · " if scoring else ""
 parts=(
  f"{podium_icon(rank,guild_id)} "
  + (f"+{value} {'pt' if value==1 else 'pts'}" if scoring else f"× {value}")
  for rank,value in enumerate(values,1)
 )
 indent="" if scoring else PB_TROPHY_COUNT_INDENTS[0 if rank<=3 else 2 if rank>=10 else 1]
 return "-# "+indent+"*"+prefix+" · ".join(parts)+"*"


async def fetch_activity_emojis(guild):
 try:
  server_emojis=await guild.fetch_emojis()
 except discord.HTTPException:
  logging.warning("Could not fetch server emojis for %s; using cache",guild.id)
  cached=dict(ACTIVITY_EMOJI_CACHE.get(guild.id,{}))
  cached.update({emoji.name.casefold():str(emoji) for emoji in guild.emojis})
  ACTIVITY_EMOJI_CACHE[guild.id]=cached
 else:
  ACTIVITY_EMOJI_CACHE[guild.id]={
   emoji.name.casefold():str(emoji) for emoji in server_emojis
  }
 return ACTIVITY_EMOJI_CACHE[guild.id]

def activity_icon(activity):
 name=ACTIVITY_EMOJIS.get(activity)
 if not name:return ""
 guild=bot.get_guild(GUILD_ID) if GUILD_ID else (bot.guilds[0] if bot.guilds else None)
 if not guild:return ""
 if guild.id==NOVUS_GUILD_ID and activity in NOVUS_ADDED_BOSS_EMOJIS:
  return NOVUS_ADDED_BOSS_EMOJIS[activity]+" "
 resolved=ACTIVITY_EMOJI_CACHE.get(guild.id,{}).get(name.casefold())
 if not resolved:
  emoji=next((e for e in guild.emojis if e.name.casefold()==name.casefold()),None)
  resolved=str(emoji) if emoji else ""
 return f"{resolved} " if resolved else ""

def pb_activity_emoji_revision():
 """Re-run historical card refresh when a server encounter emoji is replaced."""
 mapping="|".join(f"{name}:{activity_icon(name).strip()}" for name in sorted(ACTIVITY_EMOJIS))
 return hashlib.sha256(mapping.encode()).hexdigest()[:12]


def pb_boss_thumbnail(activity):
 """Use the same custom Discord emoji as the PB board, or omit the thumbnail."""
 icon=activity_icon(activity).strip()
 match=re.fullmatch(r"<(a?):[^:>]+:([0-9]+)>",icon)
 if not match:
  return None
 extension="gif" if match[1] else "png"
 return ui.Thumbnail(f"https://cdn.discordapp.com/emojis/{match[2]}.{extension}?size=128")


# Discord may return a thumbnail before its media proxy has finished unfurling it.
_PB_ICON_WARMED={}
_PB_THUMBNAIL_TASKS=set()
_PB_THUMBNAIL_GATE=asyncio.Semaphore(2)

async def warm_pb_icon(activity):
 thumbnail=pb_boss_thumbnail(activity)
 if thumbnail is None:return False
 url=thumbnail.media.url
 clock=asyncio.get_running_loop().time()
 if _PB_ICON_WARMED.get(url,0)>clock:return True
 try:
  async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
   async with session.get(url,allow_redirects=False) as response:
    if response.status!=200 or not response.headers.get("Content-Type","").startswith("image/"):
     return False
    await response.read()
  _PB_ICON_WARMED[url]=clock+3600
  return True
 except (aiohttp.ClientError,TimeoutError):
  return False

def _pb_thumbnail_media(parts,url):
 for part in parts:
  if part.get("type")==11 and part.get("media",{}).get("url")==url:
   return part["media"]
  found=_pb_thumbnail_media(part.get("components",[]),url)
  if found is not None:return found
  if part.get("accessory"):
   found=_pb_thumbnail_media([part["accessory"]],url)
   if found is not None:return found
 return None

def _pb_media_ready(media):
 return bool(media and media.get("proxy_url") and media.get("width",0)>0 and media.get("height",0)>0)

def _pb_writable_components(value):
 # Keep the latest message structure, including buttons and attachment URLs.
 # Discord only accepts the URL in an unfurled media item.
 if isinstance(value,list):return [_pb_writable_components(v) for v in value]
 if isinstance(value,dict):
  return {k:({"url":v["url"]} if k=="media" and isinstance(v,dict) and "url" in v
             else _pb_writable_components(v)) for k,v in value.items()}
 return value

async def verify_pb_thumbnail(channel_id,message_id,activity,*,initial_delay=4):
 from discord.http import Route
 thumbnail=pb_boss_thumbnail(activity)
 if thumbnail is None:return
 url=thumbnail.media.url
 route=Route("GET","/channels/{channel_id}/messages/{message_id}",channel_id=channel_id,message_id=message_id)
 try:
  await asyncio.sleep(initial_delay)
  async with _PB_THUMBNAIL_GATE:
   for attempt in range(3):
    payload=await bot.http.request(route)
    if not bot.user or str(payload.get("author",{}).get("id"))!=str(bot.user.id):return
    parts=payload.get("components",[])
    media=_pb_thumbnail_media(parts,url)
    if media is None:return
    if _pb_media_ready(media):
     logging.info("PB thumbnail metadata ready message=%s activity=%s retries=%s",message_id,activity,attempt)
     return
    if attempt==2:break
    def active_review(items):
     return any((str(item.get("custom_id","")).startswith(("pb:approve:","pb:deny:","pb:request:")) and not item.get("disabled",False)) or active_review(item.get("components",[])) or active_review([item["accessory"]] if item.get("accessory") else []) for item in items)
    if active_review(parts):return
    if not await warm_pb_icon(activity):break
    # Re-read after the network warmup to avoid replacing a stale review layout.
    payload=await bot.http.request(route)
    if not bot.user or str(payload.get("author",{}).get("id"))!=str(bot.user.id):return
    parts=payload.get("components",[])
    media=_pb_thumbnail_media(parts,url)
    if media is None or _pb_media_ready(media):return
    await bot.http.request(Route("PATCH","/channels/{channel_id}/messages/{message_id}",channel_id=channel_id,message_id=message_id),
                           json={"components":_pb_writable_components(parts),"allowed_mentions":{"parse":[]}})
    await asyncio.sleep(8*(attempt+1))
   logging.warning("PB thumbnail metadata incomplete message=%s activity=%s",message_id,activity)
 except discord.NotFound:
  return
 except (discord.HTTPException,ValueError,TypeError):
  logging.exception("PB thumbnail verification failed message=%s",message_id)

def schedule_pb_thumbnail(channel_id,message_id,activity):
 key=(channel_id,message_id)
 if key in _PB_THUMBNAIL_TASKS:return
 _PB_THUMBNAIL_TASKS.add(key)
 async def run():
  try:await verify_pb_thumbnail(channel_id,message_id,activity)
  finally:_PB_THUMBNAIL_TASKS.discard(key)
 start_logged_task(run(),name=f"pb-thumbnail-{message_id}")

async def audit_pb_thumbnails_once():
 # A bounded historical audit, with no edits to already-unfurled thumbnails.
 key="pb_thumbnail_metadata_audit_v1"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(key,)):return
 rows=await store.all("SELECT activity,review_channel,review_message FROM submissions WHERE guild=? AND status IN ('approved','denied') AND review_channel IS NOT NULL AND review_message IS NOT NULL ORDER BY id DESC LIMIT 300",(NOVUS_GUILD_ID,))
 for row in rows:
  await verify_pb_thumbnail(row["review_channel"],row["review_message"],row["activity"],initial_delay=0)
  await asyncio.sleep(0.6)
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES(?,?)",(key,now()))
  await store.conn.commit()
 logging.info("PB thumbnail metadata historical audit finished cards=%s",len(rows))


def pb_thumbnail_matches(view,activity):
 expected=pb_boss_thumbnail(activity)
 thumbnails=[item for item in view.walk_children() if isinstance(item,ui.Thumbnail)]
 if expected is None:
  return not thumbnails
 expected_path=urlparse(expected.media.url).path
 return any(urlparse(item.media.url).path==expected_path for item in thumbnails)


def pb_boss_detail_item(activity,content):
 details=ui.TextDisplay(content)
 thumbnail=pb_boss_thumbnail(activity)
 return ui.Section(details,accessory=thumbnail) if thumbnail else details


def clean(v): return discord.utils.escape_mentions(discord.utils.escape_markdown(str(v)))

def pb_display_variant(activity,variant):
 """Hide the internal default format for bosses with no alternate modes."""
 if variant=="Standard" and BOSSES.get(activity)==["Standard"]:
  return ""
 return clean(variant) if variant else ""

def pb_activity_label(activity,variant):
 label=clean(activity)
 mode=pb_display_variant(activity,variant)
 return f"{label} · {mode}" if mode else label

def pb_variant_suffix(activity,variant):
 mode=pb_display_variant(activity,variant)
 return f" · {mode}" if mode else ""
def valid_url(v):
 try:
  x=urlparse(v); return x.scheme in ("http","https") and bool(x.netloc)
 except ValueError: return False
def parse_ms(s):
 raw=s.strip()
 # Under one minute, seconds may be supplied without a 00: prefix.
 if re.fullmatch(r"\d{1,2}(?:\.\d{1,3})?",raw):
  parts=["0",raw]
 else:
  parts=raw.split(":")
 if len(parts) not in (2,3) or any(not x.isdecimal() for x in parts[:-1]):
  raise ValueError("Use MM:SS.ss, SS.ss, or HH:MM:SS.ss.")
 if not re.fullmatch(r"\d{1,2}(?:\.\d{1,3})?",parts[-1]):
  raise ValueError("Invalid seconds.")
 secs,*fraction=parts[-1].split(".")
 seconds=int(secs)
 ms=int(fraction[0].ljust(3,"0")) if fraction else 0
 minutes=int(parts[-2])
 hours=int(parts[0]) if len(parts)==3 else 0
 if seconds>59 or (len(parts)==3 and minutes>59):
  raise ValueError("Invalid seconds/minutes.")
 total=((hours*60+minutes)*60+seconds)*1000+ms
 if not 0<total<=86400000:
  raise ValueError("Time must be positive and within 24h.")
 return total
PB_TICK_MS=600
PB_TICK_HELP="PB times are automatically rounded to the nearest 0.60s game tick. Enable precise timing in-game for the most accurate proof."
def valid_tick_time(ms):
 return type(ms) is int and ms>0 and ms%PB_TICK_MS==0

def round_pb_time(ms):
 # Integer milliseconds avoid floating-point errors; midpoint ties round up.
 rounded=((ms+PB_TICK_MS//2)//PB_TICK_MS)*PB_TICK_MS
 if not valid_tick_time(rounded):
  raise ValueError("PB time must round to at least one game tick (0.60s).")
 return rounded

def fmt(ms):
 s,m=divmod(ms,1000); minute,sec=divmod(s,60); hour,minute=divmod(minute,60)
 cs=m//10
 if hour:
  return f"{hour}:{minute:02}:{sec:02}.{cs:02}"
 if minute:
  return f"{minute}:{sec:02}.{cs:02}"
 return f"{sec:02}.{cs:02}"

def proof_looks_like_media(url):
 try:
  path=urlparse(url).path.lower()
  return path.endswith((".png",".jpg",".jpeg",".gif",".webp",".mp4",".mov",".webm"))
 except ValueError:
  return False
def canonical_raid_variant(category,activity,variant):
 if category=="Raids" and activity in SHARED_SIZE_RAIDS and variant.startswith("Normal · "):
  size=variant.removeprefix("Normal · ")
  if size in REGULAR_RAID_SIZES and size in RAIDS[activity]:
   return size
 return variant

def team_size(cat,variant,activity=None):
 if cat=="Bosses":
  if activity in TEAM_BOSS_SIZES:
   return TEAM_BOSS_SIZES[activity].get(variant)
  return None if activity in NON_SOLO_BOSSES else 1
 if "Solo" in variant:return 1
 if "Duo" in variant:return 2
 if "Trio" in variant:return 3
 m=re.search(r"(\d+)-Man",variant);return int(m.group(1)) if m else None

def review_members(r):
 return public_members(r)

class Store:
 def __init__(self):self.conn=None;self.lock=asyncio.Lock()
 async def open(self):
  os.makedirs(os.path.dirname(os.path.abspath(DBPATH)),exist_ok=True)
  self.conn=await aiosqlite.connect(DBPATH)
  self.conn.row_factory=aiosqlite.Row
  await self.conn.execute("PRAGMA journal_mode=WAL")
  await self.conn.executescript("""CREATE TABLE IF NOT EXISTS submissions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,guild INTEGER NOT NULL,submitter INTEGER NOT NULL,
  category TEXT NOT NULL,activity TEXT NOT NULL,variant TEXT NOT NULL,
  members TEXT NOT NULL,member_ids TEXT,ms INTEGER NOT NULL,pb_date TEXT,proof TEXT,status TEXT NOT NULL DEFAULT 'pending',
  reviewer INTEGER,review_channel INTEGER,review_message INTEGER,created TEXT,updated TEXT);
  CREATE INDEX IF NOT EXISTS pb_rank ON submissions(guild,category,activity,variant,status,ms);
  CREATE TABLE IF NOT EXISTS pb_submission_dedup(key TEXT PRIMARY KEY, submission_id INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS pb_proof_dates(proof TEXT PRIMARY KEY,suggested_date TEXT,checked_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS pb_proof_revisions(id INTEGER PRIMARY KEY AUTOINCREMENT,pb INTEGER NOT NULL,guild INTEGER NOT NULL,reviewer INTEGER NOT NULL,old_proof TEXT,new_proof TEXT,changed_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS pb_announcement_outbox(pb INTEGER PRIMARY KEY,guild INTEGER NOT NULL,previous_ms INTEGER,created TEXT NOT NULL,message INTEGER);
  CREATE TABLE IF NOT EXISTS pb_refresh_pending(guild INTEGER NOT NULL,activity TEXT NOT NULL,generation TEXT NOT NULL,PRIMARY KEY(guild,activity));
  CREATE TABLE IF NOT EXISTS panels(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER);
  CREATE TABLE IF NOT EXISTS pb_podium_holders(
    guild INTEGER NOT NULL,rank INTEGER NOT NULL,member_id INTEGER NOT NULL,
    PRIMARY KEY(guild,rank));
  CREATE TABLE IF NOT EXISTS pb_raid_podium_holders(
    guild INTEGER NOT NULL,rank INTEGER NOT NULL,member_id INTEGER NOT NULL,
    PRIMARY KEY(guild,rank));
  CREATE TABLE IF NOT EXISTS panel_banners(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER);
  CREATE TABLE IF NOT EXISTS panel_raids(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER);
  CREATE TABLE IF NOT EXISTS panel_directory_primary(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER);
  CREATE TABLE IF NOT EXISTS one_time_pb_migrations(name TEXT PRIMARY KEY,applied TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS panel_bosses(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER);
  CREATE TABLE IF NOT EXISTS boss_board_messages(guild INTEGER NOT NULL,activity TEXT NOT NULL,channel INTEGER NOT NULL,message INTEGER NOT NULL,PRIMARY KEY(guild,activity));
  CREATE TABLE IF NOT EXISTS raid_board_pages(guild INTEGER NOT NULL,activity TEXT NOT NULL,page INTEGER NOT NULL,channel INTEGER NOT NULL,message INTEGER NOT NULL,PRIMARY KEY(guild,activity,page));
  CREATE TABLE IF NOT EXISTS pb_superseded_public_posts(guild INTEGER NOT NULL,channel INTEGER NOT NULL,message INTEGER NOT NULL,PRIMARY KEY(guild,channel,message));
  CREATE TABLE IF NOT EXISTS panel_snapshot(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER);
  CREATE TABLE IF NOT EXISTS panel_footer(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER);
  CREATE TABLE IF NOT EXISTS proof_threads(guild INTEGER PRIMARY KEY,parent INTEGER NOT NULL,thread INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS proof_button_cards(guild INTEGER NOT NULL,message INTEGER NOT NULL,PRIMARY KEY(guild,message));
  CREATE TABLE IF NOT EXISTS proof_thread_messages(
    guild INTEGER NOT NULL,proof TEXT NOT NULL,thread INTEGER NOT NULL,message INTEGER NOT NULL,
    PRIMARY KEY(guild,proof)
  );""")
  async with self.conn.execute("PRAGMA table_info(submissions)") as c:
   columns={row[1] async for row in c}
  if "member_ids" not in columns:
   await self.conn.execute("ALTER TABLE submissions ADD COLUMN member_ids TEXT")
  if "pb_date" not in columns:
   await self.conn.execute("ALTER TABLE submissions ADD COLUMN pb_date TEXT")
  # Relabel existing PBs in place so all readers see one regular bracket per size.
  migration=await self.conn.executemany(
   """UPDATE submissions SET variant=? WHERE category='Raids'
      AND activity=? AND variant=?""",
   [(size,activity,f"Normal · {size}") for activity in SHARED_SIZE_RAIDS
    for size in REGULAR_RAID_SIZES if size in RAIDS[activity]]
  )
  await self.conn.commit()
  if migration.rowcount:
   logging.info("Relabelled %s existing regular raid PBs by team size",migration.rowcount)
 async def one(self,q,args=()):
  async with self.conn.execute(q,args) as c:return await c.fetchone()
 async def all(self,q,args=()):
  async with self.conn.execute(q,args) as c:return await c.fetchall()
 async def save_proof_thread(self,guild,parent,thread):
  async with self.lock:
   await self.conn.execute("""INSERT INTO proof_threads VALUES(?,?,?) ON CONFLICT(guild)
                    DO UPDATE SET parent=excluded.parent,thread=excluded.thread""",(guild,parent,thread))
   await self.conn.commit()
 async def save_proof_message(self,guild,proof,thread,message):
  async with self.lock:
   await self.conn.execute("""INSERT INTO proof_thread_messages VALUES(?,?,?,?) ON CONFLICT(guild,proof)
                    DO UPDATE SET thread=excluded.thread,message=excluded.message""",(guild,proof,thread,message))
   await self.conn.commit()
 async def unmark_proof_button_card(self,guild,message):
  async with self.lock:
   await self.conn.execute("DELETE FROM proof_button_cards WHERE guild=? AND message=?",(guild,message))
   await self.conn.commit()
 async def mark_proof_button_card(self,guild,message):
  async with self.lock:
   await self.conn.execute("INSERT OR IGNORE INTO proof_button_cards VALUES(?,?)",(guild,message))
   await self.conn.commit()
 async def add(self,g,u,cat,act,v,m,member_ids,ms,pb_date,p):
  v=canonical_raid_variant(cat,act,v)
  async with self.lock:
   c=await self.conn.execute("""INSERT INTO submissions(guild,submitter,category,activity,variant,members,member_ids,ms,pb_date,proof,created,updated)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",(g,u,cat,act,v,m,member_ids,ms,pb_date,p,now(),now()))
   await self.conn.commit();return c.lastrowid
 async def add_once(self,key,g,u,cat,act,v,m,member_ids,ms,pb_date,p):
  """Atomically deduplicate identical proof submissions, without blocking distinct PBs."""
  v=canonical_raid_variant(cat,act,v)
  async with self.lock:
   try:
    await self.conn.execute("BEGIN IMMEDIATE")
    existing=await self.one("""SELECT s.* FROM pb_submission_dedup d JOIN submissions s
      ON s.id=d.submission_id WHERE d.key=? AND s.status IN ('pending','awaiting_proof','approved')""",(key,))
    if existing:
     await self.conn.commit()
     return existing["id"],False
    c=await self.conn.execute("""INSERT INTO submissions(guild,submitter,category,activity,variant,members,member_ids,ms,pb_date,proof,created,updated)
       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",(g,u,cat,act,v,m,member_ids,ms,pb_date,p,now(),now()))
    sid=c.lastrowid
    await self.conn.execute("INSERT OR REPLACE INTO pb_submission_dedup VALUES(?,?)",(key,sid))
    await self.conn.commit()
    return sid,True
   except BaseException:
    await self.conn.rollback()
    raise
 async def change(self,sid,prev,target,reviewer=None,proof=None,pb_date=None,expected_proof=None):
  async with self.lock:
   try:
    record=await self.one("SELECT * FROM submissions WHERE id=? AND status=?",(sid,prev))
    if not record or (expected_proof is not None and record["proof"]!=expected_proof):
     return False
    g=record["guild"]
    previous_leader=await self.best_approved(g,record["category"],record["activity"],record["variant"]) if target=="approved" else None
    if (prev=="approved" or target=="approved") and not await self.podium_holders(g):
     # Bootstrap before the new result can change who held the spot.
     await self.rank_and_save_pb_points(g)
    if (prev=="approved" or target=="approved") and not await self.podium_holders(g,raids_only=True):
     await self.rank_and_save_pb_points(g,raids_only=True)
    if proof is None:
     if pb_date is None:
      c=await self.conn.execute("UPDATE submissions SET status=?,reviewer=?,updated=? WHERE id=? AND status=?",
        (target,reviewer,now(),sid,prev))
     else:
      c=await self.conn.execute("UPDATE submissions SET status=?,reviewer=?,pb_date=?,updated=? WHERE id=? AND status=?",
        (target,reviewer,pb_date,now(),sid,prev))
    else:
     c=await self.conn.execute("UPDATE submissions SET status=?,proof=?,updated=? WHERE id=? AND status=?",
       (target,proof,now(),sid,prev))
    if c.rowcount==1 and (prev=="approved" or target=="approved"):
     await self.conn.execute("INSERT OR REPLACE INTO pb_refresh_pending VALUES(?,?,?)",(g,record["activity"],now()))
     if target=="approved" and (previous_leader is None or record["ms"]<previous_leader["ms"]):
      await self.conn.execute("INSERT OR IGNORE INTO pb_announcement_outbox VALUES(?,?,?,?,NULL)",(sid,g,previous_leader["ms"] if previous_leader else None,now()))
     await self.rank_and_save_pb_points(g)
     await self.rank_and_save_pb_points(g,raids_only=True)
    await self.conn.commit()
    return c.rowcount==1
   except BaseException:
    await self.conn.rollback()
    raise
 async def attach_review(self,sid,ch,msg):
  async with self.lock:
   await self.conn.execute("UPDATE submissions SET review_channel=?,review_message=? WHERE id=?",(ch,msg,sid))
   await self.conn.commit()
 async def replace_proof(self,sid,guild,old,new,*,status=None,reopen=False,actor=None):
  async with self.lock:
   values="proof=?,status='pending',updated=?" if reopen else "proof=?"
   query=f"UPDATE submissions SET {values} WHERE id=? AND guild=? AND proof IS ?"
   args=(new,now(),sid,guild,old) if reopen else (new,sid,guild,old)
   if status is not None:
    query+=" AND status=?"
    args+=(status,)
   c=await self.conn.execute(query,args)
   if c.rowcount==1 and actor is not None and old!=new:
    await self.conn.execute("INSERT INTO pb_proof_revisions(pb,guild,reviewer,old_proof,new_proof,changed_at) VALUES(?,?,?,?,?,?)",(sid,guild,actor,old,new,now()))
    if status=="approved":
     record=await self.one("SELECT activity FROM submissions WHERE id=?",(sid,))
     await self.conn.execute("INSERT OR REPLACE INTO pb_refresh_pending VALUES(?,?,?)",(guild,record["activity"],now()))
   await self.conn.commit()
   return c.rowcount==1
 async def panel(self,g):return await self.one("SELECT * FROM panels WHERE guild=?",(g,))
 async def set_panel(self,g,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO panels VALUES(?,?,?) ON CONFLICT(guild) DO UPDATE
   SET channel=excluded.channel,message=excluded.message""",(g,ch,msg))
   await self.conn.commit()
 async def banner(self,g):return await self.one("SELECT * FROM panel_banners WHERE guild=?",(g,))
 async def set_banner(self,g,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO panel_banners VALUES(?,?,?) ON CONFLICT(guild) DO UPDATE
   SET channel=excluded.channel,message=excluded.message""",(g,ch,msg))
   await self.conn.commit()
 async def raid_panel(self,g):return await self.one("SELECT * FROM panel_raids WHERE guild=?",(g,))
 async def set_raid_panel(self,g,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO panel_raids VALUES(?,?,?) ON CONFLICT(guild) DO UPDATE
   SET channel=excluded.channel,message=excluded.message""",(g,ch,msg))
   await self.conn.commit()
 async def primary_directory(self,g):return await self.one("SELECT * FROM panel_directory_primary WHERE guild=?",(g,))
 async def set_primary_directory(self,g,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO panel_directory_primary VALUES(?,?,?) ON CONFLICT(guild) DO UPDATE
   SET channel=excluded.channel,message=excluded.message""",(g,ch,msg))
   await self.conn.commit()
 async def boss_panel(self,g):return await self.one("SELECT * FROM panel_bosses WHERE guild=?",(g,))
 async def set_boss_panel(self,g,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO panel_bosses VALUES(?,?,?) ON CONFLICT(guild) DO UPDATE
   SET channel=excluded.channel,message=excluded.message""",(g,ch,msg))
   await self.conn.commit()
 async def boss_board(self,g,activity):
  return await self.one(
   "SELECT * FROM boss_board_messages WHERE guild=? AND activity=?",
   (g,activity)
  )
 async def boss_boards(self,g):
  return await self.all(
   "SELECT * FROM boss_board_messages WHERE guild=?",
   (g,)
  )
 async def set_boss_board(self,g,activity,ch,msg):
  async with self.lock:
   await self.conn.execute(
    """INSERT INTO boss_board_messages(guild,activity,channel,message)
    VALUES(?,?,?,?) ON CONFLICT(guild,activity) DO UPDATE SET
    channel=excluded.channel,message=excluded.message""",
    (g,activity,ch,msg)
   )
   await self.conn.commit()
 async def clear_boss_boards(self,g):
  async with self.lock:
   await self.conn.execute(
    "DELETE FROM boss_board_messages WHERE guild=?",
    (g,)
   )
   await self.conn.execute("DELETE FROM raid_board_pages WHERE guild=?",(g,))
   await self.conn.commit()
 async def raid_pages(self,g,activity=None):
  if activity is None:
   return await self.all("SELECT * FROM raid_board_pages WHERE guild=? ORDER BY activity,page",(g,))
  return await self.all("SELECT * FROM raid_board_pages WHERE guild=? AND activity=? ORDER BY page",(g,activity))
 async def set_raid_page(self,g,activity,index,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO raid_board_pages VALUES(?,?,?,?,?)
    ON CONFLICT(guild,activity,page) DO UPDATE SET channel=excluded.channel,message=excluded.message""",
    (g,activity,index,ch,msg))
   await self.conn.commit()
 async def remove_raid_page(self,g,activity,index):
  async with self.lock:
   await self.conn.execute("DELETE FROM raid_board_pages WHERE guild=? AND activity=? AND page=?",(g,activity,index))
   await self.conn.commit()
 async def switch_public_board_tail(self,g,ch,replacements,superseded):
  async with self.lock:
   try:
    for key,ids in replacements.items():
     primary,*extra=ids
     if key==SNAPSHOT_CONTINUATION_KEY:
      await self.conn.execute("UPDATE panel_snapshot SET message=? WHERE guild=? AND channel=?",(primary,g,ch))
     elif key==PB_FOOTER_KEY:
      await self.conn.execute("UPDATE panel_footer SET message=? WHERE guild=? AND channel=?",(primary,g,ch))
     else:
      await self.conn.execute("UPDATE boss_board_messages SET message=? WHERE guild=? AND activity=? AND channel=?",
                              (primary,g,key,ch))
     await self.conn.execute("DELETE FROM raid_board_pages WHERE guild=? AND activity=?",(g,key))
     if extra:
      await self.conn.executemany("INSERT INTO raid_board_pages VALUES(?,?,?,?,?)",
                                 [(g,key,i,ch,sid) for i,sid in enumerate(extra,1)])
    await self.conn.executemany("INSERT OR IGNORE INTO pb_superseded_public_posts VALUES(?,?,?)",
                               [(g,ch,sid) for sid in superseded])
    await self.conn.commit()
   except BaseException:
    await self.conn.rollback()
    raise
 async def superseded_public_posts(self,g,ch):
  return await self.all("SELECT message FROM pb_superseded_public_posts WHERE guild=? AND channel=?",(g,ch))
 async def forget_superseded_public_post(self,g,ch,sid):
  async with self.lock:
   await self.conn.execute("DELETE FROM pb_superseded_public_posts WHERE guild=? AND channel=? AND message=?",
                           (g,ch,sid))
   await self.conn.commit()
 async def snapshot_panel(self,g):return await self.one("SELECT * FROM panel_snapshot WHERE guild=?",(g,))
 async def set_snapshot_panel(self,g,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO panel_snapshot VALUES(?,?,?) ON CONFLICT(guild) DO UPDATE
   SET channel=excluded.channel,message=excluded.message""",(g,ch,msg))
   await self.conn.commit()
 async def footer(self,g):return await self.one("SELECT * FROM panel_footer WHERE guild=?",(g,))
 async def set_footer(self,g,ch,msg):
  async with self.lock:
   await self.conn.execute("""INSERT INTO panel_footer VALUES(?,?,?) ON CONFLICT(guild) DO UPDATE
   SET channel=excluded.channel,message=excluded.message""",(g,ch,msg))
   await self.conn.commit()
 async def ranking(self,g,cat,a,v):
  rows=await self.all("""SELECT * FROM submissions WHERE guild=? AND category=? AND activity=? AND variant=?
  AND status='approved' ORDER BY ms,id""",(g,cat,a,v))
  if cat=="Bosses" and solo_boss_variant(a,v):
   return unique_solo_results(rows,5)
  return unique_team_results(rows,5)
 async def best_approved(self,g,cat,activity,variant):
  return await self.one(
   """SELECT * FROM submissions
   WHERE guild=? AND category=? AND activity=? AND variant=?
   AND status='approved' ORDER BY ms,id LIMIT 1""",
   (g,cat,activity,variant)
  )
 async def recent_approved(self,g,limit=5):
  return await self.all("""SELECT * FROM submissions
  WHERE guild=? AND status='approved'
  ORDER BY updated DESC,id DESC LIMIT ?""",(g,limit))
 async def approved_for_points(self,g):
  return await self.all("""SELECT * FROM submissions
  WHERE guild=? AND status='approved'
  ORDER BY category,activity,variant,ms,id""",(g,))
 async def podium_holders(self,g,*,raids_only=False):
  table="pb_raid_podium_holders" if raids_only else "pb_podium_holders"
  rows=await self.all(f"SELECT rank,member_id FROM {table} WHERE guild=?",(g,))
  return {row["rank"]:row["member_id"] for row in rows}
 async def rank_and_save_pb_points(self,g,*,raids_only=False):
  """Rank and save within the caller's locked SQLite transaction."""
  table="pb_raid_podium_holders" if raids_only else "pb_podium_holders"
  previous=await self.podium_holders(g,raids_only=raids_only)
  rows=await self.approved_for_points(g)
  if raids_only:
   rows=[r for r in rows if r["category"]=="Raids" and r["activity"] in RAIDS]
  holders=previous or seed_pb_podium(rows)
  ranked=rank_pb_points(pb_point_totals(rows),holders=holders)
  current=podium_holders_from_ranks(ranked)
  if current!=previous:
   await self.conn.execute(f"DELETE FROM {table} WHERE guild=?",(g,))
   await self.conn.executemany(f"INSERT INTO {table} VALUES(?,?,?)",
                               [(g,rank,member) for rank,member in current.items()])
  return ranked
 async def raid_top3(self,g,activity):
  rows=await self.all("""SELECT * FROM submissions
  WHERE guild=? AND category='Raids' AND activity=? AND status='approved'
  ORDER BY ms,id""",(g,activity))
  return snapshot_top_results(rows)
 async def clear_guild(self,g):
  async with self.lock:
   await self.conn.execute("DELETE FROM submissions WHERE guild=?",(g,))
   await self.conn.execute("DELETE FROM pb_podium_holders WHERE guild=?",(g,))
   await self.conn.execute("DELETE FROM pb_raid_podium_holders WHERE guild=?",(g,))
   remaining=await self.one("SELECT COUNT(*) AS n FROM submissions")
   if remaining and remaining["n"]==0:
    await self.conn.execute("DELETE FROM sqlite_sequence WHERE name='submissions'")
   await self.conn.commit()
store=Store()

async def ensure_migration_table():
 """Keep older database migrations restart-safe with one shared schema check."""
 async with store.lock:
  await store.conn.execute(
   "CREATE TABLE IF NOT EXISTS one_time_pb_migrations "
   "(name TEXT PRIMARY KEY, applied TEXT NOT NULL)"
  )
  await store.conn.commit()

intents=discord.Intents.default()
intents.members=True  # Enabled in Discord Developer Portal for complete permission audits.
class PB(commands.Bot):
 async def setup_hook(self):
  global TOP10_ACCENT
  await store.open()
  try:
   revision,TOP10_ACCENT=await asyncio.to_thread(
    load_branding,DBPATH,Path(__file__).with_name("apex_branding.json"))
   logging.info("Apex Top 10 branding revision=%s accent=#%06X",revision,TOP10_ACCENT)
  except Exception:
   logging.exception("Apex branding storage unavailable; using compiled default")
  await onyx_sandbox.init()
  self.add_view(OnyxPanel(onyx_sandbox))
  for row in await store.all("SELECT id FROM bingo_test_onyx_claims WHERE status='pending'"):
   self.add_view(OnyxClaimReviewView(row["id"]))
  # Install diary before syncing application commands.
  from diary import install as install_diary
  await install_diary(self,store,fmt,show_record_proof,diary_proof_link,refresh_diary_proofs)
  self.add_dynamic_items(BoardProofSelect,BoardProofButton)
  self.add_view(Home())
  self.add_view(BossDirectory())
  for r in await store.all("SELECT * FROM submissions WHERE status IN ('pending','awaiting_proof') AND review_message IS NOT NULL"):
   self.add_view(await Review.make(r),message_id=r["review_message"])
  if GUILD_ID:
   guild=discord.Object(id=GUILD_ID)
   self.tree.copy_global_to(guild=guild)
   await self.tree.sync(guild=guild)
  else:await self.tree.sync()

 async def close(self):
  drop_task=getattr(onyx_sandbox,"drop_task",None)
  if drop_task:
   drop_task.cancel()
   await asyncio.gather(drop_task,return_exceptions=True)
  milestone_task=getattr(self,"_bingo_milestone_task",None)
  if milestone_task:
   milestone_task.cancel()
   await asyncio.gather(milestone_task,return_exceptions=True)
  registration_task=getattr(self,"_bingo_registration_task",None)
  if registration_task:
   registration_task.cancel()
   await asyncio.gather(registration_task,return_exceptions=True)
  task=getattr(self,"_proof_links_task",None)
  if task:
   task.cancel()
   await asyncio.gather(task,return_exceptions=True)
  await super().close()
bot=PB(command_prefix=commands.when_mentioned,intents=intents,tree_cls=LoggedCommandTree)
bind_novus_ui(bot)


class PBLayoutView(ui.LayoutView):
 async def on_error(self,interaction,error,item):
  await handle_interaction_error(interaction,error,f"{type(self).__name__}.{type(item).__name__}")

def pb_points_order(entry):
 return (-entry["points"],-entry["firsts"],-entry["seconds"],-entry["thirds"])


def rank_pb_points(entries,limit=10,*,holders=None):
 """Award unique podium ranks, retaining competition ranks below them."""
 holders=holders or {}
 prior_order={member:rank for rank,member in holders.items()}
 ordered=sorted(entries,key=lambda entry:(*pb_points_order(entry),entry["member_id"]))
 ranked=[]
 position=1
 for _,members in groupby(ordered,key=pb_points_order):
  if position>limit:
   break
  group=list(members)
  end=position+len(group)
  slots=range(position,min(end,4))
  remaining={entry["member_id"]:entry for entry in group}
  # Reserve each still-tied incumbent's exact place before filling vacancies.
  reserved={slot:remaining.pop(holders[slot]) for slot in slots if holders.get(slot) in remaining}
  candidates=iter(sorted(remaining.values(),key=lambda entry:(
   prior_order.get(entry["member_id"],4),entry["member_id"]
  )))
  for slot in slots:
   entry=reserved.get(slot)
   if entry is None:
    entry=next(candidates)
    remaining.pop(entry["member_id"])
   if slot<=limit:
    ranked.append({**entry,"rank":slot})
  lower=max(position,4)
  if lower<=limit:
   ranked.extend({**entry,"rank":lower} for entry in remaining.values())
  position=end
 return ranked


def podium_holders_from_ranks(ranked):
 return {entry["rank"]:entry["member_id"] for entry in ranked if entry["rank"]<=3}


def seed_pb_podium(rows):
 """Reconstruct the initial holders from recorded approval order."""
 holders={}
 approved=[]
 for row in sorted(rows,key=lambda row:(row["updated"] or row["created"] or "",row["id"])):
  approved.append(row)
  holders=podium_holders_from_ranks(rank_pb_points(pb_point_totals(approved),holders=holders))
 return holders


def pb_point_totals(rows):
 grouped={}
 scores={}

 for r in rows:
  key=(
   r["category"],
   r["activity"],
   r["variant"]
  )
  grouped.setdefault(key,[]).append(r)

 for key,results in grouped.items():
  category,activity,variant=key
  results=sorted(results,key=lambda r:(r["ms"],r["id"]))
  if category=="Bosses" and solo_boss_variant(activity,variant):
   results=unique_solo_results(results,5)
  else:
   results=unique_team_results(results,5)

  for placement,r in competition_ranked(results):
   if placement>3:
    break
   rank=placement-1
   raw_ids=r["member_ids"] or ""
   member_ids={
    int(value.strip())
    for value in raw_ids.split(",")
    if value.strip().isdigit()
   }

   for member_id in member_ids:
    entry=scores.setdefault(
     member_id,
     {
      "member_id":member_id,
      "points":0,
      "firsts":0,
      "seconds":0,
      "thirds":0,
     }
    )
    entry["points"]+=PB_PLACEMENT_POINTS[rank]
    if rank==0:
     entry["firsts"]+=1
    elif rank==1:
     entry["seconds"]+=1
    else:
     entry["thirds"]+=1

 return scores.values()


def raid_pb_points(rows):
 """Rank raid podium placements with the same 5/3/1 rules as the overall board."""
 raid_rows=(r for r in rows if r["category"]=="Raids" and r["activity"] in RAIDS)
 return rank_pb_points(pb_point_totals(raid_rows))


async def calculate_raid_pb_points(g):
 async with store.lock:
  try:
   ranked=await store.rank_and_save_pb_points(g,raids_only=True)
   await store.conn.commit()
   return ranked
  except BaseException:
   await store.conn.rollback()
   raise


async def calculate_pb_points(g):
 async with store.lock:
  try:
   ranked=await store.rank_and_save_pb_points(g)
   await store.conn.commit()
   return ranked
  except BaseException:
   await store.conn.rollback()
   raise


def member_ids_for_record(record):
 return {
  int(value.strip()) for value in (record["member_ids"] or "").split(",")
  if value.strip().isdigit()
 }

def build_member_profile(rows,member_id):
 """Compute member standings from exactly the public Top 5 ranking rules."""
 groups={}
 history=[]
 for r in rows:
  groups.setdefault((r["category"],r["activity"],r["variant"]),[]).append(r)
  if member_id in member_ids_for_record(r):
   history.append(r)
 placements=[]
 for (category,activity,variant),results in groups.items():
  results=sorted(results,key=lambda r:(r["ms"],r["id"]))
  if category=="Bosses" and solo_boss_variant(activity,variant):
   ranked=unique_solo_results(results,5)
  else:
   ranked=unique_team_results(results,5)
  for pos,r in competition_ranked(ranked):
   if member_id in member_ids_for_record(r):
    placements.append((pos,r))
 placements.sort(key=lambda p:(p[0],p[1]["category"],p[1]["activity"],p[1]["variant"]))
 history.sort(key=lambda r:(r["updated"] or "",r["id"]),reverse=True)
 return {
  "points":sum({1:5,2:3,3:1}.get(pos,0) for pos,_ in placements),
  "firsts":sum(pos==1 for pos,_ in placements),
  "seconds":sum(pos==2 for pos,_ in placements),
  "thirds":sum(pos==3 for pos,_ in placements),
  "approved_count":len(history),
  "placements":placements,
  "history":history
 }


class PersonalPBProfile(PBLayoutView):
 """Private Discord-only view of the member's standings and approved history."""
 def __init__(self,member_id,summary,*,guild_id=None):
  super().__init__(timeout=900)
  panel=ui.Container(accent_colour=GOLD)
  panel.add_item(ui.TextDisplay(f"## ✦ NOVUS · MY PBs\n<@{member_id}>"))
  panel.add_item(ui.Separator())
  if not summary["approved_count"]:
   panel.add_item(ui.TextDisplay(
    "-# No approved PBs yet. Use the Submit Raid PB or Submit Boss PB button on the leaderboard."
   ))
  else:
   panel.add_item(ui.TextDisplay(
    f"**{summary['points']} pts** · {podium_icon(1,guild_id)} {summary['firsts']} first · "
    f"{podium_icon(2,guild_id)} {summary['seconds']} second · "
     f"{podium_icon(3,guild_id)} {summary['thirds']} third\n"
    f"-# {summary['approved_count']} approved PB submissions"
   ))
   panel.add_item(ui.Separator())
   if summary["placements"]:
    lines=[]
    for rank,r in summary["placements"][:10]:
     icon=card_rank_icon(rank,r["guild"])
     lines.append(
      f"{icon} **{clean(r['activity'])}**{pb_variant_suffix(r['activity'],r['variant'])} · **{fmt(r['ms'])}**"
     )
    panel.add_item(ui.TextDisplay(
     "### CURRENT TOP 5 PLACEMENTS\n"+"\n".join(lines) +
     ("\n-# Showing the first 10 placements." if len(summary["placements"])>10 else "")
    ))
   else:
    panel.add_item(ui.TextDisplay(
     "-# No current Top 5 placements yet."
    ))
  self.add_item(panel)


class MyPBsModal(LoggedModal,title="✦ NOVUS | My PBs"):
 """Read-only personal standings, using exactly the public ranking rules."""
 def __init__(self,summary,guild_id,member_id):
  super().__init__(timeout=300)
  self.member_id=member_id;self.guild_id=guild_id
  if not summary["approved_count"]:
   content="No approved PBs yet. Use Submit Raid PB or Submit Boss PB on the leaderboard."
  else:
   content=(f"**{summary['points']} pts**\n"
    f"{podium_icon(1,guild_id)} {summary['firsts']} first · "
    f"{podium_icon(2,guild_id)} {summary['seconds']} second · "
    f"{podium_icon(3,guild_id)} {summary['thirds']} third\n"
    f"-# {summary['approved_count']} approved PB submissions")
  self.add_item(ui.TextDisplay(content=content))
  if summary["approved_count"]:
   # Keep the list in one display to avoid Discord's component spacing.
   # Bold numeric ranks prevent Markdown from renumbering tied placements.
   lines=[]
   for rank,r in summary["placements"]:
    icon=card_rank_icon(rank,r["guild"]) if rank<=3 else f"**{rank}.**"
    lines.append(f"{icon} **{clean(r['activity'])}**{pb_variant_suffix(r['activity'],r['variant'])} · **{fmt(r['ms'])}**")
   # Discord limits combined text-display content to 4000 characters.
   # Reserve space for the summary, footer and an overflow notice.
   budget=3800-len(content.encode("utf-16-le"))//2
   listing="**CURRENT TOP 5 PLACEMENTS**"
   shown=0
   for line in lines:
    candidate=listing+"\n"+line
    if len(candidate.encode("utf-16-le"))//2>budget:break
    listing=candidate;shown+=1
   if not lines:listing="No current Top 5 placements yet."
   self.add_item(ui.TextDisplay(content=listing))
   footer=f"Showing {shown} of {len(lines)} placements. " if shown<len(lines) else ""
  else:footer=""
  self.add_item(ui.TextDisplay(content="-# "+footer+"Submit simply closes this window. No PBs or scores are changed."))
 async def on_submit(self,i):
  if i.user.id!=self.member_id or i.guild_id!=self.guild_id:
   return await notice(i,False,"This personal profile belongs to another member.",ephemeral=True)
  await i.response.defer(ephemeral=True)

async def show_my_pbs(i):
 if not i.guild_id:
  return await notice(i,False,"Use this inside the Novus server.",ephemeral=True)
 try:
  # A modal must be the initial interaction response; don't defer before opening.
  rows=await asyncio.wait_for(store.approved_for_points(i.guild_id),timeout=1.8)
  summary=build_member_profile(rows,i.user.id)
 except asyncio.TimeoutError:
  return await notice(i,False,"PB standings are updating. Please try My PBs again.",ephemeral=True)
 await i.response.send_modal(MyPBsModal(summary,i.guild_id,i.user.id))

def pb_scroll_to_top_text(url):
 return f"## [↑ BACK TO TOP • SUBMIT A PB]({url})"


def comparable_components(value):
 # Discord assigns numeric component IDs and enriches media metadata.
 # Keep custom IDs, media URLs (including signed query strings), labels,
 # disabled state and all other behavior. Unknown differences trigger edits.
 if isinstance(value,list):
  return [comparable_components(x) for x in value]
 if isinstance(value,dict):
  return {k:comparable_components(v) for k,v in value.items()
          if k not in ("id","proxy_url","width","height","content_type","placeholder","placeholder_version")
          and v is not None}
 return value

async def edit_if_changed(message, **kwargs):
 # Never skip file uploads, attachment changes, or unknown edit parameters.
 try:
  if set(kwargs)<= {"view","content","allowed_mentions","attachments"}:
   same_content="content" not in kwargs or message.content==kwargs["content"]
   same_files="attachments" not in kwargs or (kwargs["attachments"]==[] and not message.attachments)
   view=kwargs.get("view")
   same_view="view" not in kwargs or (view is not None and
     comparable_components([c.to_dict() for c in message.components])==comparable_components(view.to_components()))
   if same_content and same_files and same_view:
    return message
 except (AttributeError,TypeError,ValueError):
  pass
 return await message.edit(**kwargs)

async def paced_startup_edit(message, **kwargs):
 # Leave headroom for other bots and skip identical persisted content.
 result=await edit_if_changed(message,**kwargs)
 if result is not message:
  await asyncio.sleep(2.0)
 return result

async def resolve_royal_titans_35_partner(guild):
 """Verify the historical teammate's Discord mention when possible."""
 global royal_titans_35_partner_id
 if guild.id!=NOVUS_GUILD_ID:
  return
 record=await store.one("SELECT * FROM submissions WHERE guild=? AND id=35",(guild.id,))
 if not record or not is_royal_titans_35(record):
  return
 ids=stored_member_ids(record)
 if len(ids)!=1 or ids[0]==str(record["submitter"]):
  return
 try:
  member=guild.get_member(record["submitter"]) or await guild.fetch_member(record["submitter"])
 except discord.HTTPException:
  return  # The verified teammate's plain display name is still available.
 if any(
  value and " ".join(value.casefold().split())==ROYAL_TITANS_35_PARTNER.casefold()
  for value in (member.name,member.global_name,member.display_name)
 ):
  royal_titans_35_partner_id=member.id

async def post_bingo_council_preview():
 """One-time council-only concept card; no live event state or public changes."""
 from novus_config import COUNCIL_CHAT_ID, STAFF_IDS
 op="novus_bingo_2027_council_concept_v1"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):
  return
 channel=bot.get_channel(COUNCIL_CHAT_ID) or await bot.fetch_channel(COUNCIL_CHAT_ID)
 guild=getattr(channel,"guild",None)
 if not isinstance(channel,discord.TextChannel) or not guild or guild.id!=NOVUS_GUILD_ID:
  logging.warning("Bingo concept withheld: council channel identity unavailable")
  return
 # Fail closed if ordinary members, trial members, guests, or other nonstaff
 # roles are permitted to view the target. Never modify channel permissions.
 if channel.permissions_for(guild.default_role).view_channel:
  logging.warning("Bingo concept withheld: council channel is visible to everyone")
  return
 for role in guild.roles:
  if role.id in STAFF_IDS or role.is_bot_managed():
   continue
  if channel.permissions_for(role).view_channel:
   logging.warning("Bingo concept withheld: nonstaff role can view council channel role=%s",role.id)
   return
 for target,overwrite in channel.overwrites.items():
  if overwrite.view_channel is not True or isinstance(target,discord.Role):
   continue
  if not isinstance(target,discord.Member) or (not target.bot and target.id!=guild.owner_id and not any(r.id in STAFF_IDS for r in target.roles)):
   logging.warning("Bingo concept withheld: unverified member-level visibility")
   return
 if not guild.me or not channel.permissions_for(guild.me).send_messages or not channel.permissions_for(guild.me).read_message_history:
  logging.warning("Bingo concept withheld: bot lacks council channel permissions")
  return
 title="✦ NOVUS BINGO 2027 | Council concept"
 async for previous in channel.history(limit=150):
  if previous.author.id==bot.user.id and previous.embeds and previous.embeds[0].title==title:
   async with store.lock:
    await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
    await store.conn.commit()
   return
 def card(title,description,color=GOLD):
  e=discord.Embed(title=title,description=description,color=color)
  e.remove_footer()
  return e
 overview=card(title,
  "**Proposal only.** Google Forms stays as registration; Discord handles the event if Council approves. "
  "No sign-ups, scores, roles, channels or scheduled reveals are active.\n\n"
  "**Registration snapshot:** 20 responses in supplied PDF • not live\n"
  "**Board:** 6 × 6 • 36 main tiles • 10 days\n"
  "**Staff controls:** import → match RSNs → suggest balanced teams → approve rosters. "
  "Use playtime, time zone, gear and PvM capability; staff can override.\n"
  "**Scoring:** 1,285 board + 120 bounties + 50 megarare + 495 pets + 30 milestone + 20 bingo = **2,000 max**.")
 board=card("01 | Team dashboard · Example only",
  "**Team A** • 6/36 main tiles • **262 / 2,000 points**\n"
  "🟩 Completed  🟨 Pending proof  ⬛ Open\n\n"
  "🟩01 🟩02 🟩03 🟩04 🟩05 🟩06\n"
  "⬛07 🟨08 ⬛09 ⬛10 ⬛11 ⬛12\n"
  "⬛13 ⬛14 ⬛15 ⬛16 ⬛17 ⬛18\n"
  "⬛19 ⬛20 ⬛21 ⬛22 ⬛23 ⬛24\n"
  "⬛25 ⬛26 ⬛27 ⬛28 ⬛29 ⬛30\n"
  "⬛31 ⬛32 ⬛33 ⬛34 ⬛35 ⬛36\n\n"
  "**Main board:** 215 pts • **First line:** +20\n"
  "**Daily bounty:** +12 • **Pet bonus:** +15\n"
  "Proposed live board: original Novus artwork with tile state overlays, updated in the same Discord message.",BLUE)
 review=card("02 | Staff proof review · Example only",
  "**Tile 08 • The King’s Ransom** (30 pts)\n"
  "**Team A** • Demo submission • 4/5 perfect kills verified\n"
  "Evidence: screenshot or qualifying drop notification (placeholder)\n"
  "Staff checks event timestamp, account, source and duplicate evidence. "
  "Approve progress, reject with reason, or request proof. Award points only once tile requirements are met.\n\n"
  "**Automation:** WOM for KC deltas; Dink for loot/CA evidence where available; manual proof for timing, team size and special mechanics. "
  "No automated final credit from unverified notifications.",BLUE)
 standings=card("03 | Standings & daily bounty · Example only",
  "🥇 **Team A** — 262 pts • 6/36\n"
  "🥈 **Team B** — 175 pts • 5/36\n"
  "🥉 **Team C** — 120 pts • 3/36\n\n"
  "**Secret bounty:** 🔒 Locked until scheduled reveal\n"
  "Reveal only the current objective; preserve event-window evidence, first-to-finish rules and staff verification.\n\n"
  "**Before activation:** final rules, exact dates/time zone, pet exclusions, stacking/tie rules, "
  "and the linked response Sheet. The board is provisional; sample teams and scores are fictional.")
 preview=discord.ui.View(timeout=None)
 for label,style in (("Import registrations",discord.ButtonStyle.secondary),("View team board",discord.ButtonStyle.primary),
                     ("Submit proof",discord.ButtonStyle.success),("Approve / reject",discord.ButtonStyle.secondary)):
  preview.add_item(discord.ui.Button(label=label,style=style,disabled=True,custom_id="bingo:concept:"+label.split()[0].lower()))
 sent=await channel.send(embeds=[overview,board,review,standings],view=preview,allowed_mentions=discord.AllowedMentions.none())
 confirmed=await channel.fetch_message(sent.id)
 if confirmed.author.id!=bot.user.id or len(confirmed.embeds)!=4 or confirmed.embeds[0].title!=title:
  logging.warning("Bingo council concept delivery could not be verified message=%s",sent.id)
  return
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
  await store.conn.commit()
 logging.info("Bingo council-only concept verified channel=%s message=%s",channel.id,sent.id)


def render_bingo_preview(art, version, completed, pending):
 """Deterministic image renderer; immutable artwork and independent tile states."""
 from PIL import Image, ImageDraw, ImageFont
 base=Image.open(BytesIO(art)).convert("RGBA")
 if base.size not in ((1536,864),(1536,865)):
  raise ValueError("Unexpected bingo board dimensions")
 # Pixel-aligned bounds from the two supplied 6×6 boards.
 if version==3:
  xs=[(65,296),(303,534),(539,766),(772,1001),(1006,1237),(1242,1475)]
  ys=[(181,274),(278,367),(374,463),(469,554),(560,645),(650,744)]
 else:
  xs=[(68,297),(304,533),(539,768),(774,1001),(1007,1236),(1242,1474)]
  ys=[(182,279),(286,378),(383,474),(479,569),(576,663),(670,755)]
 overlay=Image.new("RGBA",base.size)
 draw=ImageDraw.Draw(overlay)
 for index in completed|pending:
  if not 1<=index<=36:
   raise ValueError("Invalid tile number")
  row,col=divmod(index-1,6)
  x0,x1=xs[col];y0,y1=ys[row]
  green=index in completed
  rgb=(88,240,168) if green else (255,208,89)
  draw.rounded_rectangle((x0+2,y0+2,x1-2,y1-2),radius=12,fill=(*rgb,20),outline=(*rgb,255),width=4)
  # Place the status seal on the lower left frame, outside the objective text.
  cx,cy=x0+14,y1-3
  draw.ellipse((cx-11,cy-11,cx+11,cy+11),fill=(8,22,28,255),outline=(*rgb,255),width=2)
  if green:
   draw.line([(cx-5,cy),(cx-1,cy+4),(cx+6,cy-5)],fill=(*rgb,255),width=3,joint="curve")
  else:
   draw.line([(cx,cy-6),(cx,cy),(cx+4,cy+3)],fill=(*rgb,255),width=2)
 result=Image.alpha_composite(base,overlay).convert("RGB")
 output=BytesIO()
 result.save(output,format="PNG",optimize=True)
 output.seek(0)
 return output


def render_bingo_concept_fallback():
 """Standalone draft board for Council when original art is not accessible."""
 from PIL import Image,ImageDraw,ImageFont
 W,H=1800,1190
 im=Image.new("RGB",(W,H),(8,16,29))
 d=ImageDraw.Draw(im)
 for y in range(H):
  t=1-abs(y-H/2)/(H/2)
  d.line((0,y,W,y),fill=(8+int(t*5),16+int(t*8),29+int(t*15)))
 def font(sz,bold=False):
  for name in (("DejaVuSans-Bold.ttf","LiberationSans-Bold.ttf") if bold else ("DejaVuSans.ttf","LiberationSans-Regular.ttf")):
   try:return ImageFont.truetype(name,sz)
   except OSError:pass
  return ImageFont.load_default(size=sz)
 gold=(239,194,116); white=(237,243,251); muted=(154,173,198)
 d.rounded_rectangle((23,23,W-23,H-23),radius=28,outline=(106,80,46),width=2)
 d.text((W//2,48),"N O V U S  •  B I N G O  2 0 2 7",font=font(38,True),fill=gold,anchor="mt")
 d.text((W//2,103),"TEAM A  /  DEMONSTRATION BOARD",font=font(22,True),fill=white,anchor="mt")
 d.text((W//2,140),"6 / 36 tiles    •    262 / 2,000 points    •    10-day event",font=font(24),fill=muted,anchor="mt")
 tiles=[
 ("Crystal Clear","Crystal tool seed from Zalcano",20,"b"),
 ("Novus Raid Marathon","300 individual raid KC; 25 per raid",45,"p"),
 ("Spoils of the Colosseum","Two Colosseum uniques: Echo, Sunfire armor or Tonalztics",35,"a"),
 ("The Glory of Sol","3 sub-27:00 OR 6 sub-30:00",50,"p"),
 ("The Voidwaker Hunt","Collect blade + hilt + gem",35,"a"),
 ("Three Kings, Three Rings","Qualifying ring from each of Rex, Prime and Supreme",30,"g"),
 ("Both Sides of the Archive","Full TFA, left route AND right route",30,"g"),
 ("The King's Ransom","5 Perfect Maggot Kings OR one major unique",30,"g"),
 ("God Wars Collection II","Zilyana OR K'ril: all uniques minus hilt OR hilt",30,"g"),
 ("Oathbound","One Oathplate piece; Yama drop or event-earned lockbox",30,"g"),
 ("Hook, Line & Sinker","Broken dragon hook from Sailing",20,"b"),
 ("Echoes of the Empire","Awakener's orb from all 4 DT2 bosses",35,"a"),
 ("Race Against Zuk","3 members: Inferno sub-90:00",50,"p"),
 ("God Wars Collection I","Graardor OR Kree: full armor set or hilt",30,"g"),
 ("The Pharaoh's Challenge","6 members: 450+ ToA",50,"p"),
 ("Muspah's Revenge","Three Venator shard drops from Phantom Muspah",45,"p"),
 ("Roclave's Hell","40 BA High Gambles, any teammates",35,"a"),
 ("Fractured Perfection","3 deathless TFA clears; 4+ teammates",40,"a"),
 ("Nightmare Fuel","3 players × 20 Phosani KC",30,"g"),
 ("Tormented Greenlog","Tormented synapse AND Burning claw",35,"a"),
 ("The Pact Makers","3 distinct solo Yama sigil contracts",50,"p"),
 ("Rapid Succession","5 players: DKs within 9 seconds",30,"g"),
 ("Olm's Treasure","4 distinct CoX purples; max 2 prayer scrolls",30,"g"),
 ("Almost a Full Moon","Two Moons armor drops AND one weapon drop",45,"p"),
 ("Why Fletch?","5 players × 10 Wintertodt KC",20,"b"),
 ("Awakened Reckoning","2 DIFFERENT awakened DT2 bosses",40,"a"),
 ("Purple Rain","1 qualifying unique from EACH raid",40,"a"),
 ("Doom's Treasure","Doom: cloth, Eye of Ayak OR Avernic treads",25,"b"),
 ("Ancient Treasury","2 Nex equipment unique drops",35,"a"),
 ("Fire and Ice","One fire crown (Branda) AND one ice crown (Eldric)",30,"g"),
 ("Jad's Speed Academy","3 sub-26:30 OR 6 sub-30:00",45,"p"),
 ("Climbing the Boss Ladder","5 players each 5 KC × 7 bosses",45,"p"),
 ("Serpentine Collection","Two different Zulrah gear uniques (no pet)",30,"g"),
 ("Into the Abyss","6 delve 8+, incl. 2 delve 12+",50,"p"),
 ("Ancient Treasures","Two DT2 vestige or Soulreaper axe-piece drops",35,"a"),
 ("Sweet Dreams","One Nightmare / Phosani equipment or orb unique",30,"g")]
 palette={"b":((15,36,60),(63,132,199)),"p":((39,24,57),(152,81,190)),"a":((43,33,24),(170,121,56)),"g":((14,43,39),(55,140,113))}
 def lines_for(text,f,max_width):
  out=[]; line=""
  for word in text.split():
   trial=(line+" "+word).strip()
   if line and d.textlength(trial,font=f)>max_width:
    out.append(line);line=word
   else:line=trial
  return out+[line]
 for i,(title,desc,pts,kind) in enumerate(tiles):
  row,col=divmod(i,6);x=46+col*286;y=190+row*151
  fill,border=palette[kind]
  done=i<6; pending=i==7
  if done:border=(89,229,159)
  elif pending:border=(255,205,94)
  d.rounded_rectangle((x,y,x+276,y+141),radius=14,fill=fill,outline=border,width=4 if done or pending else 2)
  d.text((x+12,y+12),f"{i+1:02}",font=font(18,True),fill=border)
  title_font=font(19,True); yy=y+10
  for line in lines_for(title,title_font,222):
   d.text((x+45,yy),line,font=title_font,fill=white);yy+=22
  desc_font=font(17)
  for line in lines_for(desc,desc_font,250):
   d.text((x+12,yy+5),line,font=desc_font,fill=muted);yy+=20
  d.rounded_rectangle((x+208,y+111,x+264,y+132),radius=8,fill=gold)
  d.text((x+236,y+121),str(pts)+" pts",font=font(13,True),fill=(24,22,20),anchor="mm")
  if done or pending:
   label="COMPLETE" if done else "PENDING"
   d.text((x+12,y+115),label,font=font(13,True),fill=border)
 d.text((W//2,1124),"GREEN = COMPLETED     •     GOLD STATUS = PENDING     •     ORIGINAL DIFFICULTY COLORS = OPEN",font=font(19,True),fill=muted,anchor="mt")
 d.text((W//2,1155),"COUNCIL CONCEPT ONLY  /  Illustrative progress  /  Final artwork pending",font=font(16),fill=gold,anchor="mt")
 out=BytesIO();im.save(out,format="PNG",optimize=True);out.seek(0);return out


async def update_bingo_council_board_preview():
 """Repost the complete concise concept, verify it, then delete only the original bot post."""
 from novus_config import COUNCIL_CHAT_ID, STAFF_IDS
 op="novus_bingo_council_repost_v2"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):
  return
 channel=bot.get_channel(COUNCIL_CHAT_ID) or await bot.fetch_channel(COUNCIL_CHAT_ID)
 guild=getattr(channel,"guild",None)
 if not isinstance(channel,discord.TextChannel) or not guild or guild.id!=NOVUS_GUILD_ID:
  return
 if channel.permissions_for(guild.default_role).view_channel:
  return
 for role in guild.roles:
  if role.id not in STAFF_IDS and not role.is_bot_managed() and channel.permissions_for(role).view_channel:
   return
 for target,overwrite in channel.overwrites.items():
  if overwrite.view_channel is True and not isinstance(target,discord.Role):
   if not isinstance(target,discord.Member) or (not target.bot and target.id!=guild.owner_id and not any(r.id in STAFF_IDS for r in target.roles)):
    return
 if not guild.me:return
 perms=channel.permissions_for(guild.me)
 if not (perms.read_message_history and perms.attach_files and perms.send_messages and perms.embed_links):return
 old_id=1577052971726930064
 old=None
 try:old=await channel.fetch_message(old_id)
 except discord.NotFound:pass
 if old and (old.author.id!=bot.user.id or not old.embeds or old.embeds[0].title!="✦ NOVUS BINGO 2027 | Council concept"):
  return
 title="✦ NOVUS BINGO 2027 · Council preview"
 replacement=None
 async for candidate in channel.history(limit=150):
  if candidate.author.id==bot.user.id and candidate.embeds and candidate.embeds[0].title==title and any(a.filename=="novus_bingo_team_preview.png" for a in candidate.attachments):
   replacement=candidate;break
 if not replacement:
  known={"381af51fa9ed46ed82b3451212a040d2b9b5ab4cabcafb4435250ef9ecad4543":2,
         "8d5de91231f06811cde80c1d1142772ce87b25f8ec2089b01b10ce3c8db94a27":3}
  found={}
  async for candidate in channel.history(limit=400):
   if candidate.author.bot or (candidate.author.id!=guild.owner_id and not any(r.id in STAFF_IDS for r in getattr(candidate.author,"roles",[]))):continue
   for attachment in candidate.attachments:
    if not attachment.filename.lower().endswith((".jpg",".jpeg",".png")) or not 100000<=attachment.size<=3000000:continue
    if attachment.width!=1536 or attachment.height not in (864,865):continue
    art=await attachment.read()
    version=known.get(hashlib.sha256(art).hexdigest())
    if version:found[version]=art
   if 3 in found:break
  if found:
   version=max(found); image=render_bingo_preview(found[version],version,set(range(1,7)),{8})
   art_note="Original artwork · Sample progress"
  else:
   image=render_bingo_concept_fallback()
   art_note="Draft artwork · Original board attachment not available to Apex"
  def card(t,d,col=GOLD):
   return discord.Embed(title=t,description=d,color=col)
  overview=card(title,"*Private proposal · Not a live event*\n\n**20 registrations** · Google Form PDF snapshot\n**36 tiles** · 10 days · **2,000 max points**\n\nGoogle Forms stays for sign-ups. Apex handles team balancing, boards, proof and scoring if approved.")
  board=card("TEAM A  |  Board preview","**262 pts** · 6/36 tiles\n215 board + 20 bingo + 12 bounty + 15 pet\n\n"+art_note,BLUE)
  board.set_image(url="attachment://novus_bingo_team_preview.png")
  standings=card("LIVE STANDINGS  |  Example","🥇 **Team A** · 262 pts · 6/36\n🥈 **Team B** · 175 pts · 5/36\n🥉 **Team C** · 120 pts · 3/36\n\n🔒 Daily bounty locked until reveal.",GOLD)
  workflow=card("STAFF WORKFLOW","**Proof example:** Tile 08 · King's Ransom · 4/5 verified\nSubmit → Review → Award on completion\n\nWOM / Dink assist with evidence; staff verify special objectives.\n\n*Before launch: final rules, dates, bonus exclusions and linked response Sheet.*",BLUE)
  workflow.remove_footer()
  view=discord.ui.View(timeout=None)
  for label,style in (("Team board",discord.ButtonStyle.primary),("Submit proof",discord.ButtonStyle.success),("Staff review",discord.ButtonStyle.secondary)):
   view.add_item(discord.ui.Button(label=label,style=style,disabled=True,custom_id="bingo:concept:v2:"+label.split()[0].lower()))
  replacement=await channel.send(embeds=[overview,board,standings,workflow],file=discord.File(image,filename="novus_bingo_team_preview.png"),view=view,allowed_mentions=discord.AllowedMentions.none())
 confirmed=None
 for _ in range(4):
  current=await channel.fetch_message(replacement.id)
  if current.author.id==bot.user.id and len(current.embeds)==4 and current.embeds[0].title==title and any(a.filename=="novus_bingo_team_preview.png" for a in current.attachments) and current.embeds[1].image.url:
   confirmed=current;break
  await asyncio.sleep(2)
 if not confirmed:
  logging.warning("Bingo concept repost unverified; old post retained")
  return
 if old:
  await old.delete()
  try:
   await channel.fetch_message(old_id)
   logging.warning("Bingo old concept deletion not verified")
   return
  except discord.NotFound:pass
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
  await store.conn.commit()
 logging.info("Bingo council concept repost verified message=%s old_removed=%s",confirmed.id,old_id)


async def remove_superseded_bingo_council_concept():
 """Explicit staff request: remove only the original 3:05 PM Council preview."""
 from novus_config import COUNCIL_CHAT_ID
 op="novus_bingo_council_remove_old_explicit_v1"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):
  return
 channel=bot.get_channel(COUNCIL_CHAT_ID) or await bot.fetch_channel(COUNCIL_CHAT_ID)
 if not isinstance(channel,discord.TextChannel) or channel.guild.id!=NOVUS_GUILD_ID:
  logging.warning("Bingo old preview deletion skipped: wrong channel")
  return
 old_id=1577052971726930064
 try:
  old=await channel.fetch_message(old_id)
 except discord.NotFound:
  old=None
 if old:
  if old.author.id!=bot.user.id or not old.embeds or old.embeds[0].title!="✦ NOVUS BINGO 2027 | Council concept":
   logging.warning("Bingo old preview deletion skipped: identity mismatch")
   return
  await old.delete()
  for _ in range(4):
   try:await channel.fetch_message(old_id)
   except discord.NotFound:break
   await asyncio.sleep(2)
  else:
   logging.warning("Bingo old preview deletion not verified")
   return
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
  await store.conn.commit()
 logging.info("Bingo original Council concept absent verified channel=%s message=%s",channel.id,old_id)


async def post_bingo_registration_council_snapshot():
 """Explicit one-time Council report; aggregate numbers only, no participant details."""
 from novus_config import COUNCIL_CHAT_ID, STAFF_IDS
 op="novus_bingo_registration_council_snapshot_20261130_v1"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):
  return
 channel=bot.get_channel(COUNCIL_CHAT_ID) or await bot.fetch_channel(COUNCIL_CHAT_ID)
 guild=getattr(channel,"guild",None)
 if not isinstance(channel,discord.TextChannel) or not guild or guild.id!=NOVUS_GUILD_ID:
  return
 if channel.permissions_for(guild.default_role).view_channel:
  logging.warning("Bingo registration report withheld: public Council channel")
  return
 for role in guild.roles:
  if role.id not in STAFF_IDS and not role.is_bot_managed() and channel.permissions_for(role).view_channel:
   logging.warning("Bingo registration report withheld: nonstaff visibility")
   return
 for target,overwrite in channel.overwrites.items():
  if overwrite.view_channel is True and not isinstance(target,discord.Role):
   if not isinstance(target,discord.Member) or (not target.bot and target.id!=guild.owner_id and not any(r.id in STAFF_IDS for r in target.roles)):
    logging.warning("Bingo registration report withheld: unexpected member visibility")
    return
 if not guild.me:return
 perms=channel.permissions_for(guild.me)
 if not (perms.send_messages and perms.embed_links and perms.read_message_history):return
 title="✦ NOVUS BINGO 2027 | Registration snapshot"
 footer="Novus Apex - Bingo Snapshot"
 existing=None
 async for msg in channel.history(limit=150):
  if msg.author.id==bot.user.id and msg.embeds and msg.embeds[0].title==title and msg.embeds[0].footer.text==footer:
   existing=msg;break
 if existing:
  message=existing
 else:
  embed=discord.Embed(title=title,description="**21 registered** · 21 unique RSNs · 0 duplicates\nLatest response: Nov 30, 3:05 PM EST",color=GOLD)
  embed.add_field(name="Account type",value="Main **15** · Ironman **6**\nHardcore / Ultimate **0 / 0**",inline=True)
  embed.add_field(name="Weekly playtime",value="0–5h **1** · 5–10h **2**\n10–20h **7** · 20+h **11**",inline=True)
  embed.add_field(name="Gear level",value="Midgame **7**\nMidgame–Endgame **8**\nEndgame **6**",inline=False)
  embed.add_field(name="Time zone",value="CST **9** · EST **5** · PST **2**\nGMT **3** · GMT+2 **1** · IST **1**",inline=False)
  embed.add_field(name="Self-rated PvM ability (1–10)",value="1: **1** · 2: **1** · 3: **0** · 4: **0** · 5: **2**\n6: **8** · 7: **2** · 8: **6** · 9: **1** · 10: **0**\n**17/21** rate themselves 6 or above.",inline=False)
  embed.add_field(name="Content feedback",value="Preferred content: **18** answered · **3** blank\nAvoided content: **16** answered · **5** blank\nRaid/boss variety is a recurring preference; skilling, pre-stacking and very rare RNG gates recur as concerns. Free-text themes are qualitative.",inline=False)
  embed.set_footer(text=footer)
  message=await channel.send(embed=embed,allowed_mentions=discord.AllowedMentions.none())
 confirmed=await channel.fetch_message(message.id)
 if confirmed.author.id!=bot.user.id or not confirmed.embeds or confirmed.embeds[0].title!=title or confirmed.embeds[0].footer.text!=footer:
  logging.warning("Bingo Council registration snapshot readback unverified message=%s",message.id)
  return
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
  await store.conn.commit()
 logging.info("Bingo Council registration snapshot verified channel=%s message=%s",channel.id,message.id)


def render_bingo_registration_dashboard(entries, total_responses, stamp):
 """High-resolution report, generated from the private registration snapshot."""
 from PIL import Image, ImageDraw, ImageFont
 from collections import Counter
 W=1120
 def f(size,bold=False):
  return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",size)
 fg="#f2f4f8"; muted="#aeb7c7"; green="#69c6a2"; gold="#d9ad73"; track="#303641"
 def txt(x,y,t,size=26,color=fg,bold=False,anchor=None):
  d.text((x,y),str(t),font=f(size,bold),fill=color,anchor=anchor)
 def norm(v):return " ".join(str(v).strip().casefold().split())
 n=len(entries)
 def bucket(key,fn=norm):return Counter(fn(e.get(key,"")) for e in entries)
 accounts=bucket("account_type")
 hours=bucket("weekly_hours",lambda v:norm(v).replace(" ","").replace("–","-"))
 gear=bucket("gear",lambda v:"mid-endgame" if norm(v).startswith("midgame-endgame") else "midgame" if norm(v).startswith("midgame") else "endgame" if norm(v).startswith("endgame") else "other")
 def level(v):
  m=re.match(r"^\s*(10|[1-9])(?:\D|$)",str(v))
  return int(m.group(1)) if m else 0
 pvm=bucket("pvm_rating",level)
 def tz(v):
  v=norm(v).upper()
  return {"USA CENTRAL":"CST","CENTRAL":"CST","US CENTRAL":"CST"}.get(v,v or "UNSPECIFIED")
 zones=bucket("timezone",tz)
 high=sum(pvm[k] for k in range(6,11))
 # Dynamic vertical layout, including unexpected categories.
 extra_account=sum(v for k,v in accounts.items() if k not in ("main","ironman","hardcore ironman","ultimate ironman"))
 show_special=bool(accounts["hardcore ironman"] or accounts["ultimate ironman"] or extra_account)
 account_shift=(84+42*bool(extra_account)) if show_special else 0
 extra_hours=sum(v for k,v in hours.items() if k not in ("0-5hours","5-10hours","10-20hours","20+hours"))
 hours_shift=42*bool(extra_hours)
 extra_gear=sum(v for k,v in gear.items() if k not in ("midgame","mid-endgame","endgame"))
 gear_shift=42*bool(extra_gear)
 unknown_pvm=pvm[0]
 shift=account_shift+hours_shift+gear_shift
 pvm_shift=42*bool(unknown_pvm)
 items=sorted(zones.items(),key=lambda x:(-x[1],x[0]))
 if len(items)>12:items=items[:11]+[("OTHER",sum(v for _,v in items[11:]))]
 zone_rows=(len(items)+2)//3
 zone_end=1260+shift+pvm_shift+65*zone_rows
 H=zone_end+128
 im=Image.new("RGB",(W,H),"#12151c")
 d=ImageDraw.Draw(im)
 d.rounded_rectangle((24,24,W-24,H-24),radius=30,fill="#1c212b",outline="#394252",width=2)
 txt(62,54,"✦  NOVUS BINGO 2027",38,gold,True)
 txt(64,107,"REGISTRATION OVERVIEW",21,muted,True)
 txt(W-64,115,stamp,20,muted,False,"ra")
 for x,w,label,value,color in [(64,310,"PARTICIPANTS",n,green),(405,310,"PVM RATING 6+",f"{high/n:.0%}" if n else "0%",fg),(746,310,"DUPLICATE RESPONSES",total_responses-n,fg)]:
  d.rounded_rectangle((x,155,x+w,282),radius=18,fill="#262d38")
  txt(x+20,175,label,18,muted,True);txt(x+20,208,value,49,color,True)
 def section(y,title):
  txt(64,y,title,28,fg,True)
 def bars(y,items,color):
  for label,v in items:
   txt(64,y+1,label,26,fg)
   x0,x1=408,986
   d.rounded_rectangle((x0,y+10,x1,y+23),radius=6,fill=track)
   if v and n:
    d.rounded_rectangle((x0,y+10,x0+max(12,int((x1-x0)*v/n)),y+23),radius=6,fill=color)
   txt(1055,y+2,v,28,fg,True,"ra")
   y+=42
  return y
 def extras(counter,known):
  v=sum(counter.values())-sum(counter[k] for k in known)
  return [("Other / unspecified",v)] if v else []
 section(311,"Account type")
 a=[("Main",accounts["main"]),("Ironman",accounts["ironman"]),("Hardcore Ironman",accounts["hardcore ironman"]),("Ultimate Ironman",accounts["ultimate ironman"])]
 av=extras(accounts,["main","ironman","hardcore ironman","ultimate ironman"])
 # Keep zero-value special account types in the same line, unless actually present.
 if not a[2][1] and not a[3][1] and not av:
  a=a[:2];bars(357,a,green);txt(64,442,"Hardcore / Ultimate: 0 / 0",20,muted)
 else:bars(357,a+av,green)
 section(487+account_shift,"Weekly playtime")
 bars(533+account_shift,[("0–5 hours",hours["0-5hours"]),("5–10 hours",hours["5-10hours"]),("10–20 hours",hours["10-20hours"]),("20+ hours",hours["20+hours"])]+extras(hours,["0-5hours","5-10hours","10-20hours","20+hours"]),green)
 section(719+account_shift+hours_shift,"Gear level")
 bars(765+account_shift+hours_shift,[("Midgame",gear["midgame"]),("Mid–Endgame",gear["mid-endgame"]),("Endgame",gear["endgame"])]+extras(gear,["midgame","mid-endgame","endgame"]),gold)
 section(941+shift,"Self-reported PvM ability")
 base=1152+shift;maxv=max([1]+list(pvm.values()))
 for k in range(1,11):
  x=77+(k-1)*101;v=pvm[k];h=round(v/maxv*122)
  d.rounded_rectangle((x,base-max(h,3),x+65,base),radius=6,fill=green if k>=6 else "#929cab")
  txt(x+32,base-max(h,3)-9,v,22,fg,True,"ms")
  txt(x+32,base+12,k,22,muted,False,"mt")
 if unknown_pvm:txt(64,1190+shift,"Unspecified rating: "+str(unknown_pvm),20,muted)
 section(1215+shift+pvm_shift,"Time zones")
 for i,(label,value) in enumerate(items):
  row,col=divmod(i,3);x=64+col*342;y=1260+shift+pvm_shift+row*65
  d.rounded_rectangle((x,y,x+320,y+55),radius=12,fill="#262d38")
  txt(x+16,y+16,label[:23],21,muted,True);txt(x+300,y+14,value,25,fg,True,"ra")
 preferred=sum(bool(str(e.get("preferred_content","")).strip()) for e in entries)
 avoided=sum(bool(str(e.get("avoided_content","")).strip()) for e in entries)
 txt(64,zone_end+8,f"Content feedback: {preferred} preferences  /  {avoided} exclusions",22,muted)
 d.line((64,zone_end+49,1056,zone_end+49),fill="#394252",width=2)
 txt(64,zone_end+68,"Novus Apex - Bingo Snapshot",19,gold,True)
 out=BytesIO();im.save(out,format="PNG",optimize=True);out.seek(0);return out


async def edit_bingo_registration_council_dashboard():
 """One-time restyle of the exact Council snapshot, with no new Discord posts."""
 from novus_config import COUNCIL_CHAT_ID,STAFF_IDS
 op="bingo_registration_council_dashboard_20261130_v1"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):return
 channel=bot.get_channel(COUNCIL_CHAT_ID) or await bot.fetch_channel(COUNCIL_CHAT_ID)
 guild=getattr(channel,"guild",None)
 if not isinstance(channel,discord.TextChannel) or not guild or guild.id!=NOVUS_GUILD_ID:return
 if channel.permissions_for(guild.default_role).view_channel:return
 if any(r.id not in STAFF_IDS and not r.is_bot_managed() and channel.permissions_for(r).view_channel for r in guild.roles):return
 for target,overwrite in channel.overwrites.items():
  if overwrite.view_channel is True and not isinstance(target,discord.Role):
   if not isinstance(target,discord.Member) or (not target.bot and target.id!=guild.owner_id and not any(r.id in STAFF_IDS for r in target.roles)):return
 if not guild.me or not channel.permissions_for(guild.me).attach_files:return
 msg=await channel.fetch_message(1577086334189834283)
 if msg.author.id!=bot.user.id or not msg.embeds or msg.embeds[0].title!="✦ NOVUS BINGO 2027 | Registration snapshot":return
 # Wait for a successful snapshot rather than display stale or missing rows.
 for _ in range(12):
  try:
   meta=await store.one("SELECT * FROM bingo_registration_sync WHERE id=1")
   if meta and (datetime.now(timezone.utc)-datetime.fromisoformat(meta["last_success"])).total_seconds()<120:
    rows=await store.all("SELECT normalized_rsn,response_json,submitted_at,first_seen FROM bingo_registrations WHERE active=1")
    if len(rows)==meta["response_count"]:break
  except (aiosqlite.Error,ValueError):pass
  await asyncio.sleep(5)
 else:
  logging.warning("Bingo Council dashboard edit skipped: fresh snapshot unavailable");return
 from zoneinfo import ZoneInfo
 latest={}
 for row in rows:
  try:order=datetime.strptime(row["submitted_at"],"%m/%d/%Y %H:%M:%S")
  except ValueError:
   logging.warning("Bingo Council dashboard edit skipped: timestamp format unexpected");return
  key=row["normalized_rsn"]
  if key not in latest or order>=latest[key][0]:latest[key]=(order,json.loads(row["response_json"]))
 entries=[v[1] for v in latest.values()]
 n=len(entries)
 if n!=meta["unique_count"]:return
 stamp=datetime.fromisoformat(meta["last_success"]).astimezone(ZoneInfo("America/New_York")).strftime("%b %d • %I:%M %p ET")
 image=await asyncio.to_thread(render_bingo_registration_dashboard,entries,len(rows),stamp)
 preferred=sum(bool(str(e.get("preferred_content","")).strip()) for e in entries)
 avoided=sum(bool(str(e.get("avoided_content","")).strip()) for e in entries)
 embed=discord.Embed(title="✦ NOVUS BINGO 2027 | Registration snapshot",description=f"**{n} participants** · {len(rows)-n} duplicate responses\nContent feedback: {preferred} preferences · {avoided} exclusions",color=GOLD)
 embed.set_image(url="attachment://novus_bingo_registration_dashboard.png")
 embed.set_footer(text="Novus Apex - Bingo Snapshot")
 await msg.edit(embeds=[embed],attachments=[discord.File(image,filename="novus_bingo_registration_dashboard.png")],allowed_mentions=discord.AllowedMentions.none())
 for _ in range(4):
  confirmed=await channel.fetch_message(msg.id)
  if confirmed.author.id==bot.user.id and confirmed.embeds and confirmed.embeds[0].image.url and any(a.filename=="novus_bingo_registration_dashboard.png" for a in confirmed.attachments):
   async with store.lock:
    await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
    await store.conn.commit()
   logging.info("Bingo Council registration dashboard verified message=%s participants=%d",msg.id,n)
   return
  await asyncio.sleep(2)
 logging.warning("Bingo Council registration dashboard edit not verified message=%s",msg.id)


async def post_bingo_registration_milestones():
 """Only post aggregate dashboards to private bingo-planning at newly crossed 10-unique-registration thresholds, starting at 40."""
 from bingo_skill_review import destination as planning_destination
 from zoneinfo import ZoneInfo
 async with store.lock:
  await store.conn.execute("""CREATE TABLE IF NOT EXISTS bingo_registration_milestone_posts (
   threshold INTEGER PRIMARY KEY, message_id INTEGER NOT NULL,
   reported_at TEXT NOT NULL)""")
  await store.conn.commit()
 logging.info("Bingo planning milestone reporting active; first threshold=40; step=10; unique registrations")
 while not bot.is_closed():
  try:
   async with store.lock:
    meta=await store.one("SELECT * FROM bingo_registration_sync WHERE id=1")
    rows=await store.all("SELECT normalized_rsn,response_json,submitted_at,response_key FROM bingo_registrations WHERE active=1") if meta else []
    done={int(row["threshold"]) for row in await store.all("SELECT threshold FROM bingo_registration_milestone_posts")}
   if meta and len(rows)==meta["response_count"] and 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(meta["last_success"])).total_seconds()<=1200:
    total=len(rows)
    unique=len({row["normalized_rsn"] for row in rows})
    if unique!=meta["unique_count"]:raise ValueError("Inconsistent unique count")
    due=[k for k in range(40,unique+1,10) if k not in done]
    if due:
     channel=await planning_destination(bot)
     # Report current verified values; if several milestones pass during one polling
     # interval, send one dashboard identifying all newly crossed thresholds.
     title="✦ NOVUS BINGO 2027 | Registration milestone"
     filename="novus_bingo_registration_dashboard.png"
     recovered={}
     # Recover a send that succeeded before a database commit (e.g. a restart).
     async for old in channel.history(limit=None,after=datetime(2026,11,30,tzinfo=timezone.utc)):
      if old.author.id!=bot.user.id:continue
      thresholds=[]
      # Image-only milestones carry their durable recovery key in the attachment name.
      for att in old.attachments:
       match=re.fullmatch(r"novus_bingo_milestone_([0-9]+(?:_[0-9]+)*)\.png",att.filename)
       if match:thresholds.extend(match.group(1).split("_"))
      if not thresholds and old.embeds and old.embeds[0].title==title and any(att.filename==filename for att in old.attachments):
       footer=old.embeds[0].footer.text or ""
       match=re.fullmatch(r"Novus Apex • Council only • Milestones ([0-9,]+)",footer)
       if match:thresholds=match.group(1).split(",")
       elif footer=="Novus Apex - Bingo Snapshot":
        match=re.fullmatch(r"\*\*([0-9]+(?: / [0-9]+)*) responses reached\*\*",old.embeds[0].description or "")
        if match:thresholds=match.group(1).split(" / ")
      if not thresholds:continue
      for k in map(int,thresholds):
       if k>=30 and k%10==0:recovered[k]=old.id
      if all(k in recovered for k in due):break
     if recovered:
      async with store.lock:
       await store.conn.executemany("INSERT OR IGNORE INTO bingo_registration_milestone_posts VALUES(?,?,?)",[(k,mid,now()) for k,mid in recovered.items()])
       await store.conn.commit()
      due=[k for k in due if k not in recovered]
     if due:
      latest={}
      for row in rows:
       order=(datetime.strptime(row["submitted_at"],"%m/%d/%Y %H:%M:%S"),row["response_key"])
       key=row["normalized_rsn"]
       if key not in latest or order>latest[key][0]:latest[key]=(order,json.loads(row["response_json"]))
      entries=[v[1] for v in latest.values()]
      if len(entries)!=meta["unique_count"]:raise ValueError("Inconsistent unique count")
      stamp=datetime.fromisoformat(meta["last_success"]).astimezone(ZoneInfo("America/New_York")).strftime("%b %d • %I:%M %p ET")
      image=await asyncio.to_thread(render_bingo_registration_dashboard,entries,total,stamp)
      label=" / ".join(map(str,due))
      milestone_filename="novus_bingo_milestone_"+"_".join(map(str,due))+".png"
      sent=await channel.send(file=discord.File(image,filename=milestone_filename),allowed_mentions=discord.AllowedMentions.none())
      async with store.lock:
       await store.conn.executemany("INSERT OR IGNORE INTO bingo_registration_milestone_posts VALUES(?,?,?)",[(k,sent.id,now()) for k in due])
       await store.conn.commit()
      logging.info("Bingo planning milestone sent thresholds=%s responses=%s unique=%s message=%s",label,total,len(entries),sent.id)
      try:
       confirmed=await channel.fetch_message(sent.id)
       if confirmed.author.id==bot.user.id and not confirmed.embeds and any(a.filename==milestone_filename for a in confirmed.attachments):
        logging.info("Bingo planning milestone delivery verified message=%s",sent.id)
       else:logging.warning("Bingo planning milestone readback incomplete; sent message ID retained")
      except discord.HTTPException:logging.warning("Bingo planning milestone readback unavailable; sent message ID retained")
  except asyncio.CancelledError:raise
  except Exception as exc:
   logging.warning("Bingo planning milestone check failed (%s)",type(exc).__name__)
  await asyncio.sleep(60)


async def standardize_existing_bingo_footers():
 """Edit only Apex's known Council Bingo posts; preserve attachments, content and controls."""
 from novus_config import COUNCIL_CHAT_ID, STAFF_IDS
 op="bingo_footer_standard_20261130_v1"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):return
 channel=bot.get_channel(COUNCIL_CHAT_ID) or await bot.fetch_channel(COUNCIL_CHAT_ID)
 guild=getattr(channel,"guild",None)
 if not isinstance(channel,discord.TextChannel) or not guild or guild.id!=NOVUS_GUILD_ID:return
 if channel.permissions_for(guild.default_role).view_channel or any(r.id not in STAFF_IDS and not r.is_bot_managed() and channel.permissions_for(r).view_channel for r in guild.roles):return
 changed=0;verified=0;failed=0
 titles={"✦ NOVUS BINGO 2027 | Registration snapshot","✦ NOVUS BINGO 2027 | Registration milestone","✦ NOVUS BINGO 2027 · Council preview","✦ NOVUS BINGO 2027 | Council concept"}
 candidates={}
 async for msg in channel.history(limit=500):
  if msg.author.id==bot.user.id and msg.embeds and msg.embeds[0].title in titles:candidates[msg.id]=msg
 try:
  msg=await channel.fetch_message(1577086334189834283)
  if msg.author.id==bot.user.id and msg.embeds and msg.embeds[0].title in titles:candidates[msg.id]=msg
 except discord.NotFound:pass
 for msg in candidates.values():
  target="Novus Apex - Bingo Snapshot" if "Registration" in msg.embeds[0].title else "Novus Apex - Bingo Concept"
  embeds=[e.copy() for e in msg.embeds]
  if embeds[-1].footer.text==target and all(not e.footer.text or e.footer.text==target for e in embeds):verified+=1;continue
  for e in embeds:
   if e.footer.text:e.remove_footer()
  embeds[-1].set_footer(text=target)
  try:
   edited=await msg.edit(embeds=embeds,allowed_mentions=discord.AllowedMentions.none())
   changed+=1
   if edited.embeds and edited.embeds[-1].footer.text==target:verified+=1
   else:
    current=await channel.fetch_message(msg.id)
    if current.embeds and current.embeds[-1].footer.text==target:verified+=1
    else:failed+=1
  except discord.HTTPException:failed+=1
 if candidates and not failed and verified==len(candidates):
  async with store.lock:
   await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
   await store.conn.commit()
 logging.info("Bingo footer standardization scanned=%s edited=%s verified=%s failed=%s",len(candidates),changed,verified,failed)


def clean_original_bingo_snapshot(data):
 """Restyle only the original snapshot footer; preserve its historical metrics."""
 from PIL import Image, ImageDraw, ImageFont
 with Image.open(BytesIO(data)) as source:
  if source.size!=(1120,1570):raise ValueError("unexpected original snapshot dimensions")
  image=source.convert("RGB")
 d=ImageDraw.Draw(image)
 # Original fixed-layout dashboard: time zone cards end before y=1380.
 d.rectangle((62,1400,1058,1522),fill="#1c212b")
 d.text((64,1412),"Content feedback: 19 preferences / 17 exclusions",font=ImageFont.truetype("DejaVuSans.ttf",22),fill="#aeb7c7")
 d.line((64,1464,1056,1464),fill="#394252",width=2)
 d.text((64,1485),"Novus Apex - Bingo Snapshot",font=ImageFont.truetype("DejaVuSans-Bold.ttf",19),fill="#d9ad73")
 output=BytesIO();image.save(output,format="PNG",optimize=True);output.seek(0)
 return output


async def remove_duplicate_bingo_snapshot_embed():
 """Keep one standalone dashboard, with the concise footer and original counts."""
 from novus_config import COUNCIL_CHAT_ID
 channel=bot.get_channel(COUNCIL_CHAT_ID) or await bot.fetch_channel(COUNCIL_CHAT_ID)
 if not isinstance(channel,discord.TextChannel) or channel.guild.id!=NOVUS_GUILD_ID:return
 msg=await channel.fetch_message(1577086334189834283)
 if msg.author.id!=bot.user.id:return
 old_name="novus_bingo_registration_dashboard.png"
 new_name="novus_bingo_snapshot.png"
 if len(msg.attachments)!=1 or msg.attachments[0].filename not in (old_name,new_name):return
 if msg.embeds and (len(msg.embeds)!=1 or msg.embeds[0].title!="✦ NOVUS BINGO 2027 | Registration snapshot"):return
 if msg.attachments[0].filename==old_name:
  output=await asyncio.to_thread(clean_original_bingo_snapshot,await msg.attachments[0].read())
  await msg.edit(embeds=[],attachments=[discord.File(output,filename=new_name)],allowed_mentions=discord.AllowedMentions.none())
 elif msg.embeds:
  await msg.edit(embeds=[],attachments=msg.attachments,allowed_mentions=discord.AllowedMentions.none())
 for _ in range(4):
  current=await channel.fetch_message(msg.id)
  if not current.embeds and len(current.attachments)==1 and current.attachments[0].filename==new_name:
   logging.info("Bingo snapshot image-only clean footer verified message=%s",msg.id)
   return
  await asyncio.sleep(2)
 logging.warning("Bingo snapshot clean footer readback incomplete message=%s",msg.id)


# V4 staff reference is canonical. The sandbox remains offline.
from bingo_v4 import TILES as V4_TILES, BOARD_ORDER as V4_BOARD_ORDER, SCORING_RULE as V4_SCORING_RULE, STAFF_REVIEW as V4_STAFF_REVIEW
from bingo_v4_scoring import board_snapshot as v4_board_snapshot, parse_claim as v4_parse_claim, tile_score as v4_tile_score, bonus_scores as v4_bonus_scores, eligible_keys as v4_eligible_keys
ONYX_TILES = [(t[0], t[2], t[5], {20:"g",30:"b",40:"a",50:"p",60:"r"}[t[5]]) for t in V4_TILES]

def onyx_v4_credit(k):
 t=V4_TILES[k-1]
 return f"Drop credit: {t[3]}; completion: {t[4]} pts."


def onyx_cosmic_canvas(width,height):
 """Deterministic Novus navy/gold backdrop, shared by both live panels."""
 import math,random
 from PIL import Image,ImageDraw,ImageFilter
 # Soft nebula at the edges; keep the center quiet behind the data.
 w,h=max(1,width//5),max(1,height//5)
 base=Image.new("RGB",(w,h));px=base.load()
 for y in range(h):
  v=y/max(1,h-1)
  for x in range(w):
   u=x/max(1,w-1)
   blue=math.exp(-((u-.5)**2/.15+(v-.04)**2/.055))*0.65+math.exp(-((u-.92)**2/.025+(v-.9)**2/.08))*0.8
   amber=math.exp(-((u-.02)**2/.022+(v-.05)**2/.07))+math.exp(-((u-.98)**2/.022+(v-.97)**2/.07))
   px[x,y]=(min(255,int(5+31*amber+5*blue)),min(255,int(11+12*amber+29*blue)),min(255,int(23+7*amber+66*blue)))
 base=base.resize((width,height),Image.Resampling.BICUBIC)
 glow=Image.new("RGBA",base.size);g=ImageDraw.Draw(glow)
 rng=random.Random(2027)
 for _ in range(310):
  x=rng.randrange(8,width-8);y=rng.randrange(8,height-8)
  if rng.random()>.28 and width*.11<x<width*.89 and height*.1<y<height*.90:continue
  rad=rng.choice((1,1,1,2));c=rng.choice(("#29548b","#537eaa","#bb9254","#efd5a1"))
  g.ellipse((x-rad,y-rad,x+rad,y+rad),fill=c)
 for inset in (7,16):
  g.rounded_rectangle((inset,inset,width-inset-1,height-inset-1),radius=20,outline=(219,155,55,140),width=2)
 base=Image.alpha_composite(base.convert("RGBA"),glow.filter(ImageFilter.GaussianBlur(5)))
 base=Image.alpha_composite(base,glow).convert("RGB")
 d=ImageDraw.Draw(base)
 for x,y in ((18,18),(width-18,18),(18,height-18),(width-18,height-18)):
  d.polygon(((x,y-6),(x+6,y),(x,y+6),(x-6,y)),fill="#ffda86")
 return base

def onyx_gold_rule(draw,x1,x2,y):
 draw.line((x1,y,x2,y),fill="#755026",width=2)
 mid=(x1+x2)//2
 draw.polygon(((mid-7,y),(mid,y-5),(mid+7,y),(mid,y+5)),fill="#e9ba6d")

def onyx_neon_tile(im,box,fill,edge,active=False,waiting=False):
 """Compact beveled panel; glow remains within the data-card boundary."""
 from PIL import Image,ImageDraw,ImageFilter,ImageColor
 x,y,x2,y2=box;w=x2-x+1;h=y2-y+1
 layer=Image.new("RGB",(w,h),fill);d=ImageDraw.Draw(layer)
 r,g,b=ImageColor.getrgb(fill);er,eg,eb=ImageColor.getrgb(edge)
 for yy in range(h):
  strength=max(0,1-yy/(h*.60))*.17+max(0,(yy/h-.84)/.16)*.08
  color=tuple(int(a+(z-a)*strength) for a,z in zip((r,g,b),(er,eg,eb)))
  d.line((0,yy,w,yy),fill=color)
 mask=Image.new("L",(w,h));ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),radius=12,fill=255)
 im.paste(layer,(x,y),mask)
 light=Image.new("RGBA",(w,h));ld=ImageDraw.Draw(light)
 ld.rounded_rectangle((4,4,w-5,h-5),radius=11,outline=(*ImageColor.getrgb(edge),190 if active else 80),width=12 if active else 3)
 soft=light.filter(ImageFilter.GaussianBlur(4 if active else 3))
 im.paste(soft,(x,y),soft)
 d=ImageDraw.Draw(im)
 d.rounded_rectangle(box,radius=12,outline=edge,width=6 if active else 2)
 if active and not waiting:
  d.rounded_rectangle((x+3,y+3,x2-3,y2-3),radius=10,outline="#d4ffe4",width=1)
 if waiting:
  # Dashed inner border distinguishes progress from completion even in grayscale.
  for xx in range(x+15,x2-14,22):
   end=min(xx+12,x2-14)
   d.line((xx,y+7,end,y+7),fill="#fff1a1",width=2)
   d.line((xx,y2-7,end,y2-7),fill="#fff1a1",width=2)
  for yy in range(y+18,y2-17,22):
   end=min(yy+12,y2-17)
   d.line((x+7,yy,x+7,end),fill="#fff1a1",width=2)
   d.line((x2-7,yy,x2-7,end),fill="#fff1a1",width=2)
 return d

def onyx_dashboard_header(im,section,rule_y,demo=False,secured=None,points=None):
 """Consistent left identity, centered title, and optically centered score block."""
 from PIL import Image,ImageDraw,ImageFont
 W=im.width;scale=W/1200
 def ink(value,font_name,size,color,x,cy,max_width,max_height,align="left"):
  font=ImageFont.truetype(font_name,int(size*scale))
  l,t,r,b=font.getbbox(value)
  layer=Image.new("RGBA",(max(1,r-l+2),max(1,b-t+2)))
  ImageDraw.Draw(layer).text((1-l,1-t),value,font=font,fill=color)
  # Uniform scaling prevents compressed letters when a heading is long.
  factor=min(1,max_height/layer.height,max_width/layer.width)
  width=max(1,round(layer.width*factor));height=max(1,round(layer.height*factor))
  if (width,height)!=layer.size:layer=layer.resize((width,height),Image.Resampling.LANCZOS)
  left=x-width/2 if align=="center" else x-width if align=="right" else x
  im.paste(layer,(round(left),round(cy-height/2)),layer)
 # The inner gold frame is at y=16 on all canvases. Center actual ink
 # between that frame and the divider, not relative to the image edge.
 left=round((80 if demo else 30)*scale);right=W-round(28*scale)
 cy=(16+rule_y)/2;h=rule_y-16
 sans="DejaVuSans-Bold.ttf";serif="DejaVuSerif-Bold.ttf"
 title_width=round(500*scale)
 team_width=W/2-title_width/2-left-round(22*scale)
 if demo:
  ink("TEAM ONYX",sans,36,"#f4e4be",left,cy-round(7*scale),team_width,h*.48)
  ink("DEMO",sans,15,"#aebdd0",left,cy+round(15*scale),team_width,h*.22)
 else:
  ink("TEAM ONYX",sans,38,"#f4e4be",left,cy,team_width,h*.68)
 ink(section,serif,44,"#f5ce84",W/2,cy,title_width,h*.72,"center")
 if secured is not None:
  available=right-(W/2+title_width/2)-round(20*scale)
  ink(f"{secured} / 36 secured",sans,28,"#79e1b2",right,cy-h*.20,available,h*.40,"right")
  ink(f"{points} board points",sans,21,"#edf3fc",right,cy+h*.22,available,h*.30,"right")
 onyx_gold_rule(ImageDraw.Draw(im),round(20*scale),W-round(20*scale),rule_y)

def render_onyx_fallback(completed,pending,counts=None,demo=False,scoring=None):
 """Full-width landscape board, matched to the contributions preview ratio."""
 from PIL import Image,ImageDraw,ImageFont
 W,H=1800,1178
 im=onyx_cosmic_canvas(W,H);d=ImageDraw.Draw(im)
 def f(size,bold=False):return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",size)
 def txt(x,y,t,size=30,color="#f2f5fa",bold=False,anchor=None):
  d.text((x,y),str(t),font=f(size,bold),fill=color,anchor=anchor)
 counts=counts or {}
 labels=[(t[0],t[1]) for t in V4_TILES]
 def best_title(text,width):
  # Choose a balanced one/two-line layout rather than shrinking to three lines.
  words=text.split()
  candidates=[[text]]+[" ".join(words[:j])+"\n"+" ".join(words[j:]) for j in range(1,len(words))]
  candidates=[c if isinstance(c,list) else c.split("\n") for c in candidates]
  for size in (42,41,40,39,38,37,36,35,34,33,32,30):
   font=f(size,True)
   options=[]
   for lines in candidates:
    widths=[d.textlength(line,font=font) for line in lines]
    widest=max(widths)
    squeeze=min(1,width/widest)
    height=sum(font.getbbox(line)[3]-font.getbbox(line)[1]+4 for line in lines)+2*(len(lines)-1)
    if squeeze>=.90 and height<=75:
     options.append((squeeze,-len(lines),-abs(widths[0]-widths[-1]),lines))
   if options:
    _,_,_,lines=max(options,key=lambda item:item[:3])
    return font,lines
  return f(30,True),min(candidates,key=lambda lines:max(d.textlength(line,font=f(30,True)) for line in lines))

 def fitted_center(text,font,cx,top,width,color):
  # Use real ink bounds and gently condense long text when necessary.
  bbox=font.getbbox(text);tw=max(1,bbox[2]-bbox[0]);th=max(1,bbox[3]-bbox[1])
  layer=Image.new("RGBA",(tw+4,th+4))
  ImageDraw.Draw(layer).text((2-bbox[0],2-bbox[1]),text,font=font,fill=color)
  if layer.width>width:
   layer=layer.resize((width,layer.height),Image.Resampling.LANCZOS)
  im.paste(layer,(int(cx-layer.width/2),int(top)),layer)
  return layer.height
 gold="#f5ce84";muted="#edf3fc"
 onyx_dashboard_header(im,"NOVUS BINGO 2027",102,demo,len(completed),sum(v[0] for v in scoring.values()) if scoring is not None else sum(ONYX_TILES[k-1][2] for k in completed))
 palette={"b":("#091b32","#426a91"),"p":("#21132e","#77578f"),"a":("#2a2016","#8e7040"),"g":("#10271f","#42775f"),"r":("#39151c","#b94e5a")}
 cellw=284;cellh=163;gap=8;rowgap=6;xstart=28;ystart=108
 for i,k in enumerate(V4_BOARD_ORDER):
  _,_,pts,kind=ONYX_TILES[k-1]
  row,col=divmod(i,6);x=xstart+col*(cellw+gap);y=ystart+row*(cellh+rowgap)
  fill,border=palette[kind];done=k in completed;waiting=k in pending and not done
  if done:fill,border="#084523","#44ff78"
  elif waiting:fill,border="#4b3507","#ffe13d"
  d=onyx_neon_tile(im,(x,y,x+cellw,y+cellh),fill,border,done or waiting,waiting)
  badge=f"{scoring[k][0]}/{pts} pts" if scoring is not None else f"{pts} pts";point_font=f(23,True);bw=int(d.textlength(badge,font=point_font))+14
  bx=x+cellw-bw-8
  # Every tile shows its approved progress, including untouched and secured tiles.
  # Denominators are the existing sandbox proof units, not invented event totals.
  required=ONYX_UNITS.get(k,1)
  approved=required if done else min(required,max(0,counts.get(k,0)))
  display_approved,display_required=(scoring[k][2],scoring[k][3]) if scoring is not None else (approved,required)
  status=f"✓ {display_approved}/{display_required}" if done else f"{display_approved}/{display_required}"
  status_font=f(30,True)
  sx=x+10
  available=bx-sx-5
  while status_font.size>18 and d.textlength(status,font=status_font)+10>available:
   status_font=f(status_font.size-1,True)
  sw=min(available,int(d.textlength(status,font=status_font))+10)
  chip="#66ff98" if done else ("#ffe15a" if waiting or approved else "#24364b")
  ink="#082719" if done else ("#322200" if waiting or approved else "#d5e0ef")
  d.rounded_rectangle((sx,y+6,sx+sw,y+40),radius=7,fill=chip,outline="#53718d" if not done and not waiting and not approved else None,width=1)
  d.text((sx+sw/2,y+23),status,font=status_font,anchor="mm",fill=ink)
  d.rounded_rectangle((bx,y+7,x+cellw-8,y+39),radius=8,fill="#f1c56c",outline="#ffe8ad",width=1)
  d.text((bx+bw/2,y+23),badge,font=point_font,fill="#291a09",anchor="mm")
  title,cue=labels[k-1]
  font,lines=best_title(title,cellw-30)
  heights=[font.getbbox(line)[3]-font.getbbox(line)[1]+4 for line in lines]
  block=sum(heights)+2*(len(lines)-1)
  yy=y+83-block/2
  for line in lines:
   yy+=fitted_center(line,font,x+cellw//2,yy,cellw-30,"#fff8e9")+2
  # Keep the tile ID at bottom right, with its own space separate from the objective cue.
  txt(x+cellw-12,y+153,f"{k:02}",22,"#fff8e9" if done or waiting else gold,True,"rb")
  cue_left=x+12;cue_right=x+cellw-49;cue_width=cue_right-cue_left
  cue_font=f(27,True)
  while cue_font.size>23 and (d.textlength(cue,font=cue_font)>cue_width or cue_font.getbbox(cue)[3]-cue_font.getbbox(cue)[1]>25):cue_font=f(cue_font.size-1,True)
  fitted_center(cue,cue_font,(cue_left+cue_right)//2,y+128,cue_width,muted)
 onyx_gold_rule(d,30,W-30,1122)
 # Compact right-aligned legend, ordered left to right.
 legend=[("✓ Secured","#75ff9b"),("In progress / review","#ffe15a"),("Not started","#d5e0ef")]
 legend_font=f(27,True);legend_gap=40
 widths=[d.textlength(label,font=legend_font) for label,_ in legend]
 lx=W-30-sum(widths)-legend_gap*(len(legend)-1)
 for (label,color),width in zip(legend,widths):
  txt(lx,1130,label,27,color,True)
  lx+=width+legend_gap
 out=BytesIO();im.save(out,format="PNG",optimize=True);out.seek(0);return out


# Isolated staff-only Team Onyx sandbox. No production Bingo scoring or signup writes.
BINGO_ONLINE=False  # Offline removes temporary Discord category; enabling recreates from template.
BINGO_DEMO_ACTIVITY=False  # Reopen with a blank board, no mock proofs or simulated drops.
ONYX_CATEGORY="BINGO 2027"
ONYX_CHAT="team-onyx-chat"
ONYX_BOARD="team-onyx-board"
ONYX_REVIEW="bingo-review"
BINGO_TEAM_ICONS={"Onyx":("bingo_onyx","◆")}

def bingo_team_icon(guild,team):
 name,fallback=BINGO_TEAM_ICONS.get(team,("","◆"))
 emoji=discord.utils.get(guild.emojis,name=name) if name else None
 return str(emoji) if emoji and emoji.available else fallback

ONYX_REVIEW_TOPIC="Novus Apex | Staff-only Team Onyx test proof review"
ONYX_TOPIC="Novus Apex | Team Onyx test"
ONYX_EVENT_COORDINATOR_ID=1555579727031435436
ONYX_UNITS={k:t[6] for k,t in enumerate(V4_TILES,1)}

# Display-only sandbox roster; never writes registrations or fabricated claims.
ONYX_MOCK_ROSTER=("Milk on Ice","Regera","xAffluence","5weeneys","AeroByte","Coxy Nurmus","GambitGoAgan","kimpossible | NoRngkimmy","Nurmus Coxy","tw0 op")

def onyx_rank_image(rows, roster=None, demo=False, sample=None):
 from collections import Counter
 from PIL import Image,ImageDraw,ImageFont
 roster=roster if roster is not None else [(None,name) for name in ONYX_MOCK_ROSTER]
 # Match the board/bonus aspect ratio for normal team sizes; expand only
 # for larger rosters when a compact row would become unreadable.
 height=max(785,116+44*len(roster))
 im=onyx_cosmic_canvas(1200,height);d=ImageDraw.Draw(im)
 def f(n,b=False):return ImageFont.truetype("DejaVuSans-Bold.ttf" if b else "DejaVuSans.ttf",n)
 def t(x,y,v,n=24,c="#edf3fb",b=False,anchor=None):d.text((x,y),str(v),font=f(n,b),fill=c,anchor=anchor)
 totals=Counter();names={};bytile={};order={}
 for ix,(member_id,name) in enumerate(roster):
  key=member_id if member_id is not None else -(ix+1)
  totals[key]=0;names[key]=name;order[key]=ix
 scoring,earned=v4_board_snapshot(rows)
 secured={k for k,v in scoring.items() if v[1]}
 for member,points in earned.items():
  if member in names:totals[member]+=points
  else:totals[member]+=points;names[member]=str(member);order[member]=len(order)
 if demo:
  # Visual example only: no claims, approvals, or account points are written.
  secured,example_scores=sample if sample is not None else ({1,8,18,22,28},(35,28,25,20,12,10,8,7,0,0))
  for key,points in zip(order,example_scores):totals[key]=points
 d.rounded_rectangle((24,88,1176,height-28),radius=14,fill="#0b1424",outline="#b78b40",width=2)
 onyx_dashboard_header(im,"CONTRIBUTIONS",80,demo,len(secured),sum(totals.values()))
 rank=sorted(totals,key=lambda k:(-totals[k],order[k]));maximum=max([1]+list(totals.values()))
 # Standard competition ranking: tied scores share the same rank, and the
 # following rank skips the occupied places. Stable roster order breaks
 # display order only, not the tie itself.
 place=0;previous_score=None
 for ix,m in enumerate(rank):
  y=round(88+(height-28-88)*(ix+.5)/len(rank));n=totals[m]
  if previous_score is None or n!=previous_score:place=ix+1
  previous_score=n
  t(40,y,place,30,"#d9ad73" if place<=3 else "#aeb7c7",True,"lm")
  name=names[m]
  name_size=29
  while name_size>18 and d.textlength(name,font=f(name_size))>350:name_size-=1
  while d.textlength(name,font=f(name_size))>350:name=name[:-2]+"…" if not name.endswith("…") else name[:-2]+"…"
  t(98,y,name,name_size,anchor="lm")
  d.rounded_rectangle((460,y-8,1040,y+8),radius=7,fill="#1d2b41",outline="#34475c",width=1)
  if n:
   xx=460+max(10,int(580*n/maximum))
   # Gold fill with a bright beveled highlight, independent of status colors.
   d.rounded_rectangle((460,y-11,xx,y+11),radius=8,fill="#bd8124",outline="#ffe6a3",width=2)
   if xx>472:
    d.rounded_rectangle((463,y-9,xx-3,y),radius=4,fill="#f5c95e")
  t(1156,y,n,30,"#edf3fb",True,"rm")
 out=BytesIO();im.save(out,format="PNG");out.seek(0);return out

def onyx_bonus_image(items,board_points,demo=True):
 """Data-driven bonus graphic sized to match the other Onyx panels."""
 from PIL import ImageDraw,ImageFont
 W,H=1200,785
 im=onyx_cosmic_canvas(W,H);d=ImageDraw.Draw(im)
 gold="#f5ce84";cream="#f6f0e5";muted="#aebdd0";teal="#75e6c0"
 def text(x,y,value,size=28,color=cream,bold=False,anchor=None,serif=False):
  font=ImageFont.truetype(("DejaVuSerif" if serif else "DejaVuSans")+("-Bold" if bold else "")+".ttf",size)
  d.text((x,y),str(value),font=font,fill=color,anchor=anchor)
 total=sum(int(item[2]) for item in items)
 onyx_dashboard_header(im,"BONUS OBJECTIVES",80,demo)
 cards=list(items)+[("BONUS TOTAL","Example bonus points" if demo else "Bonus points",total)]
 for i,(name,status,points) in enumerate(cards):
  row,col=divmod(i,3);x=34+col*383;y=104+row*166
  active=i==5
  edge="#60d6b0" if active else "#bd914d" if points else "#695b43"
  d.rounded_rectangle((x,y,x+366,y+145),radius=14,fill="#102b30" if active else "#0c1a2c",outline=edge,width=3 if active else 2)
  d.rounded_rectangle((x+5,y+5,x+361,y+140),radius=11,outline="#28574f" if active else "#433823",width=1)
  font_size=28
  while d.textlength(name,font=ImageFont.truetype("DejaVuSerif-Bold.ttf",font_size))>340 and font_size>19:font_size-=1
  text(x+183,y+16,name,font_size,gold,True,"mt",True)
  text(x+183,y+56,status,21,muted,False,"mt")
  text(x+183,y+87,f"{points} pts",38,teal if points else cream,True,"mt")
 onyx_gold_rule(d,36,1164,438)
 bottom=715 if demo else 749
 d.rounded_rectangle((34,462,1166,bottom),radius=18,fill="#0b202d",outline="#cc9a4e",width=3)
 text(600,484,"OVERALL TOTAL",32,gold,True,"mt",True)
 text(600,540,f"{board_points} board  +  {total} bonus",36,cream,True,"mt")
 text(600,598,f"{board_points+total} POINTS",70,teal,True,"mt")
 if demo:text(36,737,"Demo only • Final scoring rules pending",22,muted)
 out=BytesIO();im.save(out,format="PNG",optimize=True);out.seek(0);return out


def onyx_demo_stages():
 """Blank V4 preview; legacy fictional progress must never migrate into new tiles."""
 from collections import Counter
 items=[("Daily Bounties","Not yet earned",0),("Megarare Jackpot","Not yet earned",0),("Novus Menagerie","Not yet earned",0),("Novus Milestone","Not yet earned",0),("Roclave's Hell","Not yet earned",0)]
 return [(set(),Counter(),(0,)*10,items,0) for _ in range(4)]


def onyx_demo_gif(frames):
 """Local looping GIF; no repeated Discord edits or fake claim writes."""
 from PIL import Image
 images=[]
 for source in frames:
  source.seek(0)
  with Image.open(source) as im:
   frame=im.convert("RGB")
   if frame.width>1500:frame.thumbnail((1500,1500),Image.Resampling.LANCZOS)
   images.append(frame.quantize(colors=256,method=Image.Quantize.MEDIANCUT))
 out=BytesIO()
 images[0].save(out,format="GIF",save_all=True,append_images=images[1:],duration=[3000,3000,3000,6000],loop=0,disposal=2,optimize=True)
 out.seek(0)
 return out

def onyx_render_demo_panels(roster):
 stages=onyx_demo_stages()
 boards=[];ranks=[];bonuses=[]
 for secured,partial,scores,items,total in stages:
  boards.append(render_onyx_fallback(secured,set(partial),partial,True))
  ranks.append(onyx_rank_image([],roster,True,(secured,scores)))
  bonuses.append(onyx_bonus_image(items,total,True))
 return tuple(onyx_demo_gif(frames) for frames in (boards,ranks,bonuses))


class OnyxModal(ui.Modal):
 async def on_error(self,i,error):
  logging.error("Bingo modal failed",exc_info=(type(error),error,error.__traceback__))
  await onyx_notice(i,i.response.is_done(),"Something went wrong. Check the proof status before retrying.")

class OnyxNoticeModal(OnyxModal):
 def __init__(self,content):
  super().__init__(title="NOVUS | Bingo",timeout=180)
  self.add_item(ui.TextDisplay(content=content[:4000]))
 async def on_submit(self,i):await i.response.defer()

async def onyx_notice(i,followup,content):
 # MODAL_SUBMIT cannot open a second modal. DM validation errors instead.
 if not i.response.is_done() and i.type!=discord.InteractionType.modal_submit:
  return await i.response.send_modal(OnyxNoticeModal(content))
 if not i.response.is_done():await i.response.defer()
 try:await i.user.send("**NOVUS | Bingo**\n"+content,allowed_mentions=discord.AllowedMentions.none())
 except discord.HTTPException:logging.warning("Bingo validation DM unavailable user=%s",i.user.id)

class OnyxSandbox:
 def __init__(self):
  self.lock=asyncio.Lock();self.ids={};self.art=None;self.roster=[];self.drop_task=None;self.sprite_cache={};self.review_delivery_task=None
 async def init(self):
  async with store.lock:
   await store.conn.executescript("""CREATE TABLE IF NOT EXISTS bingo_test_onyx_meta (key TEXT PRIMARY KEY,value INTEGER NOT NULL);
   CREATE TABLE IF NOT EXISTS bingo_test_onyx_claims (id INTEGER PRIMARY KEY AUTOINCREMENT,tile INTEGER NOT NULL,member INTEGER NOT NULL,display TEXT NOT NULL,note TEXT NOT NULL,sha TEXT NOT NULL,proof BLOB NOT NULL,status TEXT NOT NULL DEFAULT 'pending',reviewer INTEGER,UNIQUE(tile,sha));""")
   cols=await store.all("PRAGMA table_info(bingo_test_onyx_claims)")
   if not any(c["name"]=="is_demo" for c in cols):await store.conn.execute("ALTER TABLE bingo_test_onyx_claims ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")
   if not any(c["name"]=="rejection_reason" for c in cols):await store.conn.execute("ALTER TABLE bingo_test_onyx_claims ADD COLUMN rejection_reason TEXT NOT NULL DEFAULT ''")
   await store.conn.execute("""CREATE TABLE IF NOT EXISTS onyx_review_delivery (
    claim INTEGER PRIMARY KEY, status TEXT NOT NULL, progress INTEGER NOT NULL,
    card_done INTEGER NOT NULL DEFAULT 0, board_done INTEGER NOT NULL DEFAULT 0,
    announcement_id INTEGER)""")
   await store.conn.commit()
  self.ids={r["key"]:r["value"] for r in await store.all("SELECT * FROM bingo_test_onyx_meta")}
 async def save(self,key,value):
  async with store.lock:
   await store.conn.execute("INSERT OR REPLACE INTO bingo_test_onyx_meta VALUES (?,?)",(key,value));await store.conn.commit()
  self.ids[key]=value
 def staff(self,m):
  from novus_config import STAFF_IDS
  return isinstance(m,discord.Member) and m.guild.id==NOVUS_GUILD_ID and any(r.id in STAFF_IDS for r in m.roles)
 def reviewer(self,i):
  event_access=isinstance(i.user,discord.Member) and any(r.id==ONYX_EVENT_COORDINATOR_ID for r in i.user.roles)
  return i.guild_id==NOVUS_GUILD_ID and (self.staff(i.user) or event_access)
 def allowed(self,i):
  return BINGO_ONLINE and self.reviewer(i) and i.channel_id==self.ids.get("board")
 def review_allowed(self,i):
  return BINGO_ONLINE and self.reviewer(i) and i.channel_id in (self.ids.get("board"),self.ids.get("review"))
 def overwrites(self,guild,board=None,legacy=False):
  from novus_config import STAFF_IDS
  role_ids=STAFF_IDS | ({ONYX_EVENT_COORDINATOR_ID} if board is not None and not legacy else set())
  roles=[guild.get_role(k) for k in role_ids]
  if any(r is None for r in roles) or guild.me is None:raise RuntimeError("Missing staff roles or bot")
  deny=discord.PermissionOverwrite(view_channel=False,send_messages=False,create_public_threads=False,create_private_threads=False)
  access=discord.PermissionOverwrite(view_channel=True,read_message_history=True,send_messages=not board,create_public_threads=False,create_private_threads=False,send_messages_in_threads=False,add_reactions=not board)
  botaccess=discord.PermissionOverwrite(view_channel=True,send_messages=True,read_message_history=True,attach_files=True,embed_links=True)
  return {guild.default_role:deny,**{r:access for r in roles},guild.me:botaccess}
 def safe(self,ch,legacy=False):
  from novus_config import STAFF_IDS
  guild=ch.guild;board=None if isinstance(ch,discord.CategoryChannel) else ch.name in (ONYX_BOARD,ONYX_REVIEW)
  role_ids=STAFF_IDS | ({ONYX_EVENT_COORDINATOR_ID} if board is not None and not legacy else set())
  expected=self.overwrites(guild,board,legacy)
  if set(ch.overwrites)!=set(expected) or any(ch.overwrites_for(k)!=v for k,v in expected.items()):return False
  return all(not ch.permissions_for(r).view_channel for r in guild.roles if r.id not in role_ids and not r.permissions.administrator and not r.is_bot_managed())
 async def mark_offline(self):
  """Remove only the identified temporary Bingo sandbox; retain its code template."""
  async with self.lock:
   guild=bot.get_guild(NOVUS_GUILD_ID)
   if not guild or not guild.me or not guild.me.guild_permissions.manage_channels:
    raise RuntimeError("Bingo removal requires Manage Channels")
   def category_rows(data):
    return [row for row in data if row.get("type")==4 and row.get("name")==ONYX_CATEGORY]
   data=await guild._state.http.get_all_guild_channels(guild.id)
   matches=category_rows(data)
   if len(matches)>1:raise RuntimeError("Ambiguous Bingo category; nothing deleted")
   cid=self.ids.get("category")
   if matches and (not cid or int(matches[0]["id"])!=cid):
    raise RuntimeError("Bingo category ID not confirmed; nothing deleted")
   if cid and not matches and any(int(row["id"])==cid for row in data):
    raise RuntimeError("Saved Bingo category changed identity; nothing deleted")
   if matches:
    expected={"chat":(ONYX_CHAT,ONYX_TOPIC),"board":(ONYX_BOARD,ONYX_TOPIC),"review":(ONYX_REVIEW,ONYX_REVIEW_TOPIC)}
    children=[row for row in data if str(row.get("parent_id"))==str(cid)]
    known={self.ids[k]:identity for k,identity in expected.items() if self.ids.get(k)}
    for row in children:
     identity=known.get(int(row["id"]))
     if not identity or row.get("type")!=0 or (row.get("name"),row.get("topic"))!=identity:
      raise RuntimeError("Unexpected Bingo child; nothing deleted")
    for row in data:
     ident=int(row["id"])
     if ident in known and str(row.get("parent_id"))!=str(cid):
      raise RuntimeError("Saved Bingo channel moved; nothing deleted")
    targets=[]
    for row in children:
     ch=await bot.fetch_channel(int(row["id"]))
     if not isinstance(ch,discord.TextChannel) or ch.guild.id!=guild.id or ch.category_id!=cid or not ch.permissions_for(guild.me).manage_channels:
      raise RuntimeError("Bingo child identity or permission mismatch")
     targets.append(ch)
    cat=await bot.fetch_channel(cid)
    if not isinstance(cat,discord.CategoryChannel) or cat.guild.id!=guild.id or cat.name!=ONYX_CATEGORY or not cat.permissions_for(guild.me).manage_channels:
     raise RuntimeError("Bingo category identity or permission mismatch")
    for ch in targets:
     await ch.delete(reason="Requested temporary removal of Bingo 2027 demo")
    remaining=await guild._state.http.get_all_guild_channels(guild.id)
    if any(str(row.get("parent_id"))==str(cid) for row in remaining):
     raise RuntimeError("Bingo still has child channels; category retained")
    await cat.delete(reason="Requested temporary removal of Bingo 2027 demo")
   final=await guild._state.http.get_all_guild_channels(guild.id)
   saved={self.ids[k] for k in ("category","chat","board","review") if self.ids.get(k)}
   if category_rows(final) or any(int(row["id"]) in saved for row in final):
    raise RuntimeError("Bingo category removal not verified")
   if self.ids.get("onyx_offline_clean_v2") and not saved:return
   async with store.lock:
    await store.conn.execute("DELETE FROM onyx_review_delivery")
    await store.conn.execute("DELETE FROM bingo_test_onyx_claims")
    await store.conn.execute("DELETE FROM bingo_test_onyx_meta")
    await store.conn.execute("CREATE TABLE IF NOT EXISTS bingo_category_hidden_permissions (channel_id INTEGER PRIMARY KEY, overwrites TEXT NOT NULL)")
    await store.conn.execute("DELETE FROM bingo_category_hidden_permissions")
    await store.conn.executemany("INSERT INTO bingo_test_onyx_meta VALUES (?,?)",[("onyx_offline_clean_v2",1),("onyx_interactive_test_round_v1",1)])
    await store.conn.commit()
   self.ids={"onyx_offline_clean_v2":1,"onyx_interactive_test_round_v1":1}
   logging.info("Bingo 2027 category deleted and verified; demo claims reset; template and registrations retained")
 async def provision(self):
  if not BINGO_ONLINE:return
  async with self.lock:
   guild=bot.get_guild(NOVUS_GUILD_ID)
   if not guild or not guild.me or not guild.me.guild_permissions.manage_channels:
    logging.warning("Team Onyx sandbox blocked: Manage Channels unavailable");return
   cat=guild.get_channel(self.ids.get("category",0))
   if cat is None:
    candidates=[c for c in guild.categories if c.name==ONYX_CATEGORY]
    if len(candidates)>1:raise RuntimeError("Ambiguous Bingo category")
    if candidates:
     cat=candidates[0]
     if not self.safe(cat):raise RuntimeError("Existing Bingo category permissions not recognized")
    else:cat=await guild.create_category(ONYX_CATEGORY,overwrites=self.overwrites(guild),position=0,reason="Requested Team Onyx staff sandbox")
    await self.save("category",cat.id)
   cat=await bot.fetch_channel(cat.id)
   if not isinstance(cat,discord.CategoryChannel) or cat.name!=ONYX_CATEGORY or not self.safe(cat):raise RuntimeError("Unexpected Bingo category permissions")
   if guild.categories and guild.categories[0].id!=cat.id:await cat.move(beginning=True,reason="Position Bingo 2027 at top")
   for key,name in (("chat",ONYX_CHAT),("board",ONYX_BOARD)):
    ch=guild.get_channel(self.ids.get(key,0))
    if ch is None:
     candidates=[c for c in cat.text_channels if c.name==name and c.topic==ONYX_TOPIC]
     if len(candidates)>1:raise RuntimeError("Duplicate test channel")
     if candidates:ch=candidates[0]
     else:ch=await guild.create_text_channel(name,category=cat,topic=ONYX_TOPIC,overwrites=self.overwrites(guild,key=="board"),reason="Requested Team Onyx sandbox")
     await self.save(key,ch.id)
    ch=await bot.fetch_channel(ch.id)
    if not isinstance(ch,discord.TextChannel) or ch.guild.id!=guild.id or ch.name!=name or ch.category_id!=cat.id or ch.topic!=ONYX_TOPIC:raise RuntimeError("Unexpected sandbox channel identity")
    event=guild.get_role(ONYX_EVENT_COORDINATOR_ID)
    if not event or event.name!="Event Coordinator":raise RuntimeError("Unexpected Event Coordinator role")
    if not self.safe(ch):
     if not self.safe(ch,legacy=True):raise RuntimeError("Unexpected sandbox channel permissions")
     await ch.set_permissions(event,overwrite=self.overwrites(guild,key=="board")[event],reason="Requested Event Coordinator access to Team Onyx sandbox")
     ch=await bot.fetch_channel(ch.id)
    effective=ch.permissions_for(event)
    if not self.safe(ch) or not effective.view_channel or not effective.read_message_history or effective.send_messages!=(key=="chat"):raise RuntimeError("Event Coordinator sandbox permissions readback failed")
    logging.info("Event Coordinator Onyx access verified channel=%s id=%s send_messages=%s",ch.name,ch.id,effective.send_messages)
   try:await self.provision_review(guild,cat)
   except Exception:logging.exception("Onyx review channel provisioning failed; board remains available")
   logging.info("Team Onyx private channels verified category=%s chat=%s board=%s",cat.id,self.ids["chat"],self.ids["board"])
   # Use the exact original only if its known checksum is present; never invent artwork.
   try:
    from novus_config import COUNCIL_CHAT_ID
    council=await bot.fetch_channel(COUNCIL_CHAT_ID)
    async for msg in council.history(limit=150):
     if msg.author.bot or not self.staff(msg.author):continue
     for att in msg.attachments:
      if att.width!=1536 or att.height not in (864,865) or not 100000<=att.size<=3000000:continue
      data=await att.read()
      if hashlib.sha256(data).hexdigest()=="8d5de91231f06811cde80c1d1142772ce87b25f8ec2089b01b10ce3c8db94a27":self.art=data;break
     if self.art:break
   except discord.HTTPException:pass
   await self.load_team_roster(guild)
   if BINGO_DEMO_ACTIVITY and self.ids.get("review"):
    await self.seed_demo_proofs()
    await self.reset_test_round()
   elif not self.ids.get("onyx_interactive_test_round_v1"):
    await self.save("onyx_interactive_test_round_v1",1)
   await self.refresh()
   if self.ids.get("review"):
    for row in await store.all("SELECT id FROM bingo_test_onyx_claims ORDER BY id"):
     try:await self.sync_review_card(row["id"])
     except Exception:logging.exception("Onyx proof review card recovery failed claim=%s",row["id"])
   if BINGO_DEMO_ACTIVITY:
    try:await self.backfill_first_progress()
    except Exception:logging.exception("Onyx first proof announcement recovery failed")
    try:await self.post_event_examples()
    except Exception:logging.exception("Onyx demo announcements failed; sandbox remains available")
   logging.info("Team Onyx sandbox ready category=%s chat=%s board=%s original_art=%s",cat.id,self.ids["chat"],self.ids["board"],bool(self.art))
   # Only the most recent pre-feature rejection is backfilled, once.
   if self.ids.get("review"):
    if not self.ids.get("onyx_reject_backfill_v1"):
     async with store.lock:
      await store.conn.execute("""INSERT OR IGNORE INTO onyx_review_delivery(claim,status,progress,card_done,board_done)
       SELECT id,'rejected',0,0,0 FROM bingo_test_onyx_claims WHERE status='rejected' ORDER BY id DESC LIMIT 1""")
      await store.conn.commit()
     await self.save("onyx_reject_backfill_v1",1)
    self.start_review_delivery()
   if BINGO_DEMO_ACTIVITY and self.ids.get("review") and (self.drop_task is None or self.drop_task.done()):
    self.drop_task=asyncio.create_task(self.daily_drops(),name="onyx-daily-drop-simulation")
 async def backfill_first_progress(self):
  # One requested announcement for the already approved first sandbox proof.
  key="onyx_progress_claim_1"
  if self.ids.get(key):return
  row=await store.one("SELECT id,tile,member,status FROM bingo_test_onyx_claims WHERE id=1")
  if not row or row["status"]!="approved" or row["tile"]!=16:return
  ch=await bot.fetch_channel(self.ids["chat"])
  if not isinstance(ch,discord.TextChannel) or ch.guild.id!=NOVUS_GUILD_ID or ch.category_id!=self.ids.get("category") or ch.name!=ONYX_CHAT or ch.topic!=ONYX_TOPIC or not self.safe(ch):
   raise RuntimeError("Unsafe Onyx backfill destination")
  line=f"{check()} <@{row['member']}> claimed **1/3** of **Tile 16 | Muspah's Revenge**."
  async for old in ch.history(limit=100):
   if old.author.id==bot.user.id and old.content==line:
    await self.save(key,old.id)
    logging.info("Onyx first progress announcement already present message=%s",old.id)
    return
  msg=await ch.send(line,allowed_mentions=discord.AllowedMentions.none())
  await self.save(key,msg.id)
  confirmed=await ch.fetch_message(msg.id)
  if confirmed.author.id!=bot.user.id or confirmed.content!=line:raise RuntimeError("Onyx first progress announcement readback failed")
  logging.info("Onyx first progress announcement verified claim=1 message=%s",msg.id)
 async def provision_review(self,guild,cat):
  async def text_channels():
   # Discord returns a newer channel type unsupported by this discord.py
   # release; filter the API response to this category's known text type.
   data=await guild._state.http.get_all_guild_channels(guild.id)
   return [c for c in data if c.get("type")==0 and str(c.get("parent_id"))==str(cat.id)]
  channels=await text_channels()
  candidates=[c for c in channels if c.get("name")==ONYX_REVIEW]
  if len(candidates)>1:raise RuntimeError("Duplicate Bingo review channels")
  if self.ids.get("review"):
   try:ch=await bot.fetch_channel(self.ids["review"])
   except discord.NotFound:ch=None
  else:ch=None
  if ch is None:
   if candidates:ch=await bot.fetch_channel(int(candidates[0]["id"]))
   else:ch=await guild.create_text_channel(ONYX_REVIEW,category=cat,topic=ONYX_REVIEW_TOPIC,overwrites=self.overwrites(guild,True),reason="Requested staff-only Bingo review queue")
  if not self.review_channel_safe(ch):raise RuntimeError("Unexpected Bingo review channel identity or permissions")
  await self.save("review",ch.id)
  board=await bot.fetch_channel(self.ids["board"])
  def ordered(items):
   return [int(c["id"]) for c in sorted(items,key=lambda c:(c["position"],int(c["id"])))]
  ids=ordered(await text_channels())
  if ids.index(ch.id)+1!=ids.index(board.id):
   await ch.move(before=board,reason="Place Bingo review immediately above the board")
  ids=ordered(await text_channels())
  check_channel=await bot.fetch_channel(ch.id)
  if not self.review_channel_safe(check_channel) or ids.index(ch.id)+1!=ids.index(board.id):raise RuntimeError("Bingo review channel readback failed")
  logging.info("Bingo review channel verified id=%s above_board=%s",ch.id,board.id)
 def review_channel_safe(self,ch):
  return isinstance(ch,discord.TextChannel) and ch.guild.id==NOVUS_GUILD_ID and ch.category_id==self.ids.get("category") and ch.name==ONYX_REVIEW and ch.topic==ONYX_REVIEW_TOPIC and self.safe(ch)
 async def load_team_roster(self,guild):
  from novus_config import STAFF_IDS
  members=[m async for m in guild.fetch_members(limit=None)]
  bot_names={"novus apex","novus raider","novus sync"}
  bots={m.name.casefold():m for m in members if m.bot and m.name.casefold() in bot_names}
  if set(bots)!=bot_names:raise RuntimeError("Missing Novus test team bot account")
  human=[m for m in members if not m.bot and (m.id==guild.owner_id or any(r.id in STAFF_IDS or r.id==ONYX_EVENT_COORDINATOR_ID for r in m.roles))]
  human.sort(key=lambda m:(-m.top_role.position,m.display_name.casefold(),m.id))
  self.roster=[(m.id,m.display_name) for m in human]+[(bots[n].id,bots[n].name) for n in ("novus apex","novus raider","novus sync")]
  self.test_bot_ids={m.name.casefold():m.id for m in bots.values()}
  logging.info("Onyx test roster verified staff=%s bots=%s total=%s",len(human),len(bots),len(self.roster))
 async def reset_test_round(self):
  key="onyx_interactive_test_round_v1"
  if self.ids.get(key):return
  async with store.lock:
   await store.conn.execute("UPDATE bingo_test_onyx_claims SET status='pending',reviewer=NULL")
   for name,member in self.test_bot_ids.items():
    await store.conn.execute("UPDATE bingo_test_onyx_claims SET member=? WHERE is_demo=1 AND lower(display)=?",(member,name))
   await store.conn.execute("INSERT OR REPLACE INTO bingo_test_onyx_meta VALUES (?,?)",(key,1))
   await store.conn.commit()
  self.ids[key]=1
  logging.info("Onyx sandbox reset verified: all existing test claims pending; mock proofs now count toward sandbox only")
 async def item_sprite(self,item):
  if not item:return None
  if item in self.sprite_cache:return self.sprite_cache[item]
  from urllib.parse import quote
  url="https://oldschool.runescape.wiki/images/"+quote(item.replace(" ","_")+".png",safe="")
  try:
   async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8),headers={"User-Agent":"NovusApex/1.0 (private Discord event test; OSRS Wiki item art)"}) as session:
    async with session.get(url) as response:
     if response.status!=200:return None
     data=await response.read()
     if len(data)>300000:return None
   from PIL import Image
   with Image.open(BytesIO(data)) as im:
    im.verify()
   self.sprite_cache[item]=data
   return data
  except Exception:logging.info("Onyx item sprite unavailable item=%s",item);return None
 def drop_spec(self,tile,unit):
  # Each proof is one unit in the existing sandbox scoring model.
  options={
   1:[("Crystal tool seed","Zalcano")],
   2:[("100 raid completions","Raid marathon")],
   3:[("Echo crystal","Colosseum"),("Tonalztics of ralos","Colosseum"),("Sunfire fanatic helm","Colosseum")],
   4:[("Sub-27:00 Colosseum clear","Sol Heredit")],
   5:[("Voidwaker blade","Calvar'ion"),("Voidwaker hilt","Artio"),("Voidwaker gem","Spindel")],
   6:[("Berserker ring","Dagannoth Rex"),("Seers ring","Dagannoth Prime"),("Archers ring","Dagannoth Supreme")],
   7:[("Left route clear","The Final Awakening"),("Right route clear","The Final Awakening")],
   8:[("Perfect Maggot King kill","Maggot King")],
   9:[("Armadyl crossbow","Commander Zilyana")],
   10:[("Oathplate chest","Yama")],
   11:[("Broken dragon hook","Sailing")],
   12:[("Awakener's orb","Vardorvis"),("Awakener's orb","Duke Sucellus"),("Awakener's orb","The Leviathan"),("Awakener's orb","The Whisperer")],
   13:[("Sub-90:00 Inferno clear","TzKal-Zuk")],
   14:[("Bandos hilt","General Graardor")],
   15:[("450+ expert raid completion","Tombs of Amascut")],
   16:[("Venator shard","Phantom Muspah")],
   17:[("10 high gambles","Barbarian Assault")],
   18:[("Deathless team clear","The Final Awakening")],
   19:[("20 Phosani kills","Phosani's Nightmare")],
   20:[("Tormented synapse","Tormented demon"),("Burning claw","Tormented demon")],
   21:[("Solo sigil contract completion","Yama")],
   22:[("Three kings within 9 seconds","Dagannoth Kings")],
   23:[("Dexterous prayer scroll","Chambers of Xeric"),("Arcane prayer scroll","Chambers of Xeric"),("Dragon hunter crossbow","Chambers of Xeric"),("Twisted buckler","Chambers of Xeric")],
   24:[("Blood moon chestplate","Moons of Peril"),("Eclipse moon tassets","Moons of Peril"),("Dual macuahuitl","Moons of Peril")],
   25:[("10 Wintertodt kills","Wintertodt")],
   26:[("Awakened Vardorvis clear","Vardorvis"),("Awakened Leviathan clear","The Leviathan")],
   27:[("Dexterous prayer scroll","Chambers of Xeric"),("Avernic defender hilt","Theatre of Blood"),("Lightbearer","Tombs of Amascut"),("Eye of Ayak","The Final Awakening")],
   28:[("Eye of Ayak","Doom of Mokhaiotl")],
   29:[("Torva full helm (damaged)","Nex"),("Zaryte vambraces","Nex")],
   30:[("Fire crown","Branda"),("Ice crown","Eldric")],
   31:[("Sub-26:30 Fight Caves clear","TzTok-Jad")],
   32:[("5 kills at 7 bosses","Boss ladder")],
   33:[("Tanzanite fang","Zulrah"),("Magic fang","Zulrah")],
   34:[("Delve 12 completion","Doom of Mokhaiotl")],
   35:[("Ultor vestige","Vardorvis"),("Bellator vestige","The Whisperer")],
   36:[("Inquisitor's mace","The Nightmare")]
  }
  choices=options[tile];return choices[unit%len(choices)]
 async def make_drop_proof(self,item,source,actor,sequence):
  from PIL import Image,ImageDraw,ImageFont
  art=await self.item_sprite(item)
  im=Image.new("RGB",(900,430),"#171813");d=ImageDraw.Draw(im)
  def f(n,b=False):return ImageFont.truetype("DejaVuSans-Bold.ttf" if b else "DejaVuSans.ttf",n)
  # RuneLite-inspired inventory and loot notification, not a captured client screenshot.
  d.rectangle((12,12,888,418),fill="#24251e",outline="#7b6a48",width=3)
  d.rectangle((25,25,875,75),fill="#3e3424",outline="#8d7953",width=2)
  d.text((42,38),"Collection log / Loot tracker",font=f(21,True),fill="#e9c78a")
  d.rounded_rectangle((25,90,285,292),radius=5,fill="#342c21",outline="#806b47",width=2)
  for y in range(101,275,43):
   for x in range(39,267,54):d.rectangle((x,y,x+45,y+34),fill="#423729",outline="#5f5139")
  if art:
   icon=Image.open(BytesIO(art)).convert("RGBA");icon.thumbnail((36,32),Image.Resampling.NEAREST)
   im.paste(icon,(43,104),icon)
   icon=Image.open(BytesIO(art)).convert("RGBA")
   icon=icon.resize((min(icon.width*3,150),min(icon.height*3,150)),Image.Resampling.NEAREST)
   im.paste(icon,(310,106),icon)
  d.text((480,111),item,font=f(25,True),fill="#f9d875")
  d.text((480,154),source,font=f(19),fill="#dbd2bb")
  d.text((480,194),actor,font=f(21,True),fill="#b7e6a2")
  d.rectangle((25,310,875,404),fill="#c6b38b",outline="#89714c",width=2)
  d.text((41,325),f"{source} | activity #{sequence}",font=f(19),fill="#34291c")
  d.text((41,358),item,font=f(23,True),fill="#802719")
  out=BytesIO();im.save(out,format="PNG");return out.getvalue()
 async def daily_drops(self):
  from zoneinfo import ZoneInfo
  from collections import Counter
  import random
  logging.info("Onyx simulated drops active 06:00-23:00 ET; staff approval required")
  while not bot.is_closed():
   try:
    now_et=datetime.now(ZoneInfo("America/New_York"));today=now_et.date().isoformat()
    minute=now_et.hour*60+now_et.minute
    if 360<=minute<1380 and not self.ids.get("onyx_drop_day_"+today):
     # Six staggered opportunities, two per bot, using the existing daily
     # claim keys so redeployments cannot duplicate previously queued proofs.
     rng=random.Random("onyx-drop-times:"+today)
     times=[360+slot*170+rng.randrange(0,110) for slot in range(6)]
     async with self.lock:
      ch=await bot.fetch_channel(self.ids["review"])
      if not self.review_channel_safe(ch):raise RuntimeError("Unsafe daily drop destination")
      rows=await store.all("SELECT id,tile,status,sha,display FROM bingo_test_onyx_claims")
      approved=Counter(r["tile"] for r in rows if r["status"]=="approved")
      pending=Counter(r["tile"] for r in rows if r["status"]=="pending")
      if all(approved[k]>=ONYX_UNITS.get(k,1) for k in range(1,37)):
       logging.info("Onyx daily drops stopped: all 36 tiles secured")
       return
      actors=("Novus Apex","Novus Raider","Novus Sync")
      for slot,scheduled in enumerate(times):
       if not scheduled<=minute<scheduled+55:continue
       digest=hashlib.sha256(f"onyx-daily-v1:{today}:{slot}".encode()).hexdigest()
       if await store.one("SELECT id FROM bingo_test_onyx_claims WHERE sha=?",(digest,)):continue
       choices=[k for k in range(1,37) if approved[k]+pending[k]<ONYX_UNITS.get(k,1)]
       if not choices or sum(pending.values())>=30:break
       tile=random.Random(f"onyx:{today}:{slot}").choice(choices);actor=actors[slot%3];unit=approved[tile]+pending[tile]
       item,source=self.drop_spec(tile,unit)
       proof=await self.make_drop_proof(item,source,actor,len(rows)+slot+1)
       current=datetime.now(ZoneInfo("America/New_York"))
       if current.date().isoformat()!=today or not 6<=current.hour<23:break
       async with store.lock:
        cur=await store.conn.execute("INSERT OR IGNORE INTO bingo_test_onyx_claims(tile,member,display,note,sha,proof,is_demo) VALUES (?,?,?,?,?,?,1)",(tile,self.test_bot_ids[actor.casefold()],actor,f"{item} | {source}",digest,proof))
        claim=cur.lastrowid;inserted=cur.rowcount
        await store.conn.commit()
       if inserted:
        pending[tile]+=1
        await self.sync_review_card(claim)
        await self.refresh()
        logging.info("Onyx simulated proof queued actor=%s claim=%s tile=%s",actor,claim,tile)
       break
   except asyncio.CancelledError:raise
   except Exception:logging.exception("Onyx daily drop cycle failed; retry scheduled")
   await asyncio.sleep(120)
 async def seed_demo_proofs(self):
  # Synthetic samples count only toward this isolated interactive sandbox.
  ch=await bot.fetch_channel(self.ids["review"])
  if not self.review_channel_safe(ch):raise RuntimeError("Unsafe demo review destination")
  examples=((16,"Novus Apex","Venator shard","Phantom Muspah",512,True),(28,"Novus Raider","Eye of Ayak","Doom of Mokhaiotl",87,True),(5,"Novus Sync","Voidwaker blade","Calvar'ion",124,False))
  from PIL import Image,ImageDraw,ImageFont
  for tile,actor,item,boss,kc,clear in examples:
   digest=hashlib.sha256(("onyx-review-demo-v1:"+actor).encode()).hexdigest()
   if await store.one("SELECT id FROM bingo_test_onyx_claims WHERE tile=? AND sha=?",(tile,digest)):continue
   im=Image.new("RGB",(1060,620),"#171d19");d=ImageDraw.Draw(im)
   def font(n,b=False):return ImageFont.truetype("DejaVuSans-Bold.ttf" if b else "DejaVuSans.ttf",n)
   d.rectangle((15,15,1045,605),outline="#796949",width=3)
   d.rectangle((30,32,1030,90),fill="#3b2f1f")
   d.text((52,50),"MOCK OSRS PROOF  |  NOT A REAL DROP",font=font(25,True),fill="#f6d58b")
   for x in range(34,710,62):
    for y in range(105,430,45):
     shade=(47+(x+y)%22,53+(x*3+y)%17,40+(x+y*2)%19)
     d.rectangle((x,y,x+59,y+42),fill=shade,outline="#282b22")
   d.ellipse((265,148,493,376),outline="#6e7657",width=9)
   d.polygon([(348,218),(378,194),(408,218),(420,285),(396,306),(390,354),(365,354),(357,304),(337,280)],fill="#b4adb0",outline="#2b251e",width=4)
   d.line((406,250,457,185),fill="#d4a95a",width=8)
   d.rectangle((731,105,1029,424),fill="#483b2b",outline="#978569",width=3)
   for j in range(28):
    x=745+(j%4)*69;y=117+(j//4)*42
    d.rectangle((x,y,x+58,y+35),fill="#302a20",outline="#756143")
   if clear:
    d.polygon([(760,132),(775,120),(790,132),(775,153)],fill="#a3d7e1",outline="#eee4b6")
   d.rectangle((34,440,1029,580),fill="#c3ad7e",outline="#6b5431",width=3)
   d.text((52,454),f"{boss} kill count: {kc}" if clear else "Kill count: 124",font=font(21),fill="#22251d")
   d.text((52,487),f"Valuable drop: {item}" if clear else "Drop notification cropped / item not visible",font=font(23,True),fill="#762619")
   d.text((52,532),f"{actor}  |  Synthetic test screenshot",font=font(19),fill="#433524")
   out=BytesIO();im.save(out,format="PNG")
   note=f"Mock submission: {item} from {boss}." if clear else f"Mock submission: alleged {item}; intentionally incomplete evidence."
   async with store.lock:
    await store.conn.execute("INSERT OR IGNORE INTO bingo_test_onyx_claims(tile,member,display,note,sha,proof,is_demo) VALUES (?,?,?,?,?,?,1)",(tile,self.test_bot_ids[actor.casefold()],actor,note,digest,out.getvalue()))
    await store.conn.commit()
  logging.info("Onyx mock proofs seeded for interactive sandbox progress")
 async def sync_review_card(self,claim):
  row=await store.one("SELECT * FROM bingo_test_onyx_claims WHERE id=?",(claim,))
  if not row:return
  ch=await bot.fetch_channel(self.ids["review"])
  if not self.review_channel_safe(ch):raise RuntimeError("Unsafe Bingo review destination")
  legacy_tag=f"Novus Apex | Onyx test proof #{claim}"
  tag=f"Team Onyx | {row['display']} Proof #{claim:02}"
  key=f"review_claim_{claim}"
  msg=None
  if self.ids.get(key):
   try:msg=await ch.fetch_message(self.ids[key])
   except discord.NotFound:pass
  def owned(m):return m.author.id==bot.user.id and any(e.footer.text in (tag,legacy_tag) for e in m.embeds)
  if msg and not owned(msg):raise RuntimeError("Unexpected review message identity")
  if msg is None:
   async for old in ch.history(limit=200):
    if owned(old):msg=old;break
  status=row["status"];mock=bool(row["is_demo"])
  name,objective,points,_=ONYX_TILES[row["tile"]-1]
  status_text={"pending":"Pending Review","approved":"Approved","rejected":"Rejected"}[status]
  actor=discord.utils.escape_markdown(row["display"])
  note=row["note"]
  item,source=self.drop_spec(row["tile"],0)
  if " | " in note:item,source=note.split(" | ",1)
  elif mock:
   if row["tile"]==5:item,source="Voidwaker blade","Calvar'ion"
  else:item=note;source=""
  e=discord.Embed(title=f"Bingo 2027 | {status_text}",description=f"**{bingo_team_icon(ch.guild,'Onyx')} Team Onyx | {actor}**\n\n**Tile {row['tile']:02} | {name} · {points} pts**\n*{objective}*\n\n**{discord.utils.escape_markdown(item)}**"+(f"\n{discord.utils.escape_markdown(source)}" if source else ""),color={"pending":0xF5C842,"approved":0x36D879,"rejected":0xDA373C}[status])
  if mock and len(item)<85 and (item in self.sprite_cache or (status=="pending" and await self.item_sprite(item))):
   from urllib.parse import quote
   e.set_thumbnail(url="https://oldschool.runescape.wiki/images/"+quote(item.replace(" ","_")+".png",safe=""))
  if row["reviewer"]:e.add_field(name="Reviewed by",value=f"<@{row['reviewer']}>",inline=False)
  if status=="rejected" and row["rejection_reason"]:
   e.add_field(name="Reason",value=discord.utils.escape_mentions(row["rejection_reason"])[:900],inline=False)
  e.set_footer(text=tag)
  view=None
  if status=="pending":
   view=OnyxClaimReviewView(claim)
  filename="mock-proof.png" if mock else "test-proof.png"
  e.set_image(url="attachment://"+filename)
  proof_file=discord.File(BytesIO(row["proof"]),filename=filename)
  if msg:
   await msg.edit(embed=e,attachments=[proof_file],view=view,allowed_mentions=discord.AllowedMentions.none())
  else:
   msg=await ch.send(embed=e,file=proof_file,view=view,allowed_mentions=discord.AllowedMentions.none())
  await self.save(key,msg.id)
  verified=await ch.fetch_message(msg.id)
  controls={getattr(c,"custom_id",None) for action_row in verified.components for c in getattr(action_row,"children",[])}
  expected={f"onyx:review:{claim}:{action}" for action in ("approve","reject","reallocate")} if status=="pending" else set()
  image_ok=any(emb.footer.text==tag and bool(emb.image.url) and emb.title==e.title and emb.description==e.description for emb in verified.embeds)
  if not owned(verified) or not image_ok or controls!=expected:
   logging.error("Onyx review readback details claim=%s message=%s owned=%s attachments=%s controls=%s expected=%s footer=%s",claim,msg.id,owned(verified),len(verified.attachments),controls,expected,[e.footer.text for e in verified.embeds])
   raise RuntimeError("Bingo proof review message readback failed")
  logging.info("Onyx review card verified claim=%s status=%s demo=%s message=%s",claim,status,mock,msg.id)
 async def post_event_examples(self):
  """One-time, staff-only examples; never insert claims or update event totals."""
  chat=await bot.fetch_channel(self.ids["chat"])
  board=await bot.fetch_channel(self.ids["board"])
  if not all(isinstance(ch,discord.TextChannel) and ch.category_id==self.ids["category"] and ch.topic==ONYX_TOPIC and self.safe(ch) for ch in (chat,board)):
   raise RuntimeError("Unsafe Onyx demo destination")
  def example(title,description,color,fields=()):
   e=discord.Embed(title="NOVUS | "+title,description=description,color=color)
   for name,value,inline in fields:e.add_field(name=name,value=value,inline=inline)
   return e
  async def post_once(ch,key,e):
   tag="Novus Apex | Team Onyx · DEMO | "+key
   e.set_footer(text=tag)
   dbkey="example_v1_"+key
   if self.ids.get(dbkey):return
   existing=None
   async for msg in ch.history(limit=100):
    if msg.author.id==bot.user.id and any(item.footer.text==tag for item in msg.embeds):
     existing=msg;break
   if existing is None:existing=await ch.send(embed=e,allowed_mentions=discord.AllowedMentions.none())
   check=await ch.fetch_message(existing.id)
   if check.author.id!=bot.user.id or not any(item.footer.text==tag for item in check.embeds):raise RuntimeError("Demo announcement readback failed")
   await self.save(dbkey,check.id)
   logging.info("Onyx event example verified key=%s channel=%s message=%s",key,ch.id,check.id)
  examples=[
   ("secured",example("Tile Secured","**28 | Doom's Treasure**\nTeam Onyx obtained an Eye of Ayak from Doom!",0x36D879,[
    ("Points earned","+25 pts",True),("Contributor","xAffluence",True),("Board progress","5 / 36 secured · 145 board points",False)])),
   ("partial",example("Tile Progress","**05 | The Voidwaker Hunt**\nA new component has been secured.",0xF5C842,[
    ("Components",f"{check()} Blade\n{check()} Hilt\n○ Gem",True),("Progress","2 / 3",True),("Illustrative partial credit","+5 this drop · 10 / 15 component points\n20 completion bonus still available",False),("Contributors","Milk on Ice · Regera",False)])),
   ("bounty",example("Daily Bounty Reveal","**EXAMPLE ONLY | The Midnight Hunt**\nObtain three qualifying boss drops from three different bosses after this fictional reveal.",GOLD,[
    ("Reward","12 bonus points (example)",True),("Status","Open · closes after 24h in this example",True),("Proof","Show the drop, account and event timestamp. This is not an actual secret bounty.",False)])),
   ("review_pending",example("Proof Pending Review","**Sample claim #001 | 16 · Muspah's Revenge**\nAeroByte submitted a Venator shard claim.",0xF5C842,[
    ("Proof","Illustrative screenshot submission; no real file attached.",False),("Staff workflow","Open Review Queue on the board to inspect real sandbox proofs and approve or reject them.",False)])),
   ("review_approved",example("Proof Approved","**Sample claim #001 | Muspah's Revenge**\nThe submitted Venator shard was accepted.",0x36D879,[
    ("Progress","1 / 3 shards",True),("Contributor","AeroByte",True),("Result","Illustration only. No claim or score was recorded.",False)])),
   ("review_rejected",example("Proof Needs Correction","**Sample claim #002 | Crystal Clear**\nThe screenshot does not clearly identify the drop source.",0xDA373C,[
    ("Next step","Resubmit a screenshot showing the drop, account and required event proof.",False),("Result","No points awarded.",True)])),
   ("jackpot",example("Megarare Jackpot","**A hypothetical megarare drop!**\nTeam Onyx has hit the jackpot in this example.",GOLD,[
    ("Example reward","+50 bonus points",True),("Contributor","Milk on Ice",True),("Verification","A qualifying raid drop and event proof would be required.",False)])),
   ("bingo",example("BINGO!","**Hypothetical future milestone**\nTeam Onyx has completed a full row of six tiles in this separate scenario.",0x36D879,[
    ("Example reward","+20 bonus points",True),("Note","Not yet earned on the current five-tile demo board.",False)])),

  ]
  for key,e in examples:await post_once(chat,key,e)
  # Remove only the previously published, bot-owned standings example.
  standings_id=self.ids.get("example_v1_standings")
  if standings_id:
   try:old=await chat.fetch_message(standings_id)
   except discord.NotFound:old=None
   if old:
    if old.author.id!=bot.user.id or not any(e.footer.text=="Novus Apex | Team Onyx · DEMO | standings" for e in old.embeds):
     raise RuntimeError("Unexpected standings message identity")
    await old.delete()
    logging.info("Onyx example standings removed message=%s",standings_id)


 async def refresh(self):
  from collections import Counter
  ch=await bot.fetch_channel(self.ids["board"])
  if not isinstance(ch,discord.TextChannel) or not self.safe(ch):raise RuntimeError("Unsafe board")
  rows=await store.all("SELECT id,tile,member,display,status,note FROM bingo_test_onyx_claims WHERE is_demo=0 ORDER BY id")
  scoring,_=v4_board_snapshot(rows)
  counts=Counter({k:v[2] for k,v in scoring.items() if v[2]})
  complete={k for k,v in scoring.items() if v[1]}
  pending=({r["tile"] for r in rows if r["status"]=="pending"}|set(counts))-complete
  demo=BINGO_DEMO_ACTIVITY and not rows and not self.ids.get("onyx_interactive_test_round_v1")
  if not self.roster:await self.load_team_roster(ch.guild)
  roster=self.roster
  if demo:
   art,scores,bonus=await asyncio.to_thread(onyx_render_demo_panels,roster)
   ext="gif"
  else:
   art=await asyncio.to_thread(render_onyx_fallback,complete,pending,counts,False,scoring)
   scores=await asyncio.to_thread(onyx_rank_image,rows,roster,False)
   bonus_values=v4_bonus_scores(len(complete))
   items=[(name,f"{len(complete)} secured tiles" if name=="Novus Milestone" else "Awaiting event evidence",points) for name,points in bonus_values.items()]
   bonus=await asyncio.to_thread(onyx_bonus_image,items,sum(v[0] for v in scoring.values()),False)
   ext="png"
  board_name=f"onyx_board.{ext}";rank_name=f"onyx_contributions.{ext}";bonus_name=f"onyx_bonus_objectives.{ext}"
  def owned(m,name):
   return m.author.id==bot.user.id and any(a.filename in (name+".png",name+".gif") for a in m.attachments)
  # One-time regrouping: post the three panels consecutively, then retire
  # only the previous bot-owned graphics after all replacements are verified.
  regroup="onyx_consecutive_panels_v1"
  if not self.ids.get(regroup):
   specs=(("panel","onyx_board",board_name,art),("contributions","onyx_contributions",rank_name,scores),("example_v1_bonus_panel","onyx_bonus_objectives",bonus_name,bonus))
   anchor_key=regroup+"_anchor"
   if not self.ids.get(anchor_key):
    latest=[m async for m in ch.history(limit=1)]
    await self.save(anchor_key,latest[0].id if latest else ch.id)
   boundary=self.ids[anchor_key]
   # Reuse staged posts if a redeployment interrupted the migration.
   staged=[m async for m in ch.history(limit=None,after=discord.Object(id=boundary),oldest_first=True)]
   replacements=[]
   for key,kind,filename,data in specs:
    matches=[m for m in staged if owned(m,kind)]
    if len(matches)>1:raise RuntimeError("Ambiguous staged Onyx panel: "+kind)
    view=OnyxPanel(self) if key=="panel" else None
    data.seek(0);file=discord.File(data,filename=filename)
    if matches:
     msg=matches[0]
     await msg.edit(content="",embeds=[],attachments=[file],view=view,allowed_mentions=discord.AllowedMentions.none())
    else:
     msg=await ch.send(file=file,view=view,allowed_mentions=discord.AllowedMentions.none())
    replacements.append(await ch.fetch_message(msg.id))
   expected={"onyx_test:submit:v1","onyx_test:rules:v1","onyx_test:requirements:v1","onyx_test:review:v1","onyx_test:edit_pending:v1"}
   for (key,kind,filename,_),msg in zip(specs,replacements):
    controls={c.custom_id for row in msg.components for c in row.children if getattr(c,"custom_id",None)}
    if not owned(msg,kind) or msg.embeds or len(msg.attachments)!=1 or msg.attachments[0].filename!=filename or controls!=(expected if key=="panel" else set()):
     raise RuntimeError("Regrouped Onyx panel readback failed: "+kind)
   ids=[m.id for m in replacements]
   if ids!=sorted(set(ids)):raise RuntimeError("Regrouped panels out of order")
   span=[m.id async for m in ch.history(limit=None,after=discord.Object(id=ids[0]),before=discord.Object(id=ids[-1]))]
   if span!=[ids[1]]:raise RuntimeError("Unexpected message between regrouped Onyx panels")
   # Save the replacement IDs before deleting the old graphics. A partial
   # cleanup resumes safely from the persisted boundary on the next refresh.
   async with store.lock:
    await store.conn.executemany("INSERT OR REPLACE INTO bingo_test_onyx_meta VALUES (?,?)",[(key,msg.id) for (key,_,_,_),msg in zip(specs,replacements)])
    await store.conn.commit()
   self.ids.update({key:msg.id for (key,_,_,_),msg in zip(specs,replacements)})
   old_panels=[m async for m in ch.history(limit=None,before=discord.Object(id=boundary+1)) if any(owned(m,kind) for _,kind,_,_ in specs)]
   for old in old_panels:
    try:await old.delete()
    except discord.NotFound:pass
   await self.save(regroup,1)
   logging.info("Onyx consecutive panels verified channel=%s board=%s contributions=%s bonus=%s",ch.id,*ids)
   return
  board=None
  if self.ids.get("panel"):
   try:board=await ch.fetch_message(self.ids["panel"])
   except discord.NotFound:pass
   if board and not owned(board,"onyx_board"):raise RuntimeError("Unexpected board identity")
  if board is None:
   async for old in ch.history(limit=50,oldest_first=True):
    if owned(old,"onyx_board"):board=old;break
  boardfile=discord.File(art,filename=board_name)
  if board:
   await board.edit(content="",embeds=[],attachments=[boardfile],view=OnyxPanel(self),allowed_mentions=discord.AllowedMentions.none())
  else:
   board=await ch.send(file=boardfile,view=OnyxPanel(self),allowed_mentions=discord.AllowedMentions.none())
  await self.save("panel",board.id)
  # A separate single-attachment message prevents Discord's media grid cropping.
  leaderboard=None;obsolete=None
  if self.ids.get("contributions"):
   try:leaderboard=await ch.fetch_message(self.ids["contributions"])
   except discord.NotFound:pass
   if leaderboard and (leaderboard.id==board.id or not owned(leaderboard,"onyx_contributions") or leaderboard.components):raise RuntimeError("Unexpected contributions identity")
   if leaderboard and leaderboard.id<board.id:obsolete=leaderboard;leaderboard=None
  if leaderboard is None:
   async for old in ch.history(limit=50,after=board,oldest_first=True):
    if owned(old,"onyx_contributions") and not old.components:leaderboard=old;break
  rankfile=discord.File(scores,filename=rank_name)
  if leaderboard:
   await leaderboard.edit(content="",embeds=[],attachments=[rankfile],allowed_mentions=discord.AllowedMentions.none())
  else:
   leaderboard=await ch.send(file=rankfile,allowed_mentions=discord.AllowedMentions.none())
  await self.save("contributions",leaderboard.id)
  confirmed=await ch.fetch_message(board.id)
  rank_confirmed=await ch.fetch_message(leaderboard.id)
  controls={c.custom_id for row in confirmed.components for c in row.children if getattr(c,"custom_id",None)}
  if controls!={"onyx_test:submit:v1","onyx_test:rules:v1","onyx_test:requirements:v1","onyx_test:review:v1","onyx_test:edit_pending:v1"}:raise RuntimeError("Onyx board control readback mismatch")
  if not (owned(confirmed,"onyx_board") and len(confirmed.attachments)==1 and not confirmed.embeds and confirmed.components and owned(rank_confirmed,"onyx_contributions") and len(rank_confirmed.attachments)==1 and not rank_confirmed.embeds and not rank_confirmed.components and confirmed.id<rank_confirmed.id):raise RuntimeError("Separate panel readback failed")
  if obsolete:
   await obsolete.delete()
  # Refresh the third existing post as well; preserve the board's controls.
  bonus_msg=None
  if self.ids.get("example_v1_bonus_panel"):
   try:bonus_msg=await ch.fetch_message(self.ids["example_v1_bonus_panel"])
   except discord.NotFound:pass
   if bonus_msg and (bonus_msg.id in (board.id,leaderboard.id) or not owned(bonus_msg,"onyx_bonus_objectives")):raise RuntimeError("Unexpected bonus panel identity")
  if bonus_msg is None:
   async for old in ch.history(limit=50,after=leaderboard,oldest_first=True):
    if owned(old,"onyx_bonus_objectives") and not old.components:bonus_msg=old;break
  bonus_file=discord.File(bonus,filename=bonus_name)
  if bonus_msg:await bonus_msg.edit(content="",embeds=[],attachments=[bonus_file],allowed_mentions=discord.AllowedMentions.none())
  else:bonus_msg=await ch.send(file=bonus_file,allowed_mentions=discord.AllowedMentions.none())
  await self.save("example_v1_bonus_panel",bonus_msg.id)
  bonus_check=await ch.fetch_message(bonus_msg.id)
  if not (board.id<leaderboard.id<bonus_check.id and owned(bonus_check,"onyx_bonus_objectives") and not bonus_check.embeds and not bonus_check.components and len(bonus_check.attachments)==1 and confirmed.attachments[0].filename==board_name and rank_confirmed.attachments[0].filename==rank_name and bonus_check.attachments[0].filename==bonus_name):raise RuntimeError("Three panel readback failed")
  logging.info("Team Onyx three panels verified channel=%s board=%s contributions=%s bonus=%s demo=%s format=%s",ch.id,board.id,leaderboard.id,bonus_check.id,demo,ext)
 async def submit(self,i,k,note,att):
  if not self.allowed(i):return await onyx_notice(i,False,"Staff only.")
  await i.response.defer()
  if att.size>2_000_000 or not (att.content_type or "").startswith("image/"):return await onyx_notice(i,True,"Use a test image under 2 MB.")
  data=await att.read()
  if len(data)>2_000_000:return await onyx_notice(i,True,"Image too large.")
  try:v4_parse_claim(k,note)
  except (ValueError,KeyError) as exc:return await onyx_notice(i,True,str(exc)+" See Flip Board for requirements.")
  sha=hashlib.sha256(data).hexdigest()
  async with self.lock:
   duplicate=await store.one("SELECT id,tile,status FROM bingo_test_onyx_claims WHERE sha=? AND is_demo=0 AND status IN ('pending','approved') LIMIT 1",(sha,))
   if duplicate:return await onyx_notice(i,True,f"Proof #{duplicate['id']} is already allocated to Tile {duplicate['tile']:02}. One drop can count toward only one main tile.")
   existing=await store.all("SELECT id,tile,member,display,note,status FROM bingo_test_onyx_claims WHERE tile=? AND is_demo=0",(k,))
   scores,_=v4_board_snapshot(existing)
   if scores[k][1]:return await onyx_notice(i,True,"Tile already secured.")
   if (await store.one("SELECT COUNT(*) AS n FROM bingo_test_onyx_claims WHERE status='pending'"))["n"]>=100:return await onyx_notice(i,True,"Review pending test claims first.")
   async with store.lock:
    cur=await store.conn.execute("INSERT OR IGNORE INTO bingo_test_onyx_claims(tile,member,display,note,sha,proof) VALUES (?,?,?,?,?,?)",(k,i.user.id,i.user.display_name[:50],note,sha,data))
    inserted=cur.rowcount;await store.conn.commit()
   if not inserted:return await onyx_notice(i,True,"Duplicate test proof for this tile.")
   if self.ids.get("review"):
    try:await self.sync_review_card(cur.lastrowid)
    except Exception:logging.exception("Onyx proof queued in database; review card delivery failed")
   await self.refresh()
  # Successful submissions close the modal; the review card is the receipt.
 def start_review_delivery(self):
  if self.review_delivery_task is None or self.review_delivery_task.done():
   self.review_delivery_task=asyncio.create_task(self.deliver_reviews(),name="onyx-review-delivery")

 async def deliver_reviews(self):
  # Durable queue: a saved decision is never undone by Discord/image failures.
  while not bot.is_closed():
   rows=[]
   try:
    async with self.lock:
     rows=await store.all("SELECT * FROM onyx_review_delivery WHERE card_done=0 OR board_done=0 OR announcement_id IS NULL ORDER BY claim")
     if rows:
      for job in rows:
       claim=job["claim"]
       row=await store.one("SELECT * FROM bingo_test_onyx_claims WHERE id=?",(claim,))
       if not row or row["status"]!=job["status"]:
        logging.warning("Onyx delivery obsolete claim=%s",claim)
        async with store.lock:
         await store.conn.execute("DELETE FROM onyx_review_delivery WHERE claim=?",(claim,));await store.conn.commit()
        continue
       if not job["card_done"]:
        try:
         await asyncio.wait_for(self.sync_review_card(claim),timeout=45)
         async with store.lock:
          await store.conn.execute("UPDATE onyx_review_delivery SET card_done=1 WHERE claim=?",(claim,));await store.conn.commit()
        except Exception:logging.exception("Onyx review card pending retry claim=%s",claim)
       if job["announcement_id"] is None:
        try:
         ch=await bot.fetch_channel(self.ids["chat"])
         if not isinstance(ch,discord.TextChannel) or ch.guild.id!=NOVUS_GUILD_ID or ch.category_id!=self.ids.get("category") or ch.name!=ONYX_CHAT or ch.topic!=ONYX_TOPIC or not self.safe(ch):
          raise RuntimeError("Unsafe Onyx team notification destination")
         k=row["tile"];name,_,points,_=ONYX_TILES[k-1];required=ONYX_UNITS.get(k,1)
         tag=f"-# Proof #{claim:02}"
         if row["status"]=="approved":
          scored_rows=await store.all("SELECT id,tile,member,note,status FROM bingo_test_onyx_claims WHERE tile=? AND is_demo=0",(k,))
          scored=v4_board_snapshot(scored_rows)[0][k]
          line=f"{check()} <@{row['member']}>'s proof approved for **Tile {k:02} | {name}**. Current score: **{scored[0]}/{points} pts**."
          if scored[1]:line+=" **Tile secured!**"
         else:
          line=f"❌ <@{row['member']}>'s proof for **Tile {k:02} | {name}** was rejected."
          if row["rejection_reason"]:line+="\n**Reason:** "+discord.utils.escape_mentions(discord.utils.escape_markdown(row["rejection_reason"]))
          line+="\nPlease resubmit corrected proof when ready."
         line+="\n"+tag
         msg=None
         async for old in ch.history(limit=None,after=discord.utils.snowflake_time(self.ids.get(f"review_claim_{claim}",ch.id))):
          if old.author.id==bot.user.id and old.content.endswith("\n"+tag):msg=old;break
         if msg is None:msg=await ch.send(line,allowed_mentions=discord.AllowedMentions.none())
         verified=await ch.fetch_message(msg.id)
         if verified.author.id!=bot.user.id or verified.content!=line:raise RuntimeError("Onyx announcement readback mismatch")
         async with store.lock:
          await store.conn.execute("UPDATE onyx_review_delivery SET announcement_id=? WHERE claim=?",(msg.id,claim));await store.conn.commit()
         logging.info("Onyx review announcement confirmed claim=%s status=%s message=%s",claim,row["status"],msg.id)
        except Exception:logging.exception("Onyx review announcement pending retry claim=%s",claim)
      if any(not job["board_done"] for job in rows):
       try:
        await asyncio.wait_for(self.refresh(),timeout=90)
        async with store.lock:
         await store.conn.executemany("UPDATE onyx_review_delivery SET board_done=1 WHERE claim=?",[(job["claim"],) for job in rows]);await store.conn.commit()
       except Exception:logging.exception("Onyx board refresh pending retry")
   except asyncio.CancelledError:raise
   except Exception:logging.exception("Onyx review delivery retry")
   await asyncio.sleep(10 if rows else 30)

 async def reallocate(self,i,claim,k,note=None,owner_only=False):
  if not (self.allowed(i) if owner_only else self.review_allowed(i)):return await onyx_notice(i,False,"Staff only.")
  await i.response.defer()
  async with self.lock:
   row=await store.one("SELECT * FROM bingo_test_onyx_claims WHERE id=? AND status='pending' AND is_demo=0",(claim,))
   if not row or (owner_only and row["member"]!=i.user.id):return await onyx_notice(i,True,"Only your pending proof can be edited." if owner_only else "Only pending proofs can be reallocated.")
   note=(note or "").strip() or row["note"]
   try:v4_parse_claim(k,note)
   except (ValueError,KeyError) as exc:return await onyx_notice(i,True,str(exc)+" Update the item/source to match the chosen tile.")
   existing=await store.all("SELECT id,tile,member,note,status FROM bingo_test_onyx_claims WHERE tile=? AND is_demo=0",(k,))
   if v4_board_snapshot(existing)[0][k][1]:return await onyx_notice(i,True,"Target tile already secured.")
   duplicate=await store.one("SELECT id FROM bingo_test_onyx_claims WHERE id!=? AND sha=? AND (tile=? OR (is_demo=0 AND status IN ('pending','approved'))) LIMIT 1",(claim,row["sha"],k))
   if duplicate:return await onyx_notice(i,True,"This proof already exists under another claim.")
   async with store.lock:
    await store.conn.execute("UPDATE bingo_test_onyx_claims SET tile=?,note=? WHERE id=? AND status='pending'",(k,note,claim))
    await store.conn.commit()
   if self.ids.get("review"):
    try:await self.sync_review_card(claim)
    except Exception:logging.exception("Bingo reallocation saved; review card refresh failed")
   await self.refresh()

 async def review(self,i,claim,approve,reason="",expected_tile=None):
  if not self.review_allowed(i):return await onyx_notice(i,False,"Staff only.")
  await i.response.defer()
  saved=False;acquired=False
  try:
   # Never strand a deferred interaction behind a slow graphic refresh.
   try:
    await asyncio.wait_for(self.lock.acquire(),timeout=8);acquired=True
   except asyncio.TimeoutError:
    return await onyx_notice(i,True,"The board is updating. No decision saved; please retry.")
   row=await store.one("SELECT id,tile,status,is_demo,member,note,sha FROM bingo_test_onyx_claims WHERE id=?",(claim,))
   if not row:return await onyx_notice(i,True,"Claim unavailable.")
   if row["status"]!="pending":return await onyx_notice(i,True,"Already reviewed.")
   k=row["tile"]
   if expected_tile is not None and k!=expected_tile:return await onyx_notice(i,True,"The tile allocation changed. Reopen the review card before deciding.")
   existing=await store.all("SELECT id,tile,member,note,status FROM bingo_test_onyx_claims WHERE tile=? AND is_demo=0",(k,))
   before=v4_board_snapshot(existing)[0][k]
   if approve:
    if row["is_demo"]:return await onyx_notice(i,True,"Legacy mock proof cannot score on V4.")
    duplicate=await store.one("SELECT id,tile FROM bingo_test_onyx_claims WHERE sha=? AND id!=? AND is_demo=0 AND status='approved' LIMIT 1",(row["sha"],claim))
    if duplicate:return await onyx_notice(i,True,f"Proof already approved for Tile {duplicate['tile']:02}. Reject this duplicate.")
    if before[1]:return await onyx_notice(i,True,"Tile already secured; reject excess claim.")
    try:v4_parse_claim(k,row["note"])
    except ValueError as exc:return await onyx_notice(i,True,str(exc))
    after=v4_board_snapshot([dict(x) if x["id"]!=claim else {**dict(x),"status":"approved"} for x in existing])[0][k]
   else:after=before
   status="approved" if approve else "rejected"
   reason="" if approve else (reason or "").strip()[:500]
   async with store.lock:
    try:
     cur=await store.conn.execute("UPDATE bingo_test_onyx_claims SET status=?,reviewer=?,rejection_reason=? WHERE id=? AND status='pending'",(status,i.user.id,reason,claim))
     if cur.rowcount!=1:
      await store.conn.rollback()
      return await onyx_notice(i,True,"Already reviewed.")
     await store.conn.execute("INSERT OR IGNORE INTO onyx_review_delivery(claim,status,progress) VALUES (?,?,?)",(claim,status,after[2]))
     await store.conn.commit();saved=True
    except BaseException:
     await store.conn.rollback();raise
  except Exception:
   logging.exception("Onyx proof decision failed claim=%s",claim)
   return await onyx_notice(i,True,"Decision could not be confirmed. Check the proof status before retrying.")
  finally:
   if acquired:self.lock.release()
  if saved:
   self.start_review_delivery()
   # Updated review card and board confirm the decision.

def onyx_tile_requirements(start=1,end=36):
 """Canonical objectives shared by the board guide and proof submission."""
 return "\n\n".join(f"**{k:02} | {ONYX_TILES[k-1][0]}** · {ONYX_TILES[k-1][2]} pts\n{V4_TILES[k-1][1]} | {onyx_v4_credit(k)}" for k in range(start,end+1))

class OnyxRequirementsModal(OnyxModal):
 def __init__(self):
  super().__init__(title="NOVUS | Bingo Tile Requirements",timeout=600)
  self.add_item(ui.TextDisplay(content="**Team Onyx | Board Reverse**\nReview the full objective for each tile before submitting proof. Show the relevant event-earned drop in your screenshot.\n-# Current draft objectives; final event rules and scoring are not yet confirmed."))
  for lo,hi in ((1,12),(13,24),(25,36)):
   content=onyx_tile_requirements(lo,hi)
   if len(content)>4000:raise ValueError("Bingo requirements exceed modal text limit")
   self.add_item(ui.TextDisplay(content=content))
 async def on_submit(self,i):
  await i.response.defer()

class OnyxDirectProofModal(OnyxModal,title="✦ NOVUS | Submit Bingo Proof"):
 def __init__(self,app):
  super().__init__(timeout=300);self.app=app
  self.selects=[]
  for lo,hi in ((1,18),(19,36)):
   select=ui.Select(placeholder=f"Choose a tile from {lo:02}–{hi:02}",min_values=0,max_values=1,required=False,
    options=[discord.SelectOption(label=f"{k:02} | {ONYX_TILES[k-1][0]}"[:100],description=ONYX_TILES[k-1][1][:100],value=str(k)) for k in range(lo,hi+1)])
   self.selects.append(select)
   self.add_item(ui.Label(text=f"Tiles {lo:02}–{hi:02}",description="Allocate this drop to exactly one main tile.",component=select))
  self.note=ui.TextInput(placeholder="Exact item | source (or Hueycoatl hide x3)",max_length=200,required=True)
  self.upload=ui.FileUpload(required=True,min_values=1,max_values=1)
  self.add_item(ui.Label(text="What did you complete?",component=self.note))
  self.add_item(ui.Label(text="Proof screenshot",description="One image under 2 MB. Do not reuse the same drop for another main tile.",component=self.upload))
 async def on_submit(self,i):
  if not self.app.allowed(i):return await onyx_notice(i,False,"Staff only.")
  values=[v for select in self.selects for v in select.values]
  if len(values)!=1 or not values[0].isdigit() or not 1<=int(values[0])<=36:return await onyx_notice(i,False,"Choose exactly one tile across the two lists.")
  if len(self.upload.values)!=1:return await onyx_notice(i,False,"Attach one proof screenshot.")
  await self.app.submit(i,int(values[0]),self.note.value,self.upload.values[0])

class OnyxRulesModal(OnyxModal,title="✦ NOVUS | Bingo Rules"):
 def __init__(self):
  super().__init__(timeout=300)
  self.add_item(ui.TextDisplay(content="**1. Tile Objectives**\nSelect **Flip Board** to view the requirements for each tile.\n\n**2. Proof Submission**\nSelect a tile, describe your achievement, and attach a screenshot using **Submit Proof**.\n\n**3. Proof Review**\nOnly approved submissions count toward tile progress. Rejected proofs may be corrected and resubmitted.\n\n**4. Scoring**\nV4 awards workbook partial credit and a one-time completion award. Only the best single matching set counts. Each individual drop counts toward one main tile only. Eligible bonus objectives may also count the drop. Staff verifies item, source, event date and evidence uniqueness.\n\n-# Staff review only. Final eligibility and scoring validation are pending."))
 async def on_submit(self,i):await i.response.defer()

class OnyxProofModal(OnyxModal):
 def __init__(self,app,k):
  title,objective,pts,_=ONYX_TILES[k-1]
  super().__init__(title=f"{k:02} | {title}"[:45],timeout=300);self.app=app;self.k=k
  self.add_item(ui.TextDisplay(content=f"**Tile objective**\n{objective}\n\n**{pts} points maximum**\n{onyx_v4_credit(k)}\n-# V4 staff test. Enter exact item name; for DT2 orbs use Awakener's orb | boss. Staff validates the evidence."))
  self.note=ui.TextInput(placeholder="Exact item | source (or Hueycoatl hide x3)",max_length=200,required=True)
  self.upload=ui.FileUpload(required=True,min_values=1,max_values=1)
  self.add_item(ui.Label(text="What did you complete?",component=self.note))
  self.add_item(ui.Label(text="Proof screenshot",description="Upload one image under 2 MB.",component=self.upload))
 async def on_submit(self,i):await self.app.submit(i,self.k,self.note.value,self.upload.values[0])

class OnyxAllocationModal(OnyxModal):
 def __init__(self,app,rows,owner_only=False):
  super().__init__(title="NOVUS | Change Tile Allocation",timeout=300)
  self.app,self.rows,self.owner_only=app,rows,owner_only
  self.claim_select=None;self.selects=[]
  if owner_only:
   self.claim_select=ui.Select(placeholder="Choose your pending proof",options=[discord.SelectOption(label=f"#{r['id']} | {ONYX_TILES[r['tile']-1][0]}"[:100],value=str(r["id"])) for r in rows],min_values=1,max_values=1)
   self.add_item(ui.Label(text="Pending submission",component=self.claim_select))
  else:self.add_item(ui.TextDisplay(content=f"**Proof #{rows[0]['id']} | Current tile {rows[0]['tile']:02}**\nChoose a new allocation for this pending proof."))
  for lo,hi in ((1,18),(19,36)):
   select=ui.Select(placeholder=f"Choose tile {lo:02}–{hi:02}",min_values=0,max_values=1,required=False,options=[discord.SelectOption(label=f"{k:02} | {ONYX_TILES[k-1][0]}"[:100],value=str(k)) for k in range(lo,hi+1)])
   self.selects.append(select);self.add_item(ui.Label(text=f"Tiles {lo:02}–{hi:02}",description="Choose exactly one new tile.",component=select))
  self.note=ui.TextInput(placeholder="Leave blank to keep current item/source",required=False,max_length=200)
  self.add_item(ui.Label(text="Item / source (optional correction)",component=self.note))
 async def on_submit(self,i):
  values=[v for select in self.selects for v in select.values]
  if len(values)!=1 or not values[0].isdigit() or not 1<=int(values[0])<=36:return await onyx_notice(i,False,"Choose exactly one new tile.")
  claim=int(self.claim_select.values[0]) if self.owner_only else self.rows[0]["id"]
  if claim not in {r["id"] for r in self.rows}:return await onyx_notice(i,False,"Invalid proof.")
  await self.app.reallocate(i,claim,int(values[0]),self.note.value,self.owner_only)

class OnyxApproveModal(OnyxModal):
 def __init__(self,app,row):
  super().__init__(title=f"Approve proof #{row['id']:02}",timeout=300)
  self.app,self.claim,self.tile=app,row["id"],row["tile"]
  self.add_item(ui.TextDisplay(content=f"**Tile {self.tile:02} | {ONYX_TILES[self.tile-1][0]}**\nConfirm this drop is eligible, event-earned, and has not been allocated to another main tile. Submit to approve."))
 async def on_submit(self,i):await self.app.review(i,self.claim,True,expected_tile=self.tile)

class OnyxRejectModal(OnyxModal):
 def __init__(self,app,claim,actor_id,channel_id):
  super().__init__(title=f"Reject proof #{claim:02}",timeout=300)
  self.app,self.claim,self.actor_id,self.channel_id=app,claim,actor_id,channel_id
  self.reason=ui.TextInput(placeholder="e.g. Screenshot does not show the required drop",required=False,max_length=500,style=discord.TextStyle.paragraph)
  self.add_item(ui.Label(text="Reason (optional; visible to the team)",component=self.reason))
 async def on_submit(self,i):
  if i.user.id!=self.actor_id or i.channel_id!=self.channel_id or not self.app.review_allowed(i):
   return await onyx_notice(i,False,"Staff only.")
  await self.app.review(i,self.claim,False,self.reason.value)

class OnyxClaimReviewView(ui.View):
 def __init__(self,claim):
  super().__init__(timeout=None);self.claim=int(claim)
  for action,label,style in (("approve","Approve",discord.ButtonStyle.success),("reject","Reject",discord.ButtonStyle.danger),("reallocate","Change Tile",discord.ButtonStyle.secondary)):
   button=ui.Button(label=label,style=style,custom_id=f"onyx:review:{self.claim}:{action}")
   async def callback(i,action=action):
    app=onyx_sandbox
    if not app.review_allowed(i) or i.channel_id!=app.ids.get("review") or not i.message or i.message.id!=app.ids.get(f"review_claim_{self.claim}") or not app.review_channel_safe(i.channel):
     return await onyx_notice(i,False,"Staff-only review card.")
    row=await store.one("SELECT id,tile,status,is_demo FROM bingo_test_onyx_claims WHERE id=? AND status='pending'",(self.claim,))
    if not row:return await onyx_notice(i,False,"Already reviewed.")
    if action=="reject":return await i.response.send_modal(OnyxRejectModal(app,self.claim,i.user.id,i.channel_id))
    if action=="reallocate":
     if row["is_demo"]:return await onyx_notice(i,False,"Mock proofs cannot be reallocated.")
     return await i.response.send_modal(OnyxAllocationModal(app,[row]))
    await i.response.send_modal(OnyxApproveModal(app,row))
   button.callback=callback;self.add_item(button)

class OnyxReviewQueueModal(OnyxModal,title="✦ NOVUS | Bingo Review Queue"):
 def __init__(self,app,rows):
  super().__init__(timeout=300)
  self.add_item(ui.TextDisplay(content=f"**{len(rows)} pending test proofs**\nOpen the review card for proof, allocation, and decision modals."))
  for start in range(0,len(rows),25):
   lines=[]
   for r in rows[start:start+25]:
    name=f"#{r['id']} | Tile {r['tile']:02} | {ONYX_TILES[r['tile']-1][0]}"
    mid=app.ids.get(f"review_claim_{r['id']}")
    if mid and app.ids.get("review"):
     lines.append(f"[{name}](https://discord.com/channels/{NOVUS_GUILD_ID}/{app.ids['review']}/{mid})")
    else:lines.append(name+" (card pending)")
   self.add_item(ui.TextDisplay(content="\n".join(lines)[:4000]))
 async def on_submit(self,i):await i.response.defer()

class OnyxPanel(ui.View):
 def __init__(self,app):super().__init__(timeout=None);self.app=app
 async def interaction_check(self,i):
  if not BINGO_ONLINE:
   await onyx_notice(i,False,"Bingo 2027 is temporarily offline.");return False
  if self.app.allowed(i):return True
  await onyx_notice(i,False,"Staff only.");return False
 @ui.button(label="Submit Proof",style=discord.ButtonStyle.success,custom_id="onyx_test:submit:v1")
 async def submit(self,i,button):await i.response.send_modal(OnyxDirectProofModal(self.app))
 @ui.button(label="View Rules",style=discord.ButtonStyle.primary,custom_id="onyx_test:rules:v1")
 async def rules(self,i,button):await i.response.send_modal(OnyxRulesModal())
 @ui.button(label="Flip Board",style=discord.ButtonStyle.secondary,custom_id="onyx_test:requirements:v1")
 async def requirements(self,i,button):
  await i.response.send_modal(OnyxRequirementsModal())
 @ui.button(label="Edit Pending Proof",style=discord.ButtonStyle.secondary,custom_id="onyx_test:edit_pending:v1")
 async def edit_pending(self,i,button):
  rows=await store.all("SELECT id,tile FROM bingo_test_onyx_claims WHERE member=? AND status='pending' AND is_demo=0 ORDER BY id DESC LIMIT 25",(i.user.id,))
  if not rows:return await i.response.send_modal(OnyxNoticeModal("You have no pending proofs to edit."))
  await i.response.send_modal(OnyxAllocationModal(self.app,rows,owner_only=True))
 @ui.button(label="Review Queue",style=discord.ButtonStyle.secondary,custom_id="onyx_test:review:v1")
 async def review(self,i,button):
  rows=await store.all("SELECT id,tile,display,is_demo FROM bingo_test_onyx_claims WHERE status='pending' ORDER BY id LIMIT 100")
  await i.response.send_modal(OnyxReviewQueueModal(self.app,rows))

onyx_sandbox=OnyxSandbox()


async def grant_raid_guide_maintenance():
 """One-time scoped staff permission grant; preserve all other overwrites."""
 key="raid_guide_maintenance_20261201"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(key,)):return
 guild=bot.get_guild(NOVUS_GUILD_ID)
 if guild is None:raise RuntimeError("Novus guild unavailable")
 roles=[guild.get_role(x) for x in (1532830960062693396,1533587986204069908)]
 if any(r is None for r in roles):raise RuntimeError("Staff role missing")
 channels=[]
 for cid,name in ((1545859377586511964,"tob-guide"),(1548732915196764261,"toa-guide"),(1562300923823263764,"tfa-guide")):
  ch=await bot.fetch_channel(cid)
  if not isinstance(ch,discord.ForumChannel) or ch.guild.id!=NOVUS_GUILD_ID or ch.id!=cid or ch.category_id!=1532828305924030646:raise RuntimeError("Unexpected raid guide destination")
  channels.append(ch)
 for ch in channels:
  for role in roles:
   before=ch.overwrites_for(role);new=discord.PermissionOverwrite.from_pair(*before.pair())
   new.manage_threads=True
   if new!=before:await ch.set_permissions(role,overwrite=new,reason="Requested staff raid-guide maintenance")
  check=await bot.fetch_channel(ch.id)
  for role in roles:
   if check.overwrites_for(role).manage_threads is not True or not check.permissions_for(role).manage_threads:raise RuntimeError("Guide permissions readback failed")
  logging.info("Raid guide maintenance verified channel=%s roles=%s",ch.name,[r.name for r in roles])
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES (?,?)",(key,now()))
  await store.conn.commit()
 logging.info("Raid guide maintenance complete: 3 forums, 2 roles")


async def remove_cosmetic_cleanup_alert():
 """Remove only the obsolete Apex alert for the expected missing-intent condition."""
 key="cosmetic_cleanup_alert_removal_20261201"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(key,)):return
 ch=await bot.fetch_channel(1532835276567613531)
 if not isinstance(ch,discord.TextChannel) or ch.guild.id!=NOVUS_GUILD_ID or ch.id!=1532835276567613531 or ch.permissions_for(ch.guild.default_role).view_channel:raise RuntimeError("Unexpected staff alert destination")
 target="⚠️ **"+bot.user.name+" · Runtime error**\n`cosmetic-role-permission-cleanup` · `RuntimeError`\nCheck Railway logs for details."
 removed=0
 async for msg in ch.history(limit=200):
  if msg.author.id==bot.user.id and msg.content==target and not msg.embeds and not msg.attachments:
   await msg.delete()
   removed+=1
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES (?,?)",(key,now()))
  await store.conn.commit()
 logging.info("Obsolete cosmetic cleanup alert removal verified removed=%s",removed)


async def clean_redundant_role_permissions():
 """One-time least-privilege cleanup: never remove a permission needed by a current holder."""
 key="cosmetic_role_permission_cleanup_20261201"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(key,)):return
 guild=bot.get_guild(NOVUS_GUILD_ID)
 if not guild or not guild.me or not guild.me.guild_permissions.manage_roles:raise RuntimeError("Novus role audit unavailable")
 # Validate the intended event-channel privileges without changing unrelated overwrites.
 event=guild.get_role(1555579727031435436)
 if not event or event.name!="Event Coordinator":raise RuntimeError("Unexpected Event Coordinator role")
 expected=("create_events","manage_events")
 if any(not getattr(event.permissions,p) for p in expected):raise RuntimeError("Event Coordinator global event permissions missing; no cosmetic changes made")
 for cid,name in ((1541481139204784208,"events"),(1532825814679289996,"event-planning")):
  ch=await bot.fetch_channel(cid)
  if not isinstance(ch,discord.TextChannel) or ch.guild.id!=guild.id or ch.id!=cid:raise RuntimeError("Unexpected event channel")
  required=("view_channel","read_message_history","send_messages","send_messages_in_threads","attach_files","embed_links","create_public_threads","manage_messages","manage_threads","pin_messages","mention_everyone")
  before=ch.overwrites_for(event)
  # Preserve all prior explicit settings; only add the agreed event-channel permissions.
  new=discord.PermissionOverwrite.from_pair(*before.pair())
  for p in required:setattr(new,p,True)
  if new!=before:await ch.set_permissions(event,overwrite=new,reason="Requested Event Coordinator channel maintenance")
  check=await bot.fetch_channel(cid)
  effective=check.permissions_for(event)
  if any(not getattr(effective,p) for p in required):raise RuntimeError("Event Coordinator channel readback failed")
  logging.info("Event Coordinator access verified channel=%s permissions=%s changed=%s",name,",".join(required),new!=before)
 # A complete live membership snapshot is essential: never infer role assignments
 # from the server configuration export or an incomplete gateway cache.
 if not bot.intents.members:
  logging.info("Cosmetic role cleanup deferred: Server Members Intent unavailable; permissions unchanged")
  return
 count_before=guild.member_count
 members=[m async for m in guild.fetch_members(limit=None)]
 count_after=guild.member_count
 if count_before is None or count_after!=count_before or len({m.id for m in members})!=count_after:
  raise RuntimeError("Incomplete or changing membership snapshot; cosmetic permissions left unchanged")
 rolemap={r.id:r for r in await guild.fetch_roles()}
 if guild.id not in rolemap:raise RuntimeError("Missing everyone role")
 for left,right in ((1534651761246212238,1533946244018344016),(1532830960062693396,1533587986204069908)):
  if left not in rolemap or right not in rolemap:raise RuntimeError("Missing baseline role")
  logging.info("Role parity verified %s / %s equal=%s",rolemap[left].name,rolemap[right].name,rolemap[left].permissions.value==rolemap[right].permissions.value)
 # Only the two known remaining noncosmetic permission sets are candidates.
 # Dedicated channel overwrites, hierarchy, colours, names and memberships stay untouched.
 for rid,name in ((1572838827796463707,"Infernal"),(1558352664167972864,"Raid Elder")):
  role=rolemap.get(rid)
  if not role or role.name!=name or role.managed or role>=guild.me.top_role:raise RuntimeError("Unexpected cosmetic role identity or hierarchy")
  old=role.permissions.value
  if not old:
   logging.info("Cosmetic role verified role=%s already_zero=true",name);continue
  if role.permissions.administrator:raise RuntimeError("Unexpected administrator on cosmetic role")
  holders=[m for m in members if any(r.id==rid for r in m.roles)]
  keep=0
  for m in holders:
   others=rolemap[guild.id].permissions.value
   for assigned in m.roles:
    if assigned.id==rid:continue
    actual=rolemap.get(assigned.id)
    if actual is None:raise RuntimeError("Role assignments changed during preflight")
    others|=actual.permissions.value
   # A bit is retained if any current holder relies on it, even administrators.
   keep|=old & ~others
  if keep==old:
   logging.info("Cosmetic role retained role=%s holders=%s reason=existing_access",name,len(holders));continue
  # Verify roles and member assignments have not drifted immediately before the edit.
  live_roles={r.id:r for r in await guild.fetch_roles()}
  if set(live_roles)!=set(rolemap) or any(live_roles[k].permissions.value!=rolemap[k].permissions.value for k in rolemap):
   raise RuntimeError("Role permissions changed during audit; remaining edits skipped")
  live_members=[m async for m in guild.fetch_members(limit=None)]
  def membership_snapshot(ms):return {m.id:frozenset(r.id for r in m.roles) for m in ms}
  if guild.member_count!=count_after or membership_snapshot(live_members)!=membership_snapshot(members):
   raise RuntimeError("Membership changed during audit; remaining edits skipped")
  await live_roles[rid].edit(permissions=discord.Permissions(keep),reason="Remove only redundant cosmetic role permissions; preserve current effective access")
  fresh={r.id:r for r in await guild.fetch_roles()}
  if rid not in fresh or fresh[rid].permissions.value!=keep:raise RuntimeError("Cosmetic role readback failed")
  # Recheck the exact union of base permissions for every current holder.
  for m in holders:
   before_union=rolemap[guild.id].permissions.value
   after_union=fresh[guild.id].permissions.value
   for assigned in m.roles:
    before_union|=rolemap[assigned.id].permissions.value
    after_union|=fresh[assigned.id].permissions.value
   if before_union!=after_union:
    await fresh[rid].edit(permissions=discord.Permissions(old),reason="Restore role after permission equivalence check")
    raise RuntimeError("Permission equivalence failed; original permission set restored")
  logging.info("Cosmetic role cleanup verified role=%s holders=%s removed=%s retained=%s effective_access_unchanged=true",name,len(holders),",".join(p for p,v in discord.Permissions(old & ~keep) if v),",".join(p for p,v in discord.Permissions(keep) if v) or "none")
  rolemap=fresh
 async with store.lock:
  await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES (?,?)",(key,now()))
  await store.conn.commit()
 logging.info("Novus permission cleanup complete; member access preserved and Event Coordinator channels verified")


async def correct_wooo_hespori_once(guild):
 """Council-authorized correction of one historical 32-minute input typo."""
 key="wooo_hespori_32_seconds_v1"
 if guild.id!=NOVUS_GUILD_ID:
  return
 rows=await store.all("""SELECT * FROM submissions WHERE guild=? AND category='Bosses'
   AND activity='Hespori' AND variant='Standard' AND status='approved' AND ms=1920000""",(guild.id,))
 matches=[]
 for row in rows:
  ids=stored_member_ids(row)
  if len(ids)!=1:
   continue
  try:
   member=await guild.fetch_member(int(ids[0]))
  except discord.HTTPException:
   continue
  if any(re.fullmatch(r"wo{3,}",str(name or "").strip(),re.I)
         for name in (member.name,member.global_name,member.display_name)):
   matches.append(row)
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(key,)):
  return
 if len(matches)!=1:
  logging.warning("Wooo Hespori correction withheld: exact old-time player matches=%s",len(matches))
  return
 row=matches[0]
 async with store.lock:
  try:
   await store.conn.execute("BEGIN IMMEDIATE")
   if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(key,)):
    await store.conn.rollback()
    return
   updated=await store.conn.execute("""UPDATE submissions SET ms=? WHERE id=? AND guild=?
    AND category='Bosses' AND activity='Hespori' AND variant='Standard'
    AND status='approved' AND ms=? AND member_ids IS ? AND proof IS ?""",
    (32000,row["id"],guild.id,1920000,row["member_ids"],row["proof"]))
   if updated.rowcount!=1:
    await store.conn.rollback()
    logging.warning("Wooo Hespori correction withheld: record changed")
    return
   await store.conn.execute("INSERT OR REPLACE INTO pb_refresh_pending VALUES(?,?,?)",(guild.id,"Hespori",now()))
   await store.rank_and_save_pb_points(guild.id)
   await store.conn.execute("INSERT INTO one_time_pb_migrations VALUES(?,?)",(key,now()))
   await store.conn.commit()
  except BaseException:
   await store.conn.rollback()
   raise
 fresh=await store.one("SELECT * FROM submissions WHERE id=?",(row["id"],))
 if not fresh or fresh["ms"]!=32000 or fresh["proof"]!=row["proof"] or fresh["pb_date"]!=row["pb_date"]:
  logging.error("Wooo Hespori correction failed database readback")
  return
 logging.info("Wooo Hespori corrected submission=%s old_ms=1920000 new_ms=32000 proof_and_date_preserved=true",row["id"])
 await update_review(fresh)
 refreshed=await refresh_panel(guild.id,"Hespori")
 logging.info("Wooo Hespori correction board refreshed=%s submission=%s",refreshed,row["id"])


async def clean_cosmetic_apex_footers():
 """Remove redundant labels from existing bot-owned cards only."""
 guild=bot.get_guild(NOVUS_GUILD_ID)
 if not guild or not guild.me:return
 op="apex_cosmetic_footer_cleanup_20261205"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):return
 edited=verified=failed=0
 for channel in guild.text_channels:
  perms=channel.permissions_for(guild.me)
  if not (perms.view_channel and perms.read_message_history):continue
  try:
   async for msg in channel.history(limit=100):
    if msg.author.id!=bot.user.id or not msg.embeds:continue
    cards=[e.copy() for e in msg.embeds]
    changed=False
    for e in cards:
     if e.footer.text=="Novus Apex - PvM Diary" and e.title=="✦ Novus PvM Diary":
      e.remove_footer();changed=True
     elif e.footer.text=="Novus Apex - Bingo Concept" and e.title:
      e.remove_footer();changed=True
    if not changed:continue
    try:
     result=await msg.edit(embeds=cards,allowed_mentions=discord.AllowedMentions.none())
     edited+=1
     if [e.footer.text for e in result.embeds]==[e.footer.text for e in cards]:verified+=1
     else:failed+=1
    except discord.HTTPException:failed+=1
    await asyncio.sleep(.25)
  except discord.HTTPException:failed+=1
 if not failed:
  async with store.lock:
   await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
   await store.conn.commit()
 logging.info("Apex cosmetic footer cleanup edited=%s verified=%s failed=%s",edited,verified,failed)


@bot.event
async def on_ready():
 # Refresh persisted views only once per process, not after every reconnect.
 if getattr(bot, "_startup_panels_refreshed", False):return
 bot._startup_panels_refreshed=True
 logging.info("Novus Apex ready as %s (%s)",bot.user,bot.user.id)
 start_check_migration(bot)
 start_logged_task(clean_cosmetic_apex_footers(),name="apex-cosmetic-footer-cleanup")
 # Preserve signup import and bingo-planning milestones independently of event activity.
 from bingo_registration import run as run_bingo_registration
 bot._bingo_registration_task=asyncio.create_task(run_bingo_registration(bot,store),name="bingo-private-registration-sync")
 bot._bingo_milestone_task=asyncio.create_task(post_bingo_registration_milestones(),name="bingo-registration-planning-milestones")
 if BINGO_ONLINE:
  from bingo_skill_review import run as run_bingo_skill_review
  start_logged_task(run_bingo_skill_review(bot,store),name="bingo-skill-review-one-time")
  start_logged_task(remove_duplicate_bingo_snapshot_embed(),name="bingo-image-only-snapshot")
  start_logged_task(onyx_sandbox.provision(),name="team-onyx-sandbox")
 else:
  logging.info("Bingo 2027 paused; registration import and bingo-planning unique milestones only, no demo activity or other staff reports")
  start_logged_task(onyx_sandbox.mark_offline(),name="team-onyx-offline")
 start_logged_task(grant_raid_guide_maintenance(),name="raid-guide-maintenance")
 start_logged_task(clean_redundant_role_permissions(),name="cosmetic-role-permission-cleanup")
 start_logged_task(remove_cosmetic_cleanup_alert(),name="cosmetic-cleanup-alert-removal")
 if BINGO_ONLINE and BINGO_DEMO_ACTIVITY:
  from onyx_strategy_demo import run_demo
  start_logged_task(run_demo(bot,"Apex"),name="onyx-strategy-demo")
 logging.info("PB direct modals: raid_formats=%s standard_bosses=%s special_bosses=%s",
              len(all_raid_submission_options()),len(standard_boss_submission_options()),
              len(special_boss_submission_options()))
 try:
  await recover_existing_proofs()
 except Exception:
  logging.exception("Proof recovery failed; continuing the leaderboard refresh")
 start_logged_task(backfill_pending_proof_dates(),name="pb-date-suggestion-backfill")
 start_logged_task(retry_pb_deliveries(),name="pb-delivery-recovery")
 # One-time update of the two previously posted #1 cards, without reposting.
 if not getattr(bot,"_first_card_retrofit_started",False):
  bot._first_card_retrofit_started=True
  start_logged_task(retrofit_existing_first_announcements(),name="pb-announcement-retrofit")
 # Remove proof previews from two existing #1 general-chat announcements in place.
 if not getattr(bot,"_first_no_gallery_retrofit_started",False):
  bot._first_no_gallery_retrofit_started=True
  start_logged_task(remove_existing_first_announcement_galleries(),name="pb-announcement-gallery-cleanup")
 start_logged_task(restyle_previous_first_announcements(),name="pb-announcement-style-refresh")
 start_logged_task(audit_pb_thumbnails_once(),name="pb-thumbnail-history-audit")
 # Retrieve actual emoji IDs, then update existing leaderboard messages in place.
 for guild in bot.guilds:
  cached=await fetch_activity_emojis(guild)
  if guild.id==NOVUS_GUILD_ID:
   matched=[n for n in NOVUS_PB_TROPHY_IDS if cached.get(PB_PODIUM_NAMES[n])==podium_icon(n,guild.id)]
   logging.info("Pinned Novus Apex trophy IDs: %s; matched server emoji ranks=%s",NOVUS_PB_TROPHY_IDS,matched)
   if len(matched)!=len(NOVUS_PB_TROPHY_IDS):
    logging.warning("Could not match all pinned Novus Apex trophy IDs in the fetched guild emojis")
  loaded=[n for n in range(1,4) if podium_icon(n,guild.id)!=PB_PODIUM_FALLBACK[n]]
  logging.info("Resolved Novus Apex podium emojis for guild %s: %s",guild.id,loaded)
  if 1 in loaded and (guild.id==NOVUS_GUILD_ID or guild.id==GUILD_ID):
   start_logged_task(refresh_public_post_trophy_icons(guild.id),name="pb-public-post-trophies")
  await resolve_royal_titans_35_partner(guild)
  if guild.id==NOVUS_GUILD_ID:
   start_logged_task(correct_wooo_hespori_once(guild),name="pb-wooo-hespori-time-correction")
  if guild.id==NOVUS_GUILD_ID:
   start_logged_task(refresh_royal_titans_35_review_once(),name="pb-royal-titans-review")
  if guild.id==NOVUS_GUILD_ID and await store.panel(guild.id) and not await store.raid_panel(guild.id):
   # Discord message order is chronological, so migrate the old board once.
   try:
    old_panel=await store.panel(guild.id)
    old_channel=bot.get_channel(old_panel["channel"]) or await bot.fetch_channel(old_panel["channel"])
    await rebuild_public_pb_panel(old_channel,guild.id)
    logging.info("Created separate NOVUS | RAIDS TOP 10 post below the overall leaderboard")
   except Exception:
    logging.exception("Could not migrate existing PB board to separate raids Top 10 post")
    continue
  records=await store.boss_boards(guild.id)
  directory=await store.boss_panel(guild.id)
  if directory:
   try:
    ch=bot.get_channel(directory["channel"]) or await bot.fetch_channel(directory["channel"])
    message=await ch.fetch_message(directory["message"])
    if guild.id==NOVUS_GUILD_ID and message.author.id==bot.user.id:
     records=await publish_missing_added_boss_boards(ch,guild.id,records)
    jump_links=pb_directory_links(guild.id,records)
    await paced_startup_edit(message, view=BossDirectory(jump_links,page=2 if guild.id==NOVUS_GUILD_ID else None),allowed_mentions=discord.AllowedMentions.none())
    if guild.id==NOVUS_GUILD_ID:
     primary=await store.primary_directory(guild.id)
     if primary:
      first_channel=bot.get_channel(primary["channel"]) or await bot.fetch_channel(primary["channel"])
      first_message=await first_channel.fetch_message(primary["message"])
      await paced_startup_edit(first_message,view=BossDirectory(jump_links,page=1),allowed_mentions=discord.AllowedMentions.none())
    if guild.id==NOVUS_GUILD_ID:
     published=await ch.fetch_message(message.id)
     body=old_announcement_text(published)
     links={boss:f"[{boss}]({jump_links[boss]})" for boss in ADDED_BOSSES if boss in jump_links}
     logging.info("Verified added boss directory text links: %s; custom emojis: %s",
                  [boss for boss,link in links.items() if link in body],
                  [boss for boss,link in links.items()
                   if f"{NOVUS_ADDED_BOSS_EMOJIS[boss]} {link}" in body])
     logging.info("Verified DT2 directory text links with icons: %s",
                  [name for name in dict(PB_DIRECTORY_GROUPS)["DT2 Bosses"]
                   if name in jump_links and (icon:=activity_icon(name))
                   and f"{icon}[{name}]({jump_links[name]})" in body])
     widths=[(item.media.width,item.media.height)
             for component in ui.LayoutView.from_message(published).walk_children()
             if isinstance(component,ui.MediaGallery)
             for item in component.items if item.media.url==PB_DIRECTORY_DIVIDER_URL]
     logging.info("Verified PB directory divider media size: %s",widths)
   except (discord.HTTPException,aiosqlite.Error):
    logging.exception("Failed to refresh PB directory emojis")
  # Update the existing home panel with the latest heading and points.
  home=await store.panel(guild.id)
  if home:
   try:
    ch=bot.get_channel(home["channel"]) or await bot.fetch_channel(home["channel"])
    message=await ch.fetch_message(home["message"])
    points=await calculate_pb_points(guild.id)
    view=await public_home_view(guild.id,points=points,records=records,directory=directory)
    await paced_startup_edit(message, **view.edit_options(message),allowed_mentions=discord.AllowedMentions.none())
    confirmed=await ch.fetch_message(message.id)
    rendered_home=ui.LayoutView.from_message(confirmed)
    body=old_announcement_text(confirmed,components=confirmed.components[:1])
    if guild.id==NOVUS_GUILD_ID and directory:
     raids_post=await store.raid_panel(guild.id)
     first_dir=await store.primary_directory(guild.id)
     expected=[r["message"] for r in (raids_post,first_dir,directory) if r]
     following=[msg.id async for msg in ch.history(
      after=discord.Object(id=confirmed.id),oldest_first=True,limit=len(expected)
     )]
     logging.info("Verified overall -> raids -> directory post order: %s",following==expected)
    standings=body.splitlines()
    numbered_rows=[int(match[1]) for line in standings
                   if (match:=re.match(r"\*\*([0-9]+)\.\*\* <@",line))]
    count_indent_pattern="(?:"+"|".join(map(re.escape,PB_TROPHY_COUNT_INDENTS))+")"
    count_pattern="-# "+count_indent_pattern+r"\*"+" · ".join(
     rf"{re.escape(podium_icon(rank,guild.id))} × [0-9]+"
     for rank in range(1,4)
    )+r"\*"
    muted_breakdowns=sum(re.fullmatch(count_pattern,line) is not None for line in standings)
    scoring_footer=bool(standings and standings[-1]==top10_trophy_subtext(guild.id,PB_PLACEMENT_POINTS,scoring=True))
    single_heading=standings.count(PB_TOP10_TITLE)==1 and "### TOP 10" not in standings
    ranks=[entry["rank"] for entry in points]
    matches_ranked_rows=body==PB_TOP10_TITLE+"\n"+"\n".join(view.standing_parts)
    live_parts=list(rendered_home.walk_children())
    # Discord may return gallery uploads only as component media, not in
    # message.attachments. Verify against that media rather than the file list.
    podium_tile=next((tile for item in live_parts if isinstance(item,ui.MediaGallery)
                      for tile in item.items
                      if podium_attachment_name(tile.media.url) in PODIUM_ATTACHMENTS),None)
    podium_uploaded=False
    if podium_tile is not None:
     try:
      # Media parsed from message components does not carry a client state.
      url=podium_tile.media.url
      location=urlparse(url)
      if location.scheme=="https" and location.hostname=="cdn.discordapp.com":
       downloaded=await asyncio.wait_for(bot.http.get_from_cdn(url),timeout=8)
       podium_uploaded=downloaded==view.podium_image
     except (discord.DiscordException,aiohttp.ClientError,TimeoutError):
      logging.warning("Unable to read the published PB podium image",exc_info=True)
    overall_parts=(rendered_home.children[0].children if rendered_home.children else [])
    dividers=sum(isinstance(item,ui.Separator) for item in overall_parts)
    podium_divider=dividers==3
    logging.info("Verified shared PB Top 10 ranks on message %s: ranks=%s ranked Discord content matches=%s podium divider=%s",
                 message.id,ranks,matches_ranked_rows,podium_divider)
    logging.info("Verified overall PB Top 10 on message %s: podium image uploaded=%s embedded=%s alt text present=%s numbered ranks=%s indented trophy counts=%s scoring footer=%s single heading=%s",
                 message.id,podium_uploaded,podium_tile is not None,bool(podium_tile and podium_tile.description),
                 numbered_rows,muted_breakdowns,scoring_footer,single_heading)
    if podium_uploaded and view.podium_filename==PODIUM_ANIMATED:
     media=podium_tile.media
     logging.info("Verified HD podium attachment on message %s: size=%sx%s type=%s animated=%s",
                  message.id,media.width,media.height,media.content_type,bool(media.flags.value&1))
   except discord.HTTPException:
    logging.exception("Failed to refresh PB home panel heading")
  if guild.id==NOVUS_GUILD_ID:
   raids_post=await store.raid_panel(guild.id)
   if raids_post:
    try:
     raids_channel=bot.get_channel(raids_post["channel"]) or await bot.fetch_channel(raids_post["channel"])
     raids_message=await raids_channel.fetch_message(raids_post["message"])
     raids_view=await RaidTop10.make(guild.id)
     await paced_startup_edit(raids_message,**raids_view.edit_options(raids_message),allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
     logging.exception("Failed to refresh separate raids Top 10 post")
   start_logged_task(clear_old_podium_badges(guild),name="pb-podium-badge-backfill")
  # Refresh the existing footer in place so no /pbpanel rerun is needed.
  footer=await store.footer(guild.id)
  panel=await store.panel(guild.id)
  if footer and panel:
   try:
    ch=bot.get_channel(footer["channel"]) or await bot.fetch_channel(footer["channel"])
    message=await ch.fetch_message(footer["message"])
    url=f"https://discord.com/channels/{guild.id}/{panel['channel']}/{panel['message']}"
    expected=pb_scroll_to_top_text(url)
    await paced_startup_edit(message, content=expected,allowed_mentions=discord.AllowedMentions.none())
    confirmed=await ch.fetch_message(message.id)
    if confirmed.content==expected:
     logging.info("Verified PB scroll-to-top footer message %s points to %s",message.id,url)
    else:
     logging.warning("PB scroll-to-top footer readback did not match for message %s",message.id)
   except discord.HTTPException:
    logging.exception("Failed to refresh PB scroll-to-top footer")
  proof_boards_ok=True
  boss_trophies=0
  verified_first_slots=0
  first_slot_issues=[]
  verified_runner_up_slots=[0,0]
  runner_up_slot_issues=[]
  priority={"Demonic Brutus":-1,"Inferno":0,"Araxxor":1,"Royal Titans":2}
  for record in sorted(records,key=lambda record:priority.get(record["activity"],2)):
   activity=record["activity"]
   if activity not in BOSSES and activity not in RAIDS:continue
   try:
    ch=bot.get_channel(record["channel"]) or await bot.fetch_channel(record["channel"])
    message=await ch.fetch_message(record["message"])
    published=[]
    saved=await write_linked_board(ch,guild.id,activity,message=message,published=published)
    factory=BossLeaderboard if activity in BOSSES else RaidLeaderboard
    blocks=await factory.blocks(guild.id,activity)
    count=sum(bool(results) for _,results in blocks)
    expected_icon=podium_icon(1,guild.id)
    matched=sum(count_first_place_slots(page,expected_icon) for page in published)
    verified_first_slots+=matched
    runner_ups=tuple(map(sum,zip(*(count_runner_up_trophies(page,guild.id) for page in published))))
    if activity in RAIDS:
     board_text="\n".join(old_announcement_text(page) for page in published)
     logging.info("Verified public proof links for %s: messages=%s clickable=%s available=%s compact_refs=%s raid_titles=%s",
                  activity,len(published),board_text.count("[Proof]("),
                  sum(bool(proof_text(r)) for _,rows in blocks for r in rows),
                  len(re.findall(r" · PB #\d+",board_text)),
                  sum(line.startswith("## ") and line.endswith(clean(activity)) for line in board_text.splitlines()))
     if activity=="The Fractured Archive":
      logging.info("Verified TFA adjacent 4/5/6-Man cards: 4-Man=%s 5-Man=%s 6-Man=%s redundant_jumps=%s",
                   "### 4-Man" in board_text.splitlines(),
                   "### 5-Man" in board_text.splitlines(),
                   "### 6-Man" in board_text.splitlines(),
                   [size for size in ("4-Man","5-Man","6-Man") if f"[{size} ↓](" in board_text])
    for i,total in enumerate(runner_ups):
     verified_runner_up_slots[i]+=total
    if runner_ups!=(count,count) or (count and not {2,3}.issubset(loaded)):
     runner_up_slot_issues.append(f"{activity} ({runner_ups[0]}/{count}, {runner_ups[1]}/{count})")
    if activity in BOSSES and 1 in loaded:
     boss_trophies+=matched
    if matched!=count or (count and 1 not in loaded):
     first_slot_issues.append(f"{activity} ({matched}/{count})")
    if count:
     logging.info("Verified NOVUS #1 slots on %s board %s: %s/%s",
                  activity,message.id,matched,count)
    await asyncio.sleep(1.4)
    if activity in ("Demonic Brutus","Inferno","Araxxor"):
     body=old_announcement_text(saved)
     view=ui.LayoutView.from_message(saved)
     controls=sum((getattr(item,"custom_id",None) or "").startswith("pb:proof:")
                  for item in view.walk_children())
     thumbnails=sum(isinstance(item,ui.Thumbnail) for item in view.walk_children())
     urls=[url for url in re.findall(r"\[Proof\]\((https://[^\s)]+)\)",body)
           if discord_attachment_key(url)]
     reachable=await count_reachable_proof_images(urls)
     logging.info("Verified %s PB board %s: inline proof links=%s proof controls=%s thumbnails=%s reachable images=%s/%s",
                  activity,message.id,body.count("[Proof]("),controls,thumbnails,reachable,len(urls))
    if activity in SHARED_SIZE_RAIDS:
     logging.info("Refreshed raid team-size brackets for %s on Discord message %s",activity,message.id)
    if guild.id==NOVUS_GUILD_ID and activity=="Royal Titans":
     await verify_royal_titans_35_public(guild,ch,message.id)
   except (discord.HTTPException,aiosqlite.Error):
    proof_boards_ok=False
    first_slot_issues.append(f"{activity} (refresh failed)")
    runner_up_slot_issues.append(f"{activity} (refresh failed)")
    logging.exception("Failed to refresh PB icon for %s",activity)
  logging.info("NOVUS #1 board verification: %s occupied slots with level-2 trophy headings and green badges; issues=%s",
               verified_first_slots,first_slot_issues)
  logging.info("Verified custom runner-up trophies on PB boards: second=%s third=%s issues=%s",
               verified_runner_up_slots[0],verified_runner_up_slots[1],runner_up_slot_issues)
  snapshot_messages=[]
  snapshot_ok=await refresh_proof_snapshot(guild.id,published=snapshot_messages)
  if snapshot_ok and 1 in loaded:
   snapshot=await store.snapshot_panel(guild.id)
   if snapshot:
    try:
     ch=bot.get_channel(snapshot["channel"]) or await bot.fetch_channel(snapshot["channel"])
     message=await ch.fetch_message(snapshot["message"])
     snapshot_rows=[await store.raid_top3(guild.id,raid) for raid in RAIDS]
     all_snapshot_messages=[message,*snapshot_messages[1:]]
     badges=sum(isinstance(item,ui.Button) and item.label=="NOVUS #1"
                for page in all_snapshot_messages
                for item in ui.LayoutView.from_message(page).walk_children())
     snapshot_text="\n".join(old_announcement_text(page) for page in all_snapshot_messages)
     snapshot_lines=snapshot_text.splitlines()
     logging.info("Verified PB date styling on raid snapshot %s: neoncheck_dates=%s compact_note_present=%s",
                  message.id,sum(line.startswith(f"-# {check()} ") for line in snapshot_lines),
                  "For compact entries" in snapshot_text)
     logging.info("Verified level-3 raid name headings on snapshot %s: %s/%s",
                  message.id,sum(snapshot_raid_heading(raid) in snapshot_lines for raid in RAIDS),len(RAIDS))
     logging.info("Verified snapshot proof links on message %s: clickable=%s compact_refs=%s recent_card=%s recent_jump_link=%s",
                  message.id,snapshot_text.count("[Proof]("),len(re.findall(r" · PB #\d+",snapshot_text)),
                  "### RECENT PBs" in snapshot_lines,"[Recent PBs ↓](" in snapshot_text)
     recent_titles=[recent_pb_title(row["activity"],row["variant"])
                    for row in await store.recent_approved(guild.id,3)]
     logging.info("Verified clean Recent PB titles on snapshot %s: %s/%s titles=%s",
                  message.id,sum(f"**{title}**" in snapshot_lines for title in recent_titles),
                  len(recent_titles),recent_titles)
     expected_rows=[(snapshot_result_line(row).split(" · [Proof](",1)[0],snapshot_team_line(row))
                    for rows in snapshot_rows for row in rows]
     roster_matches=sum(any(
      (line==row or line.startswith(row+" · ")) and (not team or following==team)
      for line,following in zip(snapshot_lines,snapshot_lines[1:]+[""])
     ) for row,team in expected_rows)
     logging.info("Verified snapshot times, scales and team rosters on message %s: %s/%s badges=%s",
                  message.id,roster_matches,len(expected_rows),badges)
    except (discord.HTTPException,aiosqlite.Error):
     logging.exception("Unable to verify the updated raid snapshot")
  logging.info("Verified %s custom first-place boss trophy headings for guild %s",boss_trophies,guild.id)
  if proof_boards_ok and snapshot_ok:
   await repair_public_board_order(guild.id)
  logging.info("Finished refreshing inline proof links for guild %s",guild.id)
  if proof_boards_ok and snapshot_ok:
   try:
    await restore_staff_proof_cards(guild.id)
   except aiosqlite.Error:
    logging.exception("Could not read PB staff cards for migration")

 if not getattr(bot,"_proof_links_task",None):
  bot._proof_links_task=start_logged_task(refresh_live_proof_links(),name="pb-proof-refresh")

 # Update the tracked message in place after the animated asset deploys.
 # Do not delete/repost the board or alter its other panels.
 if PB_BANNER_URL != PB_BANNER_STATIC:
  for tracked in await store.all("SELECT guild,channel,message FROM panels"):
   try:
    channel=bot.get_channel(tracked["channel"]) or await bot.fetch_channel(tracked["channel"])
    message=await channel.fetch_message(tracked["message"])
    view=await public_home_view(tracked["guild"])
    await paced_startup_edit(message,
     **view.edit_options(message),
     allowed_mentions=discord.AllowedMentions.none()
    )
   except discord.HTTPException:
    logging.exception("Could not refresh PB banner in channel %s",tracked["channel"])

 # Refresh legacy staff cards in-place, including approved and denied reviews.
 # This runs after proof-card recovery to avoid racing existing proof edits.
 start_logged_task(retry_existing_staff_review_cards(),name="pb-staff-review-roster-backfill")

def is_staff(i):
 if not i.guild or not isinstance(i.user,discord.Member):return False
 m=i.user
 return m.guild_permissions.manage_guild or m.guild_permissions.administrator or bool(STAFF_ROLES.intersection(x.id for x in m.roles))

def is_council_or_founder(i):
 if not i.guild or not isinstance(i.user,discord.Member):return False
 return any(role.id in COUNCIL_IDS for role in i.user.roles)

class RulesModal(LoggedModal,title="✦ NOVUS | PB Rules"):
 def __init__(self):
  super().__init__(timeout=300)
  self.add_item(ui.TextDisplay(
   "**1. Eligibility:** PBs must be achieved on or after November 7, 2026, and during your Novus membership.\n\n"
   "**2. Team Composition:** All participants in group PBs must be Novus members at the time of completion.\n\n"
   "**3. Member Departures:** Group PBs remain valid provided the majority of the original team remains in Novus.\n\n"
   "**4. Precise Timing:** Enable precise timing in your in-game settings. Times that do not align with a 0.6-second game tick will be rounded to the nearest tick. If precise timing is disabled, the displayed time will be used for rounding.\n\n"
   "**5. Raid Timing:** Raid PBs are based on overall completion time, except for Normal Mode ToB, which uses total room time.\n\n"
   "**6. Proof Requirements:** Full-screen screenshots must clearly display the completion time, RSN, date of completion and all participants, where applicable. Raid scoreboards may be used as supporting evidence.\n\n"
   "**7. Scoring:** First place earns 5 points, second place earns 3 points and third place earns 1 point.\n\n"
   "**8. Verification:** All submissions are subject to staff review. Insufficient or misleading evidence may result in rejection or removal."
  ))

 async def on_submit(self,i):
  await i.response.defer(ephemeral=True)


def top10_standings_parts(points,guild_id,*,text_limit=4000,title=PB_TOP10_TITLE):
 footer=top10_trophy_subtext(guild_id,PB_PLACEMENT_POINTS,scoring=True)

 def row(entry,names):
  rank=entry["rank"]
  icon=podium_icon(rank,guild_id)
  heading=PB_TOP10_PODIUM_HEADING if rank<=3 else ""
  breakdown=top10_trophy_subtext(guild_id,(entry["firsts"],entry["seconds"],entry["thirds"]),rank=rank)
  return f"{heading}{icon} {names} · **{entry['points']} pts**\n{breakdown}"

 def render(rows,ranks):
  split=next((index for index,rank in enumerate(ranks) if rank>3),0)
  rest="\n".join([*rows[split:],"",footer])
  return ("\n".join(rows[:split]),rest) if split else (rest,)

 def fits(parts):
  return len((title+"".join(parts)).encode("utf-16-le"))//2<=text_limit

 rows=[row(entry,f"<@{entry['member_id']}>") for entry in points]
 parts=render(rows or ["-# No approved PB points yet."],[entry["rank"] for entry in points])
 if fits(parts):
  return parts

 # Combine mentions on oversized boards without splitting tied players by ID.
 groups={}
 for entry in points:
  groups.setdefault(entry["rank"],[]).append(entry)
 grouped=list(groups.values())
 rows=[row(group[0]," · ".join(f"<@{entry['member_id']}>" for entry in group)) for group in grouped]
 ranks=[group[0]["rank"] for group in grouped]
 parts=render(rows,ranks)
 for index in sorted(range(len(rows)),key=lambda i:len(rows[i]),reverse=True):
  if fits(parts):
   break
  group=grouped[index]
  if len(group)>1:
   rows[index]=row(group[0],f"{len(group)} players tied")
   parts=render(rows,ranks)
 return parts


def top10_standings_text(points,guild_id):
 return "\n".join(top10_standings_parts(points,guild_id))


class Home(PBLayoutView):
 def __init__(self,points=None,*,guild_id=None,podium=None,directory_links=None,raid_points=None):
  super().__init__(timeout=None)
  points=points or []
  self.podium_image=podium
  self.podium_filename=PODIUM_FILENAME
  if podium and podium.startswith(b"RIFF") and podium[8:12]==b"WEBP":
   self.podium_filename=PODIUM_ANIMATED
  elif podium and podium.startswith((b"GIF87a",b"GIF89a")):
   self.podium_filename=PODIUM_GIF
  self.standing_parts=top10_standings_parts(points,guild_id)

  hero=ui.Container(accent_colour=TOP10_ACCENT)
  banner=ui.MediaGallery()
  banner.add_item(media=PB_BANNER_URL)
  hero.add_item(banner)
  hero.add_item(ui.TextDisplay(PB_TOP10_TITLE))
  hero.add_item(ui.Separator())
  if self.podium_image is not None:
   gallery=ui.MediaGallery()
   gallery.add_item(media=f"attachment://{self.podium_filename}")
   hero.add_item(gallery)
   hero.add_item(ui.Separator())
   # Use the existing formatted ranks 4 through 10 verbatim. When there are
   # only three players, the old single block contains both podium and legend.
   self.standing_parts=self.standing_parts[1:] or (
    "\n"+top10_trophy_subtext(guild_id,PB_PLACEMENT_POINTS,scoring=True),
   )
  for index,part in enumerate(self.standing_parts):
   if index:
    hero.add_item(ui.Separator())
   hero.add_item(ui.TextDisplay(part))
  hero.add_item(ui.Separator())

  actions=ui.ActionRow()
  raid_submit=ui.Button(
   label="Submit Raid PB",
   style=discord.ButtonStyle.success,
   custom_id="pb:home:raid-submit"
  )
  boss_submit=ui.Button(
   label="Submit Boss PB",
   style=discord.ButtonStyle.success,
   custom_id="pb:home:boss-submit"
  )
  rules=ui.Button(
   label="PB Rules",
   style=discord.ButtonStyle.danger,
   custom_id="pb:home:rules"
  )
  mine=ui.Button(
   label="My PBs",
   style=discord.ButtonStyle.secondary,
   custom_id="pb:home:mine"
  )
  async def open_raid(i):
   await i.response.send_modal(AllRaidSubmitModal())
  async def open_boss(i):
   await i.response.send_modal(BossSubmitModal())
  async def open_rules(i):
   await i.response.send_modal(RulesModal())
  raid_submit.callback=open_raid
  boss_submit.callback=open_boss
  rules.callback=open_rules
  mine.callback=show_my_pbs
  for button in (raid_submit,boss_submit,rules,mine):
   actions.add_item(button)
  hero.add_item(actions)

  self.add_item(hero)

 @classmethod
 async def make(cls,g):
  return await cls.for_points(g,await calculate_pb_points(g))

 @classmethod
 async def for_points(cls,g,points,*,directory_links=None,raid_points=None):
  podium=None
  leaders=[row for row in points if row["rank"]<=3]
  # The podium requires three distinct ranked slots.
  if g==NOVUS_GUILD_ID and [row["rank"] for row in leaders]==[1,2,3]:
   try:
    names=await podium_player_names(g,leaders)
    if names:
     try:
      podium=await asyncio.to_thread(render_podium_animation,leaders,names)
      guild=bot.get_guild(g)
      limit=getattr(guild,"filesize_limit",None)
      if isinstance(limit,int) and len(podium)>limit:
       logging.warning("Animated podium exceeds guild attachment limit (%s > %s); using static",len(podium),limit)
       podium=await asyncio.to_thread(render_podium,leaders,names)
     except (OSError,ValueError):
      logging.warning("Podium animation unavailable; using the static image",exc_info=True)
      podium=await asyncio.to_thread(render_podium,leaders,names)
   except (discord.HTTPException,OSError,ValueError):
    logging.exception("Could not render the PB podium; using text standings")
  return cls(points,guild_id=g,podium=podium,directory_links=directory_links)

 def podium_file(self):
  return discord.File(BytesIO(self.podium_image),filename=self.podium_filename) if self.podium_image is not None else None

 def send_options(self):
  file=self.podium_file()
  return {"view":self,**({"file":file} if file else {})}

 def edit_options(self,message):
  file=self.podium_file()
  attachments=[a for a in message.attachments if a.filename not in PODIUM_ATTACHMENTS]
  if file or len(attachments)!=len(message.attachments):
   return {"view":self,"attachments":[*attachments,*([file] if file else [])]}
  return {"view":self}


 
class RaidTop10(PBLayoutView):
 """Separate raid-only Top 10 post without the home banner or buttons."""
 def __init__(self,points=None,*,guild_id=None,podium=None):
  super().__init__(timeout=None)
  points=points or []
  self.podium_image=podium
  self.podium_filename=PODIUM_FILENAME
  if podium and podium.startswith(b"RIFF") and podium[8:12]==b"WEBP":
   self.podium_filename=PODIUM_ANIMATED
  elif podium and podium.startswith((b"GIF87a",b"GIF89a")):
   self.podium_filename=PODIUM_GIF
  self.standing_parts=top10_standings_parts(points,guild_id,title=PB_RAIDS_TITLE)
  card=ui.Container(accent_colour=TOP10_ACCENT)
  card.add_item(ui.TextDisplay(PB_RAIDS_TITLE))
  card.add_item(ui.Separator())
  if self.podium_image is not None:
   gallery=ui.MediaGallery()
   gallery.add_item(media=f"attachment://{self.podium_filename}")
   card.add_item(gallery)
   card.add_item(ui.Separator())
   self.standing_parts=self.standing_parts[1:] or (
    "\n"+top10_trophy_subtext(guild_id,PB_PLACEMENT_POINTS,scoring=True),
   )
  for index,part in enumerate(self.standing_parts):
   if index:
    card.add_item(ui.Separator())
   card.add_item(ui.TextDisplay(part))
  self.add_item(card)

 @classmethod
 async def make(cls,g):
  return await cls.for_points(g,await calculate_raid_pb_points(g))

 @classmethod
 async def for_points(cls,g,points):
  podium=None
  leaders=[row for row in points if row["rank"]<=3]
  if g==NOVUS_GUILD_ID and [row["rank"] for row in leaders]==[1,2,3]:
   try:
    names=await podium_player_names(g,leaders)
    if names:
     try:
      podium=await asyncio.to_thread(render_podium_animation,leaders,names)
      guild=bot.get_guild(g)
      limit=getattr(guild,"filesize_limit",None)
      if isinstance(limit,int) and len(podium)>limit:
       logging.warning("Animated podium exceeds guild attachment limit (%s > %s); using static",len(podium),limit)
       podium=await asyncio.to_thread(render_podium,leaders,names)
     except (OSError,ValueError):
      logging.warning("Raid podium animation unavailable; using static",exc_info=True)
      podium=await asyncio.to_thread(render_podium,leaders,names)
   except (discord.HTTPException,OSError,ValueError):
    logging.exception("Could not render the raid podium; using text standings")
  return cls(points,guild_id=g,podium=podium)

 def send_options(self):
  file=(discord.File(BytesIO(self.podium_image),filename=self.podium_filename)
        if self.podium_image is not None else None)
  return {"view":self,**({"file":file} if file else {})}

 def edit_options(self,message):
  file=(discord.File(BytesIO(self.podium_image),filename=self.podium_filename)
        if self.podium_image is not None else None)
  attachments=[a for a in message.attachments if a.filename not in PODIUM_ATTACHMENTS]
  if file or len(attachments)!=len(message.attachments):
   return {"view":self,"attachments":[*attachments,*([file] if file else [])]}
  return {"view":self}


async def podium_player_names(g,leaders):
 guild=bot.get_guild(g)
 if guild is None:
  return None
 async def get_name(member_id):
  person=guild.get_member(member_id)
  if person is None:
   try:
    person=await guild.fetch_member(member_id)
   except discord.NotFound:
    person=bot.get_user(member_id) or await bot.fetch_user(member_id)
  return person.display_name
 ids=[row["member_id"] for row in leaders]
 return dict(zip(ids,await asyncio.gather(*(get_name(i) for i in ids))))


def snapshot_raid_heading(activity):
 return f"### {activity_icon(activity)}{clean(activity)}"


def snapshot_top_results(rows):
 # One winner per team size, even when that size has multiple modes.
 def size(r):
  return team_size("Raids",r["variant"],r["activity"])
 ordered=sorted(rows,key=lambda r:(r["ms"],size(r) or float("inf"),r["id"]))
 seen=set()
 leaders=[]
 for r in ordered:
  scale=size(r) or r["variant"]
  if scale in seen:
   continue
  seen.add(scale)
  leaders.append(r)
  if len(leaders)==3:
   break
 return leaders


def snapshot_result_line(r,*,omit=()):
 proof=proof_text(r,omit=omit)
 suffix=(f" · {proof}" if proof else f" · PB #{r['id']}" if r["id"] in omit else "")
 return f"{podium_icon(1,r['guild'])} **{fmt(r['ms'])}**{pb_variant_suffix(r['activity'],r['variant'])}{suffix}"


def snapshot_team_line(r):
 members=public_members(r)
 return f"-# {members}" if members else ""


def recent_pb_title(activity,variant):
 title=RAID_LABELS.get(activity,activity)
 dt2_mode=variant in ("Normal","Awakened") and variant in BOSSES.get(activity,())
 boss_size=variant in TEAM_BOSS_SIZES.get(activity,())
 raid_mode=variant in RAIDS.get(activity,()) and variant not in REGULAR_RAID_SIZES
 return " · ".join(map(clean,(title,variant))) if dt2_mode or boss_size or raid_mode else clean(title)


class SnapshotPanel(PBLayoutView):
 def __init__(self,raid_leaders=None,recent=None,*,omit=(),activities=None,show_title=True,include_recent=True):
  super().__init__(timeout=None)
  raid_leaders=raid_leaders or {}
  recent=recent or []

  records=ui.Container(accent_colour=BLUE)
  if show_title:
   records.add_item(ui.TextDisplay("### RAID SNAPSHOT"))
  for activity in RAIDS if activities is None else activities:
   results=raid_leaders.get(activity,[])
   heading=snapshot_raid_heading(activity)
   lines=[heading]
   for r in results[:3]:
    lines.append(snapshot_result_line(r,omit=omit))
    if team:=snapshot_team_line(r):
     lines.append(team)
   if not results:
    lines.append("-# Be the first to claim this record!")
   records.add_item(ui.TextDisplay("\n".join(lines)))

  recent_panel=ui.Container(accent_colour=BLUE)
  updated=discord_updated(recent[0]["updated"]) if recent else None
  recent_panel.add_item(ui.TextDisplay(
   "### RECENT PBs"
   + (f"\n-# UPDATED {updated}" if updated else "")
  ))
  if not recent:
   recent_panel.add_item(ui.TextDisplay(
    "-# No recent PBs."
   ))
  else:
   for idx,r in enumerate(recent):
    recent_text=(
     f"**{recent_pb_title(r['activity'],r['variant'])}**\n"
     f"**{fmt(r['ms'])}**\n"
     f"{players_with_proof(r,omit=omit)}"
     + (f" · PB #{r['id']}" if r["id"] in omit else "")
     + f"\n-# {check()} {pb_date_label(r['pb_date'])}"
    )
    recent_panel.add_item(ui.TextDisplay(recent_text))
    if idx!=len(recent)-1:
     recent_panel.add_item(ui.Separator())

  if records.children:
   self.add_item(records)
  if include_recent:
   self.add_item(recent_panel)

 @classmethod
 async def make(cls,g):
  leaders={
   activity:await store.raid_top3(g,activity)
   for activity in RAIDS
  }
  return fit_snapshot_panel(leaders,await store.recent_approved(g,3))


PB_PUBLIC_TEXT_LIMIT=4000


def pb_view_text_units(view):
 return sum(len(item.content.encode("utf-16-le"))//2 for item in view.walk_children()
            if isinstance(item,ui.TextDisplay))


def fit_public_proof_links(render,priority_groups,context,*,text_limit=PB_PUBLIC_TEXT_LIMIT):
 full=render(())
 full_size=pb_view_text_units(full)
 if full_size<=text_limit:
  return full

 # Fit the most links within each priority tier. Measuring the rendered
 # cost accounts for repeated PBs and the space used by fallback labels.
 seen=set()
 tiers=[]
 for group in priority_groups:
  tier=[]
  for r in group:
   sid=r["id"]
   if sid not in seen and proof_text(r):
    seen.add(sid)
    tier.append(sid)
  tiers.append(tier)

 no_links=frozenset(seen)
 base_size=pb_view_text_units(render(no_links))
 costs={sid:pb_view_text_units(render(no_links-{sid}))-base_size for sid in seen}
 budget=text_limit-base_size
 omit=set(no_links)
 for sid,cost in costs.items():
  if cost<=0:
   omit.remove(sid)
   budget-=cost
 for tier in tiers:
  for sid in sorted(tier,key=costs.__getitem__):
   if sid in omit and costs[sid]<=budget:
    omit.remove(sid)
    budget-=costs[sid]
 fitted=render(omit)
 used=pb_view_text_units(fitted)
 logging.info("PB proof link fit for %s: kept=%s omitted=%s text=%s/%s remaining=%s smallest_omitted_cost=%s",
              context,len(seen)-len(omit),len(omit),used,text_limit,
              text_limit-used,min((costs[sid] for sid in omit),default=None))
 return fitted


def fit_snapshot_panel(leaders,recent):
 return fit_public_proof_links(
  lambda omit:SnapshotPanel(leaders,recent,omit=omit),
  ([rows[0] for rows in leaders.values() if rows],recent,
   [r for rows in leaders.values() for r in rows[1:]]),
  "Raid Snapshot",
 )


def pb_directory_links(g,records):
 return {r["activity"]:f"https://discord.com/channels/{g}/{r['channel']}/{r['message']}"
         for r in records}


async def public_home_view(g,*,points=None,records=None,directory=None):
 if g!=NOVUS_GUILD_ID:
  return await (Home.make(g) if points is None else Home.for_points(g,points))
 if directory is None:
  directory=await store.boss_panel(g)
 links=None
 if directory:
  links=pb_directory_links(g,await store.boss_boards(g) if records is None else records)
 return await Home.for_points(g,await calculate_pb_points(g) if points is None else points)


def boss_directory_card(jump_links=None,*,page=None):
 jump_links=jump_links or {}
 # Use the two adjacent existing messages: page one follows the points card
 # and page two occupies the existing standalone directory message.
 groups={1:PB_DIRECTORY_GROUPS[:3],2:PB_DIRECTORY_GROUPS[3:]}.get(page,PB_DIRECTORY_GROUPS)
 title="## Boss Directory"
 icons={name:activity_icon(name) for _,names in groups for name in names}
 def render(sections=groups):
  lines=[]
  for heading,names in sections:
   lines.append(f"### {heading}")
   for name in names:
    label=RAID_LABELS.get(name,name)
    url=jump_links.get(name)
    link=f"[{label}]({url})" if url else f"**{label}**"
    lines.append(icons[name]+link)
  return "\n".join(lines)

 body=render()
 def fits(heading,text):
  return len((heading+text).encode("utf-16-le"))//2<=PB_PUBLIC_TEXT_LIMIT

 # Keep single-message directories on other servers within Discord's budget.
 if page is None and not fits(title,body):
  priority=("DT2 Bosses","Minigames","Slayer Bosses","Raids","Bosses")
  grouped=dict(groups)
  for heading in priority:
   if fits(title,body):
    break
   for name in grouped[heading]:
    if name not in NOVUS_ADDED_BOSS_EMOJIS:
     icons[name]=""
   body=render()

 panel=ui.Container(accent_colour=BLUE)
 divider=ui.MediaGallery()
 divider.add_item(media=PB_DIRECTORY_DIVIDER_URL)
 if page==2:
  panel.add_item(ui.TextDisplay(render(groups[:1])))
  # A short, banner-width divider lets the standalone second card take the
  # same responsive media width as the first card without padding its text.
  panel.add_item(divider)
  panel.add_item(ui.TextDisplay(render(groups[1:])))
 else:
  panel.add_item(ui.TextDisplay(title))
  panel.add_item(divider)
  panel.add_item(ui.TextDisplay(body))
 return panel


class BossDirectory(PBLayoutView):
 def __init__(self,jump_links=None,*,page=None):
  super().__init__(timeout=None)
  self.add_item(boss_directory_card(jump_links,page=page))


def first_place_section(record,content):
 return ui.Section(
  ui.TextDisplay(content),
  accessory=ui.Button(
   label="NOVUS #1",
   style=discord.ButtonStyle.success,
   disabled=True,
   custom_id=f"pb:leader:first:{record['id']}",
  ),
 )


def add_featured_ranking(panel, results, *, compact=False, omit=(), heading=""):
 # Display one featured champion and keep the remaining places easy to scan.
 # No custom fonts or image cards: everything is native Discord Components V2.
 if not results:
  panel.add_item(ui.TextDisplay(
   heading+"-# Be the first to claim this record!"
  ))
  return

 champion=results[0]
 champion_icon=podium_icon(1,champion["guild"])
 ranked=list(competition_ranked(results))
 champions=[]
 for rank,r in ranked:
  if rank!=1:
   break
  champions.append(
   f"{PB_FEATURED_HEADING}{champion_icon} {fmt(r['ms'])}\n"
   f"{players_with_proof(r,omit=omit)}"
   + (f" · PB #{r['id']}" if r["id"] in omit else "")
   + f"\n-# {check()} {pb_date_label(r['pb_date'])}"
  )
 panel.add_item(first_place_section(champion,heading+"\n".join(champions)))

 remaining=[]
 for rank,r in ranked:
  if rank==1:
   continue
  icon=card_rank_icon(rank,champion["guild"])
  evidence=proof_text(r,omit=omit)
  proof=f" · {evidence}" if evidence else (f" · PB #{r['id']}" if r["id"] in omit else "")
  remaining.append(
   f"{icon} **{fmt(r['ms'])}** · {public_members(r)}{proof}"
  )
 # Empty slots start after the occupied positions, not after distinct ranks.
 for rank in range(len(results)+1,6):
  remaining.append(f"{card_rank_icon(rank,champion['guild'])} Empty")
 if not remaining:
  remaining.append("-# All top five positions share first place.")
 if not compact:
  panel.add_item(ui.Separator())
 panel.add_item(ui.TextDisplay("\n".join(remaining)))


def board_proof_rows(blocks,*,force_menu=False):
 options={}
 for variant,results in blocks:
  for rank,r in competition_ranked(results):
   if is_private_proof(r["proof"]) and not proof_text(r):
    title=r["activity"] if variant=="Recent" or not pb_display_variant(r["activity"],variant) else variant
    options.setdefault(r["id"],(title,rank,fmt(r["ms"])))
 if not options:
  return []
 if not force_menu and len(blocks)==1 and len(options)<=5:
  return [ui.ActionRow(*(ProofButton(sid,label=f"Proof #{rank} · {time}")
                         for sid,(_,rank,time) in options.items()))]
 entries=list(options.items())
 chunks=[entries[offset:offset+25] for offset in range(0,len(entries),25)]
 return [ui.ActionRow(BoardProofSelect(index,[
  discord.SelectOption(label=f"{title} · #{rank} · {time}"[:100],value=str(sid))
  for sid,(title,rank,time) in chunk
 ],len(chunks))) for index,chunk in enumerate(chunks)]


class BossLeaderboard(PBLayoutView):
 def __init__(self,activity,blocks,*,omit=()):
  super().__init__(timeout=None)

  accent=RED if activity in ("Inferno","Fortis Colosseum","Fight Caves") else BLUE
  # Keep the boss title and PBs in one native Discord container.
  # Up to two variants fit the Discord 10-child limit.
  panel=ui.Container(accent_colour=accent)
  panel.add_item(ui.TextDisplay(
   f"## {activity_icon(activity)}{clean(activity)}"
  ))

  for index,(variant,results) in enumerate(blocks):
   if index:
    panel.add_item(ui.Separator())
   if len(blocks)>1:
    panel.add_item(ui.TextDisplay(f"### {clean(variant)}"))
   add_featured_ranking(panel,results,omit=omit)

  self.add_item(panel)

 @classmethod
 async def blocks(cls,g,activity):
  return [
    (
     variant,
     await store.ranking(
      g,
      "Bosses",
      activity,
      variant
     )
    )
    for variant in BOSSES[activity]
   ]

 @classmethod
 async def make(cls,g,activity):
  return cls(activity,await cls.blocks(g,activity))


class RaidLeaderboard(PBLayoutView):
 def __init__(self,activity,blocks,*,omit=(),show_title=True):
  super().__init__(timeout=None)

  title=f"## {activity_icon(activity)}{clean(activity)}"
  # A full bracket takes seven components. Compact brackets take five,
  # including the green badge. Eight populated brackets use all 40, so
  # merge the title and variant headings into existing displays in that case.
  title_components=2 if show_title else 0
  compact=title_components+sum(7 if results else 3 for _,results in blocks)>40
  merge_title=show_title and compact and 2+sum(5 if results else 2 for _,results in blocks)>40
  if show_title and not merge_title:
   heading=ui.Container(accent_colour=GOLD)
   heading.add_item(ui.TextDisplay(title))
   self.add_item(heading)

  for index,(variant,results) in enumerate(blocks):
   panel=ui.Container(accent_colour=GOLD)
   subtitle=f"### {clean(variant)}"
   if not compact:
    panel.add_item(ui.TextDisplay(subtitle))
   prefix=((title+"\n" if merge_title and index==0 else "")+subtitle+"\n"
           if compact else "")
   add_featured_ranking(panel,results,compact=compact,omit=omit,heading=prefix)
   self.add_item(panel)

 @classmethod
 async def blocks(cls,g,activity):
  return [
    (
     variant,
     await store.ranking(
      g,
      "Raids",
      activity,
      variant
     )
    )
    for variant in RAIDS[activity]
   ]

 @classmethod
 async def make(cls,g,activity):
  return cls(activity,await cls.blocks(g,activity))


def linked_board_view(factory,activity,blocks,*,show_title=True,text_limit=PB_PUBLIC_TEXT_LIMIT):
 if activity in TEAM_BOSS_SIZES:
  return fit_public_proof_links(
   lambda omit:factory(activity,blocks,omit=omit),
   ([r for _,rows in blocks for pos,r in competition_ranked(rows) if pos==rank] for rank in range(1,6)),
   activity,text_limit=text_limit,
  )
 if factory is not RaidLeaderboard:
  return factory(activity,blocks)
 return fit_public_proof_links(
  lambda omit:factory(activity,blocks,omit=omit,show_title=show_title),
  ([r for _,rows in blocks for pos,r in competition_ranked(rows) if pos==rank] for rank in range(1,6)),
  activity,text_limit=text_limit,
 )


def raid_continuation_label(activity,blocks):
 label=blocks[0][0] if blocks else ""
 # The Fractured Archive's 4-, 5-, and 6-Man cards follow consecutively.
 # Don't add a redundant jump link to a card already below this message.
 return None if activity=="The Fractured Archive" and label in ("4-Man","5-Man","6-Man") else label


def raid_board_page_plan(activity,blocks):
 full=RaidLeaderboard(activity,blocks)
 if pb_view_text_units(full)<=PB_PUBLIC_TEXT_LIMIT:
  return [(blocks[0][0],full)] if blocks else [("",full)]

 # Every continuation starts at a scale boundary and reuses the same gold
 # cards, posted consecutively without inter-page navigation links.
 groups=[]
 current=[]
 for block in blocks:
  show_title=not groups
  candidate=RaidLeaderboard(activity,current+[block],show_title=show_title)
  if (pb_view_text_units(candidate)<=PB_PUBLIC_TEXT_LIMIT
      and sum(1 for _ in candidate.walk_children())<=39):
   current.append(block)
   continue
  if current or show_title:
   groups.append(current)
  current=[block]
 if current:
  groups.append(current)
 return [
  (raid_continuation_label(activity,group),linked_board_view(
   RaidLeaderboard,activity,group,show_title=index==0,
   text_limit=PB_PUBLIC_TEXT_LIMIT,
  ))
  for index,group in enumerate(groups)
 ]


SNAPSHOT_CONTINUATION_KEY="__raid_snapshot__"
PB_FOOTER_KEY="__pb_footer__"


def snapshot_page_plan(leaders,recent):
 full=SnapshotPanel(leaders,recent)
 if pb_view_text_units(full)<=PB_PUBLIC_TEXT_LIMIT:
  return [("",full)]
 # Keep entire raid cards or the Recent PBs card together where possible.
 remain=[([raid],False) for raid in RAIDS]+[([],True)]
 groups=[]
 raids=[]
 recent_card=False
 for extra,with_recent in remain:
  candidate=SnapshotPanel(leaders,recent,activities=raids+extra,
                          show_title=not groups,include_recent=with_recent)
  if (raids or recent_card) and pb_view_text_units(candidate)>PB_PUBLIC_TEXT_LIMIT:
   groups.append((raids,recent_card))
   raids=[]
  raids=raids+extra
  recent_card=with_recent
 groups.append((raids,recent_card))
 plan=[]
 for index,(activities,with_recent) in enumerate(groups):
  selected=[leaders[raid] for raid in activities if leaders.get(raid)]
  def render(omit):
   return SnapshotPanel(leaders,recent,omit=omit,activities=activities,
                        show_title=index==0,include_recent=with_recent)
  view=fit_public_proof_links(
   render,([rows[0] for rows in selected],recent if with_recent else [],
           [r for rows in selected for r in rows[1:]]),"Raid Snapshot",
   text_limit=PB_PUBLIC_TEXT_LIMIT,
  )
  # The Recent PBs card is already directly below the raid entries.
  plan.append((activities[0] if activities else None,view))
 return plan


async def publish_raid_board_pages(channel,g,activity,message,blocks,mentions):
 return await publish_board_pages(channel,g,activity,message,raid_board_page_plan(activity,blocks),mentions)


async def publish_board_pages(channel,g,activity,message,plan,mentions):
 tracked={r["page"]:r for r in await store.raid_pages(g,activity)}
 saved=[message]
 if message is None:
  saved[0]=await channel.send(view=plan[0][1],allowed_mentions=mentions)
 # Send new pages in scale order. On an existing board, edit only the
 # tracked posts and keep its original directory destination.
 for i,(_,view) in enumerate(plan[1:],1):
  page=tracked.get(i)
  existing=None
  if page and page["channel"]==channel.id:
   try:
    existing=await channel.fetch_message(page["message"])
   except discord.NotFound:
    pass
  if existing is None:
   existing=await channel.send(view=view,allowed_mentions=mentions)
   await store.set_raid_page(g,activity,i,channel.id,existing.id)
  saved.append(existing)
 for i in reversed(range(len(plan))):
  _,view=plan[i]
  if i or message is not None or len(plan)>1:
   saved[i]=await edit_if_changed(saved[i],view=view,allowed_mentions=mentions,attachments=[])
 for i,page in tracked.items():
  if i<len(plan):
   continue
  if page["channel"]==channel.id:
   try:
    await channel.get_partial_message(page["message"]).delete()
   except discord.NotFound:
    pass
  await store.remove_raid_page(g,activity,i)
 return saved


def proof_attachment_name(r,path):
 return f"pb-{r['id']}-{path.name}"


def review_proof_media(message,filename):
 for component in message.components:
  for child in getattr(component,"children",()):
   file=getattr(child,"media",None) if getattr(child,"type",None)==discord.ComponentType.file else None
   url=getattr(file,"url",None)
   key=discord_attachment_key(url)
   if key and key[-1]==filename:
    return file
 return None


def is_proof_thread(thread,parent_id,guild_id):
 return (
  getattr(thread,"type",None)==discord.ChannelType.private_thread
  and getattr(thread,"parent_id",None)==parent_id
  and getattr(getattr(thread,"guild",None),"id",None)==guild_id
 )


async def proof_thread_for(guild_id):
 parent=bot.get_channel(REVIEW_ID) or await bot.fetch_channel(REVIEW_ID)
 if getattr(getattr(parent,"guild",None),"id",None)!=guild_id:
  raise ProofUnavailable("PB review channel belongs to another server")
 row=await store.one("SELECT * FROM proof_threads WHERE guild=?",(guild_id,))
 if row and row["parent"]==parent.id:
  try:
   thread=bot.get_channel(row["thread"]) or await bot.fetch_channel(row["thread"])
  except discord.NotFound:
   thread=None
  if thread is not None:
   if not is_proof_thread(thread,parent.id,guild_id):
    raise ProofUnavailable("Stored proof archive is not a private review thread")
   return thread

 def owned_archive(thread):
  return (is_proof_thread(thread,parent.id,guild_id) and thread.name==PROOF_THREAD_NAME
          and thread.owner_id==bot.user.id)

 thread=next((t for t in parent.threads if owned_archive(t)),None)
 if thread is None:
  # Reuse a bot-owned thread even if a restart interrupted saving its ID.
  async for candidate in parent.archived_threads(private=True,joined=True,limit=100):
   if owned_archive(candidate):
    thread=candidate
    break
 if thread is None:
  thread=await parent.create_thread(name=PROOF_THREAD_NAME,type=discord.ChannelType.private_thread,
                                     invitable=False,auto_archive_duration=60,
                                     reason="Keep approved PB proof files off the staff cards")
  logging.info("Created private PB Proof Archive thread %s under staff channel %s",thread.id,parent.id)
 if not is_proof_thread(thread,parent.id,guild_id):
  raise ProofUnavailable("Discord did not return the requested private thread")
 await store.save_proof_thread(guild_id,parent.id,thread.id)
 return thread


async def cache_proof_from_thread(r,path):
 if r["status"]!="approved" or r["review_channel"]!=REVIEW_ID or not REVIEW_ID:
  return False
 async with PROOF_THREAD_LOCK:
  if PROOF_THREAD_RETRY_AT.get(r["guild"],0)>asyncio.get_running_loop().time():
   return False
  try:
   thread=await proof_thread_for(r["guild"])
   filename=proof_attachment_name(r,path)
   row=await store.one("SELECT * FROM proof_thread_messages WHERE guild=? AND proof=?",
                       (r["guild"],r["proof"]))
   existing=None
   if row and row["thread"]==thread.id:
    try:
     existing=await thread.fetch_message(row["message"])
    except discord.NotFound:
     pass
   if existing and existing.author.id!=bot.user.id:
    raise ProofUnavailable("Proof archive message is not owned by the bot")
   attachment=next((a for a in existing.attachments if a.filename==filename),None) if existing else None
   is_new=attachment is None
   if is_new:
    file=discord.File(path,filename=filename)
    try:
     existing=await thread.send(f"Approved PB #{r['id']}",file=file,silent=True,
                                 allowed_mentions=discord.AllowedMentions.none())
    finally:
     file.close()
    attachment=next((a for a in existing.attachments if a.filename==filename),None)
    if attachment:
     # Keep the reference even if the CDN has a transient error right after upload.
     await store.save_proof_message(r["guild"],r["proof"],thread.id,existing.id)
   key=discord_attachment_key(attachment.url) if attachment else None
   if not key or key[0]!="attachments" or int(key[1])!=thread.id:
    return False
   if (is_new or not discord_attachment_key(PUBLIC_PROOF_URLS.get(r["proof"]))) and not await count_reachable_proof_images([attachment.url],allow_video=True):
    logging.warning("Thread proof for PB #%s did not pass the CDN check",r["id"])
    return False
   return cache_public_attachment(r["proof"],attachment)
  except (discord.Forbidden,ProofUnavailable) as exc:
   PROOF_THREAD_RETRY_AT[r["guild"]]=asyncio.get_running_loop().time()+300
   logging.warning("PB archive thread unavailable for guild %s (%s). Keeping the existing proof layout.",
                   r["guild"],type(exc).__name__)
  except (discord.HTTPException,OSError,aiosqlite.Error):
   logging.exception("Could not refresh PB #%s from the archive thread",r["id"])
  return False


async def cache_proof_from_review(r,path):
 if await cache_proof_from_thread(r,path):
  return
 await cache_legacy_review_proof(r,path)


async def cache_legacy_review_proof(r,path):
 # Back public image links with the approved record's existing staff message.
 # The clickable link is to the signed image, not to the restricted channel.
 if r["status"]!="approved" or not r["review_channel"] or not r["review_message"]:
  return
 filename=proof_attachment_name(r,path)
 try:
  channel=bot.get_channel(r["review_channel"]) or await bot.fetch_channel(r["review_channel"])
  message=await channel.fetch_message(r["review_message"])
  if message.author.id!=bot.user.id:
   return
  existing=next((a for a in message.attachments if a.filename==filename),None)
  if existing is None:
   existing=review_proof_media(message,filename)
  if existing is None:
   if len(message.attachments)>=10:
    return
   await store.unmark_proof_button_card(r["guild"],r["review_message"])
   file=discord.File(path,filename=filename)
   try:
    message=await message.edit(view=Review(r,archived_filename=filename),
                               attachments=[*message.attachments,file],
                               allowed_mentions=discord.AllowedMentions.none())
   finally:
    file.close()
   existing=next((a for a in message.attachments if a.filename==filename),None)
   if existing is None:
    existing=review_proof_media(message,filename)
  if existing:
   cache_public_attachment(r["proof"],existing)
  else:
   logging.warning("Discord did not return an attached image for PB #%s",r["id"])
 except (discord.HTTPException,OSError):
  logging.exception("Unable to refresh proof image for PB #%s",r["id"])


async def restore_staff_proof_cards(guild_id):
 # Remove a legacy tile only after the leaderboards and snapshot have been
 # updated to point to the new thread copy. Files on disk are never removed.
 rows=await store.all("""SELECT s.*,t.thread AS archive_thread FROM submissions s
    LEFT JOIN proof_thread_messages t ON t.guild=s.guild AND t.proof=s.proof
    LEFT JOIN proof_button_cards b ON b.guild=s.guild AND b.message=s.review_message
    WHERE b.message IS NULL AND s.guild=? AND s.review_channel=? AND s.review_message IS NOT NULL
    AND s.proof IS NOT NULL AND s.proof<>''
    ORDER BY CASE WHEN s.id=71 THEN 0 ELSE 1 END,s.id""",(guild_id,REVIEW_ID))
 if not rows:
  return
 try:
  channel=bot.get_channel(REVIEW_ID) or await bot.fetch_channel(REVIEW_ID)
 except discord.HTTPException:
  logging.exception("Unable to read PB staff review channel")
  return

 updated=0
 for r in rows:
  path=archive_path(DBPATH,r["proof"])
  external=not is_private_proof(r["proof"]) and valid_url(r["proof"])
  if not path and not external:
   continue
  if path and not path.is_file():
   continue
  try:
   msg=await channel.fetch_message(r["review_message"])
   if msg.author.id!=bot.user.id:
    continue
   view=ui.LayoutView.from_message(msg)
   if any(getattr(item,"custom_id",None)==f"pb:proof:view:{r['id']}" for item in view.walk_children()):
    # An approved card can temporarily fall back to an attachment if the
    # archive thread is unavailable. Keep it eligible for a later cleanup.
    if not path or r["archive_thread"]:
     await store.mark_proof_button_card(guild_id,msg.id)
    continue
   if path:
    if not review_proof_media(msg,proof_attachment_name(r,path)):
     continue
    url=PUBLIC_PROOF_URLS.get(r["proof"])
    key=discord_attachment_key(url)
    if not key or int(key[1])!=r["archive_thread"] or proof_link_needs_refresh(
        url,datetime.now(timezone.utc).timestamp()):
     # Older tiles no longer on the leaderboard still get a thread copy.
     # Defer removal to the next successful board/snapshot refresh.
     if await cache_proof_from_thread(r,path):
      logging.info("Staged an older PB #%s proof for the next staff card refresh",r["id"])
     continue
   fresh=await Review.make(r)
   result=await msg.edit(view=fresh,allowed_mentions=discord.AllowedMentions.none(),
                         **({"attachments":[]} if path else {}))
   rendered=ui.LayoutView.from_message(result)
   if (any(getattr(item,"custom_id",None)==f"pb:proof:view:{r['id']}" for item in rendered.walk_children())
       and not any(isinstance(item,ui.File) for item in rendered.walk_children())):
    await store.mark_proof_button_card(guild_id,msg.id)
    updated+=1
    if r["id"]==71:
     logging.info("Verified PB #71 approved staff card: View Proof button present, file tile absent")
  except discord.NotFound:
   continue
  except discord.HTTPException:
   logging.exception("Could not restore View Proof on staff PB #%s",r["id"])
 logging.info("PB staff proof card refresh complete for guild %s: restored=%s",guild_id,updated)


async def publish_missing_added_boss_boards(channel,g,records):
 """Add the new boards to an existing panel without reposting old bosses."""
 tracked={row["activity"] for row in records}
 for activity in sorted(ADDED_BOSSES,key=str.casefold):
  if activity in tracked:
   continue
  try:
   board=await write_linked_board(channel,g,activity,silent=True)
   try:
    await store.set_boss_board(g,activity,channel.id,board.id)
   except aiosqlite.Error:
    await delete_public_board_post(channel,board.id)
    raise
   logging.info("Published new PB board %s message=%s variants=%s",activity,board.id,BOSSES[activity])
  except (discord.HTTPException,aiosqlite.Error):
   logging.exception("Unable to publish the new PB board for %s",activity)
 return await store.boss_boards(g)


async def write_linked_board(channel,g,activity,message=None,*,archived_only=False,published=None,silent=False):
 factory=BossLeaderboard if activity in BOSSES else RaidLeaderboard
 async with PUBLIC_PROOF_LOCK:
  blocks=await factory.blocks(g,activity)
  proofs={}
  for _,results in blocks:
   for r in results:
    if r["status"]!="approved":
     continue
    path=archive_path(DBPATH,r["proof"])
    if path and path.is_file():
     proofs.setdefault(r["proof"],(r,path))
  if archived_only and not proofs:
   return
  if isinstance(message,int):
   message=await channel.fetch_message(message)
  at=datetime.now(timezone.utc).timestamp()
  for ref,(r,path) in proofs.items():
   if proof_link_needs_refresh(PUBLIC_PROOF_URLS.get(ref),at):
    await cache_proof_from_review(r,path)
  mentions=discord.AllowedMentions.none()
  if factory is RaidLeaderboard:
   messages=await publish_raid_board_pages(channel,g,activity,message,blocks,mentions)
  else:
   view=linked_board_view(factory,activity,blocks)
   saved=(await channel.send(view=view,allowed_mentions=mentions,**({"silent":True} if silent else {})) if message is None
          else await edit_if_changed(message,view=view,allowed_mentions=mentions,attachments=[]))
   messages=[saved]
  if published is not None:
   published.extend(messages)
  return messages[0]


def public_board_tail_to_reflow(roots,pages):
 """Find the first leaderboard whose tracked pages aren't in place."""
 extra={}
 for page in sorted(pages,key=lambda row:row["page"]):
  extra.setdefault(page["activity"],[]).append(page["message"])
 closing_keys=(SNAPSHOT_CONTINUATION_KEY,PB_FOOTER_KEY)
 closing=[(key,roots[key]) for key in closing_keys if key in roots]
 names=[key for key in PB_DIRECTORY_ORDER if key in roots]
 unlisted=sorted(((key,row) for key,row in roots.items()
                  if key not in closing_keys and key not in PB_DIRECTORY_ORDER),
                 key=lambda item:item[1]["message"])
 ordered=[(key,roots[key]) for key in names]+unlisted+closing
 for i,(key,root) in enumerate(ordered):
  ids=[root["message"],*extra.get(key,())]
  following=ordered[i+1][1]["message"] if i+1<len(ordered) else None
  if ids!=sorted(set(ids)) or (following is not None and ids[-1]>=following):
   if following is not None and following<=root["message"] and ids==sorted(set(ids)):
    return [activity for activity,_ in ordered[i+1:]]
   return [activity for activity,_ in ordered[i:]]
 return []


async def public_tail_views(g,key):
 if key==SNAPSHOT_CONTINUATION_KEY:
  leaders={raid:await store.raid_top3(g,raid) for raid in RAIDS}
  return snapshot_page_plan(leaders,await store.recent_approved(g,3))
 if key in RAIDS:
  return raid_board_page_plan(key,await RaidLeaderboard.blocks(g,key))
 return [("",linked_board_view(BossLeaderboard,key,await BossLeaderboard.blocks(g,key)))]


async def delete_public_board_post(channel,sid):
 try:
  msg=await channel.fetch_message(sid)
  if msg.author.id!=bot.user.id:
   logging.warning("Left a non-Novus post untouched during board reordering: %s",sid)
   return
  await msg.delete()
 except discord.NotFound:
  pass


async def publish_public_board_tail(channel,g,tail,roots,pages,home):
 """Stage all replacements before switching the directory or retiring posts."""
 staged=[]
 replacements={}
 mentions=discord.AllowedMentions.none()
 try:
  for key in tail:
   if key==PB_FOOTER_KEY:
    msg=await channel.send(
     pb_scroll_to_top_text(f"https://discord.com/channels/{g}/{home['channel']}/{home['message']}"),
     allowed_mentions=mentions,silent=True,
    )
    staged.append(msg)
    replacements[key]=[msg.id]
    continue
   plan=await public_tail_views(g,key)
   messages=[]
   for _,view in plan:
    msg=await channel.send(view=view,allowed_mentions=mentions,silent=True)
    messages.append(msg)
    staged.append(msg)
   replacements[key]=[msg.id for msg in messages]
  replaced=set(tail)
  superseded={roots[key]["message"] for key in replaced}
  superseded.update(page["message"] for page in pages if page["activity"] in replaced)
  await store.switch_public_board_tail(g,channel.id,replacements,superseded)
 except Exception:
  for msg in reversed(staged):
   try:
    await msg.delete()
   except discord.HTTPException:
    logging.warning("Could not remove a staged PB post after reordering failed: %s",msg.id)
  raise
 return replacements


async def repair_public_board_order(g):
 if g!=NOVUS_GUILD_ID:
  return
 async with PUBLIC_PROOF_LOCK:
  try:
   footer=await store.footer(g)
   snapshot=await store.snapshot_panel(g)
   home=await store.panel(g)
   directory=await store.boss_panel(g)
   if not all((footer,snapshot,home,directory)):
    return
   ch=home["channel"]
   roots={r["activity"]:r for r in await store.boss_boards(g)
          if r["activity"] in RAIDS or r["activity"] in BOSSES}
   roots.update({SNAPSHOT_CONTINUATION_KEY:snapshot,PB_FOOTER_KEY:footer})
   pages=await store.raid_pages(g)
   if any(row["channel"]!=ch for row in [*roots.values(),*pages,directory]):
    return
   tail=public_board_tail_to_reflow(roots,pages)
   retired=await store.superseded_public_posts(g,ch)
   if not tail and not retired:
    return
   channel=bot.get_channel(ch) or await bot.fetch_channel(ch)
   directory_msg=await channel.fetch_message(directory["message"])
   if directory_msg.author.id!=bot.user.id:
    logging.warning("Skipped PB reordering because the directory isn't owned by Novus Apex")
    return
   if tail:
    logging.info("Putting PB boards and continuation pages in directory order starting at %s",tail[0])
    await publish_public_board_tail(channel,g,tail,roots,pages,home)
   boards=await store.boss_boards(g)
   links=pb_directory_links(g,boards)
   mentions=discord.AllowedMentions.none()
   await directory_msg.edit(view=BossDirectory(links,page=2),allowed_mentions=mentions)
   if retired or PB_DIRECTORY_FIRST_ACTIVITIES.intersection(tail):
    home_msg=await channel.fetch_message(home["message"])
    view=await public_home_view(g,records=boards,directory=directory)
    await home_msg.edit(**view.edit_options(home_msg),allowed_mentions=mentions)
   for old in await store.superseded_public_posts(g,ch):
    try:
     await delete_public_board_post(channel,old["message"])
     await store.forget_superseded_public_post(g,ch,old["message"])
    except discord.HTTPException:
     logging.exception("Could not retire superseded PB post %s",old["message"])
   updated_roots={r["activity"]:r for r in boards if r["activity"] in roots}
   new_footer=await store.footer(g)
   updated_roots.update({SNAPSHOT_CONTINUATION_KEY:await store.snapshot_panel(g),PB_FOOTER_KEY:new_footer})
   updated_pages=await store.raid_pages(g)
   pending=await store.superseded_public_posts(g,ch)
   valid=not public_board_tail_to_reflow(updated_roots,updated_pages) and not pending
   tfa=updated_roots.get("The Fractured Archive")
   tfa_pages=[r["message"] for r in updated_pages if r["activity"]=="The Fractured Archive"]
   if valid and tfa and tfa_pages:
    main=await channel.fetch_message(tfa["message"])
    following=[msg async for msg in channel.history(
     after=discord.Object(id=main.id),oldest_first=True,limit=len(tfa_pages),
    )]
    adjacent=[msg.id for msg in following]==tfa_pages
    valid=valid and adjacent
    text="\n".join(old_announcement_text(msg) for msg in [main,*following])
    bottom=await channel.fetch_message(new_footer["message"])
    expected_top=pb_scroll_to_top_text(f"https://discord.com/channels/{g}/{ch}/{home['message']}")
    logging.info("Verified TFA pages beside their scales: channel=%s main=%s continuation=%s adjacent=%s proof_links=%s footer=%s footer_link_ok=%s",
                 ch,main.id,tfa_pages,adjacent,text.count("[Proof]("),bottom.id,bottom.content==expected_top)
   logging.info("PB continuation channel order verified=%s footer=%s pending_cleanup=%s",
                valid,new_footer["message"],len(pending))
   if valid and all(boss in updated_roots for boss in ADDED_BOSSES):
    logging.info("Verified new PB boards in channel order: %s",
                 [(boss,updated_roots[boss]["message"])
                  for boss in PB_DIRECTORY_ORDER if boss in ADDED_BOSSES])
  except (discord.HTTPException,aiosqlite.Error):
   logging.exception("Unable to restore chronological PB board order")


async def count_reachable_proof_images(urls,*,allow_video=False):
 async def probe(session,url):
  try:
   async with session.get(url,headers={"Range":"bytes=0-31"},allow_redirects=False) as response:
    kinds=("image/","video/") if allow_video else ("image/",)
    return response.status in (200,206) and response.content_type.startswith(kinds)
  except (aiohttp.ClientError,asyncio.TimeoutError):
   return False

 async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
  return sum(await asyncio.gather(*(probe(session,url) for url in urls)))


async def refresh_live_proof_links():
 """Rotate signed Discord links before expiration using the original attached files."""
 while not bot.is_closed():
  await asyncio.sleep(PROOF_LINK_REFRESH_SECONDS)
  for guild in bot.guilds:
   try:
    boards=await store.boss_boards(guild.id)
   except aiosqlite.Error:
    logging.exception("Unable to read PB boards for %s",guild.id)
    continue
   proof_boards_ok=True
   for board in boards:
    activity=board["activity"]
    if activity not in BOSSES and activity not in RAIDS:
     continue
    try:
     channel=bot.get_channel(board["channel"]) or await bot.fetch_channel(board["channel"])
     await write_linked_board(channel,guild.id,activity,board["message"],archived_only=True)
    except (discord.HTTPException,OSError,aiosqlite.Error):
     proof_boards_ok=False
     logging.exception("Unable to rotate proof links for %s",activity)
   try:
    if await refresh_proof_snapshot(guild.id) and proof_boards_ok:
     await repair_public_board_order(guild.id)
     await restore_staff_proof_cards(guild.id)
   except aiosqlite.Error:
    logging.exception("Unable to read PB snapshot or staff cards for %s",guild.id)


class RaidBrowser(PBLayoutView):
 def __init__(self,g,raid_index,variant_index,results):
  super().__init__(timeout=900)
  self.g=g
  self.raid_index=raid_index
  self.variant_index=variant_index

  activities=list(RAIDS)
  activity=activities[raid_index]
  variants=RAIDS[activity]
  variant=variants[variant_index]

  panel=ui.Container(accent_colour=GOLD)
  panel.add_item(ui.TextDisplay(
   f"## ✦ NOVUS · {activity_icon(activity)}{clean(activity)}"
  ))

  raid_row=ui.ActionRow()
  for idx,name in enumerate(activities):
   button=ui.Button(
    label=RAID_LABELS[name],
    emoji=discord.PartialEmoji.from_str(check()) if idx==raid_index else None,
    style=(
     discord.ButtonStyle.primary if idx==raid_index
     else discord.ButtonStyle.secondary
    )
   )
   async def switch_raid(i,target=idx):
    await i.response.edit_message(
     view=await RaidBrowser.make(self.g,target,0)
    )
   button.callback=switch_raid
   raid_row.add_item(button)
  panel.add_item(raid_row)

  panel.add_item(ui.Separator())
  variant_select=ui.Select(
   placeholder="Filter by mode / team size",
   min_values=1,
   max_values=1,
   options=[
    discord.SelectOption(
     label=name,
     value=str(idx),
     default=idx==variant_index
    )
    for idx,name in enumerate(variants)
   ]
  )
  async def choose_variant(i):
   target=int(variant_select.values[0])
   await i.response.edit_message(
    view=await RaidBrowser.make(self.g,self.raid_index,target)
   )
  variant_select.callback=choose_variant
  variant_row=ui.ActionRow()
  variant_row.add_item(variant_select)
  panel.add_item(variant_row)

  rankings=ui.Container(accent_colour=BLUE)
  rankings.add_item(ui.TextDisplay(
   f"### {clean(variant)}"
  ))
  rankings.add_item(ui.Separator())

  add_featured_ranking(rankings,results)

  shortcuts=ui.ActionRow()
  submit=ui.Button(label="Submit Raid PB",style=discord.ButtonStyle.success)
  rules=ui.Button(label="PB Rules",style=discord.ButtonStyle.danger)
  bosses=ui.Button(label="Bosses",style=discord.ButtonStyle.secondary)

  async def open_submit(i):
   await i.response.send_modal(RaidSubmitModal(activity))
  async def open_rules(i):
   await i.response.send_modal(RulesModal())
  async def open_bosses(i):
   await i.response.edit_message(view=await Browser.make(self.g,"Bosses",0))

  submit.callback=open_submit
  rules.callback=open_rules
  bosses.callback=open_bosses
  shortcuts.add_item(submit)
  shortcuts.add_item(rules)
  shortcuts.add_item(bosses)
  rankings.add_item(shortcuts)

  self.add_item(panel)
  self.add_item(rankings)
  for row in board_proof_rows([(variant,results)]):
   self.add_item(row)

 @classmethod
 async def make(cls,g,raid_index,variant_index):
  activities=list(RAIDS)
  raid_index%=len(activities)
  activity=activities[raid_index]
  variants=RAIDS[activity]
  variant_index%=len(variants)
  variant=variants[variant_index]
  results=await store.ranking(g,"Raids",activity,variants[variant_index])
  return cls(g,raid_index,variant_index,results)


class Browser(PBLayoutView):
 def __init__(self,g,cat,index,blocks):
  super().__init__(timeout=900)
  self.g=g
  self.cat=cat
  self.index=index
  activities=CATS[cat]
  name=list(activities)[index]

  panel=ui.Container(accent_colour=GOLD)
  panel.add_item(ui.TextDisplay(
   f"## ✦ NOVUS · {clean(name)}"
  ))

  tabs=ui.ActionRow()
  raids=ui.Button(label="Raids",style=discord.ButtonStyle.secondary)
  bosses=ui.Button(label="Bosses",style=discord.ButtonStyle.primary)
  async def show_raids(i):
   await i.response.edit_message(view=await RaidBrowser.make(self.g,0,0))
  async def show_bosses(i):
   await i.response.edit_message(view=await Browser.make(self.g,"Bosses",0))
  raids.callback=show_raids
  bosses.callback=show_bosses
  tabs.add_item(raids)
  tabs.add_item(bosses)
  panel.add_item(tabs)
  panel.add_item(ui.Separator())

  rankings=ui.Container(accent_colour=BLUE)
  for pos,(variant,results) in enumerate(blocks):
   if pos:
    rankings.add_item(ui.Separator())
   if variant!="Standard":
    rankings.add_item(ui.TextDisplay(f"### {clean(variant)}"))
   add_featured_ranking(rankings,results)

  shortcuts=ui.ActionRow()
  submit=ui.Button(label="Submit Boss PB",style=discord.ButtonStyle.success)
  rules=ui.Button(label="PB Rules",style=discord.ButtonStyle.danger)
  async def open_submit(i):
   await i.response.send_modal(BossSubmitModal())
  async def open_rules(i):
   await i.response.send_modal(RulesModal())
  submit.callback=open_submit
  rules.callback=open_rules
  shortcuts.add_item(submit)
  shortcuts.add_item(rules)
  rankings.add_item(shortcuts)

  self.add_item(panel)
  self.add_item(rankings)
  for row in board_proof_rows(blocks):
   self.add_item(row)

 @classmethod
 async def make(cls,g,cat,index):
  names=list(CATS[cat])
  index%=len(names)
  activity=names[index]
  return cls(
   g,cat,index,[
    (variant,await store.ranking(g,cat,activity,variant))
    for variant in CATS[cat][activity]
   ]
  )


def submitted_review_members(r):
 return public_members(r)


async def verify_royal_titans_35_public(guild,channel,message_id):
 record=await store.one("SELECT * FROM submissions WHERE guild=? AND id=35",(guild.id,))
 if not record or not is_royal_titans_35(record) or record["status"]!="approved":
  return
 message=await channel.fetch_message(message_id)
 expected=public_members(record)
 if any(expected in line and fmt(record["ms"]) in line
        for line in old_announcement_text(message).splitlines()):
  logging.info(
   "Verified Royal Titans #35 public roster in Discord: message=%s time=%s roster=%s",
   message_id,fmt(record["ms"]),expected,
  )
 else:
  logging.warning("Royal Titans #35 public roster not present on message=%s",message_id)


def royal_titans_35_ready_to_refresh(r):
 """Match only the existing review; never change roster or approval state."""
 if not r:return False
 return (
  is_royal_titans_35(r)
  and r["status"] in ("pending","awaiting_proof","approved")
  and r["review_message"]==1570207527088431165
 )


async def refresh_royal_titans_35_review_once():
 """Update the existing Royal Titans #35 review, no team DB or rank changes."""
 await asyncio.sleep(5)
 key="royal_titans_35_refresh_shared_roster_v4"
 try:
  await ensure_migration_table()
  done=await store.one(
   "SELECT name FROM one_time_pb_migrations WHERE name=?",(key,)
  )
  if done:return
  record=await store.one("SELECT * FROM submissions WHERE id=?",(35,))
  if not royal_titans_35_ready_to_refresh(record):
   logging.warning(
    "Skipped Royal Titans #35 review refresh: record status or identity "
    "changed (status=%s id=%s category=%s activity=%s variant=%s time=%s date=%s review=%s)",
    record["status"] if record else None,
    record["id"] if record else None,
    record["category"] if record else None,
    record["activity"] if record else None,
    record["variant"] if record else None,
    record["ms"] if record else None,
    record["pb_date"] if record else None,
    record["review_message"] if record else None
   )
   return
  if GUILD_ID and record["guild"]!=GUILD_ID:
   logging.warning("Skipped Royal Titans #35 review refresh: guild mismatch")
   return
  channel=bot.get_channel(record["review_channel"]) or await bot.fetch_channel(
   record["review_channel"]
  )
  message=await channel.fetch_message(record["review_message"])
  if message.author.id!=bot.user.id:
   logging.warning("Skipped Royal Titans #35: review message belongs to another user")
   return
  await message.edit(
   view=await Review.make(record),
   allowed_mentions=discord.AllowedMentions.none()
  )
  async with store.lock:
   await store.conn.execute(
    "INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES(?,?)",
    (key,now())
   )
   await store.conn.commit()
  logging.info(
   "Royal Titans #35 review roster updated in place (message=%s)",
   message.id
  )
 except discord.HTTPException:
  logging.exception("Failed to update Royal Titans #35 existing review message")
 except Exception:
  logging.exception("Unexpected Royal Titans #35 review refresh error")


def staff_pb_detail_item(record):
 """Match public announcements: separate the label from the time heading."""
 label=ui.TextDisplay("-# SUBMITTED PB")
 details=ui.TextDisplay(
  f"## {fmt(record['ms'])}\n"
  "-# PB DATE\n"
  f"**{clean(record['pb_date'] or 'Staff to verify from dated proof')}**"
 )
 thumbnail=pb_boss_thumbnail(record["activity"])
 if thumbnail is not None:
  return ui.Section(label,details,accessory=thumbnail)
 return ui.TextDisplay(label.content+"\n"+details.content)


def staff_pb_details_are_split(view,record):
 expected=staff_pb_detail_item(record)
 if isinstance(expected,ui.Section):
  return any(
   isinstance(item,ui.Section) and isinstance(item.accessory,ui.Thumbnail)
   and len(item.children)==2
   and all(isinstance(child,ui.TextDisplay) for child in item.children)
   and [child.content for child in item.children]==[child.content for child in expected.children]
   for item in view.walk_children()
  )
 return any(isinstance(item,ui.TextDisplay) and item.content==expected.content
            for item in view.walk_children())


class Review(PBLayoutView):
 def __init__(self,r,leader=None,placement=None,*,archived_filename=None):
  active=r["status"] in ("pending","awaiting_proof")
  super().__init__(timeout=None if active else 60)
  self.sid=r["id"]
  status=r["status"].replace("_"," ").title()
  status_style={
   "pending":discord.ButtonStyle.secondary,
   "awaiting_proof":discord.ButtonStyle.primary,
   "approved":discord.ButtonStyle.success,
   "denied":discord.ButtonStyle.danger,
  }.get(r["status"],discord.ButtonStyle.secondary)

  panel=ui.Container(accent_colour=GOLD)
  status_badge=ui.Button(
   label=status,
   style=status_style,
   disabled=True,
   custom_id=f"pb:status:{self.sid}"
  )
  panel.add_item(
   ui.Section(
    ui.TextDisplay(
     f"## ✦ NOVUS | PB REVIEW\n"
     f"## {pb_activity_label(r['activity'],r['variant'])}\n"
     f"-# Submission #{r['id']} · Submitted by {submitted_review_members(r)}"
    ),
    accessory=status_badge
   )
  )

  panel.add_item(ui.Separator())
  panel.add_item(staff_pb_detail_item(r))
  if active:
   if not leader:
    difference="First record for this leaderboard"
   elif r["ms"]<leader["ms"]:
    difference=f"{fmt(leader['ms']-r['ms'])} faster than current #1"
   elif r["ms"]>leader["ms"]:
    difference=f"{fmt(r['ms']-leader['ms'])} behind current #1"
   else:
    difference="Tied with current #1"
   label=(f"NEW #{placement}" if isinstance(placement,int) else
          "NO RANK CHANGE" if placement=="unchanged" else "OUTSIDE TOP 5")
   panel.add_item(ui.Section(
    ui.TextDisplay(f"-# {difference}"),
    accessory=ui.Button(label=label,disabled=True,
     style=discord.ButtonStyle.success if placement==1 else discord.ButtonStyle.secondary,
     custom_id=f"pb:placement:{self.sid}")
   ))
   panel.add_item(ui.Separator())
   panel.add_item(ui.TextDisplay(
    "-# CURRENT #1\n" +
    (f"**{review_members(leader)}** · **{fmt(leader['ms'])}**" if leader else "No approved record yet.")
   ))

  p=r["proof"]
  if archived_filename:
   panel.add_item(ui.File(f"attachment://{archived_filename}"))
  elif is_private_proof(p):
   panel.add_item(ui.ActionRow(ProofButton(r["id"])))
  elif p and valid_url(p):
   panel.add_item(ui.ActionRow(ProofButton(r["id"])))
  else:
   panel.add_item(
    ui.TextDisplay(
     "### PROOF\n"
     "-# Awaiting proof."
    )
   )

  if active:
   panel.add_item(ui.Separator())
   decision_row=ui.ActionRow()
   approve=ui.Button(
    label="Approve",
    style=discord.ButtonStyle.success,
    custom_id=f"pb:review:approve:{self.sid}"
   )
   deny=ui.Button(
    label="Deny",
    style=discord.ButtonStyle.danger,
    custom_id=f"pb:review:deny:{self.sid}"
   )
   async def approve_clicked(i):
    if not is_staff(i):
     return await notice(i, False, "Staff only.",ephemeral=True)
    latest=await store.one("SELECT * FROM submissions WHERE id=? AND guild=?",(self.sid,i.guild_id))
    if not latest or latest["status"] not in ("pending","awaiting_proof"):
     return await notice(i,False,"This PB has already been resolved.",ephemeral=True)
    if not valid_tick_time(latest["ms"]):
     return await notice(i,False,"This older PB has an invalid stored tick time. Request a new submission.",ephemeral=True)
    hint=await store.one("SELECT suggested_date FROM pb_proof_dates WHERE proof=?",(latest["proof"],))
    suggested=hint["suggested_date"] if hint else None
    return await i.response.send_modal(ApprovePBDateModal(self.sid,suggested,latest["proof"]))
   async def deny_clicked(i):
    if not is_staff(i):
     return await notice(i,False,"Staff only.",ephemeral=True)
    return await i.response.send_modal(DenyPBModal(self.sid))
   approve.callback=approve_clicked
   deny.callback=deny_clicked
   request=ui.Button(
    label="Request Proof",
    style=discord.ButtonStyle.primary,
    custom_id=f"pb:review:request:{self.sid}"
   )
   async def request_clicked(i):await decide(i,self.sid,"request")
   request.callback=request_clicked
   decision_row.add_item(approve)
   decision_row.add_item(deny)
   decision_row.add_item(request)
   panel.add_item(decision_row)

  self.add_item(panel)

 @classmethod
 async def make(cls,r,*,archived_filename=None):
  leader=None
  placement=None
  if r["status"] in ("pending","awaiting_proof"):
   rows=await store.all(
    """SELECT * FROM submissions WHERE guild=? AND category=? AND activity=? AND variant=?
    AND status='approved' ORDER BY ms,id""",
    (r["guild"],r["category"],r["activity"],r["variant"])
   )
   leader=rows[0] if rows else None
   candidates=sorted([*rows,r],key=lambda entry:(entry["ms"],entry["id"]))
   unique_fn=(unique_solo_results if r["category"]=="Bosses"
              and solo_boss_variant(r["activity"],r["variant"]) else unique_team_results)
   projected=unique_fn(candidates,5)
   placement=next((i for i,item in competition_ranked(projected) if item["id"]==r["id"]),None)
   if placement is None:
    all_unique=unique_fn(candidates,len(candidates))
    placement="unchanged" if not any(item["id"]==r["id"] for item in all_unique) else "outside"
  return cls(r,leader,placement,archived_filename=archived_filename)


BOARD_REFRESH_LOCKS={}
async def refresh_panel(g,activity=None):
 async with BOARD_REFRESH_LOCKS.setdefault(g,asyncio.Lock()):
  pending=await store.all("SELECT * FROM pb_refresh_pending WHERE guild=?",(g,))
  selected=[r for r in pending if activity is None or r["activity"]==activity]
  success=await _refresh_panel(g,activity)
  if success:
   async with store.lock:
    for row in selected:
     await store.conn.execute("DELETE FROM pb_refresh_pending WHERE guild=? AND activity=? AND generation=?",(g,row["activity"],row["generation"]))
    await store.conn.commit()
  return success

async def _refresh_panel(g,activity=None):
 success=True
 home=await store.panel(g)
 if home:
  try:
   ch=bot.get_channel(home["channel"]) or await bot.fetch_channel(home["channel"])
   msg=await ch.fetch_message(home["message"])
   view=await public_home_view(g)
   await msg.edit(
    **view.edit_options(msg),
    allowed_mentions=discord.AllowedMentions.none()
   )
  except discord.HTTPException:
   success=False
   logging.exception("Unable to refresh PB points panel")

 if g==NOVUS_GUILD_ID:
  raids=await store.raid_panel(g)
  if raids:
   try:
    ch=bot.get_channel(raids["channel"]) or await bot.fetch_channel(raids["channel"])
    msg=await ch.fetch_message(raids["message"])
    view=await RaidTop10.make(g)
    await msg.edit(**view.edit_options(msg),allowed_mentions=discord.AllowedMentions.none())
   except discord.HTTPException:
    success=False
    logging.exception("Unable to refresh raids-only PB Top 10 panel")

 if activity in BOSSES:
  public_activities=[("Bosses",activity)]
 elif activity in RAIDS:
  public_activities=[("Raids",activity)]
 else:
  public_activities=(
   [("Bosses",name) for name in BOSSES]
   + [("Raids",name) for name in RAIDS]
  )

 for category,name in public_activities:
  tracked=await store.boss_board(g,name)
  if not tracked:
   continue
  try:
   ch=bot.get_channel(tracked["channel"]) or await bot.fetch_channel(tracked["channel"])
   msg=await ch.fetch_message(tracked["message"])
   await write_linked_board(ch,g,name,msg)
  except discord.HTTPException:
   success=False
   logging.exception(
    "Unable to refresh public PB board for %s",
    name
   )

 if not await refresh_proof_snapshot(g):
  success=False
 await repair_public_board_order(g)
 return success


async def refresh_existing_staff_review_cards_once():
 """Restyle all previously posted review messages in place without touching PB records.

 Keep their status, review controls and proof attachments intact. Retry any
 transient failures after the Discord old-message edit limit resets.
 """
 all_complete=True
 for guild in bot.guilds:
  operation=f"staff_review_boss_thumbnail_compact_v3_{guild.id}_{pb_activity_emoji_revision()}"
  if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(operation,)):
   continue
  rows=await store.all(
   "SELECT * FROM submissions WHERE guild=? AND review_channel IS NOT NULL "
   "AND review_message IS NOT NULL ORDER BY review_message DESC, id DESC",(guild.id,)
  )
  updated=already=missing=failed=0
  for r in rows:
   try:
    channel=bot.get_channel(r["review_channel"]) or await bot.fetch_channel(r["review_channel"])
    msg=await channel.fetch_message(r["review_message"])
    if not bot.user or msg.author.id!=bot.user.id:
     logging.warning("Skipping review PB #%s not authored by the Novus bot",r["id"])
     failed+=1
     continue

    expected_header=f"Submitted by {submitted_review_members(r)}"
    old_text=old_announcement_text(msg)
    redundant_default=not pb_display_variant(r["activity"],r["variant"]) and f"**{clean(r['activity'])}** · Standard" in old_text
    if expected_header in old_text and "-# SUBMITTED PB" in old_text and not redundant_default:
     # New layout has no player mention on the Submitted PB time line.
     submitted_section=old_text.split("-# SUBMITTED PB",1)[1].split("-# ",1)[0]
     current_view=ui.LayoutView.from_message(msg)
     if (submitted_review_members(r) not in submitted_section
         and f"## {pb_activity_label(r['activity'],r['variant'])}" in old_text.splitlines()
         and f"## {fmt(r['ms'])}" in submitted_section.splitlines()
         and pb_thumbnail_matches(current_view,r["activity"])
         and staff_pb_details_are_split(current_view,r)):
      already+=1
      continue

    old_view=ui.LayoutView.from_message(msg)
    had_file=any(isinstance(item,ui.File) for item in old_view.walk_children())
    file_name=None
    if had_file:
     path=archive_path(DBPATH,r["proof"])
     if path:
      expected_file=proof_attachment_name(r,path)
      if any(a.filename==expected_file for a in msg.attachments):
       file_name=expected_file
     if file_name is None:
      logging.warning("Retained staff PB #%s with unknown attached proof tile",r["id"])
      failed+=1
      continue
    view=await Review.make(r,archived_filename=file_name)
    await msg.edit(view=view,allowed_mentions=discord.AllowedMentions.none())
    saved=await channel.fetch_message(msg.id)
    saved_view=ui.LayoutView.from_message(saved)
    if staff_pb_details_are_split(saved_view,r) and pb_thumbnail_matches(saved_view,r["activity"]):
     updated+=1
     logging.info("Verified compact staff PB review #%s activity=%s message=%s",r["id"],r["activity"],msg.id)
    else:
     failed+=1
     logging.warning("Compact staff PB review readback mismatch #%s",r["id"])
    await asyncio.sleep(1.4)
   except discord.NotFound:
    missing+=1
   except discord.HTTPException as exc:
    failed+=1
    if exc.status==429 or exc.code==30046:
     logging.warning("Pausing staff card backfill at PB #%s due to Discord edit limits",r["id"])
     break
    logging.exception("Could not refresh previous staff review for PB #%s",r["id"])
   except (aiosqlite.Error,ValueError,TypeError):
    failed+=1
    logging.exception("Could not refresh previous staff review for PB #%s",r["id"])
  if failed:
   all_complete=False
  if failed==0:
   async with store.lock:
    await store.conn.execute(
     "INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES(?,?)",
     (operation,now())
    )
    await store.conn.commit()
  logging.info("Staff review roster backfill: guild=%s total=%s updated=%s already=%s "
               "missing=%s failed=%s complete=%s",
               guild.id,len(rows),updated,already,missing,failed,failed==0)
 return all_complete


async def retry_existing_staff_review_cards():
 """Retry the incomplete historical review backfill at an hourly pace."""
 for attempt in range(1,25):
  try:
   if await refresh_existing_staff_review_cards_once():
    return
  except (discord.HTTPException,aiosqlite.Error):
   logging.exception("Staff review backfill pass %s failed",attempt)
  if attempt<24:
   await asyncio.sleep(3600)
 logging.warning("Staff review backfill incomplete after retry budget")


async def update_review(r):
 if not r["review_message"]:return
 try:
  ch=bot.get_channel(r["review_channel"]) or await bot.fetch_channel(r["review_channel"])
  msg=await ch.fetch_message(r["review_message"])
  await warm_pb_icon(r["activity"])
  await msg.edit(view=await Review.make(r),allowed_mentions=discord.AllowedMentions.none())
  schedule_pb_thumbnail(ch.id,msg.id,r["activity"])
 except discord.HTTPException:
  logging.exception("Unable to update review | guild_id=%s submission_id=%s message_id=%s",
                    r["guild"],r["id"],r["review_message"])


async def recover_discord_proof(record,session):
 original=record["proof"]
 if not discord_attachment_key(original):
  return None
 candidates=[]
 if record["review_channel"] and record["review_message"]:
  try:
   channel=bot.get_channel(record["review_channel"]) or await bot.fetch_channel(record["review_channel"])
   message=await channel.fetch_message(record["review_message"])
   candidates.extend(attachment_candidates(message,original))
  except discord.NotFound:
   pass
  except discord.HTTPException as exc:
   logging.warning("Could not read review for proof recovery | submission_id=%s status=%s code=%s",
                   record["id"],exc.status,exc.code)
 for url in dict.fromkeys([*candidates,original]):
  try:
   return await archive_discord_proof(DBPATH,session,url)
  except (ProofUnavailable,aiohttp.ClientError,TimeoutError,EOFError):
   continue
 return None


async def restore_record_proof(record,session):
 ref=await recover_discord_proof(record,session)
 if not ref:
  return None
 try:
  if await store.replace_proof(record["id"],record["guild"],record["proof"],ref):
   return ref
 except Exception:
  archive_path(DBPATH,ref).unlink(missing_ok=True)
  raise
 archive_path(DBPATH,ref).unlink(missing_ok=True)
 return None


async def recover_existing_proofs():
 for guild in bot.guilds:
  records=await store.all(
   """SELECT * FROM submissions WHERE guild=? AND status IN
      ('approved','pending','awaiting_proof') AND proof IS NOT NULL""",(guild.id,)
  )
  candidates=[r for r in records if discord_attachment_key(r["proof"])]
  archived=set()
  gate=asyncio.Semaphore(3)
  async with aiohttp.ClientSession() as session:
   async def recover(record):
    async with gate:
     try:
      if await restore_record_proof(record,session):
       archived.add(record["id"])
     except (OSError,aiosqlite.Error):
      logging.exception("Unable to archive stored PB proof #%s",record["id"])
   try:
    async with asyncio.timeout(60):
     await asyncio.gather(*(recover(r) for r in candidates))
   except TimeoutError:
    logging.warning("PB proof backfill reached startup budget; other proofs can recover on demand")
  unresolved=[r["id"] for r in candidates if r["id"] not in archived]
  logging.info("PB proof backfill: guild=%s archived=%s unresolved=%s ids=%s",
               guild.id,len(archived),len(unresolved),unresolved)
  # The persistent board refresh will pick up the new proof references.
  # Re-render only affected live staff reviews, without sending new messages.
  for r in candidates:
   if r["id"] not in archived or r["status"] not in ("pending","awaiting_proof"):
    continue
   updated=await store.one("SELECT * FROM submissions WHERE guild=? AND id=?",(guild.id,r["id"]))
   if updated and updated["status"] in ("pending","awaiting_proof"):
    await update_review(updated)
    await asyncio.sleep(1.4)


def diary_proof_link(record):
 proof=record["proof"]
 if is_private_proof(proof) and proof_link_needs_refresh(PUBLIC_PROOF_URLS.get(proof),datetime.now(timezone.utc).timestamp()):
  return ""
 return proof_text(record)

async def refresh_diary_proofs(records):
 # Same signed image URL and existing proof archive as public Apex boards.
 # No additional upload when a matching archived attachment already exists.
 async with PUBLIC_PROOF_LOCK:
  for record in records:
   if diary_proof_link(record):
    continue
   path=archive_path(DBPATH,record["proof"])
   if path and path.is_file():
    try:
     await cache_proof_from_review(record,path)
    except (discord.HTTPException,OSError,aiosqlite.Error):
     logging.exception("Diary proof link unavailable for PB #%s",record["id"])

async def refresh_proof_snapshot(guild_id,*,published=None):
 tracked=await store.snapshot_panel(guild_id)
 if not tracked:
  return True
 try:
  channel=bot.get_channel(tracked["channel"]) or await bot.fetch_channel(tracked["channel"])
  message=await channel.fetch_message(tracked["message"])
  leaders={activity:await store.raid_top3(guild_id,activity) for activity in RAIDS}
  recent=await store.recent_approved(guild_id,3)
  at=datetime.now(timezone.utc).timestamp()
  async with PUBLIC_PROOF_LOCK:
   for r in [*recent,*(r for rows in leaders.values() for r in rows)]:
    path=archive_path(DBPATH,r["proof"])
    if path and path.is_file() and proof_link_needs_refresh(PUBLIC_PROOF_URLS.get(r["proof"]),at):
     await cache_proof_from_review(r,path)
   messages=await publish_board_pages(channel,guild_id,SNAPSHOT_CONTINUATION_KEY,message,
                                      snapshot_page_plan(leaders,recent),discord.AllowedMentions.none())
  if published is not None:
   published.extend(messages)
  return True
 except discord.HTTPException:
  logging.exception("Unable to refresh PB proof links on the snapshot")
  return False


async def show_record_proof(i,sid):
 if i.guild_id is None or not 0<sid<2**63:
  return await notice(i, False, "PB not found.",ephemeral=True)
 # Acknowledge before waiting on SQLite or fetching an old attachment.
 await i.response.defer(ephemeral=True,thinking=True)
 try:
  record=await store.one("SELECT * FROM submissions WHERE guild=? AND id=?",(i.guild_id,sid))
 except aiosqlite.Error:
  logging.exception("Unable to look up proof for PB #%s",sid)
  return await notice(i, True, "Proof is temporarily unavailable. Try again in a moment.",ephemeral=True)
 if not record or (record["status"]!="approved"
                   and record["submitter"]!=i.user.id and not is_staff(i)):
  return await notice(i, True, "PB not found or not available to you.",ephemeral=True)
 proof=record["proof"]
 if not is_private_proof(proof):
  if proof and valid_url(proof):
   return await notice(i, True, f"Proof for PB #{sid}: <{proof}>",ephemeral=True)
  return await notice(i, True, "No proof was saved for this PB.",ephemeral=True)
 if discord_attachment_key(proof):
  try:
   async with aiohttp.ClientSession() as session:
    proof=await restore_record_proof(record,session)
  except (OSError,aiosqlite.Error):
   logging.exception("On-demand recovery failed for PB #%s",sid)
   proof=None
  if not proof:
   current=await store.one("SELECT * FROM submissions WHERE guild=? AND id=?",(i.guild_id,sid))
   proof=current["proof"] if current else None
 file=archive_path(DBPATH,proof)
 if not file or not file.is_file():
  return await notice(i, True, 
   "That original Discord upload could not be recovered. Use `/pbproof` to reattach it, or ask staff if it’s already approved.",
   ephemeral=True,
  )
 try:
  if file.stat().st_size>i.filesize_limit:
   return await notice(i, True, "The archived proof is larger than this Discord server can send.",ephemeral=True)
  upload=discord.File(file,filename=f"PB-{sid}{file.suffix}")
  try:
   await notice(i, True, f"Proof for PB #{sid}",file=upload,ephemeral=True)
  finally:
   upload.close()
 except (discord.HTTPException,OSError):
  logging.exception("Unable to deliver proof for PB #%s",sid)
  await notice(i, True, "Discord couldn’t deliver this proof. Try again in a moment.",ephemeral=True)


PROOF_BUTTON_ID=re.compile(r"pb:proof:view:([0-9]{1,19})")


class ProofButton(ui.Button):
 def __init__(self,sid,label="View Proof"):
  super().__init__(label=label,style=discord.ButtonStyle.secondary,
                   custom_id=f"pb:proof:view:{sid}")

 def is_dispatchable(self):
  # Discord sends the click normally. Route it in on_interaction rather
  # than registering it with the temporary view that rendered the button.
  return False


@bot.event
async def on_interaction(i):
 if i.type!=discord.InteractionType.component or not isinstance(i.data,dict):
  return
 if i.data.get("component_type")!=discord.ComponentType.button.value:
  return
 match=PROOF_BUTTON_ID.fullmatch(i.data.get("custom_id") or "")
 if not match or i.message is None or bot.user is None or i.message.author.id!=bot.user.id:
  return
 await show_record_proof(i,int(match[1]))

class BoardProofSelect(ui.DynamicItem[ui.Select],template=r"pb:proof:pick:(?P<part>[0-9]+)"):
 def __init__(self,index,options,pages=1):
  placeholder="View Proof · Select a PB"
  if pages>1:
   placeholder+=f" ({index+1}/{pages})"
  super().__init__(ui.Select(custom_id=f"pb:proof:pick:{index}",placeholder=placeholder,
                             options=options,min_values=1,max_values=1))

 @classmethod
 async def from_custom_id(cls,interaction,item,match):
  return cls(int(match["part"]),item.options)

 async def callback(self,i):
  values=self.item.values
  if len(values)!=1 or values[0] not in {option.value for option in self.item.options}:
   return await notice(i, False, "Select a PB from this list.",ephemeral=True)
  await show_record_proof(i,int(values[0]))


class BoardProofModal(LoggedModal,title="View PB Proof"):
 def __init__(self):
  super().__init__(timeout=300)
  self.number=ui.TextInput(label="PB submission number",max_length=19,placeholder="Number shown next to the PB")
  self.add_item(self.number)

 async def on_submit(self,i):
  number=self.number.value.strip()
  if not re.fullmatch(r"[0-9]{1,19}",number):
   return await notice(i, False, "Enter the PB number shown on the leaderboard.",ephemeral=True)
  await show_record_proof(i,int(number))


class BoardProofButton(ui.DynamicItem[ui.Button],template=r"pb:proof:board"):
 def __init__(self):
  super().__init__(ui.Button(label="View Proof",style=discord.ButtonStyle.secondary,
                            custom_id="pb:proof:board"))

 @classmethod
 async def from_custom_id(cls,interaction,item,match):
  return cls()

 async def callback(self,i):
  await i.response.send_modal(BoardProofModal())


@bot.tree.command(name="pbviewproof",description="Open the archived proof for a PB")
@app_commands.guild_only()
@app_commands.describe(submission_id="PB number shown next to the leaderboard record")
async def pbviewproof(i:discord.Interaction,submission_id:int):
 await show_record_proof(i,submission_id)


PROOF_DATE_LOCK=asyncio.Lock()

async def cache_proof_date(proof):
 path=archive_path(DBPATH,proof)
 if not path or not path.is_file() or path.suffix.lower() not in (".png",".jpg",".jpeg",".webp",".gif"):
  return None
 async with PROOF_DATE_LOCK:
  row=await store.one("SELECT suggested_date FROM pb_proof_dates WHERE proof=?",(proof,))
  if row:
   return row["suggested_date"]
  try:
   date_hint=await asyncio.to_thread(suggest_image_date,path,PB_EARLIEST_DATE,datetime.now(timezone.utc).date())
  except Exception:
   logging.exception("PB date extraction failed")
   date_hint=None
  async with store.lock:
   await store.conn.execute("INSERT OR IGNORE INTO pb_proof_dates VALUES(?,?,?)",(proof,date_hint,now()))
   await store.conn.commit()
  return date_hint

async def backfill_pending_proof_dates():
 rows=await store.all("SELECT DISTINCT proof FROM submissions WHERE status IN ('pending','awaiting_proof') AND proof IS NOT NULL")
 for row in rows:
  try:
   await cache_proof_date(row["proof"])
  except Exception:
   logging.exception("PB pending date extraction failed")

async def save_interaction_proof(i,record,proof):
 await i.response.defer(ephemeral=True,thinking=True)
 saved=proof
 if discord_attachment_key(proof):
  try:
   async with aiohttp.ClientSession() as session:
    saved=await archive_discord_proof(DBPATH,session,proof)
  except (ProofUnavailable,aiohttp.ClientError,TimeoutError,EOFError,OSError):
   return await pb_submission_error(i, True, 
    "Couldn’t archive that upload. Reattach a PNG, JPG, GIF, WebP, MP4, MOV or WebM "
    "file up to 20 MiB, or use a lasting video link.",ephemeral=True,
   )
 try:
  changed=await store.replace_proof(
   record["id"],record["guild"],record["proof"],saved,status=record["status"],
   reopen=record["status"]!="approved",actor=i.user.id,
  )
 except aiosqlite.Error:
  if saved!=proof:
   archive_path(DBPATH,saved).unlink(missing_ok=True)
  logging.exception("Could not save proof for PB #%s",record["id"])
  return await pb_submission_error(i, True, "Couldn’t save that proof. Try again in a moment.",ephemeral=True)
 if not changed:
  if saved!=proof:
   archive_path(DBPATH,saved).unlink(missing_ok=True)
  return await pb_submission_error(i, True, "This PB changed while proof was uploading. Try again.",ephemeral=True)
 updated=await store.one("SELECT * FROM submissions WHERE id=? AND guild=?",(record["id"],record["guild"]))
 await notice(i, True, 
  f"Proof saved for PB #{record['id']}."
  + (" The approval and ranking are unchanged." if record["status"]=="approved"
     else " Staff can review it now."),ephemeral=True,
 )
 if updated:
  await cache_proof_date(updated["proof"])
  await update_review(updated)
  if updated["status"]=="approved":
   await refresh_panel(i.guild_id,updated["activity"])


def qualifies_for_first_place(new_record, previous_leader, current_ranking):
 # Only announce a genuinely faster approved record, never a tie or a
 # position change caused solely by another submission being superseded.
 if not current_ranking or current_ranking[0]["id"]!=new_record["id"]:
  return False
 return previous_leader is None or new_record["ms"]<previous_leader["ms"]


def first_announcement_title(activity,variant):
 return pb_activity_label(activity,variant)


def first_place_announcement(r, previous_leader, leaderboard_url=None):
 names=public_members(r)
 if previous_leader is None:
  comparison="-# First approved PB for this leaderboard."
 else:
  improvement=fmt(previous_leader["ms"]-r["ms"])
  comparison=f"-# Beat the previous #1 by **{improvement}**."
 lines=[
  f"## {podium_icon(1,r['guild'])} NEW NOVUS #1",
  f"## {first_announcement_title(r['activity'],r['variant'])}",
  f"## {fmt(r['ms'])}",
  names,
  comparison,
  f"-# PB achieved {pb_date_label(r['pb_date'])}",
 ]
 links=[]
 if evidence:=proof_text(r):
  links.append(evidence)
 if leaderboard_url:
  links.append(f"[View leaderboard]({leaderboard_url})")
 if links:
  lines.append(" · ".join(links))
 return "\n".join(lines)



def first_announcement_details(record):
 return (
  "-# PB TIME\n"
  f"## {fmt(record['ms'])}\n"
  "-# PB DATE\n"
  f"**{clean(record['pb_date'] or 'Not recorded')}**"
 )


def public_pb_detail_item(activity,content):
 """Keep the label above the heading without an inline heading's top margin."""
 thumbnail=pb_boss_thumbnail(activity)
 label,sep,details=content.partition("\n")
 if thumbnail is not None and sep and label=="-# PB TIME":
  return ui.Section(ui.TextDisplay(label),ui.TextDisplay(details),accessory=thumbnail)
 return pb_boss_detail_item(activity,content)


def public_pb_details_are_split(view):
 return any(
  isinstance(item,ui.Section) and len(item.children)==2
  and all(isinstance(child,ui.TextDisplay) for child in item.children)
  and item.children[0].content=="-# PB TIME"
  and item.children[1].content.startswith("## ")
  for item in view.walk_children()
 )


class FirstPlaceAnnouncementCard(PBLayoutView):
 """Public #1 milestone, styled after the staff review card."""
 def __init__(self,record,previous_leader=None,leaderboard_url=None):
  super().__init__(timeout=900)
  panel=ui.Container(accent_colour=GOLD)

  badge=ui.Button(
   label="New #1",
   style=discord.ButtonStyle.success,
   disabled=True,
   custom_id=f"pb:newfirst:badge:{record['id']}"
  )
  panel.add_item(ui.Section(
   ui.TextDisplay(
    f"## {podium_icon(1,record['guild'])} NEW NOVUS #1\n"
    f"## {first_announcement_title(record['activity'],record['variant'])}\n"
    f"-# Achieved by {public_members(record)}"
   ),
   accessory=badge
  ))
  panel.add_item(ui.Separator())
  panel.add_item(public_pb_detail_item(record["activity"],first_announcement_details(record)))

  if previous_leader is None:
   comparison="-# First approved PB for this leaderboard."
  else:
   comparison=(
    f"-# Beat the previous #1 by **{fmt(previous_leader['ms']-record['ms'])}**."
   )
  panel.add_item(ui.TextDisplay(comparison))

  proof=record["proof"]
  # Avoid Discord unfurling direct proof images inside the public post.
  # Only the explicit View Proof link button should expose the evidence URL.
  links=ui.ActionRow()
  if is_private_proof(proof):
   links.add_item(ProofButton(record["id"]))
  elif proof and valid_url(proof):
   links.add_item(ui.Button(
    label="View Proof",
    style=discord.ButtonStyle.link,
    url=proof
   ))
  if leaderboard_url and valid_url(leaderboard_url):
   links.add_item(ui.Button(
    label="View Leaderboard",
    style=discord.ButtonStyle.link,
    url=leaderboard_url
   ))
  if links.children:
   panel.add_item(links)
  self.add_item(panel)


def count_first_place_slots(message,icon,*,heading=PB_FEATURED_HEADING):
 view=ui.LayoutView.from_message(message)
 return sum(
  isinstance(item,ui.Section)
  and isinstance(item.accessory,ui.Button)
  and item.accessory.label=="NOVUS #1"
  and item.accessory.style==discord.ButtonStyle.success
  and any(line.startswith(f"{heading}{icon} ") for child in item.children
          for line in child.content.splitlines())
  for item in view.walk_children()
 )


def count_runner_up_trophies(message,guild_id):
 lines=old_announcement_text(message).splitlines()
 return tuple(
  sum(line.startswith(podium_icon(rank,guild_id)+" ") for line in lines)
  for rank in (2,3)
 )


def old_announcement_text(message,*,components=None):
 """Extract text from a Discord Components V2 announcement, including containers."""
 chunks=[]
 def walk(item):
  content=getattr(item,"content",None)
  if isinstance(content,str):
   chunks.append(content)
  for child in getattr(item,"children",()) or ():
   walk(child)
 for component in (getattr(message,"components",()) or ()) if components is None else components:
  walk(component)
 return "\n".join(chunks)


# Only snapshot copies posted between the original podium launch and the
# deployment that stopped adding alt text could need this backfill.
PODIUM_ALT_WINDOW=(
 datetime(2026,11,17,15,13,tzinfo=timezone.utc),
 datetime(2026,11,17,15,21,tzinfo=timezone.utc),
)


def podium_attachment_name(url):
 parsed=urlparse(url)
 return parsed.netloc if parsed.scheme=="attachment" else parsed.path.rsplit("/",1)[-1]


def podium_gallery_tile(view):
 return next((tile for item in view.walk_children() if isinstance(item,ui.MediaGallery)
              for tile in item.items
              if podium_attachment_name(tile.media.url) in PODIUM_ATTACHMENTS),None)


async def clear_podium_badge(message):
 """Return None if unrelated, or whether the in-place edit was verified."""
 if message.author.id!=bot.user.id or not {PB_TOP10_TITLE,"## ✦ NOVUS OVERALL TOP 10"}.intersection(old_announcement_text(message).splitlines()):
  return None
 view=ui.LayoutView.from_message(message,timeout=None)
 tile=podium_gallery_tile(view)
 if tile is None or not tile.description:
  return None
 original_text=old_announcement_text(message)
 buttons=announcement_buttons(view)
 url=urlparse(tile.media.url)
 if url.scheme!="https" or url.hostname!="cdn.discordapp.com":
  return False
 filename=podium_attachment_name(tile.media.url)
 picture=await asyncio.wait_for(bot.http.get_from_cdn(tile.media.url),timeout=10)
 tile.media=f"attachment://{filename}"
 tile.description=None
 other=[a for a in message.attachments if a.filename!=filename]
 # These are snapshot copies. Let the globally registered Home view keep
 # handling buttons instead of registering inert callbacks from the readback.
 view.stop()
 file=discord.File(BytesIO(picture),filename=filename)
 try:
  updated=await message.edit(view=view,attachments=[*other,file],
                             allowed_mentions=discord.AllowedMentions.none())
 finally:
  file.close()
 updated_view=ui.LayoutView.from_message(updated,timeout=None)
 updated_tile=podium_gallery_tile(updated_view)
 return (updated_tile is not None and not updated_tile.description
         and old_announcement_text(updated)==original_text
         and announcement_buttons(updated_view)==buttons)


async def clear_old_podium_badges(guild):
 """One-time audit of podium copies, without re-ranking or reposting them."""
 if not bot.user or not guild.me:
  return
 op=f"podium_alt_badge_backfill_{guild.id}"
 if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):
  return
 after,before=PODIUM_ALT_WINDOW

 def readable(channel):
  perms=channel.permissions_for(guild.me)
  return perms.view_channel and perms.read_message_history

 destinations={ch.id:ch for ch in guild.channels
               if isinstance(ch,discord.abc.Messageable) and readable(ch)}
 failed_scans=0
 try:
  destinations.update((thread.id,thread) for thread in await guild.active_threads() if readable(thread))
 except discord.HTTPException:
  failed_scans+=1
  logging.exception("Could not list active threads for the PB podium audit")
 # An eligible thread could have been manually archived since the rollout.
 for parent in guild.channels:
  if not isinstance(parent,(discord.TextChannel,discord.ForumChannel)) or not readable(parent):
   continue
  modes=[{}]
  if isinstance(parent,discord.TextChannel) and not parent.is_news():
   modes.append({"private":True} if parent.permissions_for(guild.me).manage_threads
                else {"private":True,"joined":True})
  for mode in modes:
   try:
    async for thread in parent.archived_threads(limit=100 if mode.get("joined") else None,**mode):
     if not mode.get("joined") and thread.archive_timestamp<after:
      break
     if thread.archive_timestamp>=after and readable(thread):
      destinations[thread.id]=thread
   except (discord.Forbidden,discord.NotFound):
    continue
   except discord.HTTPException:
    failed_scans+=1
    logging.warning("Could not list archived threads for PB podiums in channel %s",parent.id)

 changed=failed_edits=0
 for channel in destinations.values():
  try:
   async for message in channel.history(limit=None,after=after,before=before):
    try:
     result=await clear_podium_badge(message)
     if result is not None:
      changed+=int(result)
      failed_edits+=int(not result)
      await asyncio.sleep(1.4)
    except (discord.DiscordException,aiohttp.ClientError,TimeoutError,ValueError):
     failed_edits+=1
     logging.exception("Could not clear ALT from PB podium message %s",message.id)
  except (discord.Forbidden,discord.NotFound):
   continue
  except discord.HTTPException:
   failed_scans+=1
   logging.warning("Could not check PB podiums in channel %s",channel.id)
 if not (failed_scans or failed_edits):
  async with store.lock:
   await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES (?,?)",(op,now()))
   await store.conn.commit()
 logging.info("Historical PB podium ALT audit complete: destinations=%s updated=%s failed_edits=%s failed_scans=%s",
              len(destinations),changed,failed_edits,failed_scans)


FIRST_TROPHY_HEADING=re.compile(r"(?m)^(## )(?:🏆|#1)(?= NEW NOVUS #1[ \t]*$)")
LEGACY_PB_TROPHY=re.compile(r"<a?:novuspb([123]):[0-9]+>|:novuspb([123]):")


def replace_legacy_pb_trophies(content,icons):
 """Replace retired trophy codes and the fallback in old #1 headings."""
 content=LEGACY_PB_TROPHY.sub(lambda match:icons[int(match[1] or match[2])],content)
 return FIRST_TROPHY_HEADING.sub(lambda match:match[1]+icons[1],content)


async def refresh_public_post_trophy_icons(guild_id):
 """Replace trophies in bot-authored #1 posts and Top 10 copies in general chat."""
 icons={rank:podium_icon(rank,guild_id) for rank in PB_PODIUM_NAMES}
 if not GENERAL_CHAT_ID or not bot.user or any(icons[r]==PB_PODIUM_FALLBACK[r] for r in icons):
  return
 op=f"public_post_pb_trophies_{guild_id}_"+"_".join(icons.values())
 try:
  channel=bot.get_channel(GENERAL_CHAT_ID) or await bot.fetch_channel(GENERAL_CHAT_ID)
  if getattr(getattr(channel,"guild",None),"id",None)!=guild_id:
   return
  await ensure_migration_table()
  if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):
   return
  changed=0
  failed=0
  after=datetime(2026,11,6,tzinfo=timezone.utc)
  async for message in channel.history(limit=None,after=after):
   if message.author.id!=bot.user.id:
    continue
   try:
    old_view_text=old_announcement_text(message)
    expected=replace_legacy_pb_trophies(old_view_text,icons)
    if expected!=old_view_text:
     view=ui.LayoutView.from_message(message,timeout=None)
     for item in view.walk_children():
      if isinstance(item,ui.TextDisplay):
       item.content=replace_legacy_pb_trophies(item.content,icons)
     saved=await message.edit(view=view,allowed_mentions=discord.AllowedMentions.none())
     verified=old_announcement_text(saved)==expected
    elif (updated:=replace_legacy_pb_trophies(message.content,icons))!=message.content:
     saved=await message.edit(content=updated,
                              allowed_mentions=discord.AllowedMentions.none())
     verified=saved.content==updated
    else:
     continue
    if verified:
     changed+=1
    else:
     failed+=1
    await asyncio.sleep(1.4)
   except (discord.HTTPException,ValueError):
    failed+=1
    logging.exception("Could not edit PB trophies on public post %s",message.id)
  if not failed:
   async with store.lock:
    await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES(?,?)",(op,now()))
    await store.conn.commit()
  logging.info("Historical public PB trophy refresh complete: changed=%s failed=%s",changed,failed)
 except (discord.HTTPException,aiosqlite.Error):
  logging.exception("Could not refresh historical public PB trophies")


def announcement_time_matches(text,ms):
 time=fmt(ms)
 values={time}
 if ms<60000:
  values.add(f"0:{time}")
 lines=[line.rstrip() for line in text.splitlines()]
 pairs=set(zip(lines,lines[1:]))
 return any(f"## {value}" in lines or ("-# PB TIME",f"**{value}**") in pairs
            for value in values)


def announcement_title_matches(text,record):
 activity,variant=record["activity"],record["variant"]
 accepted={
  f"**{first_announcement_title(activity,variant)}**",
  f"**{clean(activity)} · {clean(variant)}**",
  f"## {first_announcement_title(activity,variant)}",
  f"## {clean(activity)} · {clean(variant)}",
 }
 return any(line.rstrip() in accepted for line in text.splitlines())


def match_legacy_first_post(message,approved):
 """Only accept an unambiguously matched, old-style Novus #1 card."""
 text=old_announcement_text(message)
 if "NEW NOVUS #1" not in text or "PB TIME" in text:
  return None
 found=[]
 for record in approved:
  if (
   announcement_title_matches(text,record)
   and announcement_time_matches(text,record["ms"])
   and public_members(record) in text
   and f"PB achieved {pb_date_label(record['pb_date'])}" in text
  ):
   found.append(record)
 return found[0] if len(found)==1 else None


def previous_approved_leader(record,approved):
 """Recover the fastest earlier approval for the new card's comparison."""
 older=[
  candidate for candidate in approved
  if candidate["id"]!=record["id"]
  and candidate["category"]==record["category"]
  and candidate["activity"]==record["activity"]
  and candidate["variant"]==record["variant"]
  and candidate["updated"] < record["updated"]
 ]
 return min(older,key=lambda row:(row["ms"],row["id"])) if older else None


async def retrofit_existing_first_announcements():
 """One-off, targeted edit of the two latest legacy #1 posts in general-chat.

 The DB flag prevents future deployments from editing unrelated older posts.
 Skip any message that isn't bot-authored or cannot match a unique approved PB.
 """
 await asyncio.sleep(12)
 if not GENERAL_CHAT_ID or not bot.user:
  return
 op="review_style_first_announcements_20261111_two"
 try:
  await ensure_migration_table()
  if await store.one(
   "SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)
  ):
   return

  channel=bot.get_channel(GENERAL_CHAT_ID) or await bot.fetch_channel(GENERAL_CHAT_ID)
  guild=getattr(channel,"guild",None)
  if not guild or (GUILD_ID and guild.id!=GUILD_ID):
   logging.warning("Legacy #1 retrofit skipped: general-chat guild mismatch")
   return
  approved=await store.all(
   "SELECT * FROM submissions WHERE guild=? AND status='approved'",
   (guild.id,)
  )
  since=datetime.now(timezone.utc)-timedelta(hours=18)
  changed=0
  async for message in channel.history(limit=500,after=since):
   if message.author.id!=bot.user.id:
    continue
   record=match_legacy_first_post(message,approved)
   if record is None:
    continue
   previous=previous_approved_leader(record,approved)
   board=await store.boss_board(record["guild"],record["activity"])
   board_url=(
    f"https://discord.com/channels/{record['guild']}/{board['channel']}/{board['message']}"
    if board else None
   )
   await message.edit(
    view=FirstPlaceAnnouncementCard(record,previous,board_url),
    allowed_mentions=discord.AllowedMentions(users=True,roles=False,everyone=False)
   )
   changed+=1
   logging.info(
    "Updated existing Novus #1 announcement message=%s record=%s",
    message.id,record["id"]
   )
   if changed>=2:
    break

  async with store.lock:
   await store.conn.execute(
    "INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES(?,?)",
    (op,now())
   )
   await store.conn.commit()
  logging.info("One-time Novus #1 announcement retrofit completed: %s/2",changed)
 except (discord.Forbidden,discord.HTTPException):
  logging.exception("Could not edit existing Novus #1 announcements")
 except Exception:
  logging.exception("Unexpected error editing existing Novus #1 announcements")



# These two message/record pairs were confirmed by earlier successful edit logs.
# No channel search, repost or broad historical edits.
EXISTING_FIRST_ANNOUNCEMENTS=(
 (1570203003233902657,34),
 (1570203078253093076,33),
)


def matches_first_announcement(message,record):
 """Safety check before replacing a Components V2 announcement."""
 if not record or record["status"]!="approved":
  return False
 body=old_announcement_text(message)
 return all((
  "NEW NOVUS #1" in body,
  announcement_title_matches(body,record),
  announcement_time_matches(body,record["ms"]),
  public_members(record) in body,
 ))


async def remove_existing_first_announcement_galleries():
 """One-time, targeted in-place edit of exactly two existing general-chat posts.

 Keeps proof and leaderboard links, and never publishes new messages or
 changes any submitted PB data. Per-message markers allow safe retries.
 """
 await asyncio.sleep(8)
 if not GENERAL_CHAT_ID or not bot.user:
  return
 try:
  channel=bot.get_channel(GENERAL_CHAT_ID) or await bot.fetch_channel(GENERAL_CHAT_ID)
  guild=getattr(channel,"guild",None)
  if not guild or (GUILD_ID and guild.id!=GUILD_ID):
   logging.warning("Skipped #1 proof gallery cleanup: general-chat guild mismatch")
   return
  approved=await store.all(
   "SELECT * FROM submissions WHERE guild=? AND status='approved'",(guild.id,)
  )
  by_id={r["id"]:r for r in approved}
  await ensure_migration_table()
  for message_id,record_id in EXISTING_FIRST_ANNOUNCEMENTS:
   op=f"no_inline_proof_preview_first_announcement_v2_{message_id}"
   if await store.one(
    "SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)
   ):
    continue
   record=by_id.get(record_id)
   if record is None:
    logging.warning("Skipped existing #1 message %s: PB %s missing",message_id,record_id)
    continue
   try:
    message=await channel.fetch_message(message_id)
    if message.author.id!=bot.user.id or not matches_first_announcement(message,record):
     logging.warning(
      "Skipped existing #1 message %s: author/content didn't match approved PB %s",
      message_id,record_id
     )
     continue
    previous=previous_approved_leader(record,approved)
    board=await store.boss_board(record["guild"],record["activity"])
    url=(
     f"https://discord.com/channels/{record['guild']}/{board['channel']}/{board['message']}"
     if board else None
    )
    logging.info(
     "Before #1 preview cleanup message=%s: components=%s attachments=%s embeds=%s",
     message_id,
     [str(getattr(c,"type",type(c).__name__)) for c in message.components],
     len(message.attachments),len(message.embeds)
    )
    await message.edit(
     view=FirstPlaceAnnouncementCard(record,previous,url),
     content=None,
     embeds=[],
     attachments=[],
     suppress=True,
     allowed_mentions=discord.AllowedMentions(users=True,roles=False,everyone=False)
    )
    # Check Discord's actual stored message, not just the edit response.
    updated=await channel.fetch_message(message_id)
    def has_gallery(items):
     for item in items:
      if getattr(item,"type",None)==discord.ComponentType.media_gallery:
       return True
      if has_gallery(getattr(item,"children",()) or ()):
       return True
     return False
    if updated.attachments or updated.embeds or has_gallery(updated.components):
     logging.warning(
      "Proof preview not fully cleared message=%s: attachments=%s embeds=%s media_gallery=%s",
      message_id,len(updated.attachments),len(updated.embeds),has_gallery(updated.components)
     )
     # Leave the one-time operation eligible to run again if Discord retained media.
     continue
    logging.info(
     "Confirmed #1 announcement is preview-free message=%s: attachments=0 embeds=0 gallery=False",
     message_id
    )
    async with store.lock:
     await store.conn.execute(
      "INSERT OR IGNORE INTO one_time_pb_migrations(name,applied) VALUES(?,?)",
      (op,now())
     )
     await store.conn.commit()
    logging.info(
     "Removed inline proof preview from existing #1 announcement message=%s record=%s",
     message_id,record_id
    )
   except discord.HTTPException:
    logging.exception(
     "Failed to remove proof gallery from existing #1 message %s",message_id
    )
 except Exception:
  logging.exception("Unexpected error removing proof galleries from existing #1 posts")


FIRST_ANNOUNCEMENT_HEADER=re.compile(r"(?m)^#{1,3} [^\n]*\bNEW NOVUS #1[ \t]*$")
OLD_FIRST_DETAILS=re.compile(
 r"(?m)^-# PB TIME[ \t]*\n(?:[ \t]*\n)*"
 r"(?:## |\*\*)([0-9]+(?::[0-9]{2}){0,2}\.[0-9]{2})(?:\*\*)?[ \t]*\n(?:[ \t]*\n)*"
 r"(?=-# PB DATE[ \t]*$)"
)
FIRST_ANNOUNCEMENT_TITLE_HEADINGS={
 line:f"## {first_announcement_title(activity,variant)}"
 for activities in CATS.values()
 for activity,variants in activities.items()
 for variant in variants
 for title in (first_announcement_title(activity,variant),f"{clean(activity)} · {clean(variant)}")
 for line in (f"**{title}**",f"## {title}")
}


def restyle_first_announcement_text(text):
 text="\n".join(FIRST_ANNOUNCEMENT_TITLE_HEADINGS.get(line,line) for line in text.split("\n"))
 def compact(match):
  try:
   time=fmt(parse_ms(match[1]))
  except ValueError:
   return match[0]
  return f"-# PB TIME\n## {time}\n"
 return OLD_FIRST_DETAILS.sub(compact,text)


def announcement_buttons(view):
 return [
  (item.label,item.style,item.custom_id,item.url,item.disabled)
  for item in view.walk_children() if isinstance(item,ui.Button)
 ]


async def restyle_previous_first_announcements():
 """Refresh bot-authored Novus #1 posts without reposting or changing controls."""
 if not GENERAL_CHAT_ID or not bot.user:
  return
 try:
  channel=bot.get_channel(GENERAL_CHAT_ID) or await bot.fetch_channel(GENERAL_CHAT_ID)
  if getattr(getattr(channel,"guild",None),"id",None)!=NOVUS_GUILD_ID:
   return
  await fetch_activity_emojis(channel.guild)
  op=f"public_pb_boss_thumbnail_heading_compact_v4_2026_12_{pb_activity_emoji_revision()}"
  if await store.one("SELECT name FROM one_time_pb_migrations WHERE name=?",(op,)):
   return
  logging.info("Public PB card emoji refresh: TFA=%s",activity_icon("The Fractured Archive").strip())
  title_activities={}
  for activities in CATS.values():
   for activity,variants in activities.items():
    for variant in variants:
     for title in (first_announcement_title(activity,variant),f"{clean(activity)} · {clean(variant)}"):
      for line in (f"**{title}**",f"## {title}"):
       title_activities.setdefault(line,set()).add(activity)
  seen=updated=failed=0
  after=datetime(2026,11,6,tzinfo=timezone.utc)
  async for message in channel.history(limit=None,after=after,oldest_first=False):
   if message.author.id!=bot.user.id:
    continue
   component_text=old_announcement_text(message)
   body=component_text if FIRST_ANNOUNCEMENT_HEADER.search(component_text) else message.content
   if not FIRST_ANNOUNCEMENT_HEADER.search(body):
    continue
   seen+=1
   expected=restyle_first_announcement_text(body)
   matched=set().union(*(title_activities.get(line.rstrip(),set()) for line in body.splitlines()))
   activity=next(iter(matched)) if len(matched)==1 else None
   try:
    mentions=discord.AllowedMentions.none()
    if body==component_text:
     view=ui.LayoutView.from_message(message,timeout=None)
     buttons_before=announcement_buttons(view)
     needs_thumbnail=activity is not None and not pb_thumbnail_matches(view,activity)
     needs_split=(activity is not None and pb_boss_thumbnail(activity) is not None
                  and not public_pb_details_are_split(view))
     if body==expected and not needs_thumbnail and not needs_split:
      continue
     for item in list(view.walk_children()):
      if isinstance(item,ui.TextDisplay):
       item.content=restyle_first_announcement_text(item.content)
     if needs_thumbnail or needs_split:
      for container in list(view.walk_children()):
       if not isinstance(container,ui.Container):
        continue
       children=list(container.children)
       replacements=[]
       changed=False
       for child in children:
        detail_text=None
        if isinstance(child,ui.TextDisplay):
         detail_text=child.content
        elif isinstance(child,ui.Section) and isinstance(child.accessory,ui.Thumbnail):
         if all(isinstance(part,ui.TextDisplay) for part in child.children):
          detail_text="\n".join(part.content for part in child.children)
        if detail_text and detail_text.startswith("-# PB TIME\n"):
         replacements.append(public_pb_detail_item(activity,detail_text))
         changed=True
        else:
         replacements.append(child)
       if changed:
        for child in children:
         container.remove_item(child)
        for child in replacements:
         container.add_item(child)
     if activity is not None and not pb_thumbnail_matches(view,activity):
      failed+=1
      logging.warning("Could not add existing PB boss thumbnail message=%s",message.id)
      continue
     await message.edit(view=view,allowed_mentions=mentions)
     saved=await channel.fetch_message(message.id)
     saved_text=old_announcement_text(saved)
     saved_view=ui.LayoutView.from_message(saved,timeout=None)
     buttons_ok=announcement_buttons(saved_view)==buttons_before
     buttons_ok=buttons_ok and (activity is None or pb_thumbnail_matches(saved_view,activity))
     buttons_ok=buttons_ok and (not needs_split or public_pb_details_are_split(saved_view))
    else:
     if body==expected:
      continue
     await message.edit(content=expected,allowed_mentions=mentions)
     saved=await channel.fetch_message(message.id)
     saved_text=saved.content
     buttons_ok=True
    if saved_text==expected and buttons_ok:
     updated+=1
     logging.info("Verified refreshed public #1 announcement message=%s activity=%s unchanged_buttons=%s",
                  message.id,activity,buttons_ok)
    else:
     failed+=1
     logging.warning("PB announcement formatting readback mismatch message=%s unchanged_buttons=%s",
                     message.id,buttons_ok)
    await asyncio.sleep(1.4)
   except (discord.HTTPException,ValueError):
    failed+=1
    logging.exception("Unable to update #1 announcement %s",message.id)
  if not failed and seen:
   async with store.lock:
    await store.conn.execute("INSERT OR IGNORE INTO one_time_pb_migrations VALUES(?,?)",(op,now()))
    await store.conn.commit()
  logging.info("Public #1 announcement restyle complete: checked=%s updated=%s failed=%s",seen,updated,failed)
 except (discord.HTTPException,aiosqlite.Error):
  logging.exception("Unable to refresh previous Novus #1 announcements")

REVIEW_DELIVERY_LOCKS={}
ANNOUNCEMENT_LOCKS={}

def message_has_component(message,custom_id):
 def walk(item):
  if getattr(item,"custom_id",None)==custom_id:
   return True
  return any(walk(c) for c in getattr(item,"children",()) or ()) or bool(getattr(item,"accessory",None) and walk(item.accessory))
 return any(walk(c) for c in message.components)

async def ensure_review_delivery(sid):
 async with REVIEW_DELIVERY_LOCKS.setdefault(sid,asyncio.Lock()):
  r=await store.one("SELECT * FROM submissions WHERE id=?",(sid,))
  if not r or r["status"] not in ("pending","awaiting_proof"):
   return False
  if r["review_message"]:
   return True
  ch=bot.get_channel(REVIEW_ID) or await bot.fetch_channel(REVIEW_ID)
  if getattr(getattr(ch,"guild",None),"id",None)!=r["guild"] or ch.permissions_for(ch.guild.default_role).view_channel:
   return False
  marker=f"pb:status:{sid}"
  created=datetime.fromisoformat(r["created"])
  async for msg in ch.history(limit=None,after=created-timedelta(minutes=1)):
   if msg.author.id==bot.user.id and message_has_component(msg,marker):
    await store.attach_review(sid,ch.id,msg.id)
    return True
  await cache_proof_date(r["proof"])
  await warm_pb_icon(r["activity"])
  msg=await ch.send(view=await Review.make(r),allowed_mentions=discord.AllowedMentions.none())
  await store.attach_review(sid,ch.id,msg.id)
  schedule_pb_thumbnail(ch.id,msg.id,r["activity"])
  return True

async def deliver_first_place(sid):
 async with ANNOUNCEMENT_LOCKS.setdefault(sid,asyncio.Lock()):
  pending=await store.one("SELECT * FROM pb_announcement_outbox WHERE pb=? AND message IS NULL",(sid,))
  if not pending:
   return False
  r=await store.one("SELECT * FROM submissions WHERE id=? AND status='approved'",(sid,))
  if not r:
   return False
  ch=bot.get_channel(GENERAL_CHAT_ID) or await bot.fetch_channel(GENERAL_CHAT_ID)
  if getattr(getattr(ch,"guild",None),"id",None)!=r["guild"]:
   return False
  marker=f"pb:newfirst:badge:{sid}"
  created=datetime.fromisoformat(pending["created"])
  async for msg in ch.history(limit=None,after=created-timedelta(minutes=1)):
   if msg.author.id==bot.user.id and message_has_component(msg,marker):
    async with store.lock:
     await store.conn.execute("UPDATE pb_announcement_outbox SET message=? WHERE pb=?",(msg.id,sid))
     await store.conn.commit()
    return True
  previous={"ms":pending["previous_ms"]} if pending["previous_ms"] is not None else None
  standings=await store.ranking(r["guild"],r["category"],r["activity"],r["variant"])
  if not qualifies_for_first_place(r,previous,standings):
   # Superseded before delivery: do not announce a stale #1.
   async with store.lock:
    await store.conn.execute("UPDATE pb_announcement_outbox SET message=0 WHERE pb=?",(sid,))
    await store.conn.commit()
   return False
  board=await store.boss_board(r["guild"],r["activity"])
  url=f"https://discord.com/channels/{r['guild']}/{board['channel']}/{board['message']}" if board else None
  await warm_pb_icon(r["activity"])
  msg=await ch.send(view=FirstPlaceAnnouncementCard(r,previous,url),suppress_embeds=True,
                    allowed_mentions=discord.AllowedMentions(users=True,roles=False,everyone=False))
  async with store.lock:
   await store.conn.execute("UPDATE pb_announcement_outbox SET message=? WHERE pb=?",(msg.id,sid))
   await store.conn.commit()
  schedule_pb_thumbnail(ch.id,msg.id,r["activity"])
  return True

async def retry_pb_deliveries():
 while not bot.is_closed():
  for query,handler,key in (
   ("SELECT id FROM submissions WHERE status IN ('pending','awaiting_proof') AND review_message IS NULL",ensure_review_delivery,"id"),
   ("SELECT pb FROM pb_announcement_outbox WHERE message IS NULL",deliver_first_place,"pb"),
  ):
   for row in await store.all(query):
    try:
     await handler(row[key])
    except Exception:
     logging.exception("PB delivery recovery failed id=%s",row[key])
  for row in await store.all("SELECT DISTINCT guild,activity FROM pb_refresh_pending"):
   try:
    await refresh_panel(row["guild"],row["activity"])
   except Exception:
    logging.exception("PB board refresh recovery failed")
  await asyncio.sleep(120)

async def announce_first_place(r, previous_leader):
 # Read the final approved standings, not just the review-card projection.
 standings=await store.ranking(r["guild"],r["category"],r["activity"],r["variant"])
 if not qualifies_for_first_place(r,previous_leader,standings):
  return False
 if not GENERAL_CHAT_ID or (GUILD_ID and r["guild"]!=GUILD_ID):
  return False
 try:
  channel=bot.get_channel(GENERAL_CHAT_ID) or await bot.fetch_channel(GENERAL_CHAT_ID)
  if getattr(getattr(channel,"guild",None),"id",None)!=r["guild"]:
   logging.error("PB general-chat channel does not belong to submission guild")
   return False
  board=await store.boss_board(r["guild"],r["activity"])
  url=(f"https://discord.com/channels/{r['guild']}/{board['channel']}/{board['message']}"
       if board else None)
  await warm_pb_icon(r["activity"])
  msg=await channel.send(
   view=FirstPlaceAnnouncementCard(r,previous_leader,url),
   suppress_embeds=True,
   allowed_mentions=discord.AllowedMentions(users=True,roles=False,everyone=False)
  )
  schedule_pb_thumbnail(channel.id,msg.id,r["activity"])
  logging.info("Announced new Novus #1 submission %s in general chat",r["id"])
  return True
 except (discord.Forbidden,discord.HTTPException):
  logging.exception("Unable to post new Novus #1 PB %s to general chat",r["id"])
  return False


async def decide(i,sid,choice,verified_date=None,expected_proof=None,reason=None):
 if not is_staff(i):return await notice(i, False, "Staff only.",ephemeral=True)
 r=await store.one("SELECT * FROM submissions WHERE id=?",(sid,))
 if not r or r["guild"]!=i.guild_id:return await notice(i, False, "Record not found.",ephemeral=True)
 if r["status"] not in ("pending","awaiting_proof"):return await notice(i, False, "Already resolved.",ephemeral=True)
 normalized_date=None
 if choice=="approve":
  if expected_proof is not None and r["proof"]!=expected_proof:
   return await notice(i,False,"Proof changed. Open the current review again.",ephemeral=True)
  if not valid_tick_time(r["ms"]):
   return await notice(i,False,"This older PB has an invalid stored tick time. Request a new submission.",ephemeral=True)
  if not verified_date:
   return await notice(i, False, 
    "Verify the PB date shown in the screenshot or clip before approving.",ephemeral=True
   )
  if verified_date:
   parsed_date=parse_pb_date(verified_date)
   if parsed_date is None:
    return await notice(i, False, "Enter the proof date as MM/DD/YYYY or MM-DD-YYYY.",ephemeral=True)
   if not pb_date_eligible(parsed_date):
    return await notice(i, False, "Only PBs on or after November 7, 2026 are eligible.",ephemeral=True)
   if parsed_date>datetime.now(timezone.utc).date():
    return await notice(i, False, "The PB date cannot be in the future.",ephemeral=True)
   normalized_date=parsed_date.isoformat()
  saved=archive_path(DBPATH,r["proof"])
  if (not r["proof"] or discord_attachment_key(r["proof"])
      or (saved is not None and not saved.is_file())):
   return await notice(i, False, 
    f"Proof is missing or expired. Try `/pbviewproof {sid}` to recover it, or use Request Proof for a new upload.",
    ephemeral=True,
   )
 if choice=="request" and r["status"]=="awaiting_proof":
  return await notice(i, False, "Already awaiting proof.",ephemeral=True)
 previous_leader=(await store.best_approved(i.guild_id,r["category"],r["activity"],r["variant"])) if choice=="approve" else None
 target={"approve":"approved","deny":"denied","request":"awaiting_proof"}[choice]
 if not await store.change(sid,r["status"],target,i.user.id,pb_date=normalized_date,expected_proof=r["proof"] if choice=="approve" else None):
  return await notice(i, False, "Another reviewer updated this record.",ephemeral=True)
 updated=await store.one("SELECT * FROM submissions WHERE id=?",(sid,))
 await i.response.edit_message(view=await Review.make(updated),allowed_mentions=discord.AllowedMentions.none())
 if i.message:schedule_pb_thumbnail(i.channel_id,i.message.id,updated["activity"])
 if choice=="approve":
  await refresh_panel(i.guild_id,updated["activity"])
  try:
   await deliver_first_place(sid)
  except Exception:
   logging.exception("Unexpected failure announcing Novus Apex submission #%s",sid)
 if choice in ("request","deny"):
  title="PB Denied" if choice=="deny" else "PB Proof Required"
  explanation=reason or ("Staff could not approve this PB." if choice=="deny" else "Staff requested a new screenshot or clip showing the run date.")
  next_step=("Submit a corrected PB using the leaderboard." if choice=="deny" else f"Use `/pbproof` with submission ID {sid} in Novus.")
  embed=discord.Embed(title=f"✦ NOVUS | {title}",description=f"**{pb_activity_label(r['activity'],r['variant'])}** · **{fmt(r['ms'])}**\n-# Submission #{sid}\n\n**Reason**\n{explanation}\n\n{next_step}",colour=RED if choice=="deny" else GOLD)
  try:
   user=await bot.fetch_user(r["submitter"])
   await user.send(embed=embed,allowed_mentions=discord.AllowedMentions.none())
   logging.info("PB #%s %s DM delivered to submitter %s",sid,choice,r["submitter"])
  except discord.HTTPException:
   logging.warning("PB #%s %s DM could not be delivered to submitter %s",sid,choice,r["submitter"])
   await i.followup.send(f"PB #{sid} updated, but the member could not receive a DM. Please contact them directly.",ephemeral=True)

class DenyPBModal(LoggedModal,title="✦ NOVUS | Deny PB"):
 def __init__(self,sid):
  super().__init__(timeout=300)
  self.sid=sid
  self.reason=ui.TextInput(label="Reason for denial",style=discord.TextStyle.paragraph,required=True,max_length=500,placeholder="Explain what the member needs to correct.")
  self.add_item(self.reason)
 async def on_submit(self,i):
  reason=self.reason.value.strip()
  if not reason:
   return await pb_submission_error(i,False,"Enter a reason before denying this PB.",ephemeral=True)
  await decide(i,self.sid,"deny",reason=reason)


class PBSubmissionIssueModal(LoggedModal,title="✦ NOVUS | PB Submission Issue"):
 def __init__(self,detail):
  super().__init__(timeout=300)
  self.add_item(ui.TextDisplay(content="**Action required**\n"+detail))
 async def on_submit(self,i):
  await i.response.defer(ephemeral=True)


class PBSubmissionIssueView(LoggedView):
 def __init__(self,detail):
  super().__init__(timeout=900)
  self.detail=detail
  button=ui.Button(label="View Details",style=discord.ButtonStyle.danger)
  async def open_details(i):
   await i.response.send_modal(PBSubmissionIssueModal(self.detail))
  button.callback=open_details
  self.add_item(button)


async def pb_submission_error(i,followup,detail,**kwargs):
 logging.info("PB submission validation failed | user=%s | action=%s | reason=%s",i.user.id,i.id,detail)
 embed=discord.Embed(title="✦ NOVUS | PB Submission Issue",description=f"**Action required**\n{detail}",colour=RED)
 return await notice(i,followup,embed=embed,view=PBSubmissionIssueView(detail),ephemeral=True)


class ApprovePBDateModal(LoggedModal,title="✦ NOVUS | Verify PB Date"):
 def __init__(self,sid,suggested=None,expected_proof=None):
  super().__init__(timeout=300)
  self.sid=sid
  self.expected_proof=expected_proof
  parsed=parse_pb_date(suggested) if suggested else None
  self.verified_date=ui.TextInput(
   default=parsed.strftime("%m/%d/%Y") if parsed else None,
   placeholder="MM/DD/YYYY",
   max_length=10,
   custom_id="pb:approve:verified_date"
  )
  self.add_item(ui.Label(
   text="Date shown in proof",
   description="Confirm the suggested date against proof, or enter it manually if blank.",
   component=self.verified_date
  ))

 async def on_submit(self,i):
  await decide(i,self.sid,"approve",verified_date=self.verified_date.value,expected_proof=self.expected_proof)


class ProofUploadModal(LoggedModal,title="✦ NOVUS | PB Proof"):
 def __init__(self,sid):
  super().__init__(timeout=300)
  self.sid=sid
  self.proof_upload=ui.FileUpload(
   custom_id="pb:proof:upload",
   required=True,
   min_values=1,
   max_values=1
  )
  self.add_item(ui.Label(
   text="Proof",
   description="Upload the PB screenshot or clip with the run date visible.",
   component=self.proof_upload
  ))

 async def on_submit(self,i):
  r=await store.one(
   "SELECT * FROM submissions WHERE id=? AND guild=?",
   (self.sid,i.guild_id)
  )
  if not r or (r["submitter"]!=i.user.id and not is_staff(i)):
   return await pb_submission_error(i, False, "PB not found or not yours.",ephemeral=True)
  if r["status"] not in ("pending","awaiting_proof"):
   return await pb_submission_error(i, False, "PB is already resolved.",ephemeral=True)

  attachment=self.proof_upload.values[0]
  if not (attachment.content_type or "").startswith(("image/","video/")):
   return await pb_submission_error(i, False, "Only image/video files accepted.",ephemeral=True)

  if not discord_attachment_key(attachment.url):
   return await pb_submission_error(i, False, "Discord did not return a valid proof attachment URL.",ephemeral=True)

  await save_interaction_proof(i,r,attachment.url)


class ProofUploadView(LoggedView):
 def __init__(self,sid):
  super().__init__(timeout=900)
  self.sid=sid
  attach=ui.Button(
   label="Attach Proof",
   style=discord.ButtonStyle.primary,
   custom_id=f"pb:proof:button:{sid}"
  )
  async def attach_clicked(i):
   await i.response.send_modal(ProofUploadModal(self.sid))
  attach.callback=attach_clicked
  self.add_item(attach)


def submission_key(g,u,cat,act,variant,member_ids,ms,pb_date,proof_identity):
 return hashlib.sha256(json.dumps([g,cat,act,canonical_raid_variant(cat,act,variant),
   sorted(set(member_ids.split(","))),ms,proof_identity],separators=(",",":")).encode()).hexdigest()

def proof_digest(path):
 with path.open("rb") as file:
  return hashlib.file_digest(file,"sha256").hexdigest()

async def submit(i,cat,act,variant,t,pb_date,members,proof=""):
 try:
  entered_ms=parse_ms(t)
  ms=round_pb_time(entered_ms)
 except ValueError as e:return await pb_submission_error(i, False, str(e),ephemeral=True)
 if entered_ms!=ms:
  logging.info("PB time rounded | user=%s | entered_ms=%s | normalized_ms=%s",i.user.id,entered_ms,ms)

 # The member enters the time only; staff verifies the run date from the proof.
 # Retain optional legacy dates for previously opened submission forms.
 parsed_date=parse_pb_date(pb_date) if pb_date else None
 if pb_date and parsed_date is None:
  return await pb_submission_error(i, False, "Invalid PB date format.",ephemeral=True)
 if parsed_date and not pb_date_eligible(parsed_date):
  return await pb_submission_error(i, False, 
   "Only PBs achieved on or after **November 7, 2026** are eligible.",ephemeral=True
  )
 if parsed_date and parsed_date>datetime.now(timezone.utc).date():
  return await pb_submission_error(i, False, "The PB date cannot be in the future.",ephemeral=True)
 normalized_date=parsed_date.isoformat() if parsed_date else None

 if variant not in CATS.get(cat,{}).get(act,()):
  return await pb_submission_error(i, False, "Choose a listed format for this activity.",ephemeral=True)
 required=team_size(cat,variant,act)
 if not members:
  return await pb_submission_error(i, False, "Select at least one party member.",ephemeral=True)
 if cat=="Bosses" and act in NON_SOLO_BOSSES and len(members)>2:
  return await pb_submission_error(i, False, 
   f"Select no more than two Discord members for **{act}**.",
   ephemeral=True
  )
 if required is not None and len(members)!=required:
  return await pb_submission_error(i, False, f"Expected {required} Discord member(s) for this category.",ephemeral=True)
 if len({m.id for m in members})!=len(members):
  return await pb_submission_error(i, False, "Each party member can only be selected once.",ephemeral=True)
 if proof and not valid_url(proof):
  return await pb_submission_error(i, False, "Provide an HTTP(S) proof link, or add proof later with /pbproof.",ephemeral=True)

 try:ch=bot.get_channel(REVIEW_ID) or await bot.fetch_channel(REVIEW_ID)
 except discord.HTTPException:return await pb_submission_error(i, False, "Staff review channel not available.",ephemeral=True)

 await i.response.defer(thinking=True,ephemeral=True)
 if discord_attachment_key(proof):
  try:
   async with aiohttp.ClientSession() as session:
    proof=await archive_discord_proof(DBPATH,session,proof)
  except (ProofUnavailable,aiohttp.ClientError,TimeoutError,EOFError,OSError):
   return await pb_submission_error(i, True, "Couldn’t archive that upload. Reattach the original proof.",ephemeral=True)
 names=", ".join(m.display_name for m in members)
 member_ids=",".join(str(m.id) for m in members)
 path=archive_path(DBPATH,proof)
 identity=await asyncio.to_thread(proof_digest,path) if path else (proof or f"interaction:{i.id}")
 key=submission_key(i.guild_id,i.user.id,cat,act,variant,member_ids,ms,normalized_date,identity)
 sid,created=await store.add_once(key,i.guild_id,i.user.id,cat,act,variant,names,member_ids,ms,normalized_date,proof)
 logging.info("PB submission saved | user=%s | id=%s | created=%s | activity=%s | format=%s",i.user.id,sid,created,act,variant)
 r=await store.one("SELECT * FROM submissions WHERE id=?",(sid,))
 if not created:
  if path and proof!=r["proof"]:
   try:path.unlink(missing_ok=True)
   except OSError:logging.warning("Could not remove redundant proof upload")
  return await notice(i,True,embed=discord.Embed(title="✦ NOVUS | PB Already Submitted",description=f"PB #{sid} already exists ({r['status']}). No duplicate created." + ("" if r["review_message"] else " Staff delivery not yet confirmed."),colour=GOLD),ephemeral=True)
 try:
  if not await ensure_review_delivery(sid):
   return await notice(i,True,embed=discord.Embed(title="✦ NOVUS | PB Saved",description=f"PB #{sid} saved; staff review delivery pending. No need to resubmit.",colour=GOLD),ephemeral=True)
 except (discord.HTTPException,aiosqlite.Error):
  logging.exception("Staff review message failed")
  return await notice(i, True, embed=discord.Embed(title="✦ NOVUS | PB Saved",description=f"PB #{sid} saved; staff review delivery will be retried. No need to resubmit.",colour=GOLD),ephemeral=True)
 await notice(i, True, embed=discord.Embed(title="✦ NOVUS | PB Submitted",description=f"{check()} **{pb_activity_label(act,variant)}** · **{fmt(ms)}**\n-# Submission #{sid}"+ (" · Rounded to nearest game tick" if entered_ms!=ms else "")+"\n\nSaved and delivered for staff review. " + ("Proof received." if proof else "Attach dated proof below, or use `/pbproof` later.")+"\n-# Run date must be visible and all players must have been Novus members at the time.",colour=0x57B96C),
  ephemeral=True,
  view=None if proof else ProofUploadView(sid)
 )

def parse_submission_details(raw):
 # Submission is time-only. Accept legacy time/date input from old open modals.
 match=re.fullmatch(
  r"\s*(.+?)(?:\s*[|,]\s*(\d{1,2}-\d{1,2}-\d{4}|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}))?\s*",
  raw.strip()
 )
 if not match:
  return None
 time_value,pb_date=match.groups()
 return pb_date,time_value


async def submit_modal_details(i,category,activity,variant,details_input,members_select,proof_upload):
 parsed=parse_submission_details(details_input.value)
 if not parsed:
  return await pb_submission_error(i, False, 
   "Use **MM:SS.ss or SS.ss**. The run date must be visible in your proof.",
   ephemeral=True
  )
 attachment=next(iter(proof_upload.values),None)
 if attachment is None:
  return await pb_submission_error(i, False, 
   "Upload a dated screenshot or video clip before submitting your PB.",
   ephemeral=True
  )
 if not (attachment.content_type or "").startswith(("image/","video/")):
  return await pb_submission_error(i, False, "Only image/video proof files are accepted.",ephemeral=True)
 if attachment.size>20*1024*1024:
  return await pb_submission_error(i, False, "Proof must be 20 MiB or smaller.",ephemeral=True)
 if not discord_attachment_key(attachment.url):
  return await pb_submission_error(i, False, 
   "Discord did not return a valid proof attachment. Try another file.",ephemeral=True
  )
 pb_date,time_value=parsed
 await submit(i,category,activity,variant,time_value,pb_date,members_select.values,proof=attachment.url)


def pb_time_field():
 return ui.TextInput(
  max_length=20,
  custom_id="pb:submit:details"
 )


def pb_party_field():
 return ui.UserSelect(
  placeholder="Search Discord members",min_values=1,max_values=8,
  custom_id="pb:submit:members"
 )


def pb_proof_field():
 return ui.FileUpload(
  custom_id="pb:submit:proof",required=True,
  min_values=1,max_values=1
 )


class RaidSubmitModal(LoggedModal,title="✦ NOVUS | Raid PB Submission"):
 def __init__(self,activity):
  if activity not in RAIDS:
   raise ValueError("Unknown raid")
  super().__init__(timeout=300)
  self.activity=activity
  self.title=f"✦ NOVUS | {RAID_LABELS[activity]} PB"
  self.format_select=ui.Select(
   placeholder="Choose mode / team size",
   options=[discord.SelectOption(label=mode,value=mode) for mode in RAIDS[activity]],
   min_values=1,max_values=1,required=True,custom_id="pb:submit:format"
  )
  self.details_input=pb_time_field()
  self.members_select=pb_party_field()
  self.proof_upload=pb_proof_field()
  self.add_item(ui.Label(
   text=f"{RAID_LABELS[activity]} format",
   description="Choose the exact raid mode and team size.",
   component=self.format_select
  ))
  self.add_item(ui.Label(
   text="PB time",
   description="Auto-rounded to nearest 0.60s tick. Date must be visible in proof.",
   component=self.details_input
  ))
  self.add_item(ui.Label(
   text="Party members",
   description="Select every Novus member in the run.",
   component=self.members_select
  ))
  self.add_item(ui.Label(
   text="PB proof (required)",
   description="Upload a screenshot or clip showing the eligible run date.",
   component=self.proof_upload
  ))

 async def on_submit(self,i):
  selected=self.format_select.values[0]
  if selected not in RAIDS[self.activity]:
   return await pb_submission_error(i, False, 
    "Choose a valid format for this raid.",ephemeral=True
   )
  await submit_modal_details(i,"Raids",self.activity,selected,
                             self.details_input,self.members_select,self.proof_upload)


def all_raid_submission_options():
 """All 22 existing raid brackets fit in one modal dropdown."""
 return [
  discord.SelectOption(
   label=f"{RAID_LABELS[activity]} · {variant}",
   value=f"{activity}|||{variant}",
  )
  for activity,variants in RAIDS.items() for variant in variants
 ]


class AllRaidSubmitModal(LoggedModal,title="✦ NOVUS | Submit Raid PB"):
 """Open all raid and format choices directly from the public submit button."""
 def __init__(self):
  super().__init__(timeout=300)
  self.raid_select=ui.Select(
   placeholder="Select raid and format",
   options=all_raid_submission_options(),
   min_values=1,max_values=1,required=True,
   custom_id="pb:submit:raid-format"
  )
  self.details_input=pb_time_field()
  self.members_select=pb_party_field()
  self.proof_upload=pb_proof_field()
  self.add_item(ui.Label(
   text="Raid / format",
   description="Choose TFA, CoX, ToB, or ToA and its exact mode / team size.",
   component=self.raid_select
  ))
  self.add_item(ui.Label(
   text="PB time",
   description="Auto-rounded to nearest 0.60s tick. Date must be visible in proof.",
   component=self.details_input
  ))
  self.add_item(ui.Label(
   text="Party members",
   description="Select every Novus member in the run.",
   component=self.members_select
  ))
  self.add_item(ui.Label(
   text="PB proof (required)",
   description="Upload a screenshot or clip showing the eligible run date.",
   component=self.proof_upload
  ))

 async def on_submit(self,i):
  try:
   activity,variant=self.raid_select.values[0].split("|||",1)
  except (IndexError,ValueError):
   return await pb_submission_error(i, False, "Choose a raid and format.",ephemeral=True)
  if activity not in RAIDS or variant not in RAIDS[activity]:
   return await pb_submission_error(i, False, "Choose a valid raid format.",ephemeral=True)
  await submit_modal_details(i,"Raids",activity,variant,
                             self.details_input,self.members_select,self.proof_upload)


def standard_boss_submission_options():
 """Single-variant bosses, including Gauntlet and Corrupted Gauntlet separately."""
 return [
  discord.SelectOption(label=activity,value=activity)
  for activity,variants in sorted(BOSSES.items(),key=lambda item:item[0].casefold())
  if variants==["Standard"]
 ]


def special_boss_submission_options():
 """Combine DT2 Normal/Awakened and Nex/Huey sizes so proof fits in the modal."""
 choices=[
  discord.SelectOption(label=f"{activity} · {mode}",value=f"{activity}|||{mode}")
  for activity in sorted(BOSSES,key=str.casefold)
  if activity not in TEAM_BOSS_SIZES and set(BOSSES[activity])=={"Normal","Awakened"}
  for mode in BOSSES[activity]
 ]
 choices.extend(
  discord.SelectOption(label=f"{activity} · {size}",value=f"{activity}|||{size}")
  for activity,formats in TEAM_BOSS_SIZES.items() for size in formats
 )
 return choices


class BossSubmitModal(LoggedModal,title="✦ NOVUS | Submit Boss PB"):
 """Five modal fields: two boss dropdowns, PB time, party and optional proof."""
 def __init__(self):
  super().__init__(timeout=300)
  self.boss_select=ui.Select(
   placeholder="Select a boss",
   options=standard_boss_submission_options(),
   min_values=0,max_values=1,required=False,
   custom_id="pb:submit:boss-standard"
  )
  self.special_boss_select=ui.Select(
   placeholder="Select DT2 mode, Nex or Hueycoatl size",
   options=special_boss_submission_options(),
   min_values=0,max_values=1,required=False,
   custom_id="pb:submit:boss-special"
  )
  self.details_input=pb_time_field()
  self.members_select=pb_party_field()
  self.proof_upload=pb_proof_field()
  self.add_item(ui.Label(
   text="Bosses",
   description="Choose a boss here, OR one option from below.",
   component=self.boss_select
  ))
  self.add_item(ui.Label(
   text="DT2 / Nex / Hueycoatl",
   description="DT2: choose Normal or Awakened. Nex/Huey: choose team size.",
   component=self.special_boss_select
  ))
  self.add_item(ui.Label(
   text="PB time",
   description="Auto-rounded to nearest 0.60s tick. Date must be visible in proof.",
   component=self.details_input
  ))
  self.add_item(ui.Label(
   text="Party members",
   description="Select every Novus member in the run.",
   component=self.members_select
  ))
  self.add_item(ui.Label(
   text="PB proof (required)",
   description="Upload a screenshot or clip showing the eligible run date.",
   component=self.proof_upload
  ))

 async def on_submit(self,i):
  standard=next(iter(self.boss_select.values),None)
  special=next(iter(self.special_boss_select.values),None)
  if bool(standard)==bool(special):
   return await pb_submission_error(i, False, 
    "Select exactly one boss from either dropdown, not both.",ephemeral=True
   )
  if standard:
   if standard not in BOSSES or BOSSES[standard]!=["Standard"]:
    return await pb_submission_error(i, False, "Choose a valid standard boss.",ephemeral=True)
   activity,variant=standard,"Standard"
  else:
   try:
    activity,variant=special.split("|||",1)
   except ValueError:
    return await pb_submission_error(i, False, "Choose a boss and its format.",ephemeral=True)
   if activity in TEAM_BOSS_SIZES:
    if variant not in TEAM_BOSS_SIZES[activity]:
     return await pb_submission_error(i, False, 
      "Choose a valid Nex or Hueycoatl team size.",ephemeral=True
     )
   elif activity not in BOSSES or set(BOSSES[activity])!={"Normal","Awakened"} or variant not in BOSSES[activity]:
    return await pb_submission_error(i, False, 
     "Choose a valid DT2 boss and Normal or Awakened mode.",ephemeral=True
    )
  await submit_modal_details(i,"Bosses",activity,variant,
                             self.details_input,self.members_select,self.proof_upload)


@bot.tree.command(name="mypbs",description="View your Novus Apex points, placements and approved PBs")
@app_commands.guild_only()
async def mypbs(i:discord.Interaction):
 await show_my_pbs(i)

@bot.tree.command(name="pbproof",description="Attach PB proof or let staff replace proof on an approved PB")
@app_commands.guild_only()
@app_commands.describe(submission_id="Your PB submission number",url="Proof URL (optional)",attachment="Screenshot or video clip (optional)")
async def pbproof(i:discord.Interaction,submission_id:int,url:str="",attachment:discord.Attachment=None):
 r=await store.one("SELECT * FROM submissions WHERE id=? AND guild=?",(submission_id,i.guild_id))
 if not r or (r["submitter"]!=i.user.id and not is_staff(i)):
  return await pb_submission_error(i, False, "PB not found or not yours.",ephemeral=True)
 if r["status"]=="approved" and not is_staff(i):
  return await pb_submission_error(i, False, "Ask staff to replace proof for an approved PB.",ephemeral=True)
 if r["status"] not in ("pending","awaiting_proof","approved"):
  return await pb_submission_error(i, False, "PB is already resolved.",ephemeral=True)
 proof=attachment.url if attachment else url.strip()
 if not valid_url(proof):return await pb_submission_error(i, False, "Provide a valid URL or attach an image/video.",ephemeral=True)
 if attachment and not (attachment.content_type or "").startswith(("image/","video/")):
  return await pb_submission_error(i, False, "Only image/video files accepted.",ephemeral=True)
 if attachment and not discord_attachment_key(proof):
  return await pb_submission_error(i, False, "Discord did not return a valid proof attachment URL.",ephemeral=True)
 await save_interaction_proof(i,r,proof)

@bot.tree.command(name="pbclear",description="Clear all Novus Apex PB submissions and leaderboard records")
@app_commands.guild_only()
async def pbclear(i:discord.Interaction):
 if not is_council_or_founder(i):
  return await notice(i, False, "Council or Founder only.",ephemeral=True)

 await i.response.defer(ephemeral=True,thinking=True)
 rows=await store.all(
  "SELECT review_channel,review_message FROM submissions WHERE guild=?",
  (i.guild_id,)
 )
 deleted_cards=0
 for r in rows:
  if not r["review_channel"] or not r["review_message"]:
   continue
  try:
   ch=bot.get_channel(r["review_channel"]) or await bot.fetch_channel(r["review_channel"])
   msg=await ch.fetch_message(r["review_message"])
   await msg.delete()
   deleted_cards+=1
  except discord.NotFound:
   pass
  except discord.HTTPException as exc:
   logging.warning("Could not delete an old PB card | guild_id=%s message_id=%s status=%s code=%s",
                   i.guild_id,r["review_message"],exc.status,exc.code)

 await store.clear_guild(i.guild_id)
 await refresh_panel(i.guild_id)
 await notice(i, True, 
  f"Cleared **{len(rows)}** PB submission(s). "
  f"Removed **{deleted_cards}** staff review card(s). "
  "The PB database is back to **0 submissions**.",
  ephemeral=True
 )

async def post_current_pb_board(channel,guild_id):
 """Post standalone Overall and Raids Top 10 snapshots without updating tracked panels.

 Reuse the live Home and RaidTop10 views, posting them in the same order as
 #pb-leaderboard: overall first, raids second.
 """
 mentions=discord.AllowedMentions.none()
 overall=await Home.make(guild_id)
 overall_msg=await channel.send(**overall.send_options(),allowed_mentions=mentions)
 try:
  raids=await RaidTop10.make(guild_id)
  raid_msg=await channel.send(**raids.send_options(),allowed_mentions=mentions)
 except Exception:
  # Avoid leaving a half-posted pair when the second send fails.
  try:
   await overall_msg.delete()
  except discord.HTTPException:
   logging.exception("Could not remove partial /pbpost overall snapshot")
  raise
 return overall_msg,raid_msg


@bot.tree.command(name="pbpost",description="Post Novus Apex Overall and Raids Top 10 leaderboards here")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def pbpost(i:discord.Interaction):
 if not is_staff(i):
  return await notice(i, False, "Staff only.",ephemeral=True)
 if not i.channel or not hasattr(i.channel,"send"):
  return await notice(i, False, 
   "Use this in a text channel where I can post the board.",ephemeral=True
  )
 me=i.guild.me
 perms=i.channel.permissions_for(me) if me else None
 if not perms or not perms.view_channel or not perms.send_messages or not perms.embed_links:
  return await notice(i, False, 
   "Novus Apex needs View Channel, Send Messages, and Embed Links here.",
   ephemeral=True
  )
 await i.response.defer(ephemeral=True)
 try:
  main,raids=await post_current_pb_board(i.channel,i.guild_id)
  await notice(i, True, 
   f"Posted **NOVUS Overall Top 10**: {main.jump_url}\n"
   f"Posted **NOVUS Raids Top 10**: {raids.jump_url}\n"
   "-# These are snapshots; the main PB leaderboard remains unchanged.",
   ephemeral=True
  )
 except (discord.Forbidden,discord.HTTPException):
  logging.exception("Could not post PB board copy in channel %s",i.channel_id)
  await notice(i, True, 
   "Discord could not post the PB board here. Check Novus Apex permissions and try again.",
   ephemeral=True
  )
 except Exception:
  logging.exception("PB board copy failed in channel %s",i.channel_id)
  await notice(i, True, 
   "Could not post the PB board copy. Check the Novus Apex logs.",
   ephemeral=True
  )



async def rebuild_public_pb_panel(channel,g):
 """Replace the public PB channel in order: overall, raids, two directories, PB boards."""
 old_records=[
  await store.banner(g),await store.panel(g),await store.raid_panel(g),
  await store.primary_directory(g),await store.boss_panel(g),
  await store.snapshot_panel(g),await store.footer(g),
  *(await store.boss_boards(g)),*(await store.raid_pages(g)),
 ]
 # Keep old posts visible while building the replacement board.
 await store.clear_boss_boards(g)
 mentions=discord.AllowedMentions.none()
 home=await Home.make(g)
 panel_msg=await channel.send(**home.send_options(),allowed_mentions=mentions)
 split_directory=g==NOVUS_GUILD_ID
 raid_msg=None
 first_directory=None
 if split_directory:
  raid_view=await RaidTop10.make(g)
  raid_msg=await channel.send(**raid_view.send_options(),allowed_mentions=mentions)
  first_directory=await channel.send(view=BossDirectory(page=1),allowed_mentions=mentions)
 boss_msg=await channel.send(
  view=BossDirectory(page=2 if split_directory else None),
  allowed_mentions=mentions
 )

 jump_links={}
 for activity in ("Inferno","Fortis Colosseum","Fight Caves",*RAIDS):
  board_msg=await write_linked_board(channel,g,activity)
  await store.set_boss_board(g,activity,channel.id,board_msg.id)
  jump_links[activity]=board_msg.jump_url
 for activity in PB_DIRECTORY_ORDER:
  if activity not in BOSSES or activity in ("Inferno","Fortis Colosseum","Fight Caves"):
   continue
  board_msg=await write_linked_board(channel,g,activity)
  await store.set_boss_board(g,activity,channel.id,board_msg.id)
  jump_links[activity]=board_msg.jump_url

 if first_directory is not None:
  await first_directory.edit(view=BossDirectory(jump_links,page=1),allowed_mentions=mentions)
 await boss_msg.edit(
  view=BossDirectory(jump_links,page=2 if split_directory else None),
  allowed_mentions=mentions
 )
 async with PUBLIC_PROOF_LOCK:
  leaders={raid:await store.raid_top3(g,raid) for raid in RAIDS}
  recent=await store.recent_approved(g,3)
  snapshot_msg=(await publish_board_pages(
   channel,g,SNAPSHOT_CONTINUATION_KEY,None,
   snapshot_page_plan(leaders,recent),mentions
  ))[0]
 footer_msg=await channel.send(pb_scroll_to_top_text(panel_msg.jump_url),allowed_mentions=mentions)

 await store.set_panel(g,channel.id,panel_msg.id)
 if raid_msg is not None:
  await store.set_raid_panel(g,channel.id,raid_msg.id)
 if first_directory is not None:
  await store.set_primary_directory(g,channel.id,first_directory.id)
 await store.set_boss_panel(g,channel.id,boss_msg.id)
 await store.set_snapshot_panel(g,channel.id,snapshot_msg.id)
 await store.set_footer(g,channel.id,footer_msg.id)
 async with store.lock:
  await store.conn.execute("DELETE FROM panel_banners WHERE guild=?",(g,))
  await store.conn.commit()

 # Retire only the old, previously tracked messages after the new board is complete.
 seen=set()
 for record in old_records:
  if not record:
   continue
  key=(record["channel"],record["message"])
  if key in seen:
   continue
  seen.add(key)
  try:
   old_channel=bot.get_channel(record["channel"]) or await bot.fetch_channel(record["channel"])
   old_message=await old_channel.fetch_message(record["message"])
   if old_message.author.id==bot.user.id:
    await old_message.delete()
  except discord.NotFound:
   pass
  except discord.HTTPException:
   logging.exception("Could not retire previous PB message %s",record["message"])
 return panel_msg


def apex_panel_identity(message,bot_id,target):
 """Require an existing bot-owned Top 10 card with the expected controls."""
 if target not in {"overall","raids"}:
  raise ValueError("Unknown panel")
 if message.author.id!=bot_id or message.webhook_id:
  raise ValueError("Untrusted panel author")
 def ids(parts):
  for part in parts:
   cid=getattr(part,"custom_id",None)
   if cid:yield cid
   yield from ids(getattr(part,"children",()) or ())
 expected={"pb:home:raid-submit","pb:home:boss-submit","pb:home:rules","pb:home:mine"} if target=="overall" else set()
 title=PB_TOP10_TITLE if target=="overall" else PB_RAIDS_TITLE
 if title not in old_announcement_text(message).splitlines() or set(ids(message.components))!=expected:
  raise ValueError("Unexpected panel layout or controls")


async def refresh_apex_top10(g,target):
 """Refresh exactly one saved card; do not repost or alter the records."""
 if g!=NOVUS_GUILD_ID or target not in {"overall","raids"}:
  raise ValueError("Unsupported panel")
 async with BOARD_REFRESH_LOCKS.setdefault(g,asyncio.Lock()):
  record=await (store.panel(g) if target=="overall" else store.raid_panel(g))
  if not record or record["channel"]!=1568280192936443934:
   raise ValueError("Expected public panel binding unavailable")
  channel=bot.get_channel(record["channel"]) or await bot.fetch_channel(record["channel"])
  if channel.guild.id!=g:
   raise ValueError("Panel guild mismatch")
  msg=await channel.fetch_message(record["message"])
  apex_panel_identity(msg,bot.user.id,target)
  view=await (public_home_view(g) if target=="overall" else RaidTop10.make(g))
  await msg.edit(**view.edit_options(msg),allowed_mentions=discord.AllowedMentions.none())
  verified=await channel.fetch_message(record["message"])
  apex_panel_identity(verified,bot.user.id,target)
  if verified.id!=msg.id:
   raise ValueError("Panel identity changed")
  return msg.id


@bot.tree.command(name="apexconfig",description="Refresh one existing Novus Apex Top 10 panel")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.choices(panel=[app_commands.Choice(name="Overall Top 10",value="overall"),
                             app_commands.Choice(name="Raids Top 10",value="raids")])
async def apexconfig(i:discord.Interaction,panel:app_commands.Choice[str]):
 if i.guild_id!=NOVUS_GUILD_ID or i.channel_id!=1532835276567613531:
  return await i.response.send_message("Founder/Council in mod-chat only.",ephemeral=True)
 await i.response.defer(ephemeral=True,thinking=True)
 try:
  actor=await i.guild.fetch_member(i.user.id)
  if not COUNCIL_IDS&{r.id for r in actor.roles}:
   return await i.followup.send("Founder/Council only.",ephemeral=True)
  message_id=await refresh_apex_top10(i.guild_id,panel.value)
  logging.info("Apex targeted refresh actor=%s panel=%s message=%s",actor.id,panel.value,message_id)
  await i.followup.send(f"Verified existing {panel.name} panel ({message_id}).",ephemeral=True)
 except (ValueError,discord.HTTPException):
  logging.exception("Apex targeted refresh withheld or unverified")
  await i.followup.send("Refresh could not be verified. No new post was created.",ephemeral=True)




APEX_BRANDING_LOCK=asyncio.Lock()

@bot.tree.command(name="apexbranding",description="Inspect or update Top 10 colors without restarting")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(color="New hexadecimal color; omit to inspect current revision",
 expected_revision="Current revision from status",reason="Audit reason for the change")
async def apexbranding(i:discord.Interaction,color:str=None,expected_revision:int=-1,reason:str=""):
 global TOP10_ACCENT
 if i.guild_id!=NOVUS_GUILD_ID or i.channel_id!=1532835276567613531:
  return await i.response.send_message("Founder/Council in mod-chat only.",ephemeral=True)
 await i.response.defer(ephemeral=True,thinking=True)
 try:
  async with APEX_BRANDING_LOCK:
   actor=await i.guild.fetch_member(i.user.id)
   if actor.bot or not COUNCIL_IDS&{r.id for r in actor.roles}:
    return await i.followup.send("Founder/Council only.",ephemeral=True)
   revision,accent=await asyncio.to_thread(live_accent,DBPATH,expected_revision=expected_revision,
    color=color,actor_id=actor.id,reason=reason)
   if color is None:
    return await i.followup.send(f"Revision {revision} | #{accent:06X}. To change, supply this revision, color and reason.",ephemeral=True)
   TOP10_ACCENT=accent
   results=[]
   for target in ("overall","raids"):
    try:
     message_id=await refresh_apex_top10(i.guild_id,target)
     results.append(f"{target}: existing message {message_id} refreshed")
    except Exception:
     logging.exception("Apex live branding refresh unverified panel=%s revision=%s",target,revision)
     results.append(f"{target}: not verified; retry /apexconfig")
   logging.info("Apex live branding revision=%s accent=#%06X actor=%s",revision,accent,actor.id)
   await i.followup.send(f"Saved revision {revision} | #{accent:06X}.\n"+"\n".join(results),ephemeral=True)
 except ValueError as exc:
  await i.followup.send(str(exc),ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
 except Exception:
  logging.exception("Apex live branding request failed")
  await i.followup.send("Operation not fully verified; inspect current revision before retrying.",ephemeral=True)


@bot.tree.command(name="pbpanel",description="Create or refresh the persistent PB panel in this channel")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def pbpanel(i:discord.Interaction):
 if not is_staff(i):
  return await notice(i, False, "Staff only.",ephemeral=True)
 await i.response.defer(ephemeral=True)
 await fetch_activity_emojis(i.guild)
 me=i.guild.me
 perms=i.channel.permissions_for(me) if me else None
 if not perms or not perms.view_channel or not perms.send_messages:
  return await notice(i, True, 
   "I need View Channel and Send Messages in this channel before I can create the PB panel.",
   ephemeral=True
  )
 try:
  async with BOARD_REFRESH_LOCKS.setdefault(i.guild_id,asyncio.Lock()):
   await rebuild_public_pb_panel(i.channel,i.guild_id)
  await notice(i, True, "Refreshed Novus Apex with overall and raids Top 10 posts, directories, and PB leaderboards.",ephemeral=True)
 except discord.Forbidden:
  logging.exception("PB panel send forbidden in channel %s",i.channel_id)
  await notice(i, True, 
   "Discord blocked the PB board post. Check Novus Apex permissions, then run /pbpanel again.",
   ephemeral=True
  )
 except Exception as exc:
  logging.exception("PB panel creation failed")
  await notice(i, True, 
   f"PB panel creation failed: {type(exc).__name__}. Check Railway logs.",
   ephemeral=True
  )

if __name__=="__main__":
 configure_logging("Novus Apex")
 if not TOKEN:raise RuntimeError("DISCORD_TOKEN environment variable is required")
 if not REVIEW_ID:raise RuntimeError("REVIEW_CHANNEL_ID environment variable is required")
 bot.run(TOKEN,log_handler=None)
