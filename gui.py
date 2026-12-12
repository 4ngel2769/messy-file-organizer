import os
import sys
import json
import shutil
import subprocess
import tempfile
import threading
from collections import defaultdict
from types import SimpleNamespace
from autostart import is_autostart_enabled, set_autostart as apply_autostart
from config_utils import default_config, normalize_config
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QLabel, QLineEdit, QPushButton, QFileDialog,
                             QFormLayout, QCheckBox, QSpinBox, QListWidget,
                             QListWidgetItem, QMessageBox, QInputDialog, QScrollArea,
                             QAction, QMenu, QProgressBar, QTableWidget, QTableWidgetItem,
                             QHeaderView, QTimeEdit, QComboBox,
                             QDialog, QDialogButtonBox, QSystemTrayIcon, QFrame,
                             QStackedWidget)
from PyQt5.QtCore import Qt, QSize, QSettings, QDateTime, QTime, QTimer, pyqtSignal
from PyQt5.QtGui import QIcon, QFontDatabase


def apply_windows_title_bar(widget, dark_mode):
    """Match the native Windows title bar to the app theme."""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_int(1 if dark_mode else 0)
        # 20 on Windows 10 1809+, 19 on older builds.
        for attribute in (20, 19):
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(dark), ctypes.sizeof(dark))
        # Windows 11 also lets us set the exact caption and text colors.
        caption, text = (0x000D0D0D, 0x00EDEDED) if dark_mode else (0x00EFEFEF, 0x00161616)
        for attribute, color in ((35, caption), (36, text)):
            value = ctypes.c_uint(color)
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


class NewCategoryDialog(QDialog):
    def __init__(self, downloads_folder, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add New Category")
        self.setMinimumWidth(420)
        self.downloads_folder = downloads_folder
        self._path_edited = False

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Category name input
        name_layout = QVBoxLayout()
        name_label = QLabel("Category name")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Screenshots")
        name_layout.addWidget(name_label)
        name_layout.addWidget(self.name_edit)
        layout.addLayout(name_layout)

        # Path input and browse
        path_layout = QVBoxLayout()
        path_label = QLabel("Folder")
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.browse_button = QPushButton("Browse")
        self.browse_button.setObjectName("GhostButton")
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(self.browse_button)
        path_layout.addWidget(path_label)
        path_layout.addLayout(path_row)
        layout.addLayout(path_layout)

        # Dialog buttons
        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(self.button_box)

        # Connections
        self.name_edit.textChanged.connect(self.update_path)
        self.path_edit.textEdited.connect(self.mark_path_edited)
        self.browse_button.clicked.connect(self.browse_folder)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)

        # Set initial path
        self.update_path()
        apply_windows_title_bar(self, getattr(parent, "dark_mode", False))

    def mark_path_edited(self, text):
        self._path_edited = True

    def update_path(self):
        if self._path_edited:
            return
        name = self.name_edit.text().strip()
        if name:
            suggested = os.path.join(self.downloads_folder, name)
        else:
            suggested = self.downloads_folder
        self.path_edit.setText(suggested)

    def browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Folder", self.path_edit.text())
        if folder:
            self._path_edited = True
            self.path_edit.setText(folder)

    def get_values(self):
        return self.name_edit.text().strip(), self.path_edit.text().strip()

class MessyFileOrganizerGUI(QMainWindow):
    duplicate_scan_progress = pyqtSignal(int)
    duplicate_scan_results = pyqtSignal(list)
    duplicate_scan_error = pyqtSignal(str)
    duplicate_scan_finished = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Messy File Organizer")
        self.setMinimumSize(980, 640)
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(max(980, int(available.width() * 0.72)), max(980, available.width()))
            height = min(max(640, int(available.height() * 0.78)), max(640, available.height()))
            self.resize(width, height)
            self.move(max(0, available.center().x() - width // 2),
                      max(0, available.center().y() - height // 2))
        self.tray_icon = None
        self.organizer = None
        self._force_quit = False
        self._scan_running = False
        self.duplicate_scan_progress.connect(self._on_duplicate_progress)
        self.duplicate_scan_results.connect(self._on_duplicate_results)
        self.duplicate_scan_error.connect(self._on_duplicate_error)
        self.duplicate_scan_finished.connect(self._on_duplicate_scan_finished)

        app = QApplication.instance()
        if app is not None:
            app.setStyle("Fusion")

        # Use the bundled font when it is available.
        font_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Sen.ttf")
        if os.path.exists(font_path):
            QFontDatabase.addApplicationFont(font_path)
        
        # Load icon if available
        icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mfo.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        
        # Initialize config path
        user_home = os.path.expanduser("~")
        config_dir = os.path.join(user_home, '.config', 'mfo')
        os.makedirs(config_dir, exist_ok=True)
        self.config_path = os.path.join(config_dir, 'config.json')
        
        # Initialize theme settings
        self.settings = QSettings("MessyFileOrganizer", "AppSettings")
        self._use_system_theme = self._setting_bool("use_system_theme", False)
        dark_default = self.is_system_dark_mode() if self._use_system_theme else True
        self.dark_mode = self._setting_bool("dark_mode", dark_default)
        
        # Load or create config
        self.load_config()
        
        # Load stylesheet based on theme
        self.load_stylesheet()
        
        # Setup UI
        self.setup_ui()
        self.setup_tray()
        self.setup_organizer()
        self.schedule_timer = QTimer(self)
        self.schedule_timer.setInterval(60 * 1000)
        self.schedule_timer.timeout.connect(self.check_schedule)
        self.schedule_timer.start()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown_organizer)
    
    def _setting_bool(self, key, default):
        value = self.settings.value(key, default)
        if isinstance(value, bool):
            return value
        return str(value).lower() == "true"

    def is_system_dark_mode(self):
        """Best-effort check of the desktop's dark-mode preference."""
        if os.name == "nt":
            try:
                import winreg
                registry = winreg.ConnectRegistry(None, winreg.HKEY_CURRENT_USER)
                key = winreg.OpenKey(registry, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return value == 0  # 0 means dark mode is enabled
            except Exception:
                return False
        try:
            result = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True, text=True, timeout=2
            )
            if "dark" in (result.stdout or "").lower():
                return True
            result = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"],
                capture_output=True, text=True, timeout=2
            )
            return "dark" in (result.stdout or "").lower()
        except Exception:
            return False
        
    def load_stylesheet(self):
        """Load and apply the application stylesheet based on theme"""
        base_path = os.path.dirname(os.path.abspath(__file__))
        if self.dark_mode:
            style_path = os.path.join(base_path, "style_dark.qss")
        else:
            style_path = os.path.join(base_path, "style_light.qss")
        if os.path.exists(style_path):
            with open(style_path, "r", encoding="utf-8") as f:
                self.setStyleSheet(f.read())
        else:
            self.setStyleSheet("")  # fallback: no style
        self.apply_title_bar_theme()

    def apply_title_bar_theme(self):
        apply_windows_title_bar(self, self.dark_mode)
    
    def load_config(self):
        if not os.path.exists(self.config_path):
            self.create_default_config()
        try:
            with open(self.config_path, 'r', encoding='utf-8-sig') as file:
                raw_config = json.load(file)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to load configuration file: {e}")
            corrupt_path = self.config_path + ".corrupt"
            try:
                shutil.copy(self.config_path, corrupt_path)
            except Exception:
                corrupt_path = None
            self.create_default_config()
            with open(self.config_path, 'r', encoding='utf-8-sig') as file:
                raw_config = json.load(file)
            if corrupt_path:
                QMessageBox.information(self, "Configuration Reset",
                                        f"A copy of the unreadable configuration was kept at:\n{corrupt_path}")
        self.config = normalize_config(raw_config)
    
    def create_default_config(self):
        with open(self.config_path, 'w', encoding='utf-8') as file:
            json.dump(default_config(), file, indent=4)
        print(f"Default configuration file created at: {self.config_path}")
    
    def setup_ui(self):
        current_page = self.pages.currentIndex() if hasattr(self, "pages") else 0

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        root = QVBoxLayout(central_widget)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.create_menu_bar()
        root.addWidget(self._build_header())

        body = QHBoxLayout()
        body.setContentsMargins(16, 14, 16, 6)
        body.setSpacing(14)
        body.addWidget(self._build_sidebar())

        self.pages = QStackedWidget()
        self.pages.addWidget(self.create_general_tab())
        self.pages.addWidget(self.create_categories_tab())
        self.pages.addWidget(self.create_extensions_tab())
        self.pages.addWidget(self.create_statistics_tab())
        self.pages.addWidget(self.create_tools_tab())
        self.pages.addWidget(self.create_advanced_tab())
        body.addWidget(self.pages, 1)
        root.addLayout(body, 1)

        root.addWidget(self._build_footer())

        current_page = max(0, min(current_page, self.pages.count() - 1))
        self.pages.setCurrentIndex(current_page)
        self.nav.setCurrentRow(current_page)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.currentRowChanged.connect(self.maybe_refresh_statistics)

    def maybe_refresh_statistics(self, index):
        if index == 3 and hasattr(self, "stats_table"):
            self.refresh_statistics()

    def _build_header(self):
        header = QWidget()
        header.setObjectName("Header")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(10)

        icon_label = QLabel()
        icon_label.setObjectName("AppIcon")
        pixmap = self.windowIcon().pixmap(28, 28)
        if not pixmap.isNull():
            icon_label.setPixmap(pixmap)
        layout.addWidget(icon_label)

        title_block = QVBoxLayout()
        title_block.setSpacing(1)
        title = QLabel("Messy File Organizer")
        title.setObjectName("AppTitle")
        subtitle = QLabel("A tidy downloads folder, without the busywork.")
        subtitle.setObjectName("AppSubtitle")
        title_block.addWidget(title)
        title_block.addWidget(subtitle)
        layout.addLayout(title_block)
        layout.addStretch()

        self.monitoring_status = QLabel("Starting up")
        self.monitoring_status.setObjectName("StatusPill")
        self.monitoring_status.setProperty("active", "false")
        layout.addWidget(self.monitoring_status)

        self.theme_button = QPushButton()
        self.theme_button.setObjectName("GhostButton")
        self.theme_button.clicked.connect(self.toggle_theme)
        layout.addWidget(self.theme_button)
        self._update_theme_button()
        return header

    def _build_sidebar(self):
        sidebar = QWidget()
        sidebar.setObjectName("SidebarPanel")
        sidebar.setFixedWidth(176)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        nav_label = QLabel("Settings")
        nav_label.setObjectName("NavLabel")
        layout.addWidget(nav_label)

        self.nav = QListWidget()
        self.nav.setObjectName("Sidebar")
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for label in ("General", "Categories", "Extensions", "Statistics", "Tools", "Advanced"):
            item = QListWidgetItem(label)
            item.setSizeHint(QSize(0, 34))
            self.nav.addItem(item)
        layout.addWidget(self.nav)
        layout.addStretch()
        return sidebar

    def _build_footer(self):
        footer = QWidget()
        footer.setObjectName("Footer")
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(16, 8, 16, 12)

        hint = QLabel("Settings are stored locally in your config file.")
        hint.setObjectName("Hint")
        layout.addWidget(hint)
        layout.addStretch()

        close_button = QPushButton("Close")
        close_button.setObjectName("GhostButton")
        close_button.clicked.connect(self.quit_application)
        save_button = QPushButton("Save changes")
        save_button.setObjectName("PrimaryButton")
        save_button.clicked.connect(self.save_config)
        layout.addWidget(close_button)
        layout.addWidget(save_button)
        return footer

    def _page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 6, 6)
        layout.setSpacing(12)
        scroll.setWidget(content)
        return scroll, layout

    def _page_header(self, layout, title, description):
        title_label = QLabel(title)
        title_label.setObjectName("PageTitle")
        description_label = QLabel(description)
        description_label.setObjectName("PageDescription")
        description_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(description_label)

    def _card(self, title, description=None):
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)

        title_label = QLabel(title)
        title_label.setObjectName("CardTitle")
        layout.addWidget(title_label)
        if description:
            description_label = QLabel(description)
            description_label.setObjectName("Hint")
            description_label.setWordWrap(True)
            layout.addWidget(description_label)
        return card, layout

    def _update_theme_button(self):
        if hasattr(self, "theme_button"):
            self.theme_button.setText("Light mode" if self.dark_mode else "Dark mode")

    def toggle_theme(self):
        self.change_theme(not self.dark_mode)
    
    def create_menu_bar(self):
        """Create the application menu bar"""
        if getattr(self, "_menu_created", False):
            return
        self._menu_created = True
        menu_bar = self.menuBar()
        
        # View menu
        view_menu = menu_bar.addMenu("View")
        
        # Theme action
        theme_menu = QMenu("Theme", self)
        view_menu.addMenu(theme_menu)
        
        # System theme action
        system_theme_action = QAction("Use System Theme", self)
        system_theme_action.setCheckable(True)
        system_theme_action.setChecked(True)
        system_theme_action.triggered.connect(self.use_system_theme)
        theme_menu.addAction(system_theme_action)
        
        # Light theme action
        light_theme_action = QAction("Light Theme", self)
        light_theme_action.triggered.connect(lambda: self.change_theme(False))
        theme_menu.addAction(light_theme_action)
        
        # Dark theme action
        dark_theme_action = QAction("Dark Theme", self)
        dark_theme_action.triggered.connect(lambda: self.change_theme(True))
        theme_menu.addAction(dark_theme_action)
    
    def use_system_theme(self):
        """Set theme based on system preference"""
        self._use_system_theme = True
        self.settings.setValue("use_system_theme", True)
        if hasattr(self, "system_theme_checkbox"):
            self.system_theme_checkbox.setChecked(True)
        self.change_theme(self.is_system_dark_mode())
    
    def change_theme(self, dark_mode):
        """Change the application theme"""
        if self.dark_mode == dark_mode:
            return
        self.dark_mode = dark_mode
        self.settings.setValue("dark_mode", dark_mode)
        self.load_stylesheet()
        self._update_theme_button()
        if hasattr(self, "dark_mode_checkbox"):
            self.dark_mode_checkbox.setChecked(dark_mode)
    
    def create_general_tab(self):
        page, layout = self._page()
        self._page_header(layout, "General", "Where files come from, where they go, and how the app behaves.")

        downloads_card, downloads_layout = self._card("Downloads folder", "New files are picked up from here.")
        downloads_row = QHBoxLayout()
        self.downloads_folder_edit = QLineEdit(self.config["downloads_folder"])
        browse_button = QPushButton("Browse")
        browse_button.setObjectName("GhostButton")
        browse_button.clicked.connect(self.browse_downloads_folder)
        downloads_row.addWidget(self.downloads_folder_edit, 1)
        downloads_row.addWidget(browse_button)
        downloads_layout.addLayout(downloads_row)
        layout.addWidget(downloads_card)

        organization_card, organization_layout = self._card(
            "File organization",
            "The watcher runs while this window is open, or in the tray after you close it."
        )
        self.monitoring_checkbox = QCheckBox("Sort new downloads automatically")
        self.monitoring_checkbox.setChecked(self.config.get("monitoring_enabled", True))
        self.monitoring_checkbox.toggled.connect(self.apply_monitoring_setting)
        organization_layout.addWidget(self.monitoring_checkbox)
        self.monitoring_detail = QLabel("")
        self.monitoring_detail.setObjectName("Hint")
        self.monitoring_detail.setWordWrap(True)
        organization_layout.addWidget(self.monitoring_detail)
        layout.addWidget(organization_card)

        notifications_card, notifications_layout = self._card(
            "Notifications", "A small popup when a file lands in its new home."
        )
        self.notifications_checkbox = QCheckBox("Show a notification when a file is moved")
        self.notifications_checkbox.setChecked(self.config["notifications"])
        notifications_layout.addWidget(self.notifications_checkbox)
        layout.addWidget(notifications_card)

        window_card, window_layout = self._card("Window behavior")
        self.minimize_to_tray_checkbox = QCheckBox("Keep running in the tray when I close the window")
        self.minimize_to_tray_checkbox.setChecked(self.config.get("minimize_to_tray", True))
        window_layout.addWidget(self.minimize_to_tray_checkbox)
        layout.addWidget(window_card)

        appearance_card, appearance_layout = self._card("Appearance", "Match the system, or pick a theme yourself.")
        self.system_theme_checkbox = QCheckBox("Match the system theme")
        self.system_theme_checkbox.setChecked(self._use_system_theme)
        self.system_theme_checkbox.toggled.connect(self.toggle_system_theme)
        appearance_layout.addWidget(self.system_theme_checkbox)

        self.dark_mode_checkbox = QCheckBox("Dark mode")
        self.dark_mode_checkbox.setChecked(self.dark_mode)
        self.dark_mode_checkbox.setEnabled(not self._use_system_theme)
        self.dark_mode_checkbox.toggled.connect(self.toggle_dark_mode)
        appearance_layout.addWidget(self.dark_mode_checkbox)
        layout.addWidget(appearance_card)

        startup_card, startup_layout = self._card("Startup", "Launch the app automatically when you sign in.")
        self.autostart_checkbox = QCheckBox("Start when I sign in")
        self.autostart_checkbox.setChecked(is_autostart_enabled())
        self.autostart_checkbox.setEnabled(os.name == "nt" or sys.platform.startswith("linux"))
        self.autostart_checkbox.toggled.connect(self.set_autostart)
        startup_layout.addWidget(self.autostart_checkbox)
        layout.addWidget(startup_card)

        layout.addStretch()
        return page

    def toggle_system_theme(self, checked):
        """Toggle between system theme and manual theme selection"""
        self._use_system_theme = checked
        self.settings.setValue("use_system_theme", checked)
        self.dark_mode_checkbox.setEnabled(not checked)
        if checked:
            is_dark = self.is_system_dark_mode()
            self.dark_mode_checkbox.setChecked(is_dark)
            self.change_theme(is_dark)
    
    def toggle_dark_mode(self, checked):
        """Toggle between dark and light mode"""
        if not self.system_theme_checkbox.isChecked():
            self.change_theme(checked)

    def set_autostart(self, enabled):
        try:
            if not apply_autostart(enabled):
                QMessageBox.warning(self, "Startup setting",
                                    "Starting with the system isn't supported on this platform.")
        except OSError as e:
            QMessageBox.warning(self, "Startup setting", f"Could not update the startup entry:\n{e}")
    
    def create_categories_tab(self):
        page, layout = self._page()
        self._page_header(layout, "Categories", "Each category is a folder. Files land in the first matching one.")

        categories_card, categories_layout = self._card(
            "Category folders", "Change a path to send a category somewhere else."
        )
        self.category_edits = {}
        for category, folder in self.config["folders"].items():
            row_layout = QHBoxLayout()
            category_label = QLabel(category)
            category_label.setObjectName("FieldLabel")
            category_label.setMinimumWidth(90)
            folder_edit = QLineEdit(folder)
            browse_button = QPushButton("Browse")
            browse_button.setObjectName("GhostButton")
            browse_button.setProperty("category", category)
            browse_button.clicked.connect(self.browse_category_folder)
            row_layout.addWidget(category_label)
            row_layout.addWidget(folder_edit, 1)
            row_layout.addWidget(browse_button)
            categories_layout.addLayout(row_layout)
            self.category_edits[category] = folder_edit

        add_category_button = QPushButton("Add category")
        add_category_button.setObjectName("GhostButton")
        add_category_button.clicked.connect(self.add_new_category)
        categories_layout.addWidget(add_category_button, 0, Qt.AlignLeft)
        layout.addWidget(categories_card)

        layout.addStretch()
        return page
    
    def create_extensions_tab(self):
        page, layout = self._page()
        self._page_header(layout, "Extensions", "Tell the app what kind of file lives in each category.")

        self.extension_lists = {}
        for category in self.config["file_types"].keys():
            card, card_layout = self._card(category)
            list_widget = QListWidget()
            list_widget.setMinimumHeight(110)
            for extension in self.config["file_types"][category]:
                list_widget.addItem(extension)
            card_layout.addWidget(list_widget)

            buttons_layout = QHBoxLayout()
            add_button = QPushButton("Add extension")
            add_button.setObjectName("GhostButton")
            add_button.setProperty("category", category)
            add_button.clicked.connect(self.add_extension)
            remove_button = QPushButton("Remove")
            remove_button.setObjectName("GhostButton")
            remove_button.setProperty("category", category)
            remove_button.clicked.connect(self.remove_extension)
            buttons_layout.addWidget(add_button)
            buttons_layout.addWidget(remove_button)
            buttons_layout.addStretch()
            card_layout.addLayout(buttons_layout)

            layout.addWidget(card)
            self.extension_lists[category] = list_widget

        mappings_card, mappings_layout = self._card(
            "Extension overrides",
            "Send one extension to a different category, whatever the lists above say."
        )
        self.default_mappings_list = QListWidget()
        self.default_mappings_list.setMinimumHeight(120)
        for ext, category in self.config.get("default_folder_mappings", {}).items():
            item = QListWidgetItem(f"{ext}  →  {category}")
            item.setData(Qt.UserRole, {"extension": ext, "category": category})
            self.default_mappings_list.addItem(item)
        mappings_layout.addWidget(self.default_mappings_list)

        mapping_buttons_layout = QHBoxLayout()
        add_mapping_button = QPushButton("Add override")
        add_mapping_button.setObjectName("GhostButton")
        add_mapping_button.clicked.connect(self.add_default_mapping)
        remove_mapping_button = QPushButton("Remove")
        remove_mapping_button.setObjectName("GhostButton")
        remove_mapping_button.clicked.connect(self.remove_default_mapping)
        mapping_buttons_layout.addWidget(add_mapping_button)
        mapping_buttons_layout.addWidget(remove_mapping_button)
        mapping_buttons_layout.addStretch()
        mappings_layout.addLayout(mapping_buttons_layout)

        layout.addWidget(mappings_card)
        layout.addStretch()
        return page
    
    def create_advanced_tab(self):
        page, layout = self._page()
        self._page_header(layout, "Advanced", "Retry behavior and a copy of your settings you can keep.")

        retry_card, retry_layout = self._card(
            "Retry settings", "What to do when a file is locked or disappears mid-move."
        )
        retry_form = QFormLayout()
        self.retry_attempts_spin = QSpinBox()
        self.retry_attempts_spin.setRange(1, 10)
        self.retry_attempts_spin.setValue(self.config["retry_attempts"])
        retry_form.addRow("Attempts", self.retry_attempts_spin)
        self.retry_delay_spin = QSpinBox()
        self.retry_delay_spin.setRange(1, 30)
        self.retry_delay_spin.setValue(self.config["retry_delay"])
        retry_form.addRow("Delay between attempts (seconds)", self.retry_delay_spin)
        retry_layout.addLayout(retry_form)
        layout.addWidget(retry_card)

        backup_card, backup_layout = self._card(
            "Backup and restore", "Save a copy of your settings, or bring one back."
        )
        backup_button = QPushButton("Back up configuration")
        backup_button.setObjectName("GhostButton")
        backup_button.clicked.connect(self.backup_config)
        backup_layout.addWidget(backup_button)
        restore_button = QPushButton("Restore configuration")
        restore_button.setObjectName("GhostButton")
        restore_button.clicked.connect(self.restore_config)
        backup_layout.addWidget(restore_button)
        layout.addWidget(backup_card)

        layout.addStretch()
        return page
    
    def browse_downloads_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Downloads Folder", self.downloads_folder_edit.text())
        if folder:
            self.downloads_folder_edit.setText(folder)
    
    def browse_category_folder(self):
        sender = self.sender()
        category = sender.property("category")
        current_path = self.category_edits[category].text()
        folder = QFileDialog.getExistingDirectory(self, f"Select Folder for {category}", current_path)
        if folder:
            self.category_edits[category].setText(folder)
    
    def add_new_category(self):
        dialog = NewCategoryDialog(self.downloads_folder_edit.text(), self)
        if dialog.exec_() == QDialog.Accepted:
            category, folder = dialog.get_values()
            if not category:
                QMessageBox.warning(self, "Invalid Name", "Category name cannot be empty.")
                return
            if category in self.config["folders"]:
                QMessageBox.warning(self, "Category Exists", "This category already exists.")
                return
            if not folder:
                QMessageBox.warning(self, "Invalid Path", "Folder path cannot be empty.")
                return
            # Add to config
            self.config["folders"][category] = folder
            self.config["file_types"][category] = []
            try:
                os.makedirs(folder, exist_ok=True)
            except Exception as e:
                QMessageBox.warning(self, "Folder Creation Failed", f"Could not create folder '{folder}':\n{str(e)}")
                return
            self.setup_ui()
            QMessageBox.information(self, "Category Added", f"Category '{category}' added successfully!\nPath: {folder}")

    def add_extension(self):
        sender = self.sender()
        category = sender.property("category")
        extension, ok = QInputDialog.getText(self, "Add Extension", f"Enter file extension for {category} (include the dot, e.g. '.pdf'):")
        if ok and extension:
            extension = extension.strip()
            if not extension.startswith("."):
                QMessageBox.warning(self, "Invalid Extension", "Extension must start with a dot (e.g. '.pdf').")
                return
            if extension in self.config["file_types"][category]:
                QMessageBox.warning(self, "Exists", "This extension is already in the list.")
                return
            self.config["file_types"][category].append(extension)
            self.setup_ui()
    
    def remove_extension(self):
        sender = self.sender()
        category = sender.property("category")
        list_widget = self.extension_lists[category]
        selected_items = list_widget.selectedItems()

        if not selected_items:
            QMessageBox.warning(self, "No Selection", "Please select an extension to remove.")
            return

        for item in selected_items:
            ext = item.text()
            if ext in self.config["file_types"][category]:
                self.config["file_types"][category].remove(ext)
        self.setup_ui()
    
    def add_default_mapping(self):
        extension, ok = QInputDialog.getText(self, "Add Mapping", "Enter file extension (include the dot, e.g. '.pdf'):")
        if not ok or not extension:
            return

        extension = extension.strip()
        if not extension.startswith("."):
            QMessageBox.warning(self, "Invalid Extension", "Extension must start with a dot (e.g. '.pdf').")
            return

        # Get categories
        categories = list(self.config["folders"].keys())
        category, ok = QInputDialog.getItem(self, "Select Category", "Select category for this extension:", categories, 0, False)

        if ok and category:
            self.config.setdefault("default_folder_mappings", {})[extension] = category
            self.setup_ui()
    
    def remove_default_mapping(self):
        selected_items = self.default_mappings_list.selectedItems()

        if not selected_items:
            QMessageBox.warning(self, "No Selection", "Please select a mapping to remove.")
            return

        for item in selected_items:
            data = item.data(Qt.UserRole)
            ext = data["extension"]
            if ext in self.config.get("default_folder_mappings", {}):
                del self.config["default_folder_mappings"][ext]
        self.setup_ui()
    
    def backup_config(self):
        backup_path, _ = QFileDialog.getSaveFileName(self, "Backup Configuration",
                                                  os.path.expanduser("~"),
                                                  "JSON Files (*.json)")
        if backup_path:
            try:
                shutil.copy(self.config_path, backup_path)
                QMessageBox.information(self, "Backup Successful", f"Configuration backed up to {backup_path}")
            except Exception as e:
                QMessageBox.critical(self, "Backup Failed", str(e))
    
    def restore_config(self):
        restore_path, _ = QFileDialog.getOpenFileName(self, "Restore Configuration",
                                                   os.path.expanduser("~"),
                                                   "JSON Files (*.json)")
        if restore_path:
            try:
                shutil.copy(restore_path, self.config_path)
                self.load_config()
                self.setup_ui()
                QMessageBox.information(self, "Restore Successful", "Configuration restored successfully.")
            except Exception as e:
                QMessageBox.critical(self, "Restore Failed", str(e))
    
    def save_config(self):
        downloads_folder = self.downloads_folder_edit.text().strip()
        if not downloads_folder:
            QMessageBox.warning(self, "Invalid Path", "The downloads folder cannot be empty.")
            return
        empty_categories = [category for category, edit in self.category_edits.items() if not edit.text().strip()]
        if empty_categories:
            QMessageBox.warning(self, "Invalid Path",
                                "These category folders are empty: " + ", ".join(empty_categories))
            return

        # Update config from UI
        self.config["downloads_folder"] = downloads_folder
        self.config["notifications"] = self.notifications_checkbox.isChecked()
        self.config["minimize_to_tray"] = self.minimize_to_tray_checkbox.isChecked()
        self.config["monitoring_enabled"] = self.monitoring_checkbox.isChecked()

        # Update category folders
        for category, edit in self.category_edits.items():
            self.config["folders"][category] = edit.text()

        # Update file extensions
        for category, list_widget in self.extension_lists.items():
            self.config["file_types"][category] = [list_widget.item(i).text() for i in range(list_widget.count())]

        # Update default mappings
        default_mappings = {}
        for i in range(self.default_mappings_list.count()):
            item = self.default_mappings_list.item(i)
            data = item.data(Qt.UserRole)
            default_mappings[data["extension"]] = data["category"]
        self.config["default_folder_mappings"] = default_mappings

        # Update retry settings
        self.config["retry_attempts"] = self.retry_attempts_spin.value()
        self.config["retry_delay"] = self.retry_delay_spin.value()

        # Update duplicate detection settings
        if not "duplicate_detection" in self.config:
            self.config["duplicate_detection"] = {}
        self.config["duplicate_detection"]["enabled"] = self.duplicate_checkbox.isChecked()

        action_index = self.duplicate_action_combo.currentIndex()
        if action_index == 0:
            self.config["duplicate_detection"]["action"] = "notify"
        elif action_index == 1:
            self.config["duplicate_detection"]["action"] = "move"
        elif action_index == 2:
            self.config["duplicate_detection"]["action"] = "delete"

        # Update scheduled organization settings
        if not "scheduled_organization" in self.config:
            self.config["scheduled_organization"] = {}
        self.config["scheduled_organization"]["enabled"] = self.schedule_checkbox.isChecked()

        frequency_index = self.frequency_combo.currentIndex()
        if frequency_index == 0:
            self.config["scheduled_organization"]["frequency"] = "daily"
        elif frequency_index == 1:
            self.config["scheduled_organization"]["frequency"] = "weekly"
        elif frequency_index == 2:
            self.config["scheduled_organization"]["frequency"] = "monthly"

        time = self.time_edit.time()
        self.config["scheduled_organization"]["time"] = f"{time.hour():02d}:{time.minute():02d}"

        # Save atomically: the watcher may read this file at any moment.
        try:
            self.config = normalize_config(self.config)
            config_dir = os.path.dirname(self.config_path)
            os.makedirs(config_dir, exist_ok=True)
            fd, temp_path = tempfile.mkstemp(prefix="config.", suffix=".tmp", dir=config_dir)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as file:
                    json.dump(self.config, file, indent=4)
                os.replace(temp_path, self.config_path)
            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            QMessageBox.information(self, "Saved", "Configuration saved successfully.")
        except Exception as e:
            QMessageBox.critical(self, "Save Failed", str(e))
    
    def create_statistics_tab(self):
        """Create the statistics tab to display file distribution and usage stats"""
        page, layout = self._page()
        self._page_header(layout, "Statistics", "A quick look at what is sitting in each category.")

        distribution_card, distribution_layout = self._card("Files by category")
        self.stats_summary = QLabel("")
        self.stats_summary.setObjectName("Hint")
        distribution_layout.addWidget(self.stats_summary)

        self.stats_table = QTableWidget(0, 3)
        self.stats_table.setHorizontalHeaderLabels(["Category", "Files", "Size"])
        self.stats_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.stats_table.verticalHeader().setVisible(False)
        self.stats_table.setMinimumHeight(220)
        distribution_layout.addWidget(self.stats_table)

        refresh_button = QPushButton("Refresh")
        refresh_button.setObjectName("GhostButton")
        refresh_button.clicked.connect(self.refresh_statistics)
        distribution_layout.addWidget(refresh_button, 0, Qt.AlignLeft)
        layout.addWidget(distribution_card)

        activity_card, activity_layout = self._card(
            "Recent activity", "The last few files the organizer moved, from its log."
        )
        self.activity_list = QListWidget()
        self.activity_list.setMinimumHeight(160)
        activity_layout.addWidget(self.activity_list)
        layout.addWidget(activity_card)

        layout.addStretch()
        return page

    def refresh_statistics(self):
        """Refresh the statistics display with current data"""
        self.stats_table.setRowCount(0)

        total_files = 0
        total_size = 0
        category_stats = {}
        for category, folder in self.config["folders"].items():
            file_count = 0
            folder_size = 0
            try:
                if os.path.isdir(folder):
                    for fname in os.listdir(folder):
                        fpath = os.path.join(folder, fname)
                        if os.path.isfile(fpath):
                            file_count += 1
                            folder_size += os.path.getsize(fpath)
            except OSError:
                continue
            category_stats[category] = (file_count, folder_size)
            total_files += file_count
            total_size += folder_size

        for category, (file_count, folder_size) in category_stats.items():
            row = self.stats_table.rowCount()
            self.stats_table.insertRow(row)
            self.stats_table.setItem(row, 0, QTableWidgetItem(category))
            self.stats_table.setItem(row, 1, QTableWidgetItem(str(file_count)))
            self.stats_table.setItem(row, 2, QTableWidgetItem(f"{folder_size/1024/1024:.2f} MB"))

        if hasattr(self, "stats_summary"):
            self.stats_summary.setText(
                f"{total_files} files · {total_size/1024/1024:.2f} MB across {len(category_stats)} categories"
            )
        self.refresh_activity()

    def refresh_activity(self):
        """Show recent file moves from the organizer log."""
        self.activity_list.clear()
        log_path = os.path.join(os.path.expanduser("~"), ".config", "mfo", "messy_files.log")
        if not os.path.exists(log_path):
            self.activity_list.addItem("Nothing yet.")
            return

        entries = []
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as log_file:
                for line in log_file:
                    if "Moved file:" not in line:
                        continue
                    timestamp = line.split(" - ", 1)[0]
                    details = line.split("Moved file:", 1)[1].strip()
                    entries.append(f"{timestamp}  ·  {details}")
        except OSError:
            self.activity_list.addItem("Could not read the log.")
            return

        for entry in reversed(entries[-50:]):
            self.activity_list.addItem(entry)
        if not entries:
            self.activity_list.addItem("Nothing yet.")
    
    def create_tools_tab(self):
        """Create the tools tab with additional functionality"""
        page, layout = self._page()
        self._page_header(layout, "Tools", "The extras: duplicate hunting and scheduled cleanup.")

        duplicate_card, duplicate_layout = self._card(
            "Duplicate files", "Find files with identical contents across your category folders."
        )
        self.duplicate_checkbox = QCheckBox("Check for duplicates automatically")
        self.duplicate_checkbox.setChecked(self.config.get("duplicate_detection", {}).get("enabled", False))
        duplicate_layout.addWidget(self.duplicate_checkbox)

        action_layout = QHBoxLayout()
        action_label = QLabel("When duplicates are found")
        self.duplicate_action_combo = QComboBox()
        self.duplicate_action_combo.addItems(["Notify only", "Move to duplicates folder", "Delete duplicates"])
        current_action = self.config.get("duplicate_detection", {}).get("action", "notify")
        if current_action == "move":
            self.duplicate_action_combo.setCurrentIndex(1)
        elif current_action == "delete":
            self.duplicate_action_combo.setCurrentIndex(2)
        action_layout.addWidget(action_label)
        action_layout.addWidget(self.duplicate_action_combo)
        action_layout.addStretch()
        duplicate_layout.addLayout(action_layout)

        scan_button = QPushButton("Scan now")
        scan_button.setObjectName("GhostButton")
        scan_button.clicked.connect(self.scan_duplicates)
        duplicate_layout.addWidget(scan_button, 0, Qt.AlignLeft)

        self.duplicate_progress = QProgressBar()
        self.duplicate_progress.setVisible(False)
        duplicate_layout.addWidget(self.duplicate_progress)

        self.duplicate_list = QListWidget()
        self.duplicate_list.setMinimumHeight(140)
        duplicate_layout.addWidget(self.duplicate_list)
        layout.addWidget(duplicate_card)

        schedule_card, schedule_layout = self._card(
            "Scheduled organization", "Re-scan the downloads folder on a schedule."
        )
        self.schedule_checkbox = QCheckBox("Organize on a schedule")
        self.schedule_checkbox.setChecked(self.config.get("scheduled_organization", {}).get("enabled", False))
        schedule_layout.addWidget(self.schedule_checkbox)

        schedule_row = QHBoxLayout()
        frequency_label = QLabel("Every")
        self.frequency_combo = QComboBox()
        self.frequency_combo.addItems(["Day", "Week", "Month"])
        current_frequency = self.config.get("scheduled_organization", {}).get("frequency", "daily")
        if current_frequency == "weekly":
            self.frequency_combo.setCurrentIndex(1)
        elif current_frequency == "monthly":
            self.frequency_combo.setCurrentIndex(2)
        time_label = QLabel("at")
        self.time_edit = QTimeEdit()
        current_time = self.config.get("scheduled_organization", {}).get("time", "00:00")
        parsed_time = QTime.fromString(current_time, "HH:mm")
        if parsed_time.isValid():
            self.time_edit.setTime(parsed_time)
        schedule_row.addWidget(frequency_label)
        schedule_row.addWidget(self.frequency_combo)
        schedule_row.addWidget(time_label)
        schedule_row.addWidget(self.time_edit)
        schedule_row.addStretch()
        schedule_layout.addLayout(schedule_row)
        layout.addWidget(schedule_card)

        layout.addStretch()
        return page

    def check_schedule(self):
        """Run the scheduled re-scan when it is due."""
        if self.organizer is None or self.organizer.observer is None:
            return
        if not self.schedule_checkbox.isChecked():
            return
        now = QDateTime.currentDateTime()
        if now.time() < self.time_edit.time():
            return

        last_run = QDateTime.fromString(str(self.settings.value("last_scheduled_run", "") or ""), Qt.ISODate)
        frequency = self.frequency_combo.currentIndex()
        if not last_run.isValid():
            due = True
        elif frequency == 0:
            due = last_run.date() < now.date()
        elif frequency == 1:
            due = last_run.date().daysTo(now.date()) >= 7
        else:
            due = (last_run.date().year, last_run.date().month) != (now.date().year, now.date().month)
        if not due:
            return

        self.settings.setValue("last_scheduled_run", now.toString(Qt.ISODate))
        count = self.organizer.organize_existing_files()
        if hasattr(self, "monitoring_detail"):
            self.monitoring_detail.setText(f"Scheduled run: checked {count} file(s) in the downloads folder.")

    def scan_duplicates(self):
        """Scan for duplicate files in the organized folders"""
        if self._scan_running:
            QMessageBox.information(self, "Scan Running", "A duplicate scan is already running.")
            return
        self._scan_running = True
        self.duplicate_list.clear()
        self.duplicate_progress.setVisible(True)
        self.duplicate_progress.setValue(0)

        # Work on a copy; the UI thread may rewrite self.config meanwhile.
        folders_to_scan = list(self.config["folders"].values())
        threading.Thread(target=self._scan_duplicates_thread, args=(folders_to_scan,), daemon=True).start()

    @staticmethod
    def _hash_file(file_path, chunk_size=1024 * 1024):
        import hashlib
        hasher = hashlib.md5()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(chunk_size), b""):
                hasher.update(chunk)
        return hasher.hexdigest()

    def _scan_duplicates_thread(self, folders_to_scan):
        """Background thread for duplicate scanning; never touches widgets directly."""
        try:
            file_hashes = defaultdict(list)
            total_files = 0
            processed_files = 0

            for folder in folders_to_scan:
                try:
                    if os.path.isdir(folder):
                        total_files += len([f for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f))])
                except OSError:
                    continue

            last_progress = -1
            for folder in folders_to_scan:
                try:
                    file_names = os.listdir(folder) if os.path.isdir(folder) else []
                except OSError:
                    continue
                for fname in file_names:
                    fpath = os.path.realpath(os.path.join(folder, fname))
                    if not os.path.isfile(fpath):
                        continue
                    try:
                        file_hash = self._hash_file(fpath)
                    except OSError:
                        continue
                    group = file_hashes[file_hash]
                    if fpath not in group:
                        group.append(fpath)
                    processed_files += 1
                    progress = int((processed_files / total_files) * 100) if total_files else 0
                    if progress != last_progress:
                        last_progress = progress
                        self.duplicate_scan_progress.emit(progress)

            duplicates = [sorted(paths) for paths in file_hashes.values() if len(paths) > 1]
            self.duplicate_scan_results.emit(duplicates)
        except Exception as e:
            self.duplicate_scan_error.emit(str(e))
        finally:
            self.duplicate_scan_finished.emit()

    def _on_duplicate_progress(self, value):
        try:
            self.duplicate_progress.setValue(value)
        except RuntimeError:
            pass

    def _on_duplicate_results(self, groups):
        try:
            if not groups:
                self.duplicate_list.addItem("No duplicates found.")
                return
            for paths in groups:
                self.duplicate_list.addItem("Duplicates: " + ", ".join(paths))
        except RuntimeError:
            return

        if not self.duplicate_checkbox.isChecked():
            return
        action = self.duplicate_action_combo.currentIndex()
        if action == 0:
            QMessageBox.information(self, "Duplicates found",
                                    f"{len(groups)} group(s) of duplicate files were found.")
        elif action == 1:
            self.move_duplicate_groups(groups)
        elif action == 2:
            self.delete_duplicate_groups(groups)

    def _on_duplicate_error(self, message):
        self.duplicate_list.addItem(f"Scan failed: {message}")

    def move_duplicate_groups(self, groups):
        downloads_folder = self.downloads_folder_edit.text().strip() or self.config["downloads_folder"]
        duplicates_folder = os.path.join(downloads_folder, "Duplicates")
        os.makedirs(duplicates_folder, exist_ok=True)
        moved = 0
        for paths in groups:
            for path in paths[1:]:
                try:
                    base, extension = os.path.splitext(os.path.basename(path))
                    target = os.path.join(duplicates_folder, os.path.basename(path))
                    counter = 1
                    while os.path.exists(target):
                        target = os.path.join(duplicates_folder, f"{base} ({counter}){extension}")
                        counter += 1
                    shutil.move(path, target)
                    moved += 1
                except OSError:
                    continue
        QMessageBox.information(self, "Duplicates moved",
                                f"Moved {moved} duplicate file(s) to:\n{duplicates_folder}")
        self.refresh_statistics()

    def delete_duplicate_groups(self, groups):
        extras = [path for paths in groups for path in paths[1:]]
        if not extras:
            return
        answer = QMessageBox.question(
            self, "Delete duplicates",
            f"Delete {len(extras)} duplicate file(s)? One copy of each group will be kept.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if answer != QMessageBox.Yes:
            return
        deleted = 0
        for path in extras:
            try:
                os.remove(path)
                deleted += 1
            except OSError:
                continue
        QMessageBox.information(self, "Duplicates deleted", f"Deleted {deleted} duplicate file(s).")
        self.refresh_statistics()

    def _on_duplicate_scan_finished(self):
        self._scan_running = False
        try:
            self.duplicate_progress.setVisible(False)
        except RuntimeError:
            pass

    def setup_organizer(self):
        """Start the file watcher in this process when it is available."""
        try:
            from script import FileOrganizer
        except Exception as e:
            self.monitoring_checkbox.setEnabled(False)
            self.monitoring_checkbox.setToolTip(f"Automatic sorting isn't available: {e}")
            self.update_monitoring_status()
            return
        args = SimpleNamespace(config=self.config_path, log_level="INFO", log_to_file=True)
        try:
            self.organizer = FileOrganizer(args)
        except (Exception, SystemExit) as e:
            self.organizer = None
            self.monitoring_checkbox.setEnabled(False)
            self.monitoring_checkbox.setToolTip(f"Automatic sorting could not start: {e}")
            self.update_monitoring_status()
            return
        self.apply_monitoring_setting()

    def apply_monitoring_setting(self, checked=None):
        enabled = self.monitoring_checkbox.isChecked()
        self.config["monitoring_enabled"] = enabled
        if self.organizer is not None:
            if enabled and not self.organizer.monitoring:
                self.organizer.start_monitoring()
            elif not enabled and self.organizer.monitoring:
                self.organizer.stop_monitoring()
        self.update_monitoring_status()

    def update_monitoring_status(self):
        active = self.organizer is not None and self.organizer.observer is not None
        if self.organizer is None:
            text = "Organizer unavailable"
            detail = "Automatic sorting isn't available right now."
        elif active:
            folder = self.organizer.config.get('downloads_folder', '')
            text = "Watching for downloads"
            detail = f"Sorting new files from {folder}."
        else:
            text = "Not sorting"
            detail = getattr(self.organizer, "start_error", None) or \
                "Automatic sorting is off. Turn it on above, or check the downloads folder."

        self.monitoring_status.setText(text)
        self.monitoring_status.setToolTip(detail)
        self.monitoring_status.setProperty("active", "true" if active else "false")
        self.monitoring_status.style().unpolish(self.monitoring_status)
        self.monitoring_status.style().polish(self.monitoring_status)
        if hasattr(self, "monitoring_detail"):
            self.monitoring_detail.setText(detail)

    def setup_tray(self):
        """Create a tray icon so closing the window can't strand the app."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = self.windowIcon()
        if icon.isNull():
            icon = self.style().standardIcon(self.style().SP_FileIcon)
        self.tray_icon = QSystemTrayIcon(icon, self)
        self.tray_icon.setToolTip("Messy File Organizer")
        menu = QMenu()
        open_action = menu.addAction("Open Settings")
        open_action.triggered.connect(self.show_from_tray)
        menu.addSeparator()
        quit_action = menu.addAction("Quit")
        quit_action.triggered.connect(self.quit_application)
        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(self.tray_activated)
        self.tray_icon.show()

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_from_tray()

    def show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def shutdown_organizer(self):
        if self.organizer is not None:
            self.organizer.stop_monitoring()

    def quit_application(self):
        self._force_quit = True
        self.shutdown_organizer()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        QApplication.instance().quit()

    def closeEvent(self, event):
        if getattr(self, "_force_quit", False):
            event.accept()
            return
        if hasattr(self, "minimize_to_tray_checkbox"):
            minimize_to_tray = self.minimize_to_tray_checkbox.isChecked()
        else:
            minimize_to_tray = self.config.get("minimize_to_tray", True)
        if minimize_to_tray and self.tray_icon is not None:
            event.ignore()
            self.hide()
            self.tray_icon.showMessage(
                "Messy File Organizer",
                "Still running in the system tray. Use the tray icon to reopen or quit.",
                QSystemTrayIcon.Information,
                3000
            )
        else:
            self.shutdown_organizer()
            event.accept()

def main():
    # Must be set before QApplication exists.
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    
    # Set application style to Fusion for better theme support
    app.setStyle("Fusion")
    
    window = MessyFileOrganizerGUI()
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()