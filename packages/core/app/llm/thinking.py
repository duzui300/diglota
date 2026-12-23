"""Reasoning ``<think>...</think>`` filtering for buffered and streamed completions."""

from __future__ import annotations

import re

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.MULTILINE)
_THINK_BLOCK = re.compile(r"<think(?:\s[^>]*)?>.*?</think>", re.S | re.I)
_THINK_UNCLOSED = re.compile(r"<think(?:\s[^>]*)?>.*$", re.S | re.I)
_THINK_OPEN_PREFIX = "<think"
_THINK_CLOSE_TAG = "</think>"


class _ThinkStreamFilter:
    """Streaming state machine that strips ``<think...>...</think>`` across chunk boundaries."""

    def __init__(self) -> None:
        self._in_think = False
        self._buf = ""

    def _consume_in_think(self) -> bool:
        """Advance while inside a ``<think>`` block. Return True to keep looping."""
        low = self._buf.lower()
        close_idx = low.find(_THINK_CLOSE_TAG)
        if close_idx != -1:
            self._buf = self._buf[close_idx + len(_THINK_CLOSE_TAG) :]
            self._in_think = False
            return True
        keep = len(_THINK_CLOSE_TAG) - 1
        if len(self._buf) > keep:
            self._buf = self._buf[-keep:]
        return False

    def _consume_open_tag(self, out: list[str]) -> bool:
        """Inspect ``self._buf`` starting with ``<`` for a ``<think...>`` open tag."""
        low = self._buf.lower()
        prefix_len = len(_THINK_OPEN_PREFIX)
        if len(low) < prefix_len:
            if _THINK_OPEN_PREFIX.startswith(low):
                return False
            out.append(self._buf[0])
            self._buf = self._buf[1:]
            return True
        if not low.startswith(_THINK_OPEN_PREFIX):
            out.append(self._buf[0])
            self._buf = self._buf[1:]
            return True
        if len(low) == prefix_len:
            return False
        next_ch = low[prefix_len]
        if next_ch == ">":
            self._buf = self._buf[prefix_len + 1 :]
            self._in_think = True
            return True
        if next_ch.isspace():
            gt_idx = self._buf.find(">", prefix_len)
            if gt_idx == -1:
                return False
            self._buf = self._buf[gt_idx + 1 :]
            self._in_think = True
            return True
        out.append(self._buf[0])
        self._buf = self._buf[1:]
        return True

    def _consume_outside_think(self, out: list[str]) -> bool:
        lt_idx = self._buf.find("<")
        if lt_idx == -1:
            out.append(self._buf)
            self._buf = ""
            return False
        if lt_idx > 0:
            out.append(self._buf[:lt_idx])
            self._buf = self._buf[lt_idx:]
        return self._consume_open_tag(out)

    def feed(self, piece: str) -> str:
        if not piece:
            return ""
        self._buf += piece
        out: list[str] = []
        while self._buf:
            keep_going = self._consume_in_think() if self._in_think else self._consume_outside_think(out)
            if not keep_going:
                break
        return "".join(out)

    def flush(self) -> str:
        if self._in_think:
            self._buf = ""
            return ""
        tail = self._buf
        self._buf = ""
        return tail


def _strip_thinking(text: str) -> str:
    """Remove inline ``<think>...</think>`` traces emitted by local reasoning models."""
    if not text or "<think" not in text.lower():
        return text
    cleaned = _THINK_BLOCK.sub("", text)
    if "<think" in cleaned.lower():
        cleaned = _THINK_UNCLOSED.sub("", cleaned)
    return cleaned.strip()
