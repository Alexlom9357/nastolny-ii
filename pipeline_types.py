from dataclasses import dataclass, field
from typing import Literal, Optional

IntentKind = Literal[
    "open_app",
    "close_app",
    "focus_window",
    "click",
    "hover",
    "type",
    "dictate",
    "key",
    "mouse",
    "window_media",
    "browser_search",
    "browser_history",
    "web_answer",
    "inspect_screen",
    "mode",
    "list_buttons",
    "click_numbered",
    "voice_setting",
    "sleep",
    "wake_up",
    "ask_clarify",
    "remember",
    "confirm",
    "cancel",
    "stop",
    "chat",
]


@dataclass(frozen=True)
class Utterance:
    text: str
    confidence: float
    started_at: float
    ended_at: float
    during_tts: bool = False
    from_voice: bool = False


@dataclass(frozen=True)
class Intent:
    kind: IntentKind
    target: str = ""
    text: str = ""
    send: bool = False
    double_click: bool = False
    right_click: bool = False
    risky: bool = False
    extra: dict = field(default_factory=dict)
    source: Literal["regex", "llm"] = "regex"


@dataclass(frozen=True)
class UIElement:
    name: str
    x: int
    y: int
    via: Literal["uia", "ocr", "learned", "spatial"]
    control_type: str = ""
    hwnd: int = 0
    score: float = 1.0


@dataclass
class ActionResult:
    ok: bool
    spoken: str
    element: Optional[UIElement] = None
    risky: bool = False


@dataclass(frozen=True)
class ScreenEvent:
    ts: float
    hwnd: int
    proc: str
    title: str
    elements: tuple[UIElement, ...] = field(default_factory=tuple)
