"""Text extraction for study material (PDF, DOCX, PPTX, txt/md).

The files are third-party and UNTRUSTED. Nothing in them is executed (macros / OLE are
ignored: only text nodes are read). Defences:

* size / zip-structure checks in the parent BEFORE any parser sees the file (file <= 20 MB;
  DOCX/PPTX: <= 2000 entries, <= 100 MB uncompressed, <= 100:1 ratio per entry);
* parsing runs in a separate ``python -I`` subprocess with ``RLIMIT_CPU`` / ``RLIMIT_AS``
  and a wall-clock timeout, so a hostile file can neither hang nor exhaust the agent;
* PDF <= 300 pages; extracted text <= 1 MB (``truncated=True``).

Any failure becomes ``ExtractResult.error`` (never an exception). Text that reaches an LLM
prompt must still go through ``untrusted.wrap_external`` (done in ``query_university_notes``).
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 300
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED = 100 * 1024 * 1024
MAX_ZIP_RATIO = 100
MAX_TEXT_CHARS = 1_000_000
TIMEOUT_S = 60
MAX_OUTPUT_BYTES = 8 * 1024 * 1024  # worker stdout (file, RLIMIT_FSIZE); 1M chars <= 4 MB UTF-8
MEM_LIMIT_BYTES = 1536 * 1024 * 1024

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "heic"}
_ZIP_KINDS = {"docx", "pptx"}
_KINDS = {"pdf", "docx", "pptx", "txt", "md"}


@dataclass
class ExtractResult:
    text: str = ""
    pages: int = 0
    truncated: bool = False
    error: str | None = None
    # (page/slide number or None, text) pairs; ``text`` is their join.
    parts: list = field(default_factory=list)


# Prepended to every worker: limits are applied inside the child before any parser runs.
_PRELUDE = r'''
import sys
try:
    import resource
    _cpu, _mem, _fsz = int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[7])
    resource.setrlimit(resource.RLIMIT_CPU, (_cpu, _cpu))
    resource.setrlimit(resource.RLIMIT_AS, (_mem, _mem))
    resource.setrlimit(resource.RLIMIT_FSIZE, (_fsz, _fsz))  # caps the stdout file
except Exception:
    pass
'''

# Self-contained worker (runs under ``python -I``: no access to this package).
_WORKER = r'''
import json, sys
path, kind, max_chars, max_pages = sys.argv[1], sys.argv[2], int(sys.argv[5]), int(sys.argv[6])
out = {"parts": [], "pages": 0, "truncated": False, "error": None}
total = [0]

def add(page, text):
    text = (text or "").strip()
    if not text or out["truncated"]:
        return
    room = max_chars - total[0]
    if len(text) > room:
        text = text[:room]
        out["truncated"] = True
    total[0] += len(text)
    out["parts"].append([page, text])
    if total[0] >= max_chars:
        out["truncated"] = True

try:
    if kind == "pdf":
        import pymupdf as fitz
        doc = fitz.open(path, filetype="pdf")  # forced: never the HTML/EPUB/SVG engines
        if not doc.is_pdf:
            raise ValueError("arquivo_invalido")
        if doc.needs_pass:
            raise ValueError("protegido")
        out["pages"] = doc.page_count
        if doc.page_count > max_pages:
            raise ValueError("paginas")
        for i, page in enumerate(doc):
            add(i + 1, page.get_text())
            if out["truncated"]:
                break
    elif kind == "docx":
        import docx
        d = docx.Document(path)
        out["pages"] = 1
        body = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                body.append(" | ".join(c.text for c in row.cells))
        add(None, "\n".join(body))
    elif kind == "pptx":
        from pptx import Presentation
        prs = Presentation(path)
        slides = list(prs.slides)
        out["pages"] = len(slides)
        for i, s in enumerate(slides):
            lines = []
            for sh in s.shapes:
                if sh.has_text_frame:
                    lines.append(sh.text_frame.text)
                if getattr(sh, "has_table", False) and sh.has_table:
                    for row in sh.table.rows:
                        lines.append(" | ".join(c.text for c in row.cells))
            if s.has_notes_slide:
                lines.append(s.notes_slide.notes_text_frame.text)
            add(i + 1, "\n".join(lines))
            if out["truncated"]:
                break
    else:
        import codecs, os
        cap = max_chars * 4 + 4
        with open(path, "rb") as fh:
            raw = fh.read(cap)
        cut = os.path.getsize(path) > cap
        try:  # incremental, non-final: a multibyte char cut at the end is not an error
            text = codecs.getincrementaldecoder("utf-8")("strict").decode(raw, final=False)
        except UnicodeDecodeError:  # invalid bytes in the middle: really not UTF-8
            text = raw.decode("latin-1")
        out["pages"] = 1
        add(None, text)
        out["truncated"] = out["truncated"] or cut
except MemoryError:
    out["error"] = "memoria"
except Exception as exc:
    out["error"] = str(exc) if str(exc) in ("protegido", "paginas") else "arquivo_invalido"
sys.stdout.buffer.write(b"\n" + json.dumps(out, ensure_ascii=False).encode("utf-8"))
'''


def _kind_of(path: str, kind_hint: str | None) -> str:
    hint = (kind_hint or "").lower().lstrip(".")
    if hint:
        return hint
    return os.path.splitext(path)[1].lower().lstrip(".")


def _check_zip(path: str) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                return "zip_entradas"
            total = 0
            for i in infos:
                total += i.file_size
                if total > MAX_ZIP_UNCOMPRESSED:
                    return "zip_tamanho"
                if i.file_size > 0 and i.file_size > MAX_ZIP_RATIO * max(i.compress_size, 1):
                    return "zip_razao"
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        return "arquivo_invalido"
    return None


def _kill(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(5)
    except Exception:
        pass


def extract_text(path: str, kind_hint: str | None = None, *, timeout: float = TIMEOUT_S,
                 worker: str | None = None) -> ExtractResult:
    """Extract text from ``path``. ``worker`` overrides the subprocess source (tests only)."""
    try:
        kind = _kind_of(path, kind_hint)
        if kind in IMAGE_EXTS:
            return ExtractResult(error="sem_texto")
        if kind not in _KINDS:
            return ExtractResult(error="formato_nao_suportado")
        size = os.path.getsize(path)
        if size > MAX_FILE_BYTES:
            return ExtractResult(error="arquivo_grande")
        if kind in _ZIP_KINDS:
            problem = _check_zip(path)
            if problem:
                return ExtractResult(error=problem)
        cpu = max(1, int(timeout))
        env = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"}  # no inherited secrets
        with tempfile.TemporaryFile() as outf:  # private (0600), deleted on close
            proc = subprocess.Popen(
                [sys.executable, "-I", "-c", _PRELUDE + (worker or _WORKER), path, kind, str(cpu),
                 str(MEM_LIMIT_BYTES), str(MAX_TEXT_CHARS), str(MAX_PDF_PAGES),
                 str(MAX_OUTPUT_BYTES)],
                stdin=subprocess.DEVNULL, stdout=outf, stderr=subprocess.DEVNULL, cwd="/",
                env=env, start_new_session=True,
            )
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill(proc)
                return ExtractResult(error="tempo_esgotado")
            finally:
                _kill(proc)  # no stragglers from the worker's process group
            size = outf.seek(0, 2)
            if size >= MAX_OUTPUT_BYTES:
                return ExtractResult(error="saida_excedida")
            outf.seek(0)
            raw_out = outf.read()
    except Exception:
        return ExtractResult(error="falha_extracao")
    try:
        # a library may print a warning before our JSON: the result is the last line
        data = json.loads(raw_out.decode("utf-8").strip().rsplit("\n", 1)[-1])
        parts = [(p, t) for p, t in data.get("parts", [])]
    except Exception:
        return ExtractResult(error="falha_extracao")  # crashed / killed by a limit
    if data.get("error"):
        return ExtractResult(pages=int(data.get("pages") or 0), error=str(data["error"]))
    text = "\n\n".join(t for _, t in parts)
    if not text.strip():
        return ExtractResult(pages=int(data.get("pages") or 0), error="sem_texto")
    return ExtractResult(text=text, pages=int(data.get("pages") or 0),
                         truncated=bool(data.get("truncated")), parts=parts)
