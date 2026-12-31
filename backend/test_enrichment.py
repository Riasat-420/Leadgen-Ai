import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import uuid
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from enrich_registry import active_api_people,officer_data,observed
from enrich_batch import report,website,safe
from enrich_control import crosscheck
from enrich_location import digest
from enrich_sites import domains,alternatives,identity,visit
from enrich_snapshot import extract
from routers import enrichment


ROW={'Company Name':'North Water Limited','Registration Number':'00123456','Niche':'Plumbing'}
STRONG='registration_and_name'
PAGE='<h1>North Water Limited</h1><a href="/company/00123456">Company</a>'


class Matching(unittest.TestCase):
    def test_variants(self):
        self.assertIn('northwater.co.uk',domains(ROW))
        self.assertNotIn('northwaterltd.co.uk',domains(ROW))
        self.assertIn('north-water.co.uk',alternatives(ROW))
        self.assertNotIn('expuk.com',domains({**ROW,'Company Name':'EXP UK Limited'}))

    def test_identity(self):
        postcode=digest('00123456','B1 1AB')
        for text,reason in [
            ('North Water Ltd, company number 00123456',STRONG),
            ('North Water Ltd registered in England no 123456',STRONG),
            ('North Water Limited, B1 1AB','legal_name_and_postcode'),
            ('North Water, B1 1AB','name_only'),
            ('North Water Ltd, B1 1AB, company number 99887766','conflicting_registration'),
            ('North Water, company number 00123456. Company number 88888888','conflicting_registration'),
            ('Different Ltd, company no 00123456','number_only'),
            ('Different Plc B1 1AB','no_identity_proof')]:
            with self.subTest(text=text):
                self.assertEqual(identity(ROW,[dict(text=text)],postcode),reason)

    def test_ambiguous_domain(self):
        candidate=dict(status=STRONG,domain='northwater.com',sources=['https://northwater.com/'])
        self.assertEqual(website({'results':[candidate,candidate]})[1],'')
        self.assertEqual(website({'results':[dict(candidate,sources=['https://unrelated.net'])]})[1],'')
        self.assertEqual(website({'results':[dict(candidate,status='name_only')]})[1],'')
        self.assertTrue(safe(' =sum(1)').startswith("'"))

    def test_officer_parser(self):
        html=PAGE+''.join('<div class="appointment-1"><a href="/appointments">'+n+'</a> Role '+s+' Director</div>'
                       for n,s in [('TEST, Alex','Active'),('OLD, Jane','Resigned'),('Other Limited','Active')])
        self.assertEqual(officer_data(ROW,html)[1],[dict(name='Alex Test',title='Director')])
        self.assertFalse(officer_data(ROW,html.replace('00123456','00887766'))[1])
        self.assertFalse(officer_data(ROW,html.replace('North Water','South Water'))[1])

    def test_api_officers(self):
        data=[dict(name='TEST, Alex',officer_role='director'),dict(name='OLD, Jane',officer_role='director',resigned_on='2020-03-01'),
              dict(name='Other Ltd',officer_role='corporate-director'),dict(name='Sam Test',officer_role='secretary')]
        self.assertEqual(active_api_people(data),[dict(name='Alex Test',title='Director')])

    def test_psc(self):
        def rec(name,number='00123456',**kwargs):
            data=dict(name=name,notified_on='2020-01-01',kind='individual-person-with-significant-control')
            data.update(kwargs)
            return json.dumps(dict(company_number=number,data=data)).encode()+b'\n'
        raw=rec('Mr Alex Test')+rec('Old Test',ceased_on='2021-01-01')+rec('Other Test','12345678')+rec('Water Holdings',kind='corporate-entity-person-with-significant-control')
        self.assertEqual(extract(io.BytesIO(raw),{b'00123456'})['00123456']['people'],['Alex Test'])
        html=PAGE+'<span id="psc-name-1">Mr Alex Test</span><span id="psc-status-tag-1">Active</span>'
        self.assertEqual(crosscheck(ROW,[dict(name='Alex Test')],html)[1],['Alex Test'])
        self.assertFalse(crosscheck(ROW,[dict(name='Alex Test')],html.replace('Active','Ceased'))[1])

    def test_report(self):
        folder=Path(__file__).resolve().parent/("enrichment-test-"+uuid.uuid4().hex)
        folder.mkdir()
        self.addCleanup(shutil.rmtree,folder,ignore_errors=True)
        out=folder
        out=Path(folder)
        n=ROW['Registration Number']
        stamp=observed()
        item=dict(id=n,at=stamp,name=ROW['Company Name'])
        (out/'officers.jsonl').write_text(json.dumps(dict(item,status='active_officers',people=[dict(name='Alex Test',title='Director')])))
        (out/'sites.jsonl').write_text(json.dumps(dict(item,results=[dict(domain='northwater.test',status=STRONG,sources=['https://northwater.test/'])])))
        snap=dict(at=stamp,date=stamp[:10],revision=hashlib.sha256(n.encode()).hexdigest(),records={n:dict(people=['Alex Test'])})
        (out/'control_snapshot.json').write_text(json.dumps(snap))
        summary=report([ROW],out)
        self.assertEqual(summary['total']['both_roles_and_site'],1)
        with ZipFile(out/'By_niche.zip') as z:self.assertEqual(z.namelist(),['Plumbing.csv'])
        with (out/'Companies.csv').open(encoding='utf-8-sig') as f:
            result=next(csv.DictReader(f))
            self.assertEqual(result['Registration Number'],n)
            self.assertEqual(result['Company Website'],'https://northwater.test')
        app=FastAPI()
        app.include_router(enrichment.router)
        with patch.object(enrichment,'OUT',out),TestClient(app,base_url='http://localhost',client=('127.0.0.1',8005)) as client:
            self.assertEqual(client.get('/api/uk-research/status').status_code,200)
            self.assertEqual(client.get('/api/uk-research/download/review').status_code,200)
            self.assertEqual(client.get('/api/uk-research/download/officers.jsonl').status_code,404)
            self.assertEqual(client.get('/api/uk-research/status',headers={'Origin':'https://other.example'}).status_code,403)
            self.assertEqual(client.post('/api/uk-research/refresh').status_code,403)


class Access(unittest.IsolatedAsyncioTestCase):
    async def test_robots_and_redirects(self):
        async def fake(*a):return None
        for result,calls,status in [
            ([('200','User-agent: *\nDisallow: /')],1,'robots_denied'),
            ([('404',''),('redirect','https://other.example/')],2,'off_site_redirect'),
            ([('404',''),('200','No scraping permitted')],2,'terms_hold')]:
            with patch('enrich_sites.get',side_effect=result) as get,patch('enrich_sites.asyncio.sleep',fake):
                r=await visit(None,'northwater.test',ROW,'')
                self.assertEqual(r['status'],status)
                self.assertEqual(get.call_count,calls)
