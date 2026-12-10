"""Bounded HLS discovery and thumbnail collection for one Ubuntu host."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import ssl
import subprocess
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
import uuid

LOG = logging.getLogger("collector")
DEFAULT_TEMPLATE = (
    "https://{channel}-nlivecdn.spotvnow.co.kr/{channel}/decr/"
    "medialist_{playlist_id}_hls.m3u8"
)
SAMPLE_WIDTH, SAMPLE_HEIGHT = 32, 18
SAMPLE_SIZE = SAMPLE_WIDTH * SAMPLE_HEIGHT
MAX_PLAYLIST_BYTES = 262144


def now():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class Config:
    output: Path = Path("/data")
    start: int = 1
    end: int = 99
    playlist_id: str = "15081508901533355307"
    url_template: str = DEFAULT_TEMPLATE
    workers: int = 4
    decode_workers: int = 2
    timeout: float = 8
    decode_timeout: float = 20
    interval: int = 300
    stale_seconds: int = 900
    templates: Path = Path("/templates")
    standby_difference: float = 6

    def __post_init__(self):
        if not 1 <= self.start <= self.end <= 99:
            raise ValueError("channel range must be within 1..99")
        if not re.fullmatch(r"[0-9]+", self.playlist_id):
            raise ValueError("playlist ID must contain only ASCII digits")
        if not 1 <= self.workers <= 16 or not 1 <= self.decode_workers <= 4:
            raise ValueError("workers must be 1..16; decode workers must be 1..4")
        if not all(math.isfinite(value) and value > 0 for value in (self.timeout, self.decode_timeout, self.interval)) or self.stale_seconds < 0:
            raise ValueError("timeouts and interval must be positive; stale seconds must be nonnegative")
        if not 0 <= self.standby_difference <= 255:
            raise ValueError("standby difference must be 0..255")
        for number in (self.start, self.end):
            validate_url(self.url(number))

    def url(self, number):
        return self.url_template.format(channel=f"ch{number:02d}", playlist_id=self.playlist_id)


def validate_url(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("only HTTP(S) URLs without embedded credentials are supported")
    return url


class ProbeFailure(Exception):
    def __init__(self, status, message, http_status=None):
        super().__init__(message)
        self.status, self.http_status = status, http_status


def fetch_playlist(url, timeout):
    validate_url(url)
    try:
        with urlopen(Request(url, headers={"User-Agent": "JPOTV-Collector/1.0"}), timeout=timeout) as response:
            final_url = validate_url(response.geturl())
            payload = response.read(MAX_PLAYLIST_BYTES + 1)
        if len(payload) > MAX_PLAYLIST_BYTES:
            raise ProbeFailure("invalid_playlist", "playlist exceeds size limit")
        return payload.decode("utf-8-sig"), final_url
    except HTTPError as exc:
        status = "missing" if exc.code in (404, 410) else "access_denied" if exc.code in (401, 403) else "http_error"
        exc.close()
        raise ProbeFailure(status, f"HTTP {exc.code}", exc.code) from exc
    except URLError as exc:
        reason = exc.reason
        status = "dns_error" if isinstance(reason, socket.gaierror) else "timeout" if isinstance(reason, (TimeoutError, socket.timeout)) else "tls_error" if isinstance(reason, ssl.SSLError) else "network_error"
        raise ProbeFailure(status, status) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise ProbeFailure("timeout", "request timed out") from exc
    except UnicodeError as exc:
        raise ProbeFailure("invalid_playlist", "playlist is not UTF-8") from exc


def attributes(text):
    return {key: value.strip('"') for key, value in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', text)}


def parse_playlist(text, url):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U":
        raise ProbeFailure("invalid_playlist", "response is not an HLS playlist")
    variants, segments, keys = [], [], []
    pending_variant, pending_segment = None, False
    target, sequence, ended = None, None, False
    for line in lines[1:]:
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending_variant = attributes(line.split(":", 1)[1])
        elif line.startswith("#EXTINF:"):
            pending_segment = True
        elif line.startswith("#EXT-X-KEY:"):
            keys.append(attributes(line.split(":", 1)[1]))
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            target = float(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            sequence = int(line.split(":", 1)[1])
        elif line == "#EXT-X-ENDLIST":
            ended = True
        elif not line.startswith("#"):
            resolved = validate_url(urljoin(url, line))
            if pending_variant is not None:
                variants.append((pending_variant, resolved))
                pending_variant = None
            elif pending_segment:
                segments.append(resolved)
                pending_segment = False
    if not variants and not segments:
        raise ProbeFailure("empty_playlist", "playlist contains no media segments or variants")
    if target is not None and (not math.isfinite(target) or target <= 0):
        raise ProbeFailure("invalid_playlist", "invalid target duration")
    if sequence is not None and sequence < 0:
        raise ProbeFailure("invalid_playlist", "invalid media sequence")
    return {"variants": variants, "segments": segments, "keys": keys,
            "target_duration": target, "media_sequence": sequence, "ended": ended}


def variant_rank(item):
    attrs, _ = item
    video = "RESOLUTION" in attrs or any(codec in attrs.get("CODECS", "") for codec in ("avc", "hvc", "hev", "vp", "av01"))
    return (not video, int(attrs.get("AVERAGE-BANDWIDTH", attrs.get("BANDWIDTH", "0"))))


def probe_channel(number, config):
    record = {"id": f"ch{number:02d}", "url": config.url(number), "checked_at": now(),
              "status": "error", "content_status": "unknown", "thumbnail": None,
              "last_success_at": None, "stale": False}
    try:
        url = record["url"]
        for _ in range(4):
            text, final_url = fetch_playlist(url, config.timeout)
            playlist = parse_playlist(text, final_url)
            if not playlist["variants"]:
                break
            _, url = min(playlist["variants"], key=variant_rank)
        else:
            raise ProbeFailure("invalid_playlist", "too many nested master playlists")
        protected = any(key.get("METHOD", "NONE") not in ("NONE", "AES-128") or key.get("KEYFORMAT", "identity") != "identity" for key in playlist["keys"])
        record.update(status="unverified", http_status=200, media_url=final_url,
                      segment_count=len(playlist["segments"]), last_segment=playlist["segments"][-1],
                      media_sequence=playlist["media_sequence"], target_duration=playlist["target_duration"],
                      ended=playlist["ended"], protected=protected,
                      reason="protected_stream" if protected else "not_decoded")
    except ProbeFailure as exc:
        record.update(status=exc.status, reason=str(exc), http_status=exc.http_status)
    except (ValueError, OSError) as exc:
        record.update(status="invalid_playlist", reason=type(exc).__name__)
    return record


def read_pgm(path):
    data = path.read_bytes()
    match = re.match(rb"P5\s+(?:#[^\n]*\n\s*)?(\d+)\s+(\d+)\s+(\d+)(?:\r\n|\n| )", data)
    if not match or tuple(map(int, match.groups())) != (SAMPLE_WIDTH, SAMPLE_HEIGHT, 255):
        raise ValueError(f"{path.name}: expected binary PGM {SAMPLE_WIDTH}x{SAMPLE_HEIGHT}, maxval 255")
    pixels = data[match.end():]
    if len(pixels) != SAMPLE_SIZE:
        raise ValueError(f"{path.name}: incorrect pixel count")
    return pixels


def load_templates(directory):
    return [read_pgm(path) for path in sorted(directory.glob("*.pgm"))]


def classify_frames(raw, templates, threshold):
    frames = [raw[offset:offset + SAMPLE_SIZE] for offset in range(0, len(raw), SAMPLE_SIZE)
              if len(raw[offset:offset + SAMPLE_SIZE]) == SAMPLE_SIZE]
    if not frames:
        raise ValueError("decoder returned no complete frames")
    difference = lambda a, b: sum(abs(x - y) for x, y in zip(a, b)) / SAMPLE_SIZE
    if templates and all(any(difference(frame, template) <= threshold for template in templates) for frame in frames):
        return "standby"
    if all(sum(frame) / SAMPLE_SIZE < 12 for frame in frames):
        return "black"
    if len(frames) > 1 and all(difference(frames[0], frame) < 1 for frame in frames[1:]):
        return "static"
    return "unclassified"


def decode_channel(record, config, directory, templates):
    if record.get("protected"):
        return record
    thumbnail = directory / f"{record['id']}.jpg"
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-threads", "1", "-filter_threads", "1", "-rw_timeout", str(int(config.timeout * 1000000)),
        "-protocol_whitelist", "http,https,tcp,tls,crypto",
        "-i", record["media_url"],
        "-map", "0:v:0", "-an", "-vf", "scale=320:-2", "-frames:v", "1", str(thumbnail),
        "-map", "0:v:0", "-an", "-vf", f"fps=1/2,scale={SAMPLE_WIDTH}:{SAMPLE_HEIGHT},format=gray",
        "-frames:v", "3", "-f", "rawvideo", "pipe:1",
    ]
    try:
        process = subprocess.run(command, capture_output=True, timeout=config.decode_timeout, check=False)
        if process.returncode or not thumbnail.exists() or not thumbnail.stat().st_size:
            raise ValueError("decode_failed")
        record["content_status"] = classify_frames(process.stdout, templates, config.standby_difference)
        record.update(status="playable", reason=None, last_success_at=now(),
                      thumbnail=f"/data/generations/{directory.name}/{thumbnail.name}")
    except subprocess.TimeoutExpired:
        record["reason"] = "decode_timeout"
    except FileNotFoundError:
        record["reason"] = "ffmpeg_missing"
    except (OSError, ValueError):
        record["reason"] = "decode_failed"
    if record["status"] != "playable":
        thumbnail.unlink(missing_ok=True)
    return record


def previous_manifest(output):
    try:
        document = json.loads((output / "manifest.json").read_text())
        if isinstance(document, dict) and document.get("schema_version") == 1 and isinstance(document.get("channels"), list):
            return {channel["id"]: channel for channel in document["channels"]}
    except (OSError, ValueError, KeyError, TypeError):
        LOG.warning("No previous valid manifest; starting with an empty result")
    return {}


def carry_previous(record, previous, config, directory):
    if not previous or previous.get("url") != record["url"]:
        return record
    if record["status"] == "playable":
        return record
    record["last_success_at"] = previous.get("last_success_at")
    if not previous.get("thumbnail") or not previous.get("last_success_at"):
        return record
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(previous["last_success_at"])).total_seconds()
    except (ValueError, TypeError):
        return record
    if age > config.stale_seconds:
        return record
    relative = previous["thumbnail"].removeprefix("/data/")
    source = (config.output / relative).resolve()
    if not source.is_relative_to((config.output / "generations").resolve()) or not source.is_file():
        return record
    destination = directory / f"{record['id']}.jpg"
    shutil.copy2(source, destination)
    record.update(stale=True, thumbnail=f"/data/generations/{directory.name}/{destination.name}")
    return record


def publish(config, document):
    temporary = config.output / "manifest.json.tmp"
    with temporary.open("w") as handle:
        json.dump(document, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(config.output / "manifest.json")
    for directory in (config.output / "generations").iterdir():
        if directory.is_dir() and directory.name != document["generation"] and time.time() - directory.stat().st_mtime > 3600:
            try:
                shutil.rmtree(directory)
            except OSError:
                LOG.warning("Could not remove an old generation: %s", directory.name)


def scan(config, probe_only=False):
    started_at = now()
    generation = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
    directory = config.output / "generations" / generation
    directory.mkdir(parents=True)
    previous = previous_manifest(config.output)
    templates = load_templates(config.templates)
    records = []
    with ThreadPoolExecutor(max_workers=config.workers) as pool:
        jobs = [pool.submit(probe_channel, number, config) for number in range(config.start, config.end + 1)]
        for job in as_completed(jobs):
            records.append(job.result())
    if not probe_only:
        with ThreadPoolExecutor(max_workers=config.decode_workers) as pool:
            jobs = [pool.submit(decode_channel, record, config, directory, templates)
                    for record in records if record["status"] == "unverified"]
            for job in as_completed(jobs):
                job.result()
    for record in records:
        old = previous.get(record["id"])
        if record.get("ended"):
            record["live_status"] = "ended"
        elif old and old.get("media_url") == record.get("media_url") and "last_segment" in record:
            record["live_status"] = "advancing" if old.get("last_segment") != record["last_segment"] else "unchanged"
        else:
            record["live_status"] = "unknown"
        if not probe_only:
            carry_previous(record, old, config, directory)
    records.sort(key=lambda record: record["id"])
    document = {"schema_version": 1, "generation": generation, "started_at": started_at,
                "generated_at": now(), "interval_seconds": config.interval,
                "probe_only": probe_only, "range": [config.start, config.end],
                "summary": dict(Counter(record["status"] for record in records)), "channels": records}
    publish(config, document)
    LOG.info("Scan complete: %s", json.dumps(document["summary"]))
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="scan once and exit")
    parser.add_argument("--probe-only", action="store_true", help="scan playlists once without decoding")
    parser.add_argument("--output", type=Path, default=Path(os.getenv("DATA_DIR", "/data")))
    parser.add_argument("--start", type=int, default=int(os.getenv("CHANNEL_START", "1")))
    parser.add_argument("--end", type=int, default=int(os.getenv("CHANNEL_END", "99")))
    parser.add_argument("--playlist-id", default=os.getenv("PLAYLIST_ID", "15081508901533355307"))
    parser.add_argument("--url-template", default=os.getenv("CHANNEL_URL_TEMPLATE", DEFAULT_TEMPLATE))
    parser.add_argument("--interval", type=int, default=int(os.getenv("SCAN_INTERVAL_SECONDS", "300")))
    parser.add_argument("--workers", type=int, default=int(os.getenv("PROBE_WORKERS", "4")))
    parser.add_argument("--decode-workers", type=int, default=int(os.getenv("DECODE_WORKERS", "2")))
    parser.add_argument("--timeout", type=float, default=float(os.getenv("REQUEST_TIMEOUT_SECONDS", "8")))
    parser.add_argument("--decode-timeout", type=float, default=float(os.getenv("DECODE_TIMEOUT_SECONDS", "20")))
    parser.add_argument("--stale-seconds", type=int, default=int(os.getenv("STALE_SECONDS", "900")))
    parser.add_argument("--templates", type=Path, default=Path(os.getenv("STANDBY_TEMPLATES_DIR", "/templates")))
    parser.add_argument("--standby-difference", type=float, default=float(os.getenv("STANDBY_DIFFERENCE", "6")))
    args = parser.parse_args(argv)
    options = vars(args).copy()
    once, probe_only = options.pop("once"), options.pop("probe_only")
    try:
        config = Config(**options)
    except (ValueError, KeyError) as exc:
        parser.error(str(exc))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config.output.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    with (config.output / ".collector.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("another collector is already using this output directory")
        while not stop.is_set():
            started = time.monotonic()
            try:
                scan(config, probe_only)
            except Exception:
                LOG.exception("Scan failed; previous published manifest is retained")
                if once or probe_only:
                    return 1
            if once or probe_only:
                break
            stop.wait(max(1, config.interval - (time.monotonic() - started)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
