# FlowPilot 管理台（web）

FlowPilot 前端：Next.js 14 + TypeScript + Tailwind CSS。

五个页面：平台总览 / 对话演示 / Agent 运行轨迹 / 审批中心（HITL） / 知识库管理。

启动与完整说明见[仓库根 README](../README.md#快速开始)：

```bash
npm install
npm run build
npm start   # http://localhost:3000（需后端已在 :8000 运行）
```

后端地址可通过 `NEXT_PUBLIC_API_BASE` 环境变量覆盖（默认 `http://127.0.0.1:8000`）。
