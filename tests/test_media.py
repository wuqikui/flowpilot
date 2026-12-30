"""附件回归测试使用内存文件和模拟响应，不连接真实数据库，不产生模型费用。"""

from io import BytesIO
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException, UploadFile

from app.api.routes import chat
from app.chat import media


def upload(data: bytes) -> UploadFile:
    return UploadFile(file=BytesIO(data), filename="sample.jpg")


async def test_limits_before_decode():
    # 文件数量和体积在图像解码之前拒绝，无需加载 OCR 权重。
    for files, status in [([upload(b"x")] * 7, 422), ([upload(bytes(1024**2 + 1))], 413)]:
        with pytest.raises(HTTPException) as err:
            await media.analyze(files, "测试", "ocr")
        assert err.value.status_code == status


async def test_ocr_order_and_duplicates(monkeypatch):
    # 同一行多次出现时保留最早帧，低置信度结果不进入回答。
    results = iter(
        [
            ([[[], "采购", 0.95]], None),
            ([[[], "采购", 0.9], [[], "审批", 0.8], [[], "乱码", 0.1]], None),
        ]
    )
    monkeypatch.setattr(media, "_ocr", lambda: lambda data: next(results))
    monkeypatch.setattr(media, "_normalize", lambda data: data)
    answer = await media.analyze([upload(b"a"), upload(b"b")], "识别", "ocr")
    assert answer.count("采购") == 1
    assert "画面 2 · 审批" in answer and "乱码" not in answer


async def test_vision_requires_configuration(monkeypatch):
    monkeypatch.setattr(media.get_settings(), "vision_url", "")
    with pytest.raises(HTTPException) as err:
        await media._describe([b"frame"], "画面是什么")
    assert err.value.status_code == 503


async def test_vision_payload(monkeypatch):
    monkeypatch.setattr(media.get_settings(), "vision_url", "https://example.invalid/vision")
    post = AsyncMock(
        return_value=httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.invalid"),
            json={"choices": [{"message": {"content": "服务器"}}]},
        )
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert await media._describe([b"a", b"b"], "设备") == "服务器"
    body = post.await_args.kwargs["json"]
    assert "tools" not in body
    assert len(body["messages"][1]["content"]) == 3


def test_media_route(client, monkeypatch):
    # 接口只落库文本，附件字节不能进入历史记录或后续的工具执行链路。
    check = AsyncMock()
    save = AsyncMock()
    monkeypatch.setattr(chat, "_check_access", check)
    monkeypatch.setattr(chat.chat_session, "append_media_turn", save)
    monkeypatch.setattr(media, "analyze", AsyncMock(return_value="报错信息"))
    result = client.post(
        "/api/v1/chat/media",
        data={"session_id": "1", "user_id": "console", "mode": "ocr", "query": "识别"},
        files={"frames": ("test.jpg", b"private-image", "image/jpeg")},
    )
    assert result.json() == {"answer": "报错信息"}
    check.assert_awaited_once()
    assert save.await_count == 1 and "private-image" not in str(save.await_args_list)


def test_invalid_image():
    pytest.importorskip("PIL")
    with pytest.raises(HTTPException) as err:
        media._normalize(b"invalid")
    assert err.value.status_code == 422
