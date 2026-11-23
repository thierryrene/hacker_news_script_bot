"""Decorative emoji for dashboard labels that also have visible text."""

from html import escape

SUCCESS = "✅"
WARNING = "⚠️"
ERROR = "❌"
WAITING = "⏳"
DRAFT = "📝"


def emoji(symbol):
    if not symbol:
        return ""
    return f'<span class="feedback-emoji" aria-hidden="true">{escape(symbol)}</span> '
