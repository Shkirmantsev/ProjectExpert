"""Versioned image descriptors; pixels and absolute locators remain local."""
from .portable_format import encode, sha

IMAGE_PROJECTION = 'gemma-image-v1'


def validate_image(path):
    """Check encoding and pixels before submitting an image to a model."""
    import os
    from PIL import Image
    from pi_platform.adapters.retrieval.llama_cpp_embedding_model import MAX_IMAGE_BYTES

    # Failure to open the source is an I/O failure, separate from bad image bytes.
    with open(path, 'rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        if size <= 0 or size > MAX_IMAGE_BYTES:
            return False
        try:
            with Image.open(stream, formats=('JPEG', 'PNG', 'WEBP')) as image:
                if Image.MAX_IMAGE_PIXELS is not None and image.width * image.height > Image.MAX_IMAGE_PIXELS:
                    return False
                # Decode the image. Some formats accept a valid header even
                # when the actual compressed pixel stream has been truncated.
                image.load()
        except (OSError, SyntaxError, ValueError,
                Image.DecompressionBombError, Image.DecompressionBombWarning):
            return False
    return True


def pipeline_key(source, driver):
    return sha(encode({'mediaProjection': IMAGE_PROJECTION, 'validation': 'pillow-decode/v1'})) if source.family == 'image' else driver.pipeline_key(source)


def image_descriptor(source):
    from dataclasses import asdict
    path = source.metadata.sourcePath
    text = 'Image: ' + path
    return {'kind': 'media_source', 'id': sha(('image:' + path).encode()),
            'sourceId': source.id, 'contentHash': source.contentHash,
            'projection': IMAGE_PROJECTION, 'metadata': asdict(source.metadata),
            'retrievalText': text,
            'retrievalTextHash': sha((text + source.contentHash + IMAGE_PROJECTION).encode())}


def persist_image(cache, source, driver):
    from pi_platform.core.canonical import to_canonical_json, content_address
    key = pipeline_key(source, driver)
    metadata = content_address(to_canonical_json(source.metadata).decode())
    if cache.source_record(source.id) is not None:
        return
    raw = encode(image_descriptor(source))
    address = sha(raw)
    summary = encode({'addresses': [address], 'chunkCount': 0, 'entityCount': 0,
                      'relationCount': 0, 'evidenceCount': 0, 'mediaCount': 1,
                      'knowledgeState': 'verified', 'degraded': False})
    cache.complete_source_atomic(source.id, source.contentHash, key, (address,), metadata,
                                 {address: raw, key: summary})
