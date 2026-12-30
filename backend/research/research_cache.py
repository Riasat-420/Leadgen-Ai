"""Bounded free-provider result cache; failures are not cached as successes.
Cache contents live only in memory, not in a shared disk or external service.
"""
import asyncio
import copy
import threading
import time
from collections import OrderedDict
from urllib.parse import urlsplit

class ResearchCache:
    def __init__(self,max_items=96,ttl=900):
        self.max_items=max_items;self.ttl=ttl
        self._cache=OrderedDict();self._lock=threading.Lock();self._domains={}
        self.hits=self.misses=self.failures=0
    async def get(self,kind,key,operation,*,successful=lambda v:bool(v),ttl=None):
        actual=(kind,key); now=time.monotonic()
        with self._lock:
            item=self._cache.get(actual)
            if item and item[0]>now:
                self.hits+=1;self._cache.move_to_end(actual);return copy.deepcopy(item[1])
            self.misses+=1
            if item:self._cache.pop(actual,None)
        try: result=await operation()
        except Exception:
            with self._lock:self.failures+=1
            raise
        if successful(result):
            with self._lock:
                self._cache[actual]=(time.monotonic()+(ttl or self.ttl),copy.deepcopy(result))
                self._cache.move_to_end(actual)
                while len(self._cache)>self.max_items:self._cache.popitem(last=False)
        return result
    async def rate_limit(self,url,interval=.7):
        """Reserve one start time per host, including across event loops."""
        host=(urlsplit(url).hostname or '').lower().removeprefix('www.');now=time.monotonic()
        with self._lock:
            target=max(now,self._domains.get(host,now));self._domains[host]=target+interval
            if len(self._domains)>2048:
                self._domains={k:v for k,v in self._domains.items() if v>now}
        if target>now: await asyncio.sleep(target-now)
    def stats(self):
        with self._lock:return {'entries':len(self._cache),'hits':self.hits,'misses':self.misses,'failures':self.failures,'max_entries':self.max_items,'ttl_seconds':self.ttl}

CACHE=ResearchCache()

async def cached_search(searcher,query,limit):
    return await CACHE.get('search', (query,limit), lambda: searcher(query,limit),successful=lambda x: bool(isinstance(x,dict) and x.get('results')),ttl=300)

async def cached_crawl(crawler,url):
    await CACHE.rate_limit(url)
    return await CACHE.get('website',url,lambda:crawler(url),successful=lambda x:bool(isinstance(x,dict) and x.get('pages')))
