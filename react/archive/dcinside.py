"""Read-only adapter for publicly accessible DCInside posts and comments."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlencode
from bs4 import BeautifulSoup
from extract import html_text

BASE='https://gall.dcinside.com'
class FetchError(Exception): pass
class Unavailable(FetchError): pass

class Transport:
    def __init__(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='gallery-http-')
        self.cookies=Path(self.temporary.name)/'cookies'
    def close(self): self.temporary.cleanup()
    def fetch(self, url, data=None, referer=None):
        body=Path(self.temporary.name)/'body'
        command=['curl','--disable','--silent','--show-error','--location','--max-redirs','3',
                 '--proto','=https','--proto-redir','=https','--connect-timeout','5','--max-time','20',
                 '--max-filesize','3145728','--cookie',str(self.cookies),'--cookie-jar',str(self.cookies),
                 '--output',str(body),'--write-out','%{http_code}',url]
        if referer: command.extend(['--referer',referer])
        if data is not None:
            command.extend(['--header','X-Requested-With: XMLHttpRequest'])
            for key,value in data.items(): command.extend(['--data-urlencode',f'{key}={value}'])
        result=subprocess.run(command,capture_output=True,text=True,timeout=25)
        status=int(result.stdout) if result.stdout.isdigit() else 0
        if status in (404,410): raise Unavailable('post_not_available')
        if result.returncode or status!=200: raise FetchError(f'fetch_failed_http_{status}_curl_{result.returncode}')
        payload=body.read_bytes() if body.exists() else b''
        if not payload: raise FetchError('empty_http_response')
        return payload.decode('utf-8',errors='replace')

def parse_list(markup):
    soup=BeautifulSoup(markup,'html.parser')
    if not soup.select_one('.gall_list'): raise FetchError('list_structure_changed')
    records=[]
    for row in soup.select('tr[data-no]'):
        number=row.get('data-no','')
        if not number.isdigit(): continue
        title=row.select_one('.gall_tit a')
        writer=row.select_one('.gall_writer .nickname') or row.select_one('.gall_writer')
        date=row.select_one('.gall_date')
        records.append({'id':number,'title':title.get_text(' ',strip=True) if title else '',
                        'author':writer.get('data-nick',writer.get_text(' ',strip=True)) if writer else '',
                        'published_raw':date.get('title',date.get_text(strip=True)) if date else ''})
    return records

def parse_post(markup):
    soup=BeautifulSoup(markup,'html.parser')
    body=soup.select_one('.write_div')
    if body is None:
        if re.search('삭제된 게시물|존재하지 않는 게시물|게시물이 삭제|해당 게시물.*존재하지',soup.get_text()): raise Unavailable('post_not_available')
        raise FetchError('post_structure_changed_or_restricted')
    title=soup.select_one('.title_subject')
    author=soup.select_one('.gall_writer .nickname')
    date=soup.select_one('.gallview_head .gall_date') or soup.select_one('.gall_date')
    token=soup.select_one('#e_s_n_o')
    return {'title':title.get_text(' ',strip=True) if title else '',
            'author':author.get('data-nick',author.get_text(' ',strip=True)) if author else '',
            'published_raw':date.get('title',date.get_text(' ',strip=True)) if date else '',
            'body':html_text(str(body)), 'content_html':str(body),
            'comment_token':token.get('value','') if token else ''}

class Gallery:
    def __init__(self, transport=None): self.http=transport or Transport()
    def listing(self,page=1): return parse_list(self.http.fetch(BASE+'/mgallery/board/lists/?'+urlencode({'id':'link','page':page})))
    def post(self, number):
        url=BASE+'/mgallery/board/view/?'+urlencode({'id':'link','no':number})
        return parse_post(self.http.fetch(url)),url
    def comments(self, number, token, referer):
        if not token: raise FetchError('comment_token_missing')
        records=[]
        total=None
        for page in range(1,11):
            data=json.loads(self.http.fetch(BASE+'/board/comment/',data={
                'id':'link','no':number,'cmt_id':'link','cmt_no':number,'e_s_n_o':token,
                'comment_page':page,'sort':'D','_GALLTYPE_':'M','prevCnt':'','focus_cno':'','focus_pno':''},referer=referer))
            if not isinstance(data,dict) or 'comments' not in data: raise FetchError('comments_structure_changed')
            comments=data.get('comments') or []
            if not isinstance(comments,list): raise FetchError('comments_structure_changed')
            total=int(data.get('total_cnt') or 0)
            for item in comments:
                if not isinstance(item,dict) or not str(item.get('no','')).isdigit(): continue
                records.append({'id':str(item['no']),'body':html_text(item.get('memo') or ''),
                                'content_html':item.get('memo') or '', 'author':item.get('name') or '',
                                'published_raw':item.get('reg_date') or '', 'deleted':str(item.get('del_yn','')) in ('Y','1')})
            if not comments or len(records)>=total: return records,True
        return records,False
