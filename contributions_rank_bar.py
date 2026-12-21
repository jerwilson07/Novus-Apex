"""Compact Novus rank bar composed from original static application emojis."""
import asyncio
import io

COLORS={"track":"#55555F","gold":"#D2AA7A","green":"#24C77A"}
SHAPES=("left","middle","right")
STYLES=("track","gold","half","green")
NAMES={(style,shape):f"novus_rankbar_v1_{style}_{shape}" for style in STYLES for shape in SHAPES}
BOUND={}

def segment_png(style,shape):
    """Transparent square containing a slim, antialiased rounded bar segment."""
    from PIL import Image, ImageDraw
    if (style,shape) not in NAMES:
        raise ValueError("Unknown rank bar segment")
    side=384
    top,bottom=122,261
    radius=(bottom-top)//2
    mask=Image.new("L",(side,side),0)
    draw=ImageDraw.Draw(mask)
    if shape=="middle":
        draw.rectangle((0,top,side-1,bottom),fill=255)
    else:
        left=0 if shape=="left" else -radius
        right=side-1 if shape=="right" else side-1+radius
        draw.rounded_rectangle((left,top,right,bottom),radius=radius,fill=255)
    layer=Image.new("RGBA",(side,side),COLORS["track"] if style in ("track","half") else COLORS[style])
    if style=="half":
        ImageDraw.Draw(layer).rectangle((0,0,side//2-1,side-1),fill=COLORS["gold"])
    layer.putalpha(mask)
    output=io.BytesIO()
    layer.resize((96,96),Image.Resampling.LANCZOS).save(output,format="PNG")
    return output.getvalue()

def bind(emojis):
    resolved={}
    for key,name in NAMES.items():
        matches=[e for e in emojis if e.name==name and not e.animated and getattr(e,"available",True)]
        if len(matches)==1:
            e=matches[0]
            resolved[key]=f"<:{e.name}:{e.id}>"
    BOUND.clear()
    BOUND.update(resolved)
    return tuple(name for key,name in NAMES.items() if key not in BOUND)

async def provision_rank_bar(bot):
    emojis=list(await bot.fetch_application_emojis())
    bind(emojis)
    results={}
    for key,name in NAMES.items():
        if any(e.name==name for e in emojis):
            results[name]="existing" if key in BOUND else "name conflict"
            continue
        try:
            emoji=await bot.create_application_emoji(name=name,image=segment_png(*key))
            emojis.append(emoji)
            results[name]="created"
        except Exception as exc:
            results[name]=type(exc).__name__
        await asyncio.sleep(0.25)
    return results,bind(await bot.fetch_application_emojis())

def progress_bar(current,required,*,evidence_complete=True):
    """Five segments with half fills, exact percentage and safe short fallback."""
    percent=100 if required==0 else max(0,min(100,current*100//required))
    units=percent//10
    finished=percent==100 and evidence_complete
    keys=[]
    for index in range(5):
        shape="left" if index==0 else "right" if index==4 else "middle"
        remaining=units-2*index
        style="green" if finished else "gold" if remaining>=2 else "half" if remaining==1 else "track"
        keys.append((style,shape))
    if all(key in BOUND for key in keys):
        bar="".join(BOUND[key] for key in keys)
    else:
        filled=units//2
        bar=("🟩" if finished else "🟨")*filled+"⬛"*(5-filled)
    return f"{bar}  {percent}%"+("" if evidence_complete else " (partial)")
