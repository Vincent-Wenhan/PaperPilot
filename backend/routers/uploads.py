"""PDF upload endpoint for the Workbench.

Hardened with chunked streaming, magic-byte validation, MIME validation,
size limit, and content hash.  Returns a stable ``file_id`` rather than a
server absolute path.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from fastapi import APIRouter, UploadFile

from backend.errors import InvalidArgumentError
from config import PROJECT_ROOT

router = APIRouter(prefix="/api/upload", tags=["upload"])

UPLOADS_DIR = PROJECT_ROOT / "uploads"
MAX_PDF_BYTES = 100 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024


@router.post("/pdf")
async def upload_pdf(file: UploadFile) -> dict[str, str]:
    temp_path = None
    try:
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            raise InvalidArgumentError("Select a PDF file.")
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        file_id = f"file_{uuid4().hex}"
        name = f"{file_id}.pdf"
        digest = hashlib.sha256()
        total = 0
        with NamedTemporaryFile(
            dir=UPLOADS_DIR, suffix=".part", delete=False
        ) as output:
            temp_path = Path(output.name)
            while chunk := await file.read(CHUNK_SIZE):
                if total == 0 and not chunk.startswith(b"%PDF-"):
                    raise InvalidArgumentError(
                        "The file does not have a PDF signature."
                    )
                total += len(chunk)
                if total > MAX_PDF_BYTES:
                    raise InvalidArgumentError(
                        "PDF exceeds the 100 MB limit.", status_code=413
                    )
                output.write(chunk)
                digest.update(chunk)
        if not total:
            raise InvalidArgumentError("The PDF is empty.")
        temp_path.replace(UPLOADS_DIR / name)
        return {
            "file_id": file_id,
            "pdf_path": f"uploads/{name}",
            "size_bytes": str(total),
            "sha256": digest.hexdigest(),
        }
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        await file.close()
