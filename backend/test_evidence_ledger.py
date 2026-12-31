import unittest,datetime as dt
from types import SimpleNamespace
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from database import Base,Lead
from research.evidence_ledger import store,saved,reuse,requalify,ContactEvidence,identity_key,metrics
from research.specialist_adapters import professional_card
class EvidenceLedgerTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine);self.db=sessionmaker(bind=self.engine)()
        self.lead=Lead(business_name='Example Private Practice',category='Healthcare',country='United Kingdom',decision_maker_name='Example Person',decision_maker_title='Owner',decision_maker_email='example.person@example.org',decision_maker_phone='07123456789',website='https://example.org/',source='google_sheet_import')
        self.db.add(self.lead);self.db.commit()
    def tearDown(self):self.db.close();self.engine.dispose()
    def test_reuse_persistent_source_exactly_and_preserve_timestamp(self):
        date=dt.datetime.now(dt.timezone.utc).isoformat();fit={'identity':True,'niche':True,'geography':True}
        for field,val in [('decision_maker_name',self.lead.decision_maker_name),('decision_maker_title',self.lead.decision_maker_title),('decision_maker_email',self.lead.decision_maker_email),('decision_maker_phone',self.lead.decision_maker_phone)]:
            self.assertTrue(store(self.db,self.lead,field,val,'https://example.org/owner',date,'prior_workbook_source_evidence','prior_research:sample.xlsx',fit))
        self.db.commit();checks={}
        self.assertEqual(len(reuse(self.db,self.lead,checks)),4)
        self.assertEqual(checks['contact_evidence']['decision_maker_phone']['checked_at'],date)
        self.assertEqual(requalify(self.lead,checks),'contact_qualified')
        self.assertFalse(checks['new_export_eligible'])
        self.assertEqual(checks['website']['live_pages'],0)
        self.assertEqual(metrics(self.db)['unique_fields'],4)
    def test_identity_change_prevents_proof_reuse(self):
        store(self.db,self.lead,'decision_maker_phone',self.lead.decision_maker_phone,'https://example.org/owner',dt.datetime.now(dt.timezone.utc).isoformat(),'live','test')
        self.db.commit();self.lead.decision_maker_name='Other Person'
        self.assertEqual(saved(self.db,self.lead),[])
    def test_shared_phone_not_stored(self):
        self.lead.phone=self.lead.decision_maker_phone
        self.assertFalse(store(self.db,self.lead,'decision_maker_phone',self.lead.decision_maker_phone,'https://example.org/owner',dt.datetime.now(dt.timezone.utc).isoformat(),'live','test'))
    def test_specialist_ignores_other_provider_cards(self):
        html='<main><div><h2>Other Person</h2><a href="mailto:other@example.org">Email</a><a href="tel:07912345678">Mobile</a></div><div><h2>Example Person</h2><a href="mailto:example.person@example.org">Email</a><a href="tel:07123456789">Mobile</a></div></main>'
        p=professional_card({'url':'https://re-vision.org.uk/directory','html':html},self.lead)
        self.assertEqual(p['phone'],'07123456789')
        self.assertEqual(p['email'],'example.person@example.org')
        self.assertIsNone(professional_card({'url':'https://re-vision.org.uk/directory','html':'<main><h2>Other Person</h2><a href="mailto:example.person@example.org">Email</a></main>'},self.lead))
if __name__=='__main__':unittest.main()
