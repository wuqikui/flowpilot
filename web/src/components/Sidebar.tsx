"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const NAV = [
  { href: "/", label: "总览", icon: "📊" },
  { href: "/chat", label: "对话演示", icon: "💬" },
  { href: "/runs", label: "Agent 运行", icon: "🤖" },
  { href: "/approvals", label: "审批中心", icon: "✅" },
  { href: "/kb", label: "知识库", icon: "📚" },
];

export default function Sidebar() {
  const pathname = usePathname();
  return (
    <aside className="w-56 shrink-0 bg-slate-900 text-slate-100 flex flex-col">
      <div className="px-5 py-6 border-b border-slate-700">
        <div className="text-lg font-bold">流程智驭 FlowPilot</div>
        <div className="text-xs text-slate-400 mt-1">多 Agent 流程自动化平台</div>
      </div>
      <nav className="flex-1 py-4">
        {NAV.map((item) => {
          const active =
            item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`flex items-center gap-3 px-5 py-2.5 text-sm transition-colors ${
                active
                  ? "bg-slate-700/70 text-white border-l-4 border-sky-400 pl-4"
                  : "text-slate-300 hover:bg-slate-800 border-l-4 border-transparent pl-4"
              }`}
            >
              <span aria-hidden>{item.icon}</span>
              {item.label}
            </Link>
          );
        })}
      </nav>
      <div className="px-5 py-4 text-xs text-slate-500 border-t border-slate-700">
        R9 · Web Console
      </div>
    </aside>
  );
}
