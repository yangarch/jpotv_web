export const STATUS_LABELS = {
  playable: "영상 확인", unverified: "재생 확인 필요", missing: "주소 없음",
  access_denied: "접근 확인 필요", dns_error: "주소 조회 실패", timeout: "응답 지연",
  tls_error: "연결 확인 필요", network_error: "연결 실패", http_error: "서버 응답 오류",
  invalid_playlist: "영상 목록 오류", empty_playlist: "영상 목록 비어 있음", error: "검사 실패",
};

export function parseManifest(data) {
  if (data?.schema_version !== 1 || !Array.isArray(data.channels) ||
      !Number.isFinite(Date.parse(data.generated_at)) ||
      !Number.isFinite(data.interval_seconds) || data.interval_seconds <= 0) {
    throw new Error("Invalid channel manifest");
  }
  const ids = new Set();
  for (const channel of data.channels) {
    if (!/^ch(?:0[1-9]|[1-9][0-9])$/.test(channel.id) || ids.has(channel.id) ||
        !/^https?:\/\//.test(channel.url) || !STATUS_LABELS[channel.status] ||
        (channel.thumbnail && !/^\/data\/generations\/[\w-]+\/ch\d{2}\.jpg$/.test(channel.thumbnail))) {
      throw new Error("Invalid channel record");
    }
    ids.add(channel.id);
  }
  return data;
}

export function selectableChannels(channels, includeStandby = true) {
  return channels.filter(channel =>
    (channel.status === "playable" || channel.status === "unverified" || channel.stale) &&
    (includeStandby || channel.content_status !== "standby")
  );
}

export function channelLabel(channel) {
  if (channel.stale) return "이전 확인 결과";
  if (channel.content_status === "standby") return "안내 화면";
  if (["static", "black"].includes(channel.content_status)) return "화면 확인 필요";
  return STATUS_LABELS[channel.status] || "검사 대기";
}
