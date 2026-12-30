"""个人记忆仅处理显式文字指令，避免将自述当成知识库证据或执行权限。"""

import asyncio
import hashlib
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.cache.semantic import _cosine
from app.core.config import get_settings
from app.db.chat_models import PersonalMemory
from app.db.mysql import get_session_factory
from app.memory.decision import decide
from app.rag.embeddings import HashingEmbedder

LABELS = {"profile": "偏好", "semantic": "事实", "episodic": "经历"}
COMMAND = re.compile(r"^(?:请)?(记住|回忆)\s*[：:]\s*(.*)$", re.S)
SENSITIVE = re.compile(
    r"密码|口令|密钥|令牌|验证码|身份证|银行卡|password|secret|token|api.?key|sk-|@|\d{7}",
    re.I,
)


def style(text: str) -> str | None:
    """只把明确、独立的回答篇幅偏好视为互斥，避免误删复合陈述。"""
    match = re.fullmatch(r"(?:我)?(?:喜欢|偏好|希望|请用|请)?(?:你)?(简洁|详细)回答[。！!]?", text)
    if match:
        return match[1]
    if re.fullmatch(r"(?:我)?不喜欢简洁回答[。！!]?", text):
        return "详细"
    return None


def slot(text: str) -> str:
    if style(text):
        return "answer_length"
    # 保留大小写和内部空格，避免混淆不同型号、编号等自述。
    return hashlib.sha256(text.encode()).hexdigest()


def utc_now() -> datetime:
    # MySQL DATETIME 不携带时区，统一按 UTC 写入、比较。
    return datetime.now(UTC).replace(tzinfo=None)


async def purge(db, owner: str) -> None:
    """按归属惰性清理，到期记录不参与后续召回。"""
    await db.execute(
        delete(PersonalMemory).where(
            PersonalMemory.owner == owner, PersonalMemory.expires_at <= utc_now()
        )
    )


async def manage(owner: str, before: int | None = None) -> list[dict]:
    async with get_session_factory()() as db, db.begin():
        await purge(db, owner)
        stmt = select(PersonalMemory).where(PersonalMemory.owner == owner)
        if before is not None:
            stmt = stmt.where(PersonalMemory.id < before)
        rows = await db.scalars(stmt.order_by(PersonalMemory.id.desc()).limit(20))
        return [
            {
                "id": r.id,
                "revisions": r.revisions or [],
                "category": LABELS[r.kind],
                "content": r.content,
                "source": r.source_session_id,
                "expires": r.expires_at.isoformat() + "Z" if r.expires_at else None,
            }
            for r in rows
        ]


async def forget(owner: str, memory_id: int) -> bool:
    async with get_session_factory()() as db, db.begin():
        result = await db.execute(
            delete(PersonalMemory).where(
                PersonalMemory.owner == owner, PersonalMemory.id == memory_id
            )
        )
        return result.rowcount == 1


async def save(
    db,
    owner: str,
    session_id: int,
    content: str,
    target: int | None = None,
    kind_hint: str | None = None,
) -> str:
    kind = classify(content) if style(content) else kind_hint or classify(content)
    key = slot(content)
    # 同一归属的唯一键保证并发写入不会形成双份有效偏好。
    for attempt in range(2):
        try:
            async with db.begin():
                await purge(db, owner)
                stmt = (
                    select(PersonalMemory)
                    .where(
                        PersonalMemory.owner == owner,
                        (PersonalMemory.slot == key) | PersonalMemory.slot.is_(None),
                    )
                    .with_for_update()
                )
                old = [r for r in await db.scalars(stmt) if slot(r.content) == key]
                if len(old) == 1 and old[0].content == content:
                    return "这条记忆已存在，未重复保存。"
                if target is not None:
                    prior = await db.scalar(
                        select(PersonalMemory)
                        .where(PersonalMemory.owner == owner, PersonalMemory.id == target)
                        .with_for_update()
                    )
                    if prior is None:
                        return "原记忆已变更或不存在，请重新查看。"
                    if any(r.id != target for r in old):
                        return "新内容与其他记忆冲突，未覆盖。"
                    old = [prior]
                revisions = []
                for row in old:
                    revisions.extend(row.revisions or [])
                    revisions.append(
                        {
                            "content": row.content,
                            "session": row.source_session_id,
                            "changed": utc_now().isoformat() + "Z",
                        }
                    )
                    await db.delete(row)
                await db.flush()
                expires = utc_now() + timedelta(days=90) if kind == "episodic" else None
                db.add(
                    PersonalMemory(
                        owner=owner,
                        kind=kind,
                        content=content,
                        slot=key,
                        revisions=revisions[-5:],
                        source_session_id=session_id,
                        expires_at=expires,
                    )
                )
            verb = "已更新" if old else "已保存为"
            return f"{verb}{LABELS[kind]}，可输入“回忆：{LABELS[kind]}”查看。"
        except IntegrityError:
            if attempt:
                raise
    raise RuntimeError("记忆写入失败")


def classify(content: str) -> str:
    if style(content) or re.search("偏好|喜欢|习惯|希望|请用|回答风格", content):
        return "profile"
    if re.search("上次|昨天|今天|上周|去年|曾经|完成了|参加了|发生了", content):
        return "episodic"
    return "semantic"


def _rank(topic: str, rows: list[PersonalMemory]) -> list[PersonalMemory]:
    """按本地字符向量相似度排序，同分优先最近记录。类别查询直接过滤。"""
    if topic in ("全部", "所有", ""):
        return rows[:5]
    if topic in LABELS.values():
        return [r for r in rows if LABELS[r.kind] == topic][:5]
    model = HashingEmbedder(dim=2048)
    vector = model._embed(topic)
    scores = [
        (1.0 if topic in r.content else _cosine(vector, model._embed(r.content)), r) for r in rows
    ]
    scores.sort(key=lambda item: item[0], reverse=True)
    return [r for score, r in scores if score >= 0.18][:5]


async def respond(owner: str, session_id: int, query: str) -> str | None:
    """返回本地答复，普通问题交回原聊天流程。指令和结果不写入聊天历史。"""
    query = query.strip()
    # 用户可编辑确认文本；提交时重新校验归属、敏感信息和目标版本。
    confirmation = re.fullmatch(r"确认更新\s*(\d{1,10})\s*[：:]\s*(.+)", query, re.S)
    if query.startswith("确认更新"):
        if not confirmation or not owner.startswith("mem_"):
            return "请开启个人记忆并使用“确认更新 编号：新内容”。"
        content = confirmation[2].strip()
        if not content or len(content) > 240 or SENSITIVE.search(re.sub(r"\s+", "", content)):
            return "内容为空、超长或可能包含敏感信息，未更新。"
        async with get_session_factory()() as db:
            return await save(db, owner, session_id, content, target=int(confirmation[1]))
    match = COMMAND.match(query)
    if match:
        action, content = match.groups()
    elif query.rstrip("？?") in ("你记得我什么", "查看记忆"):
        action, content = "回忆", "全部"
    else:
        return None
    if not owner.startswith("mem_"):
        return "请先开启个人记忆并新建会话。此次没有保存或读取记忆。"
    if len(content) > 240 or (action == "记住" and not content):
        return "请提供 1 到 240 字的内容。"
    async with get_session_factory()() as db:
        if action == "记住":
            if SENSITIVE.search(re.sub(r"\s+", "", content)):
                return "可能含敏感信息，未保存。"
            cfg = get_settings()
            if not cfg.memory_url or not cfg.memory_model or style(content):
                return await save(db, owner, session_id, content)

            # 读取候选后先释放连接，再等待远端，避免模型延迟占住数据库事务。
            async with db.begin():
                await purge(db, owner)
                rows = list(
                    await db.scalars(
                        select(PersonalMemory)
                        .where(PersonalMemory.owner == owner)
                        .order_by(PersonalMemory.id.desc())
                        .limit(100)
                    )
                )
                safe = [r for r in rows if not SENSITIVE.search(re.sub(r"\s+", "", r.content))]
                ranked = await asyncio.to_thread(_rank, content, safe)
                candidates = {r.id: r.content for r in (ranked or safe[:3])}
            result = await decide(content, candidates)
            if result is None:
                reply = await save(db, owner, session_id, content)
                return "模型不可用或建议无效，已按本地规则处理。" + reply
            if result.action == "add":
                # 不允许模型截短原话改变语义，完整保留用户提交的限定信息。
                return await save(db, owner, session_id, content, kind_hint=result.kind)
            original = candidates[result.target]
            if result.action == "ignore":
                return f"模型判断与已有记忆重复，本次未保存。原文：{original}"
            proposed = original + "；" + content if result.action == "merge" else content
            label = {"merge": "合并", "update": "替换", "confirm": "可能冲突"}[result.action]
            if len(proposed) > 240:
                return f"建议{label}，合并后超过240字，请精简后提交。原文：{original}"
            return (
                f"建议{label}，尚未写入。原文：{original}\n"
                f"如确认，请发送：\n确认更新 {result.target}：{proposed}"
            )

        await purge(db, owner)
        await db.commit()
        stmt = (
            select(PersonalMemory)
            .where(PersonalMemory.owner == owner)
            .order_by(PersonalMemory.id.desc())
            .limit(100)
        )
        rows = list((await db.scalars(stmt)).all())
        hits = await asyncio.to_thread(_rank, content, rows)
        if not hits:
            return "最近 100 条个人记忆中没有匹配记录。"
        return "根据你的自述：\n" + "\n".join(
            f"【{LABELS[r.kind]} · 会话 {r.source_session_id}】{r.content}" for r in hits
        )


async def prefers_brief(owner: str) -> bool:
    """最近一次明确的篇幅偏好只影响展示，不改变检索结果和缓存。"""
    if not owner.startswith("mem_"):
        return False
    async with get_session_factory()() as db:
        stmt = (
            select(PersonalMemory.content)
            .where(PersonalMemory.owner == owner, PersonalMemory.kind == "profile")
            .order_by(PersonalMemory.id.desc())
            .limit(100)
        )
        for text in await db.scalars(stmt):
            preference = style(text)
            if preference:
                return preference == "简洁"
    return False
