"""Tool registry — Hợp nhất server tools và device MCP tools động theo device_id."""
from __future__ import annotations

import math
import re
import threading
import unicodedata
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.config import config
from app.core.providers.tools.device_mcp_manager import get_device_mcp_manager
from app.core.providers.tools.executors import get_server_mcp_executor
from app.core.providers.tools.unified.register import (
    FunctionItem,
    all_function_registry,
)

# Virtual tool: cho phép LLM trả lời trực tiếp khi không cần gọi tool nào
DIRECT_ANSWER_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "direct_answer",
        "description": (
            "Dùng khi yêu cầu KHÔNG cần gọi công cụ nào hoặc khi trả lời hội thoại thông thường."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "response": {
                    "type": "string",
                    "description": "Nội dung trả lời ngắn gọn, tự nhiên cho người dùng",
                }
            },
            "required": ["response"],
        },
    },
}


def _function_item_to_schema(item: FunctionItem) -> Dict[str, Any]:
    params = item.parameters if isinstance(item.parameters, dict) and item.parameters else {
        "type": "object",
        "properties": {},
    }
    if "type" not in params:
        params = {"type": "object", "properties": params}
    return {
        "type": "function",
        "function": {
            "name": item.name,
            "description": item.description or "",
            "parameters": params,
        },
    }


def _is_server_tool_enabled(item: FunctionItem) -> bool:
    module = getattr(item.func, "_tool_module", None)
    if module is None:
        return True
    return module in config.enabled_modules


def get_server_tool_schemas() -> List[Dict[str, Any]]:
    """Lấy toàn bộ server tool schemas trực tiếp từ all_function_registry."""
    return [
        _function_item_to_schema(item)
        for name, item in all_function_registry.items()
        if name != "direct_answer" and _is_server_tool_enabled(item)
    ]


# Alias tương thích ngược cho connection.py / runtime.py
TOOLS_SCHEMA = (
    get_server_tool_schemas()
    if "builtin" in config.enabled_modules
    else []
)


def get_device_mcp_schemas(device_id: Optional[str]) -> List[Dict[str, Any]]:
    """Lấy danh sách tool schema gốc do đúng thiết bị `device_id` khai báo."""
    if not device_id:
        return []
    mcp_mgr = get_device_mcp_manager()
    items = mcp_mgr.get_device_tools(device_id)
    return [_function_item_to_schema(item) for item in items.values()]


def get_server_mcp_schemas() -> List[Dict[str, Any]]:
    return get_server_mcp_executor().get_tool_schemas()


_MAX_TOOL_SCHEMAS = 15

# Semantic Tool Retriever (chỉ nạp khi số tool > _MAX_TOOL_SCHEMAS).
_FASTEMBED_MODEL = "intfloat/multilingual-e5-small"
_FASTEMBED_MODEL_CANDIDATES = (
    "intfloat/multilingual-e5-small",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    "intfloat/multilingual-e5-large",
)
_FASTEMBED_CACHE_DIR = Path("models/fastembed")
_BM25_K1 = 1.5
_BM25_B = 0.75
_BM25_WORD_WEIGHT = 1.0
_BM25_CHAR_WEIGHT = 0.35
_FASTEMBED_LEXICAL_WEIGHT = 0.25
_MULTI_INTENT_SEGMENT_WEIGHT = 0.95
_CACHE_MAX_ENTRIES = 4

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")
_QUERY_SPLIT_RE = re.compile(
    r"(?:[,;.!?]+|\b(?:và|rồi|xong|sau\s+đó|tiếp\s+theo|thì)\b)",
    re.IGNORECASE | re.UNICODE,
)


def _normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(text or "")).lower()
    normalized = normalized.replace("_", " ").replace(".", " ")
    return _SPACE_RE.sub(" ", normalized).strip()


def _word_tokens(text: str) -> List[str]:
    return _TOKEN_RE.findall(_normalize_text(text))


def _query_variants(query: str) -> List[str]:
    """Tách câu nhiều ý thành câu gốc + các mệnh đề để retrieval không bỏ sót tool."""
    full = (query or "").strip()
    if not full:
        return []
    parts = [
        part.strip()
        for part in _QUERY_SPLIT_RE.split(full)
        if part and part.strip()
    ]
    if len(parts) <= 1:
        return [full]

    variants = [full]
    seen = {_normalize_text(full)}
    for part in parts:
        normalized = _normalize_text(part)
        if len(normalized) < 2 or normalized in seen:
            continue
        seen.add(normalized)
        variants.append(part)
        if len(variants) >= 8:
            break
    return variants


def _char_ngrams(text: str, sizes: Tuple[int, ...] = (3, 4)) -> List[str]:
    compact = " ".join(_word_tokens(text))
    if not compact:
        return []
    grams: List[str] = []
    for size in sizes:
        if len(compact) < size:
            continue
        for index in range(len(compact) - size + 1):
            gram = compact[index:index + size]
            if gram.strip():
                grams.append(gram)
    return grams


class _BM25Index:
    """BM25 kết hợp word tokens + character n-gram (3-4 ký tự), thuần Python."""

    def __init__(self, docs: Sequence[str]):
        self.doc_count = len(docs)
        self._token_tfs: List[Counter] = []
        self._ngram_tfs: List[Counter] = []
        self._token_lens: List[int] = []
        self._ngram_lens: List[int] = []
        token_df: Counter = Counter()
        ngram_df: Counter = Counter()

        for doc in docs:
            token_tf = Counter(_word_tokens(doc))
            ngram_tf = Counter(_char_ngrams(doc))
            self._token_tfs.append(token_tf)
            self._ngram_tfs.append(ngram_tf)
            self._token_lens.append(sum(token_tf.values()))
            self._ngram_lens.append(sum(ngram_tf.values()))
            token_df.update(token_tf.keys())
            ngram_df.update(ngram_tf.keys())

        self._token_idf = self._build_idf(token_df)
        self._ngram_idf = self._build_idf(ngram_df)
        self._avg_token_len = (
            sum(self._token_lens) / self.doc_count if self.doc_count else 0.0
        )
        self._avg_ngram_len = (
            sum(self._ngram_lens) / self.doc_count if self.doc_count else 0.0
        )

    def _build_idf(self, df: Counter) -> Dict[str, float]:
        total = self.doc_count
        return {
            term: math.log(1.0 + (total - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def _accumulate(
        self,
        query_terms: Counter,
        tfs_list: Sequence[Counter],
        lens: Sequence[int],
        idf: Dict[str, float],
        avg_len: float,
    ) -> List[float]:
        scores = [0.0] * self.doc_count
        if avg_len <= 0:
            return scores
        for term, query_tf in query_terms.items():
            term_idf = idf.get(term)
            if not term_idf:
                continue
            for index, tfs in enumerate(tfs_list):
                tf = tfs.get(term, 0)
                if not tf:
                    continue
                denom = tf + _BM25_K1 * (1.0 - _BM25_B + _BM25_B * (lens[index] / avg_len))
                scores[index] += (
                    query_tf * term_idf * (tf * (_BM25_K1 + 1.0)) / denom
                )
        return scores

    def score(self, query: str) -> List[float]:
        word_scores = self._accumulate(
            Counter(_word_tokens(query)),
            self._token_tfs,
            self._token_lens,
            self._token_idf,
            self._avg_token_len,
        )
        char_scores = self._accumulate(
            Counter(_char_ngrams(query)),
            self._ngram_tfs,
            self._ngram_lens,
            self._ngram_idf,
            self._avg_ngram_len,
        )
        return [
            _BM25_WORD_WEIGHT * word_score + _BM25_CHAR_WEIGHT * char_score
            for word_score, char_score in zip(word_scores, char_scores)
        ]


class _FastEmbedBackend:
    """Embedding CPU-only qua fastembed/ONNX (không dùng VRAM GPU)."""

    def __init__(self):
        import os

        from fastembed import TextEmbedding

        override = os.environ.get("FASTEMBED_MODEL", "").strip()
        candidates = ([override] if override else []) + list(_FASTEMBED_MODEL_CANDIDATES)
        try:
            supported = {
                str(item.get("model"))
                for item in TextEmbedding.list_supported_models()
                if isinstance(item, dict)
            }
        except Exception:
            supported = set()

        if supported:
            model_name = next((name for name in candidates if name in supported), None)
            if not model_name:
                raise ValueError(
                    "Không có model fastembed đa ngôn ngữ phù hợp trong phiên bản đang cài."
                )
        else:
            model_name = candidates[0]

        self.model_name = model_name
        self._use_e5_prefixes = "e5" in model_name.lower()
        kwargs: Dict[str, Any] = {
            "model_name": model_name,
            "cache_dir": str(_FASTEMBED_CACHE_DIR),
            "providers": ["CPUExecutionProvider"],
        }
        if os.environ.get("HF_HUB_OFFLINE", "").strip().lower() in {"1", "true", "yes"}:
            kwargs["local_files_only"] = True
        try:
            self._model = TextEmbedding(**kwargs)
        except TypeError:
            kwargs.pop("providers", None)
            kwargs.pop("local_files_only", None)
            self._model = TextEmbedding(**kwargs)

    def embed(self, texts: Sequence[str]):
        import numpy as np

        vectors = np.asarray(list(self._model.embed(list(texts))), dtype=np.float32)
        if vectors.ndim == 1:
            vectors = vectors.reshape(1, -1)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return vectors / norms

    def embed_passages(self, texts: Sequence[str]):
        prefix = "passage: " if self._use_e5_prefixes else ""
        return self.embed([f"{prefix}{text}" for text in texts])

    def embed_query(self, text: str):
        prefix = "query: " if self._use_e5_prefixes else ""
        return self.embed([f"{prefix}{text}"])[0]

    def embed_queries(self, texts: Sequence[str]):
        prefix = "query: " if self._use_e5_prefixes else ""
        return self.embed([f"{prefix}{text}" for text in texts])


def _load_fastembed_backend() -> Optional[_FastEmbedBackend]:
    try:
        return _FastEmbedBackend()
    except Exception:
        return None


class SemanticToolRetriever:
    """Lazy-load retriever chạy CPU, cache index/vector theo danh sách tool hiện tại."""

    def __init__(self):
        self._backend: Optional[_FastEmbedBackend] = None
        self._backend_checked = False
        self._fastembed_vectors: "OrderedDict[Tuple[Tuple[str, str], ...], Any]" = OrderedDict()
        self._bm25_indexes: "OrderedDict[Tuple[Tuple[str, str], ...], _BM25Index]" = OrderedDict()
        self._lock = threading.RLock()

    @property
    def backend_name(self) -> str:
        self._ensure_backend()
        return "fastembed" if self._backend is not None else "bm25_char_ngram"

    def _ensure_backend(self) -> None:
        if self._backend_checked:
            return
        with self._lock:
            if self._backend_checked:
                return
            self._backend = _load_fastembed_backend()
            self._backend_checked = True

    @staticmethod
    def _cache_key(tools: Sequence[Dict[str, Any]]) -> Tuple[Tuple[str, str], ...]:
        return tuple(
            (
                str((tool.get("function") or {}).get("name", "")),
                str((tool.get("function") or {}).get("description", "")),
            )
            for tool in tools
        )

    @staticmethod
    def _documents(tools: Sequence[Dict[str, Any]]) -> List[str]:
        docs = []
        for tool in tools:
            function = tool.get("function") or {}
            name = str(function.get("name", ""))
            description = str(function.get("description", ""))
            docs.append(f"{name}: {description}")
        return docs

    @staticmethod
    def _cache_set(cache: OrderedDict, key: Any, value: Any) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _CACHE_MAX_ENTRIES:
            cache.popitem(last=False)

    @staticmethod
    def _cache_get(cache: OrderedDict, key: Any) -> Any:
        value = cache.get(key)
        if value is not None:
            cache.move_to_end(key)
        return value

    def _rank_fastembed(
        self,
        key: Tuple[Tuple[str, str], ...],
        docs: Sequence[str],
        queries: Sequence[str],
    ) -> List[List[float]]:
        backend = self._backend
        if backend is None:
            raise RuntimeError("fastembed backend chưa sẵn sàng")
        with self._lock:
            vectors = self._cache_get(self._fastembed_vectors, key)
            if vectors is None:
                vectors = backend.embed_passages(docs)
                self._cache_set(self._fastembed_vectors, key, vectors)
            query_vectors = backend.embed_queries(queries)
            return (query_vectors @ vectors.T).tolist()

    def _rank_bm25(
        self,
        key: Tuple[Tuple[str, str], ...],
        docs: Sequence[str],
        query: str,
    ) -> List[float]:
        with self._lock:
            index = self._cache_get(self._bm25_indexes, key)
            if index is None:
                index = _BM25Index(docs)
                self._cache_set(self._bm25_indexes, key, index)
        return index.score(query)

    @staticmethod
    def _normalize_variant(scores: List[float], is_segment: bool) -> List[float]:
        max_score = max(scores) if scores else 0.0
        if max_score <= 0:
            return scores
        factor = (_MULTI_INTENT_SEGMENT_WEIGHT if is_segment else 1.0) / max_score
        return [score * factor for score in scores]

    def rank(self, tools: Sequence[Dict[str, Any]], query: str) -> List[float]:
        """Trả điểm phù hợp của từng tool theo query (cao hơn = phù hợp hơn)."""
        if not tools:
            return []
        variants = _query_variants(query)
        if not variants:
            return [0.0] * len(tools)
        key = self._cache_key(tools)
        docs = self._documents(tools)
        self._ensure_backend()
        if self._backend is not None:
            try:
                semantic_matrix = self._rank_fastembed(key, docs, variants)
            except Exception:
                # Offline/lỗi model: fallback mượt sang BM25 + char n-gram.
                self._backend = None
            else:
                per_variant: List[List[float]] = []
                for index, variant in enumerate(variants):
                    semantic_scores = semantic_matrix[index]
                    lexical_scores = self._rank_bm25(key, docs, variant)
                    max_lexical = max(lexical_scores) if lexical_scores else 0.0
                    if max_lexical > 0:
                        semantic_scores = [
                            semantic + _FASTEMBED_LEXICAL_WEIGHT * (lexical / max_lexical)
                            for semantic, lexical in zip(semantic_scores, lexical_scores)
                        ]
                    per_variant.append(
                        self._normalize_variant(semantic_scores, is_segment=index > 0)
                    )
                return [max(scores) for scores in zip(*per_variant)]

        per_variant = []
        for index, variant in enumerate(variants):
            lexical_scores = self._rank_bm25(key, docs, variant)
            per_variant.append(
                self._normalize_variant(lexical_scores, is_segment=index > 0)
            )
        return [max(scores) for scores in zip(*per_variant)]


_retriever: Optional[SemanticToolRetriever] = None
_retriever_lock = threading.Lock()


def _get_retriever() -> SemanticToolRetriever:
    global _retriever
    if _retriever is None:
        with _retriever_lock:
            if _retriever is None:
                _retriever = SemanticToolRetriever()
    return _retriever


def _reset_retriever() -> None:
    """Xóa cache/singleton (chủ yếu dùng cho test)."""
    global _retriever
    with _retriever_lock:
        _retriever = None


def _limit_tool_schemas(tools: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    if len(tools) <= _MAX_TOOL_SCHEMAS:
        return tools

    direct_answer = next(
        (tool for tool in tools if (tool.get("function") or {}).get("name") == "direct_answer"),
        None,
    )
    candidates = [tool for tool in tools if tool is not direct_answer]
    limit = _MAX_TOOL_SCHEMAS - (1 if direct_answer is not None else 0)

    selected: List[Dict[str, Any]]
    if not (query or "").strip():
        selected = candidates[:limit]
    else:
        retriever = _get_retriever()
        scores = retriever.rank(candidates, query)
        ranked = sorted(
            enumerate(candidates),
            key=lambda pair: (-scores[pair[0]], pair[0]),
        )
        selected = [tool for _, tool in ranked[:limit]]

    if direct_answer is not None:
        selected.append(direct_answer)
    return selected


def tools_for_query(query: str, device_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Hợp nhất:
    1) Toàn bộ device MCP tools của `device_id`.
    2) Các MCP server tools và server plugin tools.
    3) `direct_answer` để LLM có thể trả lời trực tiếp khi không cần gọi tool.
    """
    device_schemas = get_device_mcp_schemas(device_id)
    device_names = {s["function"]["name"] for s in device_schemas}

    mcp_schemas = [
        schema for schema in get_server_mcp_schemas()
        if schema["function"]["name"] not in device_names
    ]
    mcp_names = {s["function"]["name"] for s in mcp_schemas}
    server_schemas = [
        schema for schema in get_server_tool_schemas()
        if schema["function"]["name"] not in device_names
        and schema["function"]["name"] not in mcp_names
    ]

    merged = device_schemas + mcp_schemas + server_schemas
    merged.append(DIRECT_ANSWER_TOOL)
    return merged
