"""
Read code change documents as plain text: .doc (via Microsoft Word, macros disabled),
.docx (python-docx), .txt / .log. LibreOffice is used for .doc if Word is not available.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path


class WordReader:
    """Keeps one hidden Word instance open while reading many .doc files."""

    def __init__(self):
        self._word = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self._word is not None:
            try:
                self._word.Quit()
            finally:
                import pythoncom
                pythoncom.CoUninitialize()

    def _get_word(self):
        if self._word is None:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()  # needed when called from a background thread
            self._word = win32com.client.DispatchEx("Word.Application")
            self._word.Visible = False
            self._word.DisplayAlerts = 0
            self._word.AutomationSecurity = 3  # msoAutomationSecurityForceDisable: never run macros
        return self._word

    def read(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix in (".txt", ".log"):
            return path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".docx":
            return _read_docx(path)
        if suffix == ".doc":
            try:
                word = self._get_word()
                doc = word.Documents.Open(str(path.resolve()), ReadOnly=True,
                                          AddToRecentFiles=False, ConfirmConversions=False)
                try:
                    return doc.Content.Text.replace("\r", "\n").replace("\x07", " ")
                finally:
                    doc.Close(False)
            except ImportError:
                return _read_doc_libreoffice(path)
        raise ValueError(f"Unsupported document type: {path.name}")


def _read_docx(path: Path) -> str:
    from docx import Document

    d = Document(str(path))
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    return "\n".join(parts)


def _read_doc_libreoffice(path: Path) -> str:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("Cannot read .doc: install Microsoft Word + pywin32, or LibreOffice")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([soffice, "--headless", "--convert-to", "txt:Text", "--outdir", tmp, str(path)],
                       check=True, capture_output=True, timeout=120)
        return (Path(tmp) / (path.stem + ".txt")).read_text(encoding="utf-8", errors="replace")
