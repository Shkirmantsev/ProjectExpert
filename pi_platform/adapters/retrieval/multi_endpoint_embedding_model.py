"""Explicit, opt-in document embedding dispatcher for pre-authorized endpoints.

No URLs, credentials or endpoints are discovered here. Identity probes and
representative workloads belong to the caller. Tests of this adapter establish
scheduler correctness, never hardware performance or production quality.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
import time
from typing import Callable, Mapping, Sequence

from pi_platform.ports.retrieval.embedding_model import (
    EmbeddingEndpointError, EmbeddingInputError, EmbeddingModelError, EmbeddingModelPort, EmbeddingRequest, EmbeddingRole,
)


@dataclass(frozen=True)
class EmbeddingEndpoint:
    name: str
    model: EmbeddingModelPort
    runtime_identity: str
    model_identity: str
    physical_devices: tuple[str, ...]
    # Must inspect the authorized endpoint, not return an assumed identity.
    # Underlying port transports/probes must have their own bounded deadlines.
    identity_probe: Callable[[], tuple[str, str]]

    def signature(self):
        return (self.name, self.runtime_identity, self.model_identity, self.physical_devices)


@dataclass(frozen=True)
class EndpointParityEvidence:
    endpoint_name: str
    minimum_cosine: float
    maximum_absolute_difference: float
    baseline_topk: tuple[tuple[str, ...], ...]
    candidate_topk: tuple[tuple[str, ...], ...]

    def passes(self):
        return (math.isfinite(self.minimum_cosine) and 0.999 <= self.minimum_cosine <= 1.000001
                and math.isfinite(self.maximum_absolute_difference)
                and 0 <= self.maximum_absolute_difference <= 0.01
                and len(self.baseline_topk) >= 2
                and all(row for row in self.baseline_topk)
                and self.baseline_topk == self.candidate_topk)


@dataclass(frozen=True)
class MultiEndpointEvidence:
    endpoint_signatures: tuple[tuple, ...]
    profile_hash: str
    workload_identity: str
    standalone_per_second: Mapping[str, tuple[float, ...]]
    combined_per_second: tuple[float, ...]
    parity: tuple[EndpointParityEvidence, ...]
    stage: str = 'document_embedding'
    batch_size: int = 32
    combined_topk: tuple[tuple[str, ...], ...] = ()
    adaptive_batches: bool = False


def _checked_endpoints(endpoints):
    endpoints=tuple(endpoints)
    if len(endpoints) < 2:
        raise EmbeddingModelError('multiendpoint dispatch requires at least two explicit endpoints')
    names=set()
    devices=set()
    models=set()
    profile=endpoints[0].model.profile()
    model_identity=endpoints[0].model_identity
    for endpoint in endpoints:
        if (not endpoint.name or endpoint.name in names or id(endpoint.model) in models
            or not endpoint.runtime_identity or not endpoint.model_identity
            or endpoint.model_identity != model_identity
            or endpoint.model.profile().identity() != profile.identity()
            or endpoint.model.dimension() != profile.output_dimension
            or endpoint.model.license_id() != endpoints[0].model.license_id()
            or not endpoint.physical_devices or any(not device for device in endpoint.physical_devices)
            or len(set(endpoint.physical_devices)) != len(endpoint.physical_devices)
            or devices.intersection(endpoint.physical_devices)):
            raise EmbeddingModelError('incompatible endpoint identities, profiles or duplicate physical devices')
        names.add(endpoint.name)
        models.add(id(endpoint.model))
        devices.update(endpoint.physical_devices)
    return endpoints, profile


def _verify_identity(endpoint, profile_hash):
    try:
        identity=endpoint.identity_probe()
    except EmbeddingEndpointError:
        raise
    except Exception as exc:
        raise EmbeddingModelError(f'endpoint {endpoint.name!r} identity could not be verified') from exc
    if (identity != (endpoint.runtime_identity, endpoint.model_identity)
        or endpoint.model.profile().identity() != profile_hash):
        raise EmbeddingModelError(f'endpoint {endpoint.name!r} identity changed; dispatch refused')


def _vectors(endpoint, requests, profile, cancellation=None):
    _verify_identity(endpoint, profile.identity())
    _check_cancellation(cancellation)
    embed = getattr(endpoint.model, 'embed_document_requests', None)
    output = (embed(requests, cancellation=cancellation) if cancellation is not None and embed
              else endpoint.model.embed_requests(requests))
    # Recheck after completion so a supervised runtime replacement cannot make
    # otherwise plausible vectors authoritative under a stale identity.
    _verify_identity(endpoint, profile.identity())
    if len(output) != len(requests):
        raise EmbeddingModelError(f'endpoint {endpoint.name!r} returned incompatible cardinality')
    checked=[]
    for vector in output:
        if (len(vector) != profile.output_dimension
            or any(isinstance(value, bool) or not isinstance(value, (int, float))
                   or not math.isfinite(value) for value in vector)):
            raise EmbeddingModelError(f'endpoint {endpoint.name!r} returned invalid vectors')
        norm=sum(value*value for value in vector)
        if not math.isfinite(norm) or norm <= 0 or (profile.normalization == 'l2' and abs(norm-1) > 0.02):
            raise EmbeddingModelError(f'endpoint {endpoint.name!r} returned invalid normalization')
        checked.append(list(vector))
    return checked


def _initial_rates(endpoints, standalone):
    return [sum(standalone[endpoint.name]) / len(standalone[endpoint.name]) for endpoint in endpoints]


def _timed_vectors(endpoint, requests, profile, cancellation=None):
    started = time.perf_counter()
    vectors = _vectors(endpoint, requests, profile, cancellation)
    return vectors, time.perf_counter() - started


def _dispatch(endpoints, requests, profile, batch_size, max_retries, *,
              failed=None, on_failure=None, on_result=None, emergency=None, rates=None,
              cancellation=None):
    pending=deque()
    position=0
    output=[None]*len(requests)
    healthy=set(range(len(endpoints))) - set(failed or ())
    inflight={}
    # At most one batch per endpoint is in flight. This bounds submission memory
    # and avoids concurrently mutating one non-thread-safe model binding.
    with ThreadPoolExecutor(max_workers=len(endpoints), thread_name_prefix='embedding-endpoint') as pool:
        while pending or inflight or position < len(requests):
            _check_cancellation(cancellation)
            busy={item[0] for item in inflight.values()}
            free = sorted(healthy-busy, key=lambda index: (-(rates[index] if rates else 0), index))
            fastest = max((rates[index] for index in healthy), default=1) if rates else 1
            for index in free:
                if pending:
                    offset, group, attempts=pending.popleft()
                elif position < len(requests):
                    offset, attempts=position, 0
                    size = max(1, round(batch_size * rates[index] / fastest)) if rates else batch_size
                    group=requests[offset:offset+size]
                    position += len(group)
                else:
                    break
                operation = _timed_vectors if rates else _vectors
                future=pool.submit(operation, endpoints[index], group, profile, cancellation)
                inflight[future]=(index,offset,group,attempts)
            if not inflight:
                if emergency is not None:
                    pending.extend((offset,requests[offset:offset+batch_size],0)
                                   for offset in range(position,len(requests),batch_size))
                    for offset, group, _ in pending:
                        _check_cancellation(cancellation)
                        output[offset:offset+len(group)]=_vectors(emergency, group, profile, cancellation)
                        if on_result is not None:
                            on_result(emergency.name, len(group))
                    return output
                reason, retryable, probe = min((failed or {}).values(),
                    key=lambda error: error[1], default=('unavailable', True, None))
                raise EmbeddingEndpointError('no compatible healthy endpoint remains for pending embeddings',
                                             reason=reason, retryable=retryable, recovery_probe=probe)
            done,_=wait(inflight,return_when=FIRST_COMPLETED)
            for future in done:
                index,offset,group,attempts=inflight.pop(future)
                try:
                    vectors=future.result()
                except EmbeddingInputError:
                    raise
                except Exception as exc:
                    _check_cancellation(cancellation)
                    healthy.discard(index)
                    if failed is not None:
                        failed[index] = (exc.reason, exc.retryable, exc.recovery_probe) if isinstance(
                            exc, EmbeddingEndpointError) else ('unavailable', True, None)
                    if on_failure is not None:
                        on_failure(endpoints[index].name)
                    # The retry budget applies to selected workers. The primary
                    # emergency route can take over once none of them remain.
                    if isinstance(exc, EmbeddingEndpointError) and not exc.retryable:
                        raise
                    if attempts >= max_retries and (emergency is None or healthy):
                        if isinstance(exc, EmbeddingEndpointError):
                            raise EmbeddingEndpointError('embedding endpoint retry budget exhausted',
                                                         reason=exc.reason, retryable=exc.retryable,
                                                         recovery_probe=exc.recovery_probe) from exc
                        raise EmbeddingEndpointError('embedding endpoint retry budget exhausted') from exc
                    pending.appendleft((offset,group,attempts+1))
                else:
                    if rates:
                        vectors, elapsed = vectors
                        if elapsed > 0:
                            # Singleton timings are noisier, but still let a
                            # throttled worker recover to larger batches.
                            weight = 0.25 if len(group) > 1 else 0.0625
                            rates[index] += weight * (len(group) / elapsed - rates[index])
                    output[offset:offset+len(group)]=vectors
                    if on_result is not None:
                        on_result(endpoints[index].name, len(group))
    return output


def _check_cancellation(cancellation):
    if cancellation is not None and cancellation.is_cancelled():
        from concurrent.futures import CancelledError
        raise CancelledError()


def _text_requests(requests, *, role=None):
    for request in requests:
        if (request.image_path or request.audio_path or request.video_path
            or (role is not None and request.role != role)):
            raise EmbeddingModelError('multiendpoint evidence supports text document workloads only')


class MultiEndpointEmbeddingModel(EmbeddingModelPort):
    """Mix document vectors only after explicit compatible measured evidence."""
    def __init__(self, endpoints, evidence: MultiEndpointEvidence, *, batch_size=32,
                 max_retries=1, enabled=None, on_failure=None, on_result=None, emergency=None):
        if enabled is None:
            enabled=os.environ.get('PI_EMBED_MULTI_BACKEND','0') == '1'
        if not enabled:
            raise EmbeddingModelError('multiendpoint embedding is disabled pending hardware acceptance')
        if not 1 <= batch_size <= 64 or not 0 <= max_retries < len(endpoints):
            raise ValueError('invalid multiendpoint batch or retry limits')
        self._endpoints,self._profile=_checked_endpoints(endpoints)
        if (evidence.stage != 'document_embedding' or evidence.batch_size != batch_size or not evidence.workload_identity
            or evidence.profile_hash != self._profile.identity()
            or tuple(endpoint.signature() for endpoint in self._endpoints) != evidence.endpoint_signatures):
            raise EmbeddingModelError('incompatible document workload or endpoint evidence identity')
        parity={item.endpoint_name:item for item in evidence.parity}
        if any(endpoint.name not in parity or not parity[endpoint.name].passes() for endpoint in self._endpoints):
            raise EmbeddingModelError('numerical and representative top-k parity evidence is required')
        if any(parity[endpoint.name].baseline_topk != evidence.combined_topk for endpoint in self._endpoints):
            raise EmbeddingModelError('combined representative top-k parity evidence is required')
        standalone=[]
        for endpoint in self._endpoints:
            values=evidence.standalone_per_second.get(endpoint.name,())
            if not self._valid_samples(values):
                raise EmbeddingModelError('repeated standalone throughput evidence is required')
            standalone.append(sum(values)/len(values))
            _verify_identity(endpoint,self._profile.identity())
        combined=evidence.combined_per_second
        if (not self._valid_samples(combined)
            or min(combined) <= max(max(values) for values in evidence.standalone_per_second.values())):
            raise EmbeddingModelError('measured combined throughput must exceed the fastest standalone endpoint')
        self._batch_size=batch_size
        self._max_retries=max_retries
        self._failed={}
        self._completed=set()
        self.completed_text_inputs = {}
        self._on_failure=on_failure
        self._on_result=on_result
        self._emergency=emergency
        self._rates = (_initial_rates(self._endpoints, evidence.standalone_per_second)
                       if evidence.adaptive_batches else None)

    @property
    def failed_workers(self):
        return tuple(self._endpoints[i].name for i in sorted(self._failed))

    @property
    def completed_workers(self):
        workers = tuple(endpoint.name for i, endpoint in enumerate(self._endpoints)
                        if i not in self._failed and endpoint.name in self._completed)
        if self._emergency is not None and self._emergency.name in self._completed:
            return (*workers, self._emergency.name)
        return workers

    def _record_completion(self, name, count):
        self.completed_text_inputs[name] = self.completed_text_inputs.get(name, 0) + count
        if name not in self._completed:
            self._completed.add(name)
            if self._on_result is not None:
                self._on_result(self.completed_workers)

    @staticmethod
    def _valid_samples(values):
        return len(values) >= 3 and all(isinstance(value,(int,float)) and not isinstance(value,bool)
                                       and math.isfinite(value) and value > 0 for value in values)

    @property
    def document_work_window(self):
        return min(512, 2 * self._batch_size * len(self._endpoints))

    def embed_requests(self, requests, *, cancellation=None):
        requests=list(requests)
        if not requests:
            return []
        if any(request.role != EmbeddingRole.DOCUMENT for request in requests):
            # Document throughput evidence cannot authorize query scheduling.
            return _vectors(self._endpoints[0],requests,self._profile)
        text_positions = [i for i, request in enumerate(requests)
                          if not (request.image_path or request.audio_path or request.video_path)]
        text_results = _dispatch(self._endpoints, [requests[i] for i in text_positions],
                                 self._profile, self._batch_size, self._max_retries,
                                 failed=self._failed, on_failure=self._on_failure,
                                 on_result=self._record_completion, emergency=self._emergency,
                                 rates=self._rates, cancellation=cancellation)
        by_position = dict(zip(text_positions, text_results, strict=True))
        # Text qualification does not authorize media dispatch to pool workers.
        primary = self._endpoints[0]
        media = [i for i in range(len(requests)) if i not in by_position]
        width = 2 if getattr(primary.model, 'media_slots', 1) == 2 else 1
        for offset in range(0, len(media), width):
            _check_cancellation(cancellation)
            positions = media[offset:offset + width]
            vectors = _vectors(primary, [requests[i] for i in positions], self._profile)
            by_position.update(zip(positions, vectors, strict=True))
        return [by_position[i] for i in range(len(requests))]

    def embed_request(self, request):
        return self.embed_requests([request])[0]

    def embed(self, text):
        return self.embed_request(EmbeddingRequest(text,EmbeddingRole.DOCUMENT))

    def embed_batch(self, texts):
        return self.embed_requests([EmbeddingRequest(text,EmbeddingRole.DOCUMENT) for text in texts])

    def profile(self):
        return self._profile

    def dimension(self):
        return self._profile.output_dimension

    def model_version(self):
        return self._profile.identity()

    def license_id(self):
        return self._endpoints[0].model.license_id()

    def stats(self):
        return {'endpoints':len(self._endpoints),'batch_size':self._batch_size}


def benchmark_document_endpoints(endpoints, documents: Sequence[EmbeddingRequest],
                                 queries: Sequence[EmbeddingRequest], *, top_k=3,
                                 repetitions=3, batch_size=32, clock=time.perf_counter,
                                 select_fastest=False, min_trial_seconds=0, measurements=None,
                                 cancellation=None):
    """Measure an explicitly supplied representative text corpus on real ports.

    No source text/vectors leave this call. The returned identity hashes the
    exact role/task/title/text workload. Throughput is actual completed corpus
    work/sec, including adapter request shaping and vector validation. Callers
    own representative corpus selection and external relevance acceptance.
    """
    endpoints,profile=_checked_endpoints(endpoints)
    documents,queries=tuple(documents),tuple(queries)
    if len(documents) < max(2,batch_size*(len(endpoints)-1)+1) or len(queries) < 2 or repetitions < 3 or not 1 <= batch_size <= 64 or top_k < 1:
        raise ValueError('representative documents/queries and at least three repetitions are required')
    _text_requests(documents,role=EmbeddingRole.DOCUMENT)
    _text_requests(queries,role=EmbeddingRole.QUERY)
    identity=hashlib.sha256(json.dumps({'documents':[asdict(item) for item in documents],
        'queries':[asdict(item) for item in queries], 'top_k':top_k,'batch_size':batch_size,
        'version':'document-endpoint-benchmark/v1'},sort_keys=True).encode()).hexdigest()
    def embed(endpoint, requests):
        output=[]
        for offset in range(0,len(requests),batch_size):
            _check_cancellation(cancellation)
            output.extend(_vectors(endpoint,requests[offset:offset+batch_size],profile))
        return output
    def normalized(vector):
        norm=math.sqrt(sum(value*value for value in vector))
        return [value/norm for value in vector]
    def ranking(doc_vectors, query_vectors):
        return tuple(tuple(str(index) for index in sorted(range(len(doc_vectors)),
            key=lambda index:(-sum(a*b for a,b in zip(query,doc_vectors[index])),index))[:top_k])
            for query in query_vectors)
    baseline_docs=[normalized(vector) for vector in embed(endpoints[0],documents)]
    baseline_queries=[normalized(vector) for vector in embed(endpoints[0],queries)]
    baseline=baseline_docs+baseline_queries
    baseline_topk=ranking(baseline_docs,baseline_queries)
    parity={endpoints[0].name: EndpointParityEvidence(
        endpoints[0].name, 1., 0., baseline_topk, baseline_topk,
    )}
    compatible=[endpoints[0]]
    for endpoint in endpoints[1:]:
        try:
            docs=[normalized(vector) for vector in embed(endpoint,documents)]
            query_vectors=[normalized(vector) for vector in embed(endpoint,queries)]
        except EmbeddingModelError:
            if select_fastest:
                continue
            raise
        candidate=docs+query_vectors
        item=EndpointParityEvidence(endpoint.name,
            min(sum(a*b for a,b in zip(left,right)) for left,right in zip(baseline,candidate)),
            max(abs(a-b) for left,right in zip(baseline,candidate) for a,b in zip(left,right)),
            baseline_topk,ranking(docs,baseline_queries))
        if not item.passes():
            if select_fastest:
                continue
            raise EmbeddingModelError('representative document numerical or top-k parity failed')
        parity[endpoint.name]=item
        compatible.append(endpoint)
    if select_fastest and len(compatible) == 1:
        return (endpoints[0].name,), None
    def rate(operation):
        started=clock()
        completed=0
        previous_elapsed=0.
        # Bound custom clocks too. Reject incomplete trials instead of using
        # shorter samples to qualify slower or unstable devices.
        for _ in range(10_000):
            operation()
            completed += len(documents)
            elapsed=clock()-started
            if not math.isfinite(elapsed) or elapsed <= previous_elapsed:
                raise EmbeddingModelError('invalid document benchmark duration')
            if elapsed >= min_trial_seconds:
                return completed/elapsed
            previous_elapsed=elapsed
        raise EmbeddingModelError('document benchmark did not reach its minimum trial duration')
    standalone={}
    for endpoint in compatible:
        try:
            standalone[endpoint.name]=tuple(rate(lambda:embed(endpoint,documents)) for _ in range(repetitions))
        except EmbeddingModelError:
            if not select_fastest or endpoint is endpoints[0]:
                raise

    def measure_pool(group):
        def dispatch():
            rates = _initial_rates(group,standalone) if select_fastest else None
            return _dispatch(group,documents,profile,batch_size,0,rates=rates,cancellation=cancellation)
        mixed=[normalized(vector) for vector in dispatch()]
        combined_topk=ranking(mixed,baseline_queries)
        if combined_topk != baseline_topk:
            raise EmbeddingModelError('combined representative top-k parity failed')
        combined=tuple(rate(dispatch) for _ in range(repetitions))
        return MultiEndpointEvidence(tuple(endpoint.signature() for endpoint in group),profile.identity(),
            identity,standalone,combined,tuple(parity[endpoint.name] for endpoint in group),batch_size=batch_size,
            combined_topk=combined_topk,adaptive_batches=select_fastest)

    if not select_fastest:
        return measure_pool(endpoints)
    if measurements is not None:
        measurements['standalone_per_second'] = standalone
        measurements['combined_per_second'] = {}
    from itertools import combinations
    available=tuple(endpoint for endpoint in compatible if endpoint.name in standalone)
    best_rate=max(max(samples) for samples in standalone.values())
    selected=None
    for count in range(len(available), 1, -1):
        for group in combinations(available,count):
            try:
                evidence=measure_pool(group)
            except EmbeddingModelError:
                continue
            if measurements is not None:
                measurements['combined_per_second']['+'.join(endpoint.name for endpoint in group)] = (
                    evidence.combined_per_second
                )
            if min(evidence.combined_per_second) > best_rate:
                best_rate=min(evidence.combined_per_second)
                selected=(tuple(endpoint.name for endpoint in group),evidence)
    if selected is not None:
        return selected
    primary=endpoints[0].name
    fastest=max(standalone, key=lambda name: min(standalone[name]))
    return ((fastest if min(standalone[fastest]) > max(standalone[primary]) else primary,), None)
