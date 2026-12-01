"""寄信：緊急通知、排程失敗／恢復、報告太久沒更新，都用這一支。

設定在 .env：SMTP_HOST、SMTP_PORT、MAIL_USER、MAIL_APP_PASSWORD、MAIL_TO。
不會印出 .env 的內容；錯誤訊息裡如果出現密碼會先遮掉。
"""

import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
MAIL_KEYS = ["SMTP_HOST", "SMTP_PORT", "MAIL_USER", "MAIL_APP_PASSWORD", "MAIL_TO"]
REPORT_URL = "https://ainewseveryday123.github.io/a-board-tracker/"


class MailError(Exception):
    """寄不出去。訊息裡不會有密碼。"""


def read_settings():
    if not ENV_FILE.exists():
        raise MailError("找不到 .env，沒辦法寄信。")
    values = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key in MAIL_KEYS:
            values[key] = value.strip().strip('"').strip("'")
    missing = [k for k in MAIL_KEYS if not values.get(k)]
    if missing:
        raise MailError(f".env 裡少了寄信設定（或是空的）：{'、'.join(missing)}")
    if not values["SMTP_PORT"].isdigit():
        raise MailError(".env 的 SMTP_PORT 應該是數字。")
    return values


def send(mails):
    """mails 是 [(標題, 內文), ...]，用同一個連線寄出。失敗丟 MailError。"""
    settings = read_settings()
    host, port = settings["SMTP_HOST"], int(settings["SMTP_PORT"])
    password = settings["MAIL_APP_PASSWORD"]
    try:
        context = ssl.create_default_context()
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls(context=context)
        with server:
            server.login(settings["MAIL_USER"], password)
            for subject, body in mails:
                msg = EmailMessage()
                msg["Subject"] = subject
                msg["From"] = settings["MAIL_USER"]
                msg["To"] = settings["MAIL_TO"]
                msg.set_content(body)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise MailError("寄信失敗：信箱或應用程式密碼不對（Gmail 要用「應用程式密碼」，不是登入密碼）。") from None
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"寄信失敗：{type(e).__name__} {str(e).replace(password, '［已遮蔽］')[:300]}") from None
