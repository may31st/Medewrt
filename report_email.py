"""Apply saved dashboard edits to the generated email and its current attachment."""
import hashlib
import json
import re
import threading
from email import policy
from email.parser import BytesParser
from html import escape

from baseline_report import save_atomic


EDIT_FILE = "BC53.email-edit.json"
MAX_SUBJECT = 400
MAX_BODY = 40_000
MAX_REQUEST = 256 * 1024
_edit_lock = threading.Lock()
_url = re.compile(r"""(https?://[^\s<>"']+)""", re.IGNORECASE)


class EmailEditConflict(ValueError):
    pass


def _overrides(folder):
    try:
        return json.loads((folder / EDIT_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _parse(raw):
    return BytesParser(policy=policy.default).parsebytes(raw)


def _normalized_body(body):
    return body.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def _fields(raw):
    message = _parse(raw)
    plain = message.get_body(("plain",))
    return dict(subject=str(message["Subject"] or ""), body=_normalized_body(plain.get_content()) if plain else "")


def _preview(fields):
    revision = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return dict(fields, revision=revision)


def preview(folder):
    return _preview({**_fields((folder / "BC53.eml").read_bytes()), **_overrides(folder)})


def save(folder, subject, body, revision):
    if (not isinstance(subject, str) or len(subject) > MAX_SUBJECT
            or not subject.strip() or re.search(r"[\x00-\x1f\x7f]", subject)):
        raise ValueError(f"Tiêu đề cần có nội dung, chỉ một dòng và tối đa {MAX_SUBJECT} ký tự.")
    if (not isinstance(body, str) or len(body) > MAX_BODY
            or not body.strip() or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", body)):
        raise ValueError(f"Nội dung email cần có văn bản và tối đa {MAX_BODY} ký tự.")
    fields = dict(subject=subject.strip(), body=_normalized_body(body))
    with _edit_lock:
        original = _fields((folder / "BC53.eml").read_bytes())
        changes = _overrides(folder)
        current = _preview({**original, **changes})
        if revision != current["revision"]:
            raise EmailEditConflict("Email đã thay đổi ở một phiên khác. Hãy tải lại và đối chiếu trước khi lưu.")
        result = _preview(fields)
        overrides = {key: value for key, value in fields.items() if value != original[key]}
        if overrides != changes:
            path = folder / EDIT_FILE
            if overrides:
                save_atomic(path, json.dumps(overrides, ensure_ascii=False).encode("utf-8"))
            else:
                path.unlink(missing_ok=True)
    return result


def _html_body(body):
    chunks = _url.split(body)
    for i, chunk in enumerate(chunks):
        if i % 2:
            link = chunk.rstrip(".,;")
            chunks[i] = f'<a href="{escape(link)}">{escape(link)}</a>{escape(chunk[len(link):])}'
        else:
            chunks[i] = escape(chunk)
    content = "".join(chunks).replace("\n", "<br>\n")
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"></head>'
        '<body><div style="max-width:720px;margin:auto;padding:16px;'
        'font-family:Arial,sans-serif;font-size:14px;line-height:1.6;color:#1f2a44;overflow-wrap:anywhere;">'
        f"{content}</div></body></html>"
    )


def read(folder):
    original = (folder / "BC53.eml").read_bytes()
    edits = _overrides(folder)
    if not edits:
        return original
    message = _parse(original)
    if "subject" in edits:
        del message["Subject"]
        message["Subject"] = edits["subject"]
    if "body" in edits:
        body = edits["body"]
        plain = message.get_body(("plain",))
        rich = message.get_body(("html",))
        if plain:
            plain.set_content(body)
            if rich:
                rich.set_content(_html_body(body), subtype="html")
        elif rich:
            rich.set_content(body)
            rich.add_alternative(_html_body(body), subtype="html")
        elif message.is_multipart():
            from email.message import EmailMessage
            part = EmailMessage()
            part.set_content(body)
            message.get_payload().insert(0, part)
        else:
            message.set_content(body)
    return message.as_bytes()
