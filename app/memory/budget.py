"""按输入文本计费单位裁剪，预留输出，不截断用户当前指令。"""

from functools import lru_cache

from app.core.logging import get_logger

logger = get_logger(__name__)


@lru_cache(maxsize=4)
def _encoding(name: str):
    if name == "bytes":
        return None
    try:
        import tiktoken

        return tiktoken.get_encoding(name)
    except Exception:
        logger.warning("tokenizer_unavailable", encoding=name)
        return None


class TokenBudget:
    def __init__(self, name: str):
        self.encoder = _encoding(name)
        self.name = self.encoder.name if self.encoder else "bytes"

    def count(self, text: str) -> int:
        # 无模型词表时按 UTF-8 字节保守估算，不要求联网下载模型。
        if self.encoder is None:
            return len(text.encode("utf-8"))
        return len(self.encoder.encode_ordinary(text))

    def tail(self, text: str, limit: int) -> str:
        """按完整 Unicode 字符裁剪，避免将多字节汉字截断成乱码。"""
        if limit <= 0:
            return ""
        if self.count(text) <= limit:
            return text
        lo, hi = 0, len(text)
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if self.count(text[-mid:]) <= limit:
                lo = mid
            else:
                hi = mid
        return text[-lo:] if lo else ""
