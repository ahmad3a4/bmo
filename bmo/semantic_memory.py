#!/usr/bin/env python3
"""
BMO Semantic Memory — free-form conversational recall via local embeddings.

Unlike BMOMemory (fixed-schema facts: name/age/likes/job/...) and
JournalManager (nightly mood check-ins), this captures arbitrary things said
in conversation and lets BMO answer "what did I say about X" by semantic
similarity, not just exact keyword or regex match.

Uses Ollama's local embedding models — already part of this project's
Groq+Ollama stack, so no new dependency — and works fully offline. If Ollama
or the embedding model isn't available, recall degrades to plain keyword
overlap instead of failing outright.
"""
import math
import re
import time
import threading

from bmo.alarm_phrases import fold
from bmo.paths import SEMANTIC_MEMORY_FILE as STORE_FILE
from bmo.storage import load_json, save_json
from bmo.log import get_log

log = get_log("SEMEM")

MAX_MEMORIES = 300

try:
    import ollama
    HAS_OLLAMA = True
except ImportError:
    HAS_OLLAMA = False


def _load():
    return load_json(STORE_FILE, [])


def _save(data):
    save_json(STORE_FILE, data)


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na  = math.sqrt(sum(x * x for x in a))
    nb  = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# Too common to say anything about the topic (fold()ed).
_COMMON = set("the a an of to in on at and or is was are my your i you it that this about for with do did me we "
              "في من علي عن مع شو ايش وش هو هي انا انت انتي هاد هاي هذا هذي هذه يلي اللي كان كانت لما بس كمان يا ما لا "
              "او اذا كل شي اشي عند عندي لي الي ال".split())
_ENDINGS = ("ها", "هم", "نا", "ات", "ين", "ون", "ي", "ك", "ه")


def _keywords(text):
    """The words that carry the topic, without what Arabic glues to them, so "الامتحان"
    finds "امتحاني" and "بالامتحان"."""
    out = set()
    for w in fold(text).split():
        if w in _COMMON or len(w) < 2:
            continue
        if re.match("[\u0621-\u064A]", w):
            for prefix in ("وال", "بال", "فال", "كال", "عال", "لل", "ال"):
                if w.startswith(prefix) and len(w) - len(prefix) >= 3:
                    w = w[len(prefix):]
                    break
            for ending in _ENDINGS:
                if w.endswith(ending) and len(w) - len(ending) >= 3:
                    w = w[:-len(ending)]
                    if len(ending) < 3 and ending not in ("ات", "ين", "ون") and len(w) > 3 and w.endswith("ت"):
                        w = w[:-1]                      # "سيارتي" is "سيارة" with a "my"
                    break
        elif len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        out.add(w)
    return out - _COMMON


class SemanticMemory:
    def __init__(self, embed_model="all-minilm", enabled=True, relevance_threshold=0.35):
        self.embed_model  = embed_model
        self.threshold    = relevance_threshold
        self.enabled      = enabled and HAS_OLLAMA
        self._memories    = _load()
        self._lock        = threading.Lock()
        self._warned      = False

        if enabled and not HAS_OLLAMA:
            log.warning("'ollama' package not installed — recall will use "
                        "plain keyword matching instead of semantic search.")
        else:
            log.info(f"Ready. {len(self._memories)} stored memories "
                     f"(model={embed_model}).")

    def _embed(self, text):
        if not self.enabled:
            return None
        try:
            resp = ollama.embed(model=self.embed_model, input=text)
            return list(resp.embeddings[0])
        except Exception as e:
            if not self._warned:
                log.warning(f"Embedding unavailable ({e}) — falling back to "
                            f"keyword search. Run: ollama pull {self.embed_model}")
                self._warned = True
            return None

    def remember(self, text, source="chat"):
        """Store a memory. Computes the embedding synchronously — use
        remember_async() from latency-sensitive call sites."""
        text = text.strip()
        if len(text) < 8:
            return
        entry = {"text": text, "source": source, "ts": time.time(),
                 "embedding": self._embed(text)}
        with self._lock:
            self._memories.append(entry)
            self._memories = self._memories[-MAX_MEMORIES:]
            _save(self._memories)

    def remember_async(self, text, source="chat"):
        threading.Thread(target=self.remember, args=(text, source), daemon=True).start()

    def recall(self, query, top_k=5):
        """Most relevant stored memory texts for `query`, best first. Falls
        back to keyword overlap if embeddings aren't available."""
        with self._lock:
            memories = list(self._memories)
        if not memories:
            return []

        q_emb = self._embed(query)
        if q_emb is not None:
            scored = [(_cosine(q_emb, m["embedding"]), m) for m in memories if m.get("embedding")]
            scored.sort(key=lambda x: x[0], reverse=True)
            if scored:
                return [m["text"] for score, m in scored[:top_k] if score >= self.threshold]

        q_words = _keywords(query)
        scored = [(len(q_words & _keywords(m["text"])), m) for m in memories]
        scored = [(s, m) for s, m in scored if s > 0]
        scored.sort(key=lambda x: x[0], reverse=True)
        return [m["text"] for _, m in scored[:top_k]]

    def forget_all(self):
        with self._lock:
            self._memories = []
            _save(self._memories)
