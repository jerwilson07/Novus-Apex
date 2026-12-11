"""One-time staff-only Bingo skill evidence report. Read-only APIs; no role changes."""
import asyncio, json, logging, re, os
from io import BytesIO
from datetime import datetime, timezone
from urllib.parse import quote
from collections import Counter
import aiohttp
import discord
from PIL import Image, ImageDraw, ImageFont
from bingo_registration import read_credentials, get_rows, normalize_rsn
from novus_config import GUILD_ID, STAFF_IDS

log=logging.getLogger(__name__)
KEY="bingo_skill_crosscheck_20261202_v15"
OLD_FILES={"novus_bingo_skill_crosscheck_20261202.png","novus_bingo_skill_crosscheck_20261202_clean.png","novus_bingo_skill_crosscheck_20261202_milestones.png","novus_bingo_skill_crosscheck_20261202_difficulty.png","novus_bingo_skill_crosscheck_20261202_endgame.png","novus_bingo_skill_crosscheck_20261202_gm_speed.png","novus_bingo_skill_crosscheck_20261202_skill.png","novus_bingo_skill_crosscheck_20261202_overall.png","novus_bingo_skill_crosscheck_20261202_mastery.png","novus_bingo_skill_crosscheck_20261202_calibrated.png","novus_bingo_skill_crosscheck_20261202_final_review.png","novus_bingo_skill_crosscheck_20261202_independent.png","novus_bingo_skill_crosscheck_20261202_breadth.png"}
OLD_FILES.add("novus_bingo_skill_crosscheck_20261202_staff_review.png")
FILE="novus_bingo_skill_crosscheck_20261202_blert.png"
WOM="https://api.wiseoldman.net/v2"
RP="https://api.runeprofile.com/v1"

async def fetch(session,url,headers=None):
    for attempt in range(2):
        try:
            async with session.get(url,headers=headers,allow_redirects=False) as r:
                if r.status==200:return await r.json()
                if r.status==429 and attempt==0:
                    try:delay=float(r.headers.get("Retry-After","60"))
                    except ValueError:delay=60
                    await asyncio.sleep(max(60,min(delay,120)))
                    continue
                return None
        except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
            if attempt==0:await asyncio.sleep(3)
    return None

# Full encounter active-time splits, never room splits or entry mode.
BLERT="https://blert.io/api/v1"
BLERT_TYPES={1:"ToB",2:"HMT",150:"Colo",220:"Inferno",400:"TFA"}
async def get_blert(session,entries):
    profiles={}
    for e in entries:
        name=normalize_rsn(e["rsn"])
        if not re.fullmatch(r"[a-z0-9 _-]{1,12}",name):continue
        payload=await fetch(session,BLERT+"/players/"+quote(name,safe="")+"/pbs?split=1,2,150,220,400")
        profiles[name]=[p for p in payload if isinstance(p,dict) and p.get("type") in BLERT_TYPES
            and type(p.get("scale")) is int and 1<=p["scale"]<=8
            and type(p.get("ticks")) is int and p["ticks"]>0 and p.get("cid")] if isinstance(payload,list) else []
        await asyncio.sleep(1)
    keys={(p["type"],p["scale"]) for ps in profiles.values() for p in ps}
    records={}
    for scale in sorted({k[1] for k in keys}):
        types=sorted(t for t,sc in keys if sc==scale)
        data=await fetch(session,BLERT+"/leaderboards?splits="+",".join(map(str,types))+"&scale="+str(scale)+"&limit=1&tiedTeamsLimit=0")
        if isinstance(data,dict):
            for t in types:
                rows=data.get(str(t),[])
                if not isinstance(rows,list) or not rows:continue
                r=rows[0]
                if isinstance(r,dict) and r.get("splitType")==t and r.get("scale")==scale and type(r.get("ticks")) is int and r["ticks"]>0:
                    records[t,scale]=r["ticks"]
        await asyncio.sleep(1)
    out={}
    for name,ps in profiles.items():
        best={}
        for p in ps:
            t,scale=p["type"],p["scale"]
            record=records.get((t,scale))
            if not record or p["ticks"]<record:continue
            ratio=record/p["ticks"]
            # Conservative nonlinear bonus. Blert leader is a recorded benchmark,
            # not proof of the absolute global record. Team PBs get less weight.
            strength=max(0,min(1,(ratio-0.55)/0.45))**2
            weight=1 if scale==1 else 0.65
            secs=round(p["ticks"]*0.6)
            label=f'{BLERT_TYPES[t]} {secs//60}:{secs%60:02d}'+(f' ({scale}p)' if scale>1 else '')
            candidate=(strength*weight,label)
            if candidate[0]>best.get(t,(-1,""))[0]:best[t]=candidate
        out[name]=(min(0.9,sum(v[0] for v in best.values())*0.65),
                   [v[1] for v in sorted(best.values(),reverse=True) if v[0]>=0.12][:2],bool(ps))
    log.info("Bingo Blert benchmark coverage players=%d categories=%d",sum(bool(p) for p in profiles.values()),len(records))
    return out

def latest(records):
    out={}
    for key,rsn,submitted,payload in records:
        order=(datetime.strptime(submitted,"%m/%d/%Y %H:%M:%S"),key)
        if rsn not in out or order>out[rsn][0]:out[rsn]=(order,json.loads(payload))
    return [v[1] for v in out.values()]

def objects(node):
    if isinstance(node,dict):
        yield node
        for v in node.values():yield from objects(v)
    elif isinstance(node,list):
        for v in node:yield from objects(v)

def positive_items(payload):
    found=set()
    for o in objects(payload):
        nested=o.get("item") if isinstance(o.get("item"),dict) else {}
        n=o.get("name") or o.get("itemName") or nested.get("name")
        if not isinstance(n,str):continue
        quantity=o.get("quantity",o.get("count",0))
        if o.get("obtained") is True or (type(o.get("obtained")) is int and o["obtained"]>0) or o.get("unlocked") is True or (type(quantity) is int and quantity>0):
            found.add(n.casefold().strip())
    return found

def positive_tasks(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),list):return set()
    return {str(t.get("name") or (t.get("task") or {}).get("name") or "").casefold().strip()
            for t in payload.get("data",[]) if isinstance(t,dict) and t.get("completed") is True
            and t.get("exempt") is False and isinstance(t.get("task") or {},dict)}

def kc(bosses,*keys):
    for k in keys:
        v=bosses.get(k)
        if isinstance(v,dict) and type(v.get("kills")) is int and v["kills"]>=0:return v["kills"]
    return None

def evaluate(entry,wom,clog,ca,blert=(0,[],False)):
    rsn=entry["rsn"].strip()
    m=re.match(r"^\s*(10|[1-9])(?:\D|$)",entry.get("pvm_rating",""))
    claimed=int(m.group(1)) if m else None
    wom=wom if isinstance(wom,dict) else {}
    snapshot=wom.get("latestSnapshot") or {}
    bosses=(snapshot.get("data") or {}).get("bosses") or {}
    try:age=(datetime.now(timezone.utc)-datetime.fromisoformat(snapshot["createdAt"].replace("Z","+00:00"))).days
    except (KeyError,ValueError,TypeError):age=None
    tasks=positive_tasks(ca)
    items=positive_items(clog)
    tier=ca.get("tierReached") if isinstance(ca,dict) and tasks else None
    metrics={
      "CoX":kc(bosses,"chambers_of_xeric"),"CM":kc(bosses,"chambers_of_xeric_challenge_mode"),
      "ToB":kc(bosses,"theatre_of_blood"),"HMT":kc(bosses,"theatre_of_blood_hard_mode"),
      "ToA E":kc(bosses,"tombs_of_amascut_expert"),"TFA":kc(bosses,"the_fractured_archive"),
      "PNM":kc(bosses,"phosanis_nightmare"),"Doom":kc(bosses,"doom_of_mokhaiotl"),
      "Inferno":kc(bosses,"inferno"),"Colo":kc(bosses,"fortis_colosseum","colosseum"),
      "CG":kc(bosses,"corrupted_gauntlet"),"Yama":kc(bosses,"yama"),
      "Hydra":kc(bosses,"alchemical_hydra"),"Muspah":kc(bosses,"phantom_muspah"),
      "Zulrah":kc(bosses,"zulrah"),"Vorkath":kc(bosses,"vorkath")}
    awake={"duke sucellus sleeper","leviathan sleeper","vardorvis sleeper","whispered"}
    awake_count=len(awake&tasks)
    blood="ancient blood ornament kit" in items
    sigil="purifying sigil" in items
    fang_kit="cursed phalanx" in items
    fang=fang_kit or "amascut's remnant" in tasks
    inferno=(metrics["Inferno"] or 0)>0 or "infernal cape" in items
    colo=(metrics["Colo"] or 0)>0 or "dizana's quiver" in items
    contract="contractually unbound" in tasks
    solo_tob=any(t in {"solo theatre of blood","theatre of blood solo"} for t in tasks)
    # Selected exact-name matches only; no inferred PBs.
    gm_speed_groups={
        "Inferno":{"inferno speed-runner"},
        "Colosseum":{"colosseum speed-runner"},
        "ToB":{"theatre (duo) speed-runner","theatre (trio) speed-runner","theatre (4-scale) speed-runner","theatre (5-scale) speed-runner"},
        "HMT":{"theatre: hm (5-scale) speed-runner"},
        "PNM":{"phosani's speedrunner"},
        "Doom":{"doom racer"},
    }
    gm_speed=sum(len(tasks & names) for names in gm_speed_groups.values())
    gm_breadth=sum(bool(tasks & names) for names in gm_speed_groups.values())
    evidence=list(blert[1])
    if gm_speed:evidence.append(f"GM Speed x{gm_speed}")
    if blood:evidence.append("Blood kit")
    elif awake_count:evidence.append(f"Awakened {awake_count}/4")
    if sigil:evidence.append("Purifying sigil")
    elif contract:evidence.append("Yama contract CA")
    if fang:evidence.append("500 ToA Fang kit" if fang_kit else "500+ ToA CA")
    if inferno:evidence.append("Inferno")
    if colo:evidence.append("Quiver")
    if solo_tob:evidence.append("Solo ToB CA")
    if str(tier).casefold() in {"master","grandmaster","grand_master"}:evidence.append(str(tier).replace("_"," ").title()+" CA")
    # Evidence-supported capability, not a claim that all content at a tier is mastered.
    # Provisional holistic estimate: no individual milestone sets a rating floor.
    ehb=wom.get("ehb")
    advanced=[metrics[x] or 0 for x in ("CoX","ToB","HMT","PNM","Doom","TFA","ToA E","CM","CG","Yama")]
    domains=sum(bool(v) for v in (fang,inferno,colo,blood or awake_count==4,sigil or contract,solo_tob))
    tier_key=str(tier).casefold().replace("_","").replace(" ","")
    tier_bonus={"master":0.5,"grandmaster":1.0}.get(tier_key,0)
    # Estimate capability independently; optional CA tiers only add credit.
    raid_depth=sum(min(metrics[k] or 0,150) for k in ("CoX","CM","ToB","HMT","ToA E","TFA"))
    breadth=sum(v>=10 for v in advanced)
    experience=min(8,2+min(3,raid_depth/90)+min(2,breadth*0.35)+min(1,max(0,ehb)/800)) if isinstance(ehb,(int,float)) else min(7,2+min(3,raid_depth/90)+min(2,breadth*0.35))
    direct=max(experience, min(9.5,5+domains*0.75+min(1.5,gm_breadth*0.4)) if domains or gm_speed else 1)
    meaningful=bool(any(metrics.values()) or domains or gm_speed or blert[0] or tier_bonus or (isinstance(ehb,(int,float)) and ehb>0))
    # Self-report is contextual evidence, never a guaranteed floor.
    observed=direct if claimed is None else 0.7*direct+0.3*claimed
    observed=min(10,observed+tier_bonus+blert[0])
    level=max(1,min(10,round(observed))) if meaningful else claimed
    if rsn.casefold().strip()=="p_p":
        level=max(level or 0,9)
        meaningful=True
        evidence.insert(0,"Solo TFA (staff confirmed)")
    # Breadth is required for high overall ratings; CA tier is never a gate.
    # Only cap on affirmative evidence of incomplete awakened competencies.
    awakened_known = isinstance(ca,dict) and isinstance(ca.get("data"),list) and awake.issubset({str(t.get("name") or (t.get("task") or {}).get("name") or "").casefold().strip() for t in ca["data"] if isinstance(t,dict) and isinstance(t.get("task") or {},dict)})
    if level is not None and level>=9 and awakened_known and not blood and awake_count<4:
        level=8
    if normalize_rsn(rsn)=="knightsilver":
        level=6
        meaningful=True
        evidence.insert(0,"ToB specialization")
    status="Unverified"
    if meaningful and claimed is not None:
        if level-claimed>=2:status="Higher evidence"
        elif claimed-level>=2:status="Review claim"
        else:status="Broadly aligned"
    return dict(rsn=rsn,claim=claimed,level=level,status=status,metrics=metrics,
                evidence=", ".join(evidence) or "No direct milestone confirmed",
                ehb=round(ehb) if isinstance(ehb,(float,int)) else None,
                wom=bool(bosses),ca=bool(tasks),clog=bool(items),age=age,blert=blert[2])

def render(rows):
    W=1600; row_h=52; H=315+row_h*len(rows)+155
    im=Image.new("RGB",(W,H),"#141820");d=ImageDraw.Draw(im)
    def font(n,b=False):return ImageFont.truetype("DejaVuSans-Bold.ttf" if b else "DejaVuSans.ttf",n)
    def tx(x,y,t,n=24,col="#e9eef5",b=False):d.text((x,y),str(t),font=font(n,b),fill=col)
    def fit(x,y,t,width,n=23,col="#aab7c9"):
        while n>15 and d.textlength(str(t),font=font(n))>width:n-=1
        if d.textlength(str(t),font=font(n))>width:
            while len(t)>1 and d.textlength(t+"…",font=font(n))>width:t=t[:-1]
            t+="…"
        tx(x,y,t,n,col)
    colors={"Higher evidence":"#83c4ab","Review claim":"#e7b766","Broadly aligned":"#8cafcb","Unverified":"#a5aebd"}
    labels={"Higher evidence":"Underrated themselves","Review claim":"Review discrepancy","Broadly aligned":"Broadly aligned","Unverified":"Insufficient data"}
    cnt=Counter(r["status"] for r in rows)
    tx(48,30,"NOVUS BINGO 2027  |  PVM SKILL CROSS-CHECK",43,"#e7bf86",True)
    tx(50,94,f"{len(rows)} unique signups",26)
    tx(50,139,"Team-balancing review • estimated overall PvM proficiency",24,"#aab7c9")
    for i,k in enumerate(colors):
        x=50+i*380;d.rounded_rectangle((x,182,x+360,247),radius=10,fill="#262d38")
        tx(x+14,197,f"{cnt[k]}  {labels[k]}",20,colors[k],True)
    for x,t in [(50,"RSN"),(285,"SELF"),(405,"EST."),(535,"ASSESSMENT"),(875,"KEY MILESTONES")]:tx(x,276,t,22,"#b8c4d3",True)
    order={"Higher evidence":0,"Review claim":1,"Unverified":2,"Broadly aligned":3}
    for i,r in enumerate(sorted(rows,key=lambda r:(order[r["status"]],-abs((r["level"] or 0)-(r["claim"] or 0)),r["rsn"].casefold()))):
        y=315+i*row_h;d.rectangle((35,y,1565,y+row_h-3),fill="#222935" if i%2==0 else "#1c222c")
        fit(50,y+9,r["rsn"],220,25,"#f1f3f8")
        for x,key in [(285,"claim"),(405,"level")]:
            tx(x,y+9,r[key] if r[key] is not None else "?",25)
        tx(535,y+9,labels[r["status"]],22,colors[r["status"]],True)
        fit(875,y+10,r["evidence"],665,23)
    y=315+row_h*len(rows)+12
    tx(48,y,"Independent estimate; self-rating is context and CA tiers are positive bonuses only.",23,"#b8c4d3")
    tx(48,y+34,"*500+ completion does not prove solo; KC does not prove team size/invocation. Missing or unsynced log ≠ no completion.",20,"#b8c4d3")
    tx(48,y+65,"Ratings are estimates for team balancing; review before assigning teams.",21,"#b8c4d3")
    tx(48,y+100,"Novus Apex - Bingo Skill Review  |  WOM + RuneProfile + Blert  |  "+datetime.now(timezone.utc).strftime("%Y-%m-%d UTC"),21,"#e7bf86",True)
    b=BytesIO();im.save(b,format="PNG",optimize=True);b.seek(0);return b

async def destination(bot):
    guild=bot.get_guild(GUILD_ID)
    if not guild:raise RuntimeError("Guild unavailable")
    ch=await bot.fetch_channel(1567971718260326621)
    if not isinstance(ch,discord.TextChannel) or ch.guild.id!=GUILD_ID or ch.id!=1567971718260326621:raise RuntimeError("Planning channel identity changed")
    if ch.permissions_for(guild.default_role).view_channel:raise RuntimeError("Public channel")
    # Event Coordinator is explicitly authorized for this private planning channel only.
    planning_staff_ids = STAFF_IDS | {1555579727031435436}
    if any(ch.permissions_for(r).view_channel for r in guild.roles if r.id not in planning_staff_ids and not r.is_bot_managed() and not r.permissions.administrator):raise RuntimeError("Nonstaff role access")
    for target,ow in ch.overwrites.items():
        if ow.view_channel is True and not isinstance(target,discord.Role):
            if not isinstance(target,discord.Member) or (not target.bot and target.id!=guild.owner_id and not any(r.id in planning_staff_ids for r in target.roles)):
                raise RuntimeError("Nonstaff member access")
    if not guild.me or not all(getattr(ch.permissions_for(guild.me),p) for p in ("view_channel","send_messages","attach_files","read_message_history")):raise RuntimeError("Missing channel permissions")
    return ch

async def run(bot,store):
    stage="startup"
    try:
        await bot.wait_until_ready()
        async with store.lock:
            await store.conn.execute("CREATE TABLE IF NOT EXISTS bingo_skill_review_delivery (name TEXT PRIMARY KEY, message_id INTEGER NOT NULL)")
            await store.conn.commit()
            if await store.one("SELECT message_id FROM bingo_skill_review_delivery WHERE name=?",(KEY,)):return

        stage="destination"
        ch=await destination(bot)
        stage="original report validation"
        originals=[]
        existing=None
        async for msg in ch.history(limit=150):
            if msg.author.id!=bot.user.id:continue
            if any(a.filename in OLD_FILES for a in msg.attachments):originals.append(msg)
            if any(a.filename==FILE for a in msg.attachments):existing=msg
        if existing:
            for original in originals:await original.delete()
            async with store.lock:
                await store.conn.execute("INSERT OR IGNORE INTO bingo_skill_review_delivery VALUES (?,?)",(KEY,existing.id));await store.conn.commit()
            return
        if not originals:raise RuntimeError("Original report not found")
        log.info("Bingo skill crosscheck starting; staff-only destination verified channel=%s",ch.id)
        stage="profile and signup retrieval"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=35),headers={"User-Agent":"NovusApex/1.0 (OSRS clan skill review)"}) as session:
            entries=latest(await get_rows(read_credentials(),session))
            if not entries or len(entries)>200:raise RuntimeError("Unexpected registration count")
            bulk=await fetch(session,WOM+"/groups/25802/bulk-hiscores")
            lookup={}
            if isinstance(bulk,list):
                for item in bulk:
                    if not isinstance(item,dict):continue
                    p=item.get("player") or {}; snap=item.get("snapshot") or item.get("latestSnapshot")
                    if p.get("username") and isinstance(snap,dict):lookup[normalize_rsn(p["username"])]=dict(p,latestSnapshot=snap)
            async def get_wom():
                out={}
                for e in entries:
                    name=normalize_rsn(e["rsn"])
                    if name in lookup:out[name]=lookup[name];continue
                    if not re.fullmatch(r"[a-z0-9 _-]{1,12}",name):continue
                    out[name]=await fetch(session,WOM+"/players/"+quote(name,safe=""))
                    await asyncio.sleep(3.5)
                return out
            async def get_rp():
                out={}
                for e in entries:
                    name=normalize_rsn(e["rsn"])
                    if not re.fullmatch(r"[a-z0-9 _-]{1,12}",name):continue
                    base=RP+"/accounts/"+quote(name,safe="")
                    ca=await fetch(session,base+"/combat-achievements/tasks")
                    await asyncio.sleep(2.7)
                    cl=await fetch(session,base+"/collection-log")
                    await asyncio.sleep(2.7)
                    out[name]=(cl,ca)
                return out
            wom,rp,blert=await asyncio.gather(get_wom(),get_rp(),get_blert(session,entries))
        stage="evidence evaluation"
        rows=[]
        for e in entries:
            name=normalize_rsn(e["rsn"]); cl,ca=rp.get(name,(None,None))
            rows.append(evaluate(e,wom.get(name),cl,ca,blert.get(name,(0,[],False))))
        if not any(r["wom"] or r["ca"] or r["clog"] for r in rows):raise RuntimeError("No verifiable player data")
        stage="graphic rendering"
        im=await asyncio.to_thread(render,rows)
        stage="final destination and send"
        ch=await destination(bot)
        msg=await ch.send(file=discord.File(im,filename=FILE),allowed_mentions=discord.AllowedMentions.none())
        stage="readback"
        confirmed=await ch.fetch_message(msg.id)
        if confirmed.author.id!=bot.user.id or not any(a.filename==FILE for a in confirmed.attachments):raise RuntimeError("Attachment readback failed")
        stage="remove original report"
        for original in originals:await original.delete()
        async with store.lock:
            await store.conn.execute("INSERT OR IGNORE INTO bingo_skill_review_delivery VALUES (?,?)",(KEY,msg.id));await store.conn.commit()
        log.info("Bingo skill crosscheck graphic delivered verified channel=%s message=%s participants=%d WOM=%d CA=%d collection=%d Blert=%d",ch.id,msg.id,len(rows),sum(r["wom"] for r in rows),sum(r["ca"] for r in rows),sum(r["clog"] for r in rows),sum(r["blert"] for r in rows))
    except asyncio.CancelledError:raise
    except Exception as exc:
        log.warning("Bingo skill crosscheck withheld or failed stage=%s (%s): %s",stage,type(exc).__name__,str(exc) if isinstance(exc,(RuntimeError,discord.InvalidData)) else "see diagnostic type")
