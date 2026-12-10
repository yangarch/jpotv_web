import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import ArchiveApp from "./ArchiveApp";
const stats = { counts: { documents: 1, versions: 1, urls: 1, mentions: 1 }, services: [{ service: "spotvnow" }], sources: [{ enabled: 1, interval_seconds: 60, last_scan: "2026-12-10T10:00:00Z" }] };
const item = { id: 1, document_id: 1, title: "제공 자료", source: "manual", state: "available", observed_at: "2026-12-10T10:00:00Z", url: "https://example.test/a", service: "other", url_type: "page", line_number: 3, parameters: {}, context: "본문", event_label: "A vs B", day_label: "목요일", time_label: "02:45" };
const response = data => Promise.resolve({ ok: true, status: 200, json: async () => data });
beforeEach(() => {
  jest.useFakeTimers();
  global.fetch = jest.fn(url => {
    if (url.endsWith("/session")) return Promise.resolve({ ok: false, status: 401, json: async () => ({}) });
    if (url.endsWith("/login")) return response({ username: "admin", csrf: "test-csrf" });
    if (url.endsWith("/logout") || url.endsWith("/import")) return response({ ok: true });
    if (url.endsWith("/stats")) return response(stats);
    if (url.includes("/mentions?")) return response({ total: 1, items: [item] });
    if (url.endsWith("/documents/1")) return response({ document: { title: "제공 자료", source: "manual" }, versions: [{ id: 1, observed_at: item.observed_at, body: "<script>untrusted()</script>", metadata: "{}" }] });
    throw new Error(`Unexpected request ${url}`);
  });
});
afterEach(() => { jest.useRealTimers(); jest.restoreAllMocks(); });
async function login() {
  await act(async () => { render(<ArchiveApp />); });
  fireEvent.change(screen.getByLabelText("비밀번호"), { target: { value: "test-password" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "로그인", exact: true })); });
}
test("no archive data is fetched before login", async () => {
  await act(async () => { render(<ArchiveApp />); });
  expect(screen.getByRole("heading", { name: "자료 보관함 로그인" })).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(1);
});
test("login, scoped search and export links work", async () => {
  await login();
  expect(screen.getByText("목요일 · 02:45 · A vs B")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("검색어"), { target: { value: "ch21" } });
  fireEvent.change(screen.getByLabelText("검색 범위"), { target: { value: "url" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "검색", exact: true })); });
  expect(fetch.mock.calls.some(([url]) => url.includes("field=url") && url.includes("q=ch21"))).toBe(true);
  expect(screen.getByText("CSV 내보내기").getAttribute("href")).toContain("history=1");
});
test("original text is rendered as text and logout removes data", async () => {
  await login();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "원문·이력 보기" })); });
  expect(screen.getByText("<script>untrusted()</script>")).toBeTruthy();
  expect(document.querySelector(".archive-detail script")).toBeNull();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "로그아웃" })); });
  expect(screen.queryByText("목요일 · 02:45 · A vs B")).toBeNull();
  expect(screen.getByLabelText("비밀번호")).toBeTruthy();
});
