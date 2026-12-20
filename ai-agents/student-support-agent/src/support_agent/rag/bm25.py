"""Okapi BM25 keyword scoring. See SPEC-05."""

from __future__ import annotations

import math
from collections import Counter

from support_agent.rag.text import tokenize


class BM25Index:
    """Score documents against a query with Okapi BM25.

    Use `support_agent.rag.text.tokenize` for both documents and queries.
    """

    def __init__(self, documents: list[str], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._doc_freqs: list[Counter[str]] = [Counter(tokenize(doc)) for doc in documents]
        self._doc_lens: list[int] = [sum(tf.values()) for tf in self._doc_freqs]
        self._n = len(documents)
        self._avg_len = (sum(self._doc_lens) / self._n) if self._n else 0.0

        df: Counter[str] = Counter()
        for tf in self._doc_freqs:
            for term in tf:
                df[term] += 1
        self._idf: dict[str, float] = {
            term: math.log(1.0 + (self._n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def scores(self, query: str) -> list[float]:
        """Return one score per document, in the order the documents were given."""
        if not self._n or self._avg_len == 0.0:
            return [0.0] * self._n
        query_terms = tokenize(query)
        if not query_terms:
            return [0.0] * self._n

        results: list[float] = []
        for tf_map, doc_len in zip(self._doc_freqs, self._doc_lens, strict=True):
            if doc_len == 0:
                results.append(0.0)
                continue
            norm = self.k1 * (1.0 - self.b + self.b * doc_len / self._avg_len)
            score = 0.0
            for term in query_terms:
                idf = self._idf.get(term)
                if idf is None:
                    continue
                tf = tf_map.get(term, 0)
                if tf > 0:
                    score += idf * tf * (self.k1 + 1.0) / (tf + norm)
            results.append(score)
        return results
