import hashlib, math, re, os
from functools import lru_cache
from .config import settings

def identity():
    c = settings()
    return 'hash-v1' if c['embedding_provider'] == 'hash' else 'sentence:' + c['embedding_model']

@lru_cache(maxsize=2)
def model(name):
    os.environ.setdefault("HF_HOME", str(settings()["data_dir"].resolve() / "huggingface"))
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(name)

def embed(texts):
    c = settings()
    if c['embedding_provider'] == 'sentence-transformers':
        return model(c['embedding_model']).encode(texts, normalize_embeddings=True).tolist()
    if c['embedding_provider'] != 'hash':
        raise ValueError('Unknown embedding provider')
    result = []
    for text in texts:
        v = [0.0] * 512
        for word in re.findall(r'\w+', text.lower()):
            digest = hashlib.sha256(word.encode()).digest()
            v[int.from_bytes(digest[:4], 'big') % len(v)] += 1
        norm = math.sqrt(sum(x*x for x in v)) or 1
        result.append([x/norm for x in v])
    return result
