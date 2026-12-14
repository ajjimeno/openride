"""Sending email. One small interface, so tests (and the simulated host's catch-all
inbox) stand in for a real provider without the service knowing."""
from __future__ import annotations

import ipaddress
import smtplib
import ssl
import unicodedata
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr


class MailError(RuntimeError):
    pass


def _is_local(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _unsafe(value: str) -> bool:
    """A CR, LF, NUL or other control character: in a header or an SMTP command it could start
    a new header (Bcc:) or command. Refused on every Python version, whatever the email package
    and smtplib of that version check themselves."""
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in str(value))


@dataclass
class SmtpMailer:
    """Any SMTP server: a provider's relay, or a local test inbox such as Mailpit."""
    host: str = "127.0.0.1"
    port: int = 1025
    sender: str = "openride <no-reply@openride.test>"
    user: str = ""
    password: str = ""
    tls: str = "auto"           # auto | starttls | ssl | none

    def __post_init__(self):
        for name in ("host", "sender", "user"):
            if _unsafe(getattr(self, name)):
                raise MailError(f"the mail {name} holds a line break or another control character")
        if self.tls == "auto":
            self.tls = "none" if _is_local(self.host) else ("ssl" if self.port == 465 else "starttls")
        if self.tls not in ("starttls", "ssl", "none"):
            raise MailError(f"unknown mail encryption {self.tls!r}: use starttls, ssl or none")
        if self.tls == "none" and not _is_local(self.host):
            # mail holds sign-in links, and the login would cross the network in the clear
            raise MailError(f"refusing to send mail to {self.host} without encryption: use starttls or ssl")

    def send(self, to: str, subject: str, text: str) -> None:
        if _unsafe(to) or _unsafe(subject):
            raise MailError("refusing to send mail whose recipient or subject holds a line break")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
        # Our own name comes from the sender's domain: asking the system for it can stall for
        # seconds on a machine whose name doesn't resolve.
        domain = parseaddr(self.sender)[1].rpartition("@")[2] or "localhost"
        msg["Date"], msg["Message-ID"] = formatdate(localtime=False), make_msgid(domain=domain)
        msg["Auto-Submitted"] = "auto-generated"
        msg.set_content(text)
        try:
            if self.tls == "ssl":
                smtp = smtplib.SMTP_SSL(self.host, self.port, local_hostname=domain, timeout=15,
                                        context=ssl.create_default_context())
            else:
                smtp = smtplib.SMTP(self.host, self.port, local_hostname=domain, timeout=15)
            with smtp:
                if self.tls == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                if self.user:
                    smtp.login(self.user, self.password)
                smtp.send_message(msg)
        except (OSError, smtplib.SMTPException) as e:
            raise MailError(f"could not send mail through {self.host}:{self.port} ({type(e).__name__})") from None


class Outbox:
    """Keeps mail instead of sending it (tests)."""

    def __init__(self):
        self.sent: list[dict] = []

    def send(self, to: str, subject: str, text: str) -> None:
        self.sent.append({"to": to, "subject": subject, "text": text})
