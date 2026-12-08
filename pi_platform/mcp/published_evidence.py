"""Exact evidence from a single published generation, without inference."""

from __future__ import annotations

import re
from dataclasses import asdict
from itertools import chain, islice
from pathlib import PurePosixPath

_IMPLEMENTATION = {'IMPLEMENTS', 'SATISFIES', 'IMPLEMENTED_BY'}
_REFERENCE = {'REFERENCES', 'CALLS', 'USES', 'DEPENDS_ON'}
_CODE_SUFFIXES = {
    '.c', '.cpp', '.cs', '.go', '.h', '.hpp', '.java', '.js', '.jsx',
    '.kt', '.kts', '.php', '.ps1', '.py', '.rb', '.rs', '.scala', '.swift',
    '.ts', '.tsx', '.vb',
}
_DECLARATION = re.compile(r'^\s*(?:(?:public|private|protected|internal|static|abstract|async|export|default|final|pub)\s+)*'
                          r'(?:class|def|function|func|fn|interface|struct|enum|trait|type|record|fun|module)\s+(\w+)')


def _citation(metadata, *, chunk_id=None, source_hash=None):
    if metadata is None:
        return {'path': None, 'chunkId': chunk_id, 'contentHash': source_hash}
    return {'path': metadata.sourcePath, 'line': metadata.line, 'page': metadata.page,
            'chunkId': chunk_id,
            'contentHash': source_hash or metadata.contentHash or metadata.extensions.get('pi_evidence', {}).get('sourceHash')}


def _provenance(metadata, state):
    return {'source': metadata.sourcePath if metadata else None,
            'version': metadata.version if metadata else None,
            'commit': metadata.gitCommit if metadata else None,
            'license': metadata.extensions.get('license') if metadata else None,
            'confidence': getattr(state, 'value', state)}


def _edge_record(graph, relation, subject):
    entity = graph.entity(relation.targetId if relation.sourceId == subject else relation.sourceId)
    metadata = entity.metadata if entity is not None else None
    return {'kind': 'graph-relation', 'relation': asdict(relation),
            'entity': asdict(entity) if entity is not None else None,
            'citation': _citation(metadata),
            'provenance': _provenance(metadata, relation.knowledgeState)}


def _hit_record(hit, kind, term=''):
    text = hit.snippet or ''
    position = text.find(term) if term else 0
    start = max(0, position - 200)
    return {'kind': kind, 'text': text[start:start + 600],
            'citation': _citation(hit.metadata, chunk_id=hit.chunkId, source_hash=hit.contentHash),
            'provenance': _provenance(hit.metadata, hit.knowledgeState)}


def _indexed_hits(handle, term):
    runtime = handle.runtime
    catalog = runtime.extra.get('chunk_catalog', {})
    matches = runtime.exact_lookup.query('"' + term.replace('"', '""') + '"', top_k=200)
    pattern = re.compile(r'(?<!\w)' + re.escape(term) + r'(?!\w)')
    for match in matches:
        hit = catalog.get(match.documentId)
        if hit is not None and pattern.search(hit.snippet or ''):
            yield hit


def lookup(handle, operation, *, term='', limit=25, scope='', symbol_lookup=False):
    graph, runtime = handle.graph, handle.runtime
    if operation == 'stale':
        ids = sorted(set(runtime.extra.get('stale_graph_ids', ())) |
                     set(runtime.extra.get('reconciled_stale_ids', ())) |
                     set(runtime.extra.get('stale_chunk_ids', ())))
        return {'stale_fact_ids': ids[:limit], 'truncated': len(ids) > limit}
    if operation == 'conflicts':
        edges = runtime.extra.get('conflicting_relations', ())
        chunks = runtime.extra.get('conflicting_chunks', ())
        results = []
        for relation in edges[:limit]:
            record = _edge_record(graph, relation, relation.sourceId)
            if left := graph.entity(relation.sourceId):
                record['opposing_entity'] = asdict(left)
                record['opposing_citation'] = _citation(left.metadata)
            results.append(record)
        results.extend(_hit_record(hit, 'conflicting-chunk') for hit in chunks[:limit - len(results)])
        return {'conflicts': results, 'truncated': len(edges) + len(chunks) > limit}

    entity = graph.entity(term) if graph is not None else None
    relations = graph.relations(term) if graph is not None else ()
    if operation == 'spec' and entity is None:
        catalog = runtime.extra.get('chunk_catalog', {})
        matches = (_hit_record(hit, 'spec-source') for hit in catalog.values()
                   if hit.metadata and _matches_spec_path(hit.metadata.sourcePath, term))
        return {'evidence': [], 'relations': [], 'matches': list(islice(matches, limit))}
    if operation in {'entity', 'spec'}:
        aliases = graph.ids_named(term) if graph is not None and entity is None else ()
        if len(aliases) == 1:
            term = aliases[0]
            entity = graph.entity(term)
            relations = graph.relations(term)
        neighbors = dict.fromkeys(edge.targetId if edge.sourceId == term else edge.sourceId for edge in relations[:limit])
        evidence = [item for key in dict.fromkeys((term, *neighbors))
                    if (item := graph.entity(key) if graph is not None else None) is not None]
        metadata = entity.metadata if entity is not None else None
        return {'evidence': [asdict(item) for item in evidence],
                'relations': [asdict(edge) for edge in relations[:limit]],
                'provenance': _provenance(metadata, entity.knowledgeState if entity else None),
                'citation': _citation(metadata),
                'matches': [] if entity else [_hit_record(hit, 'literal-mention', term)
                                              for hit in islice(_indexed_hits(handle, term), limit)]}
    if operation == 'architecture':
        catalog = runtime.extra.get('chunk_catalog', {})
        hits = _indexed_hits(handle, term) if term else iter(catalog.values())
        paths = ('architecture/', 'architecture.md', 'docs/architecture',
                 '.ai/wiki/architecture/', 'project-knowledge/wiki/architecture/')
        return {'architecture': [_hit_record(hit, 'architecture-source') for hit in islice(
            (hit for hit in hits if hit.metadata and str(hit.metadata.sourcePath or '').lower().startswith(paths)), limit)]}

    if operation == 'implementations':
        edges = (edge for edge in relations
                 if (edge.family in {'IMPLEMENTS', 'SATISFIES'} and edge.targetId == term
                     or edge.family == 'IMPLEMENTED_BY' and edge.sourceId == term))
    elif operation == 'trace':
        edges = (edge for edge in relations if edge.family in _IMPLEMENTATION | _REFERENCE |
                 {'DEFINED_BY', 'DOCUMENTED_BY', 'TESTED_BY', 'CONTRADICTS', 'CONFLICTS_WITH'})
    else:
        references = set(graph.ids_named(term)) if graph is not None else set()
        references.add(term)
        edges = (edge for target in sorted(references) for edge in graph.relations(target)
                 if edge.family in _REFERENCE and edge.targetId == target) if graph is not None else ()
    edge_records = (_edge_record(graph, edge, edge.targetId if operation == 'references' else term) for edge in edges)
    results = list(islice((record for record in edge_records if _in_scope(record['citation']['path'], scope)), limit))
    if symbol_lookup and graph is not None:
        candidates = chain((entity.id,) if entity is not None else (), graph.ids_named(term))
        seen = set()
        for candidate_id in candidates:
            if candidate_id in seen:
                continue
            seen.add(candidate_id)
            candidate = graph.entity(candidate_id)
            if candidate is None:
                continue
            metadata = candidate.metadata
            if (not metadata.sourcePath or
                    PurePosixPath(metadata.sourcePath).suffix.lower() not in _CODE_SUFFIXES):
                continue
            results.append({'kind': 'parsed-symbol', 'entity': asdict(candidate),
                            'citation': _citation(metadata),
                            'provenance': _provenance(metadata, candidate.knowledgeState)})
            if len(results) >= limit:
                return {operation: results[:limit]}
    if operation == 'implementations' and (not symbol_lookup or results):
        return {operation: results}
    indexed = _indexed_hits(handle, term) if len(results) < limit else ()
    for hit in indexed:
        path = hit.metadata.sourcePath if hit.metadata else None
        if not _in_scope(path, scope):
            continue
        kind = 'literal-mention'
        if operation == 'implementations':
            code = PurePosixPath(path or '').suffix.lower() in _CODE_SUFFIXES
            if not code or not any(match and match[1] == term for match in
                                   map(_DECLARATION.match, (hit.snippet or '').splitlines())):
                continue
            kind = 'indexed-declaration'
        results.append(_hit_record(hit, kind, term))
        if len(results) == limit:
            break
    return {operation: results}


def _in_scope(path, scope):
    return not scope or bool(path and (path == scope or path.startswith(scope.rstrip('/') + '/')))


def _matches_spec_path(path, term):
    if not path or not path.startswith('openspec/specs/') or not path.endswith('/spec.md'):
        return False
    capability = PurePosixPath(path).parent.name
    dated = re.fullmatch(r'\d{4}-\d{2}-\d{2}-(.+)', capability)
    return term in (path, capability, dated[1] if dated else capability)
