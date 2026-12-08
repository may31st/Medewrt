"""Apply saved dashboard edits to the generated email and its current attachment."""
import hashlib
import json
import re
import threading
from difflib import SequenceMatcher
from email import encoders, policy
from email.header import Header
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


class _ReportEmailPolicy(policy.EmailPolicy):
    def fold_binary(self, name, value):
        if name.lower() == "subject":
            subject = str(self.header_fetch_parse(name, value))
            if not subject.isascii():
                # Python 3.12.3 can drop spaces between adjacent encoded words in Subject.
                header = Header(subject, "utf-8", header_name=name, maxlinelen=76)
                folded = header.encode(linesep=self.linesep)
                return f"{name}: {folded}{self.linesep}".encode("ascii")
        return super().fold_binary(name, value)


REPORT_EMAIL_POLICY = _ReportEmailPolicy()


def subject_text(message):
    subject = str(message["Subject"] or "")
    return re.sub(r"^(\[MediReport\] Báo cáo (?:kỳ|tuần): Xu hướng )thịtrường(?= ở cữ và chăm sóc sau sinh \| Kỳ )",
                  r"\1thị trường", subject, count=1)


def _parse(raw):
    return BytesParser(policy=REPORT_EMAIL_POLICY).parsebytes(raw)


def _normalized_body(body):
    return body.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def _fields(raw):
    message = _parse(raw)
    plain = message.get_body(("plain",))
    return dict(subject=subject_text(message), body=_normalized_body(plain.get_content()) if plain else "")


def _preview(fields):
    revision = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return dict(fields, revision=revision)


def preview(folder):
    return _preview({**_fields((folder / "BC53.eml").read_bytes()), **_overrides(folder)})


def preview_bytes(payload):
    return _preview(_fields(payload))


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


def _linked_text(body):
    chunks = _url.split(body)
    for i, chunk in enumerate(chunks):
        if i % 2:
            link = chunk.rstrip(".,;")
            chunks[i] = f'<a href="{escape(link)}">{escape(link)}</a>{escape(chunk[len(link):])}'
        else:
            chunks[i] = escape(chunk)
    return "".join(chunks).replace("\n", "<br>\n")


def _html_body(body):
    content = _linked_text(body)
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"></head>'
        '<body><div style="max-width:720px;margin:auto;padding:16px;'
        'font-family:Arial,sans-serif;font-size:14px;line-height:1.6;color:#1f2a44;overflow-wrap:anywhere;">'
        f"{content}</div></body></html>"
    )


_report_start = '<tr><td style="padding:20px 22px 22px;">'
_report_footer = '<tr><td style="padding:14px 22px;border-top:'
_report_top = re.compile(r"^\d+ tin điểm cao nhất kỳ này\n-{10,}\n", re.MULTILINE)
_report_end = re.compile(r"^File đính kèm ", re.MULTILINE)
_auto_note = "Thư được gửi tự động từ hệ thống MediReport."


def _report_sections(body):
    start = _report_top.search(body)
    end = _report_end.search(body, start.end()) if start else None
    if not (start and end):
        return None
    return body[:start.start()].strip(), body[start.end():end.start()].strip(), body[end.start():].strip()


def _edited_report_html(original_html, original_body, body):
    """Keep the report frame and reuse its story table when its contents match."""
    if _report_start not in original_html or _report_footer not in original_html:
        return _html_body(body)

    # A footer-only edit should leave the generated layout and all its styling intact.
    if original_body.endswith(_auto_note) and body == original_body.removesuffix(_auto_note).rstrip():
        return original_html.replace("<br>" + escape(_auto_note), "", 1)

    shell, _, content = original_html.partition(_report_start)
    original_content, _, footer = content.partition(_report_footer)
    tail = footer.split("</td></tr>", 1)[1] if "</td></tr>" in footer else ""
    sections = _report_sections(body)
    original_sections = _report_sections(original_body)
    if sections:
        intro, stories, closing = sections
        match = re.search(r"<h2\b.*?</table>", original_content, re.DOTALL)
        if match and original_sections and stories == original_sections[1]:
            table = match[0]
        else:
            rows = re.split(r"(?m)(?=^\d+\. )", stories)
            rows = [row.strip() for row in rows if row.strip()]
            cells = "".join(
                '<tr><td style="padding:12px 8px;border-bottom:1px solid #e3e8f0;">'
                + _linked_text(row) + "</td></tr>" for row in rows
            )
            heading = _report_top.search(body)[0].splitlines()[0]
            table = (f"<h2>{escape(heading)}</h2>"
                     '<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">'
                     '<tr><th style="text-align:left;padding:8px;background:#f0f3f8;">Nội dung</th></tr>'
                     + cells + "</table>")
        content = f"<p>{_linked_text(intro)}</p>{table}<p>{_linked_text(closing)}</p>"
    else:
        content = _linked_text(body)
    return shell + _report_start + content + "</td></tr>" + tail


def _merge_reviewed_body(original, edited, reviewed):
    """Keep independent manual revisions and the current values of generated report lines."""
    base, manual, result = (text.split("\n") for text in (original, edited, reviewed))
    positions, reviewed_positions = {}, {}
    for op, start, end, first, last in SequenceMatcher(None, base, result, autojunk=False).get_opcodes():
        if op == "equal":
            positions.update((i, first + i - start) for i in range(start, end))
        elif op == "replace" and end - start == last - first:
            reviewed_positions.update((i, first + i - start) for i in range(start, end))
    changes = []
    for op, start, end, first, last in SequenceMatcher(None, base, manual, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if start == end:
            if start == len(base):
                position = len(result)
            elif start in positions:
                position = positions[start]
            elif start - 1 in positions:
                position = positions[start - 1] + 1
            else:
                position = next((positions[i] for i in range(start + 1, len(base)) if i in positions), len(result))
            changes.append((position, position, manual[first:last]))
        elif start in positions and all(positions.get(i) == positions[start] + i - start for i in range(start, end)):
            position = positions[start]
            changes.append((position, position + end - start, manual[first:last]))
        elif op == "replace" and end - start == last - first:
            # Adjacent manual edits form one diff block. Reapply each independent line,
            # and keep text added before/after an otherwise intact generated line.
            for i, line in zip(range(start, end), manual[first:last]):
                if i in positions:
                    position = positions[i]
                    changes.append((position, position + 1, [line]))
                elif i in reviewed_positions and base[i] and base[i] in line:
                    position = reviewed_positions[i]
                    changes.append((position, position + 1, [line.replace(base[i], result[position], 1)]))
    for start, end, lines in reversed(changes):
        result[start:end] = lines
    return "\n".join(result)


def apply_reviewed_edits(folder, message):
    original = _fields((folder / "BC53.eml").read_bytes())
    edits = _overrides(folder)
    message.replace_header("Subject", edits.get("subject", original["subject"]))
    if "body" not in edits:
        return
    plain = message.get_body(("plain",))
    rich = message.get_body(("html",))
    reviewed = _normalized_body(plain.get_content())
    merged = _merge_reviewed_body(original["body"], edits["body"], reviewed)
    if reviewed != merged:
        plain.set_content(merged)
        if rich:
            rich.set_content(_edited_report_html(rich.get_content(), reviewed, merged), subtype="html")


def read(folder):
    original = (folder / "BC53.eml").read_bytes()
    edits = _overrides(folder)
    message = _parse(original)
    workbook = next((part for part in message.iter_attachments()
                     if re.fullmatch(r"(?:BC53|MediReport)(?:-[\d_-]+)?\.xlsx", part.get_filename() or "")), None)
    attachment_updated = False
    if workbook is not None:
        try:
            current = (folder / "BC53.xlsx").read_bytes()
        except FileNotFoundError:
            current = None  # Older email-only archives still contain their original attachment.
        if current is not None and current != workbook.get_payload(decode=True):
            del workbook["Content-Transfer-Encoding"]
            workbook.set_payload(current)
            encoders.encode_base64(workbook)
            attachment_updated = True
    if not edits and not attachment_updated:
        return original
    if "subject" in edits:
        del message["Subject"]
        message["Subject"] = edits["subject"]
    if "body" in edits:
        body = edits["body"]
        plain = message.get_body(("plain",))
        rich = message.get_body(("html",))
        if plain:
            original_body = _normalized_body(plain.get_content())
            plain.set_content(body)
            if rich:
                html = _edited_report_html(rich.get_content(), original_body, body)
                rich.set_content(html, subtype="html")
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
