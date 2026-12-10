"""Service-neutral URL occurrences with optional provider-specific analysis."""
import html
import json
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit, urljoin
from bs4 import BeautifulSoup

PARSER_VERSION = '2'
URL_FILTER_VERSION = 'dcinside-domains-v1'
EXCLUDED_DOMAINS = ('dcinside.com', 'dcinside.co.kr')
URL_RE = re.compile(r'(?:https?\\?:/{2}|hxxps?\\?:/{2}|[a-z][a-z0-9+.-]{1,20}://|magnet:\?|www\.)[^\s<>\"\x27]+', re.I)
DAY_RE = re.compile(r'^[《〈<\[]?\s*([월화수목금토일])요일')
EVENT_RE = re.compile(r'^(\d{1,2}:\d{2})\s+(.+)$')

def is_excluded_host(host):
    host = host.lower().rstrip('.')
    return any(host == domain or host.endswith('.' + domain) for domain in EXCLUDED_DOMAINS)

def html_text(markup, base_url='https://gall.dcinside.com/'):
    soup = BeautifulSoup(markup or '', 'html.parser')
    for element in soup(['script', 'style', 'noscript']): element.decompose()
    for element in soup.select('a[href]'):
        value = urljoin(base_url, element.get('href', ''))
        if value and value not in element.get_text(): element.append('\n' + value + '\n')
    for element in soup.select('img[src], iframe[src], video[src], source[src]'):
        element.replace_with('\n[첨부] ' + urljoin(base_url, element.get('src', '')) + '\n')
    return soup.get_text('\n', strip=True)

def normalize_url(literal):
    value = html.unescape(literal).strip().rstrip('.,;!。》〉]')
    while value.endswith(')') and value.count(')') > value.count('('): value = value[:-1]
    value = re.sub(r'\\([:./?&=#_\-])', r'\1', value)
    value = re.sub(r'^hxxp', 'http', value, flags=re.I)
    value = value.replace('[.]', '.')
    if value.lower().startswith('www.'): value = 'https://' + value
    parsed = urlsplit(value)
    if parsed.scheme.lower() in ('javascript','data','file'): return None
    if parsed.scheme != 'magnet' and not parsed.netloc: return None
    return value

def analyze_url(value):
    parts = urlsplit(value)
    host = (parts.hostname or '').lower()
    path = parts.path
    extension = path.lower().rsplit('.', 1)[-1]
    kind = 'hls' if extension == 'm3u8' else 'dash' if extension == 'mpd' else 'media' if extension in ('mp4', 'mkv', 'ts', 'm4s') else 'stream' if parts.scheme not in ('http','https') else 'page'
    params = {}
    service = host or parts.scheme
    pattern = re.sub(r'\d{5,}', '{number}', path)
    if host == 'spotvnow.co.kr' or host.endswith('.spotvnow.co.kr'):
        service = 'spotvnow'
        channel = re.search(r'(?:^|[./-])(ch\d{2})(?:[./-]|$)', host + '/' + path)
        playlist = re.search(r'medialist_(\d+)', path)
        if channel: params['channel'] = channel.group(1)
        if playlist: params['playlist_id'] = playlist.group(1)
        pattern = re.sub(r'ch\d{2}', '{channel}', host + path)
        pattern = re.sub(r'medialist_\d+', 'medialist_{playlist_id}', pattern)
    else:
        pattern = host + pattern
    query = parse_qsl(parts.query, keep_blank_values=True)
    if query: pattern += '?' + '&'.join(sorted({key + '={value}' for key, _ in query}))
    return {'scheme': parts.scheme, 'host': host, 'path': path, 'service': service,
            'url_type': kind, 'pattern': pattern, 'query': query, 'parameters': params}

def extract_occurrences(text):
    records = []
    day, event_time, event_label = '', '', ''
    lines = text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        day_match = DAY_RE.match(stripped)
        if day_match:
            day, event_time, event_label = day_match.group(1) + '요일', '', ''
        event = EVENT_RE.match(stripped)
        if event: event_time, event_label = event.groups()
        for match in URL_RE.finditer(line):
            literal = match.group()
            try: value = normalize_url(literal)
            except ValueError: value = literal
            if not value: continue
            try: analysis = analyze_url(value)
            except ValueError:
                analysis = dict(scheme='unknown',host='',path=value,service='unknown',url_type='other',pattern='unparsed',query=[],parameters={'parse_error':'unparsed_url'})
            if is_excluded_host(analysis['host']): continue
            teams = re.split(r'\s+(?:vs\.?|대)\s+', event_label, maxsplit=1, flags=re.I)
            records.append({'url': value, 'raw_value': literal, 'line_number': index+1,
                            'position': match.start(), 'context': '\n'.join(lines[max(0,index-2):index+2]),
                            'day_label': day, 'time_label': event_time, 'event_label': event_label,
                            'team_a': teams[0] if len(teams)==2 else '', 'team_b': teams[1] if len(teams)==2 else '',
                            'kind': 'attachment' if '[첨부]' in line else 'text',
                            'normalization': [] if literal == value else ['escape_or_defang_or_punctuation'],
                            **analysis})
    return records
