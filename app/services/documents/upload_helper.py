import os
import secrets
from werkzeug.utils import secure_filename

ALLOWED_DOC_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".doc", ".docx", ".txt"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB

MAGIC_PREFIXES = {
    ".pdf": [b"%PDF"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
    ".webp": [b"RIFF"],
    ".docx": [b"PK\x03\x04"],
    ".doc": [b"\xd0\xcf\x11\xe0", b"PK\x03\x04"],
}


def save_verified_upload(file_storage, base_upload_folder, subdir, prefix="file"):
    """Validate extension, size (<=5MB), and magic bytes; return (filename, rel_path, error)."""
    if not file_storage or not getattr(file_storage, "filename", ""):
        return "", "", ""
    orig = secure_filename(file_storage.filename)
    ext = os.path.splitext(orig)[1].lower()
    if ext not in ALLOWED_DOC_EXTS:
        return "", "", f"Unsupported file type '{ext}'. Allowed: PDF, PNG, JPG, WEBP, DOC, DOCX, TXT."
    data = file_storage.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return "", "", "File exceeds 5 MB maximum limit."
    if len(data) == 0:
        return "", "", "Uploaded file is empty."
    if ext in MAGIC_PREFIXES:
        if not any(data.startswith(sig) for sig in MAGIC_PREFIXES[ext]):
            return "", "", f"File content does not match '{ext}' format."
    target_dir = os.path.join(base_upload_folder, subdir)
    os.makedirs(target_dir, exist_ok=True)
    saved_name = f"{prefix}_{secrets.token_hex(6)}_{orig}"[:170]
    full_path = os.path.join(target_dir, saved_name)
    with open(full_path, "wb") as f:
        f.write(data)
    return saved_name, os.path.join(subdir, saved_name), ""
