"""Colour themes for the GUI.

To add a theme, add one entry to THEMES. Every key below must be present.
The name becomes a valid value for `iris -set appearance <name>`.

  bg         window / surface colour (neumorphism needs surfaces = background)
  light      highlight shadow, RGBA (top-left)
  dark       depth shadow, RGBA (bottom-right)
  inset      fill of pressed / inset areas (inputs, tracks)
  field      fill of combo boxes and spin boxes
  text       main text
  muted      secondary text
  accent     primary accent (gradient start)
  accent2    gradient end
  danger     errors / recording indicator
  scroll     scrollbar handle
  knob       switch knob when off
"""
from __future__ import annotations

THEMES: dict[str, dict] = {
    "light": {
        "bg": "#E4E9F1",
        "light": (255, 255, 255, 235),
        "dark": (166, 178, 199, 210),
        "inset": "#DFE5EE",
        "field": "#DCE2EC",
        "text": "#3E4A61",
        "muted": "#8793A8",
        "accent": "#7A5CFA",
        "accent2": "#4CB8F5",
        "danger": "#E0607E",
        "scroll": "#C5CEDC",
        "knob": "#F4F6FA",
    },
    "dark": {
        "bg": "#2A2E37",
        "light": (62, 68, 82, 200),
        "dark": (14, 16, 21, 225),
        "inset": "#262A32",
        "field": "#23272F",
        "text": "#DCE1EC",
        "muted": "#8D96A9",
        "accent": "#9A85FF",
        "accent2": "#4CC4F7",
        "danger": "#F2728F",
        "scroll": "#454B59",
        "knob": "#5F677A",
    },
}

DEFAULT_THEME = "light"
