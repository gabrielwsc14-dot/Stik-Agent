"""Paleta e tipografia compartilhadas do Stik Agent."""

BG = "#090b0e"
SURFACE = "#11151b"
SURFACE_RAISED = "#171d25"
CODE_BG = "#0c1015"
CODE_HEADER = "#121820"
BORDER = "#26313c"
TEXT = "#e7edf4"
MUTED = "#8997a6"
ACCENT = "#40d9b2"
ACCENT_SOFT = "#173a34"
SUCCESS = "#6ee7a8"
ERROR = "#ff7185"
WARNING = "#f4bd6b"

FONT = "DejaVu Sans"
MONO = "DejaVu Sans Mono"


def configure(root):
    root.configure(bg=BG)
    root.option_add("*Font", (FONT, 10))
    root.option_add("*Menu.background", SURFACE)
    root.option_add("*Menu.foreground", TEXT)
    root.option_add("*Menu.activeBackground", ACCENT_SOFT)
    root.option_add("*Menu.activeForeground", TEXT)
    root.option_add("*Entry.background", SURFACE_RAISED)
    root.option_add("*Entry.foreground", TEXT)
    root.option_add("*Entry.insertBackground", TEXT)
    root.option_add("*Entry.highlightColor", ACCENT)
