"""Reuse a small, private admission receipt after checking every checkout byte."""
from pathlib import Path
import json
import logging

from .portable_format import (
    ROOT, PortableSnapshotError, confined, encode, read_bounded, read_snapshot, sha,
    snapshot_budget,
)
from .portable_snapshot_reader import verified_snapshot

_RECEIPT = 'portable-import-receipt.json'
_CAP = 64 * 1024 * 1024
_SCHEMA = 1


class PortableImportSession:
    def __init__(self, stack, root, cache_root, *, allow_reuse):
        self.stack = stack
        self.root = Path(root)
        self.cache_root = Path(cache_root)
        self.plan = None
        self.warm = None
        self.root_hash = self._root_hash()
        if allow_reuse:
            self.warm = self._read_receipt()
        if self.warm is None:
            self.full_plan()

    def _root_hash(self):
        return sha(read_bounded(confined(self.root, ROOT)))

    def _read_receipt(self):
        try:
            receipt = json.loads(read_bounded(confined(self.cache_root, _RECEIPT), _CAP))
            if receipt['schema'] != _SCHEMA or receipt['rootHash'] != self.root_hash:
                return None
            receipt['sourceKeys'] = {tuple(key) for key in receipt['sourceKeys']}
            receipt['vectorKeys'] = {tuple(key) for key in receipt['vectorKeys']}
            if not isinstance(receipt['contexts'], list):
                return None
            from .checked_context import validate_context
            for identity, body in receipt['contexts']:
                validate_context(identity, body)
        except (OSError, PortableSnapshotError, UnicodeError, KeyError, TypeError, ValueError):
            return None
        # The receipt never trusts an unchanged root or filesystem timestamps
        # alone. Traverse the actual manifests and stream every shard hash.
        max_total, max_files = snapshot_budget()
        report = read_snapshot(self.root, None, max_total=max_total, max_files=max_files)
        if report['snapshotId'] != receipt['snapshotId'] or self._root_hash() != self.root_hash:
            raise PortableSnapshotError('Portable root moved during warm verification')
        return receipt

    def full_plan(self):
        if self.plan is None:
            self.plan = self.stack.enter_context(verified_snapshot(self.root, self.cache_root))
        return self.plan

    def sources_already_present(self, selected, reused):
        if self.warm is None:
            return False
        compatible = set(selected) & self.warm['sourceKeys']
        return all(key[0] in reused for key in compatible)

    def reused_source_report(self, selected):
        compatible = set(selected) & self.warm['sourceKeys']
        return {'snapshotId': self.warm['snapshotId'], 'importedSources': 0,
                'incompatibleSources': len(self.warm['sourceKeys']) - len(compatible),
                'reusedLocalSources': len(compatible)}

    def contexts(self):
        if self.warm is not None and self.plan is None:
            return iter(self.warm['contexts'])
        db, _ = self.full_plan()
        return ((identity, json.loads(raw)['body']) for identity, raw in
                db.execute("SELECT id,body FROM records WHERE kind='context' ORDER BY id"))

    def vector_chunk_ids(self, profile):
        """Reserve portable vector candidates without sharing the spool connection."""
        if self.warm is not None:
            return {key[0] for key in self.warm['vectorKeys'] if key[1] == profile}
        db, _ = self.full_plan()
        prefix = profile + ':'
        return {identity.removeprefix(prefix) for (identity,) in
                db.execute("SELECT id FROM records WHERE kind='vector' AND id>=? AND id<?",
                           (prefix, profile + ';'))}

    def vectors_already_present(self, runtime, chunks):
        if self.warm is None:
            return False
        profile = runtime.embedding_profile_hash
        keys = self.warm['vectorKeys']
        relevant = [chunk for chunk in chunks
                    if (chunk.chunk_id, profile, chunk.retrieval_text_hash, chunk.content_hash) in keys]
        for offset in range(0, len(relevant), 256):
            batch = relevant[offset:offset + 256]
            actual = runtime.vector_record_store.get_many([c.chunk_id for c in batch], profile)
            if any(runtime.semantic_index_service.compatible_cached_vector(c, actual.get(c.chunk_id)) is None
                   for c in batch):
                return False
        return True

    def prepare_receipt(self):
        if self._root_hash() != self.root_hash:
            raise PortableSnapshotError('Portable root moved during import')
        if self.plan is None or self.warm is not None:
            return None
        db, report = self.plan
        # The receipt stores small admission keys, never payloads or vectors.
        context_bytes, = db.execute("SELECT coalesce(sum(length(body)), 0) FROM records WHERE kind='context'").fetchone()
        key_count, = db.execute("SELECT count(*) FROM records WHERE kind IN ('source','vector')").fetchone()
        if context_bytes > _CAP // 2 or context_bytes + key_count * 300 > _CAP:
            return None
        body = "CAST(body AS TEXT)"
        source_keys = list(db.execute(f"""SELECT id,json_extract({body},'$.body.sourceHash'),
            json_extract({body},'$.body.metadataKey'),json_extract({body},'$.body.pipelineKey')
            FROM records WHERE kind='source' ORDER BY id"""))
        vector_keys = list(db.execute(f"""SELECT json_extract({body},'$.body.chunk_id'),
            json_extract({body},'$.body.embedding_profile_hash'),
            json_extract({body},'$.body.created_from_retrieval_text_hash'),json_extract({body},'$.body.content_hash')
            FROM records WHERE kind='vector' ORDER BY id"""))
        raw = encode({'schema': _SCHEMA, 'rootHash': self.root_hash, 'snapshotId': report['snapshotId'],
                      'sourceKeys': source_keys, 'vectorKeys': vector_keys, 'contexts': list(self.contexts())})
        return raw if len(raw) <= _CAP else None


def persist_receipt(cache_root, raw):
    if raw is not None:
        from pi_platform.core.canonical.durable_write import atomic_write_bytes
        try:
            atomic_write_bytes(Path(cache_root) / _RECEIPT, raw)
        except OSError:
            logging.getLogger(__name__).warning('Portable admission receipt was not saved')
