"""Optional canonical 365-day timestamp check; fixed IST local wall clock."""
import csv,io,calendar
from datetime import datetime,timedelta

def check(text,n,strict=False,multi=False):
    r=csv.DictReader(io.StringIO(text)); headers=r.fieldnames or []
    if 'timestamp' not in headers:
        if strict:raise ValueError('Strict chronology requires an ISO timestamp column in each active uploaded CSV.')
        return False
    prev=None; delta=timedelta(minutes=525600//n);i=0
    for row in r:
        try:
            d=datetime.fromisoformat(row['timestamp'].replace('Z','+00:00'))
            if d.utcoffset() is not None and d.utcoffset()!=timedelta(hours=5,minutes=30):raise ValueError('use IST, not another timezone')
            d=d.replace(tzinfo=None)
            if i%n==0:
                if calendar.isleap(d.year) or d!=datetime(d.year,1,1):raise ValueError('start at Jan 1 00:00 of a non-leap reference year')
                if i and not multi:raise ValueError('unexpected additional year')
            elif d-prev!=delta:raise ValueError('gap, duplicate or out-of-order block')
            prev=d;i+=1
        except (ValueError,TypeError,AttributeError,KeyError) as exc:raise ValueError(f'Invalid timestamp at row {i+2}: {exc}') from exc
    if i==0 or i%n:raise ValueError('Timestamped data must contain complete reference years.')
    return True
