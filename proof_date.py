"""Local, conservative date suggestions from archived PB screenshots."""
import re
import subprocess
from datetime import datetime
from pathlib import Path

DATE_PATTERN=re.compile(r"(?<!\d)(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4})(?!\d)",re.I)
FORMATS=("%Y-%m-%d","%m-%d-%Y","%d-%m-%Y","%b %d %Y","%B %d %Y")

def unique_eligible_date(text,earliest,today):
    found=set()
    for match in DATE_PATTERN.finditer(text or ""):
        value=match.group().replace("/","-").replace(",","")
        value=" ".join(value.split())
        for fmt in FORMATS:
            try:
                found.add(datetime.strptime(value,fmt).date())
            except ValueError:
                continue
    if len(found)!=1:
        return None
    date=next(iter(found))
    return date.isoformat() if earliest<=date<=today else None

def suggest_image_date(path,earliest,today):
    path=Path(path)
    if path.suffix.lower() not in (".png",".jpg",".jpeg",".webp",".gif") or not path.is_file():
        return None
    try:
        result=subprocess.run(["tesseract",str(path),"stdout","--psm","11"],capture_output=True,text=True,timeout=12,check=False)
    except (OSError,subprocess.TimeoutExpired):
        return None
    return unique_eligible_date(result.stdout,earliest,today) if result.returncode==0 else None
