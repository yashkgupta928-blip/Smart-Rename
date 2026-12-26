"""Colours and the look of the window."""
from __future__ import annotations

from tkinter import ttk

DARK = dict(bg="#1e1f22", fg="#e6e6e6", field="#2b2d31", accent="#3b82f6", dim="#8a8d93", sel="#2f4a7a",
            warn="#e5a550")
LIGHT = dict(bg="#f2f2f2", fg="#1a1a1a", field="#ffffff", accent="#2563eb", dim="#6b6e75", sel="#cfe0ff",
             warn="#b45309")
ON, OFF, DOT = "\u2611", "\u2610", "\u25cf"


def apply(root, c: dict, table, side, menus) -> None:
    """Style every widget, in the dark or light palette c."""
    st = ttk.Style(root)
    root.configure(bg=c["bg"])
    st.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["field"],
                 bordercolor=c["field"], lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["bg"])
    st.configure("TButton", padding=(10, 5), background=c["field"], foreground=c["fg"])
    st.map("TButton", background=[("active", c["sel"])], foreground=[("disabled", c["dim"])])
    st.configure("Accent.TButton", background=c["accent"], foreground="#ffffff")
    st.map("Accent.TButton", background=[("disabled", c["field"]), ("active", c["accent"])],
           foreground=[("disabled", c["dim"])])
    st.configure("TCheckbutton", background=c["bg"], foreground=c["fg"])
    st.map("TCheckbutton", background=[("active", c["bg"])])
    st.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"], insertcolor=c["fg"])
    st.configure("TCombobox", fieldbackground=c["field"], background=c["field"], foreground=c["fg"],
                 arrowcolor=c["fg"], insertcolor=c["fg"])
    st.map("TCombobox", fieldbackground=[("readonly", c["field"])], foreground=[("readonly", c["fg"])])
    root.option_add("*TCombobox*Listbox.background", c["field"])
    root.option_add("*TCombobox*Listbox.foreground", c["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["sel"])
    st.configure("Treeview", background=c["field"], fieldbackground=c["field"],
                 foreground=c["fg"], rowheight=26, borderwidth=0)
    st.map("Treeview", background=[("selected", c["sel"])], foreground=[("selected", c["fg"])])
    st.configure("Treeview.Heading", background=c["bg"], foreground=c["fg"], relief="flat", padding=6)
    st.map("Treeview.Heading", background=[("active", c["bg"])])
    st.configure("Vertical.TScrollbar", background=c["field"], troughcolor=c["bg"],
                 arrowcolor=c["fg"], bordercolor=c["bg"], lightcolor=c["field"], darkcolor=c["field"])
    st.map("Vertical.TScrollbar", background=[("active", c["sel"])])
    st.configure("TNotebook", background=c["bg"], bordercolor=c["field"])
    st.configure("TNotebook.Tab", background=c["field"], foreground=c["fg"], padding=(12, 5))
    st.map("TNotebook.Tab", background=[("selected", c["sel"])])
    st.configure("Dim.TLabel", foreground=c["dim"])
    st.configure("Warn.TLabel", foreground=c["warn"])
    st.configure("TPanedwindow", background=c["bg"])
    table.tag_configure("skip", foreground=c["dim"])
    table.tag_configure("off", foreground=c["dim"])
    table.tag_configure("guess", foreground=c["warn"])
    side.tag_configure("dummy", foreground=c["dim"])
    for m in menus:
        m.configure(bg=c["field"], fg=c["fg"], activebackground=c["sel"], activeforeground=c["fg"],
                    selectcolor=c["fg"], bd=0)

