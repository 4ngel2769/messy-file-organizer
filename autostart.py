"""Start-at-login helpers for Windows and Linux."""

import os
import sys

WINDOWS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WINDOWS_NAME = "MessyFileOrganizer"
LINUX_DESKTOP_PATH = os.path.join(
    os.path.expanduser("~"), ".config", "autostart", "messy-file-organizer.desktop"
)

# Module-level flags so the Linux path can be exercised from Windows in tests.
WINDOWS = os.name == "nt"
LINUX = sys.platform.startswith("linux")


def _launch_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" "{os.path.abspath(sys.argv[0])}"'


def is_autostart_enabled():
    if WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_KEY) as key:
                winreg.QueryValueEx(key, WINDOWS_NAME)
                return True
        except OSError:
            return False
    if LINUX:
        return os.path.exists(LINUX_DESKTOP_PATH)
    return False


def set_autostart(enabled):
    """Enable or disable starting with the session. Returns False if unsupported."""
    if WINDOWS:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, WINDOWS_NAME, 0, winreg.REG_SZ, _launch_command())
            else:
                try:
                    winreg.DeleteValue(key, WINDOWS_NAME)
                except FileNotFoundError:
                    pass
        return True

    if LINUX:
        if enabled:
            os.makedirs(os.path.dirname(LINUX_DESKTOP_PATH), exist_ok=True)
            entry = (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Messy File Organizer\n"
                "Comment=Keep your Downloads folder tidy\n"
                f"Exec={_launch_command()}\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n"
            )
            with open(LINUX_DESKTOP_PATH, "w", encoding="utf-8") as file:
                file.write(entry)
        elif os.path.exists(LINUX_DESKTOP_PATH):
            os.remove(LINUX_DESKTOP_PATH)
        return True

    return False
