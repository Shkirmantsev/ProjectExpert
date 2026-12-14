"""Qualify managed GGUF document workers only when there is work to distribute."""
from __future__ import annotations

from collections import OrderedDict
import logging
import os
from urllib.parse import urlsplit

from pi_platform.core.inference.benchmark import BENCHMARK_TEXTS
from pi_platform.ports.retrieval.embedding_model import (
    EmbeddingModelError, EmbeddingModelPort, EmbeddingRequest, EmbeddingRole,
)

from .llama_cpp_embedding_model import LlamaCppEmbeddingModel
from .multi_endpoint_embedding_model import (
    EmbeddingEndpoint, MultiEndpointEmbeddingModel, _check_cancellation, _vectors,
    _verify_identity, benchmark_document_endpoints,
)

_LOG = logging.getLogger(__name__)
_DEVICES = ('cpu', 'cuda', 'vulkan')
_BATCH_SIZE = 32
# Enough documents for all three routes to receive a batch in every trial.
_MIN_DOCUMENTS = _BATCH_SIZE * (len(_DEVICES) - 1) + 1
_CORPUS_DOCUMENTS = _BATCH_SIZE * len(_DEVICES) * 2
# Cold measurements have a fixed cost; small deltas use the proven primary.
_MIN_UNCACHED_FOR_AUTOTUNE = 1024
_MIN_TRIAL_SECONDS = 5
_ADMISSION_CACHE = OrderedDict()
_DOCUMENTS = tuple(
    EmbeddingRequest(
        f"Section {i + 1}. " + (BENCHMARK_TEXTS[i % len(BENCHMARK_TEXTS)] + ". ") * (1 + i % 9),
        EmbeddingRole.DOCUMENT,
    )
    for i in range(_CORPUS_DOCUMENTS)
)
_QUERIES = tuple(EmbeddingRequest(text, EmbeddingRole.QUERY) for text in BENCHMARK_TEXTS)


def _worker(backend, route, primary):
    if route == 'primary':
        if os.environ.get('PI_INFERENCE_BACKEND') != backend:
            raise ValueError('primary backend does not match the document topology')
        return primary
    parsed = urlsplit(route)
    # This boundary consumes launcher-owned configuration only. Container workers
    # are named exactly; Windows native workers use verified private IPv4 routes.
    expected = f'embedding-{backend}'
    key_file = '/models/llama-api-key'
    if parsed.hostname != expected:
        from pi_platform.deployment.native_route import _private_address
        if backend == 'cpu' or not _private_address(parsed.hostname or ''):
            raise ValueError('unexpected managed document worker host')
        key_file = ('/accelerator/pool-vulkan/llama-api-key'
                    if backend == 'vulkan' and os.environ.get('PI_EMBED_POOL_VULKAN_MAIN_KEY') != '1'
                    else '/accelerator/llama-api-key')
    if (parsed.scheme != 'http' or not parsed.port or parsed.path not in ('', '/')
            or parsed.username is not None or parsed.query or parsed.fragment):
        raise ValueError('invalid managed document worker URL')
    return LlamaCppEmbeddingModel(device=backend, endpoint=route, key_file=key_file,
                                  timeout=min(primary.timeout, 20))


def configured_document_model(primary, *, on_status=None):
    """Reuse the normal model for every topology except a launcher-owned pool."""
    plan = os.environ.get('PI_EMBED_POOL_PLAN', '')
    routes = tuple((backend, os.environ.get(f'PI_EMBED_POOL_{backend.upper()}', '')) for backend in _DEVICES)
    routes = tuple((backend, route) for backend, route in routes if route)
    addresses = tuple(route for _, route in routes)
    if (not isinstance(primary, LlamaCppEmbeddingModel) or not plan or len(routes) < 2
            or os.environ.get('PI_EMBED_BATCHING', '1') != '1'):
        return primary
    if len(set(addresses)) != len(routes) or addresses.count('primary') != 1:
        return primary
    try:
        # Keep the qualified primary first, then the fastest available workers
        # can claim additional batches as they finish.
        route_order = sorted(routes, key=lambda item: item[1] != 'primary')
        endpoints = []
        for backend, route in route_order:
            model = _worker(backend, route, primary)
            identity = f'{plan}:{backend}:{route}'
            endpoints.append(EmbeddingEndpoint(
                backend, model, identity, primary.runtime_alias, (backend,),
                lambda m=model, i=identity: (i, m.capabilities(refresh=True)['model_id']),
            ))
    except (ValueError, EmbeddingModelError):
        _LOG.warning('Managed document pool configuration is invalid; retaining the primary')
        return primary
    return ManagedDocumentPool(primary, tuple(endpoints), on_status=on_status)


class ManagedDocumentPool(EmbeddingModelPort):
    """The retrieval primary remains independent of optional document workers."""

    def __init__(self, primary, endpoints, *, on_status=None):
        self.primary = primary
        self.endpoints = endpoints
        self.on_status = on_status
        self.dispatcher = None
        self.worker = None
        self.attempted = False
        self.uncached = 0
        self._text_inputs = {}
        self.status = {'state': 'waiting', 'devices': []}

    @property
    def document_work_window(self):
        return _BATCH_SIZE * len(self.endpoints) * 2

    def _report(self, state, devices=(), reason=''):
        status = {'state': state, 'devices': list(devices), 'reason': reason}
        counts = self._text_inputs.copy()
        if self.dispatcher is not None:
            for name, count in self.dispatcher.completed_text_inputs.items():
                counts[name] = counts.get(name, 0) + count
        status['completed_text_inputs'] = counts
        if status != self.status:
            self.status = status
            if self.on_status is not None:
                self.on_status(status)

    def measure(self, *, cancellation=None):
        observations = {}
        names, evidence = benchmark_document_endpoints(
            self.endpoints, _DOCUMENTS, _QUERIES, batch_size=_BATCH_SIZE,
            select_fastest=True, min_trial_seconds=_MIN_TRIAL_SECONDS, measurements=observations,
            cancellation=cancellation,
        )
        return names, evidence, {
            'selected': list(names),
            'minimum_trial_seconds': _MIN_TRIAL_SECONDS,
            'documents_per_corpus': len(_DOCUMENTS),
            **observations,
        }

    def _qualify(self, cancellation):
        self.attempted = True
        self._report('calibrating')
        key = tuple(endpoint.signature() for endpoint in self.endpoints)
        try:
            # Reuse completed measurements for the same topology. If any
            # configured route was absent, the next job must test it again.
            cached = _ADMISSION_CACHE.get(key)
            if cached is None:
                names, evidence, report = self.measure(cancellation=cancellation)
                cached = names, evidence
                if len(report.get('standalone_per_second', {})) == len(self.endpoints):
                    _ADMISSION_CACHE[key] = cached
                    _ADMISSION_CACHE.move_to_end(key)
                    if len(_ADMISSION_CACHE) > 8:
                        _ADMISSION_CACHE.popitem(last=False)
            names, evidence = cached
            selected = tuple(endpoint for endpoint in self.endpoints if endpoint.name in names)
            if evidence is not None:
                self.dispatcher = MultiEndpointEmbeddingModel(
                    selected, evidence, batch_size=_BATCH_SIZE, max_retries=len(selected) - 1,
                    enabled=True, on_failure=self._worker_failed, on_result=self._worker_completed,
                    emergency=self.endpoints[0] if self.endpoints[0] not in selected else None,
                )
            elif selected[0].model is not self.primary:
                _verify_identity(selected[0], self.primary.profile().identity())
                self.worker = selected[0]
            self._report('qualified' if evidence or self.worker else 'fallback',
                         reason='' if evidence or self.worker else 'No compatible route beat the primary')
        except (EmbeddingModelError, ValueError) as exc:
            _ADMISSION_CACHE.pop(key, None)
            self._report('fallback', reason=str(exc))
            _LOG.info('Managed document pool retained the primary: %s', exc)

    def _worker_failed(self, backend):
        # A new indexing operation will qualify the topology again.
        _ADMISSION_CACHE.pop(tuple(endpoint.signature() for endpoint in self.endpoints), None)
        self._report('degraded', self.dispatcher.completed_workers,
                     f'{backend.upper()} did not complete a batch')

    def _worker_completed(self, devices):
        state = 'degraded' if self.dispatcher.failed_workers else 'active'
        self._report(state, devices, self.status.get('reason', ''))

    def _record_inputs(self, name, count):
        self._text_inputs[name] = self._text_inputs.get(name, 0) + count
        self._report(self.status['state'], self.status['devices'], self.status.get('reason', ''))

    def _primary_batch(self, requests, cancellation):
        embed = getattr(self.primary, 'embed_document_requests', None)
        if embed is not None:
            return embed(requests, cancellation=cancellation)
        return self.primary.embed_requests(requests)

    def embed_requests(self, requests):
        return self.embed_document_requests(requests)

    def embed_document_requests(self, requests, *, cancellation=None):
        _check_cancellation(cancellation)
        requests = list(requests)
        # The indexer deliberately interleaves images and text. Qualify and
        # dispatch the text subset even when media is present in every window.
        if requests and all(request.role == EmbeddingRole.DOCUMENT for request in requests):
            media = [i for i, request in enumerate(requests)
                     if request.image_path or request.audio_path or request.video_path]
            if 0 < len(media) < len(requests):
                media_set = set(media)
                text = [i for i in range(len(requests)) if i not in media_set]
                output = [None] * len(requests)
                for positions in (text, media):
                    vectors = self.embed_document_requests([requests[i] for i in positions], cancellation=cancellation)
                    for index, vector in zip(positions, vectors, strict=True):
                        output[index] = vector
                return output
        text_only = all(request.role == EmbeddingRole.DOCUMENT and not (
            request.image_path or request.audio_path or request.video_path
        ) for request in requests)
        if not text_only or (len(requests) <= _BATCH_SIZE and self.dispatcher is None and self.worker is None):
            if text_only:
                self.uncached += len(requests)
            vectors = self._primary_batch(requests, cancellation)
            if text_only and requests:
                self._record_inputs(self.endpoints[0].name, len(requests))
            return vectors
        self.uncached += len(requests)
        if (not self.attempted and len(requests) >= _MIN_DOCUMENTS and
                (self.uncached >= _MIN_UNCACHED_FOR_AUTOTUNE or
                 tuple(endpoint.signature() for endpoint in self.endpoints) in _ADMISSION_CACHE)):
            self._qualify(cancellation)
        if self.dispatcher is not None:
            vectors = self.dispatcher.embed_requests(requests, cancellation=cancellation)
            self._worker_completed(self.dispatcher.completed_workers)
            return vectors
        if self.worker is not None:
            try:
                vectors = _vectors(self.worker, requests, self.primary.profile(), cancellation)
            except EmbeddingModelError:
                _ADMISSION_CACHE.pop(tuple(endpoint.signature() for endpoint in self.endpoints), None)
                self.worker = None
                self._report('fallback', reason='The selected document worker could not complete a valid batch')
            else:
                self._report('single', (self.worker.name,))
                self._record_inputs(self.worker.name, len(requests))
                return vectors
        _check_cancellation(cancellation)
        vectors = self._primary_batch(requests, cancellation)
        self._record_inputs(self.endpoints[0].name, len(requests))
        return vectors

    def embed_request(self, request):
        return self.primary.embed_request(request)

    def embed(self, text):
        return self.primary.embed(text)

    def embed_batch(self, texts):
        return self.embed_requests(EmbeddingRequest(text, EmbeddingRole.DOCUMENT) for text in texts)

    def profile(self):
        return self.primary.profile()

    def dimension(self):
        return self.primary.dimension()

    def model_version(self):
        return self.primary.model_version()

    def license_id(self):
        return self.primary.license_id()

    def stats(self):
        return self.primary.stats()
