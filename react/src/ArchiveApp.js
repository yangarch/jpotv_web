import React, { useCallback, useEffect, useState } from "react";
import "./ArchiveApp.css";

const time = value => value ? new Date(value).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" }) : "아직 없음";
const sourceName = value => value === "manual" ? "사용자 제공" : "링크 갤러리";
const statusName = value => ({ available: "확인됨", pending: "수집 대기", unavailable: "접근 불가", missing_suspected: "삭제 여부 재확인 중" }[value] || value);
const EMPTY_FILTER = { q: "", field: "all", service: "", type: "", day: "", since: "", until: "", history: "1" };

export default function ArchiveApp() {
  const [session, setSession] = useState(undefined);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [stats, setStats] = useState(null);
  const [view, setView] = useState("mentions");
  const [draft, setDraft] = useState(EMPTY_FILTER);
  const [filters, setFilters] = useState(EMPTY_FILTER);
  const [offset, setOffset] = useState(0);
  const [results, setResults] = useState({ items: [], total: 0 });
  const [detail, setDetail] = useState(null);
  const [importing, setImporting] = useState(false);
  const [importData, setImportData] = useState({ title: "사용자 제공 자료", body: "", url: "", published_raw: "" });
  const [revision, setRevision] = useState(0);

  const api = useCallback(async (path, options = {}) => {
    const response = await fetch(`/archive/api/${path}`, {
      credentials: "same-origin", cache: "no-store", ...options,
      headers: { "Content-Type": "application/json", ...(session?.csrf ? { "X-Archive-CSRF": session.csrf } : {}), ...options.headers },
    });
    const data = await response.json();
    if (!response.ok) {
      if (response.status === 401 && path !== "login") { setSession(null); setDetail(null); setStats(null); setResults({ items: [], total: 0 }); }
      throw new Error(response.status === 401 ? "로그인이 필요하거나 비밀번호가 맞지 않습니다." : response.status === 429 ? "잠시 후 다시 시도해주세요." : "요청을 처리하지 못했습니다.");
    }
    return data;
  }, [session?.csrf]);

  useEffect(() => {
    let cancelled = false;
    fetch("/archive/api/session", { credentials: "same-origin", cache: "no-store" })
      .then(async response => { if (response.status === 401) return null; if (!response.ok) throw new Error(); return response.json(); })
      .then(value => { if (!cancelled) setSession(value); })
      .catch(() => { if (!cancelled) { setSession(null); setError("자료 보관함에 연결하지 못했습니다."); } });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    let timer;
    async function load() {
      try {
        const query = new URLSearchParams({ ...filters, limit: "50", offset: String(offset) });
        const [summary, data] = await Promise.all([api("stats"), api(`${view}?${query}`)]);
        if (!cancelled) { setStats(summary); setResults(data); setError(""); }
      } catch (failure) { if (!cancelled) setError(failure.message); }
      finally { if (!cancelled) timer = setTimeout(load, 30000); }
    }
    load();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [session, api, filters, offset, view, revision]);

  async function login(event) {
    event.preventDefault(); setError("");
    try { const data = await api("login", { method: "POST", body: JSON.stringify({ username: "admin", password }) }); setPassword(""); setSession(data); }
    catch (failure) { setError(failure.message); }
  }
  async function inspect(id) { try { setDetail(await api(`documents/${id}`)); } catch (failure) { setError(failure.message); } }
  async function saveImport(event) {
    event.preventDefault();
    try { await api("import", { method: "POST", body: JSON.stringify(importData) }); setImporting(false); setImportData({ title: "사용자 제공 자료", body: "", url: "", published_raw: "" }); setNotice("자료를 저장했습니다."); setRevision(value => value + 1); }
    catch (failure) { setError(failure.message); }
  }
  async function requestScan() {
    try { await api("scan", { method: "POST", body: "{}" }); setNotice("수집을 요청했습니다. 잠시 후 상태가 갱신됩니다."); }
    catch (failure) { setError(failure.message); }
  }
  async function toggleSource() {
    const source = stats.sources[0];
    try { await api("source", { method: "POST", body: JSON.stringify({ enabled: !source.enabled, interval_seconds: source.interval_seconds }) }); setRevision(value => value + 1); }
    catch (failure) { setError(failure.message); }
  }

  return <div className="archive-app">
    <header><a href="/">JPOTV</a><strong>링크 자료 보관함</strong>{session && <button onClick={async () => { try { await api("logout", { method: "POST", body: "{}" }); setSession(null); setDetail(null); setStats(null); setResults({ items: [], total: 0 }); } catch (failure) { setError(failure.message); } }}>로그아웃</button>}</header>
    <main>
      {error && <p role="alert" className="archive-error">{error}</p>}
      {session === undefined && <p>로그인 상태를 확인하고 있습니다.</p>}
      {session === null && <form className="archive-login" onSubmit={login}>
        <h1>자료 보관함 로그인</h1><p>수집 자료를 검색하고 원문·변경 이력을 확인합니다.</p>
        <label>관리자 계정<input value="admin" readOnly autoComplete="username" /></label>
        <label>비밀번호<input type="password" value={password} onChange={event => setPassword(event.target.value)} autoComplete="current-password" required /></label>
        <button type="submit">로그인</button>
      </form>}
      {session && <>
        <div className="archive-heading"><div><h1>링크 자료 보관함</h1><p>주소와 출처, 일정 정보를 함께 보관합니다.</p></div><button onClick={() => setImporting(value => !value)}>자료 직접 등록</button></div>
        {stats && <>
          <div className="archive-counts">문서 {stats.counts.documents} · 내용 버전 {stats.counts.versions} · 고유 URL {stats.counts.urls} · 등장 기록 {stats.counts.mentions}</div>
          <div className="archive-source"><div><strong>링크 갤러리 · {stats.sources[0].enabled ? "모니터링 중" : "수집 일시 중지"}</strong>
            <p>확인 간격 {stats.sources[0].interval_seconds}초 · 마지막 확인 {time(stats.sources[0].last_scan)}</p>
            {stats.sources[0].error && <p className="archive-warning">일부 수집에 실패했습니다. 보관된 자료를 유지하며 재시도합니다.</p>}
            {stats.sources[0].comment_error && <p className="archive-warning">댓글 수집이 일부 미완료 상태입니다. 다음 확인 때 재시도합니다.</p>}
          </div><div><button onClick={requestScan}>지금 확인</button><button onClick={toggleSource}>{stats.sources[0].enabled ? "수집 일시 중지" : "수집 재개"}</button></div></div>
        </>}
        {notice && <p role="status">{notice}</p>}
        {importing && <form onSubmit={saveImport} className="archive-import">
          <h2>사용자 제공 자료 등록</h2><p>원문 주소와 작성 시각은 알고 있는 경우에만 입력해주세요.</p>
          {[['title','제목'],['url','원문 주소 (선택)'],['published_raw','작성 시각 설명 (선택)']].map(([key,label]) => <label key={key}>{label}<input value={importData[key]} onChange={event => setImportData({ ...importData, [key]: event.target.value })} /></label>)}
          <label>내용<textarea rows="10" value={importData.body} onChange={event => setImportData({ ...importData, body: event.target.value })} required /></label><button type="submit">저장</button>
        </form>}
        <nav className="archive-tabs">{[['mentions','URL 기록'],['documents','게시글·댓글'],['patterns','주소 패턴']].map(([key,label]) => <button className={view === key ? "selected" : ""} key={key} onClick={() => { setView(key); setOffset(0); }}>{label}</button>)}</nav>
        <form className="archive-filters" onSubmit={event => { event.preventDefault(); setFilters({ ...draft }); setOffset(0); }}>
          <label>검색어<input placeholder="경기명, 주소, 내용" value={draft.q} onChange={event => setDraft({ ...draft, q: event.target.value })} /></label>
          {view === "mentions" && <>
            <label>검색 범위<select value={draft.field} onChange={event => setDraft({ ...draft, field: event.target.value })}><option value="all">전체 내용</option><option value="url">URL</option><option value="event">경기·방송명</option></select></label>
            <label>서비스<select value={draft.service} onChange={event => setDraft({ ...draft, service: event.target.value })}><option value="">전체 서비스</option>{stats?.services.map(service => <option key={service.service}>{service.service}</option>)}</select></label>
            <label>주소 유형<select value={draft.type} onChange={event => setDraft({ ...draft, type: event.target.value })}><option value="">전체</option>{["hls","dash","media","stream","page"].map(type => <option key={type}>{type}</option>)}</select></label>
            <label>수집 시작일<input type="date" value={draft.since} onChange={event => setDraft({ ...draft, since: event.target.value })} /></label>
            <label>수집 종료일<input type="date" value={draft.until} onChange={event => setDraft({ ...draft, until: event.target.value })} /></label>
            <label className="archive-check"><input type="checkbox" checked={draft.history === "1"} onChange={event => setDraft({ ...draft, history: event.target.checked ? "1" : "0" })} />수정 이력 포함</label>
          </>}
          <button type="submit">검색</button>
        </form>
        {view === "mentions" && <div className="archive-export"><span>{results.total}건 · 수집일 기준은 한국 시간입니다.</span>{["csv","json"].map(format => <a key={format} href={`/archive/api/export/${format}?${new URLSearchParams(filters)}`}>{format.toUpperCase()} 내보내기</a>)}</div>}
        <div className="archive-results">
          {view === "mentions" && results.items.map(item => <article key={item.id}>
            <div className="archive-meta"><span>{item.service} · {item.url_type}</span><span>{time(item.observed_at)}</span></div>
            <h2>{[item.day_label, item.time_label, item.event_label].filter(Boolean).join(" · ") || item.title || "제목 없는 자료"}</h2>
            <p className="archive-url">{item.url}</p>
            <div className="archive-meta"><span>{sourceName(item.source)} · {statusName(item.state)} · {item.line_number}번째 줄</span><button onClick={() => inspect(item.document_id)}>원문·이력 보기</button></div>
            {item.verification && <p className="archive-verification">영상 검사: {item.verification.status} · {time(item.verification.checked_at)}</p>}
            <details><summary>주변 문장과 추출 정보</summary><pre>{item.context}</pre><p>추출 값: {JSON.stringify(item.parameters)}</p></details>
          </article>)}
          {view === "documents" && results.items.map(item => <article key={item.id}><h2>{item.title || "제목 없음"}</h2><p>{sourceName(item.source)} · {item.kind === "comment" ? "댓글" : "게시글"} · {statusName(item.state)} · 버전 {item.version_count}개</p><p>작성 시각 표현: {item.published_raw || "미상"}</p><button onClick={() => inspect(item.id)}>원문·이력 보기</button></article>)}
          {view === "patterns" && results.items.map(item => <article key={item.service + item.pattern}><h2>{item.service}</h2><pre>{item.pattern}</pre><p>고유 주소 {item.url_count}개 · 등장 {item.occurrence_count}회</p><p>최초 발견 {time(item.first_seen)} · 최종 발견 {time(item.last_seen)}</p></article>)}
          {results.items.length === 0 && <p>조건에 맞는 자료가 없습니다.</p>}
        </div>
        {view !== "patterns" && <div className="archive-pagination"><button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 50))}>이전</button><span>{offset + 1}–{Math.min(offset + 50, results.total)} / {results.total}</span><button disabled={offset + 50 >= results.total} onClick={() => setOffset(offset + 50)}>다음</button></div>}
        {detail && <section className="archive-detail" aria-label="원문과 변경 이력"><button onClick={() => setDetail(null)}>닫기</button><h2>{detail.document.title || "제목 없음"}</h2>
          <p>{sourceName(detail.document.source)} · {detail.document.kind === "comment" ? "댓글" : "게시글"}</p>
          {detail.document.url && <a href={detail.document.url} target="_blank" rel="noreferrer">원문 페이지 열기</a>}
          {detail.versions.map((version,index) => <details key={version.id} open={index === 0}><summary>{time(version.observed_at)} · 버전 {version.id}</summary><pre>{version.body}</pre>{version.parse_error && <p className="archive-warning">URL 분석이 미완료 상태이며 원문은 보관되어 있습니다.</p>}<p>작성 시각·작성자 등 원문 정보: {version.metadata}</p></details>)}
          {detail.versions.length === 0 && <p>아직 본문을 수집하지 못했습니다.</p>}
        </section>}
      </>}
    </main>
  </div>;
}
