import React, { useEffect, useRef, useState } from "react";
import Hls from "hls.js";
import "./HlsPlayer.css";

const HlsPlayer = ({ src }) => {
  const videoRef = useRef(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!src || typeof src !== "string") return;
    const video = videoRef.current;
    setError("");
    const play = () => { video.muted = true; const result = video.play(); if (result) result.catch(() => {}); };
    const fail = () => setError("영상을 재생하지 못했습니다. 다른 채널을 선택하거나 다음 검사 결과를 확인해주세요.");
    video.addEventListener("error", fail);
    let hls;
    if (Hls.isSupported()) {
      hls = new Hls();
      hls.loadSource(src);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, play);
      hls.on(Hls.Events.ERROR, (_, data) => { if (data.fatal) fail(); });
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.addEventListener("loadedmetadata", play);
      video.src = src;
    } else {
      setError("이 브라우저에서는 영상을 재생할 수 없습니다.");
    }
    return () => {
      if (hls) hls.destroy();
      video.removeEventListener("loadedmetadata", play);
      video.removeEventListener("error", fail);
      video.removeAttribute("src");
      video.load();
    };
  }, [src]);

  return <div className="px-0">
    <video ref={videoRef} controls muted autoPlay playsInline style={{ width: "100%", height: "auto", padding: 0 }} />
    {error && <p role="alert" className="text-warning bg-dark p-2">{error}</p>}
  </div>;
};
export default HlsPlayer;
