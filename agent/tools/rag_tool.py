import os
import re
from pathlib import Path
from typing import List, Dict, Any
from langchain_core.tools import tool
from services.write_guard import guarded_write
from langchain_community.document_loaders import PyMuPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams

from llm import build_embeddings
from services.untrusted import wrap_external

# Configuration
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333")
# Set when the Qdrant container runs with QDRANT__SERVICE__API_KEY.
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY", "").strip() or None
COLLECTION_NAME = "university_notes"

# Embedding dimension: 768 for Ollama/nomic-embed-text; 3072 for Google gemini-embedding-001.
# Override via EMBED_DIM env var.
_EMBED_DIM_DEFAULTS = {"google": 3072}
_embed_provider = os.getenv("EVI_EMBED_PROVIDER", "ollama").strip().lower()
EMBED_DIM = int(os.getenv("EMBED_DIM") or _EMBED_DIM_DEFAULTS.get(_embed_provider, 768))

qdrant_client = QdrantClient(url=QDRANT_URL, api_key=QDRANT_API_KEY)
_vector_store: "QdrantVectorStore | None" = None


def _get_vector_store() -> "QdrantVectorStore":
    """Lazy-initialize the vector store so a missing embedding API does not crash startup."""
    global _vector_store
    if _vector_store is None:
        embeddings_model = build_embeddings()
        try:
            if not qdrant_client.collection_exists(collection_name=COLLECTION_NAME):
                qdrant_client.create_collection(
                    collection_name=COLLECTION_NAME,
                    vectors_config=VectorParams(size=EMBED_DIM, distance=Distance.COSINE),
                )
        except Exception as exc:
            from services.soft_fail import soft_fail
            soft_fail("rag_tool._get_vector_store", exc)
        _vector_store = QdrantVectorStore(
            client=qdrant_client, collection_name=COLLECTION_NAME, embedding=embeddings_model
        )
    return _vector_store


def extract_and_chunk_pdf(file_path: str) -> List[Dict[str, Any]]:
    """Load a PDF and split it into properly sized chunks."""
    loader = PyMuPDFLoader(file_path)
    docs = loader.load()

    text_splitter = RecursiveCharacterTextSplitter(chunk_size=512, chunk_overlap=64)
    chunks = text_splitter.split_documents(docs)
    return chunks


def split_text(text: str) -> List[str]:
    """Same chunking as PDFs (512/64) for text that did not come from a PDF loader."""
    return RecursiveCharacterTextSplitter(chunk_size=512, chunk_overlap=64).split_text(text)


def index_chunks(chunks: List[Any], replace: Dict[str, Any] | None = None) -> int:
    """Internal ingest (no ``@guarded_write``): add ``Document`` chunks to the collection.

    ``replace`` ({"material_id": 7}) first deletes the points whose metadata matches, so
    re-indexing the same material replaces instead of duplicating. Raises when the vector
    store / embeddings are unavailable (callers decide the fallback)."""
    store = _get_vector_store()
    if replace:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        flt = Filter(must=[FieldCondition(key=f"metadata.{k}", match=MatchValue(value=v))
                           for k, v in replace.items()])
        qdrant_client.delete(collection_name=COLLECTION_NAME, points_selector=flt)
    if chunks:
        store.add_documents(chunks)
    return len(chunks)


@tool
@guarded_write
def ingest_university_pdf(file_path: str) -> str:
    """
    Ingest a single PDF file into the university notes knowledge base.
    Useful when a new file has been organized into the university folder.
    """
    if not os.path.exists(file_path):
        return f"Error: File not found at {file_path}"

    try:
        chunks = extract_and_chunk_pdf(file_path)
        if not chunks:
            return f"No text could be extracted from {file_path}"

        # Generate embeddings and upload
        index_chunks(chunks)

        return f"Successfully ingested {len(chunks)} chunks from {os.path.basename(file_path)}."
    except Exception as e:
        return f"Failed to ingest {file_path}: {str(e)}"


@tool
@guarded_write
def ingest_university_folder(
    folder_path: str = "/watched_folders/university",
) -> str:
    """
    Ingest all PDF files in a folder into the university notes knowledge base.
    """
    folder = Path(folder_path)
    if not folder.is_dir():
        return f"Error: Folder not found: {folder_path}"

    pdfs = sorted(folder.glob("*.pdf"))
    if not pdfs:
        return "No PDF files found in folder."

    results = []
    for pdf in pdfs:
        results.append(ingest_university_pdf.invoke({"file_path": str(pdf)}))
    return "\n".join(results)


def _short_date(iso: Any) -> str:
    """'2026-11-12' -> '12/11' (anything else is returned as-is, '' when empty)."""
    m = re.match(r"^\d{4}-(\d{2})-(\d{2})$", str(iso or ""))
    return f"{m.group(2)}/{m.group(1)}" if m else str(iso or "")


@tool
def query_university_notes(query: str, top_k: int = 3) -> str:
    """
    Search the university notes knowledge base for information matching the query.
    Useful for answering questions about lectures, syllabus, and study materials.
    """
    try:
        # Use langchain vector store for similarity search
        docs = _get_vector_store().similarity_search(query, k=top_k)

        if not docs:
            return "No relevant notes found for your query."

        results = []
        for doc in docs:
            text = doc.page_content
            meta = doc.metadata
            source = os.path.basename(meta.get("source", "Unknown"))
            page = meta.get("page", "Unknown")

            if meta.get("discipline") or meta.get("session_date") or meta.get("kind"):
                head = " · ".join(str(x) for x in (
                    meta.get("discipline"), _short_date(meta.get("session_date")),
                    meta.get("kind")) if x)
                pg = f" p.{page}" if page not in (None, "Unknown") else ""
                header = f"[{head} · {source}{pg}]"
            else:
                header = f"[Source: {source}, Page: {page}]"
            # header too: file name / discipline are third-party strings (nothing outside the block)
            results.append(wrap_external(f"{header}\n{text}", "documento", 1400))

        return "\n\n---\n\n".join(results)
    except Exception as e:
        return f"Failed to query notes: {str(e)}"
