"""Token-bounded vector chunking shared by the web process and the vector worker."""

from __future__ import annotations

from app.domain.checks import BoardError

KIND_NAMES = {
    "project": "项目",
    "module": "模块",
    "stage": "阶段",
    "task": "工作项",
    "risk": "风险",
    "agenda": "事项",
    "requirement": "需求",
    "context": "背景",
    "person": "人员",
    "report": "周报",
    "history": "历史",
}


def type_label(kind):
    return KIND_NAMES.get(kind, kind or "对象")


def trim_prefix(encoder, prefix, max_tokens):
    if encoder.token_count(prefix) <= max_tokens - 16:
        return prefix, False
    chars = list(prefix)
    while chars and encoder.token_count("".join(chars)) > max_tokens - 16:
        chars.pop(max(0, len(chars) // 2))
        if len(chars) > 4:
            chars = chars[: len(chars) - max(1, len(chars) // 8)]
    return "".join(chars), True


def chunk_fragment(encoder, fragment, object_row, *, chunk_tokens=300, overlap_tokens=40, max_tokens=512):
    """Split one indexed fragment into token-bounded vector inputs with exact char spans."""
    text = fragment["text"]
    if not isinstance(text, str) or not text.strip():
        return []
    kind = fragment["kind"]
    if kind not in ("title", "text", "progress"):
        return []
    title = object_row.get("title") or ""
    label = type_label(object_row.get("kind", ""))
    if kind == "title":
        prefix = f"{label}｜"
        body = text
    else:
        prefix = f"{label}｜{title}\n"
        prefix, _truncated = trim_prefix(encoder, prefix, max_tokens)
        body = text
    prefix_tokens = encoder.token_count(prefix)
    pad_special = 2
    budget = max_tokens - prefix_tokens - pad_special - 2
    if budget < 8:
        prefix = f"{label}｜"
        prefix_tokens = encoder.token_count(prefix)
        budget = max_tokens - prefix_tokens - pad_special - 2
    if budget < 8:
        raise BoardError("vector_config", "标题上下文过长，无法容纳正文片段", 422)
    ids, offsets = encoder.encode_offsets(body)
    total = len(ids)
    if total == 0:
        return []
    effective = min(chunk_tokens, budget)
    if total <= effective:
        document = prefix + body
        tokens = encoder.token_count(document)
        if tokens > max_tokens:
            effective = max(8, effective - (tokens - max_tokens) - 2)
        else:
            return [
                {
                    "chunk_index": 0,
                    "start": fragment["start"],
                    "end": fragment["start"] + len(body),
                    "local_start": 0,
                    "local_end": len(body),
                    "text": body,
                    "document": document,
                    "tokens": tokens,
                }
            ]
    step = max(1, effective - overlap_tokens)
    chunks = []
    start = 0
    while start < total:
        end = min(start + effective, total)
        while True:
            char_start = offsets[start][0]
            char_end = offsets[end - 1][1]
            chunk_text = body[char_start:char_end]
            document = prefix + chunk_text
            tokens = encoder.token_count(document)
            if tokens <= max_tokens or end <= start + 1:
                break
            end -= 1
            effective_here = end - start
            if effective_here <= 0:
                end = start + 1
        if tokens > max_tokens:
            raise BoardError("vector_config", "片段加入上下文后超过最大输入长度", 422)
        chunks.append(
            {
                "chunk_index": len(chunks),
                "start": fragment["start"] + char_start,
                "end": fragment["start"] + char_end,
                "local_start": char_start,
                "local_end": char_end,
                "text": chunk_text,
                "document": document,
                "tokens": tokens,
            }
        )
        if end >= total:
            break
        next_start = max(start + 1, end - overlap_tokens)
        if next_start >= total:
            break
        start = next_start
    return chunks
