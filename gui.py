import os
import sys
import json
import shutil
import tempfile
import threading
from collections import defaultdict
from types import SimpleNamespace
from config_utils import default_config, normalize_config
from PyQt5.QtWidgets import (QApplication, QMainWindow, QTabWidget, QWidget, QVBoxLayout, 
                             QHBoxLayout, QLabel, QLineEdit, QPushButton, QFileDialog, 
                             QGroupBox, QFormLayout, QCheckBox, QSpinBox, QListWidget, 
                             QListWidgetItem, QMessageBox, QInputDialog, QScrollArea,
                             QAction, QMenu, QProgressBar, QTableWidget, QTableWidgetItem,
                             QHeaderView, QDateEdit, QTimeEdit, QComboBox, QRadioButton,
                             QDialog, QDialogButtonBox, QSystemTrayIcon)
from PyQt5.QtCore import Qt, QSize, QSettings, QDateTime, QTimer, pyqtSignal
from PyQt5.QtGui import QIcon, QPixmap, QPalette, QColor, QFont, QFontMetrics, QFontDatabase

class NewCategoryDialog(QDialog):
    def __init__(self, downloads_folder, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add New Category")
        self.setMinimumWidth(400)
        self.downloads_folder = downloads_folder

        layout = QVBoxLayout(self)

        # Category name input
        name_layout = QHBoxLayout()
        name_label = QLabel("Category Name:")
        self.name_edit = QLineEdit()
        name_layout.addWidget(name_label)
        name_layout.addWidget(self.name_edit)
        layout.addLayout(name_layout)

        # Path input and browse
        path_layout = QHBoxLayout()
        path_label = QLabel("Folder Path:")
        self.path_edit = QLineEdit()
        self.browse_button = QPushButton("Browse.")
        path_layout.addWidget(path_label)
        path_layout.addWidget(self.path_edit)
        path_layout.addWidget(self.browse_button)
        layout.addLayout(path_layout)

        # Dialog buttons
        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(self.button_box)

        # Connections
        self.name_edit.textChanged.connect(self.update_path)
        self.browse_button.clicked.connect(self.browse_folder)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)

        # Set initial path
        self.update_path()

    def update_path(self):
        name = self.name_edit.text().strip()
        if name:
            suggested = os.path.join(self.downloads_folder, name)
        else:
            suggested = self.downloads_folder
        self.path_edit.setText(suggested)

    def browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Folder", self.path_edit.text())
        if folder:
            self.path_edit.setText(folder)

    def get_values(self):
        return self.name_edit.text().strip(), self.path_edit.text().strip()

class MessyFileOrganizerGUI(QMainWindow):
    duplicate_scan_progress = pyqtSignal(int)
    duplicate_scan_results = pyqtSignal(list)
    duplicate_scan_finished = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Messy File Organizer")
        self.setMinimumSize(800, 600)
        self.tray_icon = None
        self.organizer = None
        self._force_quit = False
        self._scan_running = False
        self.duplicate_scan_progress.connect(self._on_duplicate_progress)
        self.duplicate_scan_results.connect(self._on_duplicate_results)
        self.duplicate_scan_finished.connect(self._on_duplicate_scan_finished)
        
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
        # Convert the dark_mode value to boolean explicitly
        dark_mode_setting = self.settings.value("dark_mode", self.is_system_dark_mode())
        self.dark_mode = dark_mode_setting if isinstance(dark_mode_setting, bool) else dark_mode_setting == "true"
        
        # Load or create config
        self.load_config()
        
        # Load stylesheet based on theme
        self.load_stylesheet()
        
        # Setup UI
        self.setup_ui()
        self.setup_tray()
        self.setup_organizer()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown_organizer)
    
    def is_system_dark_mode(self):
        """Check if system is using dark mode (Windows)"""
        try:
            # For Windows
            import winreg
            registry = winreg.ConnectRegistry(None, winreg.HKEY_CURRENT_USER)
            key = winreg.OpenKey(registry, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return value == 0  # 0 means dark mode is enabled
        except Exception:
            return False  # Default to light mode if we can't determine
        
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
    
    def load_config(self):
        if not os.path.exists(self.config_path):
            self.create_default_config()
        try:
            with open(self.config_path, 'r', encoding='utf-8') as file:
                raw_config = json.load(file)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to load configuration file: {e}")
            corrupt_path = self.config_path + ".corrupt"
            try:
                shutil.copy(self.config_path, corrupt_path)
            except Exception:
                corrupt_path = None
            self.create_default_config()
            with open(self.config_path, 'r', encoding='utf-8') as file:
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
        # Create central widget and main layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        
        # Create menu bar
        self.create_menu_bar()
        
        # Create tab widget
        tab_widget = QTabWidget()
        main_layout.addWidget(tab_widget)
        
        # Create tabs
        general_tab = self.create_general_tab()
        categories_tab = self.create_categories_tab()
        extensions_tab = self.create_extensions_tab()
        statistics_tab = self.create_statistics_tab()
        tools_tab = self.create_tools_tab()
        advanced_tab = self.create_advanced_tab()
        
        # Add tabs to tab widget
        tab_widget.addTab(general_tab, "General")
        tab_widget.addTab(categories_tab, "Categories")
        tab_widget.addTab(extensions_tab, "File Extensions")
        tab_widget.addTab(statistics_tab, "Statistics")
        tab_widget.addTab(tools_tab, "Tools")
        tab_widget.addTab(advanced_tab, "Advanced")
        
        # Create save and cancel buttons
        button_layout = QHBoxLayout()
        save_button = QPushButton("Save")
        save_button.clicked.connect(self.save_config)
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.quit_application)
        button_layout.addStretch()
        button_layout.addWidget(save_button)
        button_layout.addWidget(cancel_button)
        main_layout.addLayout(button_layout)
    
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
        is_dark = self.is_system_dark_mode()
        self.change_theme(is_dark)
    
    def change_theme(self, dark_mode):
        """Change the application theme"""
        if self.dark_mode != dark_mode:
            self.dark_mode = dark_mode
            self.settings.setValue("dark_mode", dark_mode)
            self.load_stylesheet()
            QMessageBox.information(self, "Theme Changed", 
                                  f"Application theme changed to {'Dark' if dark_mode else 'Light'} mode.\n"
                                  "The change will be fully applied when you restart the application.")
    
    def create_general_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        
        # Downloads folder section
        downloads_group = QGroupBox("Downloads Folder")
        downloads_layout = QHBoxLayout(downloads_group)
        self.downloads_folder_edit = QLineEdit(self.config["downloads_folder"])
        browse_button = QPushButton("Browse.")
        browse_button.clicked.connect(self.browse_downloads_folder)
        downloads_layout.addWidget(self.downloads_folder_edit)
        downloads_layout.addWidget(browse_button)
        layout.addWidget(downloads_group)

        # File organization section
        monitoring_group = QGroupBox("File Organization")
        monitoring_layout = QVBoxLayout(monitoring_group)
        self.monitoring_checkbox = QCheckBox("Organize downloads automatically while the app is running")
        self.monitoring_checkbox.setChecked(self.config.get("monitoring_enabled", True))
        self.monitoring_checkbox.toggled.connect(self.apply_monitoring_setting)
        monitoring_layout.addWidget(self.monitoring_checkbox)
        self.monitoring_status = QLabel("")
        monitoring_layout.addWidget(self.monitoring_status)
        layout.addWidget(monitoring_group)
        
        # Notifications section
        notifications_group = QGroupBox("Notifications")
        notifications_layout = QVBoxLayout(notifications_group)
        self.notifications_checkbox = QCheckBox("Enable notifications")
        self.notifications_checkbox.setChecked(self.config["notifications"])
        notifications_layout.addWidget(self.notifications_checkbox)
        layout.addWidget(notifications_group)
        
        # Minimize to tray section
        minimize_group = QGroupBox("Window Behavior")
        minimize_layout = QVBoxLayout(minimize_group)
        self.minimize_to_tray_checkbox = QCheckBox("Minimize to system tray when closing")
        self.minimize_to_tray_checkbox.setChecked(self.config.get("minimize_to_tray", True))
        minimize_layout.addWidget(self.minimize_to_tray_checkbox)
        layout.addWidget(minimize_group)
        
        # Theme section
        theme_group = QGroupBox("Appearance")
        theme_layout = QVBoxLayout(theme_group)
        
        # System theme checkbox
        self.system_theme_checkbox = QCheckBox("Use system theme")
        self.system_theme_checkbox.setChecked(True)
        self.system_theme_checkbox.toggled.connect(self.toggle_system_theme)
        theme_layout.addWidget(self.system_theme_checkbox)
        
        # Dark mode checkbox
        self.dark_mode_checkbox = QCheckBox("Dark mode")
        self.dark_mode_checkbox.setChecked(self.dark_mode)
        self.dark_mode_checkbox.toggled.connect(self.toggle_dark_mode)
        self.dark_mode_checkbox.setEnabled(not self.system_theme_checkbox.isChecked())
        theme_layout.addWidget(self.dark_mode_checkbox)
        
        layout.addWidget(theme_group)
        
        # Auto-start section
        autostart_group = QGroupBox("Auto-Start")
        autostart_layout = QVBoxLayout(autostart_group)
        self.autostart_checkbox = QCheckBox("Start application on system boot")
        # We'll need to check if auto-start is enabled and set this accordingly
        autostart_layout.addWidget(self.autostart_checkbox)
        layout.addWidget(autostart_group)
        
        layout.addStretch()
        return tab
        
    def toggle_system_theme(self, checked):
        """Toggle between system theme and manual theme selection"""
        self.dark_mode_checkbox.setEnabled(not checked)
        if checked:
            is_dark = self.is_system_dark_mode()
            self.dark_mode_checkbox.setChecked(is_dark)
            self.change_theme(is_dark)
    
    def toggle_dark_mode(self, checked):
        """Toggle between dark and light mode"""
        if not self.system_theme_checkbox.isChecked():
            self.change_theme(checked)
    
    def create_categories_tab(self):
        tab = QScrollArea()
        tab.setWidgetResizable(True)
        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)
        
        # Categories and their folders
        categories_group = QGroupBox("Category Folders")
        categories_layout = QFormLayout(categories_group)
        
        self.category_edits = {}
        for category, folder in self.config["folders"].items():
            row_layout = QHBoxLayout()
            folder_edit = QLineEdit(folder)
            browse_button = QPushButton("Browse.")
            browse_button.setProperty("category", category)
            browse_button.clicked.connect(self.browse_category_folder)
            row_layout.addWidget(folder_edit)
            row_layout.addWidget(browse_button)
            categories_layout.addRow(category, row_layout)
            self.category_edits[category] = folder_edit
        
        # Add new category button
        add_category_button = QPushButton("Add New Category")
        add_category_button.clicked.connect(self.add_new_category)
        categories_layout.addRow("", add_category_button)
        
        layout.addWidget(categories_group)
        layout.addStretch()
        tab.setWidget(content_widget)
        return tab
    
    def create_extensions_tab(self):
        tab = QScrollArea()
        tab.setWidgetResizable(True)
        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)

        # File extensions for each category
        self.extension_lists = {}

        for category in self.config["file_types"].keys():
            group = QGroupBox(f"{category} Extensions")
            group_layout = QVBoxLayout(group)

            # List widget for extensions
            list_widget = QListWidget()
            for extension in self.config["file_types"][category]:
                list_widget.addItem(extension)

            # Buttons for managing extensions
            buttons_layout = QHBoxLayout()
            add_button = QPushButton("Add")
            add_button.setProperty("category", category)
            add_button.clicked.connect(self.add_extension)

            remove_button = QPushButton("Remove")
            remove_button.setProperty("category", category)
            remove_button.clicked.connect(self.remove_extension)

            buttons_layout.addWidget(add_button)
            buttons_layout.addWidget(remove_button)

            group_layout.addWidget(list_widget)
            group_layout.addLayout(buttons_layout)

            layout.addWidget(group)
            self.extension_lists[category] = list_widget

        # Default mappings section
        default_mappings_group = QGroupBox("Default Extension Mappings")
        default_mappings_layout = QVBoxLayout(default_mappings_group)

        # List widget for default mappings
        self.default_mappings_list = QListWidget()
        for ext, category in self.config.get("default_folder_mappings", {}).items():
            item = QListWidgetItem(f"{ext} → {category}")
            item.setData(Qt.UserRole, {"extension": ext, "category": category})
            self.default_mappings_list.addItem(item)

        # Buttons for managing default mappings
        mapping_buttons_layout = QHBoxLayout()
        add_mapping_button = QPushButton("Add Mapping")
        add_mapping_button.clicked.connect(self.add_default_mapping)

        remove_mapping_button = QPushButton("Remove Mapping")
        remove_mapping_button.clicked.connect(self.remove_default_mapping)

        mapping_buttons_layout.addWidget(add_mapping_button)
        mapping_buttons_layout.addWidget(remove_mapping_button)

        default_mappings_layout.addWidget(self.default_mappings_list)
        default_mappings_layout.addLayout(mapping_buttons_layout)

        layout.addWidget(default_mappings_group)
        layout.addStretch()
        tab.setWidget(content_widget)
        return tab
    
    def create_advanced_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        
        # Retry settings
        retry_group = QGroupBox("Retry Settings")
        retry_layout = QFormLayout(retry_group)
        
        self.retry_attempts_spin = QSpinBox()
        self.retry_attempts_spin.setRange(1, 10)
        self.retry_attempts_spin.setValue(self.config["retry_attempts"])
        retry_layout.addRow("Retry Attempts:", self.retry_attempts_spin)
        
        self.retry_delay_spin = QSpinBox()
        self.retry_delay_spin.setRange(1, 30)
        self.retry_delay_spin.setValue(self.config["retry_delay"])
        retry_layout.addRow("Retry Delay (seconds):", self.retry_delay_spin)
        
        layout.addWidget(retry_group)
        
        # Backup and restore section
        backup_group = QGroupBox("Backup and Restore")
        backup_layout = QVBoxLayout(backup_group)
        
        backup_button = QPushButton("Backup Configuration")
        backup_button.clicked.connect(self.backup_config)
        backup_layout.addWidget(backup_button)
        
        restore_button = QPushButton("Restore Configuration")
        restore_button.clicked.connect(self.restore_config)
        backup_layout.addWidget(restore_button)
        
        layout.addWidget(backup_group)
        layout.addStretch()
        return tab
    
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
        tab = QScrollArea()
        tab.setWidgetResizable(True)
        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)

        # File distribution section
        distribution_group = QGroupBox("File Distribution")
        distribution_layout = QVBoxLayout(distribution_group)

        # Table for showing file counts and sizes by category
        self.stats_table = QTableWidget(0, 3)
        self.stats_table.setHorizontalHeaderLabels(["Category", "File Count", "Total Size"])
        self.stats_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        distribution_layout.addWidget(self.stats_table)

        # Refresh button
        refresh_button = QPushButton("Refresh Statistics")
        refresh_button.clicked.connect(self.refresh_statistics)
        distribution_layout.addWidget(refresh_button)

        layout.addWidget(distribution_group)

        # Recent activity section
        activity_group = QGroupBox("Recent Activity")
        activity_layout = QVBoxLayout(activity_group)

        self.activity_list = QListWidget()
        activity_layout.addWidget(self.activity_list)

        layout.addWidget(activity_group)

        # Add stretch to push everything to the top
        layout.addStretch()

        tab.setWidget(content_widget)
        return tab

    def refresh_statistics(self):
        """Refresh the statistics display with current data"""
        # Clear existing data
        self.stats_table.setRowCount(0)

        # Get downloads folder path
        downloads_folder = self.downloads_folder_edit.text()

        # Initialize counters
        category_stats = {}
        for category, folder in self.config["folders"].items():
            file_count = 0
            total_size = 0
            if os.path.exists(folder):
                for fname in os.listdir(folder):
                    fpath = os.path.join(folder, fname)
                    if os.path.isfile(fpath):
                        file_count += 1
                        total_size += os.path.getsize(fpath)
            category_stats[category] = (file_count, total_size)

        # Add data to table
        for category, (file_count, total_size) in category_stats.items():
            row = self.stats_table.rowCount()
            self.stats_table.insertRow(row)
            self.stats_table.setItem(row, 0, QTableWidgetItem(category))
            self.stats_table.setItem(row, 1, QTableWidgetItem(str(file_count)))
            self.stats_table.setItem(row, 2, QTableWidgetItem(f"{total_size/1024/1024:.2f} MB"))
    
    def create_tools_tab(self):
        """Create the tools tab with additional functionality"""
        tab = QScrollArea()
        tab.setWidgetResizable(True)
        content_widget = QWidget()
        layout = QVBoxLayout(content_widget)

        # Duplicate file detection section
        duplicate_group = QGroupBox("Duplicate File Detection")
        duplicate_layout = QVBoxLayout(duplicate_group)

        # Enable duplicate detection
        self.duplicate_checkbox = QCheckBox("Enable duplicate file detection")
        self.duplicate_checkbox.setChecked(self.config.get("duplicate_detection", {}).get("enabled", False))
        duplicate_layout.addWidget(self.duplicate_checkbox)

        # Action selection
        action_layout = QHBoxLayout()
        action_label = QLabel("When duplicates are found:")
        self.duplicate_action_combo = QComboBox()
        self.duplicate_action_combo.addItems(["Notify only", "Move to duplicates folder", "Delete duplicates"])

        # Set current action
        current_action = self.config.get("duplicate_detection", {}).get("action", "notify")
        if current_action == "notify":
            self.duplicate_action_combo.setCurrentIndex(0)
        elif current_action == "move":
            self.duplicate_action_combo.setCurrentIndex(1)
        elif current_action == "delete":
            self.duplicate_action_combo.setCurrentIndex(2)

        action_layout.addWidget(action_label)
        action_layout.addWidget(self.duplicate_action_combo)
        duplicate_layout.addLayout(action_layout)

        # Scan button
        scan_button = QPushButton("Scan for Duplicates")
        scan_button.clicked.connect(self.scan_duplicates)
        duplicate_layout.addWidget(scan_button)

        # Progress bar
        self.duplicate_progress = QProgressBar()
        self.duplicate_progress.setVisible(False)
        duplicate_layout.addWidget(self.duplicate_progress)

        # Results list
        self.duplicate_list = QListWidget()
        duplicate_layout.addWidget(self.duplicate_list)

        layout.addWidget(duplicate_group)

        # Scheduled organization section
        schedule_group = QGroupBox("Scheduled Organization")
        schedule_layout = QVBoxLayout(schedule_group)

        # Enable scheduled organization
        self.schedule_checkbox = QCheckBox("Enable scheduled organization")
        self.schedule_checkbox.setChecked(self.config.get("scheduled_organization", {}).get("enabled", False))
        schedule_layout.addWidget(self.schedule_checkbox)

        # Frequency selection
        frequency_layout = QHBoxLayout()
        frequency_label = QLabel("Frequency:")
        self.frequency_combo = QComboBox()
        self.frequency_combo.addItems(["Daily", "Weekly", "Monthly"])

        # Set current frequency
        current_frequency = self.config.get("scheduled_organization", {}).get("frequency", "daily")
        if current_frequency == "daily":
            self.frequency_combo.setCurrentIndex(0)
        elif current_frequency == "weekly":
            self.frequency_combo.setCurrentIndex(1)
        elif current_frequency == "monthly":
            self.frequency_combo.setCurrentIndex(2)

        frequency_layout.addWidget(frequency_label)
        frequency_layout.addWidget(self.frequency_combo)
        schedule_layout.addLayout(frequency_layout)

        # Time selection
        time_layout = QHBoxLayout()
        time_label = QLabel("Time:")
        self.time_edit = QTimeEdit()

        # Set current time
        current_time = self.config.get("scheduled_organization", {}).get("time", "00:00")
        try:
            h, m = map(int, current_time.split(":"))
            self.time_edit.setTime(self.time_edit.time().fromString(f"{h:02d}:{m:02d}"))
        except:
            pass

        time_layout.addWidget(time_label)
        time_layout.addWidget(self.time_edit)
        schedule_layout.addLayout(time_layout)

        layout.addWidget(schedule_group)

        # Add stretch to push everything to the top
        layout.addStretch()

        tab.setWidget(content_widget)
        return tab
    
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
                    fpath = os.path.join(folder, fname)
                    if not os.path.isfile(fpath):
                        continue
                    try:
                        file_hash = self._hash_file(fpath)
                    except OSError:
                        continue
                    file_hashes[file_hash].append(fpath)
                    processed_files += 1
                    progress = int((processed_files / total_files) * 100) if total_files else 0
                    if progress != last_progress:
                        last_progress = progress
                        self.duplicate_scan_progress.emit(progress)

            duplicates = [paths for paths in file_hashes.values() if len(paths) > 1]
            lines = ["Duplicates: " + ", ".join(paths) for paths in duplicates]
            self.duplicate_scan_results.emit(lines or ["No duplicates found."])
        except Exception as e:
            self.duplicate_scan_results.emit([f"Scan failed: {e}"])
        finally:
            self.duplicate_scan_finished.emit()

    def _on_duplicate_progress(self, value):
        try:
            self.duplicate_progress.setValue(value)
        except RuntimeError:
            pass

    def _on_duplicate_results(self, lines):
        try:
            for line in lines:
                self.duplicate_list.addItem(line)
        except RuntimeError:
            pass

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
            self.monitoring_checkbox.setToolTip(f"File organizer unavailable: {e}")
            self.monitoring_status.setText("File organizer unavailable")
            return
        args = SimpleNamespace(config=self.config_path, log_level="INFO", log_to_file=True)
        try:
            self.organizer = FileOrganizer(args)
        except (Exception, SystemExit) as e:
            self.organizer = None
            self.monitoring_checkbox.setEnabled(False)
            self.monitoring_checkbox.setToolTip(f"File organizer could not start: {e}")
            self.monitoring_status.setText("File organizer could not start")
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
        if self.organizer is None:
            self.monitoring_status.setText("File organizer unavailable")
        elif self.organizer.observer is not None:
            self.monitoring_status.setText(f"Watching {self.organizer.config.get('downloads_folder', '')}")
        else:
            self.monitoring_status.setText("Not organizing downloads (check the downloads folder)")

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
    app = QApplication(sys.argv)
    
    # Set application style to Fusion for better theme support
    app.setStyle("Fusion")
    
    window = MessyFileOrganizerGUI()
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()