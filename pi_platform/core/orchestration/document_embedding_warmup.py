"""Bounded overlap of committed regular-source parsing and durable vectors."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from threading import Lock

from pi_platform.core.retrieval.semantic_index_service import ActiveChunk


class DocumentEmbeddingWarmup:
    def __init__(self, cache, semantic, cancellation, *, portable_chunks=()):
        self.cache = cache
        self.semantic = semantic
        self.batch_limit = max(32, getattr(semantic, 'document_work_window', 32))
        self.cancellation = cancellation
        self.portable_chunks = portable_chunks
        self.batch = []
        self.lock = Lock()
        self.pending = deque()
        self.persisted = 0
        self.started = False
        self.finished = False

    def __enter__(self):
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='document-embeddings')
        return self

    def accept(self, report, *, project=None):
        if not report.ok or any(stage.stage == "parse" and stage.cache_hit for stage in report.stages):
            return
        chunks = {}
        # The final candidate applies the same precedence over raw and
        # contextual versions. Media projections are finalized later.
        for raw in self.cache.source_payloads(report.source_id):
            value = json.loads(raw)
            body = value.get('chunk', value)
            cid = body.get('id')
            if not cid or cid in self.portable_chunks or not body.get('rawText'):
                continue
            meta = body.get('metadata', {})
            contextual = meta.get('extensions', {}).get('retrieval_text')
            if cid not in chunks or contextual:
                text = contextual or body.get('contextualText') or body['rawText']
                digest = hashlib.sha256(text.encode()).hexdigest()
                chunks[cid] = (ActiveChunk(cid, body.get('contentHash', digest), text, digest, meta), body)
        for chunk, body in chunks.values():
            prepared = chunk if project is None else project(chunk, body)
            if prepared is None:
                continue
            completed = None
            with self.lock:
                if self.cancellation.is_cancelled():
                    break
                self.batch.append(prepared)
                if len(self.batch) == self.batch_limit or not self.started:
                    completed = self._submit_locked()
            if completed is not None:
                self._await(completed)

    def _submit_locked(self):
        if not self.batch:
            return None
        self.started = True
        completed = self.pending.popleft() if len(self.pending) == 2 else None
        batch = self.batch
        self.batch = []
        self.pending.append(self.worker.submit(self.semantic.warm_document_vectors, batch, cancellation=self.cancellation))
        return completed

    def _await(self, future):
        try:
            count = future.result()
        except BaseException:
            self.cancellation.cancel()
            raise
        with self.lock:
            self.persisted += count

    def finish(self):
        with self.lock:
            completed = self._submit_locked()
            remaining = list(self.pending)
            self.pending.clear()
        if completed is not None:
            self._await(completed)
        for future in remaining:
            self._await(future)
        self.finished = True

    def __exit__(self, exc_type, *_):
        cancelled = exc_type is not None or not self.finished
        if cancelled:
            self.cancellation.cancel()
        self.worker.shutdown(wait=True, cancel_futures=cancelled)
