from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from api import create_app
from dcinside import Gallery, FetchError, Unavailable, parse_list, parse_post
from extract import extract_occurrences, html_text
import store
import worker

SAMPLE=(Path(__file__).parent/'fixtures/user-provided.txt').read_text()

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.database=str(Path(self.temporary.name)/'archive.sqlite3')
        store.initialize(self.database)
    def ingest(self,body=SAMPLE,**changes):
        params=dict(source='manual',external_id='sample',title='사용자 제공',body=body)
        params.update(changes)
        return store.ingest(self.database,**params)
    def test_user_sample_preserves_repeated_context(self):
        self.ingest()
        with store.connect(self.database) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM urls').fetchone()[0],11)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM mentions').fetchone()[0],17)
        rows=store.search_mentions(self.database,{'q':'ch21-','field':'url','history':'1'})['items']
        self.assertEqual({r['day_label'] for r in rows},{'목요일','금요일'})
        self.assertEqual({r['event_label'] for r in rows},{'베티스 vs 코모','베르셰바 vs 유벤투스'})
    def test_unchanged_edit_and_reappearance_versions(self):
        self.assertTrue(self.ingest('https://example.org/a')[1])
        self.assertFalse(self.ingest('https://example.org/a',content_html='<div data-random="new">same</div>')[1])
        self.assertTrue(self.ingest('본문에서 주소 제거')[1])
        self.assertEqual(store.search_mentions(self.database,{})['total'],0)
        self.assertEqual(store.search_mentions(self.database,{'history':'1'})['total'],1)
        self.assertTrue(self.ingest('https://example.org/a')[1])
        with store.connect(self.database) as db: self.assertEqual(db.execute('SELECT COUNT(*) FROM versions').fetchone()[0],3)
    def test_parser_failure_keeps_original_for_reanalysis(self):
        with patch('store.extract_occurrences',side_effect=ValueError('fixture parser error')):
            self.ingest()
        with store.connect(self.database) as db:
            version=db.execute('SELECT body,parse_error FROM versions').fetchone()
            self.assertEqual(version['body'],SAMPLE)
            self.assertEqual(version['parse_error'],'ValueError')

    def test_other_schemes_and_malformed_urls_are_kept(self):
        values=extract_occurrences('www.example.test/live\nsop://example.test/live\nhttps://[broken]/live')
        self.assertEqual(len(values),3)
        self.assertEqual(values[-1]['url_type'],'other')

    def test_unavailable_does_not_erase_links(self):
        identity,_=self.ingest()
        store.mark_unavailable(self.database,identity)
        store.mark_unavailable(self.database,identity)
        with store.connect(self.database) as db: self.assertEqual(db.execute('SELECT state FROM documents').fetchone()[0],'unavailable')
        self.assertEqual(store.search_mentions(self.database,{'history':'1'})['total'],17)
    def test_html_links_media_and_unknown_providers(self):
        text=html_text('<p>방송 안내 <a href="https://other.test/watch?token=a&amp;x=1">보기</a></p><img src="https://image.test/a.png"><script>https://tracker.test/</script>')
        values=extract_occurrences(text)
        self.assertEqual(len(values),2)
        self.assertEqual(values[0]['url'],'https://other.test/watch?token=a&x=1')
        self.assertEqual(values[1]['kind'],'attachment')
        self.assertNotIn('tracker.test',text)
    def test_dcinside_assets_and_internal_links_are_excluded(self):
        excluded = [
            'https://dccdn11.dcinside.co.kr/viewimage.php?no=abc',
            'https://issuefeed.dcinside.com/content/2382306',
            'https://dcimg5.dcinside.com/dccon.php?no=abc',
            'https://gall.dcinside.com/mgallery/board/view/?id=link&no=1',
            'https://DCINSIDE.COM./',
            r'hxxps://issuefeed.dcinside[.]com/content/2382306',
        ]
        external = ['https://other.test/live.m3u8', 'https://image.test/a.png',
                    'https://dcinside.com.other.test/live', 'https://notdcinside.com/live',
                    'https://dcinside.com@other.test/live', 'acestream://ABCDEF']
        markup = '<img src="'+excluded[0]+'"><a href="'+excluded[1]+'">내부 추천</a>'
        values = extract_occurrences(html_text(markup)+'\n'+'\n'.join(excluded+external))
        self.assertEqual([item['url'] for item in values], external)
    def test_existing_internal_urls_are_pruned_without_losing_originals(self):
        body = ('https://issuefeed.dcinside.com/content/2382306\n'
                'https://dccdn11.dcinside.co.kr/viewimage.php?no=abc\n'
                'https://other.test/live.m3u8')
        source_url = 'https://gall.dcinside.com/mgallery/board/view/?id=link&no=1'
        with patch('extract.is_excluded_host', return_value=False):
            self.ingest(body, url=source_url)
        manifest = {'schema_version':1, 'generation':'g1', 'channels':[
            {'url':url, 'checked_at':store.utcnow(), 'status':'playable'} for url in body.splitlines()]}
        store.import_observations(self.database, manifest)
        with store.connect(self.database) as db:
            db.execute("DELETE FROM settings WHERE key='url_filter_version'")
            self.assertEqual(db.execute('SELECT COUNT(*) FROM urls').fetchone()[0],3)
        store.initialize(self.database)
        store.initialize(self.database)
        with store.connect(self.database) as db:
            self.assertEqual(db.execute('SELECT url FROM urls').fetchone()[0], 'https://other.test/live.m3u8')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM urls').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observations').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT body FROM versions').fetchone()[0],body)
            self.assertEqual(db.execute('SELECT url FROM documents').fetchone()[0],source_url)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(store.search_mentions(self.database,{'history':'1'})['total'],1)
        self.assertEqual(len(list(store.export_rows(self.database,{'history':'1'}))),1)
        self.assertFalse(self.ingest(body, url=source_url)[1])
        self.ingest(body+'\n내용 수정', url=source_url)
        with store.connect(self.database) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM urls').fetchone()[0],1)
    def test_schemes_escaping_and_query_values_are_preserved(self):
        raw=r'https\://ch21-nlivecdn.spotvnow\.co.kr/ch21/decr/medialist_12345_hls.m3u8?Token=abc&quality=high'
        values=extract_occurrences(raw+'\nacestream://ABCDEF\nmagnet:?xt=urn:btih:123\nrtsp://example.test/live')
        self.assertEqual(len(values),4)
        self.assertEqual(values[0]['parameters']['playlist_id'],'12345')
        self.assertIn('Token=abc&quality=high',values[0]['url'])
        self.assertEqual(values[0]['raw_value'],raw)
    def test_new_day_resets_time_context(self):
        values=extract_occurrences('목요일\n05:00 A vs B\nhttps://a.test/\n금요일\nhttps://b.test/')
        self.assertEqual(values[1]['time_label'],'')
        self.assertEqual(values[1]['event_label'],'')
    def test_observations_are_versioned_and_deduplicated(self):
        self.ingest('https://example.test/live.m3u8')
        manifest={'schema_version':1,'generation':'g1','channels':[{'url':'https://example.test/live.m3u8','checked_at':store.utcnow(),'status':'playable','content_status':'standby'}]}
        store.import_observations(self.database,manifest); store.import_observations(self.database,manifest)
        with store.connect(self.database) as db: self.assertEqual(db.execute('SELECT COUNT(*) FROM observations').fetchone()[0],1)
        self.assertEqual(store.search_mentions(self.database,{})['items'][0]['verification']['status'],'playable')
    def test_dates_use_korean_collection_date(self):
        self.ingest()
        with store.connect(self.database) as db: db.execute("UPDATE versions SET observed_at='2026-12-09T16:00:00+00:00'")
        self.assertEqual(store.search_mentions(self.database,{'since':'2026-12-10','until':'2026-12-10'})['total'],17)
        self.assertEqual(len(list(store.export_rows(self.database,{'since':'2026-12-10','history':'1'}))),17)

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(); self.addCleanup(self.temporary.cleanup)
        self.database=str(Path(self.temporary.name)/'archive.sqlite3')
        self.app=create_app(self.database,password='test-only-password',secure_cookie=True)
        self.client=self.app.test_client()
        self.base='https://archive.test'
        self.csrf=None
    def login(self):
        result=self.client.post('/archive/api/login',json={'password':'test-only-password'},base_url=self.base)
        self.assertEqual(result.status_code,200)
        self.csrf=result.json['csrf']
        return result
    def get(self,path): return self.client.get('/archive/api/'+path,base_url=self.base)
    def post(self,path,data): return self.client.post('/archive/api/'+path,json=data,base_url=self.base,headers={'X-Archive-CSRF':self.csrf or ''})
    def test_every_data_endpoint_requires_authentication(self):
        for endpoint in ('stats','documents','documents/1','mentions','patterns','export/csv','export/json','session'):
            self.assertEqual(self.get(endpoint).status_code,401)
    def test_login_secure_cookie_and_logout(self):
        result=self.login()
        cookie=result.headers['Set-Cookie']
        for value in ('Secure','HttpOnly','SameSite=Strict','Path=/archive'): self.assertIn(value,cookie)
        self.assertEqual(self.get('stats').status_code,200)
        self.assertEqual(self.post('logout',{}).status_code,200)
        self.assertEqual(self.get('stats').status_code,401)
    def test_csrf_and_cross_site_write_are_rejected(self):
        self.login()
        self.assertEqual(self.client.post('/archive/api/import',json={'body':SAMPLE},base_url=self.base).status_code,403)
        result=self.client.post('/archive/api/import',json={'body':SAMPLE},base_url=self.base,headers={'X-Archive-CSRF':self.csrf,'Origin':'https://evil.test'})
        self.assertEqual(result.status_code,403)
    def test_manual_import_search_history_and_export(self):
        self.login()
        result=self.post('import',{'body':SAMPLE,'title':'사용자 제공 예문'})
        self.assertEqual(result.status_code,200)
        self.assertFalse(self.post('import',{'body':SAMPLE,'title':'사용자 제공 예문'}).json['changed'])
        result=self.get('mentions?q=ch21-&field=url&history=1').json
        self.assertEqual(result['total'],2)
        self.assertEqual(self.get('documents?q=베티스').json['total'],1)
        self.assertEqual(len(self.get('documents?q=베티스').json['items']),1)
        self.assertEqual(len(self.get('export/json?history=1').json),17)
        self.assertIn('목요일',self.get('export/csv?history=1').data.decode('utf-8-sig'))
        self.assertEqual(self.get('patterns').json['items'][0]['url_count'],11)
        detail=self.get('documents/1').json
        self.assertEqual(detail['document']['source'],'manual')
        self.assertEqual(detail['versions'][0]['body'],SAMPLE)
    def test_csv_formula_protection_and_json_original(self):
        self.login(); self.post('import',{'body':'https://a.test/','title':'=HYPERLINK("bad")'})
        self.assertIn("'=HYPERLINK",self.get('export/csv?history=1').data.decode('utf-8-sig'))
        self.assertEqual(self.get('export/json?history=1').json[0]['title'],'=HYPERLINK("bad")')
    def test_rate_limit_and_no_password_in_api(self):
        for _ in range(10): self.assertEqual(self.client.post('/archive/api/login',json={'password':'bad'},base_url=self.base).status_code,401)
        self.assertEqual(self.client.post('/archive/api/login',json={'password':'bad'},base_url=self.base).status_code,429)
    def test_source_settings_validation(self):
        self.login()
        self.assertEqual(self.post('source',{'enabled':False,'interval_seconds':60}).status_code,200)
        self.assertEqual(self.get('stats').json['sources'][0]['enabled'],0)
        self.assertEqual(self.post('source',{'enabled':True,'interval_seconds':1}).status_code,400)
        self.assertEqual(self.post('import',{'body':'','title':'empty'}).status_code,400)
    def test_bootstrap_password_is_private_and_stable(self):
        path=str(Path(self.temporary.name)/'second'/'db.sqlite3')
        create_app(path)
        saved=Path(path).parent/'admin-password'
        first=saved.read_text()
        create_app(path)
        self.assertEqual(saved.read_text(),first)
        self.assertEqual(saved.stat().st_mode&0o777,0o600)

class FakeGallery:
    def listing(self,page=1): return [{'id':'1','title':'안내','author':'작성자','published_raw':'목요일'}]
    def post(self,number): return dict(title='안내',body=SAMPLE,content_html='',author='작성자',published_raw='목요일',comment_token='test-token'),'https://gall.dcinside.com/mgallery/board/view/?id=link&no=1'
    def comments(self,*args): return [dict(id='10',body='https://other.test/path',content_html='',author='댓글',published_raw='오늘',deleted=False)],True

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(); self.addCleanup(self.temporary.cleanup)
        self.database=str(Path(self.temporary.name)/'archive.sqlite3'); store.initialize(self.database)
    def test_post_and_comment_provenance(self):
        worker.scan(self.database,FakeGallery(),request_gap=0)
        with store.connect(self.database) as db:
            records=db.execute('SELECT kind,parent_id FROM documents ORDER BY id').fetchall()
            self.assertEqual(len(records),2); self.assertEqual(records[1]['kind'],'comment'); self.assertEqual(records[1]['parent_id'],1)
        self.assertEqual(store.search_mentions(self.database,{'history':'1'})['total'],18)
    def test_failure_backoff_does_not_mark_documents_deleted(self):
        worker.scan(self.database,FakeGallery(),request_gap=0)
        class Broken(FakeGallery):
            def listing(self,page=1): raise FetchError('rate_limited')
        worker.scan(self.database,Broken(),request_gap=0)
        with store.connect(self.database) as db:
            source=db.execute('SELECT * FROM sources').fetchone()
            self.assertEqual(source['failure_count'],1)
            self.assertEqual(db.execute('SELECT state FROM documents WHERE id=1').fetchone()[0],'available')
    def test_partial_comments_are_explicit(self):
        class Partial(FakeGallery):
            def comments(self,*args): return [],False
        worker.scan(self.database,Partial(),request_gap=0)
        with store.connect(self.database) as db: self.assertEqual(db.execute('SELECT comment_error FROM sources').fetchone()[0],'comment_page_limit_reached')
    def test_list_and_post_structure_validation(self):
        with self.assertRaises(FetchError): parse_list('<html>blocked</html>')
        with self.assertRaises(FetchError): parse_post('<html>blocked</html>')
        with self.assertRaises(Unavailable): parse_post('<script>alert("삭제된 게시물입니다")</script>삭제된 게시물')
        parsed=parse_post('<span class="title_subject">제목</span><div class="write_div"><a href="https://x.test/">보기</a></div>')
        self.assertIn('https://x.test/',parsed['body'])

if __name__=='__main__': unittest.main()
