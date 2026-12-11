"""Shared configuration defaults and validation for Messy File Organizer.

Both the GUI and the watcher load the same JSON file, so they must agree on
what a valid configuration looks like. This module fills in missing keys,
repairs wrong types and drops values that would otherwise crash the app.
"""

import copy
import os
import re

TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def default_config():
    downloads_folder = os.path.join(os.path.expanduser("~"), "Downloads")
    return {
        "downloads_folder": downloads_folder,
        "folders": {
            "Documents": os.path.join(downloads_folder, "Documents"),
            "Apps": os.path.join(downloads_folder, "Apps"),
            "Images": os.path.join(downloads_folder, "Images"),
            "Videos": os.path.join(downloads_folder, "Videos"),
            "Archives": os.path.join(downloads_folder, "Archives"),
            "Music": os.path.join(downloads_folder, "Music"),
            "Other": os.path.join(downloads_folder, "Other"),
        },
        "default_folder_mappings": {
            ".md": "Documents",
            ".json": "Documents",
            ".log": "Documents",
        },
        "file_types": {
            "Documents": [".pdf", ".docx", ".doc", ".txt", ".pptx", ".ppt", ".xlsx", ".xls"],
            "Apps": [".exe", ".msi"],
            "Images": [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"],
            "Videos": [".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv"],
            "Archives": [".zip", ".rar", ".tar.gz", ".tar.xz", ".gz", ".7z", ".dmg", ".iso", ".pak", ".tgz",
                         ".tar.Z", ".tar.bz2", ".tbz2", ".tar.lz", ".tlz", ".txz", ".tar.zst"],
            "Music": [".mp3", ".wav", ".aac", ".flac", ".ogg"],
        },
        "notifications": True,
        "minimize_to_tray": True,
        "monitoring_enabled": True,
        "scheduled_organization": {
            "enabled": False,
            "frequency": "daily",
            "time": "00:00",
        },
        "duplicate_detection": {
            "enabled": False,
            "action": "notify",
        },
        "retry_attempts": 3,
        "retry_delay": 2,
        "icon_path": "mfo.png",
    }


def _as_bool(value, default):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    return default


def _as_int(value, default, minimum, maximum):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _clean_extension(extension):
    extension = extension.strip().lower()
    if extension and not extension.startswith("."):
        extension = "." + extension
    return extension


def normalize_config(config):
    """Return a validated copy of *config* with missing or bad values repaired."""
    defaults = default_config()
    if not isinstance(config, dict):
        return defaults

    normalized = copy.deepcopy(config)

    downloads_folder = normalized.get("downloads_folder")
    if not isinstance(downloads_folder, str) or not downloads_folder.strip():
        downloads_folder = defaults["downloads_folder"]
    normalized["downloads_folder"] = downloads_folder.strip()

    folders = normalized.get("folders")
    if not isinstance(folders, dict):
        folders = {}
    clean_folders = {}
    for name, path in folders.items():
        if isinstance(name, str) and name.strip() and isinstance(path, str) and path.strip():
            clean_folders[name] = path
    for name in defaults["folders"]:
        clean_folders.setdefault(name, os.path.join(normalized["downloads_folder"], name))
    normalized["folders"] = clean_folders

    file_types = normalized.get("file_types")
    if not isinstance(file_types, dict):
        file_types = {}
    clean_file_types = {}
    for category, extensions in file_types.items():
        if category not in clean_folders or not isinstance(extensions, list):
            continue
        clean_extensions = []
        for extension in extensions:
            if isinstance(extension, str) and extension.strip():
                extension = _clean_extension(extension)
                if extension not in clean_extensions:
                    clean_extensions.append(extension)
        clean_file_types[category] = clean_extensions
    for category in clean_folders:
        clean_file_types.setdefault(category, [])
    normalized["file_types"] = clean_file_types

    mappings = normalized.get("default_folder_mappings")
    if not isinstance(mappings, dict):
        mappings = {}
    clean_mappings = {}
    for extension, category in mappings.items():
        if not isinstance(extension, str) or not extension.strip():
            continue
        if not isinstance(category, str) or category not in clean_folders:
            continue
        clean_mappings[_clean_extension(extension)] = category
    normalized["default_folder_mappings"] = clean_mappings

    normalized["notifications"] = _as_bool(normalized.get("notifications"), defaults["notifications"])
    normalized["minimize_to_tray"] = _as_bool(normalized.get("minimize_to_tray"), defaults["minimize_to_tray"])
    normalized["monitoring_enabled"] = _as_bool(normalized.get("monitoring_enabled"), defaults["monitoring_enabled"])
    normalized["retry_attempts"] = _as_int(normalized.get("retry_attempts"), defaults["retry_attempts"], 1, 10)
    normalized["retry_delay"] = _as_int(normalized.get("retry_delay"), defaults["retry_delay"], 1, 30)

    icon_path = normalized.get("icon_path")
    normalized["icon_path"] = icon_path if isinstance(icon_path, str) and icon_path.strip() else defaults["icon_path"]

    schedule = normalized.get("scheduled_organization")
    if not isinstance(schedule, dict):
        schedule = {}
    schedule["enabled"] = _as_bool(schedule.get("enabled"), defaults["scheduled_organization"]["enabled"])
    if schedule.get("frequency") not in ("daily", "weekly", "monthly"):
        schedule["frequency"] = defaults["scheduled_organization"]["frequency"]
    schedule_time = schedule.get("time")
    if not isinstance(schedule_time, str) or not TIME_PATTERN.match(schedule_time):
        schedule["time"] = defaults["scheduled_organization"]["time"]
    normalized["scheduled_organization"] = schedule

    duplicates = normalized.get("duplicate_detection")
    if not isinstance(duplicates, dict):
        duplicates = {}
    duplicates["enabled"] = _as_bool(duplicates.get("enabled"), defaults["duplicate_detection"]["enabled"])
    if duplicates.get("action") not in ("notify", "move", "delete"):
        duplicates["action"] = defaults["duplicate_detection"]["action"]
    normalized["duplicate_detection"] = duplicates

    return normalized
