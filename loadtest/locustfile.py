"""Locust load profile for FlowPilot (R8 压测).

Mix mirrors the demo traffic: knowledge QA dominates, agent runs are the
expensive tail, health probes simulate the LB.

Run (app must be up on :8000):

    locust -f loadtest/locustfile.py --headless -u 50 -r 10 --run-time 60s \
        --host http://127.0.0.1:8000 --csv loadtest/reports/run --only-summary

Load-test runs should disable the dev rate limit on the server:
    FLOWPILOT_RATE_LIMIT_PER_MIN=100000 python -m uvicorn app.main:app --port 8000
"""

import random
import uuid

from locust import HttpUser, between, task

KB_QUERIES = [
    "采购金额超过5万元需要谁审批",
    "年假有多少天",
    "打印机卡纸怎么办",
    "病假需要提供什么证明",
    "紧急采购可以先执行吗",
    "R740 服务器价格是多少",
]
DOMAIN_QUERIES = ["量子计算的纠错原理", "今天天气怎么样"]  # refusal path
DEPARTMENTS = ["技术部", "市场部", "行政部", "财务部"]


class FlowPilotUser(HttpUser):
    wait_time = between(0.2, 1.0)

    def on_start(self) -> None:
        self.user_id = f"locust-{uuid.uuid4().hex[:8]}"
        response = self.client.post(
            "/api/v1/chat/sessions", json={"user_id": self.user_id}
        )
        self.session_id = response.json().get("session_id") if response.ok else None

    @task(6)
    def chat_kb_qa(self) -> None:
        if self.session_id is None:
            return
        self.client.post(
            "/api/v1/chat/messages",
            json={
                "session_id": self.session_id,
                "query": random.choice(KB_QUERIES),  # noqa: S311 - load test, not crypto
                "user_id": self.user_id,
            },
            name="/api/v1/chat/messages [kb_qa]",
        )

    @task(1)
    def chat_refusal(self) -> None:
        if self.session_id is None:
            return
        self.client.post(
            "/api/v1/chat/messages",
            json={
                "session_id": self.session_id,
                "query": random.choice(DOMAIN_QUERIES),  # noqa: S311
                "user_id": self.user_id,
            },
            name="/api/v1/chat/messages [refusal]",
        )

    @task(2)
    def agent_purchase(self) -> None:
        dept = random.choice(DEPARTMENTS)  # noqa: S311
        quantity = random.randint(1, 3)  # noqa: S311
        self.client.post(
            "/api/v1/agent/run",
            json={
                "query": f"帮我提交一个采购申请，买{quantity}台显示器，单价1500元，{dept}",
                "thread_id": uuid.uuid4().hex[:8],
            },
            name="/api/v1/agent/run [purchase]",
        )

    @task(1)
    def health(self) -> None:
        self.client.get("/healthz", name="/healthz")
