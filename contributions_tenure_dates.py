"""Calendar tenure display matching Sync's Eastern date-based promotion rules."""
from calendar import monthrange
from datetime import date,datetime
from zoneinfo import ZoneInfo

def local_date(now):
    return now.astimezone(ZoneInfo("America/New_York")).date()

def anniversary(start,months):
    if type(start) is not date or type(months) is not int or months<0:
        raise ValueError("Invalid calendar tenure")
    year,month=divmod(start.year*12+start.month-1+months,12)
    month+=1
    return date(year,month,min(start.day,monthrange(year,month)[1]))

def calendar_months(start,today):
    if type(start) is not date or type(today) is not date or start>today:
        raise ValueError("Invalid calendar tenure interval")
    count=(today.year-start.year)*12+today.month-start.month
    return count-int(anniversary(start,count)>today)

def tenure_parts(start,today):
    months=calendar_months(start,today)
    return months,(today-anniversary(start,months)).days
