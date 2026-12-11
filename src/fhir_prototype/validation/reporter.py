import logging
from abc import ABC, abstractmethod
from typing import Any

logger = logging.getLogger(__name__)


class ValidationReporter(ABC):
  """Writes the messages of a validator, linked to their resources by link_messages."""

  @abstractmethod
  def report(self, name: str, by_full_url: dict[str, list[dict[str, Any]]], bundle_messages: list[dict[str, Any]]) -> None: ...


# Information messages are logged with INFO, so they are hidden unless the log level is lowered.
LOG_LEVELS = {"fatal": logging.ERROR, "error": logging.ERROR, "warning": logging.WARNING}


def _line(name: str, where: str, issue: dict[str, Any]) -> str:
  severity = issue.get("severity", "")
  text = issue.get("details", {}).get("text", "")
  path = (issue.get("expression") or issue.get("location") or [""])[0]
  return f"{name}: {severity} {where} {path}: {text}" if path else f"{name}: {severity} {where}: {text}"


class ConsoleReporter(ValidationReporter):
  """Writes one log line per message, with the log level of its severity."""

  def report(self, name: str, by_full_url: dict[str, list[dict[str, Any]]], bundle_messages: list[dict[str, Any]]) -> None:
    linked = [(full_url, issue) for full_url, issues in by_full_url.items() for issue in issues]
    for where, issue in linked + [("bundle", issue) for issue in bundle_messages]:
      logger.log(LOG_LEVELS.get(issue.get("severity", ""), logging.INFO), "%s", _line(name, where, issue))
