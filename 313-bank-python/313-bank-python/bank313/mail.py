"""Sending email.

MAIL_MODE=console  writes the whole message, including any link, to the application
                   log. Fine for local use and demos. The links contain live tokens,
                   so anyone who can read the logs can use them.
MAIL_MODE=smtp     sends through a real SMTP server (SMTP_HOST, SMTP_PORT, ...).
MAIL_MODE=memory   keeps messages in a list. Used by the tests.
"""
import logging
import smtplib
from email.message import EmailMessage

log = logging.getLogger("bank313.mail")
OUTBOX = []   # only used in memory mode


def send_mail(config, to, subject, body):
    if config.mail_mode == "memory":
        OUTBOX.append({"to": to, "subject": subject, "body": body})
        return
    if config.mail_mode == "console":
        log.info("MAIL to=%s subject=%r\n%s", to, subject, body)
        return
    message = EmailMessage()
    message["From"] = config.mail_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=10) as server:
        server.starttls()
        if config.smtp_user:
            server.login(config.smtp_user, config.smtp_password)
        server.send_message(message)
