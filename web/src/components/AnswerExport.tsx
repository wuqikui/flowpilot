"use client";

import { downloadAnswer } from "@/lib/api";

// 只打印所选回答，避免将导航、其他会话或输入框中的草稿一同导出。
function printAnswer(text: string) {
  const page = window.open("", "_blank");
  if (!page) throw Error("请允许打开打印窗口后重试");
  page.opener = null;
  const doc = page.document;
  doc.title = "FlowPilot 回答记录";
  const heading = doc.createElement("h1");
  heading.textContent = "FlowPilot · 回答记录";
  heading.style.cssText = "font-size:20pt;color:#075985";
  const content = doc.createElement("article");
  // 使用 textContent 展示不可信文本，防止回答中的标签成为可执行脚本。
  content.textContent = text;
  content.style.cssText = "white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7";
  doc.body.append(heading, content);
  page.focus();
  page.print();
}

export function AnswerExport({ text }: { text: string }) {
  async function exportAs(format: "docx" | "txt" | "pdf") {
    try {
      if (format === "pdf") printAnswer(text);
      else await downloadAnswer(text, format);
    } catch (error) {
      window.alert((error as Error).message);
    }
  }
  return <div className="mt-2 flex gap-3 text-xs text-sky-700">
    <button type="button" onClick={() => exportAs("docx")}>下载 Word</button>
    <button type="button" onClick={() => exportAs("pdf")}>打印 / 另存 PDF</button>
    <button type="button" onClick={() => exportAs("txt")}>下载 TXT</button>
  </div>;
}

