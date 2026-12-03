import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()

def settings():
    provider = os.getenv('LLM_PROVIDER', 'mock')
    return {
        'data_dir': Path(os.getenv('DATA_DIR', './data')),
        'embedding_provider': os.getenv('EMBEDDING_PROVIDER', 'hash'),
        'embedding_model': os.getenv('EMBEDDING_MODEL', 'sentence-transformers/all-MiniLM-L6-v2'),
        'llm_provider': provider,
        'llm_base_url': os.getenv('LLM_BASE_URL', 'https://generativelanguage.googleapis.com/v1beta/openai/' if provider == 'gemini' else 'https://api.openai.com/v1').rstrip('/'),
        'llm_model': os.getenv('LLM_MODEL', 'gemini-2.5-flash' if provider == 'gemini' else 'gpt-4o-mini'),
        'llm_api_key': os.getenv('LLM_API_KEY', ''),
        'chunk_size': int(os.getenv('CHUNK_SIZE', '1000')),
        'chunk_overlap': int(os.getenv('CHUNK_OVERLAP', '150')),
        'max_upload_bytes': int(os.getenv('MAX_UPLOAD_BYTES', '10485760')),
        'max_document_pages': int(os.getenv('MAX_DOCUMENT_PAGES', '250')),
        'ocr_language': os.getenv('OCR_LANGUAGE', 'eng'),
        'top_k': int(os.getenv('RETRIEVAL_TOP_K', '5')),
        'min_score': float(os.getenv('RETRIEVAL_MIN_SCORE', '0.12')),
        'llm_cache_ttl': int(os.getenv('LLM_CACHE_TTL_SECONDS', '86400')),
    }
