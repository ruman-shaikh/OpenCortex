# SPDX-License-Identifier: Apache-2.0
# Adapted by OpenCortex from Swaroop Kaza’s knowledge_graphs (62088ee71e03).
# Upstream: src/knowledge_graphs/capabilities/document_ingestion/enterprise.py
# Changes: Extract EmailLoader and _message_content. Adjust imports and omit registry wiring. See THIRD_PARTY.md for exact source lines.

"""Local email source loader."""

from __future__ import annotations

from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from pathlib import Path

from .loader_helpers import attach_source_evidence, file_location
from .models import JsonDict, SourceRecord


class EmailLoader:
    """Load RFC 5322 email files and preserve thread/header evidence."""

    name = "email_loader"
    source_type = "email"

    def load(self, path: str | Path) -> list[SourceRecord]:
        email_path = Path(path)
        with email_path.open("rb") as handle:
            message = BytesParser(policy=policy.default).parse(handle)
        headers = self._headers(message)
        body = self._body(message)
        source = SourceRecord.from_text(
            body,
            source_type=self.source_type,
            source_name=str(email_path),
            metadata={
                "loader": self.name,
                "headers": headers,
                "attachment_count": self._attachment_count(message),
            },
        )
        attach_source_evidence(
            source,
            location=file_location(
                email_path,
                kind="email_message",
                message_id=headers.get("message_id"),
                subject=headers.get("subject"),
            ),
            text=headers.get("subject") or email_path.name,
        )
        return [source]

    @staticmethod
    def _headers(message: Message) -> JsonDict:
        return {
            "from": str(message.get("from", "")),
            "to": str(message.get("to", "")),
            "cc": str(message.get("cc", "")),
            "subject": str(message.get("subject", "")),
            "date": str(message.get("date", "")),
            "message_id": str(message.get("message-id", "")),
        }

    @staticmethod
    def _body(message: Message) -> str:
        if message.is_multipart():
            parts: list[str] = []
            for part in message.walk():
                if part.get_content_maintype() == "multipart":
                    continue
                if part.get_content_disposition() == "attachment":
                    continue
                if part.get_content_type() == "text/plain":
                    parts.append(_message_content(part))
            return "\n\n".join(part.strip() for part in parts if part.strip())
        return _message_content(message)

    @staticmethod
    def _attachment_count(message: Message) -> int:
        return sum(
            1
            for part in message.walk()
            if part.get_content_disposition() == "attachment"
        )


def _message_content(message: Message) -> str:
    if isinstance(message, EmailMessage):
        content = message.get_content()
        return content if isinstance(content, str) else str(content)
    payload = message.get_payload(decode=True)
    if isinstance(payload, bytes):
        charset = message.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace")
    raw_payload = message.get_payload()
    return raw_payload if isinstance(raw_payload, str) else str(raw_payload)
