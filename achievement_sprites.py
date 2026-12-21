"""OSRS Wiki inventory sprites for the Novus achievement catalogue.

Use the original PNGs (Jagex item artwork, sourced from OSRS Wiki), not
generated lookalikes. Application emojis don't consume server emoji slots.
Only these explicitly named assets may be created; never replace/delete.
"""
import asyncio
import io
from urllib.parse import quote

import aiohttp
from novus_emojis import EMOJIS

# Canonical award keys, namespaced application emoji, OSRS Wiki image filename.
WIKI_SPRITES={
    "fang ornament kit":("novus_ach_fang","Cursed_phalanx.png"),
    "blorva":("novus_ach_blorva","Ancient_blood_ornament_kit.png"),
    "radiant oathplate":("novus_ach_radiant","Purifying_sigil.png"),
    "masori crafting kit":("novus_ach_masori","Masori_crafting_kit.png"),
    "menaphite ornament kit":("novus_ach_menaphite","Menaphite_ornament_kit.png"),
    "ancient remnant":("novus_ach_ancient_remnant","Ancient_remnant.png"),
    "remnant of akkha":("novus_ach_akkha","Remnant_of_Akkha.png"),
    "remnant of ba-ba":("novus_ach_baba","Remnant_of_Ba-Ba.png"),
    "remnant of kephri":("novus_ach_kephri","Remnant_of_Kephri.png"),
    "remnant of zebak":("novus_ach_zebak","Remnant_of_Zebak.png"),
    "jalrek-jad":("novus_ach_jalrek","JalRek-Jad.png"),
    "ancient fabric":("novus_ach_fabric","Ancient_fabric.png"),
}
EXISTING={"master ca":"master","grandmaster ca":"grandmaster",
          "infernal cape":"infernal","dizana's quiver":"quiver"}
SPRITES={}
MAX_BYTES=128*1024

def achievement_icon(key):
    return EMOJIS.get(EXISTING[key],"") if key in EXISTING else SPRITES.get(key,"")

def with_achievement_icon(key,label):
    icon=achievement_icon(key)
    return f"{icon} {label}" if icon else label

def bind_application_sprites(emojis):
    SPRITES.clear()
    for key,(name,_) in WIKI_SPRITES.items():
        matches=[e for e in emojis if e.name==name and getattr(e,"available",True) and not e.animated]
        if len(matches)==1:
            e=matches[0]
            SPRITES[key]=f"<:{e.name}:{e.id}>"
    return tuple(key for key in WIKI_SPRITES if key not in SPRITES)

def validate_sprite(data):
    from PIL import Image
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_BYTES:
        raise ValueError("Unsupported sprite size")
    with Image.open(io.BytesIO(data)) as img:
        if (img.format!="PNG" or not 1<=img.width<=512 or not 1<=img.height<=512
                or getattr(img,"is_animated",False)):
            raise ValueError("Expected static Wiki PNG")
        img.verify()
    return data

async def download_sprite(session,filename):
    # Exact Wiki image names only. The historic capitalization for JalRek-Jad
    # is a fallback for the same item, never the base Jad pet.
    names=[filename]
    if filename=="JalRek-Jad.png":
        names.append("Jalrek-jad.png")
    for name in names:
        url="https://oldschool.runescape.wiki/images/"+quote(name,safe="")
        async with session.get(url,allow_redirects=False) as response:
            if response.status!=200 or response.content_type!="image/png":
                continue
            data=bytearray()
            async for chunk in response.content.iter_chunked(8192):
                data.extend(chunk)
                if len(data)>MAX_BYTES:
                    raise ValueError("Wiki sprite too large")
            return validate_sprite(bytes(data))
    raise ValueError("Wiki image unavailable")

async def provision_achievement_sprites(bot,*,loader=download_sprite):
    emojis=list(await bot.fetch_application_emojis())
    bind_application_sprites(emojis)
    results={}
    timeout=aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout,headers={"User-Agent":"Novus-Apex/1.0 (OSRS clan Discord achievement icons)"}) as session:
        for key,(name,filename) in WIKI_SPRITES.items():
            matches=[e for e in emojis if e.name==name]
            if matches:
                results[key]="existing" if key in SPRITES else "name conflict"
                continue
            try:
                data=await loader(session,filename)
                emoji=await bot.create_application_emoji(name=name,image=validate_sprite(data))
                emojis.append(emoji)
                results[key]="created"
            except Exception as exc:
                results[key]=type(exc).__name__
            await asyncio.sleep(0.25)
    live=await bot.fetch_application_emojis()
    missing=bind_application_sprites(live)
    return results,missing
