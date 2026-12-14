"""Typed candidate failure summary; no source contents or absolute paths."""


class CandidateIndexingError(RuntimeError):
    def __init__(self, categories):
        self.categories = dict(categories)
        self.retryable = all(key == 'transient' for key in categories)
        super().__init__('Incomplete ingestion blocks publication: ' + str(sum(categories.values())) +
                         ' failed sources; review source encoding/configuration and retry Reindex')

class EmbeddingDependencyFailure(CandidateIndexingError):
    """A candidate could not complete embedding due to a dependency failure."""

    def __init__(self, endpoint_error, *, operation):
        self.categories = {}
        self.retryable = endpoint_error.retryable
        self.operation = operation
        self.reason = endpoint_error.reason
        self.recovery_probe = endpoint_error.recovery_probe
        RuntimeError.__init__(self, f"Embedding endpoint failure during {operation} "
                              f"({self.reason}); verify the embedding runtime and retry Reindex")


class RefreshInterrupted(RuntimeError):
    """A confirmed restore request interrupted an unpublished refresh."""

    def __init__(self):
        super().__init__("Index refresh interrupted for restore")
