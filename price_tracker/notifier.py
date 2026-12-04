from __future__ import annotations

import base64
import smtplib
import subprocess
import sys
from email.message import EmailMessage
from html import escape as html_escape
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from price_tracker.db import Database

CURRENCY_PREFIX = {
    "INR": "₹",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
}


def format_price(price: float | None, currency: str = "INR") -> str:
    if price is None:
        return "—"
    symbol = CURRENCY_PREFIX.get(currency.upper(), f"{currency.upper()} ")
    return f"{symbol}{price:,.2f}"


class NotificationService:
    """Dispatches in-app, Windows desktop toast, and SMTP email notifications."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def send_windows_toast(self, title: str, message: str) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "Windows toast notifications are only supported on Windows."

        safe_title = xml_escape(title[:120])
        safe_message = xml_escape(message[:300])
        ps_title = title[:120].replace("'", "''")
        ps_message = message[:300].replace("'", "''")
        ps_script = f"""
$sent = $false
try {{
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
    $template = @"
<toast>
  <visual>
    <binding template="ToastGeneric">
      <text>{safe_title}</text>
      <text>{safe_message}</text>
    </binding>
  </visual>
</toast>
"@
    $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
    $xml.LoadXml($template)
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
    $appId = "{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe"
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
    $sent = $true
}} catch {{
    $sent = $false
}}

if (-not $sent) {{
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $notify = New-Object System.Windows.Forms.NotifyIcon
    $notify.Icon = [System.Drawing.SystemIcons]::Information
    $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info
    $notify.BalloonTipTitle = '{ps_title}'
    $notify.BalloonTipText = '{ps_message}'
    $notify.Visible = $true
    $notify.ShowBalloonTip(5000)
    Start-Sleep -Seconds 3
    $notify.Dispose()
}}
"""
        encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-EncodedCommand",
                    encoded,
                ],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                return True, ""
            return False, (proc.stderr or proc.stdout or f"PowerShell exited with {proc.returncode}").strip()
        except Exception as exc:
            return False, str(exc)

    def send_email(
        self,
        settings: dict[str, str],
        *,
        subject: str,
        plain_body: str,
        html_body: str,
    ) -> tuple[bool, str]:
        host = settings.get("smtp_host", "").strip()
        port = int(settings.get("smtp_port") or 587)
        username = settings.get("smtp_username", "").strip()
        password = settings.get("smtp_password", "")
        email_from = settings.get("email_from", "").strip() or username
        email_to = settings.get("email_to", "").strip()
        use_ssl = settings.get("smtp_use_ssl", "false").lower() == "true" or port == 465

        if not host or not email_to:
            return False, "SMTP host and recipient email are required."

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = email_from or "price-tracker@localhost"
        msg["To"] = email_to
        msg.set_content(plain_body)
        msg.add_alternative(html_body, subtype="html")

        try:
            if use_ssl:
                with smtplib.SMTP_SSL(host, port, timeout=15) as server:
                    if username and password:
                        server.login(username, password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=15) as server:
                    server.ehlo()
                    server.starttls()
                    server.ehlo()
                    if username and password:
                        server.login(username, password)
                    server.send_message(msg)
            return True, ""
        except Exception as exc:
            return False, str(exc)

    def notify_price_alert(
        self,
        *,
        product: dict[str, Any],
        trigger_type: str,
        old_price: float | None,
        new_price: float,
    ) -> dict[str, Any]:
        settings = self.db.get_settings()
        currency = product.get("currency", "INR")
        name = product["name"]
        new_str = format_price(new_price, currency)
        old_str = format_price(old_price, currency)

        if trigger_type == "goal_reached":
            title = f"Goal Price Reached: {name[:60]}"
            target_str = format_price(product.get("target_price"), currency)
            message = f"Now {new_str} (goal: {target_str}"
            if old_price is not None and old_price > new_price:
                message += f", was {old_str}"
            message += f") on {product['site'].title()}."
        else:
            drop_pct = ((old_price - new_price) / old_price * 100.0) if old_price else 0.0
            title = f"Price Drop ({drop_pct:.1f}%): {name[:55]}"
            message = f"Dropped from {old_str} to {new_str} on {product['site'].title()}."

        channels_sent = ["in_app"]

        if settings.get("toast_enabled", "true").lower() == "true":
            ok, _ = self.send_windows_toast(title, message)
            if ok:
                channels_sent.append("toast")

        if settings.get("email_enabled", "false").lower() == "true":
            plain = (
                f"{title}\n\n"
                f"{message}\n\n"
                f"Product: {name}\n"
                f"Store: {product['site'].title()}\n"
                f"Current Price: {new_str}\n"
                f"Previous Price: {old_str}\n"
                f"Link: {product['url']}\n"
            )
            html_body = f"""
            <div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:0 auto;padding:20px;border:1px solid #e2e8f0;border-radius:12px;">
              <h2 style="margin:0 0 12px;color:#0f172a;">{html_escape(title)}</h2>
              <p style="font-size:15px;color:#334155;line-height:1.5;">{html_escape(message)}</p>
              <table style="width:100%;border-collapse:collapse;margin:16px 0;font-size:14px;">
                <tr><td style="padding:6px 0;color:#64748b;">Product</td><td style="padding:6px 0;font-weight:600;">{html_escape(name)}</td></tr>
                <tr><td style="padding:6px 0;color:#64748b;">Store</td><td style="padding:6px 0;">{html_escape(product['site'].title())}</td></tr>
                <tr><td style="padding:6px 0;color:#64748b;">Current Price</td><td style="padding:6px 0;font-weight:700;color:#059669;">{html_escape(new_str)}</td></tr>
                <tr><td style="padding:6px 0;color:#64748b;">Previous Price</td><td style="padding:6px 0;">{html_escape(old_str)}</td></tr>
              </table>
              <a href="{html_escape(product['url'])}" style="display:inline-block;background:#2563eb;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:600;">View Product</a>
            </div>
            """
            ok, _ = self.send_email(settings, subject=title, plain_body=plain, html_body=html_body)
            if ok:
                channels_sent.append("email")

        record = self.db.add_notification(
            product_id=product["id"],
            trigger_type=trigger_type,
            title=title,
            message=message,
            old_price=old_price,
            new_price=new_price,
            channels_sent=channels_sent,
        )
        self.db.mark_product_notified(product["id"])
        return record
