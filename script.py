###########################################
##       Download File Organizer         ##
##     The path to learning python       ##
##                                       ##
## angeldev0                             ##
###########################################

import os
import shutil
import json
import logging
import argparse
import platform
import sys
import subprocess
from time import sleep, monotonic
from threading import Thread, Lock
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from pystray import Icon, Menu, MenuItem
from PIL import Image, ImageDraw
from plyer import notification
from config_utils import default_config, normalize_config

try:
    import winreg as reg
except ImportError:  # not available outside Windows
    reg = None

try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:  # tkinter is an optional system package on Linux
    tk = None
    messagebox = None

# Suffixes used while a download is still being written.
TEMP_EXTENSIONS = {'.tmp', '.part', '.crdownload', '.download', '.opdownload', '.partial'}


class OrganizerLock:
    """Cross-process lock so two organizers don't fight over one folder."""

    def __init__(self, path):
        self.path = path
        self.file = None

    def acquire(self):
        if self.file is not None:
            return True
        file = None
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            file = open(self.path, "a+")
            if os.name == "nt":
                import msvcrt
                file.seek(0, os.SEEK_END)
                if file.tell() == 0:
                    file.write("0")
                    file.flush()
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.file = file
            return True
        except OSError:
            if file is not None:
                file.close()
            return False

    def release(self):
        if self.file is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self.file.close()
            self.file = None


class FileOrganizer:
    def __init__(self, args):
        self.args = args
        self.config_path = args.config
        self.shutdown_flag = False

        user_home = os.path.expanduser("~")
        config_dir = os.path.join(user_home, '.config', 'mfo')
        os.makedirs(config_dir, exist_ok=True)
        self.args.log_file_path = os.path.join(config_dir, 'messy_files.log')

        self.load_config()
        self.logger = self.configure_logging()
        self.backup_config()
        self.create_folders()
        self.monitoring = False
        self.observer = None
        self.observer_thread = None
        self.config_observer = None
        self.config_observer_thread = None
        self.instance_lock = OrganizerLock(os.path.join(config_dir, "organizer.lock"))
        self.start_error = None
        self.move_lock = Lock()
        self.event_handler = DownloadEventHandler(self)
        self.icon_path = self.config.get("icon_path", "mfo.png")

    def create_image(self):
        if os.path.isfile(self.icon_path):
            return Image.open(self.icon_path)
        else:
            width, height = 64, 64
            image = Image.new('RGB', (width, height), (0, 0, 0))
            dc = ImageDraw.Draw(image)
            dc.rectangle((width // 2, 0, width, height // 2), fill=(255, 0, 0))
            dc.rectangle((0, height // 2, width // 2, height), fill=(255, 0, 0))
            return image

    def configure_logging(self):
        log_level = getattr(logging, self.args.log_level.upper(), logging.INFO)
        logging.basicConfig(
            filename=self.args.log_file_path if self.args.log_to_file else None,
            level=log_level,
            format='%(asctime)s - %(levelname)s - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        return logging.getLogger()

    def load_config(self):
        if not os.path.exists(self.config_path):
            self.create_default_config()
        try:
            with open(self.config_path, 'r', encoding='utf-8') as file:
                config = normalize_config(json.load(file))
        except Exception as e:
            if not hasattr(self, 'config'):
                print(f"Failed to load configuration file: {e}")
                sys.exit(1)
            # Keep the last good config instead of dying on a partial write.
            print(f"Failed to reload configuration file, keeping previous settings: {e}")
            return False
        self.config = config
        return True

    def create_default_config(self):
        with open(self.config_path, 'w', encoding='utf-8') as file:
            json.dump(default_config(), file, indent=4)
        print(f"Default configuration file created at: {self.config_path}")

    def backup_config(self):
        try:
            backup_path = self.config_path + ".bak"
            shutil.copy(self.config_path, backup_path)
            self.logger.info(f"Backup of configuration file created at: {backup_path}")
        except Exception as e:
            self.logger.error(f"Failed to create backup of configuration file: {e}")

    def create_folders(self):
        for folder in self.config['folders'].values():
            os.makedirs(folder, exist_ok=True)

    def get_unique_file_path(self, destination, filename):
        base, extension = os.path.splitext(filename)
        counter = 1
        new_file_path = os.path.join(destination, filename)
        while os.path.exists(new_file_path):
            new_file_path = os.path.join(destination, f"{base} ({counter}){extension}")
            counter += 1
        return new_file_path

    def is_temporary_file(self, file_path):
        """True while a file is still a partial or temporary download."""
        _, extension = os.path.splitext(file_path)
        return extension.lower() in TEMP_EXTENSIONS or file_path.endswith('~')

    def wait_for_file_ready(self, file_path, stable_checks=3, interval=1):
        """Wait until the file stops growing so partial downloads are never moved."""
        last_size = -1
        stable = 0
        while True:
            if not os.path.exists(file_path):
                return False
            try:
                size = os.path.getsize(file_path)
            except OSError:
                return False
            if size == last_size:
                stable += 1
                if stable >= stable_checks:
                    return True
            else:
                stable = 0
                last_size = size
            sleep(interval)

    def move_file(self, file_path):
        if self.is_temporary_file(file_path):
            self.logger.info(f"Ignored temporary file: {file_path}")
            return

        if not self.wait_for_file_ready(file_path):
            return

        _, extension = os.path.splitext(file_path)
        extension = extension.lower()

        destination = self.config['folders'].get('Other', '')
        category = 'Other'

        for ext, folder in self.config.get('default_folder_mappings', {}).items():
            if extension == ext.lower():
                destination = self.config['folders'].get(folder, destination)
                category = folder
                break

        for cat, extensions in self.config['file_types'].items():
            if extension in [ext.lower() for ext in extensions]:
                destination = self.config['folders'].get(cat, destination)
                category = cat
                break

        if not destination:
            self.logger.error(f"No destination folder configured, cannot organize: {file_path}")
            return

        if os.path.abspath(destination) == os.path.dirname(os.path.abspath(file_path)):
            self.logger.error(f"Destination for {file_path} is its own folder, skipping to avoid a move loop.")
            return

        try:
            os.makedirs(destination, exist_ok=True)
        except OSError as e:
            self.logger.error(f"Cannot create destination folder {destination}: {e}")
            return

        retry_attempts = self.config.get('retry_attempts', 3)
        retry_delay = self.config.get('retry_delay', 2)
        attempts = 0
        moved_to = None
        with self.move_lock:
            while attempts < retry_attempts:
                try:
                    unique_file_path = self.get_unique_file_path(destination, os.path.basename(file_path))
                    shutil.move(file_path, unique_file_path)
                    moved_to = unique_file_path
                    self.logger.info(f"Moved file: {file_path} to {unique_file_path}")
                    break
                except FileNotFoundError:
                    attempts += 1
                    self.logger.warning(f"File not found: {file_path}. Attempt {attempts} of {retry_attempts}. Retrying...")
                    sleep(retry_delay)
                except Exception as e:
                    attempts += 1
                    self.logger.error(f"Failed to move file: {file_path}. Attempt {attempts} of {retry_attempts}. Reason: {e}")
                    sleep(retry_delay)
        if moved_to is None:
            self.logger.error(f"Exhausted all retry attempts for file: {file_path}")
            return

        if moved_to and self.config.get('notifications', True):
            try:
                notification.notify(
                    title="File Moved",
                    message=f"File: {os.path.basename(file_path)}\nCategory: {category}\nDestination: {moved_to}",
                    timeout=10
                )
            except Exception as e:
                self.logger.error(f"Failed to show move notification: {e}")

    def organize_existing_files(self):
        """Queue every file currently sitting in the downloads folder."""
        downloads_folder = self.config.get('downloads_folder')
        if not downloads_folder or not os.path.isdir(downloads_folder):
            return 0
        try:
            names = os.listdir(downloads_folder)
        except OSError:
            return 0
        count = 0
        for name in names:
            path = os.path.join(downloads_folder, name)
            if os.path.isfile(path):
                Thread(target=self.move_file, args=(path,), daemon=True).start()
                count += 1
        return count

    def _start_downloads_observer(self):
        downloads_folder = self.config.get('downloads_folder')
        if not downloads_folder or not os.path.isdir(downloads_folder):
            self.start_error = f"Downloads folder does not exist: {downloads_folder}"
            self.logger.error(self.start_error)
            return False
        if not self.instance_lock.acquire():
            self.start_error = "Another Messy File Organizer is already watching this folder."
            self.logger.error(self.start_error)
            return False
        self.start_error = None
        self.event_handler.set_downloads_folder(downloads_folder)
        self.observer = Observer()
        self.observer.schedule(self.event_handler, downloads_folder, recursive=False)
        self.observer_thread = Thread(target=self.observer.start)
        self.observer_thread.daemon = True
        self.observer_thread.start()
        return True

    def _stop_downloads_observer(self):
        if self.observer is not None:
            self.observer.stop()
            if self.observer_thread is not None:
                self.observer_thread.join()
            self.observer = None
            self.observer_thread = None
        self.instance_lock.release()

    def start_monitoring(self):
        if self.monitoring:
            return
        if not self._start_downloads_observer():
            return

        config_dir = os.path.dirname(os.path.abspath(self.config_path))
        os.makedirs(config_dir, exist_ok=True)
        self.config_observer = Observer()
        self.config_event_handler = ConfigEventHandler(self)
        self.config_observer.schedule(self.config_event_handler, config_dir, recursive=False)
        self.config_observer_thread = Thread(target=self.config_observer.start)
        self.config_observer_thread.daemon = True
        self.config_observer_thread.start()

        self.monitoring = True
        self.logger.info(f"Monitoring Downloads folder for new files: {self.config.get('downloads_folder')}")
        self.logger.info(f"Monitoring configuration file for changes: {self.config_path}")

    def stop_monitoring(self):
        self._stop_downloads_observer()
        if self.config_observer is not None:
            self.config_observer.stop()
            if self.config_observer_thread is not None:
                self.config_observer_thread.join()
            self.config_observer = None
            self.config_observer_thread = None
        self.monitoring = False

    def reload_config(self):
        previous_downloads = self.config.get('downloads_folder')
        if not self.load_config():
            return
        if self.monitoring and self.config.get('downloads_folder') != previous_downloads:
            self._stop_downloads_observer()
            if not self._start_downloads_observer():
                self.logger.error("Could not restart monitoring for the new downloads folder.")
        try:
            self.create_folders()
        except Exception as e:
            self.logger.error(f"Failed to create configured folders: {e}")
        self.logger.info("Configuration reloaded.")
        if self.config.get('notifications', True):
            try:
                notification.notify(
                    title="Messy File Organizer",
                    message="Configuration reloaded successfully.",
                    timeout=10
                )
            except Exception as e:
                self.logger.error(f"Failed to show reload notification: {e}")

    def enable_autostart(self):
        if platform.system() == 'Windows' and reg is not None:
            pth = os.path.dirname(os.path.realpath(__file__))
            s_name = "MessyFileOrganizer"
            address = os.path.join(pth, "MessyFileOrganizer.exe")

            key = reg.HKEY_CURRENT_USER
            key_value = r'Software\Microsoft\Windows\CurrentVersion\Run'

            open = reg.OpenKey(key, key_value, 0, reg.KEY_ALL_ACCESS)
            reg.SetValueEx(open, s_name, 0, reg.REG_SZ, address)
            reg.CloseKey(open)
            self.logger.info("Application set to auto-start on login.")
            notification.notify(
                title="Messy File Organizer",
                message="Application set to auto-start on login.",
                timeout=10
            )
        else:
            self.logger.warning("Auto-start functionality is only available on Windows.")

    def disable_autostart(self):
        if platform.system() == 'Windows' and reg is not None:
            s_name = "MessyFileOrganizer"

            key = reg.HKEY_CURRENT_USER
            key_value = r'Software\Microsoft\Windows\CurrentVersion\Run'

            try:
                open = reg.OpenKey(key, key_value, 0, reg.KEY_ALL_ACCESS)
                reg.DeleteValue(open, s_name)
                reg.CloseKey(open)
                self.logger.info("Application auto-start disabled.")
                notification.notify(
                    title="Messy File Organizer",
                    message="Application auto-start disabled.",
                    timeout=10
                )
            except FileNotFoundError:
                self.logger.warning("Auto-start entry not found.")
        else:
            self.logger.warning("Auto-start functionality is only available on Windows.")

    def view_log(self, icon, item):
        log_file_path = self.args.log_file_path
        
        if not os.path.exists(log_file_path):
            with open(log_file_path, 'w') as log_file:
                log_file.write('')
        
        if platform.system() == 'Windows':
            os.startfile(log_file_path)
        elif platform.system() == 'Darwin':  # macOS
            subprocess.call(['open', log_file_path])
        else:  # Linux and other UNIX-like systems
            subprocess.call(['xdg-open', log_file_path])

    def create_menu(self):
        return Menu(
            MenuItem("About", self.show_about),
            MenuItem("View Log", self.view_log),
            MenuItem("Open Config", self.open_config),
            MenuItem(
                "Pause Monitoring" if self.monitoring else "Resume Monitoring",
                self.toggle_monitoring
            ),
            MenuItem("Reload Config", self.reload_config),
            MenuItem("Enable Auto-Start", self.enable_autostart),
            MenuItem("Disable Auto-Start", self.disable_autostart),
            MenuItem("Exit", self.stop)
        )

    def run_tray_icon(self):
        self.icon = Icon(
            "Messy File Organizer", 
            self.create_image(), 
            "Messy File Organizer", 
            menu=self.create_menu()
        )
        self.icon.run()

    def show_about(self, icon, item):
        if tk is None or messagebox is None:
            self.logger.warning("Cannot show the About dialog: tkinter is not available.")
            return
        root = tk.Tk()
        root.withdraw()
        about_message = ("Messy File Organizer\n"
                         "Version 1.0.0\n"
                         "A file download manager to clean up your messy downloads folder.\n"
                         " \n"
                         " \n"
                         "⚠️ DISCLAIMER ⚠️\n"
                         "This application is still in Beta and contains bugs.\n"
                         "Please create an issue on GitHub\n"
                         " \n"
                         " \n"
                         "Created by angeldev0\n"
                         "https://github.com/4ngel2769/messy-file-organizer")
        messagebox.showinfo("About", about_message)
        root.destroy()

    def open_config(self, icon, item):
        if platform.system() == 'Windows':
            os.startfile(self.config_path)
        elif platform.system() == 'Darwin':  # macOS
            subprocess.call(['open', self.config_path])
        else:  # Linux and other UNIX-like systems
            subprocess.call(['xdg-open', self.config_path])

    def toggle_monitoring(self, icon, item):
        if self.monitoring:
            self.stop_monitoring()
            self.logger.info("Monitoring paused.")
        else:
            self.start_monitoring()
            if self.monitoring:
                self.logger.info("Monitoring resumed.")

        self.icon.menu = self.create_menu()
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def stop(self, icon, item):
        self.stop_monitoring()
        icon.stop()
        self.shutdown_flag = True  # Signal the main loop to exit


class ConfigEventHandler(FileSystemEventHandler):
    def __init__(self, organizer):
        self.organizer = organizer
        self._last_reload = 0

    def _is_config_file(self, path):
        try:
            return os.path.abspath(path) == os.path.abspath(self.organizer.config_path)
        except Exception:
            return False

    def _reload(self):
        now = monotonic()
        if now - self._last_reload < 1:
            return
        self._last_reload = now
        self.organizer.reload_config()

    def on_modified(self, event):
        if not event.is_directory and self._is_config_file(event.src_path):
            self._reload()

    def on_created(self, event):
        if not event.is_directory and self._is_config_file(event.src_path):
            self._reload()

    def on_moved(self, event):
        if not event.is_directory and self._is_config_file(event.dest_path):
            self._reload()

class DownloadEventHandler(FileSystemEventHandler):
    def __init__(self, organizer):
        self.organizer = organizer
        self._pending = set()
        self._lock = Lock()
        self._downloads_folder = os.path.abspath(organizer.config.get('downloads_folder', ''))

    def set_downloads_folder(self, folder):
        with self._lock:
            self._downloads_folder = os.path.abspath(folder)

    def _is_in_downloads_folder(self, path):
        # Category folders live inside Downloads; moves into them must not be
        # treated as new downloads or they would be organized twice.
        return os.path.dirname(os.path.abspath(path)) == self._downloads_folder

    def _schedule(self, path):
        if not path:
            return
        path = os.path.abspath(path)
        if not self._is_in_downloads_folder(path):
            return
        with self._lock:
            if path in self._pending:
                return
            self._pending.add(path)
        Thread(target=self._process, args=(path,), daemon=True).start()

    def _process(self, path):
        try:
            self.organizer.move_file(path)
        except Exception:
            self.organizer.logger.exception(f"Unexpected error organizing: {path}")
        finally:
            with self._lock:
                self._pending.discard(path)

    def on_created(self, event):
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_moved(self, event):
        # Browsers often download to a temporary name and rename when finished.
        if not event.is_directory:
            self._schedule(event.dest_path)

def main(args=None):
    if args is None:
        parser = argparse.ArgumentParser(description="Messy File Organizer - A tool to organize your messy downloads folder")
        parser.add_argument('--config', default=os.path.join(os.path.expanduser("~"), '.config', 'mfo', 'config.json'),
                            help='Path to configuration file')
        parser.add_argument('--log-level', default='INFO', choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
                            help='Set the logging level')
        parser.add_argument('--log-to-file', action='store_true', help='Log to file instead of console')
        parser.add_argument('--paused', action='store_true', help='Start with monitoring paused')
        args = parser.parse_args()

    organizer = FileOrganizer(args)
    
    if not getattr(args, 'paused', False):
        organizer.start_monitoring()
        
    # Run in main thread if called directly
    if __name__ == "__main__":
        try:
            organizer.run_tray_icon()
        except KeyboardInterrupt:
            organizer.stop_monitoring()
            sys.exit(0)
    else:
        # Run in separate thread if imported as module
        tray_thread = Thread(target=organizer.run_tray_icon)
        tray_thread.daemon = True
        tray_thread.start()
        
    return organizer

if __name__ == "__main__":
    main()
