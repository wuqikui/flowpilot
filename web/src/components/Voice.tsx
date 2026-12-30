"use client";

import { useEffect, useRef, useState } from "react";

// 部分浏览器仍提供带前缀的听写接口，仅声明这里实际使用的字段。
interface Recognition {
  lang: string;
  start(): void;
  stop(): void;
  abort(): void;
  onresult: (event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onerror: (event: { error: string }) => void;
  onend: () => void;
}
type SpeechWindow = Window & {
  SpeechRecognition?: new () => Recognition;
  webkitSpeechRecognition?: new () => Recognition;
};

export function Dictation({ disabled, append }: {
  disabled: boolean; append: (text: string) => void;
}) {
  const current = useRef<Recognition | null>(null);
  const [active, setActive] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    // 离开会话或开始发送时丢弃迟到的识别结果，防止写进下一条草稿。
    return () => {
      const old = current.current;
      current.current = null;
      old?.abort();
      setActive(false);
    };
  }, [disabled]);

  function toggle() {
    if (current.current) return current.current.stop();
    const browser = window as SpeechWindow;
    const Recognizer = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
    if (!Recognizer) return setError("当前浏览器不支持听写，可使用系统语音输入。");
    if (!window.confirm("浏览器可能将语音发送给其识别服务。确定开始普通话听写？")) return;
    window.speechSynthesis?.cancel();
    setError("");
    const mic = new Recognizer();
    mic.lang = "zh-CN";
    current.current = mic;
    mic.onresult = e => {
      if (current.current === mic) append(e.results[0][0].transcript);
    };
    mic.onerror = e => {
      if (current.current === mic) setError("听写失败，请检查麦克风权限和网络（" + e.error + "）");
    };
    mic.onend = () => {
      if (current.current === mic) {
        current.current = null;
        setActive(false);
      }
    };
    try { mic.start(); setActive(true); }
    catch { mic.onend(); setError("无法启动麦克风"); }
  }
  return <>
    <button type="button" disabled={disabled} onClick={toggle} aria-pressed={active}>
      {active ? "结束听写" : "语音输入"}
    </button>
    {error && <span role="alert">{error}</span>}
  </>;
}

export function ReadAloud({ text }: { text: string }) {
  const [playing, setPlaying] = useState(false);
  const [error, setError] = useState("");
  const current = useRef<SpeechSynthesisUtterance | null>(null);
  useEffect(() => () => {
    if (current.current) {
      current.current = null;
      window.speechSynthesis.cancel();
    }
  }, [text]);

  function toggle() {
    const synth = window.speechSynthesis;
    if (!synth) return setError("当前浏览器不支持播报");
    current.current = null;
    synth.cancel();
    setPlaying(false);
    if (playing) return;
    setError("");
    // 分段朗读长回答，上一段自然结束后才朗读下一段。
    const chars = Array.from(text);
    const parts: string[] = [];
    for (let i = 0; i < chars.length; i += 120) {
      parts.push(chars.slice(i, i + 120).join(""));
    }
    function next() {
      const part = parts.shift();
      if (!part) { current.current = null; setPlaying(false); return; }
      const speech = new SpeechSynthesisUtterance(part);
      current.current = speech;
      speech.lang = "zh-CN";
      speech.onend = () => { if (current.current === speech) next(); };
      speech.onerror = e => {
        if (current.current !== speech) return;
        current.current = null;
        setPlaying(false);
        if (!["interrupted", "canceled"].includes(e.error)) setError("播报失败，请检查中文语音包");
      };
      synth.speak(speech);
    }
    setPlaying(true);
    next();
  }
  return <div className="mt-2 text-xs text-sky-700">
    <button type="button" onClick={toggle}>{playing ? "停止播报" : "朗读回答"}</button>
    <span role="status">{error}</span>
  </div>;
}

