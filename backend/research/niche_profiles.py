"""Extensible, file-backed qualification policies for NSOL campaign niches.

Operator edits are re-read on mtime changes. Unknown niches inherit the strict
contact policy but retain their own category name for independent niche checks.
Directory entries are *source suggestions*, not permissions: enable a source
only after checking its terms, robots rules and public access scope.
"""
from __future__ import annotations
import json
import re
from functools import lru_cache
from pathlib import Path

CONFIG_PATH = Path(__file__).with_name('niche_profiles.json')
STRICT = {'country':'UK','phone_policy':'dual','email_policy':'dual',
          'require_named_role':True,'require_source_evidence':True,
          'require_social':False,'roles':['owner','founder','director','managing director','ceo','head','manager','partner'],'sources':[]}


def key(value):
    return ' '.join(re.sub(r'[^a-z0-9]+',' ',str(value or '').lower()).split())


def _validate(data):
    if not isinstance(data,dict) or not isinstance(data.get('profiles'),list):
        raise ValueError('profiles must be an array')
    ids=set()
    for row in data['profiles']:
        if not isinstance(row,dict) or not key(row.get('name')):
            raise ValueError('each profile requires a name')
        if key(row['name']) in ids:raise ValueError('duplicate profile name')
        ids.add(key(row['name']))
        if row.get('phone_policy','dual') not in {'dual','one_attributed'}:raise ValueError('invalid phone_policy')
        if row.get('email_policy','dual') != 'dual':raise ValueError('email_policy must stay dual')
        if row.get('require_named_role',True) is not True or row.get('require_source_evidence',True) is not True:
            raise ValueError('named role and evidence are mandatory')
        if not all(isinstance(x,str) for x in row.get('aliases',[])):raise ValueError('aliases must be strings')
    return data


@lru_cache(maxsize=3)
def _read(path,mtime):
    return _validate(json.loads(Path(path).read_text(encoding='utf8')))


def registry(path=None):
    p=Path(path or CONFIG_PATH)
    return _read(str(p),p.stat().st_mtime_ns)


def get_profile(category, *, path=None):
    data=registry(path)
    cat=key(category)
    # Exact match precedes phrase matching: Property Management can be a subniche.
    matches=[]
    for row in data['profiles']:
        aliases={key(row['name']),key(row.get('tracker_tab')),*[key(a) for a in row.get('aliases',[])]}-{''}
        if cat in aliases:matches.append((10000+len(cat),row))
        elif cat:
            matches.extend((len(a),row) for a in aliases if len(a)>3 and re.search(r'\b'+re.escape(a)+r'\b',cat))
    row=max(matches,key=lambda x:x[0])[1] if matches else {'name':str(category or 'Unclassified'),'aliases':[],'tracker_tab':str(category or '')}
    return {**STRICT,**data.get('defaults',{}),**row}


def all_profiles(path=None):
    data=registry(path)
    return [get_profile(row['name'],path=path) for row in data['profiles']]


def tracker_profiles(tabs,path=None):
    """Resolve a list of current tracker tabs without modifying the tracker.

    Admin/dashboard tabs are excluded; newly added niches default strict.
    """
    disabled={key(x) for x in registry(path).get('tracker',{}).get('exclude_tabs',[])}
    return [get_profile(t,path=path) for t in tabs if key(t) not in disabled]
