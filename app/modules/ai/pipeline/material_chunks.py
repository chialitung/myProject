"""Text windows, offsets, resplitting and gap detection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.modules.ai.evidence import find_deadline_words
from app.modules.ai.jsonutil import sha256_hex

_ACTION_VERB_RE = re.compile(r"完成|上线|交付|发布|评审|验收|修复|推进|确认|提交|跟进|排查|部署|联调|回归")
_PARA_SPLIT_RE = re.compile(r"\n\s*\n")
_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]*|[。！？!?；;]+")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    context_before: str
    context_after: str
    start_offset: int
    end_offset: int
    heading_path: str = ""

    @property
    def step_key(self) -> str:
        return sha256_hex(self.text)


_HEADING_RE = re.compile(r"(?m)^(#{1,6})[ \t]+([^\n]+?)[ \t]*$")


def _heading_path_at(headings: list[tuple[int, int, str]], pos: int) -> str:
    stack: list[tuple[int, str]] = []
    for hpos, level, title in headings:
        if hpos > pos:
            break
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
    return " > ".join(t for _lvl, t in stack)


def _paragraph_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    cur_start: int | None = None
    cur_end: int = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        line_end = pos + len(line)
        is_break = not stripped or (stripped.startswith("#") and cur_start is not None)
        if is_break and cur_start is not None:
            spans.append((cur_start, cur_end))
            cur_start = None
        if stripped and cur_start is None:
            start = pos + (len(line) - len(line.lstrip()))
            cur_start = start
        if stripped:
            cur_end = pos + len(line.rstrip())
        pos = line_end
    if cur_start is not None and cur_end > cur_start:
        spans.append((cur_start, cur_end))
    return spans or [(0, len(text))] if text else []


def _sentence_spans(text: str, base: int) -> list[tuple[int, int]]:
    out = []
    for m in _SENTENCE_RE.finditer(text):
        s, e = base + m.start(), base + m.end()
        if text[m.start() : m.end()].strip():
            out.append((s, e))
    return out or [(base, base + len(text))]


def chunk_material(text: str, max_chars: int = 1200, *, hard_limit: bool = False) -> list[Chunk]:
    """V11 uses a sentence target. Layered extraction also bounds single unbroken sentences."""
    max_chars = max(20, int(max_chars))
    paras = _paragraph_spans(text)
    units: list[tuple[int, int]] = []
    for s, e in paras:
        if e - s > max_chars:
            sub = _sentence_spans(text[s:e], s)
            for left, right in sub:
                while hard_limit and right - left > max_chars:
                    end = left + max_chars
                    soft = list(re.finditer(r"[，,:：、\s]", text[left:end]))
                    if soft and soft[-1].end() >= max_chars // 3:
                        end = left + soft[-1].end()
                    units.append((left, end))
                    left = end
                units.append((left, right))
        else:
            units.append((s, e))
    # Pack units into main chunks (target size max_chars) while tracking individual paragraph windows
    groups: list[tuple[int, int]] = []
    gs: int | None = None
    ge: int = 0
    for s, e in units:
        if gs is None:
            gs, ge = s, e
        elif (e - gs) <= max_chars:
            ge = e
        else:
            groups.append((gs, ge))
            gs, ge = s, e
    if gs is not None and ge > gs:
        groups.append((gs, ge))

    headings = [(m.start(), len(m.group(1)), m.group(2).strip()) for m in _HEADING_RE.finditer(text)]
    chunks: list[Chunk] = []
    for idx, (s, e) in enumerate(groups):
        before = text[max(0, s - 300):s].rstrip()
        after = text[e:e + 300].lstrip()
        chunks.append(
            Chunk(
                index=idx,
                text=text[s:e],
                context_before=before,
                context_after=after,
                start_offset=s,
                end_offset=e,
                heading_path=_heading_path_at(headings, s),
            )
        )
    return chunks


def split_in_half_with_pos(text: str) -> tuple[tuple[str, int], tuple[str, int]] | None:
    if len(text.strip()) < 12:
        return None
    mid = len(text) // 2
    best_cut = None
    for m in re.finditer(r"\n+|[。！？!?；;]", text):
        cut = m.end()
        if abs(cut - mid) <= mid // 2 and (best_cut is None or abs(cut - mid) < abs(best_cut - mid)):
            best_cut = cut
    if best_cut is None:
        best_cut = mid
    if best_cut <= 0 or best_cut >= len(text):
        return None
    left = text[:best_cut]
    right = text[best_cut:]
    if not left.strip() or not right.strip():
        return None
    return (left, 0), (right, best_cut)


def find_uncovered_spans(text: str, candidates: list[dict[str, Any]], max_spans: int = 8) -> list[str]:
    spans: list[tuple[int, int]] = []
    for c in candidates:
        found_in_c = False
        for ev in c.get("evidences") or []:
            s, e = ev.get("start"), ev.get("end")
            if isinstance(s, int) and isinstance(e, int) and e > s:
                spans.append((s, e))
                found_in_c = True
        if not found_in_c:
            s, e = c.get("evidence_start"), c.get("evidence_end")
            if isinstance(s, int) and isinstance(e, int) and e > s:
                spans.append((s, e))
    uncovered: list[str] = []
    for m in _SENTENCE_RE.finditer(text):
        sent = m.group(0).strip()
        if len(sent) < 8:
            continue
        is_signal = (
            bool(re.search(r"\d", sent))
            or bool(find_deadline_words(sent))
            or bool(_ACTION_VERB_RE.search(sent))
            or any(w in sent for w in ("不得", "禁止", "暂缓", "风险", "需求"))
        )
        if not is_signal:
            continue
        s0, e0 = m.start(), m.end()
        overlap = sum(
            max(0, min(e0, be) - max(s0, bs)) for bs, be in spans
        )
        if overlap < (e0 - s0) * 0.5:
            uncovered.append(sent)
    return uncovered[:max_spans]
