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
        'groq_key': os.getenv('GROQ_API_KEY', ''),
        'groq_model': os.getenv('GROQ_MODEL', 'llama-3.3-70b-versatile'),
        'gemini_key': os.getenv('GEMINI_API_KEY', os.getenv('LLM_API_KEY', '')),
        'gemini_fallback_model': os.getenv('GEMINI_FALLBACK_MODEL', 'gemini-2.5-flash-lite'),
        'gemini_model': os.getenv('GEMINI_MODEL', os.getenv('LLM_MODEL', 'gemini-2.5-flash')),
        'rate_limit': int(os.getenv('APP_REQUESTS_PER_MINUTE', '20' if provider == 'hybrid' else '0')),
        'global_rate_limit': int(os.getenv('APP_GLOBAL_REQUESTS_PER_MINUTE', '60' if provider == 'hybrid' else '0')),
        'llm_base_url': os.getenv('LLM_BASE_URL', 'https://generativelanguage.googleapis.com/v1beta/openai/' if provider == 'gemini' else 'https://api.openai.com/v1').rstrip('/'),
        'llm_model': os.getenv('LLM_MODEL', 'gemini-2.5-flash' if provider == 'gemini' else 'gpt-4o-mini'),
        'llm_api_key': os.getenv('LLM_API_KEY', ''),
        'chunk_size': int(os.getenv('CHUNK_SIZE', '1000')),
        'chunk_overlap': int(os.getenv('CHUNK_OVERLAP', '150')),
        'max_upload_bytes': int(os.getenv('MAX_UPLOAD_BYTES', '10485760')),
        'top_k': int(os.getenv('RETRIEVAL_TOP_K', '5')),
        'min_score': float(os.getenv('RETRIEVAL_MIN_SCORE', '0.12')),
        # Chat ("ChatGPT-style") settings
        'chat_context_chars': int(os.getenv('CHAT_CONTEXT_CHARS', '400000')),   # also used by assessment context
        'chat_max_pages': int(os.getenv('CHAT_MAX_PAGES', '40')),               # maximum pages for ranked context
        'chat_history_messages': int(os.getenv('CHAT_HISTORY_MESSAGES', '12')),
        'chat_timeout': float(os.getenv('CHAT_TIMEOUT_SECONDS', '240')),
        'chat_max_output_tokens': int(os.getenv('CHAT_MAX_OUTPUT_TOKENS', '32768')),
        'chat_native_pdf': os.getenv('CHAT_NATIVE_PDF', 'true').lower() in ('1', 'true', 'yes'),
        'native_pdf_max_bytes': int(os.getenv('CHAT_NATIVE_PDF_MAX_BYTES', str(14*1024*1024))),
    }
