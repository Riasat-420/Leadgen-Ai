"""Master tracker membership; new research stays outside production until synced from the tracker."""
from sqlalchemy import or_
from database import Lead, Setting
MASTER_SOURCE = 'google_sheet_import'
def enabled(db):
    s=db.query(Setting).filter_by(key='tracker_master_mode').first()
    return bool(s and s.value.lower()=='true')
def restrict(q,scope):
    if scope=='master':return q.filter(Lead.source==MASTER_SOURCE)
    if scope=='staging':return q.filter(or_(Lead.source.is_(None),Lead.source!=MASTER_SOURCE))
    return q
