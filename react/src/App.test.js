import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import App from "./App";

jest.mock("./components/HlsPlayer/HlsPlayer", () => ({ src }) => <div data-testid="player">{src}</div>);
jest.mock("./components/UrlControl/UrlControl", () => () => <div />);
const channel = id => ({ id, url: `https://example.test/${id}.m3u8`, status: "playable", content_status: "unclassified", thumbnail: null, stale: false });
const document = channels => ({ schema_version: 1, generated_at: new Date().toISOString(), interval_seconds: 300, channels, summary: { playable: channels.length } });
const response = value => Promise.resolve({ ok: true, json: () => Promise.resolve(value) });

beforeEach(() => { jest.useFakeTimers(); global.fetch = jest.fn(); });
afterEach(() => { jest.useRealTimers(); jest.restoreAllMocks(); });

test("refresh preserves selection and a failed refresh preserves the last list", async () => {
  fetch.mockImplementationOnce(() => response(document([channel("ch01"), channel("ch02")])));
  await act(async () => { render(<App />); });
  fireEvent.click(screen.getByRole("button", { name: /ch02/ }));
  expect(screen.getByTestId("player").textContent).toContain("ch02");
  fetch.mockImplementationOnce(() => response(document([channel("ch01"), channel("ch02")])));
  await act(async () => { jest.advanceTimersByTime(30000); });
  expect(screen.getByTestId("player").textContent).toContain("ch02");
  fetch.mockRejectedValueOnce(new Error("offline"));
  await act(async () => { jest.advanceTimersByTime(30000); });
  expect(screen.getByTestId("player").textContent).toContain("ch02");
  expect(screen.getByRole("button", { name: /ch01/ })).toBeTruthy();
  expect(screen.getByText(/검사 결과를 불러오지 못했습니다/)).toBeTruthy();
});

test("an empty scan clears the list while keeping an already selected player", async () => {
  fetch.mockImplementationOnce(() => response(document([channel("ch01")])));
  await act(async () => { render(<App />); });
  fetch.mockImplementationOnce(() => response(document([])));
  await act(async () => { jest.advanceTimersByTime(30000); });
  expect(screen.queryByRole("button", { name: /ch01/ })).toBeNull();
  expect(screen.getByText(/이번 검사에서 표시할 채널을 찾지 못했습니다/)).toBeTruthy();
  expect(screen.getByTestId("player").textContent).toContain("ch01");
});

test("initial failure is reported as an unavailable result, not zero channels", async () => {
  fetch.mockResolvedValue({ ok: false, status: 404 });
  await act(async () => { render(<App />); });
  expect(screen.getByText(/검사 결과를 불러오지 못했습니다/)).toBeTruthy();
  expect(screen.queryByText(/이번 검사에서 표시할 채널/)).toBeNull();
});
