import ArchiveApp from "./ArchiveApp";
import React, { useState, useEffect } from "react";
import { Navbar, Container, Row, Alert, Form } from "react-bootstrap";
import ChannelList from "./components/ChannelList/ChannelList";
import HlsPlayer from "./components/HlsPlayer/HlsPlayer";
import UrlControl from "./components/UrlControl/UrlControl";
import { parseManifest, selectableChannels, STATUS_LABELS } from "./channelData";
import "bootstrap/dist/css/bootstrap.min.css";
import "./App.css";

const POLL_MS = 30000;
const formatTime = value => value ? new Date(value).toLocaleString("ko-KR") : "아직 없음";

const App = () => {
  const [manifest, setManifest] = useState(null);
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState("");
  const [includeStandby, setIncludeStandby] = useState(false);

  useEffect(() => {
    let stopped = false;
    let nextPoll;
    let controller;
    async function refresh() {
      controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 10000);
      try {
        const response = await fetch("/data/manifest.json", { cache: "no-store", signal: controller.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = parseManifest(await response.json());
        if (stopped) return;
        setManifest(data);
        setError("");
        setSelected(current => {
          if (current) {
            const updated = data.channels.find(channel => channel.id === current.id);
            return updated || { ...current, stale: true };
          }
          return selectableChannels(data.channels, false)[0] || null;
        });
      } catch (failure) {
        if (!stopped) setError("검사 결과를 불러오지 못했습니다. 잠시 후 다시 확인합니다.");
      } finally {
        clearTimeout(timeout);
        if (!stopped) nextPoll = setTimeout(refresh, POLL_MS);
      }
    }
    refresh();
    return () => { stopped = true; clearTimeout(nextPoll); controller.abort(); };
  }, []);

  const channels = selectableChannels(manifest?.channels || [], includeStandby);
  const expired = manifest && Date.now() - Date.parse(manifest.generated_at) > Math.max(600, manifest.interval_seconds * 2) * 1000;
  const selectedUnavailable = selected && (selected.stale || !["playable", "unverified"].includes(selected.status));

  return (
    <div>
      <Navbar bg="dark" variant="dark"><Container><Navbar.Brand>JPOTV</Navbar.Brand><a className="text-light" href="/archive/">자료 보관함</a></Container></Navbar>
      <Container>
        <div className="scan-status mt-3" aria-live="polite">
          {!manifest && !error && <p>채널 검사 결과를 불러오는 중입니다.</p>}
          {error && <Alert variant="warning">{error}</Alert>}
          {manifest && <>
            <p className="mb-1">마지막 검사: {formatTime(manifest.generated_at)}</p>
            <p className="text-secondary">{manifest.channels.length}개 검사 · 영상 확인 {manifest.summary?.playable || 0}개 · 재생 확인 필요 {manifest.summary?.unverified || 0}개</p>
            {expired && <Alert variant="warning">검사 결과가 오래되었습니다. 수집 상태를 확인해주세요.</Alert>}
            {manifest.probe_only && <Alert variant="info">주소 검사 결과입니다. 실제 재생은 아직 확인하지 않았습니다.</Alert>}
            <Form.Check id="include-standby" label="안내 화면 채널 포함" checked={includeStandby}
              onChange={event => setIncludeStandby(event.target.checked)} />
          </>}
        </div>
        {channels.length > 0 && <Row className="mt-3"><ChannelList channels={channels} selectedId={selected?.id} onSelectChannel={setSelected} /></Row>}
        {manifest && channels.length === 0 && <p className="empty-channels mt-4">이번 검사에서 표시할 채널을 찾지 못했습니다. 다음 검사 때 자동으로 갱신합니다.</p>}
        {selected && <>
          {selectedUnavailable && <Alert variant="warning" className="mt-3">선택한 {selected.id}은 이번 검사에서 재생을 확인하지 못했습니다. 시청 중인 영상은 유지합니다.</Alert>}
          <Row className="mt-3"><HlsPlayer src={selected.url} /></Row>
          <Row className="pb-3"><UrlControl url={selected.url} /></Row>
        </>}
        {manifest && <details className="scan-details my-4">
          <summary>전체 채널 검사 결과</summary>
          <div className="table-responsive"><table className="table table-sm mt-2">
            <thead><tr><th>채널</th><th>검사 결과</th><th>마지막 영상 확인</th></tr></thead>
            <tbody>{manifest.channels.map(channel => <tr key={channel.id}>
              <td>{channel.id}</td><td>{STATUS_LABELS[channel.status]}{channel.stale ? " · 이전 이미지" : ""}</td>
              <td>{formatTime(channel.last_success_at)}</td>
            </tr>)}</tbody>
          </table></div>
        </details>}
      </Container>
    </div>
  );
};
export default function Root() {
  return window.location.pathname.startsWith("/archive") ? <ArchiveApp /> : <App />;
}
