"""Role-aware pinned EmbeddingGemma 2 embeddings over a local llama.cpp server.

This is the production binding of the one production embedding model. It
speaks to a supervised ``llama-server`` that was started with the pinned
``Q8_0`` backbone and the pinned ``Q8_0`` multimodal projector, so text,
image, audio and video inputs are available.

The adapter never assumes a modality works: it reads the input modalities the
runtime advertises through ``/v1/models`` and refuses a request for a
modality the runtime does not advertise. It never substitutes a text-only
representation, a hash vector or a zero vector for a media input.

The vector contract: the runtime returns 768 dimensions with mean pooling and
L2 normalisation; the adapter applies the Matryoshka truncation to the
profile's 512 dimensions and re-normalises afterwards.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import math
import mimetypes
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

from pi_platform.ports.retrieval.embedding_model import (
    EmbeddingEndpointError,
    EmbeddingInputError,
    EmbeddingModelError,
    EmbeddingModelPort,
    EmbeddingRequest,
    EmbeddingRole,
    EmbeddingTask,
)
from pi_platform.ports.retrieval.embedding_profile import (
    EMBEDDINGGEMMA2_GGUF_512,
    EmbeddingProfile,
)

from .embeddinggemma2_embedding_model import TASK_PROMPTS, _format_document_text
from .gguf_artifacts import (
    GEMMA_FULL_DIMENSION,
    GEMMA_MODEL_ALIAS,
    GEMMA_PROJECTOR_SHA256,
    GEMMA_SHA256,
)


__all__ = [
    "LlamaCppEmbeddingModel",
    "GEMMA_GGUF_PROFILE",
    "MAX_IMAGE_BYTES",
    "MAX_AUDIO_BYTES",
    "MAX_VIDEO_BYTES",
]


# The profile identity is owned by the ports layer so the registry and this
# adapter cannot drift apart.
GEMMA_GGUF_PROFILE = EMBEDDINGGEMMA2_GGUF_512

# Bounded media inputs. The runtime is local, but an unbounded payload is
# still a denial-of-service and an out-of-memory risk.
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_AUDIO_BYTES = 32 * 1024 * 1024
MAX_VIDEO_BYTES = 64 * 1024 * 1024

_MAX_RESPONSE_BYTES = 8 * 1024 * 1024

# Media input kinds mapped to the runtime content-part type and to the
# runtime-advertised modality name.
_MEDIA_KINDS = {
    "image_path": ("image_url", "image", MAX_IMAGE_BYTES),
    "audio_path": ("input_audio", "audio", MAX_AUDIO_BYTES),
    "video_path": ("input_video", "video", MAX_VIDEO_BYTES),
}


class _BatchCapacityError(EmbeddingModelError):
    """The server rejected a bounded embedding batch."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Runtime redirects are not permitted")


class LlamaCppEmbeddingModel(EmbeddingModelPort):
    """Pinned EmbeddingGemma 2 (Q8_0) adapter behind the role-aware port."""

    def __init__(
        self,
        *,
        device: str = "auto",
        endpoint: str | None = None,
        key_file: str | None = None,
        timeout: int = 120,
        model_alias: str | None = None,
        batch_size: int | None = None,
        max_input_tokens: int = 4096,
        max_batch_tokens: int = 4096,
        token_counter=None,
    ) -> None:
        if device not in {"cpu", "cuda", "vulkan", "auto"}:
            raise EmbeddingModelError(
                "the GGUF binding supports cpu, cuda, vulkan or auto"
            )
        if batch_size is None:
            batch_size = 32 if os.environ.get("PI_EMBED_BATCHING", "1") == "1" else 1
        if not 1 <= batch_size <= 64 or min(max_input_tokens, max_batch_tokens) < 1:
            raise ValueError("invalid embedding batch limits")
        self._batch_size = batch_size
        self._max_input_tokens = max_input_tokens
        self._max_batch_tokens = max_batch_tokens
        self._token_counter = token_counter
        self.device = device
        self.runtime_alias = model_alias or GEMMA_MODEL_ALIAS
        self._profile = GEMMA_GGUF_PROFILE
        self.endpoint = (
            endpoint or os.environ.get("PI_LLAMA_ENDPOINT", "http://127.0.0.1:8769")
        ).rstrip("/")
        parsed = urllib.parse.urlparse(self.endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise EmbeddingModelError(
                "PI_LLAMA_ENDPOINT must be an HTTP(S) endpoint without credentials or query"
            )
        self.key_file = key_file or os.environ.get(
            "PI_LLAMA_API_KEY_FILE", "/models/llama-api-key"
        )
        self.auth = os.environ.get("PI_LLAMA_AUTH", "managed-token")
        if self.auth not in {"managed-token", "none"}:
            raise EmbeddingModelError("PI_LLAMA_AUTH must be managed-token or none")
        if self.auth == "none" and parsed.hostname != "embeddings":
            try:
                native = (os.environ.get("PI_LLAMA_NATIVE_PRIVATE") == "1" and
                          os.environ.get("PI_LLAMA_DIRECT") == "1" and
                          ipaddress.IPv4Address(parsed.hostname).is_private)
            except ValueError:
                native = False
            if not native:
                raise EmbeddingModelError("Tokenless embeddings require a verified private route")
        self.timeout = timeout
        self._calls = 0
        self._ready = False
        self._modalities: frozenset[str] | None = None
        self._runtime_model_id: str | None = None

    # -- transport ---------------------------------------------------------

    def _request(self, path, payload=None):
        try:
            headers = {"Content-Type": "application/json"}
            if self.auth != "none":
                token = Path(self.key_file).read_text().strip()
                if len(token) < 32:
                    raise ValueError("invalid runtime key")
                headers["Authorization"] = "Bearer " + token
            body = None if payload is None else json.dumps(payload).encode()
            req = urllib.request.Request(
                self.endpoint + path,
                data=body,
                headers=headers,
            )
            handlers = [_NoRedirect()]
            if os.environ.get("PI_LLAMA_DIRECT") == "1":
                handlers.append(urllib.request.ProxyHandler({}))
            with urllib.request.build_opener(*handlers).open(req, timeout=self.timeout) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
                if len(raw) > _MAX_RESPONSE_BYTES:
                    raise ValueError("embedding response exceeds size limit")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if path == "/v1/embeddings" and exc.code in {400, 413, 422}:
                raise _BatchCapacityError("GGUF runtime rejected embedding batch capacity or input") from exc
            self._ready = False
            error_type = EmbeddingEndpointError if exc.code >= 500 or exc.code == 429 else EmbeddingModelError
            raise error_type(f"GGUF runtime returned HTTP {exc.code}") from exc
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # Never include headers, tokens, remote error bodies or query text.
            self._ready = False
            raise EmbeddingEndpointError(
                "GGUF runtime unavailable or invalid "
                f"({type(exc).__name__}); start the selected accelerator deployment"
            ) from exc

    # -- capabilities ------------------------------------------------------

    def _load_runtime_identity(self, *, refresh=False) -> frozenset[str]:
        """Read the runtime's advertised model identity and modalities.

        The result is cached for the lifetime of the adapter: the runtime is
        a supervised child whose identity cannot change without a restart,
        and a probe per request would double the request cost. The managed
        document scheduler can explicitly revalidate an optional route.
        """

        if self._modalities is not None and not refresh:
            return self._modalities
        models = self._request("/v1/models")
        try:
            entries = models["data"]
            identities = set()
            modalities: set[str] = set()
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                identifier = entry.get("id")
                if isinstance(identifier, str):
                    identities.add(identifier)
                architecture = entry.get("architecture")
                if isinstance(architecture, dict):
                    advertised = architecture.get("input_modalities")
                    if isinstance(advertised, list):
                        modalities.update(
                            item for item in advertised if isinstance(item, str)
                        )
        except (KeyError, TypeError) as exc:
            self._ready = False
            raise EmbeddingModelError("Invalid GGUF model identity response") from exc
        if self.runtime_alias not in identities:
            self._ready = False
            raise EmbeddingModelError(
                "GGUF runtime model identity differs from the selected pinned GGUF profile"
            )
        if not modalities:
            # A runtime that does not advertise its input modalities is
            # treated as text-only. It is never treated as multimodal.
            modalities = {"text"}
        self._runtime_model_id = self.runtime_alias
        self._modalities = frozenset(modalities)
        return self._modalities

    def capabilities(self, *, refresh=False) -> dict:
        """Return the runtime identity and the modalities it advertises."""

        modalities = self._load_runtime_identity(refresh=refresh)
        return {
            "model_id": self._runtime_model_id,
            "model_sha256": GEMMA_SHA256,
            "projector_sha256": GEMMA_PROJECTOR_SHA256,
            "quantization": "Q8_0",
            "pooling": "mean",
            "full_dimension": GEMMA_FULL_DIMENSION,
            "index_dimension": self._profile.output_dimension,
            "input_modalities": sorted(modalities),
        }

    # -- request shaping ---------------------------------------------------

    def _media_part(self, request: EmbeddingRequest) -> dict | None:
        """Build the runtime content part for the attached media, if any."""

        for attribute, (part_type, modality, limit) in _MEDIA_KINDS.items():
            path_value = getattr(request, attribute)
            if not path_value:
                continue
            path = Path(path_value)
            try:
                if not path.is_file():
                    raise EmbeddingInputError(f"{modality} embedding input is not a regular file")
                with path.open("rb") as stream:
                    if os.fstat(stream.fileno()).st_size > limit:
                        raise EmbeddingInputError(f"{modality} embedding input exceeds the {limit // (1024 * 1024)} MiB limit")
                    data = stream.read(limit + 1)
            except OSError as exc:
                raise EmbeddingInputError(f"{modality} embedding input cannot be read") from exc
            if len(data) > limit:
                raise EmbeddingInputError(f"{modality} embedding input exceeds the {limit // (1024 * 1024)} MiB limit")
            if not data:
                raise EmbeddingInputError(f"{modality} embedding input is empty")
            payload = base64.b64encode(data).decode("ascii")
            if attribute == "image_path":
                mime = mimetypes.guess_type(path.name)[0] or "image/png"
                return {
                    "type": "image_url",
                    "image_url": {"url": "data:" + mime + ";base64," + payload},
                }
            if attribute == "audio_path":
                fmt = (mimetypes.guess_type(path.name)[0] or "audio/wav").split("/")[-1]
                return {
                    "type": "input_audio",
                    "input_audio": {"data": payload, "format": fmt},
                }
            return {"type": "input_video", "input_video": {"data": payload}}
        return None

    @staticmethod
    def _modality_of(request: EmbeddingRequest) -> str:
        for attribute, (_part_type, modality, _limit) in _MEDIA_KINDS.items():
            if getattr(request, attribute):
                return modality
        return "text"

    # -- port surface ------------------------------------------------------

    def embed_requests(self, requests):
        if not requests:
            return []
        modalities = self._load_runtime_identity()
        for request in requests:
            modality = self._modality_of(request)
            if modality not in modalities:
                self._ready = False
                raise EmbeddingModelError(
                    f"the GGUF runtime does not support {modality} input; "
                    f"it advertises {sorted(modalities)}"
                )
        from itertools import zip_longest
        text_positions, media_positions = [], []
        for index, request in enumerate(requests):
            (text_positions if self._modality_of(request) == "text" else media_positions).append(index)

        def text_batches():
            batch, positions, total_tokens = [], [], 0
            for index in text_positions:
                text, tokens = self._prepare_input(requests[index])
                if batch and (len(batch) >= self._batch_size or total_tokens + tokens > self._max_batch_tokens):
                    yield positions, batch
                    batch, positions, total_tokens = [], [], 0
                batch.append(text)
                positions.append(index)
                total_tokens += tokens
            if batch:
                yield positions, batch

        output = [None] * len(requests)
        for text_batch, media_index in zip_longest(text_batches(), media_positions):
            if text_batch is not None:
                positions, batch = text_batch
                for index, vector in zip(positions, self._embed_group(batch), strict=True):
                    output[index] = vector
            if media_index is not None:
                request = requests[media_index]
                text, _ = self._prepare_input(request)
                media = self._media_part(request)
                output[media_index] = self._embed_group([{"content": [{"type": "text", "text": text}, media]}])[0]
        self._ready = True
        return output

    def _prepare_input(self, request):
        text = request.text
        if request.role == EmbeddingRole.QUERY:
            text = TASK_PROMPTS.get(request.task, TASK_PROMPTS[EmbeddingTask.SEARCH]) + text
        else:
            text = _format_document_text(text, request.title)
        # Bytes bound batch packing without a tokenizer round trip for
        # short inputs. An upper bound cannot prove that an input is too
        # long: resolve ambiguous cases with the pinned runtime tokenizer.
        tokens = (self._token_counter(text) if self._token_counter is not None
                  else len(text.encode("utf-8")) + 2)
        if self._token_counter is None and tokens > min(self._max_input_tokens, self._max_batch_tokens):
            result = self._request("/tokenize", {"content": text, "add_special": True})
            token_ids = result.get("tokens") if isinstance(result, dict) else None
            if (not isinstance(token_ids, list) or not token_ids
                or any(type(token) is not int or token < 0 for token in token_ids)):
                raise EmbeddingEndpointError("invalid runtime token count")
            tokens = len(token_ids)
        if type(tokens) is not int or tokens <= 0:
            raise EmbeddingModelError("invalid prompted token count")
        if tokens > min(self._max_input_tokens, self._max_batch_tokens):
            raise EmbeddingInputError("embedding input exceeds token limit; project it into smaller segments")
        return text, tokens

    def _embed_group(self, inputs):
        try:
            result = self._request("/v1/embeddings", {
                "model": self.runtime_alias, "input": inputs, "encoding_format": "float",
            })
        except _BatchCapacityError as exc:
            if len(inputs) == 1:
                if isinstance(inputs[0], dict) and isinstance(exc.__cause__, urllib.error.HTTPError):
                    raise EmbeddingInputError("GGUF runtime rejected the media input") from None
                raise EmbeddingModelError("embedding input rejected; project it into smaller segments") from None
            middle = len(inputs) // 2
            return self._embed_group(inputs[:middle]) + self._embed_group(inputs[middle:])
        try:
            data = result["data"]
            if len(data) != len(inputs):
                raise ValueError("invalid response cardinality")
            by_index = {}
            for item in data:
                index = item["index"]
                if (isinstance(index, bool) or not isinstance(index, int)
                    or index < 0 or index >= len(inputs) or index in by_index):
                    raise ValueError("invalid response index")
                vector = item["embedding"]
                if len(vector) != GEMMA_FULL_DIMENSION or any(
                    isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
                    for x in vector
                ):
                    raise ValueError("invalid embedding values or dimensions")
                vector = vector[:self.dimension()]
                norm = math.sqrt(sum(x * x for x in vector))
                if not math.isfinite(norm) or norm <= 0:
                    raise ValueError("invalid embedding norm")
                by_index[index] = [x / norm for x in vector]
            output = [by_index[index] for index in range(len(inputs))]
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            self._ready = False
            raise EmbeddingEndpointError("Invalid GGUF embedding response") from exc
        self._calls += len(inputs)
        return output

    def embed_request(self, request):
        return self.embed_requests([request])[0]

    def embed(self, text):
        return self.embed_request(EmbeddingRequest(text, EmbeddingRole.DOCUMENT))

    def embed_batch(self, texts):
        return self.embed_requests(
            [EmbeddingRequest(text, EmbeddingRole.DOCUMENT) for text in texts]
        )

    def dimension(self):
        return self._profile.output_dimension

    def model_version(self):
        return self._profile.identity()

    def license_id(self):
        return "Apache-2.0"

    def profile(self):
        return self._profile

    def stats(self):
        return {
            "calls": self._calls,
            "backend": "llama.cpp",
            "real_binding": "1" if self._ready else "0",
            "requested_device": self.device,
            "model_id": self.runtime_alias,
            "input_modalities": (
                ",".join(sorted(self._modalities)) if self._modalities else ""
            ),
        }
