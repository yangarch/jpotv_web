import { parseManifest, selectableChannels, channelLabel } from "./channelData";
const channel = { id: "ch01", url: "https://example.test/stream.m3u8", status: "playable", content_status: "unclassified", thumbnail: null };
const manifest = { schema_version: 1, generated_at: "2026-12-10T01:00:00Z", interval_seconds: 300, channels: [channel] };

test("thumbnail absence does not hide a playable or unverified channel", () => {
  expect(selectableChannels([channel, { ...channel, id: "ch02", status: "unverified" }])).toHaveLength(2);
});
test("standby is optional, temporary errors need a recent previous result", () => {
  const standby = { ...channel, content_status: "standby" };
  expect(selectableChannels([standby], false)).toHaveLength(0);
  expect(selectableChannels([standby], true)).toHaveLength(1);
  expect(selectableChannels([{ ...channel, status: "timeout", stale: false }])).toHaveLength(0);
  expect(channelLabel({ ...channel, status: "timeout", stale: true })).toBe("이전 확인 결과");
});
test("bad schema, duplicate IDs and unsafe image paths are rejected", () => {
  expect(parseManifest(manifest)).toBe(manifest);
  for (const broken of [
    { ...manifest, schema_version: 2 },
    { ...manifest, channels: [channel, channel] },
    { ...manifest, channels: [{ ...channel, thumbnail: "https://elsewhere.test/image.jpg" }] },
  ]) expect(() => parseManifest(broken)).toThrow();
});
